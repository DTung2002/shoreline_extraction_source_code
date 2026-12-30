"""Common-output adapter for CoastSat/SAET benchmark runs.

CoastSat and SAET are intentionally not imported here: their installations and
input preparation are environment-specific. The adapter executes user-supplied
commands and evaluates the resulting GeoJSON with exactly the same reference
transect and continuity metrics as the internal benchmark. Missing commands or
files are recorded as ``NOT_RUN`` and never converted into a performance claim.
"""

from __future__ import annotations

import csv
import json
import subprocess
from pathlib import Path

from shapely.geometry import LineString

from src.evaluation.synthetic_validation import evaluate_shoreline_prediction


def read_geojson_lines(path: str | Path) -> list[LineString]:
    """Read LineString features from a GeoJSON FeatureCollection."""

    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if payload.get("type") == "Feature":
        features = [payload]
    else:
        features = payload.get("features", [])
    lines = []
    for feature in features:
        geometry = feature.get("geometry") or {}
        if geometry.get("type") == "LineString" and len(geometry.get("coordinates", [])) >= 2:
            line = LineString(geometry["coordinates"])
            if line.length > 0:
                lines.append(line)
        elif geometry.get("type") == "MultiLineString":
            for coordinates in geometry.get("coordinates", []):
                if len(coordinates) >= 2:
                    line = LineString(coordinates)
                    if line.length > 0:
                        lines.append(line)
    return lines


def _format_command(template: str, row: dict, output_dir: Path, predicted_geojson: Path) -> str:
    values = {
        "scene_id": row.get("scene_id", ""),
        "scene_path": row.get("scene_path", ""),
        "truth_geojson": row.get("truth_geojson", ""),
        "reference_geojson": row.get("reference_geojson", ""),
        "pipeline_geojson": row.get("pipeline_geojson", ""),
        "aoi_geojson": row.get("aoi_geojson", ""),
        "output_dir": str(output_dir),
        "predicted_geojson": str(predicted_geojson),
    }
    try:
        return template.format(**values)
    except KeyError as exc:
        raise ValueError(f"External command uses unsupported placeholder: {exc.args[0]}") from exc


def benchmark_external_outputs(
    manifest_rows: list[dict],
    *,
    output_root: str | Path,
    commands: dict[str, str | None] | None = None,
    pixel_size_m: float = 1.0,
    run_commands: bool = True,
) -> list[dict]:
    """Run optional external commands and score their common GeoJSON outputs.

    Manifest columns are ``scene_id``, ``scene_path``, ``truth_geojson`` and
    optional ``reference_geojson``/``predicted_geojson``. A command template may use
    ``{scene_id}``, ``{scene_path}``, ``{output_dir}``, ``{truth_geojson}``, and
    ``{reference_geojson}``, ``{pipeline_geojson}``, ``{aoi_geojson}``, and
    ``{predicted_geojson}``; it must write the predicted GeoJSON to
    ``{predicted_geojson}`` or to ``{output_dir}/shoreline.geojson``.
    """

    output_root = Path(output_root)
    commands = {"CoastSat": None, "SAET": None, **(commands or {})}
    rows = []
    for manifest_row in manifest_rows:
        scene_id = str(manifest_row.get("scene_id", "")).strip()
        truth_value = str(manifest_row.get("truth_geojson", "")).strip()
        reference_value = str(manifest_row.get("reference_geojson", "")).strip()
        truth_path = Path(truth_value) if truth_value else None
        reference_path = Path(reference_value) if reference_value else None
        for method, command in commands.items():
            method_dir = output_root / method.lower() / scene_id
            method_dir.mkdir(parents=True, exist_ok=True)
            default_prediction = method_dir / "shoreline.geojson"
            declared_prediction = str(manifest_row.get("predicted_geojson", "")).strip()
            prediction_path = Path(declared_prediction) if declared_prediction else default_prediction
            if not prediction_path.is_absolute():
                prediction_path = method_dir / prediction_path
            record = {
                "method": method,
                "scene_id": scene_id,
                "truth_geojson": str(truth_path) if truth_path else "",
                "comparison_reference_geojson": str(reference_path) if reference_path else "",
                "predicted_geojson": str(prediction_path),
                "metric_scope": "not_scored",
                "status": "NOT_RUN",
                "returncode": "",
                "stdout": "",
                "stderr": "",
            }
            if command and run_commands:
                try:
                    formatted = _format_command(command, manifest_row, method_dir, prediction_path)
                    completed = subprocess.run(
                        formatted,
                        shell=True,
                        cwd=str(Path.cwd()),
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    record["returncode"] = int(completed.returncode)
                    record["stdout"] = completed.stdout[-2000:]
                    record["stderr"] = completed.stderr[-2000:]
                    record["status"] = "COMMAND_FAILED" if completed.returncode else "COMMAND_COMPLETED"
                except (OSError, ValueError) as exc:
                    record["status"] = f"COMMAND_ERROR_{type(exc).__name__}"
                    record["stderr"] = str(exc)
            elif prediction_path.exists():
                record["status"] = "PRECOMPUTED_OUTPUT"
            elif not command:
                record["status"] = "NOT_RUN_MISSING_COMMAND_OR_OUTPUT"

            if record["status"] in {"COMMAND_COMPLETED", "PRECOMPUTED_OUTPUT"} and prediction_path.exists() and truth_path and truth_path.exists():
                try:
                    predicted = read_geojson_lines(prediction_path)
                    truth = read_geojson_lines(truth_path)
                    metrics = evaluate_shoreline_prediction(
                        predicted,
                        truth,
                        pixel_size_m=pixel_size_m,
                    )
                    record.update(metrics)
                    record["metric_scope"] = "independent_truth"
                    record["status"] = "SCORED"
                except (OSError, ValueError, json.JSONDecodeError) as exc:
                    record["status"] = f"SCORING_ERROR_{type(exc).__name__}"
                    record["stderr"] = str(exc)
            elif (
                record["status"] in {"COMMAND_COMPLETED", "PRECOMPUTED_OUTPUT"}
                and prediction_path.exists()
                and reference_path
                and reference_path.exists()
            ):
                # The temporal reference is useful for topology diagnostics,
                # but it is not an independent positional truth. Keep only
                # structural fields so the CSV cannot be misread as accuracy.
                try:
                    predicted = read_geojson_lines(prediction_path)
                    comparison = read_geojson_lines(reference_path)
                    metrics = evaluate_shoreline_prediction(
                        predicted,
                        comparison,
                        pixel_size_m=pixel_size_m,
                    )
                    structural_keys = {
                        "segment_count",
                        "reference_segment_count",
                        "delta_K",
                        "total_length_m",
                        "longest_segment_m",
                        "continuity_pct",
                    }
                    record.update({key: value for key, value in metrics.items() if key in structural_keys})
                    record["metric_scope"] = "temporal_reference_structure_only"
                    record["status"] = "STRUCTURAL_SCORED_REFERENCE_ONLY"
                except (OSError, ValueError, json.JSONDecodeError) as exc:
                    record["status"] = f"SCORING_ERROR_{type(exc).__name__}"
                    record["stderr"] = str(exc)
            elif record["status"] == "COMMAND_COMPLETED":
                record["status"] = "COMMAND_COMPLETED_MISSING_GEOJSON"
            elif record["status"] == "PRECOMPUTED_OUTPUT":
                record["status"] = "OUTPUT_FOUND_MISSING_TRUTH_OR_REFERENCE"
            rows.append(record)
    return rows


def read_benchmark_manifest(path: str | Path, *, base_dir: str | Path | None = None) -> list[dict]:
    path = Path(path)
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    required = {"scene_id", "scene_path", "truth_geojson"}
    if not rows or not required.issubset(rows[0]):
        missing = ", ".join(sorted(required - set(rows[0] if rows else [])))
        raise ValueError(f"Manifest must contain scene_id,scene_path,truth_geojson; missing: {missing}")
    if base_dir is not None:
        root = Path(base_dir).resolve()
        for row in rows:
            for field in ("scene_path", "truth_geojson", "reference_geojson", "predicted_geojson", "pipeline_geojson"):
                value = str(row.get(field, "")).strip()
                if value and not Path(value).is_absolute():
                    row[field] = str((root / value).resolve())
    return rows
