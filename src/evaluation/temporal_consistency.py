from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from src.config.config import DEFAULT_AOI_GEOJSON, DEFAULT_TEMPORAL_REFERENCE_CONFIG
from src.evaluation.multi_baseline import build_multi_baseline_results
from src.evaluation.postprocessing_framework import (
    build_temporal_ablation_stages,
    prepare_validation_transects,
    union_line_from_result,
)
from src.evaluation.transect_metrics import calculate_transect_intersections
from src.water_detection import (
    infer_scene_id,
    infer_scene_timestamp,
    load_water_detection_scene,
    run_probability_water_detection,
)
from src.water_detection.orchestrator import _dilate_mask, _sample_mask_ratio_along_coords


@dataclass(frozen=True)
class TemporalSceneResult:
    safe_path: Path
    scene_id: str
    timestamp_utc: object
    scene_inputs: dict
    final_result: dict
    reference_scene_id: str | None
    transect_distances: np.ndarray
    cloud_flags: np.ndarray
    baseline_distances: dict


def _affine_values(transform):
    if transform is None:
        return None
    if all(hasattr(transform, attr) for attr in ("a", "b", "c", "d", "e", "f")):
        return (transform.a, transform.b, transform.c, transform.d, transform.e, transform.f)
    try:
        values = tuple(transform)
    except TypeError:
        return None
    return values[:6]


def _scene_grids_match(scene_inputs, reference_scene_inputs):
    profile = scene_inputs.get("profile", {})
    reference_profile = reference_scene_inputs.get("profile", {})
    if tuple(scene_inputs["prob"].shape) != tuple(reference_scene_inputs["prob"].shape):
        return False
    if str(profile.get("crs")) != str(reference_profile.get("crs")):
        return False
    transform_values = _affine_values(profile.get("transform"))
    reference_transform_values = _affine_values(reference_profile.get("transform"))
    if transform_values is None or reference_transform_values is None:
        return True
    return bool(np.allclose(transform_values, reference_transform_values, atol=1e-6, rtol=0.0))


def discover_temporal_scene_paths(target_safe_path, raw_dir, window_days=30):
    target_safe_path = Path(target_safe_path).resolve()
    target_timestamp = infer_scene_timestamp(target_safe_path)
    candidates = []
    for path in sorted(Path(raw_dir).glob("*.SAFE")):
        timestamp = infer_scene_timestamp(path)
        delta_days = abs((timestamp - target_timestamp).total_seconds()) / 86400.0
        if delta_days <= float(window_days):
            candidates.append(path)
    return candidates


def _load_scene_inputs(
    safe_path,
    *,
    disable_aoi,
    dem_path,
    slope_logit_config,
    datum_correction_config,
):
    return load_water_detection_scene(
        safe_path,
        geojson_aoi=None if disable_aoi else DEFAULT_AOI_GEOJSON,
        crop_window=None,
        dem_path=dem_path,
        topography_config=slope_logit_config,
        datum_correction_config=datum_correction_config,
    )


def _load_reference_result_for_scene(
    scene_path,
    candidate_paths,
    scene_inputs,
    *,
    disable_aoi,
    max_reference_tide_delta_m,
):
    scene_timestamp = infer_scene_timestamp(scene_path)
    best_path = None
    best_delta = None
    for candidate in candidate_paths:
        if Path(candidate).resolve() == Path(scene_path).resolve():
            continue
        delta = abs((infer_scene_timestamp(candidate) - scene_timestamp).total_seconds())
        if best_delta is None or delta < best_delta:
            best_delta = delta
            best_path = Path(candidate)
    if best_path is None:
        return None, None

    reference_scene_inputs = load_water_detection_scene(
        best_path,
        geojson_aoi=None if disable_aoi else DEFAULT_AOI_GEOJSON,
        crop_window=None,
        dem_path=None,
        topography_config={"enabled": False},
        datum_correction_config={"enabled": False},
        clear_mask_source="spectral",
    )
    if not _scene_grids_match(scene_inputs, reference_scene_inputs):
        return None, None

    reference_result = run_probability_water_detection(reference_scene_inputs)
    reference_metadata = {
        "safe_path": str(best_path),
        "scene_id": infer_scene_id(best_path),
        "max_reference_tide_delta_m": float(max_reference_tide_delta_m),
    }
    return reference_result, reference_metadata


def _transect_cloud_flags(transects_gdf, profile, clear_mask, cloud_buffer_px=12, cloud_ratio_threshold=0.10):
    clear_mask = np.asarray(clear_mask, dtype=bool)
    cloud_influence = _dilate_mask(~clear_mask, cloud_buffer_px)
    inverse_transform = ~profile["transform"]
    flags = []
    for _, row in transects_gdf.iterrows():
        geom = row.geometry
        pixel_coords = np.asarray(
            [inverse_transform * (float(x), float(y)) for x, y in geom.coords],
            dtype=np.float32,
        )
        cloud_ratio = _sample_mask_ratio_along_coords(cloud_influence, pixel_coords)
        flags.append(bool(cloud_ratio >= float(cloud_ratio_threshold)))
    return np.asarray(flags, dtype=bool)


def _pairwise_displacement_stats(left, right):
    left = np.asarray(left, dtype=np.float64)
    right = np.asarray(right, dtype=np.float64)
    valid = np.isfinite(left) & np.isfinite(right)
    if not np.any(valid):
        return {
            "valid_transects": 0,
            "median_abs_displacement_m": np.nan,
            "mae_m": np.nan,
            "p90_abs_displacement_m": np.nan,
            "p95_abs_displacement_m": np.nan,
            "outlier_rate_gt30_pct": np.nan,
            "outlier_rate_gt50_pct": np.nan,
            "outlier_rate_gt100_pct": np.nan,
        }
    abs_disp = np.abs(left[valid] - right[valid])
    return {
        "valid_transects": int(abs_disp.size),
        "median_abs_displacement_m": float(np.median(abs_disp)),
        "mae_m": float(np.mean(abs_disp)),
        "p90_abs_displacement_m": float(np.percentile(abs_disp, 90)),
        "p95_abs_displacement_m": float(np.percentile(abs_disp, 95)),
        "outlier_rate_gt30_pct": float(np.mean(abs_disp > 30.0) * 100.0),
        "outlier_rate_gt50_pct": float(np.mean(abs_disp > 50.0) * 100.0),
        "outlier_rate_gt100_pct": float(np.mean(abs_disp > 100.0) * 100.0),
    }


def _temporal_std_summary(distance_stack):
    stack = np.asarray(distance_stack, dtype=np.float64)
    if stack.ndim != 2 or stack.shape[0] < 2:
        return None, np.asarray([], dtype=np.float64), np.asarray([], dtype=np.int32)
    valid_counts = np.sum(np.isfinite(stack), axis=0).astype(np.int32)
    with np.errstate(invalid="ignore", divide="ignore"):
        transect_std = np.nanstd(stack, axis=0)
    transect_std = np.where(valid_counts >= 2, transect_std, np.nan)
    valid = np.isfinite(transect_std) & (valid_counts >= 2)
    values = transect_std[valid]
    if values.size == 0:
        return None, transect_std, valid_counts
    summary = {
        "transect_count": int(values.size),
        "transects_with_2plus_obs": int(np.count_nonzero(valid_counts >= 2)),
        "median_std_m": float(np.median(values)),
        "p90_std_m": float(np.percentile(values, 90)),
        "p95_std_m": float(np.percentile(values, 95)),
        "std_gt30_pct": float(np.mean(values > 30.0) * 100.0),
        "std_gt50_pct": float(np.mean(values > 50.0) * 100.0),
        "std_gt100_pct": float(np.mean(values > 100.0) * 100.0),
    }
    return summary, transect_std, valid_counts


def _zone_std_summary(transect_std, zone_mask):
    zone_mask = np.asarray(zone_mask, dtype=bool)
    values = np.asarray(transect_std, dtype=np.float64)[zone_mask]
    values = values[np.isfinite(values)]
    if values.size == 0:
        return {"transect_count": 0, "median_std_m": np.nan, "p90_std_m": np.nan, "p95_std_m": np.nan}
    return {
        "transect_count": int(values.size),
        "median_std_m": float(np.median(values)),
        "p90_std_m": float(np.percentile(values, 90)),
        "p95_std_m": float(np.percentile(values, 95)),
    }


def compute_temporal_consistency(
    *,
    target_safe_path,
    raw_dir,
    disable_aoi,
    dem_path,
    slope_logit_config,
    datum_correction_config,
    shoreline_refinement_config,
    transects_path,
    window_days=30,
    cloud_buffer_px=12,
    cloud_ratio_threshold=0.10,
    max_reference_tide_delta_m=DEFAULT_TEMPORAL_REFERENCE_CONFIG["max_reference_tide_delta_m"],
):
    scene_paths = discover_temporal_scene_paths(target_safe_path, raw_dir, window_days=window_days)
    if len(scene_paths) < 2:
        return {
            "available": False,
            "reason": f"Need at least 2 scenes within +/-{window_days} days for temporal consistency.",
        }

    target_scene_inputs = _load_scene_inputs(
        target_safe_path,
        disable_aoi=disable_aoi,
        dem_path=dem_path,
        slope_logit_config=slope_logit_config,
        datum_correction_config=datum_correction_config,
    )
    target_stages = build_temporal_ablation_stages(
        target_scene_inputs,
        safe_path=target_safe_path,
        temporal_reference_result=None,
        temporal_reference_metadata=None,
        datum_correction_config=datum_correction_config,
        shoreline_refinement_config=shoreline_refinement_config,
        max_reference_tide_delta_m=max_reference_tide_delta_m,
    )
    transects_gdf = prepare_validation_transects(
        target_scene_inputs["profile"],
        target_stages[0].result,
        transects_path=transects_path,
    )

    scene_results, transects_gdf, baseline_labels = collect_temporal_scene_results(
        target_safe_path=target_safe_path,
        raw_dir=raw_dir,
        disable_aoi=disable_aoi,
        dem_path=dem_path,
        slope_logit_config=slope_logit_config,
        datum_correction_config=datum_correction_config,
        shoreline_refinement_config=shoreline_refinement_config,
        transects_path=transects_path,
        window_days=window_days,
        cloud_buffer_px=cloud_buffer_px,
        cloud_ratio_threshold=cloud_ratio_threshold,
        max_reference_tide_delta_m=max_reference_tide_delta_m,
    )
    if len(scene_results) < 2:
        return {
            "available": False,
            "reason": "Temporal consistency could not be computed after grid and shoreline screening.",
        }

    proposed_stack = np.vstack([item.transect_distances for item in scene_results])
    proposed_summary, proposed_std, proposed_valid_counts = _temporal_std_summary(proposed_stack)
    if proposed_summary is None:
        return {
            "available": False,
            "reason": "Too few transects have at least two valid temporal observations for consistency analysis.",
        }

    cloud_frequency = np.mean(np.vstack([item.cloud_flags for item in scene_results]), axis=0)
    persistent_clear_mask = cloud_frequency == 0.0
    cloud_prone_mask = cloud_frequency > 0.0

    pairwise_rows = []
    for left, right in zip(scene_results[:-1], scene_results[1:]):
        stats = _pairwise_displacement_stats(left.transect_distances, right.transect_distances)
        pairwise_rows.append(
            {
                "scene_id_left": left.scene_id,
                "scene_id_right": right.scene_id,
                "date_left_utc": left.timestamp_utc.isoformat(),
                "date_right_utc": right.timestamp_utc.isoformat(),
                "delta_days": float((right.timestamp_utc - left.timestamp_utc).total_seconds() / 86400.0),
                **stats,
            }
        )

    method_rows = [
        {
            "method": "Proposed full pipeline",
            "method_key": "proposed_full_pipeline",
            **proposed_summary,
        }
    ]
    baseline_keys = sorted(set().union(*(item.baseline_distances.keys() for item in scene_results)))
    for baseline_key in baseline_keys:
        stacks = [item.baseline_distances.get(baseline_key) for item in scene_results]
        if any(stack is None for stack in stacks):
            continue
        summary, _, valid_counts = _temporal_std_summary(np.vstack(stacks))
        if summary is None:
            continue
        method_rows.append(
            {
                "method": baseline_labels.get(baseline_key, baseline_key),
                "method_key": baseline_key,
                "transects_with_2plus_obs": int(np.count_nonzero(valid_counts >= 2)),
                **summary,
            }
        )

    return {
        "available": True,
        "scene_count": int(len(scene_results)),
        "window_days": int(window_days),
        "transect_count": int(len(transects_gdf)),
        "scene_rows": [
            {
                "scene_id": item.scene_id,
                "timestamp_utc": item.timestamp_utc.isoformat(),
                "clear_ratio": float(np.mean(item.scene_inputs["clear_mask"])),
                "reference_scene_id": item.reference_scene_id,
            }
            for item in scene_results
        ],
        "pairwise_rows": pairwise_rows,
        "method_rows": method_rows,
        "proposed_summary": proposed_summary,
        "proposed_valid_overlap_transects": int(np.count_nonzero(proposed_valid_counts >= 2)),
        "zone_rows": [
            {
                "zone": "persistent_clear",
                **_zone_std_summary(proposed_std, persistent_clear_mask),
            },
            {
                "zone": "cloud_prone",
                **_zone_std_summary(proposed_std, cloud_prone_mask),
            },
        ],
    }


def collect_temporal_scene_results(
    *,
    target_safe_path,
    raw_dir,
    disable_aoi,
    dem_path,
    slope_logit_config,
    datum_correction_config,
    shoreline_refinement_config,
    transects_path,
    window_days=30,
    cloud_buffer_px=12,
    cloud_ratio_threshold=0.10,
    max_reference_tide_delta_m=DEFAULT_TEMPORAL_REFERENCE_CONFIG["max_reference_tide_delta_m"],
):
    scene_paths = discover_temporal_scene_paths(target_safe_path, raw_dir, window_days=window_days)
    if len(scene_paths) < 2:
        return [], None, {}

    target_scene_inputs = _load_scene_inputs(
        target_safe_path,
        disable_aoi=disable_aoi,
        dem_path=dem_path,
        slope_logit_config=slope_logit_config,
        datum_correction_config=datum_correction_config,
    )
    target_stages = build_temporal_ablation_stages(
        target_scene_inputs,
        safe_path=target_safe_path,
        temporal_reference_result=None,
        temporal_reference_metadata=None,
        datum_correction_config=datum_correction_config,
        shoreline_refinement_config=shoreline_refinement_config,
        max_reference_tide_delta_m=max_reference_tide_delta_m,
    )
    transects_gdf = prepare_validation_transects(
        target_scene_inputs["profile"],
        target_stages[0].result,
        transects_path=transects_path,
    )

    scene_results = []
    baseline_labels = {}
    for scene_path in scene_paths:
        scene_inputs = _load_scene_inputs(
            scene_path,
            disable_aoi=disable_aoi,
            dem_path=dem_path,
            slope_logit_config=slope_logit_config,
            datum_correction_config=datum_correction_config,
        )
        if not _scene_grids_match(target_scene_inputs, scene_inputs):
            continue

        temporal_reference_result, temporal_reference_metadata = _load_reference_result_for_scene(
            scene_path,
            scene_paths,
            scene_inputs,
            disable_aoi=disable_aoi,
            max_reference_tide_delta_m=max_reference_tide_delta_m,
        )
        stages = build_temporal_ablation_stages(
            scene_inputs,
            safe_path=scene_path,
            temporal_reference_result=temporal_reference_result,
            temporal_reference_metadata=temporal_reference_metadata,
            datum_correction_config=datum_correction_config,
            shoreline_refinement_config=shoreline_refinement_config,
            max_reference_tide_delta_m=max_reference_tide_delta_m,
        )
        final_result = stages[-1].result
        final_geom = union_line_from_result(final_result, scene_inputs["profile"])
        if final_geom is None:
            continue

        baseline_distances = {}
        for baseline in build_multi_baseline_results(scene_inputs):
            baseline_geom = union_line_from_result(baseline.result, scene_inputs["profile"])
            if baseline_geom is None:
                continue
            baseline_labels[baseline.key] = baseline.label
            baseline_distances[baseline.key] = np.asarray(
                calculate_transect_intersections(transects_gdf, baseline_geom),
                dtype=np.float64,
            )

        scene_results.append(
            TemporalSceneResult(
                safe_path=Path(scene_path),
                scene_id=infer_scene_id(scene_path),
                timestamp_utc=infer_scene_timestamp(scene_path),
                scene_inputs=scene_inputs,
                final_result=final_result,
                reference_scene_id=None if temporal_reference_metadata is None else temporal_reference_metadata["scene_id"],
                transect_distances=np.asarray(
                    calculate_transect_intersections(transects_gdf, final_geom),
                    dtype=np.float64,
                ),
                cloud_flags=_transect_cloud_flags(
                    transects_gdf,
                    scene_inputs["profile"],
                    scene_inputs["clear_mask"],
                    cloud_buffer_px=cloud_buffer_px,
                    cloud_ratio_threshold=cloud_ratio_threshold,
                ),
                baseline_distances=baseline_distances,
            )
        )

    scene_results = sorted(scene_results, key=lambda item: item.timestamp_utc)
    return scene_results, transects_gdf, baseline_labels
