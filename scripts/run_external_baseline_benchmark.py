"""Run/evaluate CoastSat and SAET outputs on a common four-scene manifest.

The script is an integration harness. It does not install or silently invoke
CoastSat/SAET. Supply commands that are already configured for the same scenes,
AOI, tide source, and datum, or supply precomputed GeoJSON outputs.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.evaluation.external_baselines import (  # noqa: E402
    benchmark_external_outputs,
    read_benchmark_manifest,
)


def _write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    if not fields:
        fields = ["status"]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest",
        default=str(ROOT / "docs" / "paper" / "other" / "external_baseline_manifest_2026.csv"),
        help="CSV: scene_id,scene_path,truth_geojson[,reference_geojson,predicted_geojson].",
    )
    parser.add_argument("--output-dir", default=str(ROOT / "data" / "output" / "external_baseline_benchmark"))
    parser.add_argument("--coastsat-command", default=None, help="Command template; see --help text and README.")
    parser.add_argument("--saet-command", default=None)
    parser.add_argument("--pixel-size-m", type=float, default=1.0, help="Use 1 for projected GeoJSON coordinates; use raster pixel size for pixel coordinates.")
    parser.add_argument("--precomputed-only", action="store_true", help="Do not execute command templates; score existing GeoJSON files only.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    manifest = Path(args.manifest)
    if not manifest.is_absolute():
        manifest = ROOT / manifest
    rows = read_benchmark_manifest(manifest, base_dir=ROOT)
    output = Path(args.output_dir)
    if not output.is_absolute():
        output = ROOT / output
    scored = benchmark_external_outputs(
        rows,
        output_root=output,
        commands={"CoastSat": args.coastsat_command, "SAET": args.saet_command},
        pixel_size_m=args.pixel_size_m,
        run_commands=not args.precomputed_only,
    )
    _write_csv(output / "external_baseline_metrics.csv", scored)
    summary = {
        "schema_version": "1.0",
        "scope": "same-scenes-common-transects-external-baseline-harness",
        "status_counts": {},
        "methods": ["CoastSat", "SAET"],
        "warning": "SCORED requires independent truth. STRUCTURAL_SCORED_REFERENCE_ONLY is limited to topology diagnostics against the temporal guide and is not positional accuracy.",
    }
    for row in scored:
        summary["status_counts"][row["status"]] = summary["status_counts"].get(row["status"], 0) + 1
    (output / "external_baseline_manifest.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"External baseline results written to {output}")
    for status, count in sorted(summary["status_counts"].items()):
        print(f"  {status}: {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
