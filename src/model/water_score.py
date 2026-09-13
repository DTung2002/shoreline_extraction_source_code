import numpy as np


def sigmoid(x):
    return 1 / (1 + np.exp(-x))


def compute_slope_logit_penalty(
    slope,
    elevation=None,
    weight=0.0,
    slope_threshold_deg=18.0,
    elevation_threshold_m=8.0,
    max_penalty=4.0,
    slope_in_degrees=False,
):
    """Compute an optional topographic penalty for high, steep terrain."""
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


def compute_awei_water_score(
    awei,
    threshold=0.0,
    scale=12.0,
    slope_penalty=None,
):
    """Map AWEI to a bounded water score for downstream geometry operations.

    The shoreline decision remains the AWEI threshold: without a terrain
    penalty, ``score >= 0.5`` is exactly equivalent to ``AWEI >= threshold``.
    The bounded score is a numerical representation of AWEI evidence, not a
    calibrated class likelihood.
    """
    awei = np.asarray(awei, dtype=np.float32)
    logit = float(scale) * (awei - float(threshold))
    if slope_penalty is not None:
        logit -= np.asarray(slope_penalty, dtype=np.float32)
    return np.asarray(sigmoid(logit), dtype=np.float32)
