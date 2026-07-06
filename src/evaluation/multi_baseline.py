from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from skimage.filters import threshold_otsu
from skimage import measure, morphology
import shapely
from shapely.geometry import GeometryCollection, LineString, MultiLineString

from src.config.config import DEFAULT_SHORELINE_REFINEMENT_CONFIG
from src.evaluation.transect_metrics import (
    calculate_transect_intersections,
    calculate_validation_metrics,
)
from src.io.save_vector import shorelines_to_geodataframe
from src.postprocess.smooth import refine_shorelines


@dataclass(frozen=True)
class BaselineResult:
    key: str
    label: str
    family: str
    postprocess_level: str
    eligible_for_consensus: bool
    threshold: float
    threshold_mode: str
    result: dict


def _line_geometries_from_result(result, profile):
    gdf = shorelines_to_geodataframe(result.get("shorelines", []), profile)
    if gdf.empty:
        return []
    return [geom for geom in gdf.geometry if geom is not None and not geom.is_empty and geom.length > 0]


def _flatten_lines(geom):
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, LineString):
        return [geom]
    if isinstance(geom, MultiLineString):
        return [line for line in geom.geoms if not line.is_empty and line.length > 0]
    if isinstance(geom, GeometryCollection):
        parts = []
        for item in geom.geoms:
            parts.extend(_flatten_lines(item))
        return parts
    return []


def union_line_from_result(result, profile):
    line_geoms = _line_geometries_from_result(result, profile)
    if not line_geoms:
        return None
    return shapely.union_all(line_geoms)


def _segment_lengths_m(result, profile):
    geom = union_line_from_result(result, profile)
    if geom is None or geom.is_empty:
        return []
    return [float(line.length) for line in _flatten_lines(geom)]


def compute_awei_nsh(green, nir, swir):
    green = np.asarray(green, dtype=np.float32)
    nir = np.asarray(nir, dtype=np.float32)
    swir = np.asarray(swir, dtype=np.float32)
    return (4.0 * (green - swir) - (0.25 * nir + 2.75 * swir)).astype(np.float32)


def _valid_index_values(index_field, clear_mask, nodata_mask):
    valid_mask = np.asarray(clear_mask, dtype=bool) & (~np.asarray(nodata_mask, dtype=bool))
    values = np.asarray(index_field, dtype=np.float32)[valid_mask]
    values = values[np.isfinite(values)]
    return values


def _resolve_threshold(index_field, clear_mask, nodata_mask, threshold_mode, fixed_threshold=None):
    if threshold_mode == "fixed":
        if fixed_threshold is None:
            raise ValueError("fixed_threshold is required when threshold_mode='fixed'")
        return float(fixed_threshold)
    if threshold_mode != "otsu":
        raise ValueError(f"Unsupported threshold mode: {threshold_mode}")

    values = _valid_index_values(index_field, clear_mask, nodata_mask)
    if values.size == 0:
        return 0.0
    if np.allclose(values, values[0]):
        return float(values[0])
    return float(threshold_otsu(values))


def _index_to_probability(index_field, threshold):
    field = np.asarray(index_field, dtype=np.float32)
    lower = float(np.nanpercentile(field[np.isfinite(field)], 5)) if np.isfinite(field).any() else -1.0
    upper = float(np.nanpercentile(field[np.isfinite(field)], 95)) if np.isfinite(field).any() else 1.0
    scale = max((upper - lower) * 0.5, 1e-3)
    pseudo_prob = 0.5 + (field - float(threshold)) / (2.0 * scale)
    return np.clip(pseudo_prob, 0.0, 1.0).astype(np.float32)


def _build_index_scene_inputs(scene_inputs, index_field, threshold):
    pseudo_prob = _index_to_probability(index_field, threshold)
    baseline_scene_inputs = dict(scene_inputs)
    baseline_scene_inputs["prob"] = pseudo_prob
    baseline_scene_inputs["prob_observed"] = pseudo_prob.copy()
    land_mask = np.asarray(scene_inputs.get("land_mask"), dtype=bool).copy()
    valid_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool) & (~np.asarray(scene_inputs.get("nodata_mask"), dtype=bool))
    land_mask |= valid_mask & (np.asarray(index_field, dtype=np.float32) < float(threshold))
    baseline_scene_inputs["land_mask"] = land_mask
    return baseline_scene_inputs


def _keep_border_connected_water(mask, border_width=2, min_size=64):
    mask = np.asarray(mask, dtype=bool)
    if not np.any(mask):
        return mask

    labels = measure.label(mask, connectivity=2)
    if labels.max() == 0:
        return mask

    border_mask = np.zeros_like(mask, dtype=bool)
    border_mask[:border_width, :] = True
    border_mask[-border_width:, :] = True
    border_mask[:, :border_width] = True
    border_mask[:, -border_width:] = True

    border_labels = labels[border_mask]
    border_counts = np.bincount(border_labels.ravel(), minlength=labels.max() + 1)
    border_counts[0] = 0
    areas = np.bincount(labels.ravel(), minlength=labels.max() + 1)
    areas[0] = 0

    keep_labels = np.where((border_counts > 0) & (areas >= int(min_size)))[0]
    if keep_labels.size == 0 and areas.max() > 0:
        keep_labels = np.array([int(np.argmax(areas))], dtype=int)
    return np.isin(labels, keep_labels)


def _extract_binary_contours(binary_mask, *, clear_mask, nodata_mask, min_object_size=64, min_points=24):
    valid_mask = np.asarray(clear_mask, dtype=bool) & (~np.asarray(nodata_mask, dtype=bool))
    water_mask = np.asarray(binary_mask, dtype=bool) & valid_mask
    if not np.any(water_mask):
        return []

    water_mask = morphology.binary_closing(water_mask, morphology.disk(1))
    water_mask = morphology.remove_small_objects(water_mask, min_size=int(min_object_size))
    water_mask = morphology.remove_small_holes(water_mask, area_threshold=int(min_object_size))
    water_mask = _keep_border_connected_water(water_mask, min_size=min_object_size)
    if not np.any(water_mask):
        return []

    contour_source = water_mask.astype(np.float32)
    contours = measure.find_contours(contour_source, 0.5)
    shorelines = []
    for contour in contours:
        coords = contour[:, ::-1].astype(np.float32)
        if coords.shape[0] < int(min_points):
            continue
        rows = np.clip(np.rint(coords[:, 1]).astype(int), 0, water_mask.shape[0] - 1)
        cols = np.clip(np.rint(coords[:, 0]).astype(int), 0, water_mask.shape[1] - 1)
        support_ratio = float(np.mean(valid_mask[rows, cols]))
        if support_ratio < 0.90:
            continue
        shorelines.append(coords)

    shorelines.sort(key=lambda item: item.shape[0], reverse=True)
    return shorelines


def _apply_matched_refinement(shorelines, profile):
    config = DEFAULT_SHORELINE_REFINEMENT_CONFIG
    refinement = refine_shorelines(
        shorelines,
        profile=profile,
        cloud_mask=None,
        simplify_tolerance_px=config.get("simplify_tolerance_px", 1.5),
        smoothing_sigma=config.get("smoothing_sigma", 1.25),
        min_points=config.get("min_points", 16),
        min_output_points=config.get("min_output_points", 8),
        max_join_gap_m=config.get("max_join_gap_m", 180.0),
        max_join_angle_deg=config.get("max_join_angle_deg", 75.0),
        min_cloud_bridge_ratio=0.0,
        bridge_step_px=config.get("bridge_step_px", 1.0),
    )
    return refinement


def extract_index_baseline(
    scene_inputs,
    *,
    key,
    label,
    index_field,
    threshold_mode="otsu",
    fixed_threshold=None,
    matched_refine=False,
):
    threshold = _resolve_threshold(
        index_field,
        scene_inputs.get("clear_mask"),
        scene_inputs.get("nodata_mask"),
        threshold_mode,
        fixed_threshold=fixed_threshold,
    )
    binary_water = np.asarray(index_field, dtype=np.float32) >= float(threshold)
    shorelines = _extract_binary_contours(
        binary_water,
        clear_mask=scene_inputs.get("clear_mask"),
        nodata_mask=scene_inputs.get("nodata_mask"),
    )
    refinement_metadata = None
    if matched_refine:
        refinement = _apply_matched_refinement(shorelines, scene_inputs.get("profile"))
        shorelines = refinement["shorelines"]
        refinement_metadata = refinement["metadata"]
    pseudo_prob = _index_to_probability(index_field, threshold)
    family = "matched_binary_contour" if matched_refine else "independent_binary_contour"
    postprocess_level = "matched_refine" if matched_refine else "raw"
    result = {
        "method": key,
        "shorelines": shorelines,
        "display_field": pseudo_prob,
        "display_label": label,
        "display_range": (0.0, 1.0),
        "title": f"{label} baseline",
        "postprocess": {},
    }
    postprocess = dict(result.get("postprocess") or {})
    postprocess["baseline_threshold"] = {
        "threshold": float(threshold),
        "mode": threshold_mode,
    }
    postprocess["baseline_extractor"] = {
        "family": family,
        "description": (
            "binary threshold mask followed by light morphological cleanup and direct contour tracing"
            if not matched_refine
            else "binary threshold mask followed by light morphological cleanup, direct contour tracing, and matched geometric refinement"
        ),
        "uses_temporal_guide": False,
        "uses_tidal_correction": False,
        "uses_proposed_cloud_detour_regularization": False,
        "uses_probability_field": False,
        "uses_topology_pruning": False,
        "postprocess_level": postprocess_level,
    }
    if refinement_metadata is not None:
        postprocess["matched_refinement"] = refinement_metadata
    result["postprocess"] = postprocess
    return BaselineResult(
        key=key,
        label=label,
        family=family,
        postprocess_level=postprocess_level,
        eligible_for_consensus=not matched_refine,
        threshold=float(threshold),
        threshold_mode=threshold_mode,
        result=result,
    )


def build_multi_baseline_results(scene_inputs):
    ndwi = np.asarray(scene_inputs["ndwi"], dtype=np.float32)
    mndwi = np.asarray(scene_inputs["mndwi"], dtype=np.float32)
    awei = compute_awei_nsh(scene_inputs["b03"], scene_inputs["nir"], scene_inputs["swir"])

    return [
        extract_index_baseline(
            scene_inputs,
            key="ndwi_otsu",
            label="NDWI-Otsu baseline",
            index_field=ndwi,
            threshold_mode="otsu",
        ),
        extract_index_baseline(
            scene_inputs,
            key="mndwi_otsu",
            label="MNDWI-Otsu baseline",
            index_field=mndwi,
            threshold_mode="otsu",
        ),
        extract_index_baseline(
            scene_inputs,
            key="mndwi_otsu_matched_refine",
            label="MNDWI-Otsu matched-refine baseline",
            index_field=mndwi,
            threshold_mode="otsu",
            matched_refine=True,
        ),
        extract_index_baseline(
            scene_inputs,
            key="mndwi_fixed_zero",
            label="MNDWI fixed-0 baseline",
            index_field=mndwi,
            threshold_mode="fixed",
            fixed_threshold=0.0,
        ),
        extract_index_baseline(
            scene_inputs,
            key="awei_otsu",
            label="AWEI-Otsu baseline",
            index_field=awei,
            threshold_mode="otsu",
        ),
        extract_index_baseline(
            scene_inputs,
            key="awei_otsu_matched_refine",
            label="AWEI-Otsu matched-refine baseline",
            index_field=awei,
            threshold_mode="otsu",
            matched_refine=True,
        ),
    ]


def _median_ignore_nan(values):
    values = np.asarray(values, dtype=np.float64)
    values = values[np.isfinite(values)]
    if values.size == 0:
        return np.nan
    return float(np.median(values))


def compute_multi_baseline_agreement(candidate_result, baseline_results, *, profile, transects_gdf):
    candidate_geom = union_line_from_result(candidate_result, profile)
    if candidate_geom is None:
        return {"available": False, "reason": "Candidate shoreline is empty."}
    if not baseline_results:
        return {"available": False, "reason": "No baseline shorelines were provided."}

    all_rows = []
    usable_payloads = []
    metric_payloads = []
    for baseline in baseline_results:
        geom = union_line_from_result(baseline.result, profile)
        if geom is None:
            all_rows.append(
                {
                    "method": baseline.label,
                    "method_key": baseline.key,
                    "method_family": baseline.family,
                    "postprocess_level": baseline.postprocess_level,
                    "threshold": float(baseline.threshold),
                    "threshold_mode": baseline.threshold_mode,
                    "segment_count": 0,
                    "transect_hit_pct": 0.0,
                    "mean_distance_to_consensus_m": np.nan,
                    "within_10m_pct": 0.0,
                    "within_20m_pct": 0.0,
                    "within_30m_pct": 0.0,
                    "length_km": 0.0,
                    "usable_for_consensus": False,
                    "consensus_exclusion_reason": "empty_geometry",
                }
            )
            continue
        distances = calculate_transect_intersections(transects_gdf, geom)
        distance_array = np.asarray(distances, dtype=np.float64)
        hit_count = int(np.count_nonzero(np.isfinite(distance_array)))
        hit_pct = 100.0 * hit_count / max(len(transects_gdf), 1)
        lengths = _segment_lengths_m(baseline.result, profile)
        total_length_km = float(np.sum(lengths) / 1000.0) if lengths else 0.0
        usable = bool(hit_pct >= 50.0 and hit_count >= max(20, int(0.5 * len(transects_gdf))))
        exclusion_reason = None if usable else "insufficient_transect_overlap"
        all_rows.append(
            {
                "method": baseline.label,
                "method_key": baseline.key,
                "method_family": baseline.family,
                "postprocess_level": baseline.postprocess_level,
                "threshold": float(baseline.threshold),
                "threshold_mode": baseline.threshold_mode,
                "segment_count": int(len(lengths)),
                "transect_hit_pct": float(hit_pct),
                "mean_distance_to_consensus_m": np.nan,
                "within_10m_pct": 0.0,
                "within_20m_pct": 0.0,
                "within_30m_pct": 0.0,
                "length_km": total_length_km,
                "usable_for_consensus": bool(usable and baseline.eligible_for_consensus),
                "consensus_exclusion_reason": (
                    exclusion_reason
                    if not usable
                    else (None if baseline.eligible_for_consensus else "excluded_matched_baseline_tier")
                ),
            }
        )
        metric_payloads.append((baseline, distance_array, len(all_rows) - 1))
        if usable and baseline.eligible_for_consensus:
            usable_payloads.append((baseline, geom, distances, distance_array, len(all_rows) - 1))

    if len(usable_payloads) < 2:
        return {
            "available": False,
            "reason": "Fewer than two baselines had enough transect overlap to define a stable consensus.",
            "rows": all_rows,
        }

    consensus = np.nanmedian(np.vstack([item[3] for item in usable_payloads]), axis=0)
    candidate_distances = calculate_transect_intersections(transects_gdf, candidate_geom)
    consensus_metrics = calculate_validation_metrics(
        np.asarray(candidate_distances, dtype=np.float64),
        consensus,
    )
    candidate_distance_array = np.asarray(candidate_distances, dtype=np.float64)
    candidate_valid = np.isfinite(candidate_distance_array) & np.isfinite(consensus)
    candidate_lengths = _segment_lengths_m(candidate_result, profile)
    candidate_total_length_km = float(np.sum(candidate_lengths) / 1000.0) if candidate_lengths else 0.0

    baseline_lengths_km = []
    for baseline, geom, distances, distance_array, row_idx in usable_payloads:
        baseline_lengths_km.append(all_rows[row_idx]["length_km"])

    for baseline, distance_array, row_idx in metric_payloads:
        metrics = calculate_validation_metrics(
            distance_array,
            consensus,
        )
        all_rows[row_idx]["mean_distance_to_consensus_m"] = float(metrics["MAE_m"])
        all_rows[row_idx]["within_10m_pct"] = float(metrics["Within_10m_Percent"])
        valid = np.isfinite(distance_array) & np.isfinite(consensus)
        if np.any(valid):
            all_rows[row_idx]["within_20m_pct"] = float(np.mean(np.abs(distance_array[valid] - consensus[valid]) <= 20.0) * 100.0)
            all_rows[row_idx]["within_30m_pct"] = float(np.mean(np.abs(distance_array[valid] - consensus[valid]) <= 30.0) * 100.0)
        else:
            all_rows[row_idx]["within_20m_pct"] = np.nan
            all_rows[row_idx]["within_30m_pct"] = np.nan

    consensus_length_km = _median_ignore_nan(baseline_lengths_km)
    all_rows.append(
        {
            "method": "Proposed full pipeline",
            "method_key": "proposed_full_pipeline",
            "method_family": "proposed_full_pipeline",
            "postprocess_level": "full_pipeline",
            "threshold": np.nan,
            "threshold_mode": "n/a",
            "segment_count": int(
                sum(
                    1
                    for segment in candidate_result.get("shorelines", []) or []
                    if np.asarray(segment).ndim == 2 and np.asarray(segment).shape[0] >= 2
                )
            ),
            "transect_hit_pct": 100.0 * consensus_metrics["N"] / max(len(transects_gdf), 1),
            "mean_distance_to_consensus_m": float(consensus_metrics["MAE_m"]),
            "within_10m_pct": float(consensus_metrics["Within_10m_Percent"]),
            "within_20m_pct": float(np.mean(np.abs(candidate_distance_array[candidate_valid] - consensus[candidate_valid]) <= 20.0) * 100.0) if np.any(candidate_valid) else np.nan,
            "within_30m_pct": float(np.mean(np.abs(candidate_distance_array[candidate_valid] - consensus[candidate_valid]) <= 30.0) * 100.0) if np.any(candidate_valid) else np.nan,
            "length_km": candidate_total_length_km,
            "usable_for_consensus": False,
            "consensus_exclusion_reason": "candidate_not_in_consensus",
        }
    )

    for row in all_rows:
        if np.isfinite(consensus_length_km) and consensus_length_km > 0.0:
            row["length_ratio_to_consensus"] = float(row["length_km"] / consensus_length_km)
        else:
            row["length_ratio_to_consensus"] = np.nan

    return {
        "available": True,
        "baseline_count": int(len(usable_payloads)),
        "candidate_baseline_count": int(len(baseline_results)),
        "excluded_for_overlap_count": int(
            sum(1 for row in all_rows if row.get("consensus_exclusion_reason") == "insufficient_transect_overlap")
        ),
        "excluded_for_tier_count": int(
            sum(1 for row in all_rows if row.get("consensus_exclusion_reason") == "excluded_matched_baseline_tier")
        ),
        "consensus_length_km": consensus_length_km,
        "rows": all_rows,
    }
