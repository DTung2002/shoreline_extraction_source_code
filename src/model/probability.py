import numpy as np


def sigmoid(x):
    return 1 / (1 + np.exp(-x))


def _to_reflectance(arr):
    arr = np.asarray(arr, dtype=np.float32)
    scale = 10000.0 if np.nanmax(arr) > 1.5 else 1.0
    return arr / scale


def compute_slope_logit_penalty(
    slope,
    elevation=None,
    weight=0.0,
    slope_threshold_deg=18.0,
    elevation_threshold_m=8.0,
    max_penalty=4.0,
    slope_in_degrees=False,
):
    """
    Compute an optional topographic penalty for high, steep terrain.

    The penalty suppresses mountain-shadow false positives by reducing the
    water logit only where both elevation and slope exceed coastal thresholds.
    """
    if slope is None or elevation is None or float(weight) <= 0.0:
        if slope is None:
            return None
        return np.zeros_like(np.asarray(slope, dtype=np.float32), dtype=np.float32)

    slope = np.asarray(slope, dtype=np.float32)
    elevation = np.asarray(elevation, dtype=np.float32)

    if not slope_in_degrees:
        slope = np.degrees(np.arctan(np.clip(slope, 0.0, None)))

    penalty = float(weight) * np.maximum(0.0, slope - float(slope_threshold_deg))
    penalty = np.clip(penalty, 0.0, float(max_penalty)).astype(np.float32)

    high_elevation_mask = np.isfinite(elevation) & (elevation > float(elevation_threshold_m))
    penalty[~high_elevation_mask] = 0.0
    return penalty


def compute_probability(
    water_index,
    mndwi=None,
    nir=None,
    swir=None,
    a=12.0,
    c=-0.5,
    slope=None,
    elevation=None,
    slope_penalty_weight=0.0,
    slope_threshold_deg=18.0,
    elevation_threshold_m=8.0,
    max_slope_penalty=4.0,
    slope_in_degrees=False,
    precomputed_slope_penalty=None,
):
    water_index = np.asarray(water_index, dtype=np.float32)
    if mndwi is None:
        primary_index = water_index
    else:
        primary_index = np.asarray(mndwi, dtype=np.float32)

    # MNDWI is the primary PROB core when available; NDWI remains a backward-compatible fallback.
    logit = float(a) * primary_index + float(c)

    if nir is not None:
        logit -= 1.5 * _to_reflectance(nir)
    if swir is not None:
        logit -= 1.0 * _to_reflectance(swir)

    slope_penalty = precomputed_slope_penalty
    if slope_penalty is None:
        slope_penalty = compute_slope_logit_penalty(
            slope,
            elevation=elevation,
            weight=slope_penalty_weight,
            slope_threshold_deg=slope_threshold_deg,
            elevation_threshold_m=elevation_threshold_m,
            max_penalty=max_slope_penalty,
            slope_in_degrees=slope_in_degrees,
        )
    if slope_penalty is not None:
        logit -= slope_penalty

    prob = sigmoid(logit)
    return np.asarray(prob, dtype=np.float32)
