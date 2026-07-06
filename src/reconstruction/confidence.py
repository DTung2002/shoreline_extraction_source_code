"""
Confidence scoring for single-temporal shoreline reconstruction.
"""

import numpy as np


SEVERE_FLAG_PREFIXES = (
    "large gap",
    "failed",
    "dem contour mismatch",
    "no geometry",
    "low confidence",
)
INFO_FLAG_PREFIXES = (
    "flat terrain",
    "multiple gaps",
    "weak entry endpoints",
    "weak exit endpoints",
)


def _is_severe_flag(flag):
    normalized = str(flag).strip().lower()
    return any(normalized.startswith(prefix) for prefix in SEVERE_FLAG_PREFIXES)


def _split_flag_severity(flags):
    severe_flags = []
    info_flags = []
    for flag in flags:
        if _is_severe_flag(flag):
            severe_flags.append(flag)
        else:
            info_flags.append(flag)
    return severe_flags, info_flags


def compute_reconstruction_confidence(
    gap_info,
    geometry_result,
    dem_validation=None,
    tide_info=None,
    slope_data=None,
    weights=None,
):
    """
    Compute the overall reconstruction confidence as a weighted geometric mean.
    """
    weights_used = {
        'gap': 0.25,
        'geometry': 0.30,
        'dem': 0.20,
        'tide': 0.15,
        'slope': 0.10,
    }
    if weights is not None:
        weights_used.update(weights)

    flags = []
    components = {
        'gap': _compute_gap_score(gap_info, flags),
        'geometry': _compute_geometry_score(geometry_result, flags),
        'dem': _compute_dem_score(dem_validation, flags),
        'tide': _compute_tide_score(tide_info, flags),
        'slope': _compute_slope_score(slope_data, geometry_result, flags),
    }

    confidence = 1.0
    for key, weight in weights_used.items():
        confidence *= float(np.clip(components.get(key, 0.5), 1e-3, 1.0)) ** float(weight)
    confidence = float(np.clip(confidence, 0.0, 1.0))

    severe_flags, info_flags = _split_flag_severity(flags)

    return {
        'confidence': confidence,
        'components': components,
        'flags': flags,
        'severe_flags': severe_flags,
        'info_flags': info_flags,
        'high_uncertainty': confidence < 0.4 or len(severe_flags) > 0,
        'weights_used': weights_used,
    }


def _compute_gap_score(gap_info, flags):
    if gap_info is None or 'gap_sizes' not in gap_info:
        return 0.5

    gap_sizes = np.asarray(gap_info['gap_sizes'], dtype=float)
    if gap_sizes.size == 0:
        return 1.0

    max_gap_m = float(np.max(gap_sizes) * 10.0)
    if max_gap_m < 100:
        score = 0.9
    elif max_gap_m < 200:
        score = 0.75
    elif max_gap_m < 300:
        score = 0.6
    elif max_gap_m < 500:
        score = 0.4
    else:
        score = 0.2
        flags.append(f"Large gap detected: {max_gap_m:.0f}m (>500m threshold)")

    if gap_sizes.size > 3:
        score *= 0.9
        flags.append(f"Multiple gaps detected: {gap_sizes.size}")
    return float(np.clip(score, 0.0, 1.0))


def _compute_geometry_score(geometry_result, flags):
    if geometry_result is None:
        flags.append("No geometry result available")
        return 0.0

    shoreline = np.asarray(geometry_result.get('shoreline', np.array([])), dtype=float)
    if shoreline.size == 0:
        flags.append("Failed to generate shoreline candidate")
        return 0.0

    score = float(np.clip(geometry_result.get('confidence', 0.5), 0.0, 1.0))
    if 'warning' in geometry_result:
        flags.append(f"Geometry warning: {geometry_result['warning']}")
        score *= 0.7

    endpoints = geometry_result.get('endpoints', {})
    num_entry = len(endpoints.get('entry_support', endpoints.get('entry_points', [])))
    num_exit = len(endpoints.get('exit_support', endpoints.get('exit_points', [])))

    if num_entry < 2:
        flags.append(f"Weak entry endpoints: only {num_entry} points")
        score *= 0.8
    if num_exit < 2:
        flags.append(f"Weak exit endpoints: only {num_exit} points")
        score *= 0.8
    return float(np.clip(score, 0.0, 1.0))


def _compute_dem_score(dem_validation, flags):
    if dem_validation is None:
        return 0.5

    score = float(np.clip(dem_validation.get('agreement_score', 0.5), 0.0, 1.0))
    if not dem_validation.get('valid', False):
        flags.append(
            f"DEM contour mismatch: avg distance {dem_validation.get('avg_distance', 0):.1f} pixels"
        )
        score *= 0.6
    return float(np.clip(score, 0.0, 1.0))


def _compute_tide_score(tide_info, flags):
    if tide_info is None:
        return 0.5

    if not tide_info.get('valid', False):
        warning = tide_info.get('warning', 'Invalid tide data')
        flags.append(f"Tide warning: {warning}")
        return 0.3
    return 0.8


def _compute_slope_score(slope_data, geometry_result, flags):
    if slope_data is None or geometry_result is None:
        return 0.5

    shoreline = np.asarray(geometry_result.get('shoreline', np.array([])), dtype=float)
    if shoreline.size == 0:
        return 0.5

    slope_values = []
    for point in shoreline:
        row = int(np.clip(round(point[0]), 0, slope_data.shape[0] - 1))
        col = int(np.clip(round(point[1]), 0, slope_data.shape[1] - 1))
        slope_values.append(float(slope_data[row, col]))

    avg_slope = float(np.mean(slope_values))
    if avg_slope > 0.2:
        return 0.9
    if avg_slope > 0.1:
        return 0.7
    if avg_slope > 0.05:
        return 0.5

    flags.append(f"Flat terrain: avg slope {avg_slope:.3f}")
    return 0.3


def create_confidence_map(confidence_result, gap_mask, image_shape):
    confidence_map = np.ones(image_shape, dtype=np.float32)
    overall_confidence = float(confidence_result['confidence'])
    gap_mask = np.asarray(gap_mask, dtype=bool)
    confidence_map[gap_mask] = overall_confidence

    if np.any(gap_mask):
        from scipy.ndimage import distance_transform_edt

        dist = distance_transform_edt(~gap_mask)
        transition_width = 10.0
        transition = (dist > 0) & (dist < transition_width)
        confidence_map[transition] = (
            overall_confidence
            + (1.0 - overall_confidence) * (dist[transition] / transition_width)
        )

    return confidence_map


def flag_high_uncertainty(confidence_result, custom_thresholds=None):
    thresholds = {
        'confidence': 0.4,
        'min_geometry': 0.3,
        'min_dem': 0.3,
    }
    if custom_thresholds is not None:
        thresholds.update(custom_thresholds)

    flags = confidence_result.get('flags', [])
    severe_flags = list(confidence_result.get('severe_flags', []))
    if not severe_flags:
        severe_flags, _ = _split_flag_severity(flags)

    high_uncertainty = (
        confidence_result.get('confidence', 0.0) < thresholds['confidence']
        or len(severe_flags) > 0
    )

    reasons = list(severe_flags)
    components = confidence_result.get('components', {})
    if components.get('geometry', 1.0) < thresholds['min_geometry']:
        high_uncertainty = True
        reasons.append("Very low geometry confidence")
    if components.get('dem', 1.0) < thresholds['min_dem']:
        high_uncertainty = True
        reasons.append("Poor DEM agreement")

    return {
        'high_uncertainty': high_uncertainty,
        'reasons': list(dict.fromkeys(reasons)),
    }


def compute_gap_width_meters(gap_mask, pixel_size=10):
    if not np.any(gap_mask):
        return 0.0

    from skimage import measure

    labels = measure.label(gap_mask, connectivity=2)
    max_width = 0.0
    for region in measure.regionprops(labels):
        width = float(
            max(region.major_axis_length, region.minor_axis_length, np.sqrt(max(region.area, 1)))
        )
        max_width = max(max_width, width * float(pixel_size))
    return max_width


def generate_confidence_report(confidence_result, gap_info, metadata=None):
    lines = ["=" * 60, "SHORELINE RECONSTRUCTION CONFIDENCE REPORT", "=" * 60]

    if metadata:
        if 'scene_id' in metadata:
            lines.append(f"Scene ID: {metadata['scene_id']}")
        if 'timestamp' in metadata:
            lines.append(f"Timestamp: {metadata['timestamp']}")
        if 'location' in metadata:
            lines.append(f"Location: {metadata['location']}")

    lines.append("")
    lines.append(f"Overall Confidence: {confidence_result['confidence']:.2f}")
    lines.append(f"High Uncertainty: {'YES' if confidence_result['high_uncertainty'] else 'NO'}")

    components = confidence_result.get('components', {})
    if components:
        lines.append("")
        lines.append("Component Scores:")
        for key, score in components.items():
            lines.append(f"  {key}: {score:.2f}")

    weights_used = confidence_result.get('weights_used', {})
    if weights_used:
        lines.append("")
        lines.append("Weights Used:")
        for key, weight in weights_used.items():
            lines.append(f"  {key}: {weight:.2f}")

    flags = confidence_result.get('flags', [])
    if flags:
        lines.append("")
        lines.append("Warning Flags:")
        for flag in flags:
            lines.append(f"  ! {flag}")

    if gap_info and 'gap_sizes' in gap_info:
        gap_sizes = np.asarray(gap_info['gap_sizes'], dtype=float)
        if gap_sizes.size > 0:
            lines.append("")
            lines.append("Gap Information:")
            lines.append(f"  Number of gaps: {gap_sizes.size}")
            lines.append(f"  Maximum gap width: {np.max(gap_sizes) * 10:.0f} m")
            lines.append(f"  Average gap width: {np.mean(gap_sizes) * 10:.0f} m")

    lines.append("")
    lines.append("=" * 60)
    return "\n".join(lines)
