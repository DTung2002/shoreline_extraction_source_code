"""Run the reproducible synthetic cloud-mask, ablation, and sensitivity benchmark."""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.evaluation.synthetic_validation import (  # noqa: E402
    load_clear_scene_npz,
    load_clear_scene_from_pipeline_output,
    make_synthetic_scene,
    run_synthetic_benchmark,
)


def _json_value(value):
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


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
        writer.writerows([{key: _json_value(value) for key, value in row.items()} for row in rows])


def _group_summary(rows: list[dict]) -> list[dict]:
    grouped = defaultdict(list)
    for row in rows:
        grouped[(row["mask_type"], row["scenario"])].append(row)
    output = []
    fields = ("Bias_m", "MAE_m", "RMSE_m", "P95_m", "coverage_pct", "delta_K", "continuity_pct")
    for (mask_type, scenario), items in sorted(grouped.items()):
        summary = {
            "mask_type": mask_type,
            "scenario": scenario,
            "mask_count": len(items),
        }
        for field in fields:
            values = [float(item[field]) for item in items if item.get(field) is not None and math.isfinite(float(item[field]))]
            summary[f"mean_{field}"] = sum(values) / len(values) if values else None
        output.append(summary)
    return output


def _ablation_effects(rows: list[dict]) -> list[dict]:
    by_mask = defaultdict(dict)
    for row in rows:
        by_mask[row["mask_id"]][row["scenario"]] = row
    output = []
    for mask_id, values in sorted(by_mask.items()):
        baseline = values.get("awei_sh_only", {})
        no_tide = values.get("reference_no_tide", {})
        full = values.get("full_reference_tide_normalized", {})
        output.append(
            {
                "mask_id": mask_id,
                "mask_type": baseline.get("mask_type"),
                "mae_awei_sh_only_m": baseline.get("MAE_m"),
                "mae_reference_no_tide_m": no_tide.get("MAE_m"),
                "mae_full_m": full.get("MAE_m"),
                "full_mae_reduction_vs_awei_m": _difference(baseline.get("MAE_m"), full.get("MAE_m")),
                "full_mae_reduction_vs_no_tide_m": _difference(no_tide.get("MAE_m"), full.get("MAE_m")),
                "full_coverage_gain_vs_awei_pp": _difference(full.get("coverage_pct"), baseline.get("coverage_pct")),
                "full_coverage_gain_vs_no_tide_pp": _difference(full.get("coverage_pct"), no_tide.get("coverage_pct")),
                "delta_K_awei_sh_only": baseline.get("delta_K"),
                "delta_K_reference_no_tide": no_tide.get("delta_K"),
                "delta_K_full": full.get("delta_K"),
            }
        )
    return output


def _difference(left, right):
    try:
        if left is None or right is None:
            return None
        left, right = float(left), float(right)
        if not math.isfinite(left) or not math.isfinite(right):
            return None
        return left - right
    except (TypeError, ValueError):
        return None


def _write_markdown(path: Path, result: dict, summary: list[dict], effects: list[dict]) -> None:
    scene = result["scene"]
    lines = [
        "# Synthetic validation benchmark",
        "",
        "> Scope: algorithmic/geometry validation on a known analytic shoreline or a clean-scene proxy. It is not an independent field-survey validation and must not be described as absolute shoreline accuracy.",
        "",
        f"- Scene shape: `{scene['shape'][0]} x {scene['shape'][1]}` pixels; pixel size: `{scene['pixel_size_m']:.2f}` m.",
        f"- Truth source: `{scene['truth_source']}`.",
        f"- Masks: `{scene['mask_count']}` ({', '.join(scene['mask_types'])}).",
        "- Positive cross-shore offset follows the right-hand normal of the reference line.",
        "",
        "## Ablation summary",
        "",
        "| Mask | Scenario | Mean Bias (m) | Mean MAE (m) | Mean RMSE (m) | Mean P95 (m) | Coverage (%) | ΔK | Continuity (%) |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in summary:
        lines.append(
            f"| {row['mask_type']} | {row['scenario']} | {_fmt(row.get('mean_Bias_m'))} | {_fmt(row.get('mean_MAE_m'))} | {_fmt(row.get('mean_RMSE_m'))} | {_fmt(row.get('mean_P95_m'))} | {_fmt(row.get('mean_coverage_pct'))} | {_fmt(row.get('mean_delta_K'))} | {_fmt(row.get('mean_continuity_pct'))} |"
        )
    lines += [
        "",
        "## Quantified full-pipeline effect",
        "",
        "Positive MAE reduction means the full reference-tide-normalized branch has lower error than the comparison branch.",
        "",
        "| Mask | MAE AWEI_sh-only (m) | MAE no tide (m) | MAE full (m) | Full reduction vs AWEI (m) | Full reduction vs no tide (m) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for row in effects:
        lines.append(
            f"| {row['mask_id']} | {_fmt(row.get('mae_awei_sh_only_m'))} | {_fmt(row.get('mae_reference_no_tide_m'))} | {_fmt(row.get('mae_full_m'))} | {_fmt(row.get('full_mae_reduction_vs_awei_m'))} | {_fmt(row.get('full_mae_reduction_vs_no_tide_m'))} |"
        )
    lines += [
        "",
        "## Interpretation rule",
        "",
        "Continuity/ΔK improvements are topology diagnostics. They do not by themselves establish positional accuracy, and the analytic/clean-scene truth is not a substitute for a co-temporal RTK, UAV, LiDAR, or datum-controlled survey.",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def _fmt(value):
    if value is None:
        return "NA"
    try:
        value = float(value)
        return "NA" if not math.isfinite(value) else f"{value:.3f}"
    except (TypeError, ValueError):
        return str(value)


def _plot(result: dict, output: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    rows = result["rows"]
    scenarios = ["awei_sh_only", "reference_no_tide", "full_reference_tide_normalized"]
    labels = ["AWEI_sh-only", "Reference, no tide", "Full, tide normalized"]
    mask_types = sorted({row["mask_type"] for row in rows})
    fig, axes = plt.subplots(2, 2, figsize=(13, 8), constrained_layout=True)
    for axis, metric, title in zip(
        axes.ravel()[:3],
        ("MAE_m", "RMSE_m", "P95_m"),
        ("Cross-shore MAE", "Cross-shore RMSE", "Absolute P95"),
    ):
        positions = np.arange(len(mask_types))
        width = 0.23
        for index, scenario in enumerate(scenarios):
            values = []
            for mask_type in mask_types:
                group = [row[metric] for row in rows if row["mask_type"] == mask_type and row["scenario"] == scenario]
                values.append(float(np.nanmean(group)) if group else np.nan)
            axis.bar(positions + (index - 1) * width, values, width=width, label=labels[index])
        axis.set_xticks(positions, mask_types)
        axis.set_ylabel("metres")
        axis.set_title(title)
        axis.grid(axis="y", alpha=0.25)
    axes[1, 1].axis("off")
    axes[1, 1].text(
        0.02,
        0.98,
        "Synthetic benchmark\n\n"
        "Known analytic/clean-scene reference\n"
        "Three cloud-mask families\n"
        "Three ablation branches\n\n"
        "Continuity is diagnostic;\n"
        "field validation remains required.",
        va="top",
        fontsize=12,
    )
    axes[0, 0].legend(fontsize=8)
    fig.suptitle("Synthetic cloud-gap validation and ablation", fontsize=14)
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output, dpi=180)
    plt.close(fig)


def _plot_sensitivity(result: dict, output: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    rows = result["sensitivity_rows"]
    slopes = sorted({row["terrain_slope_percent"] for row in rows})
    deltas = sorted({row["delta_z_m"] for row in rows})
    grid = np.full((len(slopes), len(deltas)), np.nan)
    for row in rows:
        grid[slopes.index(row["terrain_slope_percent"]), deltas.index(row["delta_z_m"])] = row["observed_abs_shift_m"]
    dem_rows = result["dem_rows"]
    dem_grid = np.full((len(slopes), len(sorted({row["delta_z_m"] for row in dem_rows}))), np.nan)
    dem_deltas = sorted({row["delta_z_m"] for row in dem_rows})
    for row in dem_rows:
        dem_grid[slopes.index(row["terrain_slope_percent"]), dem_deltas.index(row["delta_z_m"])] = row["dem_induced_shift_error_m"]
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.5), constrained_layout=True)
    im = axes[0].imshow(grid, aspect="auto", cmap="viridis")
    axes[0].set_xticks(range(len(deltas)), [f"{value:g}" for value in deltas])
    axes[0].set_yticks(range(len(slopes)), [f"{value:g}%" for value in slopes])
    axes[0].set_xlabel("Δz (m)")
    axes[0].set_ylabel("Slope")
    axes[0].set_title("|Δx| from analytic slope")
    fig.colorbar(im, ax=axes[0], label="metres")
    im2 = axes[1].imshow(dem_grid, aspect="auto", cmap="magma")
    axes[1].set_xticks(range(len(dem_deltas)), [f"{value:g}" for value in dem_deltas])
    axes[1].set_yticks(range(len(slopes)), [f"{value:g}%" for value in slopes])
    axes[1].set_xlabel("Δz (m)")
    axes[1].set_ylabel("Slope")
    axes[1].set_title("DEM perturbation effect")
    fig.colorbar(im2, ax=axes[1], label="shift difference (m)")
    fig.suptitle("Geometric sensitivity; synthetic GLO-30-like perturbation", fontsize=13)
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output, dpi=180)
    plt.close(fig)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", default=str(ROOT / "data" / "output" / "synthetic_validation"))
    parser.add_argument("--scene-npz", default=None, help="Optional clean scene NPZ; otherwise use the analytic scene.")
    parser.add_argument(
        "--pipeline-output-root",
        default=None,
        help="Optional archived pipeline output root; native masked pixels are replayed as a clean-scene proxy.",
    )
    parser.add_argument(
        "--truth-geojson",
        default=None,
        help="Optional projected shoreline GeoJSON for --pipeline-output-root; otherwise derive a clean AWEI proxy.",
    )
    parser.add_argument(
        "--allow-native-mask-repair",
        action="store_true",
        help="Allow replay when native clear fraction is below 95%; output is labelled as a repaired proxy.",
    )
    parser.add_argument("--repeats", type=int, default=3, help="Masks per cloud family.")
    parser.add_argument("--seed", type=int, default=20260302)
    parser.add_argument("--pixel-size-m", type=float, default=10.0)
    parser.add_argument("--reference-tide-m", type=float, default=0.40)
    parser.add_argument("--target-tide-m", type=float, default=0.0)
    parser.add_argument("--skip-baselines", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    output = Path(args.output_dir).resolve()
    source_count = sum(value is not None for value in (args.scene_npz, args.pipeline_output_root))
    if source_count > 1:
        raise ValueError("Choose only one of --scene-npz and --pipeline-output-root.")
    scene = (
        load_clear_scene_npz(
            args.scene_npz,
            pixel_size_m=args.pixel_size_m,
            reference_tide_m=args.reference_tide_m,
            target_tide_m=args.target_tide_m,
        )
        if args.scene_npz
        else load_clear_scene_from_pipeline_output(
            args.pipeline_output_root,
            truth_geojson=args.truth_geojson,
            pixel_size_m=args.pixel_size_m,
            reference_tide_m=args.reference_tide_m,
            target_tide_m=args.target_tide_m,
            allow_native_mask_repair=args.allow_native_mask_repair,
        )
        if args.pipeline_output_root
        else make_synthetic_scene(
            pixel_size_m=args.pixel_size_m,
            reference_tide_m=args.reference_tide_m,
            target_tide_m=args.target_tide_m,
            seed=args.seed,
        )
    )
    result = run_synthetic_benchmark(
        scene,
        repeats=args.repeats,
        seed=args.seed,
        include_baselines=not args.skip_baselines,
    )
    summary = _group_summary(result["rows"])
    effects = _ablation_effects(result["rows"])
    _write_csv(output / "synthetic_validation_rows.csv", result["rows"])
    _write_csv(output / "synthetic_validation_summary.csv", summary)
    _write_csv(output / "synthetic_ablation_effects.csv", effects)
    _write_csv(output / "synthetic_baseline_rows.csv", result["baseline_rows"])
    _write_csv(output / "synthetic_sensitivity.csv", result["sensitivity_rows"])
    _write_csv(output / "synthetic_dem_sensitivity.csv", result["dem_rows"])
    _write_markdown(output / "synthetic_validation_table.md", result, summary, effects)
    _plot(result, output / "synthetic_validation_summary.png")
    _plot_sensitivity(result, output / "synthetic_sensitivity.png")
    manifest = {
        "schema_version": "1.0",
        "status": "synthetic_validation_complete",
        "scope": "algorithmic_geometry_validation_not_field_accuracy",
        "truth_source": scene.truth_source,
        "scene": result["scene"],
        "cloud_mask_families": result["scene"]["mask_types"],
        "ablations": [
            "awei_sh_only",
            "reference_no_tide",
            "full_reference_tide_normalized",
        ],
        "metrics": ["Bias_m", "MAE_m", "RMSE_m", "P95_m", "Cross_Shore_Offset_Mean_m", "Within_10m_pct", "Within_20m_pct", "Within_30m_pct", "delta_K", "continuity_pct"],
        "sensitivity": {
            "slope_percent": [0.5, 1.0, 2.0, 5.0],
            "delta_z_m": [-0.4, -0.2, 0.0, 0.2, 0.4],
            "dem_note": "synthetic GLO-30-like perturbation; not empirical GLO-30 accuracy",
        },
        "outputs": [
            "synthetic_validation_rows.csv",
            "synthetic_validation_summary.csv",
            "synthetic_ablation_effects.csv",
            "synthetic_baseline_rows.csv",
            "synthetic_sensitivity.csv",
            "synthetic_dem_sensitivity.csv",
            "synthetic_validation_table.md",
            "synthetic_validation_summary.png",
            "synthetic_sensitivity.png",
        ],
    }
    (output / "synthetic_validation_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Synthetic validation written to {output}")
    print(f"Rows: {len(result['rows'])}; baseline rows: {len(result['baseline_rows'])}; masks: {result['scene']['mask_count']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
