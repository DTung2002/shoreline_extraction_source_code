import numpy as np
from scipy.ndimage import gaussian_filter1d

from src.reconstruction.dem_integration import estimate_profile_pixel_size


def _fill_nans_with_nearest(data):
    data = np.asarray(data, dtype=np.float32)
    valid_mask = np.isfinite(data)
    if np.all(valid_mask):
        return data
    if not np.any(valid_mask):
        return np.zeros_like(data, dtype=np.float32)

    from scipy.ndimage import distance_transform_edt

    invalid_mask = ~valid_mask
    nearest = distance_transform_edt(invalid_mask, return_distances=False, return_indices=True)
    return data[tuple(nearest)].astype(np.float32)


def _estimate_line_normals(line):
    coords = np.asarray(line, dtype=np.float32)
    if coords.ndim != 2 or coords.shape[0] < 2:
        return np.zeros_like(coords, dtype=np.float32)

    normals = np.zeros_like(coords, dtype=np.float32)
    for idx in range(coords.shape[0]):
        prev_point = coords[max(idx - 1, 0)]
        next_point = coords[min(idx + 1, coords.shape[0] - 1)]
        tangent = next_point - prev_point
        norm = float(np.linalg.norm(tangent))
        if norm < 1e-6:
            continue
        tangent /= norm
        normals[idx] = np.array([-tangent[1], tangent[0]], dtype=np.float32)
    return normals


def _sample_array_nearest(array, x, y):
    col = int(np.clip(round(float(x)), 0, array.shape[1] - 1))
    row = int(np.clip(round(float(y)), 0, array.shape[0] - 1))
    return float(array[row, col]), row, col


def _sample_robust_slope(slope_rise_run, row, col, window_px=0, percentile=50.0):
    slope_rise_run = np.asarray(slope_rise_run, dtype=np.float32)
    radius = max(int(round(float(window_px))), 0)
    row = int(np.clip(row, 0, slope_rise_run.shape[0] - 1))
    col = int(np.clip(col, 0, slope_rise_run.shape[1] - 1))
    if radius <= 0:
        value = float(slope_rise_run[row, col])
        return value, {
            "slope_sample_count": 1,
            "slope_window_std_percent": 0.0,
        }

    r0 = max(row - radius, 0)
    r1 = min(row + radius + 1, slope_rise_run.shape[0])
    c0 = max(col - radius, 0)
    c1 = min(col + radius + 1, slope_rise_run.shape[1])
    values = slope_rise_run[r0:r1, c0:c1]
    values = values[np.isfinite(values)]
    if values.size == 0:
        value = float(slope_rise_run[row, col])
        return value, {
            "slope_sample_count": 1,
            "slope_window_std_percent": 0.0,
        }

    value = float(np.percentile(values, float(percentile)))
    return value, {
        "slope_sample_count": int(values.size),
        "slope_window_std_percent": float(np.std(values) * 100.0),
    }


def _smooth_valid_shift_series(shift_px, valid_mask, sigma_vertices):
    shift_px = np.asarray(shift_px, dtype=np.float32)
    valid_mask = np.asarray(valid_mask, dtype=bool)
    sigma_vertices = float(sigma_vertices)
    if sigma_vertices <= 0 or valid_mask.sum() < 3:
        return shift_px

    smoothed = shift_px.copy()
    valid_indices = np.flatnonzero(valid_mask)
    for axis in range(shift_px.shape[1]):
        values = shift_px[valid_indices, axis]
        smoothed_values = gaussian_filter1d(values, sigma=sigma_vertices, mode="nearest")
        smoothed[valid_indices, axis] = smoothed_values.astype(np.float32)
    return smoothed


def _orient_normal_uphill(normal, gradient_xy, dem_data, x, y, sample_offset_px=1.5):
    normal = np.asarray(normal, dtype=np.float32)
    norm = float(np.linalg.norm(normal))
    if norm < 1e-6:
        return None
    normal /= norm

    gradient_xy = np.asarray(gradient_xy, dtype=np.float32)
    grad_norm = float(np.linalg.norm(gradient_xy))
    if grad_norm > 1e-6:
        return normal if float(np.dot(normal, gradient_xy)) >= 0.0 else -normal

    forward, _, _ = _sample_array_nearest(dem_data, x + normal[0] * sample_offset_px, y + normal[1] * sample_offset_px)
    backward, _, _ = _sample_array_nearest(dem_data, x - normal[0] * sample_offset_px, y - normal[1] * sample_offset_px)
    if not np.isfinite(forward) or not np.isfinite(backward):
        return None
    if abs(forward - backward) < 1e-4:
        return None
    return normal if forward > backward else -normal


def apply_tidal_level_normalization(
    shorelines,
    dem_data,
    profile,
    source_level_m,
    target_level_m,
    *,
    normalization_stage="tidal_level_normalization",
    normalization_target_label="target water level",
    min_slope_percent=1.0,
    max_shift_m=250.0,
    max_reference_elevation_m=20.0,
    shift_smoothing_sigma_vertices=3.0,
    robust_slope_window_px=0,
    robust_slope_percentile=50.0,
    slope_source="dem",
    beach_slope_percent=2.25,
    beach_slope_reference_range_percent=(1.5, 3.0),
):
    """
    Shift shoreline vertices between two water levels using a configurable beach slope.

    ``slope_source="fixed"`` uses an empirical beach slope for the horizontal
    shift while retaining the DEM for coastal-elevation filtering and normal
    orientation.  ``slope_source="dem"`` preserves the legacy local-gradient
    behavior.
    """
    source_level_m = float(source_level_m)
    target_level_m = float(target_level_m)
    water_level_delta_m = float(source_level_m - target_level_m)
    slope_source = str(slope_source or "dem").strip().lower()
    if slope_source not in {"dem", "fixed"}:
        raise ValueError("slope_source must be either 'dem' or 'fixed'.")

    configured_beach_slope_percent = float(beach_slope_percent)
    if configured_beach_slope_percent <= 0.0:
        raise ValueError("beach_slope_percent must be greater than zero.")
    try:
        slope_reference_range = [
            float(beach_slope_reference_range_percent[0]),
            float(beach_slope_reference_range_percent[1]),
        ]
    except (TypeError, IndexError, ValueError):
        raise ValueError(
            "beach_slope_reference_range_percent must contain two numeric values."
        ) from None
    if slope_reference_range[0] <= 0.0 or slope_reference_range[1] < slope_reference_range[0]:
        raise ValueError("beach_slope_reference_range_percent must be a positive ascending range.")

    metadata = {
        "applied": False,
        "reason": None,
        "normalization_stage": normalization_stage,
        "normalization_target_label": normalization_target_label,
        "source_level_m": source_level_m,
        "target_level_m": target_level_m,
        "water_level_delta_m": water_level_delta_m,
        "points_shifted": 0,
        "points_skipped": 0,
        "points_clipped_to_max_shift": 0,
        "shorelines_shifted": 0,
        "mean_abs_shift_m": 0.0,
        "max_abs_shift_m": 0.0,
        "mean_theoretical_shift_m": 0.0,
        "max_theoretical_shift_m": 0.0,
        "mean_local_slope_percent": 0.0,
        "mean_effective_slope_percent": 0.0,
        "min_slope_percent": float(min_slope_percent),
        "beach_slope_source": slope_source,
        "configured_beach_slope_percent": configured_beach_slope_percent,
        "beach_slope_reference_range_percent": slope_reference_range,
        "shift_profile_smoothed": False,
        "shift_smoothing_sigma_vertices": float(shift_smoothing_sigma_vertices),
        "robust_slope_window_px": float(robust_slope_window_px),
        "robust_slope_percentile": float(robust_slope_percentile),
        "mean_slope_window_std_percent": 0.0,
        "mean_slope_sample_count": 0.0,
        "geometry_compatible": True,
        "geometry_reason": None,
        "morphological_warping": {
            "enabled": True,
            "mode": "per_vertex_normal_shift",
            "uses_local_dem_gradient": True,
            "uses_local_beach_slope": slope_source == "dem",
            "uses_empirical_beach_slope": slope_source == "fixed",
            "uses_dem_slope_for_shift": slope_source == "dem",
            "uses_robust_slope_window": slope_source == "dem" and float(robust_slope_window_px) > 0,
            "formula": "horizontal_shift_m = (source_level_m - target_level_m) / effective_beach_slope_rise_run",
            "translation_only": False,
        },
    }

    if not shorelines:
        metadata["reason"] = "No shoreline segments available for tidal normalization."
        return {"shorelines": list(shorelines or []), "metadata": metadata}
    if dem_data is None or profile is None:
        metadata["reason"] = "DEM/profile not available for tidal normalization."
        metadata["geometry_compatible"] = False
        metadata["geometry_reason"] = "No DEM support was available for shoreline normalization."
        return {"shorelines": list(shorelines or []), "metadata": metadata}
    if abs(water_level_delta_m) < 1e-6:
        metadata["reason"] = "Source water level already matches the target water level."
        return {
            "shorelines": [np.asarray(line, dtype=np.float32) for line in shorelines],
            "metadata": metadata,
        }

    dem_filled = _fill_nans_with_nearest(dem_data)
    pixel_size_m = max(estimate_profile_pixel_size(profile), 1e-6)
    dzdy, dzdx = np.gradient(dem_filled, pixel_size_m, pixel_size_m)
    slope_rise_run = np.sqrt(dzdx**2 + dzdy**2)

    min_slope = max(float(min_slope_percent) / 100.0, 1e-4)
    max_shift_m = max(float(max_shift_m), 0.0)
    max_reference_elevation_m = max(float(max_reference_elevation_m), 0.0)

    corrected = []
    shift_samples_m = []
    theoretical_shift_samples_m = []
    slope_samples_percent = []
    effective_slope_samples_percent = []
    slope_window_std_samples_percent = []
    slope_sample_counts = []
    shifted_segment_count = 0

    for shoreline in shorelines:
        line = np.asarray(shoreline, dtype=np.float32)
        if line.ndim != 2 or line.shape[0] < 2:
            corrected.append(line)
            continue

        normals = _estimate_line_normals(line)
        updated = line.copy()
        shifted_this_line = False
        raw_shift_px = np.zeros_like(line, dtype=np.float32)
        valid_shift_mask = np.zeros(line.shape[0], dtype=bool)

        for idx, (x, y) in enumerate(line):
            elevation, row, col = _sample_array_nearest(dem_filled, x, y)
            if not np.isfinite(elevation) or abs(elevation - target_level_m) > max_reference_elevation_m:
                metadata["points_skipped"] += 1
                continue

            if slope_source == "fixed":
                local_slope = configured_beach_slope_percent / 100.0
                slope_window_metadata = {
                    "slope_sample_count": 1,
                    "slope_window_std_percent": 0.0,
                }
            else:
                local_slope, slope_window_metadata = _sample_robust_slope(
                    slope_rise_run,
                    row,
                    col,
                    window_px=robust_slope_window_px,
                    percentile=robust_slope_percentile,
                )
            gradient_xy = np.array([dzdx[row, col], dzdy[row, col]], dtype=np.float32)
            uphill_normal = _orient_normal_uphill(normals[idx], gradient_xy, dem_filled, x, y)
            if uphill_normal is None:
                metadata["points_skipped"] += 1
                continue

            slope_eff = max(local_slope, min_slope)
            theoretical_shift_m = float(water_level_delta_m / slope_eff)
            shift_m = float(np.clip(theoretical_shift_m, -max_shift_m, max_shift_m))
            if abs(theoretical_shift_m) > max_shift_m + 1e-6:
                metadata["points_clipped_to_max_shift"] += 1
            shift_px = (-shift_m / pixel_size_m) * uphill_normal

            raw_shift_px[idx] = shift_px.astype(np.float32)
            valid_shift_mask[idx] = True
            shift_samples_m.append(abs(shift_m))
            theoretical_shift_samples_m.append(abs(theoretical_shift_m))
            slope_samples_percent.append(local_slope * 100.0)
            effective_slope_samples_percent.append(slope_eff * 100.0)
            slope_window_std_samples_percent.append(slope_window_metadata["slope_window_std_percent"])
            slope_sample_counts.append(slope_window_metadata["slope_sample_count"])
            metadata["points_shifted"] += 1
            shifted_this_line = True

        smoothed_shift_px = _smooth_valid_shift_series(
            raw_shift_px,
            valid_shift_mask,
            sigma_vertices=shift_smoothing_sigma_vertices,
        )
        if valid_shift_mask.any():
            updated[valid_shift_mask] = line[valid_shift_mask] + smoothed_shift_px[valid_shift_mask]
        if float(shift_smoothing_sigma_vertices) > 0 and valid_shift_mask.sum() >= 3:
            metadata["shift_profile_smoothed"] = True

        corrected.append(updated)
        if shifted_this_line:
            shifted_segment_count += 1

    metadata["shorelines_shifted"] = shifted_segment_count
    if shift_samples_m:
        metadata["applied"] = True
        metadata["mean_abs_shift_m"] = float(np.mean(shift_samples_m))
        metadata["max_abs_shift_m"] = float(np.max(shift_samples_m))
        metadata["mean_theoretical_shift_m"] = float(np.mean(theoretical_shift_samples_m))
        metadata["max_theoretical_shift_m"] = float(np.max(theoretical_shift_samples_m))
        metadata["mean_local_slope_percent"] = float(np.mean(slope_samples_percent))
        metadata["mean_effective_slope_percent"] = float(np.mean(effective_slope_samples_percent))
        metadata["mean_slope_window_std_percent"] = float(np.mean(slope_window_std_samples_percent))
        metadata["mean_slope_sample_count"] = float(np.mean(slope_sample_counts))
    else:
        metadata["reason"] = "No shoreline vertices met the DEM/slope criteria for tidal normalization."
        metadata["geometry_compatible"] = False
        metadata["geometry_reason"] = "No reliable shoreline vertices were eligible for tidal normalization."

    if metadata["points_clipped_to_max_shift"] > 0:
        metadata["geometry_compatible"] = False
        metadata["geometry_reason"] = (
            "Predicted tidal shoreline shift exceeded the configured geometric limit."
        )
    elif metadata["applied"]:
        metadata["geometry_reason"] = (
            "Reference shoreline shift remained within the configured geometric limit."
        )

    return {"shorelines": corrected, "metadata": metadata}


def apply_tidal_datum_correction(
    shorelines,
    dem_data,
    profile,
    tide_level,
    target_datum_m=0.0,
    min_slope_percent=1.0,
    max_shift_m=250.0,
    max_reference_elevation_m=20.0,
    shift_smoothing_sigma_vertices=3.0,
    robust_slope_window_px=0,
    robust_slope_percentile=50.0,
    slope_source="dem",
    beach_slope_percent=2.25,
    beach_slope_reference_range_percent=(1.5, 3.0),
):
    """
    Shift an instantaneous shoreline toward a target vertical datum using a configurable beach slope.
    """
    correction = apply_tidal_level_normalization(
        shorelines,
        dem_data=dem_data,
        profile=profile,
        source_level_m=tide_level,
        target_level_m=target_datum_m,
        normalization_stage="tidal_datum_correction",
        normalization_target_label="common vertical datum",
        min_slope_percent=min_slope_percent,
        max_shift_m=max_shift_m,
        max_reference_elevation_m=max_reference_elevation_m,
        shift_smoothing_sigma_vertices=shift_smoothing_sigma_vertices,
        robust_slope_window_px=robust_slope_window_px,
        robust_slope_percentile=robust_slope_percentile,
        slope_source=slope_source,
        beach_slope_percent=beach_slope_percent,
        beach_slope_reference_range_percent=beach_slope_reference_range_percent,
    )
    metadata = dict(correction["metadata"])
    metadata["tide_level_m"] = float(tide_level)
    metadata["target_datum_m"] = float(target_datum_m)
    metadata["tide_delta_m"] = float(float(tide_level) - float(target_datum_m))
    return {"shorelines": correction["shorelines"], "metadata": metadata}
