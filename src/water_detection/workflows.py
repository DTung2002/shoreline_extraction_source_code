import numpy as np
from scipy.ndimage import distance_transform_edt

from src.config.config import (
    DEFAULT_CLOUD_EXCLUSION_BUFFER_PX,
    DEFAULT_COMPARISON_CLOUD_EDGE_FILTER,
    DEFAULT_COMPARISON_MIN_SHORELINE_LENGTH_PX,
    DEFAULT_COMPARISON_PRUNE_SIGMA,
    DEFAULT_MAX_SHORELINE_SEGMENTS,
    DEFAULT_UPSAMPLE,
    DEFAULT_WATER_SCORE_LEVEL,
)
from src.preprocessing.masking import inpaint_cloudy_water_score
from src.shoreline.levelset import extract_shoreline


def _valid_observation_mask(score_field, clear_mask, nodata_mask):
    return (
        np.asarray(clear_mask, dtype=bool)
        & (~np.asarray(nodata_mask, dtype=bool))
        & np.isfinite(score_field)
    )


def _prepare_water_score_field(scene_inputs, fill_masked=False):
    water_score = np.asarray(scene_inputs.get("water_score_observed", scene_inputs["water_score"]), dtype=np.float32).copy()
    nodata_mask = np.asarray(
        scene_inputs.get("nodata_mask", np.zeros_like(water_score, dtype=bool)),
        dtype=bool,
    )
    clear_mask = np.asarray(
        scene_inputs.get("clear_mask", np.ones_like(water_score, dtype=bool)),
        dtype=bool,
    )
    valid_mask = _valid_observation_mask(water_score, clear_mask, nodata_mask)
    water_score[~valid_mask] = 0.0
    if fill_masked and np.any(valid_mask):
        water_score = inpaint_cloudy_water_score(water_score, valid_mask)
    water_score[nodata_mask] = 0.0
    return np.clip(water_score, 0.0, 1.0).astype(np.float32)


def _build_exclusion_mask(scene_inputs, shape):
    exclusion_mask = np.zeros(shape, dtype=bool)
    if "clear_mask" in scene_inputs:
        exclusion_mask |= ~np.asarray(scene_inputs["clear_mask"], dtype=bool)
    if "nodata_mask" in scene_inputs:
        exclusion_mask |= np.asarray(scene_inputs["nodata_mask"], dtype=bool)
    return exclusion_mask


def _build_land_support_mask(scene_inputs, score_field, threshold):
    score_field = np.asarray(score_field, dtype=np.float32)
    nodata_mask = np.asarray(
        scene_inputs.get("nodata_mask", np.zeros_like(score_field, dtype=bool)),
        dtype=bool,
    )
    clear_mask = np.asarray(
        scene_inputs.get("clear_mask", np.ones_like(score_field, dtype=bool)),
        dtype=bool,
    )
    valid_mask = _valid_observation_mask(score_field, clear_mask, nodata_mask)
    land_support = np.asarray(
        scene_inputs.get("land_mask", np.zeros_like(score_field, dtype=bool)),
        dtype=bool,
    ).copy()
    land_support |= valid_mask & (score_field < float(threshold))
    awei_field = scene_inputs.get("awei_observed", scene_inputs.get("awei"))
    if awei_field is not None:
        awei_field = np.asarray(awei_field, dtype=np.float32)
        awei_threshold = float(scene_inputs.get("water_index_threshold", 0.0))
        land_support |= (
            valid_mask
            & np.isfinite(awei_field)
            & (awei_field <= awei_threshold)
        )
    land_support[nodata_mask] = False
    return land_support


def _cloud_exclusion_metadata(
    exclusion_mask,
    buffer_px=DEFAULT_CLOUD_EXCLUSION_BUFFER_PX,
    *,
    vertex_exclusion_enabled=True,
):
    exclusion_mask = np.asarray(exclusion_mask, dtype=bool)
    if not vertex_exclusion_enabled:
        return {
            "applied": False,
            "excluded_pixels": 0,
            "excluded_ratio": 0.0,
            "buffer_px": int(buffer_px),
            "vertex_exclusion_enabled": False,
            "reason": "masked pixels were inpainted for topology guidance, but shoreline vertices were not excluded",
        }
    total_pixels = int(exclusion_mask.size)
    excluded_pixels = int(np.count_nonzero(exclusion_mask))
    return {
        "applied": excluded_pixels > 0,
        "excluded_pixels": excluded_pixels,
        "excluded_ratio": float(excluded_pixels / max(total_pixels, 1)),
        "buffer_px": int(buffer_px),
        "vertex_exclusion_enabled": True,
    }


def _sample_field(field, coords):
    coords = np.asarray(coords, dtype=np.float32)
    cols = np.clip(np.rint(coords[:, 0]).astype(int), 0, field.shape[1] - 1)
    rows = np.clip(np.rint(coords[:, 1]).astype(int), 0, field.shape[0] - 1)
    return np.asarray(field)[rows, cols]


def _filter_cloud_edge_noise(shorelines, exclusion_mask, config=None):
    config = {**DEFAULT_COMPARISON_CLOUD_EDGE_FILTER, **(config or {})}
    if not config.get("enabled", True):
        return shorelines, {"applied": False, "dropped_segments": 0}

    exclusion_mask = np.asarray(exclusion_mask, dtype=bool)
    if not np.any(exclusion_mask):
        return shorelines, {"applied": False, "dropped_segments": 0}

    distance_to_exclusion = distance_transform_edt(~exclusion_mask)
    max_segment_points = int(config.get("max_segment_points", 180))
    edge_distance_px = float(config.get("edge_distance_px", 3.0))
    min_edge_ratio = float(config.get("min_edge_ratio", 0.45))

    kept = []
    dropped = 0
    for segment in shorelines or []:
        segment = np.asarray(segment, dtype=np.float32)
        if segment.ndim != 2 or segment.shape[0] < 2:
            continue
        edge_ratio = float(np.mean(_sample_field(distance_to_exclusion, segment) <= edge_distance_px))
        if segment.shape[0] <= max_segment_points and edge_ratio >= min_edge_ratio:
            dropped += 1
            continue
        kept.append(segment)

    return kept, {
        "applied": dropped > 0,
        "dropped_segments": int(dropped),
        "max_segment_points": max_segment_points,
        "edge_distance_px": edge_distance_px,
        "min_edge_ratio": min_edge_ratio,
    }


def run_awei_water_detection(
    scene_inputs,
    upsample=DEFAULT_UPSAMPLE,
    *,
    exclude_masked_vertices=True,
):
    water_score = _prepare_water_score_field(scene_inputs, fill_masked=False)
    extraction_water_score = _prepare_water_score_field(scene_inputs, fill_masked=True)
    exclusion_mask = (
        _build_exclusion_mask(scene_inputs, water_score.shape)
        if exclude_masked_vertices
        else np.zeros_like(water_score, dtype=bool)
    )
    shorelines = extract_shoreline(
        extraction_water_score,
        land_mask=_build_land_support_mask(
            scene_inputs,
            water_score,
            threshold=DEFAULT_WATER_SCORE_LEVEL,
        ),
        level=DEFAULT_WATER_SCORE_LEVEL,
        upsample=upsample,
        max_segments=DEFAULT_MAX_SHORELINE_SEGMENTS,
        min_length=DEFAULT_COMPARISON_MIN_SHORELINE_LENGTH_PX,
        prune_sigma=DEFAULT_COMPARISON_PRUNE_SIGMA,
        exclusion_mask=exclusion_mask,
        exclusion_buffer_px=DEFAULT_CLOUD_EXCLUSION_BUFFER_PX,
    )
    shorelines, cloud_edge_filter = _filter_cloud_edge_noise(shorelines, exclusion_mask)
    water_index_name = scene_inputs.get("water_index_name")
    display_label = (
        f"{water_index_name} Water Score Map"
        if water_index_name
        else "AWEI Water Score Map"
    )
    title = f"{water_index_name} Water-Index Workflow" if water_index_name else "AWEI Water-Index Workflow"
    return {
        "method": "awei",
        "shorelines": shorelines,
        "display_field": water_score,
        "display_label": display_label,
        "display_range": (0.0, 1.0),
        "title": title,
        "water_index_name": water_index_name or "AWEI_sh",
        "water_index_threshold": scene_inputs.get(
            "water_index_threshold",
            DEFAULT_WATER_SCORE_LEVEL,
        ),
        "postprocess": {
            "cloud_exclusion": _cloud_exclusion_metadata(
                exclusion_mask,
                vertex_exclusion_enabled=exclude_masked_vertices,
            ),
            "topology_fill": {
                "applied": bool(np.any(_build_exclusion_mask(scene_inputs, water_score.shape))),
                "purpose": (
                    "nearest-clear fill preserves contour topology before shoreline extraction; "
                    "vertex exclusion over masked pixels is configurable per workflow"
                ),
            },
            "cloud_edge_noise_filter": cloud_edge_filter,
        },
    }
