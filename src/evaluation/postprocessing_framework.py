from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
import numpy as np
import shapely
from shapely.geometry import GeometryCollection, LineString, MultiLineString
from shapely.ops import substring

from src.config.config import (
    DEFAULT_SHORELINE_REFINEMENT_CONFIG,
    DEFAULT_TEMPORAL_REFERENCE_CONFIG,
    DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG,
)
from src.evaluation.geometry_metrics import hausdorff_distance
from src.evaluation.multi_baseline import (
    build_multi_baseline_results,
    compute_multi_baseline_agreement,
)
from src.evaluation.transect_metrics import (
    calculate_transect_intersections,
    calculate_validation_metrics,
    create_perpendicular_transects,
)
from src.io.save_vector import shorelines_to_geodataframe
from src.reconstruction.dem_integration import estimate_profile_pixel_size
from src.reconstruction.tide import validate_tide_data
from src.water_detection.orchestrator import (
    _apply_shoreline_refinement_to_result,
    _apply_tidal_datum_correction_to_result,
    _build_temporal_probability_candidate,
    _deduplicate_segment_coords,
    _dilate_mask,
    _regularize_cloud_artifacts_with_clear_guard,
    _sample_mask_ratio_along_coords,
    _shoreline_transition_supported_vertices,
    infer_scene_location,
    infer_scene_timestamp,
)
from src.water_detection.workflows import run_probability_water_detection


@dataclass(frozen=True)
class StageResult:
    key: str
    label: str
    result: dict


def build_raw_probability_scene_inputs(scene_inputs):
    raw_prob = np.asarray(scene_inputs.get("prob_raw", scene_inputs["prob"]), dtype=np.float32)
    raw_scene_inputs = dict(scene_inputs)
    raw_scene_inputs["prob"] = raw_prob
    raw_scene_inputs["prob_observed"] = np.asarray(
        scene_inputs.get("prob_raw_observed", raw_prob),
        dtype=np.float32,
    ).copy()
    raw_scene_inputs["land_mask"] = np.asarray(
        scene_inputs.get("land_mask_raw", scene_inputs.get("land_mask")),
        dtype=bool,
    )
    raw_scene_inputs["slope_penalty_applied"] = False
    raw_scene_inputs["slope_logit_config"] = {"enabled": False, "core": "mndwi_raw"}
    return raw_scene_inputs


def build_temporal_ablation_stages(
    scene_inputs,
    *,
    safe_path,
    temporal_reference_result=None,
    temporal_reference_metadata=None,
    datum_correction_config=None,
    shoreline_refinement_config=None,
    max_reference_tide_delta_m=DEFAULT_TEMPORAL_REFERENCE_CONFIG["max_reference_tide_delta_m"],
):
    raw_scene_inputs = build_raw_probability_scene_inputs(scene_inputs)
    raw_probability = run_probability_water_detection(raw_scene_inputs)
    dem_probability = run_probability_water_detection(scene_inputs)

    stages = [
        StageResult("raw_probability", "Raw probability shoreline", raw_probability),
        StageResult("dem_probability", "DEM-aware probability shoreline", dem_probability),
    ]

    if temporal_reference_result is None:
        return stages

    temporal_guided = _build_temporal_probability_candidate(
        scene_inputs,
        dem_probability,
        temporal_reference_result,
        temporal_reference_metadata=temporal_reference_metadata,
        max_reference_tide_delta_m=max_reference_tide_delta_m,
    )
    if temporal_guided is None:
        return stages

    stages.append(StageResult("temporal_guided", "Temporal-guided candidate", temporal_guided))

    datum_config = {**DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG, **(datum_correction_config or {})}
    if datum_config.get("enabled", False):
        tide_info = validate_tide_data(
            infer_scene_timestamp(safe_path),
            infer_scene_location(scene_inputs["profile"]),
            method=datum_config.get("tide_method", "pyTMD"),
        )
        datum_corrected = _apply_tidal_datum_correction_to_result(
            temporal_guided,
            scene_inputs=scene_inputs,
            tide_info=tide_info,
            datum_correction_config=datum_config,
        )
    else:
        datum_corrected = temporal_guided
    datum_label = (
        "Temporal + tidal datum correction"
        if datum_config.get("enabled", False)
        else "Temporal candidate (tidal correction disabled)"
    )
    stages.append(StageResult("datum_corrected", datum_label, datum_corrected))

    refinement_config = {**DEFAULT_SHORELINE_REFINEMENT_CONFIG, **(shoreline_refinement_config or {})}
    if refinement_config.get("enabled", False):
        refined = _apply_shoreline_refinement_to_result(
            datum_corrected,
            scene_inputs=scene_inputs,
            shoreline_refinement_config=refinement_config,
        )
    else:
        refined = datum_corrected
    refined_label = (
        "Temporal + datum + refinement"
        if datum_config.get("enabled", False)
        else "Temporal + refinement"
    )
    stages.append(StageResult("refined", refined_label, refined))

    regularized = _regularize_cloud_artifacts_with_clear_guard(
        refined,
        scene_inputs,
        temporal_reference_result,
        shoreline_refinement_config=refinement_config,
    )
    stages.append(StageResult("final_postprocessed", "Final postprocessed shoreline", regularized))
    return stages


def prepare_validation_transects(
    profile,
    raw_result,
    *,
    transects_path=None,
    spacing_m=100.0,
    length_m=400.0,
    baseline_simplify_m=200.0,
):
    if transects_path is not None and Path(transects_path).exists():
        return gpd.read_file(transects_path).to_crs(profile["crs"])

    longest_line = longest_line_from_result(raw_result, profile)
    if longest_line is None:
        raise ValueError("Cannot create transects because the raw shoreline is empty.")
    baseline = longest_line.simplify(float(baseline_simplify_m))
    return create_perpendicular_transects(
        baseline,
        spacing_meters=float(spacing_m),
        length_meters=float(length_m),
        crs=profile["crs"],
    )


def line_geometries_from_result(result, profile):
    gdf = shorelines_to_geodataframe(result.get("shorelines", []), profile)
    if gdf.empty:
        return []
    return [geom for geom in gdf.geometry if geom is not None and not geom.is_empty and geom.length > 0]


def union_line_from_result(result, profile):
    line_geoms = line_geometries_from_result(result, profile)
    if not line_geoms:
        return None
    return shapely.union_all(line_geoms)


def longest_line_from_result(result, profile):
    geom = union_line_from_result(result, profile)
    if geom is None or geom.is_empty:
        return None
    lines = _flatten_lines(geom)
    if not lines:
        return None
    return max(lines, key=lambda item: item.length)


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


def _world_coords(coords, profile):
    transform = profile["transform"]
    return np.asarray([transform * (float(x), float(y)) for x, y in coords], dtype=np.float64)


def _world_line_from_coords(coords, profile):
    coords = _deduplicate_segment_coords(np.asarray(coords, dtype=np.float32))
    if coords.ndim != 2 or coords.shape[0] < 2:
        return None
    return LineString(_world_coords(coords, profile))


def _iter_valid_pixel_segments(result):
    for segment in result.get("shorelines", []) or []:
        coords = _deduplicate_segment_coords(np.asarray(segment, dtype=np.float32))
        if coords.ndim == 2 and coords.shape[0] >= 2:
            yield coords


def _segment_lengths_m(result, profile):
    lengths = []
    for coords in _iter_valid_pixel_segments(result):
        line = _world_line_from_coords(coords, profile)
        if line is not None and line.length > 0:
            lengths.append(float(line.length))
    return lengths


def _segment_sinuosity_stats(result, profile, min_chord_m=10.0):
    weighted_sum = 0.0
    weighted_length = 0.0
    longest_line = None

    for coords in _iter_valid_pixel_segments(result):
        line = _world_line_from_coords(coords, profile)
        if line is None or line.length <= 0:
            continue
        start = np.asarray(line.coords[0], dtype=np.float64)
        end = np.asarray(line.coords[-1], dtype=np.float64)
        chord = float(np.linalg.norm(end - start))
        if chord < float(min_chord_m):
            continue
        sinuosity = float(line.length / chord)
        weighted_sum += sinuosity * float(line.length)
        weighted_length += float(line.length)
        if longest_line is None or line.length > longest_line.length:
            longest_line = line

    if weighted_length <= 0.0:
        return {
            "weighted_sinuosity": np.nan,
            "longest_segment_sinuosity": np.nan,
        }

    longest_sinuosity = np.nan
    if longest_line is not None:
        start = np.asarray(longest_line.coords[0], dtype=np.float64)
        end = np.asarray(longest_line.coords[-1], dtype=np.float64)
        chord = float(np.linalg.norm(end - start))
        if chord >= float(min_chord_m):
            longest_sinuosity = float(longest_line.length / chord)

    return {
        "weighted_sinuosity": float(weighted_sum / weighted_length),
        "longest_segment_sinuosity": float(longest_sinuosity),
    }


def _turn_angle_stats(result, profile):
    angles = []
    for coords in _iter_valid_pixel_segments(result):
        world = _world_coords(coords, profile)
        vectors = np.diff(world, axis=0)
        norms = np.linalg.norm(vectors, axis=1)
        valid = norms > 1e-6
        vectors = vectors[valid]
        norms = norms[valid]
        if len(vectors) < 2:
            continue
        unit_vectors = vectors / norms[:, None]
        dots = np.sum(unit_vectors[:-1] * unit_vectors[1:], axis=1)
        dots = np.clip(dots, -1.0, 1.0)
        segment_angles = np.degrees(np.arccos(dots))
        if segment_angles.size:
            angles.append(segment_angles)
    if not angles:
        return {"mean_abs_turn_deg": np.nan, "p95_abs_turn_deg": np.nan}
    merged = np.concatenate(angles)
    return {
        "mean_abs_turn_deg": float(np.mean(merged)),
        "p95_abs_turn_deg": float(np.percentile(merged, 95)),
    }


def _inflection_density(result, profile, min_turn_angle_deg=5.0):
    total_length_m = 0.0
    inflection_count = 0
    threshold = float(min_turn_angle_deg)

    for coords in _iter_valid_pixel_segments(result):
        world = _world_coords(coords, profile)
        line = LineString(world)
        if line.length <= 0:
            continue
        total_length_m += float(line.length)

        vectors = np.diff(world, axis=0)
        norms = np.linalg.norm(vectors, axis=1)
        valid = norms > 1e-6
        vectors = vectors[valid]
        if len(vectors) < 2:
            continue
        unit_vectors = vectors / np.linalg.norm(vectors, axis=1)[:, None]
        cross_z = unit_vectors[:-1, 0] * unit_vectors[1:, 1] - unit_vectors[:-1, 1] * unit_vectors[1:, 0]
        dots = np.sum(unit_vectors[:-1] * unit_vectors[1:], axis=1)
        dots = np.clip(dots, -1.0, 1.0)
        turn_angles = np.degrees(np.arccos(dots))
        turn_signs = np.sign(cross_z)

        strong = np.abs(turn_angles) >= threshold
        previous_sign = 0.0
        for sign, is_strong in zip(turn_signs, strong):
            if not is_strong or sign == 0.0:
                continue
            if previous_sign != 0.0 and sign != previous_sign:
                inflection_count += 1
            previous_sign = sign

    density = np.nan
    if total_length_m > 0:
        density = float(inflection_count / (total_length_m / 1000.0))
    return {
        "inflection_count": int(inflection_count),
        "inflection_density_per_km": density,
    }


def _unsupported_cloud_vertex_ratio(result, scene_inputs, cloud_buffer_px=8):
    clear_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    if clear_mask.size == 0:
        return {
            "unsupported_cloud_vertex_pct": np.nan,
            "cloud_influenced_vertex_count": 0,
            "unsupported_cloud_vertex_count": 0,
        }

    cloud_influence = _dilate_mask(~clear_mask, cloud_buffer_px)
    score_field = np.asarray(result.get("display_field", scene_inputs.get("prob")), dtype=np.float32)
    cloud_vertices = 0
    unsupported_vertices = 0

    for coords in _iter_valid_pixel_segments(result):
        rows = np.clip(np.rint(coords[:, 1]).astype(int), 0, cloud_influence.shape[0] - 1)
        cols = np.clip(np.rint(coords[:, 0]).astype(int), 0, cloud_influence.shape[1] - 1)
        supported = _shoreline_transition_supported_vertices(coords, score_field, clear_mask)
        influenced = cloud_influence[rows, cols]
        cloud_vertices += int(np.count_nonzero(influenced))
        unsupported_vertices += int(np.count_nonzero(influenced & (~supported)))

    if cloud_vertices == 0:
        pct = 0.0
    else:
        pct = 100.0 * unsupported_vertices / cloud_vertices
    return {
        "unsupported_cloud_vertex_pct": float(pct),
        "cloud_influenced_vertex_count": int(cloud_vertices),
        "unsupported_cloud_vertex_count": int(unsupported_vertices),
    }


def _count_loop_candidates(
    result,
    scene_inputs,
    *,
    cloud_buffer_px=12,
    max_chord_px=12.0,
    min_path_length_px=1000.0,
    min_path_to_chord_ratio=30.0,
    min_lateral_excursion_px=30.0,
    max_loop_points=120,
    min_cloud_ratio=0.15,
):
    clear_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    if clear_mask.size == 0 or np.all(clear_mask):
        return 0

    cloud_influence = _dilate_mask(~clear_mask, cloud_buffer_px)
    candidate_count = 0

    for coords in _iter_valid_pixel_segments(result):
        if coords.shape[0] < 14:
            continue
        step_lengths = np.linalg.norm(np.diff(coords, axis=0), axis=1)
        cumulative = np.r_[0.0, np.cumsum(step_lengths)]
        candidates = []
        for start in range(0, coords.shape[0] - 12):
            stop_limit = min(coords.shape[0] - 1, start + int(max_loop_points))
            for stop in range(start + 12, stop_limit + 1):
                chord = float(np.linalg.norm(coords[stop] - coords[start]))
                if chord < 1e-6 or chord > float(max_chord_px):
                    continue
                path_length = float(cumulative[stop] - cumulative[start])
                if path_length < float(min_path_length_px):
                    continue
                path_to_chord_ratio = path_length / chord
                if path_to_chord_ratio < float(min_path_to_chord_ratio):
                    continue

                vector = coords[stop] - coords[start]
                vector_norm = float(np.linalg.norm(vector))
                if vector_norm < 1e-6:
                    continue

                subpath = coords[start : stop + 1]
                relative = subpath - coords[start]
                lateral = np.abs(vector[0] * relative[:, 1] - vector[1] * relative[:, 0]) / vector_norm
                lateral_excursion = float(np.max(lateral))
                if lateral_excursion < float(min_lateral_excursion_px):
                    continue

                cloud_ratio = _sample_mask_ratio_along_coords(cloud_influence, subpath)
                if cloud_ratio < float(min_cloud_ratio):
                    continue
                candidates.append((start, stop, path_length, path_to_chord_ratio))

        selected = []
        for start, stop, path_length, path_to_chord_ratio in sorted(
            candidates,
            key=lambda item: (item[2], item[3]),
            reverse=True,
        ):
            overlaps = False
            for existing_start, existing_stop in selected:
                if not (stop < existing_start or start > existing_stop):
                    overlaps = True
                    break
            if overlaps:
                continue
            selected.append((start, stop))
        candidate_count += len(selected)
    return int(candidate_count)


def _count_temporal_detour_candidates(
    result,
    scene_inputs,
    temporal_reference_result=None,
    *,
    cloud_buffer_px=25,
    min_run_points=24,
    max_endpoint_distance_px=12.0,
    min_path_length_ratio=2.00,
    min_mean_reference_distance_px=15.0,
    max_reference_path_length_px=900.0,
):
    if temporal_reference_result is None:
        return 0

    clear_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    if clear_mask.size == 0 or np.all(clear_mask):
        return 0

    reference_lines = []
    for coords in _iter_valid_pixel_segments(temporal_reference_result):
        line = LineString(coords)
        if line.length > 0:
            reference_lines.append(line)
    if not reference_lines:
        return 0

    cloud_influence = _dilate_mask(~clear_mask, cloud_buffer_px)
    candidate_count = 0

    for coords in _iter_valid_pixel_segments(result):
        rows = np.clip(np.rint(coords[:, 1]).astype(int), 0, cloud_influence.shape[0] - 1)
        cols = np.clip(np.rint(coords[:, 0]).astype(int), 0, cloud_influence.shape[1] - 1)
        influenced = cloud_influence[rows, cols]
        runs = _true_runs(influenced)
        candidates = []
        for start, end in runs:
            current_path = coords[start:end]
            if current_path.shape[0] < int(min_run_points):
                continue
            current_line = LineString(current_path)
            current_length = float(current_line.length)
            if current_length <= 0:
                continue

            start_point = shapely.Point(coords[start])
            end_point = shapely.Point(coords[end - 1])
            best = None
            for line in reference_lines:
                start_distance = float(line.distance(start_point))
                end_distance = float(line.distance(end_point))
                if start_distance > float(max_endpoint_distance_px) or end_distance > float(max_endpoint_distance_px):
                    continue

                start_measure = line.project(start_point)
                end_measure = line.project(end_point)
                reference_length = abs(float(end_measure - start_measure))
                if reference_length <= 0 or reference_length > float(max_reference_path_length_px):
                    continue

                path_length_ratio = current_length / max(reference_length, 1e-6)
                if path_length_ratio < float(min_path_length_ratio):
                    continue

                mean_reference_distance = float(
                    np.mean([line.distance(shapely.Point(point)) for point in current_path])
                )
                if mean_reference_distance < float(min_mean_reference_distance_px):
                    continue

                reference_geom = substring(line, start_measure, end_measure)
                if reference_geom.geom_type != "LineString" or len(reference_geom.coords) < 2:
                    continue
                score = (
                    -path_length_ratio,
                    -mean_reference_distance,
                    start_distance + end_distance,
                )
                if best is None or score < best["score"]:
                    best = {"score": score, "start": int(start), "end": int(end)}

            if best is not None:
                candidates.append(best)

        selected = []
        for candidate in sorted(
            candidates,
            key=lambda item: item["score"],
        ):
            overlaps = False
            for chosen in selected:
                if not (candidate["end"] <= chosen["start"] or candidate["start"] >= chosen["end"]):
                    overlaps = True
                    break
            if overlaps:
                continue
            selected.append(candidate)
        candidate_count += len(selected)
    return int(candidate_count)


def _stable_clear_mask(scene_inputs, edge_buffer_px=5):
    clear_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    if clear_mask.size == 0:
        return clear_mask
    unstable = _dilate_mask(~clear_mask, edge_buffer_px)
    return clear_mask & (~unstable)


def _vertex_distances_to_geom(world_vertices, geom):
    if world_vertices.size == 0 or geom is None or geom.is_empty:
        return np.asarray([], dtype=np.float64)
    points = shapely.points(world_vertices[:, 0], world_vertices[:, 1])
    return np.asarray(shapely.distance(points, geom), dtype=np.float64)


def _collect_world_vertices_by_mask(result, profile, mask, *, invert_mask=False):
    collected = []
    for coords in _iter_valid_pixel_segments(result):
        rows = np.clip(np.rint(coords[:, 1]).astype(int), 0, mask.shape[0] - 1)
        cols = np.clip(np.rint(coords[:, 0]).astype(int), 0, mask.shape[1] - 1)
        keep = mask[rows, cols]
        if invert_mask:
            keep = ~keep
        if not np.any(keep):
            continue
        collected.append(_world_coords(coords[keep], profile))
    if not collected:
        return np.empty((0, 2), dtype=np.float64)
    return np.vstack(collected)


def _distance_stats(values):
    values = np.asarray(values, dtype=np.float64)
    values = values[np.isfinite(values)]
    if values.size == 0:
        return {"mae_m": np.nan, "p95_m": np.nan, "count": 0}
    return {
        "mae_m": float(np.mean(values)),
        "p95_m": float(np.percentile(values, 95)),
        "count": int(values.size),
    }


def _morans_i(values, positions, distance_band_m=600.0):
    values = np.asarray(values, dtype=np.float64)
    positions = np.asarray(positions, dtype=np.float64)
    valid = np.isfinite(values) & np.isfinite(positions)
    values = values[valid]
    positions = positions[valid]
    n = int(values.size)
    if n < 3:
        return np.nan

    centered = values - np.mean(values)
    denominator = float(np.sum(centered**2))
    if denominator <= 1e-12:
        return np.nan

    distance_matrix = np.abs(positions[:, None] - positions[None, :])
    with np.errstate(divide="ignore", invalid="ignore"):
        weights = np.where(
            (distance_matrix > 0.0) & (distance_matrix <= float(distance_band_m)),
            1.0 / distance_matrix,
            0.0,
        )
    s0 = float(np.sum(weights))
    if s0 <= 0.0:
        return np.nan

    numerator = float(np.sum(weights * centered[:, None] * centered[None, :]))
    return float((n / s0) * (numerator / denominator))


def _clear_preservation_stats(result, profile, scene_inputs, observed_probability_result):
    observed_geom = union_line_from_result(observed_probability_result, profile)
    if observed_geom is None:
        return {"clear_preservation_mae_m": np.nan, "clear_preservation_p95_m": np.nan, "clear_preservation_vertices": 0}
    stable_clear = _stable_clear_mask(scene_inputs)
    clear_vertices = _collect_world_vertices_by_mask(
        observed_probability_result,
        profile,
        stable_clear,
    )
    distances = _vertex_distances_to_geom(clear_vertices, union_line_from_result(result, profile))
    stats = _distance_stats(distances)
    return {
        "clear_preservation_mae_m": stats["mae_m"],
        "clear_preservation_p95_m": stats["p95_m"],
        "clear_preservation_vertices": stats["count"],
    }


def _cloud_adjustment_stats(result, profile, scene_inputs, observed_probability_result, cloud_buffer_px=12):
    observed_geom = union_line_from_result(observed_probability_result, profile)
    if observed_geom is None:
        return {"cloud_adjustment_mae_m": np.nan, "cloud_adjustment_p95_m": np.nan, "cloud_adjustment_vertices": 0}
    clear_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    if clear_mask.size == 0:
        return {"cloud_adjustment_mae_m": np.nan, "cloud_adjustment_p95_m": np.nan, "cloud_adjustment_vertices": 0}
    cloud_influence = _dilate_mask(~clear_mask, cloud_buffer_px)
    cloud_vertices = _collect_world_vertices_by_mask(result, profile, cloud_influence)
    distances = _vertex_distances_to_geom(cloud_vertices, observed_geom)
    stats = _distance_stats(distances)
    return {
        "cloud_adjustment_mae_m": stats["mae_m"],
        "cloud_adjustment_p95_m": stats["p95_m"],
        "cloud_adjustment_vertices": stats["count"],
    }


def compute_reference_free_stage_metrics(
    stage,
    *,
    profile,
    scene_inputs,
    transects_gdf,
    observed_probability_result,
    temporal_reference_result=None,
):
    result = stage.result
    lengths_m = _segment_lengths_m(result, profile)
    total_length_m = float(np.sum(lengths_m)) if lengths_m else 0.0
    longest_share = 100.0 * max(lengths_m) / total_length_m if total_length_m > 0 else 0.0

    sinuosity_stats = _segment_sinuosity_stats(result, profile)
    turn_stats = _turn_angle_stats(result, profile)
    inflection_stats = _inflection_density(result, profile)
    cloud_vertex_stats = _unsupported_cloud_vertex_ratio(result, scene_inputs)
    clear_preservation = _clear_preservation_stats(
        result,
        profile,
        scene_inputs,
        observed_probability_result,
    )
    cloud_adjustment = _cloud_adjustment_stats(
        result,
        profile,
        scene_inputs,
        observed_probability_result,
    )

    result_geom = union_line_from_result(result, profile)
    observed_geom = union_line_from_result(observed_probability_result, profile)
    if result_geom is None:
        transect_hit_count = 0
        hausdorff_m = np.nan
    else:
        intersections = calculate_transect_intersections(transects_gdf, result_geom)
        transect_hit_count = int(np.count_nonzero(~np.isnan(np.asarray(intersections))))
        hausdorff_m = float(hausdorff_distance(result_geom, observed_geom)) if observed_geom is not None else np.nan

    metrics = {
        "stage": stage.key,
        "label": stage.label,
        "segment_count": int(len(lengths_m)),
        "total_length_km": total_length_m / 1000.0,
        "largest_segment_share_pct": float(longest_share),
        "transect_hits_n": int(transect_hit_count),
        "transect_hits_pct": 100.0 * transect_hit_count / max(len(transects_gdf), 1),
        "weighted_sinuosity": sinuosity_stats["weighted_sinuosity"],
        "longest_segment_sinuosity": sinuosity_stats["longest_segment_sinuosity"],
        "mean_abs_turn_deg": turn_stats["mean_abs_turn_deg"],
        "p95_abs_turn_deg": turn_stats["p95_abs_turn_deg"],
        "inflection_count": inflection_stats["inflection_count"],
        "inflection_density_per_km": inflection_stats["inflection_density_per_km"],
        "unsupported_cloud_vertex_pct": cloud_vertex_stats["unsupported_cloud_vertex_pct"],
        "cloud_influenced_vertex_count": cloud_vertex_stats["cloud_influenced_vertex_count"],
        "unsupported_cloud_vertex_count": cloud_vertex_stats["unsupported_cloud_vertex_count"],
        "loop_candidate_count": _count_loop_candidates(result, scene_inputs),
        "temporal_detour_candidate_count": _count_temporal_detour_candidates(
            result,
            scene_inputs,
            temporal_reference_result,
        ),
        "clear_preservation_mae_m": clear_preservation["clear_preservation_mae_m"],
        "clear_preservation_p95_m": clear_preservation["clear_preservation_p95_m"],
        "clear_preservation_vertices": clear_preservation["clear_preservation_vertices"],
        "cloud_adjustment_mae_m": cloud_adjustment["cloud_adjustment_mae_m"],
        "cloud_adjustment_p95_m": cloud_adjustment["cloud_adjustment_p95_m"],
        "cloud_adjustment_vertices": cloud_adjustment["cloud_adjustment_vertices"],
        "hausdorff_to_observed_prob_m": hausdorff_m,
    }
    return metrics


def compute_internal_agreement_by_zone(
    candidate_result,
    reference_result,
    *,
    profile,
    scene_inputs,
    transects_gdf,
    cloud_buffer_px=12,
    cloud_ratio_threshold=0.10,
):
    candidate_geom = union_line_from_result(candidate_result, profile)
    reference_geom = union_line_from_result(reference_result, profile)
    if candidate_geom is None or reference_geom is None:
        return {}

    candidate_distances = calculate_transect_intersections(transects_gdf, candidate_geom)
    reference_distances = calculate_transect_intersections(transects_gdf, reference_geom)
    clear_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    cloud_influence = _dilate_mask(~clear_mask, cloud_buffer_px)
    inverse_transform = ~profile["transform"]

    transect_zones = []
    for _, row in transects_gdf.iterrows():
        geom = row.geometry
        pixel_coords = np.asarray(
            [inverse_transform * (float(x), float(y)) for x, y in geom.coords],
            dtype=np.float32,
        )
        cloud_ratio = _sample_mask_ratio_along_coords(cloud_influence, pixel_coords)
        zone = "cloud_influenced" if cloud_ratio >= float(cloud_ratio_threshold) else "clear_dominant"
        transect_zones.append(
            {
                "transect_id": int(row["transect_id"]),
                "cloud_ratio": float(cloud_ratio),
                "zone": zone,
            }
        )

    zone_map = {item["transect_id"]: item["zone"] for item in transect_zones}
    outputs = {}
    for zone_name in ("all", "clear_dominant", "cloud_influenced"):
        if zone_name == "all":
            ids = list(candidate_distances.index)
        else:
            ids = [transect_id for transect_id, zone in zone_map.items() if zone == zone_name]
        pred = np.asarray(candidate_distances.loc[ids], dtype=np.float64)
        ref = np.asarray(reference_distances.loc[ids], dtype=np.float64)
        metrics = calculate_validation_metrics(pred, ref)
        valid_mask = ~np.isnan(pred) & ~np.isnan(ref)
        if "baseline_dist" in transects_gdf.columns:
            baseline_map = transects_gdf.set_index("transect_id")["baseline_dist"]
            positions = np.asarray(baseline_map.loc[ids], dtype=np.float64)
        else:
            positions = np.asarray(ids, dtype=np.float64)
        metrics["Transect_Count"] = int(len(ids))
        metrics["Valid_Ratio_Percent"] = 100.0 * metrics["N"] / max(len(ids), 1)
        metrics["Morans_I"] = _morans_i(
            pred[valid_mask] - ref[valid_mask],
            positions[valid_mask],
        )
        outputs[zone_name] = metrics

    outputs["zone_metadata"] = {
        "cloud_buffer_px": int(cloud_buffer_px),
        "cloud_ratio_threshold": float(cloud_ratio_threshold),
        "clear_dominant_transects": int(sum(item["zone"] == "clear_dominant" for item in transect_zones)),
        "cloud_influenced_transects": int(sum(item["zone"] == "cloud_influenced" for item in transect_zones)),
    }
    return outputs


def compute_zone_sensitivity(
    candidate_result,
    reference_result,
    *,
    profile,
    scene_inputs,
    transects_gdf,
    cloud_buffer_px_values=(8, 12, 20),
    cloud_ratio_threshold_values=(0.05, 0.10, 0.20),
):
    rows = []
    for buffer_px in cloud_buffer_px_values:
        for threshold in cloud_ratio_threshold_values:
            metrics = compute_internal_agreement_by_zone(
                candidate_result,
                reference_result,
                profile=profile,
                scene_inputs=scene_inputs,
                transects_gdf=transects_gdf,
                cloud_buffer_px=int(buffer_px),
                cloud_ratio_threshold=float(threshold),
            )
            rows.append(
                {
                    "cloud_buffer_px": int(buffer_px),
                    "cloud_ratio_threshold": float(threshold),
                    "clear_dominant_transects": int(metrics["zone_metadata"]["clear_dominant_transects"]),
                    "cloud_influenced_transects": int(metrics["zone_metadata"]["cloud_influenced_transects"]),
                    "clear_dominant_mae_m": float(metrics["clear_dominant"]["MAE_m"]),
                    "clear_dominant_rmse_m": float(metrics["clear_dominant"]["RMSE_m"]),
                    "cloud_influenced_mae_m": float(metrics["cloud_influenced"]["MAE_m"]),
                    "cloud_influenced_rmse_m": float(metrics["cloud_influenced"]["RMSE_m"]),
                }
            )
    return rows


def compute_transect_error_distribution(candidate_result, reference_result, *, profile, transects_gdf):
    candidate_geom = union_line_from_result(candidate_result, profile)
    reference_geom = union_line_from_result(reference_result, profile)
    if candidate_geom is None or reference_geom is None:
        return {"available": False, "reason": "Candidate or reference geometry is empty."}

    candidate_distances = np.asarray(calculate_transect_intersections(transects_gdf, candidate_geom), dtype=np.float64)
    reference_distances = np.asarray(calculate_transect_intersections(transects_gdf, reference_geom), dtype=np.float64)
    valid = np.isfinite(candidate_distances) & np.isfinite(reference_distances)
    if int(np.count_nonzero(valid)) == 0:
        return {"available": False, "reason": "No shared valid transect intersections."}

    residuals = candidate_distances[valid] - reference_distances[valid]
    abs_errors = np.abs(residuals)
    bins = np.asarray([0.0, 10.0, 20.0, 30.0, 50.0, 75.0, 100.0, 150.0, 250.0, 500.0], dtype=np.float64)
    counts, edges = np.histogram(abs_errors, bins=bins)
    overflow = int(np.count_nonzero(abs_errors > bins[-1]))
    return {
        "available": True,
        "valid_transects": int(abs_errors.size),
        "mae_m": float(np.mean(abs_errors)),
        "median_abs_error_m": float(np.median(abs_errors)),
        "p90_abs_error_m": float(np.percentile(abs_errors, 90)),
        "p95_abs_error_m": float(np.percentile(abs_errors, 95)),
        "outlier_rate_gt50_pct": float(np.mean(abs_errors > 50.0) * 100.0),
        "outlier_rate_gt100_pct": float(np.mean(abs_errors > 100.0) * 100.0),
        "histogram_bins_m": [float(value) for value in edges],
        "histogram_counts": [int(value) for value in counts],
        "histogram_overflow_gt500_m": overflow,
        "abs_error_values_m": [float(value) for value in abs_errors],
        "signed_residual_values_m": [float(value) for value in residuals],
    }


def compute_target_reference_temporal_agreement(candidate_result, temporal_reference_result, *, profile, transects_gdf):
    if temporal_reference_result is None:
        return {"available": False, "reason": "No temporal reference shoreline was loaded."}
    stats = compute_transect_error_distribution(
        candidate_result,
        temporal_reference_result,
        profile=profile,
        transects_gdf=transects_gdf,
    )
    if not stats.get("available", False):
        return stats
    return {
        "available": True,
        "interpretation": (
            "Direct target-reference agreement on validation transects; this is a temporal stability "
            "diagnostic, not ground-truth accuracy."
        ),
        **stats,
    }


def compute_tidal_sensitivity_cross_check(
    temporal_guided_result,
    datum_corrected_result,
    *,
    profile,
    scene_inputs,
    transects_gdf,
    datum_correction_config=None,
):
    slope = scene_inputs.get("slope")
    if slope is None:
        return {"available": False, "reason": "DEM slope field is not available."}

    temporal_geom = union_line_from_result(temporal_guided_result, profile)
    datum_geom = union_line_from_result(datum_corrected_result, profile)
    if temporal_geom is None or datum_geom is None:
        return {"available": False, "reason": "Pre- or post-datum shoreline geometry is empty."}
    tide_meta = (datum_corrected_result.get("postprocess") or {}).get("tidal_datum_correction") or {}
    if not tide_meta.get("applied", False):
        return {
            "available": False,
            "reason": "Tidal datum correction is disabled or did not move shoreline vertices.",
        }

    temporal_distances = calculate_transect_intersections(transects_gdf, temporal_geom)
    datum_distances = calculate_transect_intersections(transects_gdf, datum_geom)
    valid_mask = ~np.isnan(np.asarray(temporal_distances)) & ~np.isnan(np.asarray(datum_distances))
    if int(np.count_nonzero(valid_mask)) < 3:
        return {"available": False, "reason": "Not enough valid transects for tidal sensitivity analysis."}

    config = {**DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG, **(datum_correction_config or {})}
    tide_delta_m = float(tide_meta.get("tide_delta_m", 0.0))
    min_slope = float(config.get("min_slope_percent", 1.0)) / 100.0
    max_shift_m = float(config.get("max_shift_m", 250.0))
    inverse_transform = ~profile["transform"]

    observed_shifts = []
    expected_shifts = []
    sampled_slopes = []

    for is_valid, (_, row) in zip(valid_mask, transects_gdf.iterrows()):
        if not is_valid:
            continue
        transect_id = row["transect_id"]
        distance_m = float(temporal_distances.loc[transect_id])
        transect_geom = row.geometry
        point_world = transect_geom.interpolate(distance_m)
        col, row_px = inverse_transform * (float(point_world.x), float(point_world.y))
        col = int(np.clip(np.rint(col), 0, slope.shape[1] - 1))
        row_px = int(np.clip(np.rint(row_px), 0, slope.shape[0] - 1))
        local_slope = float(slope[row_px, col])
        if not np.isfinite(local_slope):
            continue
        local_slope = max(local_slope, min_slope)
        expected_shift = min(abs(tide_delta_m) / local_slope, max_shift_m)
        observed_shift = abs(float(datum_distances.loc[transect_id]) - float(temporal_distances.loc[transect_id]))
        expected_shifts.append(expected_shift)
        observed_shifts.append(observed_shift)
        sampled_slopes.append(local_slope)

    observed_shifts = np.asarray(observed_shifts, dtype=np.float64)
    expected_shifts = np.asarray(expected_shifts, dtype=np.float64)
    sampled_slopes = np.asarray(sampled_slopes, dtype=np.float64)
    if observed_shifts.size < 3:
        return {"available": False, "reason": "Too few valid slope samples after DEM screening."}

    pearson_r = np.nan
    if np.std(observed_shifts) > 1e-9 and np.std(expected_shifts) > 1e-9:
        pearson_r = float(np.corrcoef(observed_shifts, expected_shifts)[0, 1])

    return {
        "available": True,
        "valid_transects": int(observed_shifts.size),
        "tide_delta_m": float(tide_delta_m),
        "observed_shift_mean_m": float(np.mean(observed_shifts)),
        "expected_shift_mean_m": float(np.mean(expected_shifts)),
        "observed_shift_p95_m": float(np.percentile(observed_shifts, 95)),
        "expected_shift_p95_m": float(np.percentile(expected_shifts, 95)),
        "shift_fit_mae_m": float(np.mean(np.abs(observed_shifts - expected_shifts))),
        "observed_expected_pearson_r": pearson_r,
        "mean_sampled_slope_percent": float(np.mean(sampled_slopes) * 100.0),
        "max_shift_m": float(max_shift_m),
        "min_slope_percent": float(config.get("min_slope_percent", 1.0)),
    }


def summarize_evaluation(
    stages,
    *,
    profile,
    scene_inputs,
    transects_gdf,
    observed_probability_result,
    temporal_reference_result=None,
):
    stage_metrics = [
        compute_reference_free_stage_metrics(
            stage,
            profile=profile,
            scene_inputs=scene_inputs,
            transects_gdf=transects_gdf,
            observed_probability_result=observed_probability_result,
            temporal_reference_result=temporal_reference_result,
        )
        for stage in stages
    ]

    final_stage = stages[-1]
    internal_agreement = compute_internal_agreement_by_zone(
        final_stage.result,
        stages[0].result,
        profile=profile,
        scene_inputs=scene_inputs,
        transects_gdf=transects_gdf,
    )
    sensitivity = compute_zone_sensitivity(
        final_stage.result,
        stages[0].result,
        profile=profile,
        scene_inputs=scene_inputs,
        transects_gdf=transects_gdf,
    )
    error_distribution = compute_transect_error_distribution(
        final_stage.result,
        stages[0].result,
        profile=profile,
        transects_gdf=transects_gdf,
    )
    target_reference_temporal_agreement = compute_target_reference_temporal_agreement(
        final_stage.result,
        temporal_reference_result,
        profile=profile,
        transects_gdf=transects_gdf,
    )
    tidal_cross_check = {}
    stage_lookup = {stage.key: stage.result for stage in stages}
    if "temporal_guided" in stage_lookup and "datum_corrected" in stage_lookup:
        tidal_cross_check = compute_tidal_sensitivity_cross_check(
            stage_lookup["temporal_guided"],
            stage_lookup["datum_corrected"],
            profile=profile,
            scene_inputs=scene_inputs,
            transects_gdf=transects_gdf,
            datum_correction_config=scene_inputs.get("datum_correction_config"),
        )
    multi_baseline = compute_multi_baseline_agreement(
        final_stage.result,
        build_multi_baseline_results(scene_inputs),
        profile=profile,
        transects_gdf=transects_gdf,
    )

    return {
        "stages": [stage.key for stage in stages],
        "stage_metrics": stage_metrics,
        "internal_agreement": internal_agreement,
        "zone_sensitivity": sensitivity,
        "error_distribution": error_distribution,
        "target_reference_temporal_agreement": target_reference_temporal_agreement,
        "tidal_sensitivity_cross_check": tidal_cross_check,
        "multi_baseline_agreement": multi_baseline,
    }


def _true_runs(mask):
    mask = np.asarray(mask, dtype=bool)
    if mask.size == 0:
        return []
    padded = np.r_[False, mask, False]
    changes = np.flatnonzero(padded[1:] != padded[:-1])
    return [(int(start), int(stop)) for start, stop in zip(changes[::2], changes[1::2])]
