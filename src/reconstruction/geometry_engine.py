"""
Geometry engine for shoreline interpolation across cloud gaps.

This module handles:
- Extraction of shoreline endpoints near cloud gaps
- Computation of tangent vectors and curvature
- Spline/polynomial interpolation of shoreline through gaps
- Generation of shoreline candidates
"""

import numpy as np
from scipy import spatial
from skimage import measure, morphology

from src.reconstruction.cloud_mask import _extract_observed_shoreline, _normalize_cloud_mask


def extract_shoreline_endpoints(water_mask, cloud_gap_mask, gap_region, search_radius=15):
    """
    Extract shoreline endpoints at the boundary of a cloud gap.
    
    This function identifies the points where the observed shoreline 
    enters and exits the cloud-covered region.
    
    Parameters
    ----------
    water_mask : np.ndarray, bool
        Binary water mask where True indicates water.
    cloud_gap_mask : np.ndarray, bool
        Expanded cloud mask covering the gap region.
    gap_region : np.ndarray, bool
        Specific gap region of interest (subset of cloud_gap_mask).
    search_radius : int, optional
        Radius in pixels to search for endpoints from gap boundary.
    
    Returns
    -------
    dict
        Dictionary containing:
        - 'entry_points': List of (row, col) coordinates where shoreline enters gap
        - 'exit_points': List of (row, col) coordinates where shoreline exits gap
        - 'entry_vectors': List of tangent vectors at entry points
        - 'exit_vectors': List of tangent vectors at exit points
    """
    water_mask = np.asarray(water_mask, dtype=bool)
    cloud_gap_mask = _normalize_cloud_mask(cloud_gap_mask, water_mask)
    gap_region = np.asarray(gap_region, dtype=bool)

    observed_shoreline = _extract_observed_shoreline(water_mask, cloud_gap_mask)
    if not np.any(observed_shoreline):
        return _empty_endpoint_result()

    gap_boundary = morphology.dilation(gap_region, morphology.disk(1)) & ~gap_region
    gap_coords = np.column_stack(np.where(gap_region))
    gap_span = 0.0
    if len(gap_coords) > 0:
        bbox_height = float(gap_coords[:, 0].max() - gap_coords[:, 0].min() + 1)
        bbox_width = float(gap_coords[:, 1].max() - gap_coords[:, 1].min() + 1)
        gap_span = max(bbox_height, bbox_width, float(np.sqrt(len(gap_coords))))

    candidate_radii = []
    for radius in (
        search_radius,
        max(search_radius, int(np.ceil(gap_span * 0.20))),
        max(search_radius, int(np.ceil(gap_span * 0.35))),
        max(search_radius, int(np.ceil(gap_span * 0.50))),
    ):
        radius = max(int(radius), int(search_radius))
        if radius not in candidate_radii:
            candidate_radii.append(radius)

    for radius in candidate_radii:
        search_zone = morphology.dilation(gap_boundary, morphology.disk(radius))
        nearby_shoreline = observed_shoreline & search_zone
        endpoint_result = _build_endpoint_result(nearby_shoreline, gap_region, gap_boundary)
        if endpoint_result["entry_points"] and endpoint_result["exit_points"]:
            endpoint_result["search_radius_used"] = int(radius)
            return endpoint_result

    return _empty_endpoint_result()


def _empty_endpoint_result():
    return {
        'entry_points': [],
        'exit_points': [],
        'entry_vectors': [],
        'exit_vectors': [],
        'entry_support': [],
        'exit_support': [],
    }


def _build_endpoint_result(nearby_shoreline, gap_region, gap_boundary):
    nearby_shoreline = np.asarray(nearby_shoreline, dtype=bool)
    if not np.any(nearby_shoreline):
        return _empty_endpoint_result()

    shoreline_coords = np.column_stack(np.where(nearby_shoreline))
    entry_support, exit_support = _split_endpoint_support(
        shoreline_coords, gap_region, max_points_per_side=6
    )
    if len(entry_support) == 0 or len(exit_support) == 0:
        entry_support, exit_support = _fallback_split_endpoint_support(
            nearby_shoreline,
            shoreline_coords,
            gap_region,
            max_points_per_side=6,
        )
    if len(entry_support) == 0 or len(exit_support) == 0:
        return _empty_endpoint_result()

    entry_point = _representative_endpoint(entry_support, gap_boundary)
    exit_point = _representative_endpoint(exit_support, gap_boundary)
    entry_vector = _compute_support_tangent(entry_support, preferred_point=entry_point)
    exit_vector = _compute_support_tangent(exit_support, preferred_point=exit_point)

    return {
        'entry_points': [entry_point.tolist()],
        'exit_points': [exit_point.tolist()],
        'entry_vectors': [tuple(entry_vector)],
        'exit_vectors': [tuple(exit_vector)],
        'entry_support': entry_support.tolist(),
        'exit_support': exit_support.tolist(),
    }


def _compute_region_centroid(region_mask):
    """Compute the centroid of a binary region."""
    coords = np.column_stack(np.where(region_mask))
    if len(coords) == 0:
        return None
    return coords.mean(axis=0)


def _split_endpoint_support(shoreline_coords, gap_region, max_points_per_side=5):
    """
    Split shoreline support pixels into two endpoint groups.

    The split is performed along the dominant axis of the shoreline pixels
    observed around the gap, which is more stable than angle thresholding.
    """
    if len(shoreline_coords) < 2:
        return np.empty((0, 2)), np.empty((0, 2))

    centered = shoreline_coords - shoreline_coords.mean(axis=0, keepdims=True)
    _, _, vh = np.linalg.svd(centered, full_matrices=False)
    axis = vh[0]
    projection = centered @ axis
    order = np.argsort(projection)

    lower = shoreline_coords[order[:max_points_per_side]]
    upper = shoreline_coords[order[-max_points_per_side:]]

    if len(lower) == 0 or len(upper) == 0:
        return np.empty((0, 2)), np.empty((0, 2))

    if np.linalg.norm(lower.mean(axis=0) - upper.mean(axis=0)) < 2.0:
        return np.empty((0, 2)), np.empty((0, 2))

    gap_centroid = _compute_region_centroid(gap_region)
    if gap_centroid is not None:
        lower_dist = np.linalg.norm(lower.mean(axis=0) - gap_centroid)
        upper_dist = np.linalg.norm(upper.mean(axis=0) - gap_centroid)
        if lower_dist > upper_dist:
            lower, upper = upper, lower

    return lower, upper


def _fallback_split_endpoint_support(nearby_shoreline, shoreline_coords, gap_region, max_points_per_side=6):
    labels = measure.label(np.asarray(nearby_shoreline, dtype=bool), connectivity=2)
    if labels.max() >= 2:
        components = []
        for label in range(1, labels.max() + 1):
            coords = np.column_stack(np.where(labels == label))
            if len(coords) > 0:
                components.append(coords)
        if len(components) >= 2:
            components.sort(key=len, reverse=True)
            return (
                _trim_support_points(components[0], gap_region, max_points_per_side=max_points_per_side),
                _trim_support_points(components[1], gap_region, max_points_per_side=max_points_per_side),
            )

    shoreline_coords = np.asarray(shoreline_coords, dtype=float)
    if len(shoreline_coords) < 2:
        return np.empty((0, 2)), np.empty((0, 2))

    distance_matrix = spatial.distance.cdist(shoreline_coords, shoreline_coords)
    farthest_pair = np.unravel_index(np.argmax(distance_matrix), distance_matrix.shape)
    seed_a = shoreline_coords[farthest_pair[0]]
    seed_b = shoreline_coords[farthest_pair[1]]
    if np.linalg.norm(seed_a - seed_b) < 2.0:
        return np.empty((0, 2)), np.empty((0, 2))

    dist_to_a = np.linalg.norm(shoreline_coords - seed_a, axis=1)
    dist_to_b = np.linalg.norm(shoreline_coords - seed_b, axis=1)
    cluster_a = shoreline_coords[dist_to_a <= dist_to_b]
    cluster_b = shoreline_coords[dist_to_b < dist_to_a]
    if len(cluster_a) == 0 or len(cluster_b) == 0:
        return np.empty((0, 2)), np.empty((0, 2))

    return (
        _trim_support_points(cluster_a, gap_region, max_points_per_side=max_points_per_side),
        _trim_support_points(cluster_b, gap_region, max_points_per_side=max_points_per_side),
    )


def _trim_support_points(points, gap_region, max_points_per_side=6):
    points = np.asarray(points, dtype=float)
    if len(points) <= max_points_per_side:
        return points

    gap_centroid = _compute_region_centroid(gap_region)
    if gap_centroid is None:
        return points[:max_points_per_side]

    distances = np.linalg.norm(points - gap_centroid, axis=1)
    keep = np.argsort(distances)[:max_points_per_side]
    return points[keep]


def _representative_endpoint(points, gap_boundary):
    """Choose the support point closest to the gap boundary."""
    if len(points) == 1:
        return np.asarray(points[0], dtype=float)

    boundary_coords = np.column_stack(np.where(gap_boundary))
    if len(boundary_coords) == 0:
        return np.asarray(points.mean(axis=0), dtype=float)

    distances = spatial.distance.cdist(np.asarray(points, dtype=float), boundary_coords)
    return np.asarray(points[np.argmin(np.min(distances, axis=1))], dtype=float)


def _compute_support_tangent(points, preferred_point=None):
    """Estimate tangent direction from a local endpoint support cloud."""
    points = np.asarray(points, dtype=float)
    if len(points) < 2:
        return np.array([0.0, 1.0], dtype=float)

    centered = points - points.mean(axis=0, keepdims=True)
    _, _, vh = np.linalg.svd(centered, full_matrices=False)
    tangent = vh[0]

    if preferred_point is not None:
        preferred_point = np.asarray(preferred_point, dtype=float)
        outward = preferred_point - points.mean(axis=0)
        if np.dot(tangent, outward) < 0:
            tangent = -tangent

    norm = np.linalg.norm(tangent)
    if norm < 1e-6:
        return np.array([0.0, 1.0], dtype=float)
    return tangent / norm


def compute_tangent_vectors(water_mask, points, window_size=5):
    """
    Compute tangent vectors at shoreline points.
    
    Parameters
    ----------
    water_mask : np.ndarray, bool
        Binary water mask.
    points : list or np.ndarray
        List of (row, col) coordinates.
    window_size : int, optional
        Window size for computing local shoreline direction.
    
    Returns
    -------
    list
        List of (dx, dy) tangent vectors normalized to unit length.
    """
    water_mask = np.asarray(water_mask, dtype=bool)
    points = np.asarray(points)

    if len(points) == 0:
        return []

    shoreline = _extract_observed_shoreline(water_mask)
    vectors = []
    for point in points:
        row, col = int(round(point[0])), int(round(point[1]))
        row_min = max(0, row - window_size)
        row_max = min(shoreline.shape[0], row + window_size + 1)
        col_min = max(0, col - window_size)
        col_max = min(shoreline.shape[1], col + window_size + 1)

        local = shoreline[row_min:row_max, col_min:col_max]
        local_coords = np.column_stack(np.where(local))
        if len(local_coords) < 2:
            vectors.append((0.0, 1.0))
            continue

        local_coords = local_coords + np.array([row_min, col_min], dtype=float)
        centered = local_coords - local_coords.mean(axis=0, keepdims=True)
        _, _, vh = np.linalg.svd(centered, full_matrices=False)
        tangent = vh[0]
        norm = np.linalg.norm(tangent)
        if norm > 0:
            tangent = tangent / norm
        else:
            tangent = np.array([0.0, 1.0], dtype=float)

        vectors.append(tuple(tangent))

    return vectors


def interpolate_shoreline(entry_points, exit_points, entry_vectors=None, exit_vectors=None,
                         method='cubic_spline', num_points=50):
    """
    Interpolate shoreline between entry and exit points.
    
    Parameters
    ----------
    entry_points : list or np.ndarray
        Entry shoreline points as (row, col) coordinates.
    exit_points : list or np.ndarray
        Exit shoreline points as (row, col) coordinates.
    entry_vectors : list, optional
        Tangent vectors at entry points.
    exit_vectors : list, optional
        Tangent vectors at exit points.
    method : str, optional
        Interpolation method: 'cubic_spline', 'polynomial', or 'linear'.
    num_points : int, optional
        Number of points in the interpolated curve.
    
    Returns
    -------
    np.ndarray
        Interpolated shoreline as (N, 2) array of (row, col) coordinates.
    """
    entry_points = np.asarray(entry_points, dtype=float)
    exit_points = np.asarray(exit_points, dtype=float)

    if len(entry_points) == 0 or len(exit_points) == 0:
        return np.array([])

    distances = spatial.distance.cdist(entry_points, exit_points)
    best_pair = np.unravel_index(np.argmin(distances), distances.shape)

    start_point = entry_points[best_pair[0]]
    end_point = exit_points[best_pair[1]]

    start_vector = entry_vectors[best_pair[0]] if entry_vectors else None
    end_vector = exit_vectors[best_pair[1]] if exit_vectors else None

    if method == 'cubic_spline':
        return _cubic_spline_interpolate(
            start_point, end_point, start_vector, end_vector, num_points
        )
    elif method == 'polynomial':
        return _polynomial_interpolate(
            start_point, end_point, start_vector, end_vector, num_points, degree=3
        )
    elif method == 'linear':
        return _linear_interpolate(start_point, end_point, num_points)
    else:
        raise ValueError(f"Unknown interpolation method: {method}")


def _cubic_spline_interpolate(start, end, start_tangent, end_tangent, num_points):
    """
    Cubic Hermite spline interpolation with tangent constraints.
    
    This creates a smooth curve that respects the shoreline direction
    at both endpoints.
    """
    direction = np.asarray(end, dtype=float) - np.asarray(start, dtype=float)
    span = float(np.linalg.norm(direction))
    if span < 1e-6:
        return np.repeat(np.asarray(start, dtype=float)[np.newaxis, :], num_points, axis=0)

    start_tangent = _prepare_tangent(start_tangent, direction)
    end_tangent = _prepare_tangent(end_tangent, -direction)

    t = np.linspace(0, 1, num_points)
    h1 = 2 * t**3 - 3 * t**2 + 1
    h2 = t**3 - 2 * t**2 + t
    h3 = -2 * t**3 + 3 * t**2
    h4 = t**3 - t**2

    curve = (
        h1[:, np.newaxis] * start[np.newaxis, :] +
        h2[:, np.newaxis] * start_tangent[np.newaxis, :] +
        h3[:, np.newaxis] * end[np.newaxis, :] +
        h4[:, np.newaxis] * end_tangent[np.newaxis, :]
    )
    
    return curve


def _polynomial_interpolate(start, end, start_tangent, end_tangent, num_points, degree=3):
    """
    Polynomial interpolation fitting endpoint constraints.
    
    Uses least squares with regularization to fit a polynomial curve
    that passes through endpoints with specified tangents.
    """
    direction = np.asarray(end, dtype=float) - np.asarray(start, dtype=float)
    span = float(np.linalg.norm(direction))
    if span < 1e-6:
        return np.repeat(np.asarray(start, dtype=float)[np.newaxis, :], num_points, axis=0)

    start_dir = _prepare_direction(start_tangent, direction)
    end_dir = _prepare_direction(end_tangent, -direction)
    control_scale = max(span * 0.35, 1.0)
    control_1 = np.asarray(start, dtype=float) + start_dir * control_scale
    control_2 = np.asarray(end, dtype=float) - end_dir * control_scale

    t = np.linspace(0, 1, num_points)
    omt = 1.0 - t
    curve = (
        (omt**3)[:, np.newaxis] * start[np.newaxis, :]
        + (3 * omt**2 * t)[:, np.newaxis] * control_1[np.newaxis, :]
        + (3 * omt * t**2)[:, np.newaxis] * control_2[np.newaxis, :]
        + (t**3)[:, np.newaxis] * end[np.newaxis, :]
    )
    return curve


def _linear_interpolate(start, end, num_points):
    """Simple linear interpolation between two points."""
    t = np.linspace(0, 1, num_points)
    curve = start[np.newaxis, :] + t[:, np.newaxis] * (end - start)[np.newaxis, :]
    return curve


def generate_shoreline_candidate(water_mask, cloud_gap_mask, gap_region, 
                                dem_contour=None, dem_weight=0.3,
                                method='cubic_spline'):
    """
    Generate a complete shoreline candidate through a cloud gap.
    
    This function combines geometric interpolation with DEM constraints
    to produce a shoreline that is both geometrically smooth and 
    physically plausible.
    
    Parameters
    ----------
    water_mask : np.ndarray, bool
        Binary water mask.
    cloud_gap_mask : np.ndarray, bool
        Expanded cloud mask.
    gap_region : np.ndarray, bool
        Specific gap region to fill.
    dem_contour : np.ndarray, optional
        DEM-derived contour line at tide level.
    dem_weight : float, optional
        Weight for DEM constraint (0 = geometry only, 1 = DEM only).
    method : str, optional
        Interpolation method for geometry engine.
    
    Returns
    -------
    dict
        Dictionary containing:
        - 'shoreline': Interpolated shoreline coordinates
        - 'confidence': Confidence score for the reconstruction
        - 'method_used': Description of interpolation method
        - 'dem_influence': Weight given to DEM constraint
    """
    endpoints = extract_shoreline_endpoints(
        water_mask, cloud_gap_mask, gap_region
    )

    if not endpoints['entry_points'] or not endpoints['exit_points']:
        return {
            'shoreline': np.array([]),
            'confidence': 0.0,
            'method_used': 'failed_no_endpoints',
            'dem_influence': 0.0,
            'warning': 'Insufficient geometric support - could not find both entry and exit points'
        }
    
    geometric_shoreline = interpolate_shoreline(
        endpoints['entry_points'],
        endpoints['exit_points'],
        endpoints['entry_vectors'],
        endpoints['exit_vectors'],
        method=method
    )
    
    if len(geometric_shoreline) == 0:
        return {
            'shoreline': np.array([]),
            'confidence': 0.0,
            'method_used': 'failed_interpolation',
            'dem_influence': 0.0,
            'warning': 'Geometric interpolation failed'
        }
    
    final_shoreline = geometric_shoreline
    dem_influence = 0.0

    dem_subset = _subset_dem_contour_to_gap(dem_contour, gap_region) if dem_contour is not None else None
    if dem_subset is not None and len(dem_subset) > 0:
        final_shoreline = _fuse_with_dem_contour(
            geometric_shoreline, dem_subset, dem_weight
        )
        dem_influence = float(np.clip(dem_weight, 0.0, 0.8))

    confidence = _compute_geometry_confidence(
        endpoints, final_shoreline, dem_subset, dem_weight
    )

    stitched_shoreline = _stitch_shoreline_with_support(endpoints, final_shoreline)

    return {
        'shoreline': stitched_shoreline,
        'confidence': confidence,
        'method_used': method,
        'dem_influence': dem_influence,
        'endpoints': endpoints,
        'gap_span_pixels': float(np.linalg.norm(final_shoreline[0] - final_shoreline[-1])),
    }


def _stitch_shoreline_with_support(endpoints, shoreline):
    shoreline = np.asarray(shoreline, dtype=float)
    if len(shoreline) == 0:
        return shoreline

    pieces = []
    entry_support = np.asarray(endpoints.get('entry_support', []), dtype=float)
    if entry_support.ndim == 2 and len(entry_support) > 0:
        order = np.argsort(np.linalg.norm(entry_support - shoreline[0], axis=1))[::-1]
        pieces.append(entry_support[order])

    pieces.append(shoreline)

    exit_support = np.asarray(endpoints.get('exit_support', []), dtype=float)
    if exit_support.ndim == 2 and len(exit_support) > 0:
        order = np.argsort(np.linalg.norm(exit_support - shoreline[-1], axis=1))
        pieces.append(exit_support[order])

    stitched = np.vstack([piece for piece in pieces if len(piece) > 0])
    if len(stitched) < 2:
        return shoreline

    dedup = np.ones(len(stitched), dtype=bool)
    dedup[1:] = np.any(np.abs(np.diff(stitched, axis=0)) > 1e-6, axis=1)
    return stitched[dedup]


def _fuse_with_dem_contour(geometric_shoreline, dem_contour, weight):
    """
    Fuse geometric shoreline with DEM-derived contour.
    
    Uses weighted averaging where the weight determines how much
    the DEM influences the final shoreline position.
    """
    if weight <= 0:
        return geometric_shoreline

    weight = float(np.clip(weight, 0.0, 0.8))
    fused = np.zeros_like(geometric_shoreline)

    for i, point in enumerate(geometric_shoreline):
        dists = np.linalg.norm(dem_contour - point, axis=1)
        nearest_idx = np.argmin(dists)
        nearest_dem = dem_contour[nearest_idx]

        fused[i] = (1 - weight) * point + weight * nearest_dem

    return fused


def _compute_geometry_confidence(endpoints, shoreline, dem_contour, dem_weight):
    """
    Compute confidence score based on geometric quality.
    
    Factors:
    - Number and quality of endpoints
    - Smoothness of interpolated curve
    - Agreement with DEM contour
    """
    confidence = 0.85

    entry_support = endpoints.get('entry_support', endpoints.get('entry_points', []))
    exit_support = endpoints.get('exit_support', endpoints.get('exit_points', []))
    if len(entry_support) < 3:
        confidence *= 0.85
    if len(exit_support) < 3:
        confidence *= 0.85

    if len(shoreline) >= 3:
        segments = np.diff(shoreline, axis=0)
        norms = np.linalg.norm(segments, axis=1)
        valid = norms > 1e-6
        if np.count_nonzero(valid) >= 2:
            unit = segments[valid] / norms[valid, np.newaxis]
            turn = np.einsum("ij,ij->i", unit[:-1], unit[1:])
            turn = np.clip(turn, -1.0, 1.0)
            mean_turn_angle = float(np.mean(np.arccos(turn)))
            if mean_turn_angle > np.deg2rad(30.0):
                confidence *= 0.75
            elif mean_turn_angle > np.deg2rad(15.0):
                confidence *= 0.9

    if dem_contour is not None and len(dem_contour) > 0 and dem_weight > 0:
        distances = [
            float(np.min(np.linalg.norm(dem_contour - point, axis=1)))
            for point in shoreline
        ]
        avg_distance = float(np.mean(distances))
        if avg_distance > 10:
            confidence *= 0.6
        elif avg_distance > 5:
            confidence *= 0.8

    return float(np.clip(confidence, 0.0, 1.0))


def _prepare_direction(vector, fallback_direction):
    """Return a unit vector aligned with the preferred interpolation direction."""
    fallback_direction = np.asarray(fallback_direction, dtype=float)
    fallback_norm = np.linalg.norm(fallback_direction)
    if fallback_norm < 1e-6:
        return np.array([0.0, 1.0], dtype=float)
    fallback_unit = fallback_direction / fallback_norm

    if vector is None:
        return fallback_unit

    vector = np.asarray(vector, dtype=float)
    norm = np.linalg.norm(vector)
    if norm < 1e-6:
        return fallback_unit

    unit = vector / norm
    if np.dot(unit, fallback_unit) < 0:
        unit = -unit
    return unit


def _prepare_tangent(vector, fallback_direction):
    """Return a scaled tangent suitable for Hermite interpolation."""
    fallback_direction = np.asarray(fallback_direction, dtype=float)
    span = float(np.linalg.norm(fallback_direction))
    if span < 1e-6:
        return np.array([0.0, 0.0], dtype=float)
    direction = _prepare_direction(vector, fallback_direction)
    return direction * max(span * 0.35, 1.0)


def _subset_dem_contour_to_gap(dem_contour, gap_region, margin=20):
    """Keep only the DEM contour segment spatially relevant to the current gap."""
    if dem_contour is None or len(dem_contour) == 0:
        return np.array([])

    coords = np.column_stack(np.where(gap_region))
    if len(coords) == 0:
        return np.asarray(dem_contour, dtype=float)

    min_row = max(int(coords[:, 0].min()) - margin, 0)
    max_row = int(coords[:, 0].max()) + margin
    min_col = max(int(coords[:, 1].min()) - margin, 0)
    max_col = int(coords[:, 1].max()) + margin

    dem_contour = np.asarray(dem_contour, dtype=float)
    keep = (
        (dem_contour[:, 0] >= min_row)
        & (dem_contour[:, 0] <= max_row)
        & (dem_contour[:, 1] >= min_col)
        & (dem_contour[:, 1] <= max_col)
    )
    subset = dem_contour[keep]
    return subset if len(subset) >= 2 else dem_contour
