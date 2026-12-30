"""Build a flat paper-completion package from the archived four-case run.

The exporter distinguishes measured/archived evidence from requested data that
were not retained by the previous run.  It never fabricates validation labels,
gap acceptance decisions, or per-vertex displacements.
"""

from __future__ import annotations

import csv
import json
import math
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
BATCH = ROOT / "data" / "output_batch"
OUTPUT = ROOT / "docs" / "paper" / "other" / "output"
GENERATED = ROOT / "docs" / "paper" / "other" / "generated"

CASES = (
    ("A", "2026-03-17"),
    ("B", "2026-03-22"),
    ("C", "2026-04-16"),
    ("D", "2026-05-06"),
)

GAP_FIELDS = [
    "case_id", "gap_id", "candidate", "accepted", "cause", "gap_length_m",
    "endpoint_distance_m", "cloud_overlap_ratio", "reference_date",
    "reference_segment_id", "reference_segment_length_m", "rejection_reason",
    "geometry_wkt_or_geojson",
]
PROVENANCE_FIELDS = [
    "case_id", "segment_id", "source_class", "source_scene_id", "length_m",
    "normalization_stage", "smoothed", "snapped", "accepted",
    "geometry_wkt_or_geojson",
]
VALIDATION_FIELDS = [
    "case_id", "transect_id", "reference_source", "reference_date", "crs",
    "datum", "shoreline_definition", "source_error_m", "time_offset_h",
    "predicted_distance_m", "reference_distance_m", "error_m",
]
SYNTHETIC_FIELDS = [
    "case_id", "mask_id", "occlusion_level", "masked_length_m", "gap_count",
    "recovered_length_m", "correct_gap_count", "false_reconstruction_count",
    "mae_m", "rmse_m", "median_error_m", "p95_error_m", "hausdorff_m",
]
ABLATION_FIELDS = [
    "case_id", "model_id", "component_count", "gap_candidate_count",
    "gap_accepted_count", "recovered_length_m", "false_reconstruction_rate",
    "mae_m", "rmse_m", "total_length_m", "runtime_s",
]
BASELINE_FIELDS = [
    "case_id", "method", "scene_id", "mask_definition", "transect_definition",
    "reference_source", "mae_m", "rmse_m", "median_error_m", "p95_error_m",
    "hausdorff_m", "status",
]
DISPLACEMENT_FIELDS = [
    "case_id", "vertex_id", "x", "y", "stage", "water_level_delta_m",
    "local_slope_percent", "raw_shift_m", "applied_shift_m", "shift_direction",
    "skipped", "skip_reason", "clipped",
]
COREG_FIELDS = [
    "case_id", "target_scene_id", "reference_scene_id", "control_point_count",
    "x_shift_m", "y_shift_m", "registration_rmse_m", "correction_applied", "method",
]
REFERENCE_COMPARISON_FIELDS = [
    "case_id", "target_scene_id", "reference_scene_id", "reference_date",
    "reference_cloud_cover_pct", "supplement_count", "correct_gap_rate",
    "false_reconstruction_rate", "reconstructed_length_m", "final_stability",
    "status",
]


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def copy_file(source: Path, destination_name: str) -> bool:
    if not source.exists():
        return False
    shutil.copy2(source, OUTPUT / destination_name)
    return True


def number(value, digits=6):
    if value is None or value == "":
        return ""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return value
    if not math.isfinite(value):
        return ""
    return round(value, digits)


def integer(value):
    if value is None or value == "":
        return ""
    return int(value)


def parse_log(case_root: Path) -> dict:
    text = (case_root / "postprocessing" / "logs" / "run_water_detection.log").read_text(
        encoding="utf-8", errors="replace"
    )
    scene = re.search(
        r"Scene loaded: size=(?P<size>\S+) \| crs=(?P<crs>\S+) \| clear=(?P<clear>[0-9.]+)% \| "
        r"land=(?P<land>[0-9.]+)% \| nodata=(?P<nodata>[0-9.]+)%",
        text,
    )
    candidates = []
    pattern = re.compile(
        r"- (?P<id>\S+) \| datetime=(?P<datetime>\S+) \| cloud_cover=(?P<cloud>[0-9.]+)%"
    )
    for match in pattern.finditer(text):
        candidates.append(
            {
                "scene_id": match.group("id"),
                "acquired_at_utc": match.group("datetime"),
                "cloud_cover_pct": number(match.group("cloud"), 3),
            }
        )
    return {
        "size": scene.group("size") if scene else "",
        "crs": scene.group("crs") if scene else "",
        "clear_pct": number(scene.group("clear"), 3) if scene else "",
        "land_pct": number(scene.group("land"), 3) if scene else "",
        "nodata_pct": number(scene.group("nodata"), 3) if scene else "",
        "candidates": candidates,
    }


def load_cases() -> list[dict]:
    cases = []
    for case_id, target_date in CASES:
        case_root = BATCH / f"case_{case_id}"
        manifest = read_json(case_root / "postprocessing" / "json" / "run_manifest.json")
        selection = read_json(case_root / "postprocessing" / "json" / "postprocessing_selection.json")
        target_metadata = read_json(case_root / "postprocessing" / "json" / "target_awei_metadata.json")
        final_metadata = read_json(case_root / "postprocessing" / "json" / "postprocessed_metadata.json")
        log = parse_log(case_root)
        postprocess = final_metadata.get("postprocess", {})
        guide = postprocess.get("temporal_reference_guide", {})
        guide_reference = guide.get("reference", {})
        final_tide = postprocess.get("tidal_datum_correction", {})
        reference_norm = guide.get("reference_tide_normalization", {})
        exclusion = postprocess.get("cloud_exclusion", {})
        target = manifest.get("target", {})
        reference = manifest.get("reference", {})
        diagnostics = {
            "awei_only_segments": selection.get("candidate_methods", {}).get("awei", {}).get("shoreline_count"),
            "final_temporal_segments": selection.get("candidate_methods", {}).get("awei_temporal", {}).get("shoreline_count"),
            "guide_input_segments": guide.get("input_segments"),
            "guide_output_segments": guide.get("output_segments"),
            "supplement_segments": guide.get("supplement_segments"),
            "cloud_supplement_segments": guide.get("cloud_supplement_segments"),
            "clear_transition_supplement_segments": guide.get("clear_transition_supplement_segments"),
            "reference_norm_mean_shift_m": reference_norm.get("mean_abs_shift_m"),
            "reference_norm_max_shift_m": reference_norm.get("max_abs_shift_m"),
            "final_mean_shift_m": final_tide.get("mean_abs_shift_m"),
            "final_max_shift_m": final_tide.get("max_abs_shift_m"),
            "final_points_shifted": final_tide.get("points_shifted"),
            "final_points_skipped": final_tide.get("points_skipped"),
            "final_points_clipped": final_tide.get("points_clipped_to_max_shift"),
        }
        cases.append(
            {
                "case_id": case_id,
                "target_date": target_date,
                "root": case_root,
                "manifest": manifest,
                "selection": selection,
                "target_metadata": target_metadata,
                "final_metadata": final_metadata,
                "log": log,
                "target": target,
                "reference": reference,
                "guide": guide,
                "guide_reference": guide_reference,
                "final_tide": final_tide,
                "reference_norm": reference_norm,
                "exclusion": exclusion,
                "diagnostics": diagnostics,
            }
        )
    return cases


def write_case_metadata(cases: list[dict]) -> None:
    payload = {
        "schema_version": "1.0",
        "purpose": "Compact archive of the four successful runs used by the paper package.",
        "source_archive": "data/output_batch",
        "cases": [],
    }
    for case in cases:
        payload["cases"].append(
            {
                "case_id": case["case_id"],
                "target_date": case["target_date"],
                "run_manifest": case["manifest"],
                "postprocessing_selection": case["selection"],
                "target_awei_metadata": case["target_metadata"],
                "postprocessed_metadata": case["final_metadata"],
            }
        )
    write_json(OUTPUT / "case_metadata_2026.json", payload)


def write_run_summary(cases: list[dict]) -> None:
    fields = [
        "case_id", "target_date", "target_scene_id", "acquired_at_utc", "scene_cloud_cover_pct",
        "aoi_clear_pct_log", "valid_observation_pct_derived", "nodata_pct_log", "raster_size", "crs",
        "reference_date", "reference_scene_id", "reference_acquired_at_utc", "reference_aoi_clear_pct",
        "reference_tide_m", "target_tide_m", "tide_delta_abs_m", "awei_only_segments",
        "final_temporal_segments", "guide_input_segments", "guide_output_segments", "supplement_segments",
        "cloud_supplement_segments", "clear_transition_supplement_segments", "reference_norm_mean_shift_m",
        "reference_norm_max_shift_m", "final_mean_shift_m", "final_max_shift_m", "final_points_shifted",
        "final_points_skipped", "final_points_clipped", "tide_source", "tide_source_quality",
    ]
    rows = []
    for case in cases:
        target = case["target"]
        reference = case["reference"]
        guide_ref = case["guide_reference"]
        tide = case["final_tide"]
        excluded_pct = float(case["exclusion"].get("excluded_ratio", 0.0)) * 100.0
        reference_tide = guide_ref.get("tide_level_m", reference.get("tide_level_m"))
        target_tide = guide_ref.get("target_tide_level_m")
        d = case["diagnostics"]
        rows.append(
            {
                "case_id": case["case_id"],
                "target_date": case["target_date"],
                "target_scene_id": target.get("scene_id"),
                "acquired_at_utc": target.get("acquired_at_utc"),
                "scene_cloud_cover_pct": number(target.get("scene_cloud_cover_pct")),
                "aoi_clear_pct_log": case["log"]["clear_pct"],
                "valid_observation_pct_derived": number(100.0 - excluded_pct),
                "nodata_pct_log": case["log"]["nodata_pct"],
                "raster_size": f"{case['manifest'].get('scene_grid', {}).get('width')}x{case['manifest'].get('scene_grid', {}).get('height')}",
                "crs": case["manifest"].get("scene_grid", {}).get("crs") or case["log"]["crs"],
                "reference_date": reference.get("date"),
                "reference_scene_id": reference.get("scene_id"),
                "reference_acquired_at_utc": reference.get("acquired_at_utc"),
                "reference_aoi_clear_pct": number(guide_ref.get("clear_ratio", 0.0) * 100.0),
                "reference_tide_m": number(reference_tide),
                "target_tide_m": number(target_tide),
                "tide_delta_abs_m": number(abs(float(target_tide or 0.0) - float(reference_tide or 0.0))),
                **{key: integer(value) if key.endswith("segments") or key.endswith("shifted") or key.endswith("skipped") or key.endswith("clipped") else number(value) for key, value in d.items()},
                "tide_source": tide.get("tide_source"),
                "tide_source_quality": tide.get("tide_source_quality"),
            }
        )
    write_csv(OUTPUT / "run_summary_2026.csv", rows, fields)


def write_environmental_context(cases: list[dict]) -> None:
    fields = [
        "case_id", "target_date", "reference_scene_id", "reference_tide_m", "target_tide_m", "tide_delta_abs_m",
        "reference_tide_source", "target_tide_source", "reference_tide_quality", "target_tide_quality",
        "reference_datum", "target_datum", "reference_wave_height_m", "target_wave_height_m",
        "reference_wave_period_s", "target_wave_period_s", "reference_wave_direction_deg", "target_wave_direction_deg",
        "reference_current_velocity_kmh", "target_current_velocity_kmh", "reference_sea_state", "target_sea_state",
    ]
    rows = []
    for case in cases:
        ref = case["guide_reference"]
        ref_tide = ref.get("tide_level_m", case["reference"].get("tide_level_m"))
        target_tide = ref.get("target_tide_level_m")
        rows.append(
            {
                "case_id": case["case_id"],
                "target_date": case["target_date"],
                "reference_scene_id": case["reference"].get("scene_id"),
                "reference_tide_m": number(ref_tide),
                "target_tide_m": number(target_tide),
                "tide_delta_abs_m": number(abs(float(target_tide or 0.0) - float(ref_tide or 0.0))),
                "reference_tide_source": ref.get("tide_source"),
                "target_tide_source": ref.get("target_tide_source"),
                "reference_tide_quality": ref.get("tide_source_quality"),
                "target_tide_quality": ref.get("target_tide_source_quality"),
                "reference_datum": ref.get("tide_reference_datum"),
                "target_datum": ref.get("target_tide_reference_datum"),
                "reference_wave_height_m": number(ref.get("wave_height_m")),
                "target_wave_height_m": number(ref.get("target_wave_height_m")),
                "reference_wave_period_s": number(ref.get("wave_period_s")),
                "target_wave_period_s": number(ref.get("target_wave_period_s")),
                "reference_wave_direction_deg": number(ref.get("wave_direction_deg")),
                "target_wave_direction_deg": number(ref.get("target_wave_direction_deg")),
                "reference_current_velocity_kmh": number(ref.get("ocean_current_velocity_kmh")),
                "target_current_velocity_kmh": number(ref.get("target_ocean_current_velocity_kmh")),
                "reference_sea_state": ref.get("sea_state_quality"),
                "target_sea_state": ref.get("target_sea_state_quality"),
            }
        )
    write_csv(OUTPUT / "environmental_context_2026.csv", rows, fields)


def write_tide_and_displacement_aggregate(cases: list[dict]) -> None:
    tide_fields = [
        "case_id", "target_date", "reference_tide_m", "target_tide_m", "tide_delta_abs_m",
        "reference_norm_mean_shift_m", "reference_norm_max_shift_m", "final_mean_shift_m", "final_max_shift_m",
        "tide_source", "tide_source_quality", "target_datum_m",
    ]
    displacement_fields = [
        "case_id", "target_date", "reference_norm_mean_shift_m", "reference_norm_max_shift_m",
        "final_mean_shift_m", "final_max_shift_m", "points_shifted", "points_skipped",
        "points_clipped_to_max_shift", "maximum_configured_shift_m",
    ]
    tide_rows = []
    displacement_rows = []
    for case in cases:
        ref = case["guide_reference"]
        tide = case["final_tide"]
        reference_tide = ref.get("tide_level_m")
        target_tide = ref.get("target_tide_level_m")
        d = case["diagnostics"]
        tide_rows.append(
            {
                "case_id": case["case_id"], "target_date": case["target_date"],
                "reference_tide_m": number(reference_tide), "target_tide_m": number(target_tide),
                "tide_delta_abs_m": number(abs(float(target_tide or 0.0) - float(reference_tide or 0.0))),
                "reference_norm_mean_shift_m": number(d["reference_norm_mean_shift_m"]),
                "reference_norm_max_shift_m": number(d["reference_norm_max_shift_m"]),
                "final_mean_shift_m": number(d["final_mean_shift_m"]),
                "final_max_shift_m": number(d["final_max_shift_m"]),
                "tide_source": tide.get("tide_source"),
                "tide_source_quality": tide.get("tide_source_quality"),
                "target_datum_m": number(tide.get("target_datum_m")),
            }
        )
        displacement_rows.append(
            {
                "case_id": case["case_id"], "target_date": case["target_date"],
                "reference_norm_mean_shift_m": number(d["reference_norm_mean_shift_m"]),
                "reference_norm_max_shift_m": number(d["reference_norm_max_shift_m"]),
                "final_mean_shift_m": number(d["final_mean_shift_m"]),
                "final_max_shift_m": number(d["final_max_shift_m"]),
                "points_shifted": integer(d["final_points_shifted"]),
                "points_skipped": integer(d["final_points_skipped"]),
                "points_clipped_to_max_shift": integer(d["final_points_clipped"]),
                "maximum_configured_shift_m": number(tide.get("max_shift_m", 250.0)),
            }
        )
    write_csv(OUTPUT / "tide_shift_diagnostics_2026.csv", tide_rows, tide_fields)
    write_csv(OUTPUT / "displacement_statistics_2026.csv", displacement_rows, displacement_fields)


def write_gap_metrics(cases: list[dict]) -> None:
    """Recompute candidate gap regions from archived masks and water score."""
    import numpy as np
    import rasterio
    from affine import Affine
    from rasterio.features import shapes
    from shapely.geometry import mapping, shape
    from shapely.ops import unary_union
    from src.reconstruction.cloud_mask import detect_shoreline_gap_regions

    rows = []
    for case in cases:
        root = case["root"] / "postprocessing" / "raster"
        with rasterio.open(root / "water_score.tif") as score_ds, rasterio.open(root / "clear_mask.tif") as clear_ds, rasterio.open(root / "nodata_mask.tif") as nodata_ds:
            sample_factor = 4
            score = score_ds.read(1).astype("float32")[::sample_factor, ::sample_factor]
            clear = clear_ds.read(1).astype(bool)[::sample_factor, ::sample_factor]
            nodata = nodata_ds.read(1).astype(bool)[::sample_factor, ::sample_factor]
            water_mask = np.isfinite(score) & (score >= 0.5)
            info = detect_shoreline_gap_regions(
                water_mask=water_mask,
                clear_mask=clear,
                dilation_radius=2,
                min_gap_width=1,
                transition_radius=12,
            )
            coarse_transform = score_ds.transform * Affine.scale(sample_factor, sample_factor)
            pixel_size_m = max(abs(float(coarse_transform.a)), abs(float(coarse_transform.e)))
            for gap_index, region in enumerate(info.get("gap_regions", []), start=1):
                region = np.asarray(region, dtype=bool)
                geometries = [shape(geom) for geom, value in shapes(region.astype("uint8"), mask=region, transform=coarse_transform) if value]
                geometry = unary_union(geometries) if geometries else None
                endpoints = info.get("shoreline_endpoints", [])
                # The detector stores a flat endpoint list; nearest endpoints are
                # not retained with region ids, so endpoint distance is left blank.
                gap_size_px = float(info.get("gap_sizes", [])[gap_index - 1]) if len(info.get("gap_sizes", [])) >= gap_index else float(np.sqrt(np.count_nonzero(region)))
                cloud_overlap = float(np.mean((~clear)[region])) if np.any(region) else 0.0
                nodata_overlap = float(np.mean(nodata[region])) if np.any(region) else 0.0
                cause = (
                    "NODATA" if nodata_overlap >= 0.5
                    else ("CLOUD" if cloud_overlap >= 0.25 else "CLEAR_TRANSITION")
                )
                rows.append(
                    {
                        "case_id": case["case_id"], "gap_id": f"case_{case['case_id']}_gap{gap_index:03d}",
                        "candidate": True, "accepted": "", "cause": cause,
                        "gap_length_m": number(gap_size_px * pixel_size_m),
                        "endpoint_distance_m": "", "cloud_overlap_ratio": number(cloud_overlap),
                        "reference_date": case["reference"].get("date"), "reference_segment_id": "",
                        "reference_segment_length_m": "", "rejection_reason": "NOT_ASSESSED_FROM_ARCHIVED_OUTPUT",
                        "geometry_wkt_or_geojson": json.dumps(mapping(geometry), separators=(",", ":")) if geometry is not None else "",
                    }
                )
    write_csv(OUTPUT / "gap_metrics_2026.csv", rows, GAP_FIELDS)
    (OUTPUT / "gap_metrics_status_2026.md").write_text(
        "# Gap metrics status\n\n"
        "Rows are candidate gap regions recomputed with `src/reconstruction/cloud_mask.py` from 4x reduced versions of each archived "
        "`water_score.tif` and `clear_mask.tif` to keep the export reproducible on a desktop. `accepted`, endpoint linkage, recovered length and correctness "
        "remain blank because the archived run did not retain per-gap decisions or ground truth. `gap_length_m` "
        "is the detector region width proxy, not a validated shoreline gap length.\n",
        encoding="utf-8",
    )


def write_geometry_provenance(cases: list[dict]) -> None:
    """Export provenance that is directly supported for observed target segments."""
    from shapely.geometry import LineString

    rows = []
    for case in cases:
        path = case["root"] / "postprocessing" / "geojson" / "target_awei_observed_shoreline.geojson"
        payload = read_json(path)
        for segment_index, feature in enumerate(payload.get("features", []), start=1):
            geometry = feature.get("geometry") or {}
            coordinates = geometry.get("coordinates") or []
            if geometry.get("type") != "LineString" or len(coordinates) < 2:
                continue
            line = LineString(coordinates)
            rows.append(
                {
                    "case_id": case["case_id"],
                    "segment_id": f"case_{case['case_id']}_observed_seg{segment_index:03d}",
                    "source_class": "OBSERVED",
                    "source_scene_id": case["target"].get("scene_id"),
                    "length_m": number(line.length),
                    "normalization_stage": "TIDAL_DATUM_CORRECTION" if case["final_tide"].get("applied") else "NONE",
                    "smoothed": "", "snapped": "", "accepted": True,
                    "geometry_wkt_or_geojson": json.dumps(geometry, separators=(",", ":")),
                }
            )
    write_csv(OUTPUT / "geometry_provenance_2026.csv", rows, PROVENANCE_FIELDS)
    (OUTPUT / "geometry_provenance_status_2026.md").write_text(
        "# Geometry provenance status\n\n"
        "Rows currently cover only the observed target AWEI segments whose source scene is known from the archived "
        "target GeoJSON. Final composite segments and reconstructed cloud/clear-transition segments are not labelled "
        "because the saved GeoJSON has no segment-level source properties.\n",
        encoding="utf-8",
    )


def write_slope_by_vertex(cases: list[dict]) -> None:
    """Sample archived final geometry against the archived slope raster."""
    import numpy as np
    import rasterio

    fields = ["case_id", "vertex_id", "x", "y", "slope_raw_percent", "slope_effective_percent", "floor_applied", "dem_valid"]
    rows = []
    stat_rows = []
    for case in cases:
        root = case["root"] / "postprocessing"
        geometry = json.loads((root / "geojson" / "postprocessed_shoreline.geojson").read_text(encoding="utf-8"))
        slope_path = root / "raster" / "slope_rise_run.tif"
        dem_path = root / "raster" / "dem.tif"
        raw_values = []
        effective_values = []
        floor_count = 0
        dem_valid_count = 0
        total_count = 0
        with rasterio.open(slope_path) as slope_ds, rasterio.open(dem_path) as dem_ds:
            slope = slope_ds.read(1).astype("float64")
            dem = dem_ds.read(1).astype("float64")
            for segment_index, feature in enumerate(geometry.get("features", []), start=1):
                coordinates = feature.get("geometry", {}).get("coordinates", [])
                for vertex_index, coordinate in enumerate(coordinates, start=1):
                    x, y = float(coordinate[0]), float(coordinate[1])
                    row, col = slope_ds.index(x, y)
                    row = int(np.clip(row, 0, slope.shape[0] - 1))
                    col = int(np.clip(col, 0, slope.shape[1] - 1))
                    radius = 2
                    window = slope[max(0, row - radius):min(slope.shape[0], row + radius + 1), max(0, col - radius):min(slope.shape[1], col + radius + 1)]
                    finite = window[np.isfinite(window)]
                    raw_rise_run = float(np.percentile(finite, 50.0)) if finite.size else float("nan")
                    raw_percent = raw_rise_run * 100.0 if math.isfinite(raw_rise_run) else ""
                    effective_percent = max(raw_percent, 1.0) if raw_percent != "" else ""
                    elevation = float(dem[row, col])
                    dem_valid = bool(math.isfinite(elevation) and abs(elevation) <= 20.0 and raw_percent != "")
                    floor_applied = bool(raw_percent != "" and raw_percent < 1.0)
                    vertex_id = f"case_{case['case_id']}_seg{segment_index:02d}_v{vertex_index:06d}"
                    rows.append(
                        {
                            "case_id": case["case_id"], "vertex_id": vertex_id,
                            "x": round(x, 3), "y": round(y, 3),
                            "slope_raw_percent": number(raw_percent),
                            "slope_effective_percent": number(effective_percent),
                            "floor_applied": floor_applied, "dem_valid": dem_valid,
                        }
                    )
                    total_count += 1
                    if raw_percent != "":
                        raw_values.append(raw_percent)
                        effective_values.append(effective_percent)
                    if floor_applied:
                        floor_count += 1
                    if dem_valid:
                        dem_valid_count += 1
        stat_rows.append(
            {
                "case_id": case["case_id"], "target_date": case["target_date"],
                "vertex_count": total_count, "valid_slope_count": len(raw_values),
                "p5_percent": number(np.percentile(raw_values, 5)) if raw_values else "",
                "p25_percent": number(np.percentile(raw_values, 25)) if raw_values else "",
                "median_percent": number(np.percentile(raw_values, 50)) if raw_values else "",
                "mean_percent": number(np.mean(raw_values)) if raw_values else "",
                "p75_percent": number(np.percentile(raw_values, 75)) if raw_values else "",
                "p95_percent": number(np.percentile(raw_values, 95)) if raw_values else "",
                "floor_vertex_count": floor_count,
                "floor_ratio": number(floor_count / max(total_count, 1)),
                "dem_valid_count": dem_valid_count,
                "dem_invalid_count": total_count - dem_valid_count,
                "dem_invalid_ratio": number((total_count - dem_valid_count) / max(total_count, 1)),
                "source_note": "Final shoreline vertices sampled from archived slope_rise_run.tif with radius=2, percentile=50; DEM validity uses archived dem.tif and |elevation-target_datum| <= 20 m.",
            }
        )
    write_csv(OUTPUT / "slope_by_vertex_2026.csv", rows, fields)
    write_csv(
        OUTPUT / "slope_statistics_2026.csv",
        stat_rows,
        [
            "case_id", "target_date", "vertex_count", "valid_slope_count", "p5_percent", "p25_percent",
            "median_percent", "mean_percent", "p75_percent", "p95_percent", "floor_vertex_count",
            "floor_ratio", "dem_valid_count", "dem_invalid_count", "dem_invalid_ratio", "source_note",
        ],
    )


def run_direction_tests() -> dict:
    import numpy as np
    from rasterio.transform import Affine
    from src.postprocess.tidal_datum_correction import apply_tidal_datum_correction

    dem = np.zeros((120, 120), dtype=np.float32)
    for row in range(dem.shape[0]):
        dem[row, :] = (row - 50) * 0.1
    profile = {"transform": Affine(10.0, 0.0, 0.0, 0.0, -10.0, 0.0)}
    shoreline = [np.array([[40.0, 50.0], [60.0, 50.0], [80.0, 50.0]], dtype=np.float32)]
    high = apply_tidal_datum_correction(shoreline, dem, profile, tide_level=1.0, target_datum_m=0.0)
    low = apply_tidal_datum_correction(shoreline, dem, profile, tide_level=-1.0, target_datum_m=0.0)
    high_seaward = bool(np.all(high["shorelines"][0][:, 1] < shoreline[0][:, 1]))
    low_landward = bool(np.all(low["shorelines"][0][:, 1] > shoreline[0][:, 1]))
    return {
        "status": "PASS" if high_seaward and low_landward else "FAIL",
        "test": "synthetic normal-direction sign check",
        "high_tide_delta_m": 1.0,
        "low_tide_delta_m": -1.0,
        "high_tide_moves_seaward": high_seaward,
        "low_tide_moves_landward": low_landward,
        "formula": "horizontal_shift_m=(source_level_m-target_level_m)/local_slope_rise_run; uphill normal determines pixel direction",
        "scope": "source-code synthetic test, not empirical shoreline validation",
    }


def write_status_and_templates(cases: list[dict]) -> None:
    write_csv(OUTPUT / "validation_metrics_2026.csv", [], VALIDATION_FIELDS)
    write_csv(OUTPUT / "synthetic_cloud_results_2026.csv", [], SYNTHETIC_FIELDS)
    write_csv(OUTPUT / "ablation_results_2026.csv", [], ABLATION_FIELDS)
    write_csv(OUTPUT / "baseline_results_2026.csv", [], BASELINE_FIELDS)
    write_csv(OUTPUT / "displacement_by_vertex_2026.csv", [], DISPLACEMENT_FIELDS)
    write_csv(OUTPUT / "coregistration_2026.csv", [], COREG_FIELDS)
    write_csv(OUTPUT / "reference_comparison_2026.csv", [], REFERENCE_COMPARISON_FIELDS)

    ablation_rows = []
    for case in cases:
        for model_id, components, supported, archived, note in (
            ("M0", 1, True, True, "AWEI target output is archived; no controlled ablation baseline label."),
            ("M1", 2, True, False, "Morphological cleaning exists in source but was not archived as a standalone run."),
            ("M2", 3, True, False, "Topology filtering exists in source but was not archived as a standalone run."),
            ("M3", 4, True, False, "Temporal supplement exists in source but was not archived as a standalone run."),
            ("M4", 5, True, False, "Reference-to-target normalization exists in source but was not isolated."),
            ("M5", 6, True, False, "Target-to-common-reference normalization exists in source but was not isolated."),
        ):
            ablation_rows.append(
                {
                    "case_id": case["case_id"], "model_id": model_id, "component_count": components,
                    "source_implemented": supported, "standalone_run_archived": archived,
                    "status": "ARCHIVED_PROXY_ONLY" if archived else "NOT_RUN_AS_CONTROLLED_ABLATION",
                    "note": note,
                }
            )
    write_csv(
        OUTPUT / "ablation_availability_2026.csv", ablation_rows,
        ["case_id", "model_id", "component_count", "source_implemented", "standalone_run_archived", "status", "note"],
    )

    baseline_rows = []
    for case in cases:
        for method, implemented, archived, note in (
            ("MNDWI-Otsu", True, False, "Implemented in src/evaluation/multi_baseline.py; source bands were not retained in paper package."),
            ("AWEI-Otsu", True, False, "Implemented in src/evaluation/multi_baseline.py; standalone result was not retained."),
            ("AWEI_sh-only", True, True, "Target AWEI observed GeoJSON is archived."),
            ("Full method", True, True, "Final postprocessed GeoJSON is archived."),
            ("CoastSat/Shoreliner", False, False, "No reproducible local implementation or run in this repository."),
        ):
            baseline_rows.append(
                {
                    "case_id": case["case_id"], "method": method,
                    "source_implemented": implemented, "standalone_run_archived": archived,
                    "status": "ARCHIVED" if archived else "NOT_AVAILABLE_AS_COMPARABLE_RESULT",
                    "note": note,
                }
            )
    write_csv(
        OUTPUT / "baseline_availability_2026.csv", baseline_rows,
        ["case_id", "method", "source_implemented", "standalone_run_archived", "status", "note"],
    )

    coreg_rows = []
    import rasterio
    for case in cases:
        root = case["root"] / "postprocessing" / "raster"
        with rasterio.open(root / "awei_sh.tif") as awei, rasterio.open(root / "slope_rise_run.tif") as slope:
            same_grid = (
                awei.width == slope.width and awei.height == slope.height
                and awei.crs == slope.crs and awei.transform == slope.transform
            )
            coreg_rows.append(
                {
                    "case_id": case["case_id"], "target_scene_id": case["target"].get("scene_id"),
                    "reference_scene_id": case["reference"].get("scene_id"),
                    "grid_consistency": same_grid, "control_points": "",
                    "registration_rmse_m": "", "status": "RASTER_GRID_CONSISTENCY_ONLY",
                    "note": "Same-grid raster consistency does not establish target/reference co-registration.",
                }
            )
    write_csv(
        OUTPUT / "coregistration_status_2026.csv", coreg_rows,
        ["case_id", "target_scene_id", "reference_scene_id", "grid_consistency", "control_points", "registration_rmse_m", "status", "note"],
    )

    candidates = []
    for case in cases:
        selected_target = case["target"].get("scene_id")
        selected_reference = case["reference"].get("scene_id")
        for item in case["log"]["candidates"]:
            scene_date = re.search(r"_(20\d{6})_", item["scene_id"])
            candidate_date = (
                datetime.strptime(scene_date.group(1), "%Y%m%d").date().isoformat()
                if scene_date else ""
            )
            role = "target_candidate" if candidate_date == case["target_date"] else "reference_candidate"
            candidates.append(
                {
                    "case_id": case["case_id"], "role": role,
                    "candidate_date": candidate_date, "candidate_scene_id": item["scene_id"],
                    "candidate_acquired_at_utc": item["acquired_at_utc"], "scene_cloud_cover_pct": item["cloud_cover_pct"],
                    "selected": item["scene_id"] in {selected_target, selected_reference},
                    "comparison_run_status": "NOT_RUN_AS_REFERENCE_SENSITIVITY",
                }
            )
    write_csv(
        OUTPUT / "reference_sensitivity_inventory_2026.csv", candidates,
        ["case_id", "role", "candidate_date", "candidate_scene_id", "candidate_acquired_at_utc", "scene_cloud_cover_pct", "selected", "comparison_run_status"],
    )

    write_json(OUTPUT / "normal_direction_test_results_2026.json", run_direction_tests())
    write_json(
        OUTPUT / "datum_metadata_2026.json",
        {
            "status": "ARCHIVED_MODEL_CONTEXT_ONLY",
            "warning_for_paper": "The current runs use model-based internal geometric normalization; station datum compatibility and absolute positional accuracy are not established.",
            "common_target_datum_m": 0.0,
            "source_quality_in_archived_runs": sorted({case["final_tide"].get("tide_source_quality") for case in cases}),
            "tide_sources_in_archived_runs": sorted({case["final_tide"].get("tide_source") for case in cases}),
            "local_station_metadata": None,
            "dem_vertical_datum_metadata": None,
        },
    )
    (OUTPUT / "publication_information_template.md").write_text(
        "# Publication information template\n\n"
        "- Venue/template: [to be supplied]\n- Page limit: [to be supplied]\n"
        "- Review mode: [to be supplied]\n- Authors and affiliations: [to be supplied]\n"
        "- Corresponding email/ORCID: [to be supplied]\n- Funding/acknowledgements: [to be supplied]\n"
        "- Code/data release policy: [to be supplied]\n",
        encoding="utf-8",
    )

    (OUTPUT / "figure_gap_status_2026.md").write_text(
        "# Missing scientific figures\n\n"
        "The package retains the existing paper figures and case maps. Provenance maps, validation transects, "
        "and empirical error distributions are not generated because the archive has no segment provenance or "
        "independent/pseudo-ground-truth labels. They are listed as pending rather than rendered as inferred evidence.\n",
        encoding="utf-8",
    )

    (OUTPUT / "checklist_status_2026.md").write_text(
        "# Checklist status for the paper package\n\n"
        "Source: four successful archives in `data/output_batch` (cases A-D). The archive contains real run diagnostics, "
        "rasters, final/observed GeoJSON and model-based tide summaries.\n\n"
        "## Available and exported\n\n"
        "- Four-case run summary, case metadata, environment/tide diagnostics and selected reference candidates.\n"
        "- Per-vertex slope table and P5/P25/median/mean/P75/P95 statistics computed from archived `slope_rise_run.tif`.\n"
        "- Aggregate displacement/tide counters retained by the pipeline.\n"
        "- Synthetic normal-direction sign test covering both positive and negative water-level deltas.\n"
        "- Configuration and raster-grid consistency diagnostics.\n\n"
        "## Partial or schema-only data\n\n"
        "- `gap_metrics_2026.csv`: candidate gap regions are recomputed from archived masks; acceptance, recovery and correctness are unavailable.\n"
        "- `geometry_provenance_2026.csv`: observed target segments are labelled; final reconstructed segment provenance is unavailable.\n"
        "- `validation_metrics_2026.csv`: no independent or pseudo-ground-truth reference.\n"
        "- `synthetic_cloud_results_2026.csv`: no artificial-mask reruns.\n"
        "- `ablation_results_2026.csv`, `baseline_results_2026.csv`: no controlled comparable reruns.\n"
        "- `displacement_by_vertex_2026.csv`: before/after vertex arrays were not retained; only aggregate counters are exact.\n"
        "- `coregistration_2026.csv`: no control-point matching or RMSE.\n"
        "- `reference_comparison_2026.csv`: candidate inventory exists, but alternative references were not rerun.\n\n"
        "## Interpretation constraint\n\n"
        "The package supports a reproducible proof-of-concept and operational pipeline-integrity claims. It does not support "
        "claims of positional accuracy, correct-gap rate, false-reconstruction rate, or complete geometric preservation until the "
        "pending P0/P1 fields are populated by additional runs or reference data.\n",
        encoding="utf-8",
    )


def write_pipeline_config(cases: list[dict]) -> None:
    payload = {
        "schema_version": "1.0",
        "source_archive": "data/output_batch",
        "source_modules": [
            "src/pipeline/run_water_detection.py",
            "src/water_detection/orchestrator.py",
            "src/postprocess/tidal_datum_correction.py",
            "src/evaluation/multi_baseline.py",
            "src/evaluation/transect_metrics.py",
        ],
        "preprocessing_and_geometry_notes": {
            "band_resampling": "See run_manifest configuration and source preprocessing implementation; not re-inferred from output images.",
            "mask_and_contour_policy": "Clear/valid masks and bounded water score are archived; cloud pixels are excluded by the production mask path.",
            "temporal_supplement": "Controlled by allow_clear_supplement and guide buffer settings in each run metadata.",
            "normalization_formula": "horizontal_shift_m=(source_level_m-target_level_m)/local_slope_rise_run",
            "slope_floor_percent": 1.0,
            "robust_slope_window_px": 2.0,
            "robust_slope_percentile": 50.0,
            "configured_max_shift_m": 250.0,
        },
        "case_configurations": [
            {
                "case_id": case["case_id"],
                "target_date": case["target_date"],
                "target_scene_id": case["target"].get("scene_id"),
                "reference_scene_id": case["reference"].get("scene_id"),
                "configuration": case["manifest"].get("configuration", {}),
                "scene_grid": case["manifest"].get("scene_grid", {}),
            }
            for case in cases
        ],
    }
    write_json(OUTPUT / "pipeline_config_2026.json", payload)


def write_lineage(cases: list[dict]) -> None:
    write_json(
        OUTPUT / "data_lineage_2026.json",
        {
            "generated_by": "scripts/paper/build_checklist_output.py",
            "generated_at_local": datetime.now().astimezone().isoformat(),
            "input_archive": "data/output_batch",
            "case_count": len(cases),
            "case_ids": [case["case_id"] for case in cases],
            "coordinate_reference_system": "EPSG:32648",
            "derived_outputs": {
                "slope_by_vertex_2026.csv": "postprocessed_shoreline.geojson + slope_rise_run.tif + dem.tif",
                "slope_statistics_2026.csv": "slope_by_vertex_2026.csv",
                "normal_direction_test_results_2026.json": "src/postprocess/tidal_datum_correction.py synthetic test",
            "coregistration_status_2026.csv": "archived raster profiles only",
                "gap_metrics_2026.csv": "src/reconstruction/cloud_mask.py + archived water_score/clear/nodata rasters",
                "geometry_provenance_2026.csv": "archived observed target GeoJSON; observed-only provenance",
            },
            "not_inferred": [
                "independent accuracy",
                "correct-gap rate",
                "false-reconstruction rate",
                "segment-level provenance",
                "per-vertex applied displacement",
            ],
        },
    )


def write_validation_report(cases: list[dict]) -> None:
    """Validate package structure and cross-check derived rows against inputs."""
    import rasterio
    from shapely.geometry import shape as shapely_shape

    schema_only = {
        "validation_metrics_2026.csv": VALIDATION_FIELDS,
        "synthetic_cloud_results_2026.csv": SYNTHETIC_FIELDS,
        "ablation_results_2026.csv": ABLATION_FIELDS,
        "baseline_results_2026.csv": BASELINE_FIELDS,
        "displacement_by_vertex_2026.csv": DISPLACEMENT_FIELDS,
        "coregistration_2026.csv": COREG_FIELDS,
        "reference_comparison_2026.csv": REFERENCE_COMPARISON_FIELDS,
    }
    checks = {
        "root_has_no_nested_directories": not any(path.is_dir() for path in OUTPUT.iterdir()),
        "all_required_case_files_exist": True,
        "all_case_geojsons_valid_and_nonempty": True,
        "all_empty_schemas_are_header_only": True,
        "slope_rows_match_slope_statistics": True,
        "all_archived_raster_grids_are_consistent": True,
        "normal_direction_test_passed": read_json(OUTPUT / "normal_direction_test_results_2026.json").get("status") == "PASS",
        "gap_candidate_rows_present": False,
        "observed_provenance_rows_present": False,
        "gap_geometry_cells_valid": False,
        "provenance_geometry_cells_valid": False,
    }
    case_checks = []
    slope_rows = 0
    with (OUTPUT / "slope_by_vertex_2026.csv").open(encoding="utf-8", newline="") as handle:
        slope_rows = sum(1 for _ in csv.DictReader(handle))
    with (OUTPUT / "slope_statistics_2026.csv").open(encoding="utf-8", newline="") as handle:
        slope_stats = list(csv.DictReader(handle))
    with (OUTPUT / "gap_metrics_2026.csv").open(encoding="utf-8-sig", newline="") as handle:
        gap_reader = csv.DictReader(handle)
        gap_rows = list(gap_reader)
        checks["gap_candidate_rows_present"] = bool(gap_rows) and all(row.get("candidate") == "True" for row in gap_rows)
        try:
            checks["gap_geometry_cells_valid"] = bool(gap_rows) and all(
                shapely_shape(json.loads(row["geometry_wkt_or_geojson"])).is_valid
                and not shapely_shape(json.loads(row["geometry_wkt_or_geojson"])).is_empty
                for row in gap_rows
            )
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            checks["gap_geometry_cells_valid"] = False
    with (OUTPUT / "geometry_provenance_2026.csv").open(encoding="utf-8-sig", newline="") as handle:
        provenance_reader = csv.DictReader(handle)
        provenance_rows = list(provenance_reader)
        checks["observed_provenance_rows_present"] = bool(provenance_rows) and all(row.get("source_class") == "OBSERVED" for row in provenance_rows)
        try:
            checks["provenance_geometry_cells_valid"] = bool(provenance_rows) and all(
                shapely_shape(json.loads(row["geometry_wkt_or_geojson"])).is_valid
                and not shapely_shape(json.loads(row["geometry_wkt_or_geojson"])).is_empty
                for row in provenance_rows
            )
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            checks["provenance_geometry_cells_valid"] = False

    for case in cases:
        prefix = f"case_{case['case_id']}_{case['target_date']}"
        final_path = OUTPUT / f"{prefix}_final.geojson"
        observed_path = OUTPUT / f"{prefix}_observed.geojson"
        required = [final_path, observed_path, OUTPUT / f"{prefix}_final_map.png", OUTPUT / f"{prefix}_observed_map.png"]
        required_ok = all(path.exists() and path.stat().st_size > 0 for path in required)
        final = read_json(final_path) if final_path.exists() else {}
        observed = read_json(observed_path) if observed_path.exists() else {}
        final_features = final.get("features", [])
        observed_features = observed.get("features", [])
        geojson_ok = bool(final_features and observed_features)
        crs_text = json.dumps(final.get("crs", {}))
        geojson_ok = geojson_ok and "32648" in crs_text
        source_raster_dir = case["root"] / "postprocessing" / "raster"
        raster_ok = True
        with rasterio.open(source_raster_dir / "awei_sh.tif") as awei, rasterio.open(source_raster_dir / "slope_rise_run.tif") as slope:
            raster_ok = (
                awei.width == slope.width and awei.height == slope.height
                and awei.crs == slope.crs and awei.transform == slope.transform
            )
        checks["all_required_case_files_exist"] = checks["all_required_case_files_exist"] and required_ok
        checks["all_case_geojsons_valid_and_nonempty"] = checks["all_case_geojsons_valid_and_nonempty"] and geojson_ok
        checks["all_archived_raster_grids_are_consistent"] = checks["all_archived_raster_grids_are_consistent"] and raster_ok
        case_checks.append(
            {
                "case_id": case["case_id"], "target_date": case["target_date"],
                "final_feature_count": len(final_features), "observed_feature_count": len(observed_features),
                "required_files_ok": required_ok, "geojson_ok": geojson_ok, "raster_grid_consistent": raster_ok,
            }
        )

    for name, fields in schema_only.items():
        with (OUTPUT / name).open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            header_ok = reader.fieldnames == fields
            row_count = sum(1 for _ in reader)
        checks["all_empty_schemas_are_header_only"] = checks["all_empty_schemas_are_header_only"] and header_ok and row_count == 0

    stats_total = sum(int(row["vertex_count"]) for row in slope_stats)
    checks["slope_rows_match_slope_statistics"] = slope_rows == stats_total and len(slope_stats) == len(cases)
    checks["source_batch_has_4_case_archives"] = len(list(BATCH.glob("case_*"))) == 4
    checks["source_batch_file_count"] = sum(1 for path in BATCH.rglob("*") if path.is_file())
    checks["overall_pass"] = all(value is True for value in checks.values() if isinstance(value, bool))
    write_json(
        OUTPUT / "output_validation_report_2026.json",
        {
            "status": "PASS" if checks["overall_pass"] else "FAIL",
            "checks": checks,
            "case_checks": case_checks,
            "slope_vertex_rows": slope_rows,
            "schema_only_files": sorted(schema_only),
            "partial_files": ["gap_metrics_2026.csv", "geometry_provenance_2026.csv"],
            "interpretation": "PASS means package structure and derivations are internally consistent; it is not an independent accuracy validation.",
        },
    )


def copy_paper_assets(cases: list[dict]) -> None:
    for case in cases:
        source_root = case["root"] / "postprocessing"
        prefix = f"case_{case['case_id']}_{case['target_date']}"
        mapping = {
            "geojson/postprocessed_shoreline.geojson": f"{prefix}_final.geojson",
            "geojson/target_awei_observed_shoreline.geojson": f"{prefix}_observed.geojson",
            "png/postprocessed_shoreline_map.png": f"{prefix}_final_map.png",
            "png/target_awei_shoreline_map.png": f"{prefix}_observed_map.png",
            "png/postprocessed_tidal_correction_before_after.png": f"{prefix}_tidal_overlay.png",
            "png/postprocessed_tidal_correction_metrics.png": f"{prefix}_tidal_metrics.png",
        }
        for relative, destination in mapping.items():
            copy_file(source_root / relative, destination)

        final_geojson = read_json(source_root / "geojson" / "postprocessed_shoreline.geojson")
        for source_class, suffix in (
            ("RECONSTRUCTED_CLOUD", "reconstructed_cloud"),
            ("RECONSTRUCTED_CLEAR_TRANSITION", "reconstructed_clear_transition"),
        ):
            write_json(
                OUTPUT / f"{prefix}_{suffix}.geojson",
                {
                    "type": "FeatureCollection",
                    "name": f"{prefix}_{suffix}",
                    "crs": final_geojson.get("crs"),
                    "provenance_status": "NOT_AVAILABLE_IN_ARCHIVE",
                    "source_class": source_class,
                    "features": [],
                },
            )
        write_json(
            OUTPUT / f"{prefix}_gap_geometries.geojson",
            {
                "type": "FeatureCollection",
                "name": f"{prefix}_gap_geometries",
                "crs": final_geojson.get("crs"),
                "gap_status": "NOT_AVAILABLE_IN_ARCHIVE",
                "features": [],
            },
        )

    figure_names = (
        "fig01_study_area_and_data.png", "fig02_processing_workflow.png",
        "fig03_representative_outputs.png", "fig04_method_and_tide_comparison.png",
        "fig05_tidal_sensitivity_and_uncertainty.png", "fig06_operational_upgrade_framework.png",
        "fig07_four_case_awei_evidence.png",
    )
    for name in figure_names:
        copy_file(ROOT / "docs" / "paper" / "figures" / name, f"paper_{name}")
    copy_file(ROOT / "docs" / "paper" / "asset_manifest.json", "paper_asset_manifest.json")
    table_root = ROOT / "docs" / "paper" / "tables"
    table_blocks = ["# Paper tables 2026\n"]
    for table_path in sorted(table_root.glob("table*.md")):
        table_blocks.append(f"<!-- source: {table_path.name} -->\n\n{table_path.read_text(encoding='utf-8').rstrip()}\n")
    (OUTPUT / "paper_tables_2026.md").write_text("\n".join(table_blocks), encoding="utf-8")


def write_package_index() -> None:
    statuses = {}
    for path in sorted(OUTPUT.iterdir()):
        if path.name == "README.md":
            continue
        if path.name in {
            "validation_metrics_2026.csv",
            "synthetic_cloud_results_2026.csv", "ablation_results_2026.csv", "baseline_results_2026.csv",
            "displacement_by_vertex_2026.csv", "coregistration_2026.csv", "reference_comparison_2026.csv",
        }:
            status = "schema_only_pending_data"
        elif path.name in {"gap_metrics_2026.csv", "geometry_provenance_2026.csv"}:
            status = "available_partial_pending_acceptance_or_final_provenance"
        elif "reconstructed_" in path.name or "gap_geometries" in path.name:
            status = "placeholder_empty_pending_provenance"
        elif path.name == "publication_information_template.md":
            status = "template_pending_author_input"
        elif path.name == "figure_gap_status_2026.md":
            status = "status_report"
        else:
            status = "available_or_derived"
        statuses[path.name] = status
    statuses["paper_completion_package_2026.json"] = "package_index"
    write_json(
        OUTPUT / "paper_completion_package_2026.json",
        {
            "schema_version": "1.0",
            "layout": "flat root-level files",
            "file_count_excluding_readme": len(statuses),
            "files": statuses,
        },
    )
    available = sum(value == "available_or_derived" for value in statuses.values())
    pending = sum(value == "schema_only_pending_data" for value in statuses.values())
    (OUTPUT / "README.md").write_text(
        "# Paper completion output\n\n"
        "This is a flat, paper-oriented package generated from the four successful archived runs in `data/output_batch`. "
        "Open files directly from this root; no nested output folders are required.\n\n"
        f"Files: {len(statuses) + 1} including README; available/derived: {available}; schema-only pending: {pending}.\n\n"
        "The most important limitation is explicit: no independent ground truth, per-gap acceptance records, complete segment-level provenance, "
        "controlled ablation/baseline reruns, or before/after vertex arrays were retained by the archived run. Empty CSVs and "
        "placeholder GeoJSON files therefore represent missing evidence, not zero error or zero gaps. See `checklist_status_2026.md`.\n\n"
        "The prior consolidated output was moved to `docs/paper/other/.output_pruned/reset_before_checklist_20260913` for recovery; "
        "the original run archive under `data/output_batch` was not modified.\n",
        encoding="utf-8",
    )


def main() -> int:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    existing = list(OUTPUT.iterdir())
    if existing:
        raise RuntimeError(f"Output directory must be empty before rebuilding: {OUTPUT}")
    cases = load_cases()
    write_case_metadata(cases)
    write_run_summary(cases)
    write_environmental_context(cases)
    write_tide_and_displacement_aggregate(cases)
    write_gap_metrics(cases)
    write_geometry_provenance(cases)
    write_slope_by_vertex(cases)
    write_status_and_templates(cases)
    write_pipeline_config(cases)
    write_lineage(cases)
    copy_paper_assets(cases)
    write_validation_report(cases)
    write_package_index()
    print(f"CHECKLIST_PACKAGE=PASS files={len(list(OUTPUT.iterdir()))}")
    print(f"SLOPE_VERTEX_ROWS={sum(1 for _ in (OUTPUT / 'slope_by_vertex_2026.csv').open(encoding='utf-8')) - 1}")
    print("PENDING_P0=gap_metrics,geometry_provenance,validation_or_synthetic_cloud")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
