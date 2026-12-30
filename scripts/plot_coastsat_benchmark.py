"""Create a four-panel CoastSat structural comparison figure."""

from __future__ import annotations

import csv
import sys
from pathlib import Path

import geopandas as gpd
import matplotlib.pyplot as plt

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.evaluation.external_baselines import read_geojson_lines
from src.evaluation.synthetic_validation import evaluate_shoreline_prediction

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "docs" / "paper" / "other" / "external_baseline_manifest_2026.csv"
METRICS = ROOT / "data" / "output" / "external_baseline_benchmark" / "external_baseline_metrics.csv"
OUTPUT = ROOT / "data" / "output" / "external_baseline_benchmark" / "coastsat" / "coastsat_vs_pipeline_reference.png"
COMPARISON_CSV = ROOT / "data" / "output" / "external_baseline_benchmark" / "coastsat" / "coastsat_vs_pipeline_structural_metrics.csv"


def _plot_file(ax, path: Path, color: str, label: str, linewidth: float = 1.4) -> None:
    gdf = gpd.read_file(path)
    for index, geometry in enumerate(gdf.geometry):
        if geometry is None or geometry.is_empty:
            continue
        if geometry.geom_type == "MultiLineString":
            parts = geometry.geoms
        else:
            parts = [geometry]
        for part_index, part in enumerate(parts):
            x, y = part.xy
            ax.plot(x, y, color=color, linewidth=linewidth, label=label if index == 0 and part_index == 0 else None)


def main() -> int:
    with MANIFEST.open(encoding="utf-8-sig", newline="") as handle:
        manifest_rows = {row["case_id"]: row for row in csv.DictReader(handle)}
    with METRICS.open(encoding="utf-8-sig", newline="") as handle:
        coast_rows = {row["scene_id"]: row for row in csv.DictReader(handle) if row["method"] == "CoastSat"}

    fig, axes = plt.subplots(2, 2, figsize=(14, 10), constrained_layout=True)
    axes = axes.ravel()
    comparison_rows = []
    for axis, case_id in zip(axes, ("A", "B", "C", "D")):
        manifest_row = manifest_rows[f"case_{case_id}"]
        scene_id = manifest_row["scene_id"]
        coast_row = coast_rows[scene_id]
        coast_path = Path(coast_row["predicted_geojson"])
        reference_path = Path(coast_row["comparison_reference_geojson"])
        pipeline_path = ROOT / manifest_row["pipeline_geojson"]
        reference_lines = read_geojson_lines(reference_path)
        for method, prediction_path in (("CoastSat", coast_path), ("Proposed pipeline", pipeline_path)):
            if prediction_path.exists() and reference_lines:
                metrics = evaluate_shoreline_prediction(
                    read_geojson_lines(prediction_path),
                    reference_lines,
                    pixel_size_m=1.0,
                )
                comparison_rows.append(
                    {
                        "case_id": case_id,
                        "scene_id": scene_id,
                        "method": method,
                        "metric_scope": "temporal_reference_structure_only",
                        "segment_count": metrics["segment_count"],
                        "reference_segment_count": metrics["reference_segment_count"],
                        "delta_K": metrics["delta_K"],
                        "total_length_m": metrics["total_length_m"],
                        "longest_segment_m": metrics["longest_segment_m"],
                        "continuity_pct": metrics["continuity_pct"],
                    }
                )

        plotted = []
        for path, color, label, width in (
            (reference_path, "#555555", "Temporal reference", 1.0),
            (pipeline_path, "#1f77b4", "Proposed pipeline", 1.6),
            (coast_path, "#d62728", "CoastSat", 1.6),
        ):
            if path.exists():
                _plot_file(axis, path, color, label, width)
                plotted.append(gpd.read_file(path).to_crs("EPSG:32648") if gpd.read_file(path).crs else gpd.read_file(path))

        if plotted:
            combined = gpd.GeoDataFrame(geometry=gpd.GeoSeries([geom for frame in plotted for geom in frame.geometry]))
            minx, miny, maxx, maxy = combined.total_bounds
            margin = max(maxx - minx, maxy - miny) * 0.03
            axis.set_xlim(minx - margin, maxx + margin)
            axis.set_ylim(miny - margin, maxy + margin)
        axis.set_aspect("equal", adjustable="box")
        axis.grid(True, linestyle=":", alpha=0.35)
        axis.set_title(
            f"Case {case_id} — ΔK={coast_row.get('delta_K', 'NA')}, "
            f"continuity={coast_row.get('continuity_pct', 'NA')}%",
            fontsize=10,
        )
        axis.set_xlabel("Easting (m)")
        axis.set_ylabel("Northing (m)")

    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=3, frameon=True)
    fig.suptitle(
        "CoastSat structural comparison on the four Da Nang scenes\n"
        "Reference-only comparison; not independent positional accuracy",
        fontsize=14,
    )
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUTPUT, dpi=220, bbox_inches="tight")
    plt.close(fig)
    with COMPARISON_CSV.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(comparison_rows[0]))
        writer.writeheader()
        writer.writerows(comparison_rows)
    print(OUTPUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
