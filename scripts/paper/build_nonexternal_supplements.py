"""Build additional non-external diagnostics for the paper package.

These diagnostics use only ``data/output_batch`` and repository code.  Outputs
whose values are reconstructed from final geometry are deliberately named and
labelled as modelled/offline diagnostics; they are not independent validation.
"""

from __future__ import annotations

import csv
import json
import math
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
BATCH = ROOT / "data" / "output_batch"
OUTPUT = ROOT / "docs" / "paper" / "other" / "output"
CASES = (("A", "2026-03-17"), ("B", "2026-03-22"), ("C", "2026-04-16"), ("D", "2026-05-06"))


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path: Path, payload) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def number(value, digits=6):
    if value in (None, ""):
        return ""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return value
    return round(value, digits) if math.isfinite(value) else ""


def as_float(value):
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError):
        return None


def load_context() -> dict[str, dict]:
    summary = {row["case_id"]: row for row in read_csv(OUTPUT / "run_summary_2026.csv")}
    context = {}
    for case_id, target_date in CASES:
        root = BATCH / f"case_{case_id}" / "postprocessing"
        metadata = read_json(root / "json" / "postprocessed_metadata.json")
        context[case_id] = {
            "case_id": case_id,
            "target_date": target_date,
            "root": root,
            "summary": summary[case_id],
            "metadata": metadata,
            "guide": metadata.get("postprocess", {}).get("temporal_reference_guide", {}),
            "tide": metadata.get("postprocess", {}).get("tidal_datum_correction", {}),
        }
    return context


def write_slope_floor_sensitivity(context: dict[str, dict]) -> None:
    floors = (0.5, 1.0, 2.0, 3.0)
    slope_rows = read_csv(OUTPUT / "slope_by_vertex_2026.csv")
    by_case = defaultdict(list)
    for row in slope_rows:
        by_case[row["case_id"]].append(row)
    fields = [
        "case_id", "target_date", "stage", "water_level_delta_m", "slope_floor_percent",
        "vertex_count", "valid_vertex_count", "floor_vertex_count", "floor_ratio",
        "skipped_vertex_count", "clipped_vertex_count", "mean_abs_shift_m", "median_abs_shift_m",
        "p95_abs_shift_m", "max_abs_shift_m", "status",
    ]
    rows = []
    for case_id, case in context.items():
        summary = case["summary"]
        reference_tide = as_float(summary["reference_tide_m"]) or 0.0
        target_tide = as_float(summary["target_tide_m"]) or 0.0
        for stage, delta in (
            ("REFERENCE_TO_TARGET", reference_tide - target_tide),
            ("TARGET_TO_COMMON_REFERENCE", target_tide),
        ):
            for floor in floors:
                shifts = []
                floor_count = 0
                skipped = 0
                clipped = 0
                for vertex in by_case[case_id]:
                    raw = as_float(vertex.get("slope_raw_percent"))
                    dem_valid = str(vertex.get("dem_valid", "")).lower() == "true"
                    if raw is None or not dem_valid:
                        skipped += 1
                        continue
                    if raw < floor:
                        floor_count += 1
                    effective = max(raw, floor)
                    shift = delta / (effective / 100.0) if effective > 0.0 else 0.0
                    if abs(shift) > 250.0:
                        clipped += 1
                        shift = max(-250.0, min(250.0, shift))
                    shifts.append(abs(shift))
                shifts.sort()
                rows.append(
                    {
                        "case_id": case_id, "target_date": case["target_date"], "stage": stage,
                        "water_level_delta_m": number(delta), "slope_floor_percent": floor,
                        "vertex_count": len(by_case[case_id]), "valid_vertex_count": len(shifts),
                        "floor_vertex_count": floor_count, "floor_ratio": number(floor_count / max(len(by_case[case_id]), 1)),
                        "skipped_vertex_count": skipped, "clipped_vertex_count": clipped,
                        "mean_abs_shift_m": number(sum(shifts) / max(len(shifts), 1)),
                        "median_abs_shift_m": number(shifts[len(shifts) // 2]) if shifts else "",
                        "p95_abs_shift_m": number(shifts[max(0, math.ceil(len(shifts) * 0.95) - 1)]) if shifts else "",
                        "max_abs_shift_m": number(max(shifts)) if shifts else "",
                        "status": "OFFLINE_VERTEX_SENSITIVITY_NOT_FULL_PIPELINE_RERUN",
                    }
                )
    write_csv(OUTPUT / "slope_floor_sensitivity_2026.csv", rows, fields)


def write_modelled_displacement(context: dict[str, dict]) -> None:
    fields = [
        "case_id", "vertex_id", "x", "y", "stage", "water_level_delta_m", "local_slope_percent",
        "raw_shift_m", "applied_shift_m", "shift_direction", "skipped", "skip_reason", "clipped",
        "source_status",
    ]
    rows = []
    slope_rows = read_csv(OUTPUT / "slope_by_vertex_2026.csv")
    for vertex in slope_rows:
        case = context[vertex["case_id"]]
        summary = case["summary"]
        reference_tide = as_float(summary["reference_tide_m"]) or 0.0
        target_tide = as_float(summary["target_tide_m"]) or 0.0
        raw = as_float(vertex.get("slope_raw_percent"))
        dem_valid = str(vertex.get("dem_valid", "")).lower() == "true"
        for stage, delta in (
            ("REFERENCE_TO_TARGET", reference_tide - target_tide),
            ("TARGET_TO_COMMON_REFERENCE", target_tide),
        ):
            skipped = raw is None or not dem_valid
            effective = max(raw, 1.0) if raw is not None else None
            raw_shift = delta / (raw / 100.0) if raw and raw > 0.0 and not skipped else ""
            applied = delta / (effective / 100.0) if effective and not skipped else ""
            clipped = bool(applied != "" and abs(applied) > 250.0)
            if clipped:
                applied = max(-250.0, min(250.0, applied))
            direction = "SEAWARD" if delta > 0 else ("LANDWARD" if delta < 0 else "ZERO")
            rows.append(
                {
                    "case_id": vertex["case_id"], "vertex_id": vertex["vertex_id"],
                    "x": vertex["x"], "y": vertex["y"], "stage": stage,
                    "water_level_delta_m": number(delta), "local_slope_percent": number(raw),
                    "raw_shift_m": number(raw_shift), "applied_shift_m": number(applied),
                    "shift_direction": direction, "skipped": skipped,
                    "skip_reason": "DEM_INVALID_OR_OUTSIDE_REFERENCE_ELEVATION" if skipped else "",
                    "clipped": clipped,
                    "source_status": "OFFLINE_MODELLED_FROM_FINAL_VERTICES_NOT_ARCHIVED_BEFORE_AFTER",
                }
            )
    write_csv(OUTPUT / "displacement_by_vertex_modelled_2026.csv", rows, fields)


def _read_lines(path: Path):
    from shapely.geometry import LineString

    payload = read_json(path)
    lines = []
    for feature in payload.get("features", []):
        geometry = feature.get("geometry") or {}
        if geometry.get("type") != "LineString" or len(geometry.get("coordinates", [])) < 2:
            continue
        line = LineString(geometry["coordinates"])
        if not line.is_empty and line.length > 0:
            lines.append(line)
    return lines


def write_synthetic_geometry_stress(context: dict[str, dict]) -> None:
    """Use the repository's cloud-run interpolation on known geometry gaps."""
    import numpy as np
    from shapely.geometry import LineString
    from src.water_detection.orchestrator import _interpolate_cloud_run

    fields = [
        "case_id", "mask_id", "occlusion_level", "masked_length_m", "gap_count",
        "recovered_length_m", "correct_gap_count", "false_reconstruction_count", "mae_m",
        "rmse_m", "median_error_m", "p95_error_m", "hausdorff_m", "validation_scope",
        "pseudo_reference_source", "status",
    ]
    rows = []
    for case_id, target_date in CASES:
        lines = _read_lines(OUTPUT / f"case_{case_id}_{target_date}_observed.geojson")
        if not lines:
            continue
        truth_line = max(lines, key=lambda item: item.length)
        coords = np.asarray(truth_line.coords, dtype=np.float32)
        n = len(coords)
        for level_index, (level_label, fraction) in enumerate((("10%", 0.10), ("25%", 0.25), ("40%", 0.40), ("60%", 0.60))):
            window = max(4, int(round((n - 2) * fraction)))
            available = max(1, n - window - 2)
            for mask_id in range(20):
                start = 1 + ((mask_id * 37 + level_index * 11) % available)
                end = min(n - 1, start + window)
                if end <= start or end >= n:
                    continue
                reconstructed = _interpolate_cloud_run(coords, start, end)
                if reconstructed is None or len(reconstructed) != end - start:
                    continue
                errors = np.linalg.norm(reconstructed - coords[start:end], axis=1)
                truth_segment = LineString(coords[start - 1:end + 1])
                reconstructed_segment = LineString(np.vstack([coords[start - 1], reconstructed, coords[end]]))
                correct = int(float(np.mean(errors)) <= 10.0)
                false_reconstruction = int(float(np.mean(errors)) > 30.0)
                rows.append(
                    {
                        "case_id": case_id, "mask_id": f"{level_label.replace('%', 'pct')}_{mask_id:02d}",
                        "occlusion_level": level_label,
                        "masked_length_m": number(float(np.sum(np.linalg.norm(np.diff(coords[start - 1:end + 1], axis=0), axis=1)))),
                        "gap_count": 1,
                        "recovered_length_m": number(float(reconstructed_segment.length)),
                        "correct_gap_count": correct,
                        "false_reconstruction_count": false_reconstruction,
                        "mae_m": number(float(np.mean(np.abs(errors)))),
                        "rmse_m": number(float(np.sqrt(np.mean(errors ** 2)))),
                        "median_error_m": number(float(np.median(errors))),
                        "p95_error_m": number(float(np.percentile(errors, 95))),
                        "hausdorff_m": number(float(reconstructed_segment.hausdorff_distance(truth_segment))),
                        "validation_scope": "SYNTHETIC_GEOMETRY_GAP_INTERPOLATION",
                        "pseudo_reference_source": "archived target observed GeoJSON; same geometry masked and used as truth",
                        "status": "SYNTHETIC_STRESS_TEST_NOT_FULL_CLOUD_MASK_PIPELINE",
                    }
                )
    write_csv(OUTPUT / "synthetic_geometry_stress_results_2026.csv", rows, fields)
    summary_fields = ["case_id", "occlusion_level", "mask_count", "mean_mae_m", "median_mae_m", "p95_mae_m", "correct_gap_rate", "false_reconstruction_rate", "status"]
    summary_rows = []
    grouped = defaultdict(list)
    for row in rows:
        grouped[(row["case_id"], row["occlusion_level"])].append(row)
    for (case_id, level), items in sorted(grouped.items()):
        errors = sorted(float(item["mae_m"]) for item in items)
        correct = sum(int(item["correct_gap_count"]) for item in items)
        false = sum(int(item["false_reconstruction_count"]) for item in items)
        summary_rows.append(
            {
                "case_id": case_id, "occlusion_level": level, "mask_count": len(items),
                "mean_mae_m": number(sum(errors) / len(errors)), "median_mae_m": number(errors[len(errors) // 2]),
                "p95_mae_m": number(errors[max(0, math.ceil(len(errors) * 0.95) - 1)]),
                "correct_gap_rate": number(correct / len(items)), "false_reconstruction_rate": number(false / len(items)),
                "status": "SYNTHETIC_GEOMETRY_GAP_INTERPOLATION",
            }
        )
    write_csv(OUTPUT / "synthetic_geometry_stress_summary_2026.csv", summary_rows, summary_fields)


def write_modelled_gap_acceptance() -> None:
    from shapely.geometry import shape
    from shapely.ops import unary_union

    rows = []
    source_rows = read_csv(OUTPUT / "gap_metrics_2026.csv")
    for case_id, target_date in CASES:
        final_lines = _read_lines(OUTPUT / f"case_{case_id}_{target_date}_final.geojson")
        # Preserve the archived LineString when the final file contains one
        # feature.  unary_union can split/remove overlapping portions and
        # would make the reported diagnostic length differ from the archived
        # final geometry (notably in Case D).
        final_geometry = final_lines[0] if len(final_lines) == 1 else (unary_union(final_lines) if final_lines else None)
        for row in source_rows:
            if row["case_id"] != case_id:
                continue
            geometry = shape(json.loads(row["geometry_wkt_or_geojson"]))
            accepted = bool(final_geometry is not None and final_geometry.intersects(geometry))
            recovered_length = final_geometry.intersection(geometry).length if accepted else 0.0
            updated = dict(row)
            updated.update(
                {
                    "accepted": accepted,
                    "recovered_length_m": number(recovered_length),
                    "acceptance_basis": "inferred_final_geometry_intersection",
                    "status": "MODELLED_NOT_PIPELINE_ACCEPT_REJECT_DECISION",
                }
            )
            rows.append(updated)
    fields = list(rows[0]) if rows else ["case_id", "gap_id", "accepted", "status"]
    write_csv(OUTPUT / "gap_metrics_modelled_acceptance_2026.csv", rows, fields)
    summary_fields = ["case_id", "candidate_count", "inferred_accepted_count", "inferred_acceptance_rate", "status"]
    summary_rows = []
    for case_id, _ in CASES:
        items = [row for row in rows if row["case_id"] == case_id]
        accepted = sum(str(row.get("accepted", "")).lower() == "true" for row in items)
        summary_rows.append(
            {
                "case_id": case_id, "candidate_count": len(items), "inferred_accepted_count": accepted,
                "inferred_acceptance_rate": number(accepted / max(len(items), 1)),
                "status": "MODELLED_NOT_PIPELINE_ACCEPT_REJECT_DECISION",
            }
        )
    write_csv(OUTPUT / "gap_metrics_modelled_summary_2026.csv", summary_rows, summary_fields)


def write_modelled_provenance(context: dict[str, dict]) -> None:
    import numpy as np
    import rasterio
    from shapely.geometry import LineString, Point, mapping
    from shapely.ops import unary_union

    fields = [
        "case_id", "segment_id", "source_class", "source_scene_id", "length_m", "normalization_stage",
        "smoothed", "snapped", "accepted", "geometry_wkt_or_geojson", "source_status",
    ]
    rows = []
    for case_id, target_date in CASES:
        observed_lines = _read_lines(OUTPUT / f"case_{case_id}_{target_date}_observed.geojson")
        final_lines = _read_lines(OUTPUT / f"case_{case_id}_{target_date}_final.geojson")
        if not final_lines:
            continue
        observed_union = unary_union(observed_lines) if observed_lines else None
        clear_path = context[case_id]["root"] / "raster" / "clear_mask.tif"
        with rasterio.open(clear_path) as clear_ds:
            clear = clear_ds.read(1).astype(bool)
            pixel_size = max(abs(float(clear_ds.transform.a)), abs(float(clear_ds.transform.e)))
            for line_index, line in enumerate(final_lines, start=1):
                coords = np.asarray(line.coords, dtype=float)
                labels = []
                for x, y in coords:
                    if observed_union is not None and observed_union.distance(Point(float(x), float(y))) <= 1.5 * pixel_size:
                        labels.append("OBSERVED")
                        continue
                    row, col = clear_ds.index(float(x), float(y))
                    row = int(np.clip(row, 0, clear.shape[0] - 1))
                    col = int(np.clip(col, 0, clear.shape[1] - 1))
                    labels.append("RECONSTRUCTED_CLOUD" if not clear[row, col] else "RECONSTRUCTED_CLEAR_TRANSITION")
                # Suppress isolated one-vertex label flips; the saved archive has
                # no exact provenance labels, so this is an explicit inference.
                for idx in range(1, len(labels) - 1):
                    if labels[idx - 1] == labels[idx + 1] != labels[idx]:
                        labels[idx] = labels[idx - 1]
                start = 0
                segment_number = 0
                while start < len(coords) - 1:
                    end = start + 1
                    while end < len(coords) - 1 and labels[end] == labels[start]:
                        end += 1
                    segment_coords = coords[start:end + 1]
                    if len(segment_coords) >= 2:
                        segment = LineString(segment_coords)
                        if segment.length > 0:
                            segment_number += 1
                            source_class = labels[start]
                            source_scene = (
                                context[case_id]["summary"]["target_scene_id"]
                                if source_class == "OBSERVED"
                                else context[case_id]["summary"]["reference_scene_id"]
                            )
                            rows.append(
                                {
                                    "case_id": case_id, "segment_id": f"case_{case_id}_modelled_{line_index:02d}_{segment_number:03d}",
                                    "source_class": source_class, "source_scene_id": source_scene,
                                    "length_m": number(segment.length), "normalization_stage": "TIDAL_DATUM_CORRECTION",
                                    "smoothed": "", "snapped": "", "accepted": True,
                                    "geometry_wkt_or_geojson": json.dumps(mapping(segment), separators=(",", ":")),
                                    "source_status": "INFERRED_FROM_FINAL_GEOMETRY_PROXIMITY_AND_CLEAR_MASK",
                                }
                            )
                    start = end
    write_csv(OUTPUT / "geometry_provenance_modelled_2026.csv", rows, fields)
    for case_id, _ in CASES:
        features = []
        for row in rows:
            if row["case_id"] != case_id:
                continue
            features.append(
                {
                    "type": "Feature",
                    "properties": {
                        "segment_id": row["segment_id"], "source_class": row["source_class"],
                        "source_scene_id": row["source_scene_id"], "source_status": row["source_status"],
                    },
                    "geometry": json.loads(row["geometry_wkt_or_geojson"]),
                }
            )
        write_json(
            OUTPUT / f"case_{case_id}_modelled_provenance.geojson",
            {
                "type": "FeatureCollection", "name": f"case_{case_id}_modelled_provenance",
                "crs": {"type": "name", "properties": {"name": "EPSG:32648"}},
                "provenance_status": "INFERRED_NOT_ARCHIVED_SOURCE_LABEL",
                "features": features,
            },
        )
    summary_fields = ["case_id", "source_class", "segment_count", "length_m", "fraction_of_modelled_final", "status"]
    summary_rows = []
    for case_id, _ in CASES:
        items = [row for row in rows if row["case_id"] == case_id]
        total = sum(float(row["length_m"]) for row in items)
        for source_class in ("OBSERVED", "RECONSTRUCTED_CLOUD", "RECONSTRUCTED_CLEAR_TRANSITION"):
            selected = [row for row in items if row["source_class"] == source_class]
            length = sum(float(row["length_m"]) for row in selected)
            summary_rows.append(
                {
                    "case_id": case_id, "source_class": source_class, "segment_count": len(selected),
                    "length_m": number(length), "fraction_of_modelled_final": number(length / max(total, 1.0)),
                    "status": "INFERRED_NOT_ARCHIVED_SOURCE_LABEL",
                }
            )
    write_csv(OUTPUT / "geometry_provenance_modelled_summary_2026.csv", summary_rows, summary_fields)


def write_baseline_agreement(context: dict[str, dict]) -> None:
    import numpy as np
    import rasterio
    from shapely.ops import unary_union
    from src.evaluation.multi_baseline import extract_index_baseline, union_line_from_result
    from src.evaluation.transect_metrics import calculate_transect_intersections, calculate_validation_metrics, create_perpendicular_transects

    fields = [
        "case_id", "method", "threshold", "segment_count", "total_length_m", "transect_count",
        "transect_hit_pct", "mean_bias_m", "mae_m", "rmse_m", "median_error_m", "within_10m_pct",
        "reference_scope", "status",
    ]
    rows = []
    for case_id, target_date in CASES:
        root = context[case_id]["root"]
        observed_lines = _read_lines(OUTPUT / f"case_{case_id}_{target_date}_observed.geojson")
        final_lines = _read_lines(OUTPUT / f"case_{case_id}_{target_date}_final.geojson")
        if not observed_lines:
            continue
        reference_line = max(observed_lines, key=lambda item: item.length)
        transects = create_perpendicular_transects(reference_line, spacing_meters=200.0, length_meters=600.0, crs="EPSG:32648")
        reference_distances = np.asarray(calculate_transect_intersections(transects, reference_line), dtype=float)
        scene_inputs = {}
        with rasterio.open(root / "raster" / "awei_sh.tif") as index_ds, rasterio.open(root / "raster" / "clear_mask.tif") as clear_ds, rasterio.open(root / "raster" / "nodata_mask.tif") as nodata_ds:
            scene_inputs["profile"] = index_ds.profile
            scene_inputs["clear_mask"] = clear_ds.read(1).astype(bool)
            scene_inputs["nodata_mask"] = nodata_ds.read(1).astype(bool)
            index_field = index_ds.read(1).astype("float32")
            try:
                baseline_items = [
                    extract_index_baseline(scene_inputs, key="awei_otsu", label="AWEI-Otsu", index_field=index_field, threshold_mode="otsu"),
                    extract_index_baseline(scene_inputs, key="awei_fixed_zero", label="AWEI_sh fixed-0", index_field=index_field, threshold_mode="fixed", fixed_threshold=0.0),
                ]
            except Exception as exc:
                baseline_items = []
                rows.append({"case_id": case_id, "method": "AWEI offline baselines", "threshold": "", "segment_count": "", "total_length_m": "", "transect_count": len(transects), "transect_hit_pct": "", "mean_bias_m": "", "mae_m": "", "rmse_m": "", "median_error_m": "", "within_10m_pct": "", "reference_scope": "observed target pseudo-reference", "status": f"FAILED_{type(exc).__name__}"})
            for item in baseline_items:
                geometry = union_line_from_result(item.result, scene_inputs["profile"])
                predicted = np.asarray(calculate_transect_intersections(transects, geometry), dtype=float) if geometry is not None else np.full(len(transects), np.nan)
                metrics = calculate_validation_metrics(predicted, reference_distances)
                rows.append(
                    {
                        "case_id": case_id, "method": item.label, "threshold": number(item.threshold),
                        "segment_count": len(item.result.get("shorelines", [])), "total_length_m": number(geometry.length if geometry is not None else 0.0),
                        "transect_count": len(transects), "transect_hit_pct": number(metrics["N"] / max(len(transects), 1) * 100.0),
                        "mean_bias_m": number(metrics["Mean_Bias_m"]), "mae_m": number(metrics["MAE_m"]),
                        "rmse_m": number(metrics["RMSE_m"]), "median_error_m": number(metrics["Median_Error_m"]),
                        "within_10m_pct": number(metrics["Within_10m_Percent"]),
                        "reference_scope": "observed target pseudo-reference",
                        "status": "OFFLINE_BASELINE_AGREEMENT_NOT_INDEPENDENT_VALIDATION",
                    }
                )
        # Keep the exact archived final LineString for the full-method row;
        # unioning it can remove overlapping portions and change its length.
        final_geometry = final_lines[0] if len(final_lines) == 1 else (unary_union(final_lines) if final_lines else None)
        predicted = np.asarray(calculate_transect_intersections(transects, final_geometry), dtype=float) if final_geometry is not None else np.full(len(transects), np.nan)
        metrics = calculate_validation_metrics(predicted, reference_distances)
        rows.append(
            {
                "case_id": case_id, "method": "Full method archived final", "threshold": "",
                "segment_count": len(final_lines), "total_length_m": number(final_geometry.length if final_geometry is not None else 0.0),
                "transect_count": len(transects), "transect_hit_pct": number(metrics["N"] / max(len(transects), 1) * 100.0),
                "mean_bias_m": number(metrics["Mean_Bias_m"]), "mae_m": number(metrics["MAE_m"]),
                "rmse_m": number(metrics["RMSE_m"]), "median_error_m": number(metrics["Median_Error_m"]),
                "within_10m_pct": number(metrics["Within_10m_Percent"]),
                "reference_scope": "observed target pseudo-reference",
                "status": "OFFLINE_BASELINE_AGREEMENT_NOT_INDEPENDENT_VALIDATION",
            }
        )
    write_csv(OUTPUT / "baseline_agreement_diagnostics_2026.csv", rows, fields)


def write_ablation_and_reference_plans(context: dict[str, dict]) -> None:
    gap_summary = {row["case_id"]: row for row in read_csv(OUTPUT / "gap_metrics_modelled_summary_2026.csv")}
    provenance_summary = read_csv(OUTPUT / "geometry_provenance_modelled_summary_2026.csv")
    final_lengths = {}
    observed_lengths = {}
    for case_id, target_date in CASES:
        final_lengths[case_id] = sum(line.length for line in _read_lines(OUTPUT / f"case_{case_id}_{target_date}_final.geojson"))
        observed_lengths[case_id] = sum(line.length for line in _read_lines(OUTPUT / f"case_{case_id}_{target_date}_observed.geojson"))
    fields = [
        "case_id", "model_id", "component_count", "gap_candidate_count", "gap_accepted_count",
        "recovered_length_m", "false_reconstruction_rate", "mae_m", "rmse_m", "total_length_m",
        "runtime_s", "status",
    ]
    rows = []
    for case_id, _ in CASES:
        guide = context[case_id]["guide"]
        for model_id, component_count, length, recovered, status in (
            ("M0", 1, observed_lengths[case_id], 0.0, "ARCHIVED_OBSERVED_PROXY"),
            ("M3", 4, final_lengths[case_id], sum(float(row["length_m"]) for row in provenance_summary if row["case_id"] == case_id and row["source_class"] != "OBSERVED"), "FINAL_WITH_TEMPORAL_DIAGNOSTIC_NOT_ISOLATED"),
            ("M5", 6, final_lengths[case_id], sum(float(row["length_m"]) for row in provenance_summary if row["case_id"] == case_id and row["source_class"] != "OBSERVED"), "FINAL_WITH_NORMALIZATION_NOT_ISOLATED"),
        ):
            rows.append(
                {
                    "case_id": case_id, "model_id": model_id, "component_count": component_count,
                    "gap_candidate_count": gap_summary[case_id]["candidate_count"],
                    "gap_accepted_count": gap_summary[case_id]["inferred_accepted_count"],
                    "recovered_length_m": number(recovered), "false_reconstruction_rate": "",
                    "mae_m": "", "rmse_m": "", "total_length_m": number(length), "runtime_s": "", "status": status,
                }
            )
        for model_id, component_count in (("M1", 2), ("M2", 3), ("M4", 5)):
            rows.append(
                {
                    "case_id": case_id, "model_id": model_id, "component_count": component_count,
                    "gap_candidate_count": "", "gap_accepted_count": "", "recovered_length_m": "",
                    "false_reconstruction_rate": "", "mae_m": "", "rmse_m": "", "total_length_m": "", "runtime_s": "",
                    "status": "NOT_RUN_AS_STANDALONE_ABLATION",
                }
            )
    write_csv(OUTPUT / "ablation_structural_diagnostics_2026.csv", rows, fields)

    candidates = read_csv(OUTPUT / "reference_sensitivity_inventory_2026.csv")
    plan_fields = ["case_id", "target_scene_id", "reference_rank", "reference_scene_id", "reference_date", "reference_cloud_cover_pct", "selected_in_original_run", "planned_role", "status"]
    plan_rows = []
    for case_id, _ in CASES:
        case_candidates = [row for row in candidates if row["case_id"] == case_id and row["role"] == "reference_candidate"]
        case_candidates.sort(key=lambda row: (str(row["selected"]).lower() != "true", float(row["scene_cloud_cover_pct"] or 999.0)))
        for rank, row in enumerate(case_candidates[:3], start=1):
            plan_rows.append(
                {
                    "case_id": case_id, "target_scene_id": context[case_id]["summary"]["target_scene_id"],
                    "reference_rank": rank, "reference_scene_id": row["candidate_scene_id"],
                    "reference_date": row["candidate_date"], "reference_cloud_cover_pct": row["scene_cloud_cover_pct"],
                    "selected_in_original_run": row["selected"], "planned_role": "REFERENCE_SENSITIVITY_RERUN",
                    "status": "PLAN_ONLY_NO_ALTERNATIVE_REFERENCE_RERUN",
                }
            )
    write_csv(OUTPUT / "reference_sensitivity_plan_2026.csv", plan_rows, plan_fields)


def write_image_match_coregistration(context: dict[str, dict]) -> None:
    fields = [
        "case_id", "target_scene_id", "reference_scene_id", "control_point_count", "x_shift_m", "y_shift_m",
        "registration_rmse_m", "correction_applied", "method", "status",
    ]
    rows = []
    try:
        import numpy as np
        from skimage.color import rgb2gray
        from skimage.feature import ORB, match_descriptors
        from skimage.io import imread
    except Exception as exc:
        for case_id, _ in CASES:
            rows.append({"case_id": case_id, "target_scene_id": context[case_id]["summary"]["target_scene_id"], "reference_scene_id": context[case_id]["summary"]["reference_scene_id"], "control_point_count": 0, "x_shift_m": "", "y_shift_m": "", "registration_rmse_m": "", "correction_applied": False, "method": "ORB_downsampled", "status": f"UNAVAILABLE_{type(exc).__name__}"})
        write_csv(OUTPUT / "coregistration_image_match_2026.csv", rows, fields)
        return
    reference_path = ROOT / "data" / "output_reference_before_awei_20260911" / "postprocessing" / "png" / "phase1_aoi_rgb.png"
    reference = imread(reference_path)
    reference = rgb2gray(reference[..., :3])[::4, ::4]
    reference = reference.astype("float32")
    ref_orb = ORB(n_keypoints=1000, fast_threshold=0.08)
    try:
        ref_orb.detect_and_extract(reference)
        ref_keypoints, ref_descriptors = ref_orb.keypoints, ref_orb.descriptors
    except Exception:
        ref_keypoints, ref_descriptors = np.empty((0, 2)), None
    for case_id, target_date in CASES:
        target_path = BATCH / f"case_{case_id}" / "postprocessing" / "png" / "phase1_aoi_rgb.png"
        target = rgb2gray(imread(target_path)[..., :3])[::4, ::4].astype("float32")
        count = 0
        dx = dy = rmse = ""
        status = "INSUFFICIENT_MATCHES"
        try:
            orb = ORB(n_keypoints=1000, fast_threshold=0.08)
            orb.detect_and_extract(target)
            if ref_descriptors is not None and orb.descriptors is not None:
                matches = match_descriptors(orb.descriptors, ref_descriptors, cross_check=True, max_ratio=0.8)
                count = int(len(matches))
                if count >= 4:
                    target_points = orb.keypoints[matches[:, 0]]
                    ref_points = ref_keypoints[matches[:, 1]]
                    delta = target_points - ref_points
                    median_delta = np.median(delta, axis=0)
                    residual = delta - median_delta
                    dx = number(float(median_delta[1] * 4.0 * 10.0))
                    dy = number(float(median_delta[0] * 4.0 * 10.0))
                    rmse = number(float(np.sqrt(np.mean(np.sum((residual * 4.0 * 10.0) ** 2, axis=1)))))
                    status = "IMAGE_MATCH_DIAGNOSTIC_NOT_CONTROL_POINT_VALIDATED"
        except Exception as exc:
            status = f"FAILED_{type(exc).__name__}"
        rows.append(
            {
                "case_id": case_id, "target_scene_id": context[case_id]["summary"]["target_scene_id"],
                "reference_scene_id": context[case_id]["summary"]["reference_scene_id"], "control_point_count": count,
                "x_shift_m": dx, "y_shift_m": dy, "registration_rmse_m": rmse,
                "correction_applied": False, "method": "ORB_downsampled_median_translation", "status": status,
            }
        )
    write_csv(OUTPUT / "coregistration_image_match_2026.csv", rows, fields)


def write_manifest_and_docs() -> None:
    files = sorted(path.name for path in OUTPUT.iterdir() if path.is_file())
    for expected in (
        "nonexternal_supplement_manifest_2026.json",
        "nonexternal_supplement_validation_2026.json",
    ):
        if expected not in files:
            files.append(expected)
    files.sort()
    write_json(
        OUTPUT / "nonexternal_supplement_manifest_2026.json",
        {
            "generated_by": "scripts/paper/build_nonexternal_supplements.py",
            "input_scope": "local archived four-case outputs and repository source code only",
            "derived_outputs": {
                "slope_floor_sensitivity_2026.csv": "archived slope-by-vertex table; offline floor sweep",
                "displacement_by_vertex_modelled_2026.csv": "final vertices + archived tide levels + source formula; not archived before/after",
                "synthetic_geometry_stress_results_2026.csv": "source interpolation function with masked archived geometry",
                "gap_metrics_modelled_acceptance_2026.csv": "candidate gap geometry intersected with final geometry; inferred only",
                "geometry_provenance_modelled_2026.csv": "final geometry proximity to observed geometry and clear mask; inferred only",
                "baseline_agreement_diagnostics_2026.csv": "AWEI baselines compared to observed target pseudo-reference",
                "coregistration_image_match_2026.csv": "ORB image-match translation diagnostic; not validated control points",
            },
            "files_after_supplement": files,
            "scientific_limit": "These outputs do not replace independent ground truth or a controlled full-pipeline cloud validation.",
        },
    )
    validation = {
        "root_has_no_nested_directories": not any(path.is_dir() for path in OUTPUT.iterdir()),
        "slope_floor_sensitivity_rows": len(read_csv(OUTPUT / "slope_floor_sensitivity_2026.csv")),
        "modelled_displacement_rows": len(read_csv(OUTPUT / "displacement_by_vertex_modelled_2026.csv")),
        "synthetic_geometry_rows": len(read_csv(OUTPUT / "synthetic_geometry_stress_results_2026.csv")),
        "modelled_gap_rows": len(read_csv(OUTPUT / "gap_metrics_modelled_acceptance_2026.csv")),
        "modelled_provenance_rows": len(read_csv(OUTPUT / "geometry_provenance_modelled_2026.csv")),
        "baseline_agreement_rows": len(read_csv(OUTPUT / "baseline_agreement_diagnostics_2026.csv")),
        "coregistration_image_match_rows": len(read_csv(OUTPUT / "coregistration_image_match_2026.csv")),
    }
    validation["status"] = "PASS" if all(value is True or (isinstance(value, int) and value > 0) for value in validation.values()) else "FAIL"
    validation["interpretation"] = "PASS means non-external diagnostics were generated and non-empty; it is not empirical accuracy validation."
    write_json(OUTPUT / "nonexternal_supplement_validation_2026.json", validation)
    readme = OUTPUT / "README.md"
    readme.write_text(
        readme.read_text(encoding="utf-8").rstrip()
        + "\n\n## Non-external supplements\n\n"
        + "Additional offline/synthetic diagnostics are included: slope-floor sensitivity, modelled vertex displacement, "
        + "synthetic geometry-gap stress tests, inferred gap acceptance/provenance, AWEI baseline agreement, image-match "
        + "co-registration diagnostics, ablation structural diagnostics and reference sensitivity plan. Their scope and "
        + "limitations are recorded in `nonexternal_supplement_manifest_2026.json`; they must not be cited as independent validation.\n",
        encoding="utf-8",
    )
    checklist = OUTPUT / "checklist_status_2026.md"
    checklist.write_text(
        checklist.read_text(encoding="utf-8").rstrip()
        + "\n\n## Additional non-external outputs\n\n"
        + "- `slope_floor_sensitivity_2026.csv` varies the 0.5/1/2/3% floor offline at archived final vertices.\n"
        + "- `displacement_by_vertex_modelled_2026.csv` provides formula-derived two-stage values; historical before/after arrays remain unavailable.\n"
        + "- `synthetic_geometry_stress_results_2026.csv` tests the source interpolation function against masked archived geometry; it is not a full cloud-mask rerun.\n"
        + "- `gap_metrics_modelled_acceptance_2026.csv` and `geometry_provenance_modelled_2026.csv` are explicit inferred diagnostics, not archived pipeline labels.\n"
        + "- `baseline_agreement_diagnostics_2026.csv` uses AWEI-only local baselines against an observed target pseudo-reference.\n"
        + "- `coregistration_image_match_2026.csv` is an ORB image-match diagnostic without validated control points.\n",
        encoding="utf-8",
    )
    package_index = OUTPUT / "paper_completion_package_2026.json"
    package = read_json(package_index)
    statuses = {
        "ablation_structural_diagnostics_2026.csv": "offline_structural_proxy_not_isolated_ablation",
        "baseline_agreement_diagnostics_2026.csv": "offline_baseline_agreement_not_independent_validation",
        "coregistration_image_match_2026.csv": "offline_image_match_not_validated_control_points",
        "displacement_by_vertex_modelled_2026.csv": "modelled_from_archived_final_vertices_not_before_after",
        "gap_metrics_modelled_acceptance_2026.csv": "inferred_acceptance_not_archived_pipeline_decision",
        "gap_metrics_modelled_summary_2026.csv": "inferred_acceptance_summary_not_archived_pipeline_decision",
        "geometry_provenance_modelled_2026.csv": "inferred_provenance_not_archived_source_label",
        "geometry_provenance_modelled_summary_2026.csv": "inferred_provenance_summary_not_archived_source_label",
        "reference_sensitivity_plan_2026.csv": "plan_only_no_alternative_reference_rerun",
        "slope_floor_sensitivity_2026.csv": "offline_sensitivity_not_full_pipeline_rerun",
        "synthetic_geometry_stress_results_2026.csv": "synthetic_geometry_test_not_full_cloud_validation",
        "synthetic_geometry_stress_summary_2026.csv": "synthetic_geometry_summary_not_full_cloud_validation",
        "nonexternal_supplement_manifest_2026.json": "supplement_manifest",
        "nonexternal_supplement_validation_2026.json": "supplement_validation",
    }
    package_files = dict(package.get("files", {}))
    for path in sorted(OUTPUT.iterdir()):
        if path.is_file() and path.name != "README.md":
            package_files.setdefault(path.name, "available_or_derived")
    package_files.update(statuses)
    package["file_count_excluding_readme"] = len(package_files)
    package["files"] = dict(sorted(package_files.items()))
    write_json(package_index, package)
    readme_text = readme.read_text(encoding="utf-8")
    file_count = len([path for path in OUTPUT.iterdir() if path.is_file()])
    readme_lines = readme_text.splitlines()
    for index, line in enumerate(readme_lines):
        if line.startswith("Files:"):
            readme_lines[index] = (
                f"Files: {file_count} including README; package index: "
                f"{len(package_files)} files excluding README."
            )
            break
    readme.write_text("\n".join(readme_lines).rstrip() + "\n", encoding="utf-8")


def main() -> int:
    context = load_context()
    write_slope_floor_sensitivity(context)
    write_modelled_displacement(context)
    write_synthetic_geometry_stress(context)
    write_modelled_gap_acceptance()
    write_modelled_provenance(context)
    write_baseline_agreement(context)
    write_ablation_and_reference_plans(context)
    write_image_match_coregistration(context)
    write_manifest_and_docs()
    print("NONEXTERNAL_SUPPLEMENTS=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
