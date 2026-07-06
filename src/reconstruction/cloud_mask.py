"""
Cloud mask processing for shoreline gap identification.

This module handles:
- Core cloud mask creation
- Expanded cloud mask with dilation
- Shoreline gap identification
"""

import numpy as np
from scipy.ndimage import binary_dilation
from skimage import measure, morphology


def create_core_cloud_mask(clear_mask):
    """
    Create core cloud mask from clear mask.

    Parameters
    ----------
    clear_mask : np.ndarray, bool
        Boolean mask where True indicates clear pixels.

    Returns
    -------
    np.ndarray, bool
        Core cloud mask where True indicates cloud pixels.
    """
    return ~np.asarray(clear_mask, dtype=bool)


def _normalize_cloud_mask(mask, water_mask=None):
    """
    Normalize a mask so True consistently means cloud/gap pixels.

    Some callers still pass `clear_mask` instead of `cloud_mask`.
    When shoreline pixels are mostly inside the provided mask, we interpret
    it as a clear mask and invert it.
    """
    mask = np.asarray(mask, dtype=bool)

    if water_mask is None:
        return mask

    water_mask = np.asarray(water_mask, dtype=bool)
    shoreline = morphology.dilation(water_mask, morphology.disk(1)) & morphology.dilation(
        ~water_mask,
        morphology.disk(1),
    )
    if not np.any(shoreline):
        return mask

    shoreline_in_mask = int(np.count_nonzero(mask & shoreline))
    shoreline_in_inverse = int(np.count_nonzero((~mask) & shoreline))
    if shoreline_in_mask > shoreline_in_inverse:
        return ~mask
    return mask


def create_expanded_cloud_mask(clear_mask, dilation_radius=5):
    """
    Expand the core cloud mask to cover uncertainty around cloud edges.
    """
    core_cloud_mask = create_core_cloud_mask(clear_mask)
    dilation_radius = max(0, int(dilation_radius))
    if dilation_radius == 0 or not np.any(core_cloud_mask):
        return core_cloud_mask

    return binary_dilation(core_cloud_mask, structure=morphology.disk(dilation_radius))


def create_cloud_gap_mask(clear_mask, dilation_radius=5):
    """
    Create cloud gap mask that identifies regions where shoreline may be interrupted.

    Parameters
    ----------
    clear_mask : np.ndarray, bool
        Boolean mask where True indicates clear pixels.
    dilation_radius : int, optional
        Radius in pixels for dilation. Default is 5 (~50m at 10m resolution).

    Returns
    -------
    np.ndarray, bool
        Gap mask where True indicates potential shoreline interruption zones.
    """
    return create_expanded_cloud_mask(clear_mask, dilation_radius)


def _grow_gap_region(seed_mask, candidate_mask, max_distance_px=36):
    """
    Expand a shoreline-contact seed locally within the cloud mask.

    This keeps the reconstruction zone close to the interrupted shoreline
    instead of absorbing an entire cloud component that may extend far inland.
    """
    seed_mask = np.asarray(seed_mask, dtype=bool)
    candidate_mask = np.asarray(candidate_mask, dtype=bool)

    grown = seed_mask & candidate_mask
    if not np.any(grown):
        return np.zeros_like(candidate_mask, dtype=bool)

    frontier = grown.copy()
    for _ in range(max(0, int(max_distance_px))):
        frontier = morphology.dilation(frontier, morphology.disk(1)) & candidate_mask & ~grown
        if not np.any(frontier):
            break
        grown |= frontier

    return grown


def identify_land_cloud_water_transition_gaps(water_mask, cloud_mask, radius=50):
    """
    Identify cloud pixels that lie between land and water within a given radius.

    These pixels represent transition zones where clouds block a likely
    shoreline path, even when the observed shoreline support is incomplete.
    """
    water_mask = np.asarray(water_mask, dtype=bool)
    cloud_mask = np.asarray(cloud_mask, dtype=bool)
    radius = max(1, int(radius))
    land_mask = ~water_mask

    land_dilated = morphology.dilation(land_mask, morphology.disk(radius))
    water_dilated = morphology.dilation(water_mask, morphology.disk(radius))
    transition_core = cloud_mask & land_dilated & water_dilated
    if not np.any(transition_core):
        return np.zeros_like(cloud_mask, dtype=bool)

    return _grow_gap_region(
        transition_core,
        cloud_mask,
        max_distance_px=radius,
    )


def detect_shoreline_gap_regions(
    water_mask,
    clear_mask,
    dilation_radius=5,
    min_gap_width=3,
    transition_radius=50,
):
    """
    Detect shoreline-interrupting cloud regions using shoreline adjacency
    plus land/cloud/water transition seeds inside the cloud.
    """
    cloud_gap_mask = create_cloud_gap_mask(clear_mask, dilation_radius=dilation_radius)
    transition_gap_mask = identify_land_cloud_water_transition_gaps(
        water_mask,
        cloud_gap_mask,
        radius=transition_radius,
    )
    return identify_shoreline_gap(
        water_mask,
        cloud_gap_mask,
        min_gap_width=min_gap_width,
        extra_gap_mask=transition_gap_mask,
    )


def _extract_observed_shoreline(water_mask, cloud_mask=None):
    """
    Extract shoreline pixels supported by currently clear observations.
    """
    water_mask = np.asarray(water_mask, dtype=bool)
    if cloud_mask is None:
        clear_mask = np.ones_like(water_mask, dtype=bool)
    else:
        clear_mask = ~np.asarray(cloud_mask, dtype=bool)

    clear_water = water_mask & clear_mask
    clear_land = (~water_mask) & clear_mask
    shoreline = (
        morphology.dilation(clear_water, morphology.disk(1))
        & morphology.dilation(clear_land, morphology.disk(1))
        & clear_mask
    )
    return shoreline


def identify_shoreline_gap(water_mask, cloud_gap_mask, min_gap_width=3, extra_gap_mask=None):
    """
    Identify regions where cloud gaps interrupt the shoreline.

    This function finds areas where:
    1. Cloud mask intersects with water-land boundary
    2. Gap width is significant enough to require reconstruction

    Parameters
    ----------
    water_mask : np.ndarray, bool
        Binary water mask where True indicates water.
    cloud_gap_mask : np.ndarray, bool
        Cloud gap mask from create_cloud_gap_mask().
    min_gap_width : int, optional
        Minimum gap width in pixels to consider for reconstruction.
        Default is 3 (~30m at 10m resolution).
    extra_gap_mask : np.ndarray, bool, optional
        Additional cloud pixels that should be treated as gap seeds.

    Returns
    -------
    dict
        Dictionary containing:
        - 'gap_mask': Boolean mask of shoreline gap regions
        - 'gap_regions': List of labeled gap regions
        - 'gap_sizes': Array of gap sizes in pixels
        - 'shoreline_endpoints': List of shoreline endpoints near gaps
    """
    water_mask = np.asarray(water_mask, dtype=bool)
    cloud_gap_mask = _normalize_cloud_mask(cloud_gap_mask, water_mask)

    shoreline = _extract_observed_shoreline(water_mask, cloud_gap_mask)
    if not np.any(shoreline):
        return {
            'gap_mask': np.zeros_like(water_mask, dtype=bool),
            'gap_regions': [],
            'gap_sizes': np.array([]),
            'shoreline_endpoints': [],
        }

    shoreline_zone = morphology.dilation(
        shoreline,
        morphology.disk(max(1, int(min_gap_width))),
    )
    shoreline_gap_mask = cloud_gap_mask & shoreline_zone
    if extra_gap_mask is not None:
        shoreline_gap_mask |= cloud_gap_mask & np.asarray(extra_gap_mask, dtype=bool)

    gap_labels = measure.label(shoreline_gap_mask, connectivity=2)
    if gap_labels.max() == 0:
        return {
            'gap_mask': np.zeros_like(water_mask, dtype=bool),
            'gap_regions': [],
            'gap_sizes': np.array([]),
            'shoreline_endpoints': [],
        }

    filtered_gap_mask = np.zeros_like(water_mask, dtype=bool)
    endpoints = []
    gap_regions = []

    gap_sizes = []
    local_gap_distance_px = min(48, max(12, int(min_gap_width) * 12))

    for region in measure.regionprops(gap_labels):
        shoreline_contact = gap_labels == region.label
        gap_region = _grow_gap_region(
            shoreline_contact,
            cloud_gap_mask,
            max_distance_px=local_gap_distance_px,
        )
        gap_region &= ~filtered_gap_mask
        if not np.any(gap_region):
            continue

        gap_coords = np.column_stack(np.where(gap_region))
        min_row, min_col = gap_coords.min(axis=0)
        max_row, max_col = gap_coords.max(axis=0)
        bbox_height = float(max_row - min_row + 1)
        bbox_width = float(max_col - min_col + 1)
        gap_width_px = float(
            max(
                bbox_height,
                bbox_width,
                np.sqrt(max(gap_coords.shape[0], 1)),
            )
        )
        if gap_width_px < min_gap_width:
            continue

        filtered_gap_mask |= gap_region
        gap_regions.append(gap_region)
        gap_sizes.append(gap_width_px)
        gap_endpoints = _find_gap_endpoints(water_mask, gap_region, cloud_gap_mask)
        endpoints.extend(gap_endpoints)

    return {
        'gap_mask': filtered_gap_mask,
        'gap_regions': gap_regions,
        'gap_sizes': np.asarray(gap_sizes, dtype=np.float32),
        'shoreline_endpoints': endpoints,
    }


def _find_gap_endpoints(water_mask, gap_region, cloud_gap_mask, search_radius=10):
    """
    Find shoreline endpoints at the boundary of a cloud gap.

    Parameters
    ----------
    water_mask : np.ndarray, bool
        Binary water mask.
    gap_region : np.ndarray, bool
        Boolean mask of the gap region.
    cloud_gap_mask : np.ndarray, bool
        Expanded cloud mask.
    search_radius : int, optional
        Radius in pixels to search for endpoints from gap boundary.

    Returns
    -------
    list
        List of (row, col) coordinates of shoreline endpoints.
    """
    gap_boundary = morphology.dilation(gap_region, morphology.disk(1)) & ~gap_region
    clear_shoreline = _extract_observed_shoreline(water_mask, cloud_gap_mask)

    search_zone = morphology.dilation(gap_boundary, morphology.disk(search_radius))
    nearby_shoreline = clear_shoreline & search_zone

    if not np.any(nearby_shoreline):
        return []

    shoreline_coords = np.column_stack(np.where(nearby_shoreline))
    if len(shoreline_coords) <= 2:
        return [tuple(coord) for coord in shoreline_coords]

    centered = shoreline_coords - shoreline_coords.mean(axis=0, keepdims=True)
    _, _, vh = np.linalg.svd(centered, full_matrices=False)
    axis = vh[0]
    projection = centered @ axis

    start = shoreline_coords[np.argmin(projection)]
    end = shoreline_coords[np.argmax(projection)]
    return [tuple(start), tuple(end)]


def classify_gap_zone(water_mask, gap_region, dem_data=None, slope_threshold=0.1):
    """
    Classify a gap zone as deep land, deep water, or shoreline gap.

    Parameters
    ----------
    water_mask : np.ndarray, bool
        Binary water mask.
    gap_region : np.ndarray, bool
        Boolean mask of the gap region.
    dem_data : np.ndarray, optional
        DEM elevation data for the region.
    slope_threshold : float, optional
        Slope threshold to distinguish between flat and steep terrain.

    Returns
    -------
    str
        Zone classification: 'deep_land', 'deep_water', or 'shoreline_gap'.
    """
    if dem_data is not None:
        from src.reconstruction.dem_integration import compute_slope_from_dem

        slope = compute_slope_from_dem(dem_data)
        gap_slope = slope[gap_region] if np.any(gap_region) else np.array([0.0])

        gap_dilated = morphology.dilation(gap_region, morphology.disk(8))
        surrounding = gap_dilated & ~gap_region
        surrounding_water_ratio = (
            float(np.mean(water_mask[surrounding]))
            if np.any(surrounding) else float(np.mean(water_mask))
        )

        if np.mean(gap_slope) < slope_threshold:
            if surrounding_water_ratio > 0.8:
                return 'deep_water'
            if surrounding_water_ratio < 0.2:
                return 'deep_land'
        return 'shoreline_gap'

    gap_dilated = morphology.dilation(gap_region, morphology.disk(10))
    surrounding = gap_dilated & ~gap_region
    surrounding_water_ratio = (
        float(np.mean(water_mask[surrounding]))
        if np.any(surrounding) else float(np.mean(water_mask))
    )

    if surrounding_water_ratio > 0.8:
        return 'deep_water'
    if surrounding_water_ratio < 0.2:
        return 'deep_land'
    return 'shoreline_gap'
