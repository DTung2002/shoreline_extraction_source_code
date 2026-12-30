"""Build the CoastSat/SAET manifest from the archived Da Nang cases A--D.

The four target scene IDs and the shared 2026-03-02 reference are read from
the successful per-case ``run_manifest.json`` files.  The generated manifest
keeps the independent survey field empty on purpose: the temporal reference
is used only for topology diagnostics (segment count and continuity), never
as a substitute for field truth.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

from rasterio.transform import Affine

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CASE_MANIFEST = ROOT / "docs" / "paper" / "other" / "batch_cases_2026.csv"
DEFAULT_CASES_ROOT = ROOT / "data" / "output_batch"
DEFAULT_OUTPUT_MANIFEST = ROOT / "docs" / "paper" / "other" / "external_baseline_manifest_2026.csv"
DEFAULT_OUTPUT_ROOT = ROOT / "data" / "output" / "external_baseline_benchmark"


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _write_reference_geojson(cache_path: Path, output_path: Path) -> tuple[str, str, int]:
    payload = json.loads(cache_path.read_text(encoding="utf-8"))
    grid = payload.get("target_grid") or {}
    transform_values = grid.get("transform")
    if not transform_values or len(transform_values) != 6:
        raise ValueError(f"Reference cache has no six-value affine transform: {cache_path}")
    affine = Affine(*[float(value) for value in transform_values])
    features = []
    for index, shoreline in enumerate((payload.get("result") or {}).get("shorelines") or []):
        world = []
        for point in shoreline:
            if len(point) < 2:
                continue
            x, y = affine * (float(point[0]), float(point[1]))
            world.append([x, y])
        if len(world) < 2:
            continue
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "source": "temporal_reference_guide",
                    "source_scene_id": payload.get("reference_scene_id"),
                    "segment_id": index,
                },
                "geometry": {"type": "LineString", "coordinates": world},
            }
        )
    if not features:
        raise ValueError(f"Reference cache contains no usable shoreline: {cache_path}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    crs_value = str(grid.get("crs", "EPSG:32648"))
    epsg_code = crs_value.split(":", 1)[1] if crs_value.upper().startswith("EPSG:") else crs_value
    output_path.write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "name": "temporal_reference_guide_20260302",
                "crs": {"type": "name", "properties": {"name": f"urn:ogc:def:crs:EPSG::{epsg_code}"}},
                "features": features,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return str(payload.get("reference_scene_id", "")), str(grid.get("crs", "")), len(features)


def _find_reference_cache(cases_root: Path, reference_date: str, reference_scene_id: str) -> Path:
    cache_root = ROOT / "data" / "cache" / "temporal_reference"
    candidates = sorted(cache_root.glob(f"reference_{reference_date}_*.json"))
    for candidate in candidates:
        try:
            payload = json.loads(candidate.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if payload.get("reference_scene_id") == reference_scene_id:
            return candidate
    raise FileNotFoundError(
        f"No temporal reference cache for {reference_scene_id} on {reference_date} under {cache_root}."
    )


def build_manifest(case_manifest: Path, cases_root: Path, output_manifest: Path, reference_output: Path) -> list[dict[str, str]]:
    cases = _read_csv(case_manifest)
    if not cases:
        raise ValueError(f"No cases found in {case_manifest}")
    rows = []
    reference_scene_id = ""
    reference_date = str(cases[0].get("reference_date", "")).strip()
    for case in cases:
        case_id = str(case.get("case_id", "")).strip()
        case_root = cases_root / case_id
        manifest_path = case_root / "postprocessing" / "json" / "run_manifest.json"
        if not manifest_path.exists():
            raise FileNotFoundError(f"Missing successful case manifest: {manifest_path}")
        run_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        target = run_manifest.get("target") or {}
        reference = run_manifest.get("reference") or {}
        scene_grid = run_manifest.get("scene_grid") or {}
        configuration = run_manifest.get("configuration") or {}
        target_scene_id = str(target.get("scene_id", "")).strip()
        reference_scene_id = str(reference.get("scene_id", reference_scene_id)).strip()
        if not target_scene_id or not reference_scene_id:
            raise ValueError(f"Case {case_id} has incomplete scene IDs in {manifest_path}")
        prepared_scene_path = ROOT / "data" / "output" / "coastsat_stac_inputs" / f"case_{case_id[-1]}" / target_scene_id
        scene_path = str(prepared_scene_path.relative_to(ROOT)) if prepared_scene_path.exists() else ""
        rows.append(
            {
                "case_id": case_id,
                "target_date": str(case.get("target_date", "")).strip(),
                "reference_date": str(case.get("reference_date", "")).strip(),
                "scene_id": target_scene_id,
                # Prefer the locally prepared AOI crop when it exists. The
                # derived archive remains separate from these CoastSat inputs.
                "scene_path": scene_path,
                "truth_geojson": "",
                "reference_geojson": "data/output/external_baseline_benchmark/temporal_reference_20260302.geojson",
                "predicted_geojson": "",
                "pipeline_geojson": f"data/output_batch/{case_id}/postprocessing/geojson/postprocessed_shoreline.geojson",
                "reference_scene_id": reference_scene_id,
                "crs": str(scene_grid.get("crs", "EPSG:32648")),
                "coordinate_space": "projected_world_coordinates",
                "aoi_geojson": json.dumps(configuration.get("aoi_geojson"), separators=(",", ":")),
                "aoi_source": "PIPELINE_AOI_GEOJSON in .env.copernicus",
                "truth_status": "MISSING_INDEPENDENT_SURVEY",
                "reference_status": "TEMPORAL_GUIDE_FOR_STRUCTURE_ONLY",
            }
        )

    cache_path = _find_reference_cache(cases_root, reference_date, reference_scene_id)
    _write_reference_geojson(cache_path, reference_output)
    output_manifest.parent.mkdir(parents=True, exist_ok=True)
    fields = list(rows[0])
    with output_manifest.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return rows


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-manifest", default=str(DEFAULT_CASE_MANIFEST))
    parser.add_argument("--cases-root", default=str(DEFAULT_CASES_ROOT))
    parser.add_argument("--output-manifest", default=str(DEFAULT_OUTPUT_MANIFEST))
    parser.add_argument(
        "--reference-output",
        default=str(DEFAULT_OUTPUT_ROOT / "temporal_reference_20260302.geojson"),
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    paths = {}
    for key, value in vars(args).items():
        path = Path(value)
        paths[key] = path if path.is_absolute() else ROOT / path
    rows = build_manifest(
        paths["case_manifest"],
        paths["cases_root"],
        paths["output_manifest"],
        paths["reference_output"],
    )
    print(f"Wrote {len(rows)} real A-D benchmark rows to {paths['output_manifest']}")
    print(f"Wrote shared temporal-guide GeoJSON to {paths['reference_output']}")
    print("Independent truth: not supplied; structure-only comparison is enabled.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
