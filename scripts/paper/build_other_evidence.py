"""Build evidence tables that can be derived from archived local runs.

This exporter deliberately does not infer shoreline coordinates from rendered
images. It only reads run logs and compact JSON diagnostics, so missing
geometry, per-gap provenance and independent validation remain explicit.
"""

from __future__ import annotations

import csv
import json
import re
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
OTHER = ROOT / "docs" / "paper" / "other"
OUTPUT = OTHER / "generated"
REFERENCE_ROOT = ROOT / "data" / "output_reference_before_awei_20260911"
SYNTHETIC_TIDAL_REPORT = ROOT / "data" / "output" / "tidal_test" / "tidal_correction_report.json"

CASE_PATTERN = re.compile(r"^output_awei_target_(?P<date>\d{8})_(?P<run_date>\d{8})$")
TARGET_ITEM_PATTERN = re.compile(
    r"Selected target item: (?P<id>\S+) \| datetime=(?P<datetime>\S+) \| cloud_cover=(?P<cloud>[0-9.]+)"
)
SCENE_PATTERN = re.compile(
    r"Scene loaded: size=(?P<size>\S+) \| crs=(?P<crs>\S+) \| clear=(?P<clear>[0-9.]+)% \| "
    r"land=(?P<land>[0-9.]+)% \| nodata=(?P<nodata>[0-9.]+)% \| dem=(?P<dem>\S+)"
)
CANDIDATE_PATTERN = re.compile(
    r"- (?P<id>\S+) \| datetime=(?P<datetime>\S+) \| cloud_cover=(?P<cloud>[0-9.]+)%"
)


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def write_csv(path: Path, rows: list[dict], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def number(value, digits=6):
    if value is None or value == "":
        return ""
    return round(float(value), digits)


def iso_utc(value: str | None) -> str | None:
    if not value:
        return value
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def integer(value):
    if value is None or value == "":
        return ""
    return int(value)


def date_from_scene_id(scene_id: str) -> str:
    match = re.search(r"_(20\d{6})_", scene_id)
    if not match:
        return ""
    token = match.group(1)
    return datetime.strptime(token, "%Y%m%d").date().isoformat()


def nested_get(mapping: dict, *keys, default=""):
    current = mapping
    for key in keys:
        if not isinstance(current, dict):
            return default
        current = current.get(key)
    return default if current is None else current


def pick_fields(mapping: dict, keys: list[str]) -> dict:
    return {key: mapping.get(key) for key in keys if key in mapping}


def parse_case(case_root: Path) -> tuple[dict, list[dict]]:
    match = CASE_PATTERN.match(case_root.name)
    if match is None:
        raise ValueError(f"Unexpected case archive name: {case_root.name}")

    log = (case_root / "postprocessing" / "logs" / "run_water_detection.log").read_text(
        encoding="utf-8", errors="replace"
    )
    post = read_json(case_root / "postprocessing" / "json" / "postprocessed_metadata.json")
    target = read_json(case_root / "postprocessing" / "json" / "target_awei_metadata.json")
    selection = read_json(case_root / "postprocessing" / "json" / "postprocessing_selection.json")

    target_match = TARGET_ITEM_PATTERN.search(log)
    scene_match = SCENE_PATTERN.search(log)
    if target_match is None or scene_match is None:
        raise ValueError(f"Could not parse scene metadata from {case_root}")

    guide = post.get("postprocess", {}).get("temporal_reference_guide", {})
    reference = guide.get("reference", {})
    reference_normalization = guide.get("reference_tide_normalization", {})
    final_correction = post.get("postprocess", {}).get("tidal_datum_correction", {})
    exclusion = post.get("postprocess", {}).get("cloud_exclusion", {})
    land_guard = post.get("postprocess", {}).get("land_boundary_guard", {})
    topography = post.get("scene_topography", {})
    water_stats = post.get("water_index_stats", {})
    postprocess = post.get("postprocess", {})

    environment_keys = [
        "tide_level_m", "tide_source", "tide_source_quality", "tide_reference_datum",
        "wave_height_m", "wave_period_s", "wave_direction_deg", "wind_wave_height_m",
        "swell_wave_height_m", "ocean_current_velocity_kmh", "sea_state_quality",
    ]
    reference_environment = pick_fields(reference, environment_keys)
    target_environment = {
        key: reference.get(f"target_{key}")
        for key in environment_keys
        if f"target_{key}" in reference
    }

    target_scene_id = target_match.group("id")
    target_date = match.group("date")
    target_aoi_clear_pct = float(scene_match.group("clear"))
    exclusion_pct = float(exclusion.get("excluded_ratio", 0.0)) * 100.0
    valid_observation_pct = 100.0 - exclusion_pct

    case = {
        "case_id": "ABCD"[sorted(
            item.name for item in ROOT.glob("data/output_awei_target_*")
            if CASE_PATTERN.match(item.name)
        ).index(case_root.name)],
        "target_date": datetime.strptime(target_date, "%Y%m%d").date().isoformat(),
        "archive": str(case_root.relative_to(ROOT)).replace("\\", "/"),
        "archive_run_date": datetime.strptime(match.group("run_date"), "%Y%m%d").date().isoformat(),
        "target": {
            "scene_id": target_scene_id,
            "acquired_at_utc": iso_utc(target_match.group("datetime")),
            "scene_cloud_cover_pct": number(target_match.group("cloud")),
            "aoi_clear_pct_log": number(scene_match.group("clear"), 1),
            "land_pct_log": number(scene_match.group("land"), 1),
            "nodata_pct_log": number(scene_match.group("nodata"), 1),
            "raster_size": scene_match.group("size"),
            "crs": scene_match.group("crs"),
            "valid_observation_pct_derived": number(valid_observation_pct),
        },
        "reference": {
            "scene_id": reference.get("scene_id"),
            "acquired_at_utc": iso_utc(reference.get("acquired_at")),
            "date": reference.get("reference_date"),
            "aoi_clear_pct": number(float(reference.get("clear_ratio", 0.0)) * 100.0),
            "tide_m": number(reference.get("tide_level_m")),
            "tide_source": reference.get("tide_source"),
            "tide_source_quality": reference.get("tide_source_quality"),
            "tide_reference_datum": reference.get("tide_reference_datum"),
        },
        "masks": {
            "excluded_pixel_count": integer(exclusion.get("excluded_pixels")),
            "cloud_or_nodata_exclusion_pct": number(exclusion_pct),
            "valid_observation_pct_derived": number(valid_observation_pct),
            "nodata_pct_log": number(scene_match.group("nodata"), 1),
            "water_score_finite_count": integer(water_stats.get("finite_count")),
            "water_score_size": integer(water_stats.get("size")),
        },
        "diagnostics": {
            "awei_only_segments": integer(selection.get("candidate_methods", {}).get("awei", {}).get("shoreline_count")),
            "final_temporal_segments": integer(selection.get("candidate_methods", {}).get("awei_temporal", {}).get("shoreline_count")),
            "guide_input_segments": integer(guide.get("input_segments")),
            "guide_output_segments": integer(guide.get("output_segments")),
            "supplement_segments": integer(guide.get("supplement_segments")),
            "cloud_supplement_segments": integer(guide.get("cloud_supplement_segments")),
            "reference_tide_m": number(reference.get("tide_level_m")),
            "target_tide_m": number(reference.get("target_tide_level_m")),
            "tide_delta_abs_m": number(
                abs(float(reference.get("target_tide_level_m", 0.0)) - float(reference.get("tide_level_m", 0.0)))
            ),
            "reference_norm_mean_shift_m": number(reference_normalization.get("mean_abs_shift_m")),
            "reference_norm_max_shift_m": number(reference_normalization.get("max_abs_shift_m")),
            "final_mean_shift_m": number(final_correction.get("mean_abs_shift_m")),
            "final_max_shift_m": number(final_correction.get("max_abs_shift_m")),
            "final_points_shifted": integer(final_correction.get("points_shifted")),
            "final_points_skipped": integer(final_correction.get("points_skipped")),
            "final_points_clipped": integer(final_correction.get("points_clipped_to_max_shift")),
            "boundary_guard_snaps": integer(land_guard.get("snapped_vertices")),
            "tide_source": final_correction.get("tide_source"),
            "tide_quality": final_correction.get("tide_source_quality"),
            "target_datum_m": number(final_correction.get("target_datum_m")),
        },
        "slope": {
            "mean_local_slope_percent": number(final_correction.get("mean_local_slope_percent")),
            "mean_slope_window_std_percent": number(final_correction.get("mean_slope_window_std_percent")),
            "mean_slope_sample_count": number(final_correction.get("mean_slope_sample_count")),
            "minimum_slope_percent": number(final_correction.get("min_slope_percent"))
            if final_correction.get("min_slope_percent") is not None
            else 1.0,
            "robust_window_px": number(final_correction.get("robust_slope_window_px")),
            "robust_percentile": number(final_correction.get("robust_slope_percentile")),
            "dem_path": topography.get("dem_path"),
        },
        "water_index": {
            "name": post.get("water_index_name"),
            "threshold": number(post.get("water_index_threshold")),
            "config": post.get("water_index_config", {}),
            "stats": water_stats,
        },
        "environment": {
            "reference": reference_environment,
            "target": target_environment,
        },
        "quality_diagnostics": {
            section: postprocess.get(section)
            for section in (
                "cloud_exclusion", "topology_fill", "cloud_edge_noise_filter",
                "cloud_edge_temporal_seed_filter", "temporal_reference_guide",
                "final_temporal_gap_bridge", "cloud_loop_regularization",
                "short_branch_pruning", "tidal_datum_correction", "shoreline_refinement",
                "clear_observation_anchor", "cloud_reference_detour_regularization",
                "detour_regularization_clear_observation_anchor", "final_regularization_clear_guard",
                "reference_shape_guard", "land_boundary_guard",
            )
            if section in postprocess
        },
    }

    candidate_rows = []
    target_date_iso = case["target_date"]
    reference_date_iso = case["reference"]["date"]
    for candidate in CANDIDATE_PATTERN.finditer(log):
        candidate_id = candidate.group("id")
        candidate_date = date_from_scene_id(candidate_id)
        role = "target_candidate" if candidate_date == target_date_iso else "reference_candidate"
        selected = candidate_id in {target_scene_id, case["reference"]["scene_id"]}
        candidate_rows.append(
            {
                "case_id": case["case_id"],
                "role": role,
                "candidate_date": candidate_date,
                "candidate_scene_id": candidate_id,
                "candidate_acquired_at_utc": candidate.group("datetime"),
                "scene_cloud_cover_pct": number(candidate.group("cloud")),
                "selected": selected,
                "selection_rule": "AOI coverage >= 75%, then lowest scene cloud cover" if selected else "candidate listed in run log",
            }
        )

    return case, candidate_rows


def build_artifact_inventory(cases: list[dict]) -> list[dict]:
    requested = [
        ("target_rgb_png", "postprocessing/png/phase1_aoi_rgb.png", "target RGB display"),
        ("target_awei_shoreline_png", "postprocessing/png/target_awei_shoreline_map.png", "AWEI_sh-only display"),
        ("final_shoreline_png", "postprocessing/png/postprocessed_shoreline_map.png", "selected final display"),
        ("target_awei_metadata_json", "postprocessing/json/target_awei_metadata.json", "AWEI diagnostic metadata"),
        ("final_metadata_json", "postprocessing/json/postprocessed_metadata.json", "final diagnostic metadata"),
        ("selection_json", "postprocessing/json/postprocessing_selection.json", "method selection and tide summary"),
        ("run_log", "postprocessing/logs/run_water_detection.log", "execution log"),
        ("tidal_overlay_png", "postprocessing/png/postprocessed_tidal_correction_before_after.png", "tidal correction display"),
        ("tidal_metrics_png", "postprocessing/png/postprocessed_tidal_correction_metrics.png", "tidal diagnostics display"),
        ("target_geometry_geojson", "postprocessing/geojson/target_awei_observed_shoreline.geojson", "exported by the updated production caller; absent from older archives"),
        ("final_geometry_geojson", "postprocessing/geojson/postprocessed_shoreline.geojson", "exported by the updated production caller; absent from older archives"),
        ("awei_sh_geotiff", "postprocessing/raster/awei_sh.tif", "georeferenced AWEI_sh field"),
        ("water_score_geotiff", "postprocessing/raster/water_score.tif", "georeferenced bounded water score"),
        ("water_score_raw_geotiff", "postprocessing/raster/water_score_raw.tif", "georeferenced unpenalized score"),
        ("clear_mask_geotiff", "postprocessing/raster/clear_mask.tif", "clear-observation mask"),
        ("nodata_mask_geotiff", "postprocessing/raster/nodata_mask.tif", "nodata mask"),
        ("valid_observation_mask_geotiff", "postprocessing/raster/valid_observation_mask.tif", "valid-observation mask"),
        ("land_mask_geotiff", "postprocessing/raster/land_mask.tif", "land-support mask"),
        ("slope_geotiff", "postprocessing/raster/slope_rise_run.tif", "DEM-derived rise/run slope"),
        ("slope_degrees_geotiff", "postprocessing/raster/slope_degrees.tif", "DEM-derived slope in degrees"),
        ("run_manifest_json", "postprocessing/json/run_manifest.json", "per-run configuration and artifact manifest"),
        ("gap_metrics_csv", "postprocessing/csv/gap_metrics.csv", "per-gap table is not emitted"),
    ]
    rows = []
    reference_rgb = REFERENCE_ROOT / "postprocessing" / "png" / "phase1_aoi_rgb.png"
    for case in cases:
        case_root = ROOT / case["archive"]
        for artifact_id, relative_path, note in requested:
            path = case_root / relative_path
            rows.append(
                {
                    "case_id": case["case_id"],
                    "artifact_id": artifact_id,
                    "relative_path": relative_path,
                    "exists": path.exists(),
                    "size_bytes": path.stat().st_size if path.exists() else "",
                    "status": "available" if path.exists() else "not_in_archive",
                    "note": note,
                }
            )
        rows.append(
            {
                "case_id": case["case_id"],
                "artifact_id": "reference_rgb_png",
                "relative_path": str(reference_rgb.relative_to(ROOT)).replace("\\", "/"),
                "exists": reference_rgb.exists(),
                "size_bytes": reference_rgb.stat().st_size if reference_rgb.exists() else "",
                "status": "shared_reference_archive" if reference_rgb.exists() else "missing",
                "note": "same 2026-03-02 reference display used by the four cases",
            }
        )
        dem_path = case["slope"].get("dem_path")
        if dem_path:
            dem = ROOT / dem_path
            rows.append(
                {
                    "case_id": case["case_id"],
                    "artifact_id": "dem_cache_geotiff",
                    "relative_path": dem_path,
                    "exists": dem.exists(),
                    "size_bytes": dem.stat().st_size if dem.exists() else "",
                    "status": "available_cache" if dem.exists() else "missing",
                    "note": "DEM used by the archived run; resampled slope raster is not exported",
                }
            )
    return rows


def write_synthetic_tidal_evidence() -> None:
    """Copy the reproducible synthetic tidal test into the paper supplement."""
    if not SYNTHETIC_TIDAL_REPORT.exists():
        return

    report = read_json(SYNTHETIC_TIDAL_REPORT)
    payload = {
        "generated_from": str(SYNTHETIC_TIDAL_REPORT.relative_to(ROOT)).replace("\\", "/"),
        "generated_by": "scripts/paper/build_other_evidence.py",
        "scope": "synthetic unit/integration test of tidal shoreline normalization; not real-scene validation",
        "report": report,
    }
    write_json(OUTPUT / "synthetic_tidal_test_summary.json", payload)

    rows = []
    for stage, metadata in (
        ("reference_to_target_tide", report.get("reference_to_target_tide", {})),
        ("target_to_common_datum", report.get("target_to_common_datum", {})),
    ):
        rows.append({
            "case": report.get("case"),
            "stage": stage,
            "source_level_m": metadata.get("source_level_m"),
            "target_level_m": metadata.get("target_level_m"),
            "water_level_delta_m": metadata.get("water_level_delta_m"),
            "points_shifted": metadata.get("points_shifted"),
            "points_skipped": metadata.get("points_skipped"),
            "points_clipped_to_max_shift": metadata.get("points_clipped_to_max_shift"),
            "mean_abs_shift_m": metadata.get("mean_abs_shift_m"),
            "max_abs_shift_m": metadata.get("max_abs_shift_m"),
            "mean_local_slope_percent": metadata.get("mean_local_slope_percent"),
            "geometry_compatible": metadata.get("geometry_compatible"),
        })
    write_csv(OUTPUT / "synthetic_tidal_test_summary.csv", rows, list(rows[0]))


def write_processing_diagnostics(cases: list[dict]) -> None:
    """Export rich quality/processing metadata already retained in each archive."""
    consolidated = {
        "generated_from": "postprocessing_metadata.json and target_awei_metadata.json in four local archives",
        "generated_by": "scripts/paper/build_other_evidence.py",
        "scope": "execution diagnostics; no independent accuracy labels are inferred",
        "cases": [
            {
                "case_id": case["case_id"],
                "target_date": case["target_date"],
                "target_scene_id": case["target"]["scene_id"],
                "water_index": case["water_index"],
                "environment": case["environment"],
                "quality_diagnostics": case["quality_diagnostics"],
            }
            for case in cases
        ],
    }
    write_json(OUTPUT / "processing_diagnostics_2026.json", consolidated)

    rows = []
    for case in cases:
        q = case["quality_diagnostics"]
        water = case["water_index"].get("stats", {})
        rows.append({
            "case_id": case["case_id"],
            "target_date": case["target_date"],
            "awei_min": number(water.get("min")),
            "awei_max": number(water.get("max")),
            "awei_finite_count": integer(water.get("finite_count")),
            "cloud_excluded_ratio": number(nested_get(q, "cloud_exclusion", "excluded_ratio")),
            "cloud_edge_dropped_segments": integer(nested_get(q, "cloud_edge_noise_filter", "dropped_segments")),
            "seed_input_segments": integer(nested_get(q, "cloud_edge_temporal_seed_filter", "input_segments")),
            "seed_output_segments": integer(nested_get(q, "cloud_edge_temporal_seed_filter", "output_segments")),
            "seed_removed_runs": integer(nested_get(q, "cloud_edge_temporal_seed_filter", "removed_runs")),
            "seed_removed_points": integer(nested_get(q, "cloud_edge_temporal_seed_filter", "removed_points")),
            "guide_input_segments": integer(nested_get(q, "temporal_reference_guide", "input_segments")),
            "guide_reference_segments": integer(nested_get(q, "temporal_reference_guide", "reference_segments")),
            "guide_output_segments": integer(nested_get(q, "temporal_reference_guide", "output_segments")),
            "guide_supplement_segments": integer(nested_get(q, "temporal_reference_guide", "supplement_segments")),
            "guide_cloud_supplement_segments": integer(nested_get(q, "temporal_reference_guide", "cloud_supplement_segments")),
            "guide_bridge_mean_cloud_ratio": number(nested_get(q, "temporal_reference_guide", "bridge", "mean_cloud_bridge_ratio")),
            "guide_bridge_mean_length_m": number(nested_get(q, "temporal_reference_guide", "bridge", "mean_bridge_length_m")),
            "post_bridge_mean_cloud_ratio": number(nested_get(q, "temporal_reference_guide", "post_supplement_bridge", "mean_cloud_bridge_ratio")),
            "post_bridge_mean_length_m": number(nested_get(q, "temporal_reference_guide", "post_supplement_bridge", "mean_bridge_length_m")),
            "final_bridge_mean_cloud_ratio": number(nested_get(q, "final_temporal_gap_bridge", "mean_cloud_bridge_ratio")),
            "final_bridge_mean_length_m": number(nested_get(q, "final_temporal_gap_bridge", "mean_bridge_length_m")),
            "cloud_detour_corrections": integer(nested_get(q, "cloud_reference_detour_regularization", "corrected_detours")),
            "clear_anchor_vertices": integer(nested_get(q, "clear_observation_anchor", "anchored_vertices")),
            "final_guard_candidate": nested_get(q, "final_regularization_clear_guard", "selected_candidate"),
            "final_guard_before_anchor_mae_px": number(nested_get(q, "final_regularization_clear_guard", "before_clear_anchor_mae_px")),
            "final_guard_after_anchor_mae_px": number(nested_get(q, "final_regularization_clear_guard", "after_clear_anchor_mae_px")),
            "reference_guard_accepted": nested_get(q, "reference_shape_guard", "accepted"),
            "reference_guard_before_mae_px": number(nested_get(q, "reference_shape_guard", "before_reference_mae_px")),
            "reference_guard_after_mae_px": number(nested_get(q, "reference_shape_guard", "after_reference_mae_px")),
            "shoreline_refinement_input_segments": integer(nested_get(q, "shoreline_refinement", "input_segments")),
            "shoreline_refinement_output_segments": integer(nested_get(q, "shoreline_refinement", "output_segments")),
            "shoreline_refinement_dropped_short": integer(nested_get(q, "shoreline_refinement", "dropped_short_output_segments")),
            "land_boundary_input_vertices": integer(nested_get(q, "land_boundary_guard", "input_vertices")),
            "land_boundary_snapped_vertices": integer(nested_get(q, "land_boundary_guard", "snapped_vertices")),
            "final_tide_points_shifted": integer(nested_get(q, "tidal_datum_correction", "points_shifted")),
            "final_tide_points_skipped": integer(nested_get(q, "tidal_datum_correction", "points_skipped")),
            "final_tide_points_clipped": integer(nested_get(q, "tidal_datum_correction", "points_clipped_to_max_shift")),
        })
    write_csv(OUTPUT / "processing_diagnostics_2026.csv", rows, list(rows[0]))

    environment_rows = []
    for case in cases:
        ref = case["environment"].get("reference", {})
        target = case["environment"].get("target", {})
        environment_rows.append({
            "case_id": case["case_id"],
            "target_date": case["target_date"],
            "reference_scene_id": case["reference"]["scene_id"],
            "reference_tide_m": number(ref.get("tide_level_m")),
            "target_tide_m": number(target.get("tide_level_m")),
            "tide_delta_abs_m": number(abs(float(target.get("tide_level_m", 0.0)) - float(ref.get("tide_level_m", 0.0)))),
            "reference_tide_source": ref.get("tide_source"),
            "target_tide_source": target.get("tide_source"),
            "reference_tide_quality": ref.get("tide_source_quality"),
            "target_tide_quality": target.get("tide_source_quality"),
            "reference_datum": ref.get("tide_reference_datum"),
            "target_datum": target.get("tide_reference_datum"),
            "reference_wave_height_m": number(ref.get("wave_height_m")),
            "target_wave_height_m": number(target.get("wave_height_m")),
            "reference_wave_period_s": number(ref.get("wave_period_s")),
            "target_wave_period_s": number(target.get("wave_period_s")),
            "reference_wave_direction_deg": number(ref.get("wave_direction_deg")),
            "target_wave_direction_deg": number(target.get("wave_direction_deg")),
            "reference_current_velocity_kmh": number(ref.get("ocean_current_velocity_kmh")),
            "target_current_velocity_kmh": number(target.get("ocean_current_velocity_kmh")),
            "reference_sea_state": ref.get("sea_state_quality"),
            "target_sea_state": target.get("sea_state_quality"),
        })
    write_csv(OUTPUT / "environmental_context_2026.csv", environment_rows, list(environment_rows[0]))


def write_availability_report(cases: list[dict]) -> None:
    rows = []
    for case in cases:
        rows.append(
            f"| {case['case_id']} | {case['target_date']} | {case['target']['scene_id']} | "
            f"{case['target']['scene_cloud_cover_pct']:.2f}% | {case['target']['aoi_clear_pct_log']:.1f}% | "
            f"{case['diagnostics']['awei_only_segments']} | {case['diagnostics']['final_temporal_segments']} | "
            f"{case['diagnostics']['final_max_shift_m']:.2f} m |"
        )
    content = """# Generated evidence supplement

This directory is generated by `scripts/paper/build_other_evidence.py` from the four local AWEI archive logs and JSON files. It contains only values available in those artifacts or explicitly derived from them.

## Generated tables

- `case_manifest_2026.json`: structured scene, mask and diagnostic manifest.
- `run_summary_2026.csv`: one row per archived target case.
- `reference_candidates_2026.csv`: candidates listed in the logs and the selected scene.
- `tide_shift_diagnostics_2026.csv`: target/reference levels and aggregate shifts.
- `slope_statistics_2026.csv`: available aggregate slope-window diagnostics; full raster percentiles are unavailable.
- `displacement_statistics_2026.csv`: available shift counts and mean/max displacement.
- `provenance_summary_2026.csv`: aggregate observed/temporal-guide/final counters; it is not vertex-level provenance.
- `artifact_inventory_2026.csv`: available/missing requested artifacts per case.
- `gap_metrics_2026.csv`: schema only; no rows are emitted because per-gap records were not archived.
- `geometry_provenance_2026.csv`: schema only; no rows are emitted because geometries were not archived.
- `processing_diagnostics_2026.csv`: filtering, bridge, guard, refinement and AWEI statistics retained by the archive.
- `processing_diagnostics_2026.json`: consolidated nested diagnostics for the same stages.
- `environmental_context_2026.csv`: archived tide, wave, current and sea-state context for target/reference scenes.
- `synthetic_tidal_test_summary.json` and `synthetic_tidal_test_summary.csv`: reproducible synthetic tidal-correction diagnostics, separate from the four real-scene archives.

## Four-case diagnostic summary

| Case | Target date | Target scene | Cloud | AOI clear | AWEI-only segments | Final segments | Final max shift |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
""" + "\n".join(rows) + "\n\n" + """## Evidence boundary

The generated values are execution diagnostics. They do not establish independent shoreline accuracy, correct-gap rate, observed/reference length fractions, or datum correctness. Empty schema-only files are intentional and should be populated only after the pipeline exports per-gap and geometry provenance records.

Generated at: `""" + datetime.now(timezone.utc).isoformat() + "`\n"
    (OUTPUT / "README.md").write_text(content, encoding="utf-8")


def main() -> int:
    case_roots = sorted(
        item for item in ROOT.glob("data/output_awei_target_*") if item.is_dir() and CASE_PATTERN.match(item.name)
    )
    if len(case_roots) != 4:
        raise SystemExit(f"Expected four archived AWEI cases, found {len(case_roots)}")

    cases = []
    candidates = []
    for case_root in case_roots:
        case, candidate_rows = parse_case(case_root)
        cases.append(case)
        candidates.extend(candidate_rows)

    cases.sort(key=lambda item: item["target_date"])
    candidates.sort(key=lambda item: (item["case_id"], item["role"], item["candidate_scene_id"]))

    OUTPUT.mkdir(parents=True, exist_ok=True)
    write_json(OUTPUT / "case_manifest_2026.json", {
        "generated_from": "local archived logs and compact JSON diagnostics",
        "generated_by": "scripts/paper/build_other_evidence.py",
        "case_count": len(cases),
        "cases": cases,
    })

    summary_fields = [
        "case_id", "target_date", "target_scene_id", "acquired_at_utc", "scene_cloud_cover_pct",
        "aoi_clear_pct_log", "valid_observation_pct_derived", "nodata_pct_log", "raster_size", "crs",
        "reference_date", "reference_scene_id", "reference_acquired_at_utc", "reference_aoi_clear_pct",
        "reference_tide_m", "target_tide_m", "tide_delta_abs_m", "awei_only_segments", "final_temporal_segments",
        "guide_input_segments", "guide_output_segments", "supplement_segments", "cloud_supplement_segments",
        "reference_norm_mean_shift_m", "reference_norm_max_shift_m", "final_mean_shift_m", "final_max_shift_m",
        "final_points_shifted", "final_points_skipped", "final_points_clipped", "boundary_guard_snaps",
        "tide_source", "tide_source_quality",
    ]
    summary_rows = []
    for case in cases:
        target = case["target"]
        reference = case["reference"]
        diagnostics = case["diagnostics"]
        summary_rows.append({
            "case_id": case["case_id"],
            "target_date": case["target_date"],
            "target_scene_id": target["scene_id"],
            "acquired_at_utc": target["acquired_at_utc"],
            "scene_cloud_cover_pct": target["scene_cloud_cover_pct"],
            "aoi_clear_pct_log": target["aoi_clear_pct_log"],
            "valid_observation_pct_derived": target["valid_observation_pct_derived"],
            "nodata_pct_log": target["nodata_pct_log"],
            "raster_size": target["raster_size"],
            "crs": target["crs"],
            "reference_date": reference["date"],
            "reference_scene_id": reference["scene_id"],
            "reference_acquired_at_utc": reference["acquired_at_utc"],
            "reference_aoi_clear_pct": reference["aoi_clear_pct"],
            "reference_tide_m": diagnostics["reference_tide_m"],
            "target_tide_m": diagnostics["target_tide_m"],
            "tide_delta_abs_m": diagnostics["tide_delta_abs_m"],
            "awei_only_segments": diagnostics["awei_only_segments"],
            "final_temporal_segments": diagnostics["final_temporal_segments"],
            "guide_input_segments": diagnostics["guide_input_segments"],
            "guide_output_segments": diagnostics["guide_output_segments"],
            "supplement_segments": diagnostics["supplement_segments"],
            "cloud_supplement_segments": diagnostics["cloud_supplement_segments"],
            "reference_norm_mean_shift_m": diagnostics["reference_norm_mean_shift_m"],
            "reference_norm_max_shift_m": diagnostics["reference_norm_max_shift_m"],
            "final_mean_shift_m": diagnostics["final_mean_shift_m"],
            "final_max_shift_m": diagnostics["final_max_shift_m"],
            "final_points_shifted": diagnostics["final_points_shifted"],
            "final_points_skipped": diagnostics["final_points_skipped"],
            "final_points_clipped": diagnostics["final_points_clipped"],
            "boundary_guard_snaps": diagnostics["boundary_guard_snaps"],
            "tide_source": diagnostics["tide_source"],
            "tide_source_quality": diagnostics["tide_quality"],
        })
    write_csv(OUTPUT / "run_summary_2026.csv", summary_rows, summary_fields)
    write_csv(OUTPUT / "reference_candidates_2026.csv", candidates, [
        "case_id", "role", "candidate_date", "candidate_scene_id", "candidate_acquired_at_utc",
        "scene_cloud_cover_pct", "selected", "selection_rule",
    ])

    tide_rows = []
    slope_rows = []
    displacement_rows = []
    provenance_rows = []
    for case in cases:
        d = case["diagnostics"]
        s = case["slope"]
        tide_rows.append({
            "case_id": case["case_id"],
            "target_date": case["target_date"],
            "reference_tide_m": d["reference_tide_m"],
            "target_tide_m": d["target_tide_m"],
            "tide_delta_abs_m": d["tide_delta_abs_m"],
            "reference_norm_mean_shift_m": d["reference_norm_mean_shift_m"],
            "reference_norm_max_shift_m": d["reference_norm_max_shift_m"],
            "final_mean_shift_m": d["final_mean_shift_m"],
            "final_max_shift_m": d["final_max_shift_m"],
            "tide_source": d["tide_source"],
            "tide_source_quality": d["tide_quality"],
            "target_datum_m": d["target_datum_m"],
        })
        slope_rows.append({
            "case_id": case["case_id"],
            "target_date": case["target_date"],
            "mean_local_slope_percent": s["mean_local_slope_percent"],
            "mean_slope_window_std_percent": s["mean_slope_window_std_percent"],
            "mean_slope_sample_count": s["mean_slope_sample_count"],
            "robust_window_px": s["robust_window_px"],
            "robust_percentile": s["robust_percentile"],
            "p5_percent": "",
            "median_percent": "",
            "p95_percent": "",
            "missing_distribution_reason": "full slope raster was not archived; only correction aggregate was saved",
        })
        displacement_rows.append({
            "case_id": case["case_id"],
            "target_date": case["target_date"],
            "reference_norm_mean_shift_m": d["reference_norm_mean_shift_m"],
            "reference_norm_max_shift_m": d["reference_norm_max_shift_m"],
            "final_mean_shift_m": d["final_mean_shift_m"],
            "final_max_shift_m": d["final_max_shift_m"],
            "points_shifted": d["final_points_shifted"],
            "points_skipped": d["final_points_skipped"],
            "points_clipped_to_max_shift": d["final_points_clipped"],
            "maximum_configured_shift_m": 250.0,
        })
        provenance_rows.append({
            "case_id": case["case_id"],
            "target_date": case["target_date"],
            "observed_awei_segment_count": d["awei_only_segments"],
            "temporal_guide_input_segments": d["guide_input_segments"],
            "temporal_guide_supplement_segments": d["supplement_segments"],
            "cloud_supplement_segments": d["cloud_supplement_segments"],
            "final_segment_count": d["final_temporal_segments"],
            "observed_length_m": "",
            "reconstructed_length_m": "",
            "final_length_m": "",
            "f_target": "",
            "f_ref": "",
            "provenance_status": "aggregate counters only; geometry was not archived",
        })
    write_csv(OUTPUT / "tide_shift_diagnostics_2026.csv", tide_rows, list(tide_rows[0]))
    write_csv(OUTPUT / "slope_statistics_2026.csv", slope_rows, list(slope_rows[0]))
    write_csv(OUTPUT / "displacement_statistics_2026.csv", displacement_rows, list(displacement_rows[0]))
    write_csv(OUTPUT / "provenance_summary_2026.csv", provenance_rows, list(provenance_rows[0]))

    artifact_rows = build_artifact_inventory(cases)
    write_csv(OUTPUT / "artifact_inventory_2026.csv", artifact_rows, list(artifact_rows[0]))

    write_csv(OUTPUT / "gap_metrics_2026.csv", [], [
        "case_id", "gap_id", "candidate", "accepted", "cause", "gap_length_m", "endpoint_distance_m",
        "cloud_overlap_ratio", "reference_date", "reference_segment_id", "reference_segment_length_m",
        "rejection_reason", "geometry_wkt_or_geojson",
    ])
    write_csv(OUTPUT / "geometry_provenance_2026.csv", [], [
        "case_id", "segment_id", "source_class", "source_scene_id", "normalization_stage",
        "smoothed", "snapped", "accepted", "geometry_wkt_or_geojson",
    ])
    write_processing_diagnostics(cases)
    write_synthetic_tidal_evidence()
    write_availability_report(cases)
    print(f"Generated evidence supplement in {OUTPUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
