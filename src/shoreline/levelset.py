import numpy as np
from scipy.ndimage import distance_transform_edt, gaussian_filter, zoom
from skimage import measure, morphology


MAX_SHORELINE_PROCESSING_PIXELS = 16_000_000
MAX_CLOSED_CONTOUR_CANDIDATES = 64


def _keep_coastal_connected(mask, border_width=3, min_border_touch=100, min_island_area=5000):
    """
    Keep water components that touch the image border substantially or are large islands.
    """
    mask = np.asarray(mask, dtype=bool)
    if not mask.any():
        return mask

    labels = measure.label(mask, connectivity=2)
    if labels.max() == 0:
        return mask

    border_mask = np.zeros_like(mask, dtype=bool)
    border_mask[:border_width, :] = True
    border_mask[-border_width:, :] = True
    border_mask[:, :border_width] = True
    border_mask[:, -border_width:] = True

    max_label = labels.max()
    border_pixels = labels[border_mask]
    counts = np.bincount(border_pixels.ravel(), minlength=max_label + 1)
    areas = np.bincount(labels.ravel(), minlength=max_label + 1)

    border_valid = counts >= min_border_touch
    island_valid = areas >= min_island_area

    valid_labels = np.where(border_valid | island_valid)[0]
    valid_labels = valid_labels[valid_labels > 0]

    if valid_labels.size == 0:
        if counts.max() > 0:
            valid_labels = [counts.argmax()]
        else:
            valid_labels = [areas.argmax()]

    return np.isin(labels, valid_labels)


def _prune_inland_branches(mask, sigma=15, threshold=0.35):
    """
    Prune narrow inland branches using scale-space diffusion.
    """
    if sigma <= 0:
        return mask

    energy = gaussian_filter(mask.astype(np.float32), sigma=sigma)
    return energy >= threshold


def _is_closed_contour(contour, tolerance):
    if contour.shape[0] < 2:
        return False
    return float(np.linalg.norm(contour[0] - contour[-1])) <= tolerance


def _sample_distance(distance_map, coords):
    x = np.clip(np.rint(coords[:, 0]).astype(int), 0, distance_map.shape[1] - 1)
    y = np.clip(np.rint(coords[:, 1]).astype(int), 0, distance_map.shape[0] - 1)
    return distance_map[y, x]


def _sample_mask(mask, coords):
    x = np.clip(np.rint(coords[:, 0]).astype(int), 0, mask.shape[1] - 1)
    y = np.clip(np.rint(coords[:, 1]).astype(int), 0, mask.shape[0] - 1)
    return np.asarray(mask, dtype=bool)[y, x]


def _bridge_short_false_runs(mask, max_gap):
    mask = np.asarray(mask, dtype=bool).copy()
    if max_gap <= 0 or mask.size == 0:
        return mask

    false_runs = np.where(
        np.diff(np.r_[0, (~mask).astype(np.int8), 0]) != 0
    )[0].reshape(-1, 2)
    for start, end in false_runs:
        if start > 0 and end < mask.size and (end - start) <= max_gap:
            mask[start:end] = True
    return mask


def _split_supported_runs(coords, support_mask, min_points):
    support_mask = np.asarray(support_mask, dtype=bool)
    if coords.shape[0] != support_mask.shape[0]:
        raise ValueError("coords and support_mask must have the same length")

    runs = np.where(
        np.diff(np.r_[0, support_mask.astype(np.int8), 0]) != 0
    )[0].reshape(-1, 2)
    segments = []
    for start, end in runs:
        if (end - start) >= min_points:
            segments.append(coords[start:end])
    return segments


def _split_coords_by_mask(coords, coords_native, keep_mask, min_points=2):
    keep_mask = np.asarray(keep_mask, dtype=bool)
    if coords.shape[0] != keep_mask.shape[0]:
        raise ValueError("coords and keep_mask must have the same length")

    runs = np.where(
        np.diff(np.r_[0, keep_mask.astype(np.int8), 0]) != 0
    )[0].reshape(-1, 2)
    pieces = []
    for start, end in runs:
        if (end - start) >= min_points:
            pieces.append((coords[start:end], coords_native[start:end]))
    return pieces


def _resolve_processing_scale(shape, upsample, max_processing_pixels=MAX_SHORELINE_PROCESSING_PIXELS):
    height, width = shape[:2]
    base_pixels = max(int(height) * int(width), 1)
    requested_scale = max(float(upsample), 1.0)
    max_scale = float(np.sqrt(max_processing_pixels / base_pixels))
    if max_scale >= 1.0:
        return min(requested_scale, max_scale)
    return max_scale


def extract_shoreline(
    water_score_map,
    land_mask=None,
    level=0.5,
    min_area=400,
    max_segments=None,
    min_length=500,
    closing_size=5,
    upsample=1,
    keep_closed=False,
    prune_sigma=30,
    max_processing_pixels=MAX_SHORELINE_PROCESSING_PIXELS,
    max_closed_contour_candidates=MAX_CLOSED_CONTOUR_CANDIDATES,
    support_gap_max_points=None,
    exclusion_mask=None,
    exclusion_buffer_px=0,
):
    """
    Extract shoreline contours from a bounded water-score map.
    """
    water_score_map = np.nan_to_num(water_score_map, nan=0.0).astype(np.float32)
    exclusion_mask_native = None
    if exclusion_mask is not None:
        exclusion_mask_native = np.asarray(exclusion_mask, dtype=bool)
        if exclusion_mask_native.shape != water_score_map.shape:
            raise ValueError("exclusion_mask must have the same shape as water_score_map")
        if exclusion_buffer_px > 0:
            exclusion_mask_native = morphology.binary_dilation(
                exclusion_mask_native,
                morphology.disk(int(exclusion_buffer_px)),
            )

    ocean_mask = water_score_map >= level

    # AWEI-derived land support is a hard geometric guard. Without this
    # step, a spectrally bright inland patch can remain classified as water
    # and the contour can run through land before support checks are applied.
    land_support = None
    if land_mask is not None:
        land_support = np.asarray(land_mask, dtype=bool).copy()
        land_support = morphology.binary_closing(land_support, morphology.disk(2))
        land_support = morphology.remove_small_objects(land_support, min_size=128)
        ocean_mask &= ~land_support

    closed_ocean = morphology.binary_closing(ocean_mask, morphology.disk(2))
    bridge_mask = closed_ocean & (~ocean_mask)
    water_score_map[bridge_mask] = 1.0

    ocean_mask = morphology.binary_closing(closed_ocean, morphology.square(closing_size))
    # AWEI can produce isolated near-zero spectral patches. Remove these
    # before contour tracing so noisy pixels cannot create pathological
    # candidate counts or be mistaken for coastal water.
    ocean_mask = morphology.remove_small_objects(ocean_mask, min_size=int(min_area))
    ocean_mask = morphology.remove_small_holes(ocean_mask, area_threshold=min_area)

    if prune_sigma > 0:
        ocean_mask &= _prune_inland_branches(ocean_mask, sigma=prune_sigma, threshold=0.42)

    ocean_mask = _keep_coastal_connected(
        ocean_mask,
        border_width=3,
        min_border_touch=150,
        min_island_area=500,
    )

    if prune_sigma > 0:
        ocean_mask &= _prune_inland_branches(ocean_mask, sigma=prune_sigma * 2, threshold=0.35)

    labels = measure.label(ocean_mask, connectivity=2)
    if labels.max() > 0:
        border_mask = np.zeros_like(ocean_mask, dtype=bool)
        border_mask[:3, :] = True
        border_mask[-3:, :] = True
        border_mask[:, :3] = True
        border_mask[:, -3:] = True

        border_pixels = labels[border_mask]
        counts = np.bincount(border_pixels.ravel(), minlength=labels.max() + 1)
        counts[0] = 0

        if counts.max() > 0:
            ocean_label = counts.argmax()
            valid_ocean_labels = np.where(
                (counts >= 500) | (counts >= 0.2 * counts[ocean_label])
            )[0]
            ocean_mask = np.isin(labels, valid_ocean_labels)
        else:
            areas = np.bincount(labels.ravel())
            areas[0] = 0
            ocean_mask = labels == areas.argmax()

    land_distance = None
    if land_support is not None:
        land_support = morphology.binary_closing(land_support, morphology.disk(3))
        land_support = morphology.remove_small_objects(land_support, min_size=256)
        land_distance = distance_transform_edt(~land_support)

    processing_scale = _resolve_processing_scale(
        water_score_map.shape,
        upsample,
        max_processing_pixels=max_processing_pixels,
    )

    shoreline_field = np.where(ocean_mask, water_score_map, 0.0)
    contour_mask = None
    if exclusion_mask_native is not None:
        contour_mask = ~exclusion_mask_native
    if not np.isclose(processing_scale, 1.0):
        zoom_order = 1 if processing_scale < 1.0 else 3
        shoreline_field = zoom(shoreline_field, processing_scale, order=zoom_order)
        if contour_mask is not None:
            contour_mask = zoom(
                contour_mask.astype(np.uint8),
                processing_scale,
                order=0,
            ) > 0

    shoreline_field = gaussian_filter(shoreline_field, sigma=0.5)
    shoreline_field = np.clip(shoreline_field, 0.0, 1.0)

    contours = measure.find_contours(shoreline_field, level, mask=contour_mask)

    shorelines = []
    closed_contours = []
    closed_tolerance = max(2.5, processing_scale * 1.5)
    min_length_scale = max(processing_scale, 0.5)
    candidate_contours = []

    for contour in contours:
        contour_coords = contour[:, ::-1]
        contour_coords_native = contour_coords / processing_scale
        contour_pieces = [(contour_coords, contour_coords_native)]
        if exclusion_mask_native is not None:
            keep_mask = ~_sample_mask(exclusion_mask_native, contour_coords_native)
            contour_pieces = _split_coords_by_mask(
                contour_coords,
                contour_coords_native,
                keep_mask,
                min_points=2,
            )

        for coords, coords_native in contour_pieces:
            is_closed = _is_closed_contour(coords_native, tolerance=closed_tolerance)

            if not is_closed and coords.shape[0] < min_length * min_length_scale:
                continue
            if is_closed and coords.shape[0] < 50 * min_length_scale:
                continue

            candidate_contours.append((coords, coords_native, is_closed))

    if max_closed_contour_candidates is not None and max_closed_contour_candidates > 0:
        open_candidates = [item for item in candidate_contours if not item[2]]
        closed_candidates = [item for item in candidate_contours if item[2]]
        if len(closed_candidates) > max_closed_contour_candidates:
            closed_candidates.sort(key=lambda item: item[0].shape[0], reverse=True)
            closed_candidates = closed_candidates[:max_closed_contour_candidates]
        candidate_contours = open_candidates + closed_candidates

    min_supported_points = max(int(min_length * max(processing_scale, 1.0)), 80)
    max_gap = max(1500, int(400 * max(processing_scale, 1.0)))
    if support_gap_max_points is not None:
        max_gap = max(max_gap, int(support_gap_max_points))

    for coords, coords_native, is_closed in candidate_contours:
        near8 = None
        near12 = None
        supported_runs = None

        if land_distance is not None:
            distances = _sample_distance(land_distance, coords_native)
            near8 = float(np.mean(distances <= max(8.0 / processing_scale, 4.0)))
            near12 = float(np.mean(distances <= max(12.0 / processing_scale, 6.0)))

            if near8 < 0.15 and near12 < 0.25:
                continue

            far_ratio = float(np.mean(distances > max(20.0 / processing_scale, 10.0)))
            if far_ratio > 0.65:
                continue

            support_mask = distances <= max(40.0 / processing_scale, 15.0)
            support_mask = _bridge_short_false_runs(support_mask, max_gap=max_gap)
            supported_runs = _split_supported_runs(
                coords,
                support_mask,
                min_points=min_supported_points,
            )

        if is_closed:
            closed_contours.append((coords_native, near8 or 0.0))
            if keep_closed or (near8 is not None and near8 >= 0.30):
                shorelines.append(coords_native)
            continue

        if supported_runs:
            for run in supported_runs:
                shorelines.append(run / processing_scale)
        else:
            shorelines.append(coords_native)

    if not shorelines and closed_contours:
        shorelines.append(
            max(closed_contours, key=lambda item: len(item[0]) * (1.0 + item[1]))[0]
        )

    shorelines.sort(key=lambda item: len(item), reverse=True)
    if max_segments is not None:
        shorelines = shorelines[:max_segments]

    return shorelines
