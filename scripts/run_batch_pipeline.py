"""Run multiple shoreline cases sequentially with isolated, paper-ready outputs."""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = ROOT / "docs" / "paper" / "other" / "batch_cases_2026.csv"
DEFAULT_OUTPUT_ROOT = ROOT / "data" / "output_batch"
CASE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
PIPELINE_MODULE = "src.pipeline.run_water_detection"


def _read_env_file(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        values[key.strip()] = value
    return values


def _load_runtime_environment() -> dict[str, str]:
    environment = dict(os.environ)
    for env_path in (ROOT / ".env", ROOT / ".env.copernicus"):
        for key, value in _read_env_file(env_path).items():
            environment.setdefault(key, value)
    return environment


def _resolve_path(value: str | Path) -> Path:
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


def _validate_date(value: str, field: str) -> str:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date().isoformat()
    except ValueError as exc:
        raise ValueError(f"{field} must use YYYY-MM-DD format: {value!r}") from exc


def read_manifest(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        raise FileNotFoundError(f"Batch manifest not found: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    required = {"case_id", "target_date", "reference_date"}
    if not rows or not required.issubset(rows[0]):
        raise ValueError("Batch manifest must contain case_id,target_date,reference_date columns.")

    seen = set()
    normalized = []
    for row_number, row in enumerate(rows, start=2):
        case_id = str(row.get("case_id", "")).strip()
        if not CASE_ID_PATTERN.fullmatch(case_id):
            raise ValueError(f"Invalid case_id on manifest row {row_number}: {case_id!r}")
        if case_id in seen:
            raise ValueError(f"Duplicate case_id in manifest: {case_id}")
        seen.add(case_id)
        normalized.append({
            "case_id": case_id,
            "target_date": _validate_date(str(row.get("target_date", "")).strip(), "target_date"),
            "reference_date": _validate_date(str(row.get("reference_date", "")).strip(), "reference_date"),
        })
    return normalized


def _build_command(args, case: dict[str, str], case_root: Path) -> list[str]:
    command = [
        sys.executable,
        "-m",
        PIPELINE_MODULE,
        "--date",
        case["target_date"],
        "--reference-date",
        case["reference_date"],
        "--output-root",
        str(case_root),
        "--reference-cache-dir",
        str(args.reference_cache_dir),
        "--log-file",
        str(case_root / "postprocessing" / "logs" / "run_water_detection.log"),
        "--cloud-cover-max",
        str(args.cloud_cover_max),
        "--clear-mask-source",
        args.clear_mask_source,
        "--tide-method",
        args.tide_method,
        "--target-datum-m",
        str(args.target_datum_m),
        "--min-tidal-slope-percent",
        str(args.min_tidal_slope_percent),
        "--max-tidal-shift-m",
        str(args.max_tidal_shift_m),
        "--max-tidal-reference-elevation-m",
        str(args.max_tidal_reference_elevation_m),
        "--tidal-slope-window-px",
        str(args.tidal_slope_window_px),
        "--tidal-slope-percentile",
        str(args.tidal_slope_percentile),
        "--max-reference-tide-delta-m",
        str(args.max_reference_tide_delta_m),
        "--slope-penalty-weight",
        str(args.slope_penalty_weight),
        "--slope-threshold-deg",
        str(args.slope_threshold_deg),
        "--elevation-threshold-m",
        str(args.elevation_threshold_m),
        "--max-slope-penalty",
        str(args.max_slope_penalty),
    ]
    if args.enable_tidal_correction:
        command.append("--enable-tidal-correction")
    if args.stac_api_url:
        command.extend(["--stac-api-url", args.stac_api_url])
    if args.aoi_geojson:
        command.extend(["--aoi-geojson", args.aoi_geojson])
    if args.dem_path:
        command.extend(["--dem-path", args.dem_path])
    if args.memory_profile:
        command.extend(["--memory-profile", args.memory_profile])
    if args.memory_limit_mb is not None:
        command.extend(["--memory-limit-mb", str(args.memory_limit_mb)])
    return command


def _required_artifacts(case_root: Path) -> list[Path]:
    post = case_root / "postprocessing"
    return [
        post / "logs" / "run_water_detection.log",
        post / "json" / "run_manifest.json",
        post / "json" / "postprocessing_selection.json",
        post / "json" / "target_awei_metadata.json",
        post / "json" / "postprocessed_metadata.json",
        post / "png" / "phase1_aoi_rgb.png",
        post / "png" / "target_awei_shoreline_map.png",
        post / "png" / "postprocessed_shoreline_map.png",
        post / "png" / "postprocessed_water_score_map.png",
        post / "geojson" / "target_awei_observed_shoreline.geojson",
        post / "geojson" / "postprocessed_shoreline.geojson",
        post / "raster" / "awei_sh.tif",
        post / "raster" / "water_score.tif",
        post / "raster" / "clear_mask.tif",
        post / "raster" / "nodata_mask.tif",
        post / "raster" / "valid_observation_mask.tif",
        case_root / "demo" / "shoreline_pipeline_demo.html",
    ]


def inspect_case_output(case_root: Path) -> dict:
    required = _required_artifacts(case_root)
    missing = [path.as_posix() for path in required if not path.exists()]
    run_manifest_path = case_root / "postprocessing" / "json" / "run_manifest.json"
    run_manifest = {}
    if run_manifest_path.exists():
        try:
            run_manifest = json.loads(run_manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            missing.append(run_manifest_path.as_posix() + " (invalid JSON)")
    return {
        "ready_for_paper": not missing and run_manifest.get("status") == "success",
        "missing_required_artifacts": missing,
        "selected_scene_id": (run_manifest.get("target") or {}).get("scene_id"),
        "selected_method": None,
    }


def _write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "case_id", "target_date", "reference_date", "status", "returncode",
        "elapsed_seconds", "ready_for_paper", "selected_scene_id", "output_root",
        "missing_required_artifacts", "log_file",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", default=str(DEFAULT_MANIFEST), help="CSV with case_id,target_date,reference_date.")
    parser.add_argument("--output-root", default=str(DEFAULT_OUTPUT_ROOT), help="Parent directory for isolated case outputs.")
    parser.add_argument("--reference-cache-dir", default=str(ROOT / "data" / "cache" / "temporal_reference"), help="Shared reference shoreline cache directory.")
    parser.add_argument("--resume", action="store_true", help="Skip cases already marked success and paper-ready.")
    parser.add_argument("--continue-on-error", action="store_true", help="Run remaining cases after a failed case.")
    parser.add_argument("--case-timeout-minutes", type=float, default=60.0, help="Maximum wall time for one case before it is terminated.")
    parser.add_argument("--dry-run", action="store_true", help="Print commands without running them.")
    parser.add_argument("--stac-api-url", default=None)
    parser.add_argument("--aoi-geojson", default=None)
    parser.add_argument("--dem-path", default=None)
    parser.add_argument("--cloud-cover-max", type=float, default=80.0)
    parser.add_argument("--clear-mask-source", choices=["scl_or_qa", "spectral"], default="scl_or_qa")
    parser.add_argument("--enable-tidal-correction", dest="enable_tidal_correction", action="store_true", default=True)
    parser.add_argument("--no-tidal-correction", dest="enable_tidal_correction", action="store_false")
    parser.add_argument("--tide-method", choices=["auto", "open_meteo", "pyTMD", "harmonic", "static", "csv"], default="auto")
    parser.add_argument("--target-datum-m", type=float, default=0.0)
    parser.add_argument("--min-tidal-slope-percent", type=float, default=1.0)
    parser.add_argument("--max-tidal-shift-m", type=float, default=250.0)
    parser.add_argument("--max-tidal-reference-elevation-m", type=float, default=20.0)
    parser.add_argument("--tidal-slope-window-px", type=float, default=2.0)
    parser.add_argument("--tidal-slope-percentile", type=float, default=50.0)
    parser.add_argument("--max-reference-tide-delta-m", type=float, default=1.0)
    parser.add_argument("--slope-penalty-weight", type=float, default=0.5)
    parser.add_argument("--slope-threshold-deg", type=float, default=18.0)
    parser.add_argument("--elevation-threshold-m", type=float, default=8.0)
    parser.add_argument("--max-slope-penalty", type=float, default=4.0)
    parser.add_argument("--memory-profile", choices=["2.5gb"], default=None)
    parser.add_argument("--memory-limit-mb", type=int, default=None)
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    manifest_path = _resolve_path(args.manifest).resolve()
    output_root = _resolve_path(args.output_root).resolve()
    cases = read_manifest(manifest_path)
    environment = _load_runtime_environment()

    if not args.dry_run and not (ROOT / ".env.copernicus").exists():
        raise FileNotFoundError("Missing .env.copernicus. Copy .env.copernicus.example and fill the CDSE credentials first.")

    output_root.mkdir(parents=True, exist_ok=True)
    summary_rows = []
    started_at = datetime.now(timezone.utc).isoformat()
    for index, case in enumerate(cases, start=1):
        case_root = output_root / case["case_id"]
        case_root.mkdir(parents=True, exist_ok=True)
        command = _build_command(args, case, case_root)
        output_info = inspect_case_output(case_root)
        if args.resume and output_info["ready_for_paper"]:
            print(f"[{index}/{len(cases)}] SKIP {case['case_id']} (already paper-ready)")
            summary_rows.append({
                **case,
                "status": "skipped_existing",
                "returncode": 0,
                "elapsed_seconds": 0.0,
                "ready_for_paper": True,
                "selected_scene_id": output_info["selected_scene_id"] or "",
                "output_root": case_root.as_posix(),
                "missing_required_artifacts": "",
                "log_file": (case_root / "postprocessing" / "logs" / "run_water_detection.log").as_posix(),
            })
            continue

        print(f"[{index}/{len(cases)}] RUN {case['case_id']}: {case['target_date']} -> {case['reference_date']}")
        print("  " + " ".join(command))
        if args.dry_run:
            summary_rows.append({
                **case,
                "status": "dry_run",
                "returncode": "",
                "elapsed_seconds": 0.0,
                "ready_for_paper": False,
                "selected_scene_id": "",
                "output_root": case_root.as_posix(),
                "missing_required_artifacts": "",
                "log_file": (case_root / "postprocessing" / "logs" / "run_water_detection.log").as_posix(),
            })
            continue

        started = time.perf_counter()
        try:
            completed = subprocess.run(
                command,
                cwd=ROOT,
                env=environment,
                check=False,
                timeout=max(float(args.case_timeout_minutes), 0.0) * 60.0 if args.case_timeout_minutes > 0 else None,
            )
            returncode = completed.returncode
            timed_out = False
        except subprocess.TimeoutExpired:
            returncode = -9
            timed_out = True
        elapsed = time.perf_counter() - started
        output_info = inspect_case_output(case_root)
        status = "timeout" if timed_out else (
            "success" if returncode == 0 and output_info["ready_for_paper"] else "incomplete"
        )
        summary_rows.append({
            **case,
            "status": status,
            "returncode": returncode,
            "elapsed_seconds": round(elapsed, 3),
            "ready_for_paper": output_info["ready_for_paper"],
            "selected_scene_id": output_info["selected_scene_id"] or "",
            "output_root": case_root.as_posix(),
            "missing_required_artifacts": ";".join(output_info["missing_required_artifacts"]),
            "log_file": (case_root / "postprocessing" / "logs" / "run_water_detection.log").as_posix(),
        })
        if status != "success" and not args.continue_on_error:
            print(f"  STOP after {case['case_id']}: status={status} returncode={returncode}")
            break

    completed_case_count = sum(row["status"] in {"success", "skipped_existing"} for row in summary_rows)
    failed_case_count = sum(row["status"] in {"incomplete", "timeout"} for row in summary_rows)
    batch_payload = {
        "schema_version": "1.0",
        "status": "success" if failed_case_count == 0 and completed_case_count == len(cases) else "incomplete",
        "started_at_utc": started_at,
        "finished_at_utc": datetime.now(timezone.utc).isoformat(),
        "manifest": manifest_path.as_posix(),
        "output_root": output_root.as_posix(),
        "case_count_requested": len(cases),
        "case_count_completed": completed_case_count,
        "case_count_failed": failed_case_count,
        "cases": summary_rows,
    }
    (output_root / "batch_summary.json").write_text(json.dumps(batch_payload, indent=2), encoding="utf-8")
    _write_csv(output_root / "batch_summary.csv", summary_rows)
    print(f"Batch status: {batch_payload['status']}")
    print(f"Summary JSON: {output_root / 'batch_summary.json'}")
    print(f"Summary CSV:  {output_root / 'batch_summary.csv'}")
    return 0 if batch_payload["status"] == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main())
