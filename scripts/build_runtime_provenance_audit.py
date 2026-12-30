"""Replay the temporal guide on archived four-case rasters and export provenance.

This is a deterministic runtime replay of the repository's temporal-guide
functions using the archived target ``water_score.tif``/``clear_mask.tif`` and
the cached 2026-03-02 reference result.  It is intentionally labelled as a
replay: it cannot recover a source label that an older run did not serialize,
and it does not create independent accuracy or field-validation evidence.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import numpy as np


# A segment geometry can legitimately contain many vertices. The aggregate
# CSV keeps a compact GeoJSON representation for portability, so lift the
# stdlib reader limit before append/rebuild operations.
csv.field_size_limit(max(csv.field_size_limit(), 50_000_000))


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
DEFAULT_BATCH_ROOT = ROOT / "data" / "output_batch"
DEFAULT_REFERENCE_CACHE = ROOT / "data" / "cache" / "temporal_reference" / "reference_2026-03-02_84cc0101ecbd0e93.json"
DEFAULT_OUTPUT = ROOT / "docs" / "paper" / "other" / "output" / "runtime_provenance_2026"
CASES = ("A", "B", "C", "D")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _geojson_lines_to_pixels(path: Path, transform) -> list[np.ndarray]:
    payload = read_json(path)
    inverse = ~transform
    lines = []
    for feature in payload.get("features", []):
        geometry = feature.get("geometry") or {}
        if geometry.get("type") != "LineString":
            continue
        pixels = [inverse * (float(x), float(y)) for x, y in geometry.get("coordinates", [])]
        if len(pixels) >= 2:
            lines.append(np.asarray(pixels, dtype=np.float32))
    return lines


def _line_world(segment: np.ndarray, transform):
    from shapely.geometry import LineString

    coords = [transform * (float(x), float(y)) for x, y in np.asarray(segment)]
    return LineString(coords)


def _region_geometry(region: np.ndarray, transform):
    from rasterio.features import shapes
    from shapely.geometry import shape
    from shapely.ops import unary_union

    geometries = [
        shape(geometry)
        for geometry, value in shapes(region.astype("uint8"), mask=region, transform=transform)
        if value
    ]
    return unary_union(geometries) if geometries else None


def _sample_ratio(mask: np.ndarray, segment: np.ndarray) -> float:
    if len(segment) == 0:
        return 0.0
    rows = np.clip(np.rint(segment[:, 1]).astype(int), 0, mask.shape[0] - 1)
    cols = np.clip(np.rint(segment[:, 0]).astype(int), 0, mask.shape[1] - 1)
    return float(np.mean(mask[rows, cols]))


def _decimate_lines(lines: list[np.ndarray], step: int) -> list[np.ndarray]:
    step = max(int(step), 1)
    if step == 1:
        return lines
    output = []
    for line in lines:
        reduced = line[::step]
        if len(reduced) == 0 or not np.array_equal(reduced[-1], line[-1]):
            reduced = np.vstack([reduced, line[-1]])
        if len(reduced) >= 2:
            output.append(reduced.astype(np.float32))
    return output


def _guide_decision_rows(case_id: str, guide_metadata: dict, *, guide_only: bool) -> list[dict]:
    """Flatten the temporal-guide event trace for a portable aggregate CSV."""

    fields = (
        "event_id", "stage", "decision", "source_class", "reason",
        "reference_segment_id", "input_segment_indices", "endpoint_distance_m",
        "bridge_length_m", "cloud_ratio", "unsupported_clear_ratio",
        "clear_transition_ratio", "max_anchor_distance_m", "criteria",
    )
    rows = []
    for event_index, event in enumerate(guide_metadata.get("gap_decisions", []) or [], start=1):
        row = {
            "case_id": case_id,
            "event_index": event_index,
            "source_status": (
                "RUNTIME_GUIDE_REPLAY_FROM_ARCHIVED_RASTERS"
                if guide_only
                else "RUNTIME_REPLAY_FROM_ARCHIVED_RASTERS"
            ),
        }
        for field in fields:
            value = event.get(field)
            if isinstance(value, (dict, list)):
                value = json.dumps(value, separators=(",", ":"))
            row[field] = value
        rows.append(row)
    return rows


def replay_case(
    case_root: Path,
    reference_bundle: dict,
    *,
    guide_only: bool = False,
    reference_step: int = 1,
    target_step: int = 1,
    raster_step: int = 1,
) -> dict:
    import rasterio
    from shapely.geometry import mapping
    from src.reconstruction.cloud_mask import detect_shoreline_gap_regions
    from src.water_detection.orchestrator import (
        _apply_temporal_reference_guide,
        _build_temporal_water_score_candidate,
    )
    from src.config.config import DEFAULT_TEMPORAL_REFERENCE_CONFIG

    post = case_root / "postprocessing"
    manifest = read_json(post / "json" / "run_manifest.json")
    final_metadata = read_json(post / "json" / "postprocessed_metadata.json")
    guide_metadata = (final_metadata.get("postprocess") or {}).get("temporal_reference_guide") or {}
    reference_metadata = guide_metadata.get("reference") or reference_bundle.get("metadata") or {}
    with rasterio.open(post / "raster" / "water_score.tif") as score_ds:
        score = score_ds.read(1).astype(np.float32)
        transform = score_ds.transform
        raster_step = max(int(raster_step), 1)
        if raster_step > 1:
            from affine import Affine

            score = score[::raster_step, ::raster_step]
            transform = transform * Affine.scale(raster_step, raster_step)
        profile = {
            "transform": transform,
            "crs": score_ds.crs,
            "width": score.shape[1],
            "height": score.shape[0],
        }
        with rasterio.open(post / "raster" / "clear_mask.tif") as clear_ds:
            clear = clear_ds.read(1).astype(bool)
            if raster_step > 1:
                clear = clear[::raster_step, ::raster_step]
        with rasterio.open(post / "raster" / "nodata_mask.tif") as nodata_ds:
            nodata = nodata_ds.read(1).astype(bool)
            if raster_step > 1:
                nodata = nodata[::raster_step, ::raster_step]
        dem_path = post / "raster" / "dem.tif"
        if dem_path.exists():
            with rasterio.open(dem_path) as dem_ds:
                dem_data = dem_ds.read(1).astype(np.float32)
                if raster_step > 1:
                    dem_data = dem_data[::raster_step, ::raster_step]
        else:
            dem_data = None

    observed = _geojson_lines_to_pixels(
        post / "geojson" / "target_awei_observed_shoreline.geojson",
        transform,
    )
    observed = _decimate_lines(observed, target_step)
    reference_result = dict(reference_bundle["result"])
    reference_result["shorelines"] = _decimate_lines(
        [np.asarray(line, dtype=np.float32) for line in reference_result.get("shorelines", [])],
        reference_step,
    )
    if raster_step > 1:
        reference_result["shorelines"] = [line / float(raster_step) for line in reference_result["shorelines"]]
    target_result = {
        "method": "awei",
        "shorelines": observed,
        "display_field": score,
        "postprocess": {},
    }
    scene_inputs = {
        "water_score": score,
        "clear_mask": clear,
        "profile": profile,
        "dem_data": dem_data,
        "dem_path": str(dem_path) if dem_path.exists() else None,
        "datum_correction_config": {"reference_tide_normalization_enabled": True},
    }
    max_reference_tide_delta_m = float(
        (manifest.get("configuration") or {}).get("max_reference_tide_delta_m", 1.0)
    )
    if guide_only:
        replayed = _apply_temporal_reference_guide(
            {"awei": target_result},
            scene_inputs,
            reference_result,
            reference_metadata=reference_metadata,
            target_method="awei",
            max_reference_tide_delta_m=max_reference_tide_delta_m,
            **DEFAULT_TEMPORAL_REFERENCE_CONFIG["awei_candidate_guide"],
        ).get("awei")
    else:
        replayed = _build_temporal_water_score_candidate(
            scene_inputs,
            target_result,
            reference_result,
            temporal_reference_metadata=reference_metadata,
            max_reference_tide_delta_m=max_reference_tide_delta_m,
        )
    if replayed is None:
        raise RuntimeError(f"Temporal guide replay produced no candidate for {case_root.name}.")

    provenance = ((replayed.get("postprocess") or {}).get("temporal_reference_guide") or {}).get(
        "segment_provenance", []
    )
    final_segments = [np.asarray(segment, dtype=np.float32) for segment in replayed.get("shorelines", [])]
    segment_rows = []
    segment_features = []
    for index, segment in enumerate(final_segments, start=1):
        record = dict(provenance[index - 1]) if index <= len(provenance) else {
            "segment_id": f"temporal_segment_{index:03d}",
            "source_class": "RUNTIME_FINAL_SEGMENT_UNMAPPED",
            "source_scene_role": "unknown",
            "decision": "RETAINED_IN_REPLAY_OUTPUT",
        }
        line = _line_world(segment, transform)
        record.update(
            {
                "case_id": case_root.name.replace("case_", ""),
                "final_segment_index": index,
                "length_m": float(line.length),
        "source_status": "RUNTIME_GUIDE_REPLAY_FROM_ARCHIVED_RASTERS" if guide_only else "RUNTIME_REPLAY_FROM_ARCHIVED_RASTERS",
                "geometry_wkt_or_geojson": json.dumps(mapping(line), separators=(",", ":")),
            }
        )
        segment_rows.append(record)
        properties = {key: value for key, value in record.items() if key != "geometry_wkt_or_geojson"}
        segment_features.append(
            {"type": "Feature", "properties": properties, "geometry": mapping(line)}
        )

    water_mask = np.isfinite(score) & (score >= 0.5)
    gap_info = detect_shoreline_gap_regions(water_mask=water_mask, clear_mask=clear)
    gap_rows = []
    gap_features = []
    replayed_lines = [_line_world(segment, transform) for segment in final_segments]
    from shapely.ops import unary_union

    replayed_union = unary_union(replayed_lines) if replayed_lines else None
    for gap_index, region in enumerate(gap_info.get("gap_regions", []), start=1):
        region = np.asarray(region, dtype=bool)
        geometry = _region_geometry(region, transform)
        if geometry is None or geometry.is_empty:
            continue
        cloud_ratio = _sample_ratio(~clear, np.argwhere(region)[:, [1, 0]]) if np.any(region) else 0.0
        nodata_ratio = _sample_ratio(nodata, np.argwhere(region)[:, [1, 0]]) if np.any(region) else 0.0
        cause = "NODATA" if nodata_ratio >= 0.5 else "CLOUD" if cloud_ratio >= 0.25 else "CLEAR_TRANSITION"
        accepted = bool(replayed_union is not None and replayed_union.intersects(geometry))
        source_classes = sorted(
            {
                str(row.get("source_class"))
                for row, line in zip(segment_rows, replayed_lines)
                if line.intersects(geometry)
            }
        )
        gap_row = {
            "case_id": case_root.name.replace("case_", ""),
            "gap_id": f"{case_root.name}_runtime_gap{gap_index:03d}",
            "cause": cause,
            "candidate": True,
            "accepted_in_replay": accepted,
            "cloud_overlap_ratio": cloud_ratio,
            "nodata_overlap_ratio": nodata_ratio,
            "gap_area_m2": float(geometry.area),
            "output_source_classes": ";".join(source_classes),
            "decision": "ACCEPTED_REPLAY_OUTPUT_INTERSECTION" if accepted else "NOT_RETAINED_IN_REPLAY_OUTPUT",
            "source_status": "RUNTIME_GUIDE_REPLAY_FROM_ARCHIVED_RASTERS" if guide_only else "RUNTIME_REPLAY_FROM_ARCHIVED_RASTERS",
            "geometry_wkt_or_geojson": json.dumps(mapping(geometry), separators=(",", ":")),
        }
        gap_rows.append(gap_row)
        gap_features.append({"type": "Feature", "properties": {k: v for k, v in gap_row.items() if k != "geometry_wkt_or_geojson"}, "geometry": mapping(geometry)})

    case_id = case_root.name.replace("case_", "")
    return {
        "case_id": case_id,
        "target_scene_id": (manifest.get("target") or {}).get("scene_id"),
        "reference_scene_id": (manifest.get("reference") or {}).get("scene_id"),
        "grid": {"width": profile["width"], "height": profile["height"], "crs": str(profile["crs"])},
        "replay_decimation": {
            "reference_vertex_step": int(reference_step),
            "target_vertex_step": int(target_step),
            "raster_step": int(raster_step),
        },
        "runtime_guide_metadata": (replayed.get("postprocess") or {}).get("temporal_reference_guide") or {},
        "segment_rows": segment_rows,
        "gap_rows": gap_rows,
        "segment_features": segment_features,
        "gap_features": gap_features,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch-root", default=str(DEFAULT_BATCH_ROOT))
    parser.add_argument("--reference-cache", default=str(DEFAULT_REFERENCE_CACHE))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--case", dest="case_ids", action="append", choices=CASES, help="Replay only this case; repeat for multiple cases.")
    parser.add_argument("--guide-only", action="store_true", help="Replay only the temporal-guide decision stage; avoids final cleanup bridge cost.")
    parser.add_argument("--reference-step", type=int, default=1, help="Keep every Nth reference vertex for expensive replay geometry.")
    parser.add_argument("--target-step", type=int, default=1, help="Keep every Nth target vertex for expensive replay geometry.")
    parser.add_argument("--raster-step", type=int, default=1, help="Replay every Nth raster row/column for a bounded diagnostic replay.")
    parser.add_argument("--append", action="store_true", help="Append selected-case rows to existing aggregate CSV/manifest outputs.")
    parser.add_argument("--reuse-existing", action="store_true", help="Use existing per-case GeoJSON files and only rebuild aggregate CSV/manifest outputs.")
    args = parser.parse_args()
    batch_root = Path(args.batch_root).resolve()
    reference_bundle = read_json(Path(args.reference_cache).resolve())
    output = Path(args.output_dir).resolve()
    output.mkdir(parents=True, exist_ok=True)

    segment_fields = [
        "case_id", "segment_id", "final_segment_index", "source_class", "source_scene_role",
        "vertex_count", "target_support_ratio", "cloud_influence_ratio", "clear_transition_ratio",
        "decision", "normalization_stage", "length_m", "source_status", "geometry_wkt_or_geojson",
    ]
    gap_fields = [
        "case_id", "gap_id", "cause", "candidate", "accepted_in_replay", "cloud_overlap_ratio",
        "nodata_overlap_ratio", "gap_area_m2", "output_source_classes", "decision", "source_status",
        "geometry_wkt_or_geojson",
    ]
    all_segments = []
    all_gaps = []
    all_guide_decisions = []
    case_manifests = []
    case_ids = tuple(args.case_ids) if args.case_ids else CASES
    if args.append:
        existing_segments = output / "runtime_segment_provenance_2026.csv"
        existing_gaps = output / "runtime_gap_decisions_2026.csv"
        if existing_segments.exists():
            with existing_segments.open(encoding="utf-8-sig", newline="") as handle:
                all_segments.extend(list(csv.DictReader(handle)))
        if existing_gaps.exists():
            with existing_gaps.open(encoding="utf-8-sig", newline="") as handle:
                all_gaps.extend(list(csv.DictReader(handle)))
        existing_manifest = output / "runtime_provenance_manifest_2026.json"
        if existing_manifest.exists():
            case_manifests.extend(read_json(existing_manifest).get("cases", []))
            for existing_case in case_manifests:
                all_guide_decisions.extend(
                    _guide_decision_rows(
                        str(existing_case.get("case_id", "")),
                        existing_case.get("runtime_guide_metadata") or {},
                        guide_only=args.guide_only,
                    )
                )
        existing_segment_cases = {str(row.get("case_id", "")) for row in all_segments}
        existing_gap_cases = {str(row.get("case_id", "")) for row in all_gaps}
        for archived_case_id in CASES:
            # A selected case is about to be replayed. Do not pull its older
            # per-case GeoJSON into the aggregate before appending the new
            # result, otherwise repeated refreshes duplicate its rows.
            if archived_case_id in case_ids:
                continue
            provenance_path = output / f"case_{archived_case_id}_runtime_provenance.geojson"
            gap_path = output / f"case_{archived_case_id}_runtime_gaps.geojson"
            if archived_case_id not in existing_segment_cases and provenance_path.exists():
                payload = read_json(provenance_path)
                for feature in payload.get("features", []):
                    row = dict(feature.get("properties") or {})
                    row["case_id"] = archived_case_id
                    row["geometry_wkt_or_geojson"] = json.dumps(feature.get("geometry"), separators=(",", ":"))
                    all_segments.append(row)
            if archived_case_id not in existing_gap_cases and gap_path.exists():
                payload = read_json(gap_path)
                for feature in payload.get("features", []):
                    row = dict(feature.get("properties") or {})
                    row["case_id"] = archived_case_id
                    row["geometry_wkt_or_geojson"] = json.dumps(feature.get("geometry"), separators=(",", ":"))
                    all_gaps.append(row)
    for case_id in case_ids:
        prior_case = next(
            (item for item in case_manifests if item.get("case_id") == case_id),
            None,
        )
        if args.append:
            all_segments = [row for row in all_segments if str(row.get("case_id", "")) != case_id]
            all_gaps = [row for row in all_gaps if str(row.get("case_id", "")) != case_id]
            all_guide_decisions = [
                row for row in all_guide_decisions if str(row.get("case_id", "")) != case_id
            ]
            case_manifests = [item for item in case_manifests if item.get("case_id") != case_id]
        existing_provenance = output / f"case_{case_id}_runtime_provenance.geojson"
        existing_gaps = output / f"case_{case_id}_runtime_gaps.geojson"
        if args.reuse_existing and existing_provenance.exists() and existing_gaps.exists():
            archived_manifest = read_json(batch_root / f"case_{case_id}" / "postprocessing" / "json" / "run_manifest.json")
            existing_case = {
                "case_id": case_id,
                "target_scene_id": (archived_manifest.get("target") or {}).get("scene_id"),
                "reference_scene_id": (archived_manifest.get("reference") or {}).get("scene_id"),
                "replay_decimation": "preserved in existing per-case GeoJSON",
                "source_status": "REUSED_EXISTING_RUNTIME_REPLAY_ARTIFACT",
            }
            if prior_case and prior_case.get("runtime_guide_metadata"):
                existing_case["runtime_guide_metadata"] = prior_case["runtime_guide_metadata"]
            case_manifests = [item for item in case_manifests if item.get("case_id") != case_id]
            case_manifests.append(existing_case)
            all_guide_decisions.extend(
                _guide_decision_rows(
                    case_id,
                    existing_case.get("runtime_guide_metadata") or {},
                    guide_only=args.guide_only,
                )
            )
            continue
        result = replay_case(
            batch_root / f"case_{case_id}",
            reference_bundle,
            guide_only=args.guide_only,
            reference_step=args.reference_step,
            target_step=args.target_step,
            raster_step=args.raster_step,
        )
        all_guide_decisions.extend(
            _guide_decision_rows(
                result["case_id"],
                result.get("runtime_guide_metadata") or {},
                guide_only=args.guide_only,
            )
        )
        all_segments.extend(result.pop("segment_rows"))
        all_gaps.extend(result.pop("gap_rows"))
        (output / f"case_{case_id}_runtime_provenance.geojson").write_text(
            json.dumps(
                {
                    "type": "FeatureCollection",
                    "name": f"case_{case_id}_runtime_provenance",
                    "crs": {"type": "name", "properties": {"name": result["grid"]["crs"]}},
                    "features": result.pop("segment_features"),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        (output / f"case_{case_id}_runtime_gaps.geojson").write_text(
            json.dumps(
                {
                    "type": "FeatureCollection",
                    "name": f"case_{case_id}_runtime_gaps",
                    "crs": {"type": "name", "properties": {"name": result["grid"]["crs"]}},
                    "features": result.pop("gap_features"),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        case_manifests = [item for item in case_manifests if item.get("case_id") != result.get("case_id")]
        case_manifests.append(result)

    write_csv(output / "runtime_segment_provenance_2026.csv", all_segments, segment_fields)
    write_csv(output / "runtime_gap_decisions_2026.csv", all_gaps, gap_fields)
    write_csv(
        output / "runtime_guide_decisions_2026.csv",
        all_guide_decisions,
        [
            "case_id", "event_index", "event_id", "stage", "decision", "source_class",
            "reason", "reference_segment_id", "input_segment_indices", "endpoint_distance_m",
            "bridge_length_m", "cloud_ratio", "unsupported_clear_ratio",
            "clear_transition_ratio", "max_anchor_distance_m", "criteria", "source_status",
        ],
    )
    (output / "runtime_provenance_manifest_2026.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "status": "RUNTIME_GUIDE_REPLAY_COMPLETE" if args.guide_only else "RUNTIME_REPLAY_COMPLETE",
                "scope": "temporal_guide_decision_stage_replay_from_archived_target_rasters_and_reference_cache" if args.guide_only else "temporal_guide_replay_from_archived_target_rasters_and_reference_cache",
                "replay_decimation": (
                    {
                        "reference_vertex_step": int(args.reference_step),
                        "target_vertex_step": int(args.target_step),
                        "raster_step": int(args.raster_step),
                    }
                    if len(case_manifests) <= 1
                    else "mixed_per_case; inspect cases[].replay_decimation"
                ),
                "independent_truth": False,
                "external_baselines": "not_run",
                "cases": case_manifests,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Runtime provenance written to {output}")
    print(f"Segments: {len(all_segments)}; gaps: {len(all_gaps)}; cases: {len(case_manifests)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
