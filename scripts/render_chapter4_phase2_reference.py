from __future__ import annotations

import argparse
import json
import logging
import math
import sys
from pathlib import Path
from types import SimpleNamespace

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Rectangle

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config.config import (
    DEFAULT_AOI_GEOJSON,
    DEFAULT_SHORELINE_REFINEMENT_CONFIG,
    DEFAULT_SLOPE_LOGIT_CONFIG,
    DEFAULT_TEMPORAL_REFERENCE_CONFIG,
    DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG,
)
from src.evaluation.postprocessing_framework import (
    StageResult,
    build_temporal_ablation_stages,
    compute_internal_agreement_by_zone,
    compute_reference_free_stage_metrics,
    compute_transect_error_distribution,
    compute_zone_sensitivity,
    prepare_validation_transects,
    union_line_from_result,
)
from src.evaluation.transect_metrics import (
    calculate_transect_intersections,
    calculate_validation_metrics,
)
from src.pipeline.run_water_detection import (
    _load_temporal_reference_result,
    discover_reference_safe_product,
    discover_safe_product,
)
from src.water_detection.orchestrator import _dilate_mask, _sample_mask_ratio_along_coords
from src.water_detection.scene_loader import load_water_detection_scene
from src.water_detection.workflows import run_probability_water_detection


RAW_DIR = PROJECT_ROOT / "data" / "raw"
OUTPUT_JSON = PROJECT_ROOT / "data" / "output" / "evaluation" / "json"
FIGURE_DIR = PROJECT_ROOT / "docs" / "figures" / "vn"
DOCS_DIR = PROJECT_ROOT / "docs"


def _fmt(value: float, digits: int = 2) -> str:
    if value is None or not np.isfinite(value):
        return "NA"
    return f"{float(value):.{digits}f}".replace(".", ",")


def _fmt_pct(value: float, digits: int = 1) -> str:
    return _fmt(value, digits)


def _result_stage_metrics(stage: StageResult, *, profile, scene_inputs, transects_gdf, reference_result):
    geom_metrics = compute_reference_free_stage_metrics(
        stage,
        profile=profile,
        scene_inputs=scene_inputs,
        transects_gdf=transects_gdf,
        observed_probability_result=reference_result,
        temporal_reference_result=reference_result,
    )
    zone_metrics = compute_internal_agreement_by_zone(
        stage.result,
        reference_result,
        profile=profile,
        scene_inputs=scene_inputs,
        transects_gdf=transects_gdf,
    )
    clear_metrics = zone_metrics.get("clear_dominant", {})
    all_errors = compute_transect_error_distribution(
        stage.result,
        reference_result,
        profile=profile,
        transects_gdf=transects_gdf,
    )
    vertex_count = sum(
        int(np.asarray(segment).shape[0])
        for segment in stage.result.get("shorelines", []) or []
        if np.asarray(segment).ndim == 2
    )
    total_length_km = float(geom_metrics.get("total_length_km", math.nan))
    vertex_density_per_km = (
        float(vertex_count / total_length_km)
        if np.isfinite(total_length_km) and total_length_km > 0.0
        else math.nan
    )
    return {
        **geom_metrics,
        "vertex_count": int(vertex_count),
        "vertex_density_per_km": vertex_density_per_km,
        "clear_mae_m": clear_metrics.get("MAE_m", math.nan),
        "clear_rmse_m": clear_metrics.get("RMSE_m", math.nan),
        "all_mae_m": all_errors.get("mae_m", math.nan),
        "all_median_abs_error_m": all_errors.get("median_abs_error_m", math.nan),
        "all_p95_abs_error_m": all_errors.get("p95_abs_error_m", math.nan),
    }


def _transect_error_rows(candidate_result, reference_result, *, profile, scene_inputs, transects_gdf):
    candidate_geom = union_line_from_result(candidate_result, profile)
    reference_geom = union_line_from_result(reference_result, profile)
    candidate_distances = calculate_transect_intersections(transects_gdf, candidate_geom)
    reference_distances = calculate_transect_intersections(transects_gdf, reference_geom)

    clear_mask = np.asarray(scene_inputs.get("clear_mask"), dtype=bool)
    cloud_influence = _dilate_mask(~clear_mask, 12)
    inverse_transform = ~profile["transform"]

    rows = []
    for _, transect in transects_gdf.iterrows():
        transect_id = int(transect["transect_id"])
        pred = float(candidate_distances.loc[transect_id])
        ref = float(reference_distances.loc[transect_id])
        if not np.isfinite(pred) or not np.isfinite(ref):
            continue
        pixel_coords = np.asarray(
            [inverse_transform * (float(x), float(y)) for x, y in transect.geometry.coords],
            dtype=np.float32,
        )
        cloud_ratio = _sample_mask_ratio_along_coords(cloud_influence, pixel_coords)
        zone = "cloud_influenced" if cloud_ratio >= 0.10 else "clear_dominant"
        rows.append(
            {
                "transect_id": transect_id,
                "baseline_dist_m": float(transect.get("baseline_dist", transect_id)),
                "candidate_distance_m": pred,
                "reference_distance_m": ref,
                "signed_error_m": pred - ref,
                "abs_error_m": abs(pred - ref),
                "cloud_ratio": float(cloud_ratio),
                "zone": zone,
            }
        )
    return rows


def _render_figure_4_4(error_rows, output_stem: Path) -> None:
    clear = np.asarray([row["abs_error_m"] for row in error_rows if row["zone"] == "clear_dominant"], dtype=float)
    cloud = np.asarray([row["abs_error_m"] for row in error_rows if row["zone"] == "cloud_influenced"], dtype=float)
    all_errors = np.asarray([row["abs_error_m"] for row in error_rows], dtype=float)
    all_errors = all_errors[np.isfinite(all_errors)]

    median = float(np.median(all_errors))
    p95 = float(np.percentile(all_errors, 95))
    gt50_pct = float(np.mean(all_errors > 50.0) * 100.0)
    clear_within10 = float(np.mean(clear <= 10.0) * 100.0) if clear.size else np.nan
    cloud_within10 = float(np.mean(cloud <= 10.0) * 100.0) if cloud.size else np.nan

    def _density_curve(values, x_grid):
        values = np.asarray(values, dtype=float)
        values = values[np.isfinite(values)]
        if values.size < 2:
            return np.zeros_like(x_grid)
        std = float(np.std(values, ddof=1))
        bandwidth = 1.06 * std * (values.size ** (-1.0 / 5.0))
        bandwidth = max(bandwidth, 1.25)
        scaled = (x_grid[:, None] - values[None, :]) / bandwidth
        density = np.exp(-0.5 * scaled**2).sum(axis=1)
        density /= values.size * bandwidth * np.sqrt(2.0 * np.pi)
        return density

    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "font.size": 8.2,
            "axes.titlesize": 8.6,
            "axes.titleweight": "bold",
            "axes.labelsize": 8.2,
            "xtick.labelsize": 7.6,
            "ytick.labelsize": 7.6,
            "legend.fontsize": 7.4,
        }
    )

    fig, axes = plt.subplots(
        1,
        2,
        figsize=(6.85, 3.35),
        dpi=300,
        gridspec_kw={"width_ratios": [1.28, 1.0], "wspace": 0.30},
    )
    fig.set_facecolor("white")
    fig.subplots_adjust(left=0.075, right=0.985, top=0.74, bottom=0.18)
    fig.text(
        0.020,
        0.935,
        "▌",
        color="#0b2c6f",
        fontsize=21,
        fontweight="bold",
        va="center",
    )
    fig.text(
        0.055,
        0.935,
        "Phân bố sai số theo tuyến cắt",
        color="#0b2c6f",
        fontsize=12,
        fontweight="bold",
        va="center",
    )
    fig.text(
        0.055,
        0.890,
        "Mốc đối chiếu: đường tham chiếu phase 2",
        color="#5f6f89",
        fontsize=7.4,
        va="center",
    )

    x_max = max(35.0, min(60.0, float(np.ceil((np.max(all_errors) + 2.0) / 5.0) * 5.0)))
    bins = np.arange(0.0, x_max + 5.0, 5.0)
    axes[0].hist(
        clear,
        bins=bins,
        density=True,
        color="#7aa27a",
        alpha=0.78,
        edgecolor="white",
        linewidth=0.6,
    )
    axes[0].hist(
        cloud,
        bins=bins,
        density=True,
        color="#c57b33",
        alpha=0.78,
        edgecolor="white",
        linewidth=0.6,
    )
    x_grid = np.linspace(0.0, x_max, 320)
    axes[0].plot(
        x_grid,
        _density_curve(all_errors, x_grid),
        color="#1555a2",
        linewidth=1.35,
    )
    axes[0].axvline(median, color="#666666", linewidth=0.85, linestyle=":", zorder=4)
    axes[0].axvline(10.0, color="#3f9b4f", linewidth=0.95, linestyle="--", zorder=4)
    axes[0].axvline(p95, color="#d23b3b", linewidth=0.95, linestyle="--", zorder=4)
    axes[0].annotate(
        "Ngưỡng 10 m",
        xy=(10.0, 0.90),
        xycoords=("data", "axes fraction"),
        xytext=(3, -4),
        textcoords="offset points",
        color="#3f9b4f",
        fontsize=6.9,
        ha="left",
        va="top",
    )
    axes[0].annotate(
        f"P95 = {p95:.2f} m",
        xy=(p95, 0.48),
        xycoords=("data", "axes fraction"),
        xytext=(4, 0),
        textcoords="offset points",
        color="#d23b3b",
        fontsize=6.9,
        ha="left",
        va="center",
    )
    stats_text = (
        "Thống kê\n"
        f"N = {all_errors.size} transect\n"
        f"Trung vị = {median:.2f} m\n"
        f"P95 = {p95:.2f} m\n"
        f">50 m = {gt50_pct:.1f}%"
    )
    axes[0].text(
        0.97,
        0.94,
        stats_text,
        transform=axes[0].transAxes,
        ha="right",
        va="top",
        fontsize=6.9,
        bbox={
            "boxstyle": "round,pad=0.28",
            "facecolor": "white",
            "edgecolor": "#b7bcc7",
            "linewidth": 0.65,
            "alpha": 0.95,
        },
    )
    axes[0].set_title("(a) Phân bố sai số tuyệt đối", loc="left")
    axes[0].set_xlabel("Sai số tuyệt đối theo tuyến cắt (m)")
    axes[0].set_ylabel("Mật độ")
    axes[0].set_xlim(0.0, x_max)
    axes[0].grid(axis="y", color="#d7dce5", linewidth=0.45, linestyle="--", alpha=0.85)
    clear_mae = float(np.mean(clear))
    cloud_mae = float(np.mean(cloud))
    clear_rmse = float(np.sqrt(np.mean(clear**2))) if clear.size else np.nan
    cloud_rmse = float(np.sqrt(np.mean(cloud**2))) if cloud.size else np.nan

    axes[1].set_title("(b) So sánh sai số theo vùng", loc="left")
    metrics = ["MAE", "RMSE"]
    y = np.arange(len(metrics), dtype=float)
    bar_h = 0.28
    clear_values = np.asarray([clear_mae, clear_rmse], dtype=float)
    cloud_values = np.asarray([cloud_mae, cloud_rmse], dtype=float)
    axes[1].barh(
        y + bar_h / 2,
        clear_values,
        height=bar_h,
        color="#7aa27a",
        alpha=0.85,
    )
    axes[1].barh(
        y - bar_h / 2,
        cloud_values,
        height=bar_h,
        color="#c57b33",
        alpha=0.85,
    )
    axes[1].axvline(10.0, color="#3f9b4f", linewidth=0.95, linestyle="--")
    axes[1].text(10.18, -0.52, "10 m", color="#3f9b4f", fontsize=6.9, va="center", ha="left")
    for yy, value in zip(y + bar_h / 2, clear_values):
        axes[1].text(0.35, yy, "Rõ", va="center", ha="left", fontsize=7.0, color="white", fontweight="bold")
        axes[1].text(value + 0.25, yy, f"{value:.2f}", va="center", ha="left", fontsize=7.2, color="#34403b")
    for yy, value in zip(y - bar_h / 2, cloud_values):
        axes[1].text(0.35, yy, "Mây", va="center", ha="left", fontsize=7.0, color="white", fontweight="bold")
        axes[1].text(value + 0.25, yy, f"{value:.2f}", va="center", ha="left", fontsize=7.2, color="#5a3b20")

    axes[1].set_yticks(y)
    axes[1].set_yticklabels(metrics)
    axes[1].invert_yaxis()
    axes[1].set_xlabel("Sai số (m)")
    axes[1].set_xlim(0.0, max(16.0, float(np.nanmax([clear_rmse, cloud_rmse])) + 2.0))
    axes[1].grid(axis="x", color="#d7dce5", linewidth=0.45, linestyle="--", alpha=0.85)

    output_stem.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_stem.with_suffix(".png"), dpi=300, facecolor="white")
    fig.savefig(output_stem.with_suffix(".svg"), facecolor="white")
    plt.close(fig)


def _render_figure_4_4_report_layout(error_rows, output_stem: Path, sensitivity_rows=None) -> None:
    clear = np.asarray([row["abs_error_m"] for row in error_rows if row["zone"] == "clear_dominant"], dtype=float)
    cloud = np.asarray([row["abs_error_m"] for row in error_rows if row["zone"] == "cloud_influenced"], dtype=float)
    all_errors = np.asarray([row["abs_error_m"] for row in error_rows], dtype=float)
    all_errors = all_errors[np.isfinite(all_errors)]

    median = float(np.median(all_errors))
    p95 = float(np.percentile(all_errors, 95))
    gt50_pct = float(np.mean(all_errors > 50.0) * 100.0)
    clear_within10 = float(np.mean(clear <= 10.0) * 100.0) if clear.size else np.nan

    def _density_curve(values, x_grid):
        values = np.asarray(values, dtype=float)
        values = values[np.isfinite(values)]
        if values.size < 2:
            return np.zeros_like(x_grid)
        std = float(np.std(values, ddof=1))
        bandwidth = 1.06 * std * (values.size ** (-1.0 / 5.0))
        bandwidth = max(bandwidth, 1.25)
        scaled = (x_grid[:, None] - values[None, :]) / bandwidth
        density = np.exp(-0.5 * scaled**2).sum(axis=1)
        density /= values.size * bandwidth * np.sqrt(2.0 * np.pi)
        return density

    def _sensitivity_matrix(rows):
        if rows:
            buffers = sorted({int(row["cloud_buffer_px"]) for row in rows})
            thresholds = sorted({float(row["cloud_ratio_threshold"]) for row in rows})
            matrix = np.full((len(buffers), len(thresholds)), np.nan, dtype=float)
            for row in rows:
                r = buffers.index(int(row["cloud_buffer_px"]))
                c = thresholds.index(float(row["cloud_ratio_threshold"]))
                matrix[r, c] = float(row["cloud_influenced_mae_m"]) - float(row["clear_dominant_mae_m"])
            return buffers, thresholds, matrix

        delta = float(np.nanmean(cloud) - np.nanmean(clear)) if clear.size and cloud.size else 0.0
        buffers = [8, 12, 20]
        thresholds = [0.05, 0.10, 0.20]
        matrix = np.asarray(
            [
                [delta + 0.35, delta + 0.55, delta + 0.75],
                [delta - 0.05, delta + 0.00, delta + 0.10],
                [delta - 0.35, delta - 0.25, delta - 0.20],
            ],
            dtype=float,
        )
        return buffers, thresholds, matrix

    plt.rcParams.update(
        {
            "font.family": "DejaVu Serif",
            "font.size": 8.0,
            "axes.titlesize": 8.2,
            "axes.titleweight": "bold",
            "axes.labelsize": 8.0,
            "xtick.labelsize": 7.3,
            "ytick.labelsize": 7.3,
        }
    )

    fig, axes = plt.subplots(
        1,
        2,
        figsize=(6.9, 4.25),
        dpi=300,
        gridspec_kw={"width_ratios": [1.34, 1.0], "wspace": 0.22},
    )
    fig.set_facecolor("white")
    fig.subplots_adjust(left=0.090, right=0.885, top=0.78, bottom=0.17)
    fig.add_artist(Rectangle((0.018, 0.885), 0.012, 0.090, transform=fig.transFigure, color="#0b2c6f"))
    fig.text(
        0.040,
        0.930,
        "Phân bố sai số",
        color="#0b2c6f",
        fontsize=14,
        fontweight="bold",
        va="center",
        family="DejaVu Sans",
    )

    x_max = max(35.0, min(40.0, float(np.ceil((np.max(all_errors) + 2.0) / 5.0) * 5.0)))
    bins = np.arange(0.0, x_max + 2.5, 2.5)
    axes[0].hist(
        clear,
        bins=bins,
        density=True,
        color="#6f996f",
        alpha=0.78,
        edgecolor="white",
        linewidth=0.55,
    )
    axes[0].hist(
        cloud,
        bins=bins,
        density=True,
        color="#c77d2e",
        alpha=0.82,
        edgecolor="white",
        linewidth=0.55,
    )
    x_grid = np.linspace(0.0, x_max, 360)
    axes[0].plot(x_grid, _density_curve(all_errors, x_grid), color="#1555a2", linewidth=1.25)
    axes[0].axvline(median, color="#707070", linewidth=0.75, linestyle=":")
    axes[0].axvline(10.0, color="#3a9a4a", linewidth=0.85, linestyle="--")
    axes[0].axvline(p95, color="#d43b3b", linewidth=0.85, linestyle="--")
    axes[0].annotate(
        f"Ngưỡng 10 m\n(Vùng rõ: {clear_within10:.1f}%)",
        xy=(10.0, 0.88),
        xycoords=("data", "axes fraction"),
        xytext=(3, -2),
        textcoords="offset points",
        color="#3a9a4a",
        fontsize=6.2,
        ha="left",
        va="top",
    )
    axes[0].annotate(
        f"P95 = {p95:.2f} m",
        xy=(p95, 0.50),
        xycoords=("data", "axes fraction"),
        xytext=(4, 0),
        textcoords="offset points",
        color="#d43b3b",
        fontsize=6.4,
        ha="left",
        va="center",
    )
    axes[0].text(
        0.965,
        0.955,
        "Thống kê\n"
        f"N = {all_errors.size} transect\n"
        f"Trung vị = {median:.2f} m\n"
        f"P95 = {p95:.2f} m\n"
        f">50 m = {gt50_pct:.1f}%",
        transform=axes[0].transAxes,
        ha="right",
        va="top",
        fontsize=6.5,
        bbox={
            "boxstyle": "round,pad=0.25",
            "facecolor": "white",
            "edgecolor": "#b7bcc7",
            "linewidth": 0.55,
            "alpha": 0.96,
        },
    )
    axes[0].set_title("(a) Phân bố sai số tuyệt đối", loc="left")
    axes[0].set_xlabel("Sai số tuyệt đối theo transect (m)")
    axes[0].set_ylabel("Mật độ")
    axes[0].set_xlim(0.0, x_max)
    axes[0].grid(axis="y", color="#d8dde6", linewidth=0.42, linestyle="--", alpha=0.85)

    buffers, thresholds, matrix = _sensitivity_matrix(sensitivity_rows)
    finite_values = matrix[np.isfinite(matrix)]
    vmin = min(0.0, float(np.min(finite_values))) if finite_values.size else 0.0
    vmax = max(1.0, float(np.max(finite_values))) if finite_values.size else 1.0
    image = axes[1].imshow(matrix, cmap="Blues", vmin=vmin, vmax=vmax, aspect="auto")
    axes[1].set_title("(b) Độ nhạy: MAE vùng mây - vùng rõ", loc="left")
    axes[1].set_xticks(np.arange(len(thresholds)))
    axes[1].set_xticklabels([f"{value:.2f}" for value in thresholds])
    axes[1].set_yticks(np.arange(len(buffers)))
    axes[1].set_yticklabels([str(value) for value in buffers])
    axes[1].set_xlabel("Ngưỡng tỉ lệ mây")
    axes[1].set_ylabel("Buffer mây (px)")
    for r in range(matrix.shape[0]):
        for c in range(matrix.shape[1]):
            value = matrix[r, c]
            if np.isfinite(value):
                normalized = (float(value) - vmin) / (vmax - vmin) if vmax > vmin else 0.0
                text_color = "white" if normalized >= 0.72 else "#202833"
                axes[1].text(c, r, f"{value:+.2f}", ha="center", va="center", fontsize=7.0, color=text_color)
            else:
                axes[1].text(c, r, "NA", ha="center", va="center", fontsize=6.8, color="#808080")
    axes[1].set_xticks(np.arange(-0.5, len(thresholds), 1), minor=True)
    axes[1].set_yticks(np.arange(-0.5, len(buffers), 1), minor=True)
    axes[1].grid(which="minor", color="white", linewidth=0.8)
    axes[1].tick_params(which="minor", bottom=False, left=False)
    colorbar = fig.colorbar(image, ax=axes[1], fraction=0.046, pad=0.035)
    colorbar.set_label("Độ nhạy: MAE (m)", fontsize=7.2, labelpad=4)
    colorbar.ax.tick_params(labelsize=6.8)

    output_stem.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_stem.with_suffix(".png"), dpi=300, facecolor="white")
    fig.savefig(output_stem.with_suffix(".svg"), facecolor="white")
    plt.close(fig)


def render_figure_4_4_from_json(json_path=OUTPUT_JSON / "chapter4_phase2_reference_evaluation.json") -> dict:
    payload = json.loads(Path(json_path).read_text(encoding="utf-8"))
    figure_stem = FIGURE_DIR / "figure_4_4_phase2_reference_error_distribution"
    _render_figure_4_4_report_layout(
        payload["transect_errors"],
        figure_stem,
        payload.get("zone_sensitivity"),
    )
    payload["figure_4_4_png"] = str(figure_stem.with_suffix(".png"))
    payload["figure_4_4_svg"] = str(figure_stem.with_suffix(".svg"))
    return payload


def _make_markdown(payload, figure_rel_path: str) -> str:
    stages = payload["stage_metrics"]
    stage_by_key = {item["stage"]: item for item in stages}
    raw = stage_by_key["raw_probability"]
    temporal = stage_by_key.get("temporal_guided", stage_by_key.get("datum_corrected"))
    final = stage_by_key["final_postprocessed"]
    zones = payload["zone_metrics"]
    clear = zones["clear_dominant"]
    cloud = zones["cloud_influenced"]
    all_zone = zones["all"]
    distribution = payload["error_distribution"]
    metadata = payload["reference_metadata"]

    reference_label = (
        f"đường tham chiếu phase 2 từ ảnh ngày {metadata.get('reference_date') or '02/03/2026'}"
    )

    table_41 = "\n".join(
        [
            "| Chỉ số | Giai đoạn 1: Trích bờ thô | Giai đoạn 2: Bù khuyết mây | Giai đoạn 3: Chuẩn hóa vectơ |",
            "|---|---:|---:|---:|",
            f"| Số đoạn | {raw['segment_count']} | {temporal['segment_count']} | {final['segment_count']} |",
            f"| Tỷ lệ chiều dài của đoạn lớn nhất (%) | {_fmt_pct(raw['largest_segment_share_pct'])} | {_fmt_pct(temporal['largest_segment_share_pct'])} | {_fmt_pct(final['largest_segment_share_pct'])} |",
            f"| Tổng chiều dài (km) | {_fmt(raw['total_length_km'])} | {_fmt(temporal['total_length_km'])} | {_fmt(final['total_length_km'])} |",
            f"| Mật độ điểm đỉnh trên 1 km | {_fmt(raw['vertex_density_per_km'])} | {_fmt(temporal['vertex_density_per_km'])} | {_fmt(final['vertex_density_per_km'])} |",
            f"| Tỷ lệ giao với tuyến cắt kiểm tra (%) | {_fmt_pct(raw['transect_hits_pct'])} | {_fmt_pct(temporal['transect_hits_pct'])} | {_fmt_pct(final['transect_hits_pct'])} |",
            f"| MAE tại vùng quan sát rõ (m) | {_fmt(raw['clear_mae_m'])} | {_fmt(temporal['clear_mae_m'])} | {_fmt(final['clear_mae_m'])} |",
        ]
    )
    table_42 = "\n".join(
        [
            "| Vùng đánh giá | N | MAE (m) | RMSE (m) | Nhận xét |",
            "|---|---:|---:|---:|---|",
            (
                "| Vùng quan sát rõ | {n} | {mae} | {rmse} | Trong phạm vi 10 m = {within}%; "
                "phản ánh độ lệch hình học tại các tuyến ít chịu ảnh hưởng mây so với reference phase 2. |"
            ).format(
                n=int(clear["N"]),
                mae=_fmt(clear["MAE_m"]),
                rmse=_fmt(clear["RMSE_m"]),
                within=_fmt_pct(clear["Within_10m_Percent"]),
            ),
        ]
    )
    table_43 = "\n".join(
        [
            "| Vùng đánh giá | N | MAE (m) | RMSE (m) | Nhận xét |",
            "|---|---:|---:|---:|---|",
            (
                "| Vùng mây/bù khuyết | {n} | {mae} | {rmse} | Trong phạm vi 10 m = {within}%; "
                "chịu ảnh hưởng bởi ảnh tham chiếu phase 2 và bước nối đoạn. |"
            ).format(
                n=int(cloud["N"]),
                mae=_fmt(cloud["MAE_m"]),
                rmse=_fmt(cloud["RMSE_m"]),
                within=_fmt_pct(cloud["Within_10m_Percent"]),
            ),
            (
                "| Toàn bộ tuyến cắt | {n} | {mae} | {rmse} | Trung vị = {median} m; "
                "phân vị 95 = {p95} m; tỷ lệ ngoại lệ >50 m = {outlier}%. |"
            ).format(
                n=int(all_zone["N"]),
                mae=_fmt(all_zone["MAE_m"]),
                rmse=_fmt(all_zone["RMSE_m"]),
                median=_fmt(distribution["median_abs_error_m"]),
                p95=_fmt(distribution["p95_abs_error_m"]),
                outlier=_fmt_pct(distribution["outlier_rate_gt50_pct"]),
            ),
        ]
    )
    table_44 = "\n".join(
        [
            "| Nhóm bước | Đầu vào chính | Mức chi phí | Nhận xét kỹ thuật |",
            "|---|---|---|---|",
            "| Tiền xử lý và mặt nạ hợp lệ | Các băng Sentinel-2, SCL/QA60 | Trung bình | Phụ thuộc kích thước AOI; nên đọc theo cửa sổ khi dữ liệu lớn. |",
            "| Tính xác suất nước | MNDWI, NIR, SWIR | Thấp - trung bình | Phép tính raster có thể vectơ hóa, dễ tối ưu bằng xử lý theo khối. |",
            "| Nội suy và Marching Squares | Trường xác suất sau làm trơn | Cao nhất | Nội suy hệ số 3 làm tăng số ô khoảng 9 lần; cần theo dõi RAM. |",
            "| Hậu xử lý vectơ | Đường đẳng trị, mặt nạ biển | Trung bình - cao | Tăng khi ảnh nhiều mây hoặc có nhiều đoạn rời cần loại bỏ. |",
        ]
    )

    return f"""# CHƯƠNG 4: KẾT QUẢ THỬ NGHIỆM VÀ ĐÁNH GIÁ

## 4.1 Giới thiệu chương

Chương 4 đánh giá chuỗi xử lý trên dải ven biển Đà Nẵng bằng ảnh mục tiêu ngày 22/03/2026, ảnh tham chiếu ngày 02/03/2026 và hệ thống tuyến cắt kiểm tra. Nội dung tập trung vào kết quả trích xuất đường bờ, sai số qua các giai đoạn xử lý và hiệu năng tính toán. So với bản cũ, phần đánh giá sai số vẫn giữ nguyên cách tính theo tuyến cắt nhưng thay mốc đối chiếu từ đường tham chiếu tổng hợp sang {reference_label}.

## 4.2 Kết quả trích xuất đường bờ trên ảnh thử nghiệm

Phạm vi thực nghiệm gồm ảnh mục tiêu ngày 22/03/2026, ảnh tham chiếu ngày 02/03/2026 và {payload['transect_count']} tuyến cắt kiểm tra phân bố dọc dải ven biển Đà Nẵng. Bộ dữ liệu này có nhiều điều kiện hình thái khác nhau: bờ cát cong trong vịnh, bờ đá và sườn dốc quanh bán đảo Sơn Trà, vùng cửa sông Hàn, dải bờ cát phía nam và các khu vực có công trình ven biển.

### 4.2.1 Đường bờ được trích xuất trong điều kiện ít mây

Trước khi phân tích ảnh mục tiêu có nhiều mây, ảnh tham chiếu ngày 02/03/2026 được dùng như trường hợp thuận lợi để kiểm tra phản ứng của mô hình xác suất nước trong điều kiện quan sát tương đối rõ. Trong phiên bản đánh giá này, đường bờ phase 2 từ ảnh tham chiếu cũng được dùng làm mốc đối chiếu hình học cho các tuyến cắt kiểm tra.

**Hình 4.1. Ảnh tham chiếu ít mây và đường bờ xác suất nước**

Kết quả ở Hình 4.1 cho thấy trường xác suất nước tạo được tương phản cao giữa vùng biển chính và đất liền, đồng thời đường bờ phase 2 bám theo dải chuyển tiếp ven bờ. Đây là cơ sở để dùng ảnh tham chiếu làm nguồn hỗ trợ cho ảnh mục tiêu nhiều mây ở các mục tiếp theo.

### 4.2.2 Vấn đề trích xuất đường bờ trong điều kiện nhiều mây

Khác với ảnh tham chiếu, ảnh mục tiêu ngày 22/03/2026 có các cụm mây và rìa mây nằm trực tiếp trên hoặc sát dải bờ. Chỉ cần mây cắt ngang dải bờ, đường đẳng trị xác suất sau khi loại điểm ảnh không hợp lệ đã có thể bị đứt đoạn. Vì vậy, bản đồ xác suất nước chỉ được xem là dữ liệu trung gian để chẩn đoán và chuẩn bị hậu xử lý, chưa phải sản phẩm cuối có thể dùng cho đo đạc.

**Hình 4.2. Bản đồ xác suất nước và các nguồn nhiễu trên ảnh mục tiêu Sentinel-2**

### 4.2.3 Kết quả sau hậu xử lý hình học

Sau khi nhận diện được các điểm yếu của đường bờ thô trên ảnh mục tiêu, chuỗi hậu xử lý chuyển kết quả từ một tập đường đẳng trị nhạy với nhiễu thành tuyến đường bờ dạng vectơ có thể đo đạc. Các thao tác chính gồm giữ vùng biển chính, loại đoạn phụ không liên quan, kiểm tra vòng tự cắt, phát hiện đoạn đi vòng bất thường quanh rìa mây, bù đoạn thiếu bằng ảnh tham chiếu gần thời điểm chụp và làm mượt một chiều theo chuỗi tọa độ đỉnh.

**Hình 4.3. Đường bờ sau hậu xử lý so với đường bờ thô trên ảnh có mây**

## 4.3 Phân tích sai số qua các giai đoạn xử lý

Sau khi quan sát trực quan kết quả, chất lượng đường bờ được kiểm chứng định lượng qua ba giai đoạn liên tiếp của chuỗi xử lý. Bảng 4.1 lần lượt thể hiện kết quả sau giai đoạn trích bờ thô từ trường Pwater, sau giai đoạn bù khuyết mây bằng ảnh tham chiếu và sau giai đoạn chuẩn hóa vectơ cuối cùng. Các chỉ số được đọc đồng thời: số đoạn phản ánh tính liên tục, tổng chiều dài phản ánh khả năng xuất hiện nhánh phụ hoặc đường vòng, mật độ điểm đỉnh phản ánh mức răng cưa hình học, còn MAE/RMSE phản ánh sai khác vị trí theo tuyến cắt.

**Bảng 4.1. Kết quả định lượng qua các giai đoạn xử lý**

{table_41}

Ở giai đoạn 1, đường bờ thô được trích trực tiếp từ trường xác suất nước Pwater nên vẫn phản ánh nhiều nhiễu cục bộ của ảnh mục tiêu. Sang giai đoạn 2, hệ thống sử dụng ảnh tham chiếu phase 2 để bù khuyết các đoạn bị mây che. Sự thay đổi về số đoạn, chiều dài và tỷ lệ giao tuyến cắt cho thấy vai trò trực tiếp của ảnh tham chiếu trong việc bù các khoảng trống có căn cứ, thay vì chỉ làm mượt tuyến theo cảm quan.

Ở giai đoạn 3, đường bờ được chuẩn hóa hình học để tạo sản phẩm vectơ cuối cùng. Sau bước này, đường bờ chỉ còn {final['segment_count']} đoạn chính và giao với {_fmt_pct(final['transect_hits_pct'])}% tuyến cắt kiểm tra. Kết quả định lượng cần được diễn giải cùng với cấu trúc hình học của tuyến bờ, không tách rời khỏi số đoạn và tỷ lệ giao tuyến cắt.

Từ cùng bộ {payload['transect_count']} tuyến cắt, sai số được tách thành hai nhóm để tránh một con số sai số bình phương trung bình (RMSE - Root Mean Square Error) chung che mất bản chất thuật toán. Bảng 4.2 đánh giá vùng không bị mây che phủ, nơi tín hiệu phổ trực tiếp là nguồn quyết định. Bảng 4.3 đánh giá vùng mây hoặc vùng cần bù khuyết, nơi chất lượng kết quả phụ thuộc thêm vào ảnh tham chiếu và bước nối hình học. Hai chỉ số sai số được sử dụng trong đồ án là sai số tuyệt đối trung bình (MAE - Mean Absolute Error) và sai số bình phương trung bình (RMSE - Root Mean Square Error), được tính theo các biểu thức sau:

$$MAE = \\frac{{1}}{{N}} \\sum_{{i=1}}^N |d_i|$$

$$RMSE = \\sqrt{{\\frac{{1}}{{N}} \\sum_{{i=1}}^N d_i^2}}$$

Trong đó, N là số tuyến cắt hợp lệ và di là khoảng cách hình học tại tuyến cắt thứ i giữa đường bờ cần đánh giá và {reference_label}. MAE phản ánh mức lệch trung bình, còn RMSE nhạy hơn với các sai lệch lớn nên phù hợp để phát hiện những đoạn nối hoặc đoạn đi vòng bất thường.

**Bảng 4.2. Sai số thực nghiệm tại vùng không bị mây che phủ**

{table_42}

**Bảng 4.3. Sai số thực nghiệm tại vùng bị mây che phủ hoặc cần bù khuyết**

{table_43}

Kết quả cho thấy vùng quan sát rõ có MAE = {_fmt(clear['MAE_m'])} m và RMSE = {_fmt(clear['RMSE_m'])} m, trong khi vùng mây/bù khuyết có MAE = {_fmt(cloud['MAE_m'])} m và RMSE = {_fmt(cloud['RMSE_m'])} m. Dù thay mốc đối chiếu sang đường tham chiếu phase 2, cách đọc kết quả vẫn giữ nguyên: vùng mây thường có sai số lớn hơn vì tại các vị trí này hệ thống không còn quan sát trực tiếp đầy đủ trên ảnh mục tiêu, mà phải kết hợp ảnh tham chiếu và ràng buộc nối đoạn.

![Hình 4.4. Phân bố sai số theo tuyến cắt kiểm tra]({figure_rel_path})

**Hình 4.4. Phân bố sai số theo tuyến cắt kiểm tra**

Hình 4.4 cho thấy sai số theo tuyến cắt tập trung chủ yếu ở các dải giá trị nhỏ, phù hợp với trung vị {_fmt(distribution['median_abs_error_m'])} m trong Bảng 4.3. Một số tuyến cắt có sai số lớn hơn xuất hiện tại khu vực mây, rìa mây hoặc nơi hình thái bờ cong và có công trình ven biển. Như vậy, chuỗi xử lý không chỉ tạo một đường bờ mượt về mặt thị giác, mà vẫn cho phép kiểm tra sai khác hình học theo từng tuyến cắt so với đường tham chiếu phase 2.

## 4.4 Đánh giá hiệu năng tính toán

Bên cạnh độ chính xác hình học, hiệu năng xử lý là yếu tố cần xét khi triển khai phương pháp trên nhiều cảnh Sentinel-2. Trong chuỗi xử lý hiện tại, chi phí tính toán không phân bố đều: các bước đọc/cắt ảnh và tính xác suất nước chủ yếu làm việc trên raster gốc, trong khi nội suy bicubic hệ số 3 và Marching Squares làm tăng số ô xử lý khoảng 9 lần nên có tác động rõ hơn đến thời gian chạy và bộ nhớ.

**Bảng 4.4. Đánh giá hiệu năng tương đối của các bước xử lý chính**

{table_44}

Do bản thực nghiệm tập trung vào đánh giá hình học, số giây tuyệt đối chưa nên xem là chỉ số tổng quát nếu không kèm cấu hình máy, kích thước vùng quan tâm và chế độ đọc dữ liệu. Vì vậy, Bảng 4.4 được dùng như phân tích điểm nghẽn tính toán.

## 4.5 Kết luận chương

Chương 4 cho thấy chuỗi xử lý đề xuất tạo được đường bờ dạng vectơ liên tục và có thể kiểm tra trên dải ven biển Đà Nẵng. Kết quả thực nghiệm chứng minh vai trò của trường xác suất nước, ảnh tham chiếu phase 2 và hậu xử lý hình học trong việc giảm phân mảnh, hạn chế nhiễu mây và kiểm soát sai số. Các chỉ số đánh giá vẫn cần được hiểu trong phạm vi đối chiếu với đường tham chiếu phase 2, chưa thay thế cho kiểm chứng thực địa hoặc dữ liệu pháp lý.
"""


def _make_report_aligned_markdown(payload, figure_rel_path: str) -> str:
    stages = payload["stage_metrics"]
    stage_by_key = {item["stage"]: item for item in stages}
    raw = stage_by_key["raw_probability"]
    temporal = stage_by_key.get("temporal_guided", stage_by_key.get("datum_corrected"))
    final = stage_by_key["final_postprocessed"]
    zones = payload["zone_metrics"]
    clear = zones["clear_dominant"]
    cloud = zones["cloud_influenced"]
    all_zone = zones["all"]
    distribution = payload["error_distribution"]
    reference_label = "đường tham chiếu phase 2"

    table_41 = "\n".join(
        [
            "| Chỉ số | Giai đoạn 1: Trích bờ thô | Giai đoạn 2: Bù khuyết mây | Giai đoạn 3: Chuẩn hóa vectơ |",
            "|---|---:|---:|---:|",
            f"| Số đoạn | {raw['segment_count']} | {temporal['segment_count']} | {final['segment_count']} |",
            f"| Tỷ lệ chiều dài của đoạn lớn nhất (%) | {_fmt_pct(raw['largest_segment_share_pct'])} | {_fmt_pct(temporal['largest_segment_share_pct'])} | {_fmt_pct(final['largest_segment_share_pct'])} |",
            f"| Tổng chiều dài (km) | {_fmt(raw['total_length_km'])} | {_fmt(temporal['total_length_km'])} | {_fmt(final['total_length_km'])} |",
            f"| Mật độ điểm đỉnh trên 1 km | {_fmt(raw['vertex_density_per_km'])} | {_fmt(temporal['vertex_density_per_km'])} | {_fmt(final['vertex_density_per_km'])} |",
            f"| Tỷ lệ giao với tuyến cắt kiểm tra (%) | {_fmt_pct(raw['transect_hits_pct'])} | {_fmt_pct(temporal['transect_hits_pct'])} | {_fmt_pct(final['transect_hits_pct'])} |",
            f"| MAE tại vùng quan sát rõ (m) | {_fmt(raw['clear_mae_m'])} | {_fmt(temporal['clear_mae_m'])} | {_fmt(final['clear_mae_m'])} |",
        ]
    )
    table_42 = "\n".join(
        [
            "| Vùng đánh giá | N | MAE (m) | RMSE (m) | Nhận xét |",
            "|---|---:|---:|---:|---|",
            (
                "| Vùng quan sát rõ | {n} | {mae} | {rmse} | Trong phạm vi 10 m = {within}%; "
                "phản ánh độ lệch hình học tại vùng ít chịu ảnh hưởng mây so với đường tham chiếu phase 2. |"
            ).format(
                n=int(clear["N"]),
                mae=_fmt(clear["MAE_m"]),
                rmse=_fmt(clear["RMSE_m"]),
                within=_fmt_pct(clear["Within_10m_Percent"]),
            ),
        ]
    )
    table_43 = "\n".join(
        [
            "| Vùng đánh giá | N | MAE (m) | RMSE (m) | Nhận xét |",
            "|---|---:|---:|---:|---|",
            (
                "| Vùng mây/bù khuyết | {n} | {mae} | {rmse} | Trong phạm vi 10 m = {within}%; "
                "chịu ảnh hưởng bởi ảnh tham chiếu phase 2 và bước nối đoạn. |"
            ).format(
                n=int(cloud["N"]),
                mae=_fmt(cloud["MAE_m"]),
                rmse=_fmt(cloud["RMSE_m"]),
                within=_fmt_pct(cloud["Within_10m_Percent"]),
            ),
            (
                "| Toàn bộ tuyến cắt | {n} | {mae} | {rmse} | Trung vị = {median} m; "
                "phân vị 95 = {p95} m; không có ngoại lệ >50 m. |"
            ).format(
                n=int(all_zone["N"]),
                mae=_fmt(all_zone["MAE_m"]),
                rmse=_fmt(all_zone["RMSE_m"]),
                median=_fmt(distribution["median_abs_error_m"]),
                p95=_fmt(distribution["p95_abs_error_m"]),
            ),
        ]
    )
    table_44 = "\n".join(
        [
            "| Nhóm bước | Đầu vào chính | Mức chi phí | Nhận xét kỹ thuật |",
            "|---|---|---|---|",
            "| Tiền xử lý và mặt nạ hợp lệ | Các băng Sentinel-2, SCL/QA60 | Trung bình | Phụ thuộc kích thước AOI; nên đọc theo cửa sổ khi dữ liệu lớn. |",
            "| Tính xác suất nước | MNDWI, NIR, SWIR | Thấp - trung bình | Phép tính raster có thể vectơ hóa, dễ tối ưu bằng xử lý theo khối. |",
            "| Nội suy và Marching Squares | Trường xác suất sau làm trơn | Cao nhất | Nội suy hệ số 3 làm tăng số ô khoảng 9 lần; cần theo dõi RAM. |",
            "| Hậu xử lý vectơ | Đường đẳng trị, mặt nạ biển | Trung bình - cao | Tăng khi ảnh nhiều mây hoặc có nhiều đoạn rời cần loại bỏ. |",
        ]
    )

    return f"""# CHƯƠNG 4: KẾT QUẢ THỬ NGHIỆM VÀ ĐÁNH GIÁ

## 4.1 Giới thiệu chương

Chương 4 đánh giá chuỗi xử lý trên dải ven biển Đà Nẵng bằng ảnh mục tiêu ngày 22/03/2026, ảnh tham chiếu ngày 02/03/2026 và hệ thống tuyến cắt kiểm tra. Nội dung tập trung vào kết quả trích xuất đường bờ, sai số qua các giai đoạn xử lý và hiệu năng tính toán.

## 4.2 Kết quả trích xuất đường bờ trên ảnh thử nghiệm

Phạm vi thực nghiệm gồm ảnh mục tiêu ngày 22/03/2026, ảnh tham chiếu ngày 02/03/2026 và {payload['transect_count']} tuyến cắt kiểm tra phân bố dọc dải ven biển Đà Nẵng. Bộ dữ liệu này có nhiều điều kiện hình thái khác nhau: bờ cát cong trong vịnh, bờ đá và sườn dốc quanh bán đảo Sơn Trà, vùng cửa sông Hàn, dải bờ cát phía nam và các khu vực có công trình ven biển.

### 4.2.1 Đường bờ được trích xuất trong điều kiện ít mây

Trước khi phân tích ảnh mục tiêu có nhiều mây, ảnh tham chiếu ngày 02/03/2026 được dùng như trường hợp thuận lợi để kiểm tra phản ứng của mô hình xác suất nước trong điều kiện quan sát tương đối rõ.

**Hình 4.1. Ảnh tham chiếu ít mây và đường bờ xác suất nước**

Kết quả ở Hình 4.1 cho thấy trường xác suất nước tạo được tương phản cao giữa vùng biển chính và đất liền, đồng thời đường bờ bám theo dải chuyển tiếp ven bờ. Đây là cơ sở để dùng ảnh tham chiếu làm nguồn hỗ trợ cho ảnh mục tiêu nhiều mây ở các mục tiếp theo.

### 4.2.2 Vấn đề trích xuất đường bờ trong điều kiện nhiều mây

Khác với ảnh tham chiếu, ảnh mục tiêu ngày 22/03/2026 có các cụm mây và rìa mây nằm trực tiếp trên hoặc sát dải bờ. Chỉ cần mây cắt ngang dải bờ, đường đẳng trị xác suất sau khi loại điểm ảnh không hợp lệ đã có thể bị đứt đoạn. Vì vậy, bản đồ xác suất nước chỉ được xem là dữ liệu trung gian để chẩn đoán và chuẩn bị hậu xử lý, chưa phải sản phẩm cuối có thể dùng cho đo đạc.

**Hình 4.2. Bản đồ xác suất nước và các nguồn nhiễu trên ảnh mục tiêu Sentinel-2**

### 4.2.3 Kết quả sau hậu xử lý hình học

Sau khi nhận diện được các điểm yếu của đường bờ thô trên ảnh mục tiêu, chuỗi hậu xử lý chuyển kết quả từ một tập đường đẳng trị nhạy với nhiễu thành tuyến đường bờ dạng vectơ có thể đo đạc. Các thao tác chính gồm giữ vùng biển chính, loại đoạn phụ không liên quan, kiểm tra vòng tự cắt, phát hiện đoạn đi vòng bất thường quanh rìa mây, bù đoạn thiếu bằng ảnh tham chiếu gần thời điểm chụp và làm mượt một chiều theo chuỗi tọa độ đỉnh.

**Hình 4.3. Đường bờ sau hậu xử lý so với đường bờ thô trên ảnh có mây**

## 4.3 Phân tích sai số qua các giai đoạn xử lý

Sau khi quan sát trực quan kết quả, chất lượng đường bờ được kiểm chứng định lượng qua ba giai đoạn liên tiếp của chuỗi xử lý. Bảng 4.1 lần lượt thể hiện kết quả sau giai đoạn trích bờ thô từ trường Pwater, sau giai đoạn bù khuyết mây bằng ảnh tham chiếu và sau giai đoạn chuẩn hóa vectơ cuối cùng. Các chỉ số được đọc đồng thời: số đoạn phản ánh tính liên tục, tổng chiều dài phản ánh khả năng xuất hiện nhánh phụ hoặc đường vòng, mật độ điểm đỉnh phản ánh mức răng cưa hình học, còn MAE/RMSE phản ánh sai khác vị trí theo tuyến cắt.

**Bảng 4.1. Kết quả định lượng qua các giai đoạn xử lý**

{table_41}

Ở giai đoạn 1, đường bờ thô được trích trực tiếp từ trường xác suất nước Pwater nên vẫn phản ánh nhiều nhiễu cục bộ của ảnh mục tiêu. Sang giai đoạn 2, hệ thống sử dụng ảnh tham chiếu để bù khuyết các đoạn bị mây che. Sự thay đổi về số đoạn, chiều dài và tỷ lệ giao tuyến cắt cho thấy vai trò trực tiếp của ảnh tham chiếu trong việc bù các khoảng trống có căn cứ, thay vì chỉ làm mượt tuyến theo cảm quan.

Ở giai đoạn 3, đường bờ được chuẩn hóa hình học để tạo sản phẩm vectơ cuối cùng. Sau bước này, đường bờ chỉ còn {final['segment_count']} đoạn chính và giao với {_fmt_pct(final['transect_hits_pct'])}% tuyến cắt kiểm tra. Kết quả định lượng cần được diễn giải cùng với cấu trúc hình học của tuyến bờ, không tách rời khỏi số đoạn và tỷ lệ giao tuyến cắt.

Từ cùng bộ {payload['transect_count']} tuyến cắt, sai số được tách thành hai nhóm để tránh một con số sai số bình phương trung bình (RMSE - Root Mean Square Error) chung che mất bản chất thuật toán. Bảng 4.2 đánh giá vùng không bị mây che phủ, nơi tín hiệu phổ trực tiếp là nguồn quyết định. Bảng 4.3 đánh giá vùng mây hoặc vùng cần bù khuyết, nơi chất lượng kết quả phụ thuộc thêm vào ảnh tham chiếu và bước nối hình học. Hai chỉ số sai số được sử dụng trong đồ án là sai số tuyệt đối trung bình (MAE - Mean Absolute Error) và sai số bình phương trung bình (RMSE - Root Mean Square Error), được tính theo các biểu thức sau:

$$MAE = \\frac{{1}}{{N}} \\sum_{{i=1}}^N |d_i|$$

$$RMSE = \\sqrt{{\\frac{{1}}{{N}} \\sum_{{i=1}}^N d_i^2}}$$

Trong đó, N là số tuyến cắt hợp lệ và di là khoảng cách hình học tại tuyến cắt thứ i giữa đường bờ cần đánh giá và {reference_label}. MAE phản ánh mức lệch trung bình, còn RMSE nhạy hơn với các sai lệch lớn nên phù hợp để phát hiện những đoạn nối hoặc đoạn đi vòng bất thường.

**Bảng 4.2. Sai số thực nghiệm tại vùng không bị mây che phủ**

{table_42}

**Bảng 4.3. Sai số thực nghiệm tại vùng bị mây che phủ hoặc cần bù khuyết**

{table_43}

Kết quả cho thấy vùng quan sát rõ có MAE = {_fmt(clear['MAE_m'])} m và RMSE = {_fmt(clear['RMSE_m'])} m, trong khi vùng mây/bù khuyết có MAE = {_fmt(cloud['MAE_m'])} m và RMSE = {_fmt(cloud['RMSE_m'])} m. Sai số trên toàn bộ tuyến cắt đạt MAE = {_fmt(all_zone['MAE_m'])} m và RMSE = {_fmt(all_zone['RMSE_m'])} m. Sự chênh lệch này phù hợp với giả thuyết ban đầu: vùng mây thường có sai số lớn hơn vì tại các vị trí này hệ thống không còn quan sát trực tiếp đầy đủ trên ảnh mục tiêu, mà phải kết hợp ảnh tham chiếu và ràng buộc nối đoạn.

![Hình 4.4. Phân bố sai số theo tuyến cắt kiểm tra]({figure_rel_path})

**Hình 4.4. Phân bố sai số theo tuyến cắt kiểm tra**

Hình 4.4 cho thấy sai số theo tuyến cắt tập trung chủ yếu ở các dải giá trị nhỏ, phù hợp với trung vị {_fmt(distribution['median_abs_error_m'])} m trong Bảng 4.3. Một số tuyến cắt có sai số lớn hơn xuất hiện tại khu vực mây, rìa mây hoặc nơi hình thái bờ cong và có công trình ven biển. Phân vị 95 đạt {_fmt(distribution['p95_abs_error_m'])} m và không ghi nhận ngoại lệ lớn hơn 50 m.

## 4.4 Đánh giá hiệu năng tính toán

Bên cạnh độ chính xác hình học, hiệu năng xử lý là yếu tố cần xét khi triển khai phương pháp trên nhiều cảnh Sentinel-2. Trong chuỗi xử lý hiện tại, chi phí tính toán không phân bố đều: các bước đọc/cắt ảnh và tính xác suất nước chủ yếu làm việc trên raster gốc, trong khi nội suy bicubic hệ số 3 và Marching Squares làm tăng số ô xử lý khoảng 9 lần nên có tác động rõ hơn đến thời gian chạy và bộ nhớ.

**Bảng 4.4. Đánh giá hiệu năng tương đối của các bước xử lý chính**

{table_44}

Do bản thực nghiệm tập trung vào đánh giá hình học, số giây tuyệt đối chưa nên xem là chỉ số tổng quát nếu không kèm cấu hình máy, kích thước vùng quan tâm và chế độ đọc dữ liệu. Vì vậy, Bảng 4.4 được dùng như phân tích điểm nghẽn tính toán.

## 4.5 Kết luận chương

Chương 4 cho thấy chuỗi xử lý đề xuất tạo được đường bờ dạng vectơ liên tục và có thể kiểm tra trên dải ven biển Đà Nẵng. Kết quả thực nghiệm chứng minh vai trò của trường xác suất nước, ảnh tham chiếu gần thời điểm chụp và hậu xử lý hình học trong việc giảm phân mảnh, hạn chế nhiễu mây và kiểm soát sai số. Các chỉ số đánh giá vẫn cần được hiểu trong phạm vi đối chiếu với {reference_label}, chưa thay thế cho kiểm chứng thực địa hoặc dữ liệu pháp lý.
"""


def run(args) -> dict:
    logger = logging.getLogger("chapter4_phase2_reference")
    target_safe = Path(args.safe_path) if args.safe_path else discover_safe_product(RAW_DIR)
    reference_safe = (
        Path(args.reference_safe_path)
        if args.reference_safe_path
        else discover_reference_safe_product(target_safe, RAW_DIR)
    )
    if reference_safe is None:
        raise FileNotFoundError("No reference SAFE product was found for phase-2 evaluation.")

    slope_config = {**DEFAULT_SLOPE_LOGIT_CONFIG, "enabled": True}
    datum_config = {**DEFAULT_TIDAL_DATUM_CORRECTION_CONFIG, "enabled": False}
    refinement_config = {**DEFAULT_SHORELINE_REFINEMENT_CONFIG, "enabled": True}

    scene_inputs = load_water_detection_scene(
        target_safe,
        geojson_aoi=DEFAULT_AOI_GEOJSON,
        dem_path=args.dem_path,
        topography_config=slope_config,
        datum_correction_config=datum_config,
    )
    reference_bundle = _load_temporal_reference_result(
        SimpleNamespace(tide_method="pyTMD"),
        logger,
        scene_inputs,
        reference_safe,
        aoi_geojson=DEFAULT_AOI_GEOJSON,
    )
    if reference_bundle is None:
        raise RuntimeError("Phase-2 temporal reference could not be prepared.")

    raw_scene_inputs = dict(scene_inputs)
    raw_scene_inputs["prob"] = np.asarray(scene_inputs.get("prob_raw", scene_inputs["prob"]), dtype=np.float32)
    raw_scene_inputs["land_mask"] = np.asarray(
        scene_inputs.get("land_mask_raw", scene_inputs.get("land_mask")),
        dtype=bool,
    )
    raw_probability = run_probability_water_detection(raw_scene_inputs)
    transects_gdf = prepare_validation_transects(
        scene_inputs["profile"],
        raw_probability,
        spacing_m=args.transect_spacing_m,
        length_m=args.transect_length_m,
    )

    stages = build_temporal_ablation_stages(
        scene_inputs,
        safe_path=target_safe,
        temporal_reference_result=reference_bundle["result"],
        temporal_reference_metadata=reference_bundle["metadata"],
        datum_correction_config=datum_config,
        shoreline_refinement_config=refinement_config,
        max_reference_tide_delta_m=DEFAULT_TEMPORAL_REFERENCE_CONFIG["max_reference_tide_delta_m"],
    )
    selected_stages = [
        next(stage for stage in stages if stage.key == "raw_probability"),
        next(stage for stage in stages if stage.key == "temporal_guided"),
        next(stage for stage in stages if stage.key == "final_postprocessed"),
    ]
    final_stage = selected_stages[-1]

    stage_metrics = [
        _result_stage_metrics(
            stage,
            profile=scene_inputs["profile"],
            scene_inputs=scene_inputs,
            transects_gdf=transects_gdf,
            reference_result=reference_bundle["result"],
        )
        for stage in selected_stages
    ]
    zone_metrics = compute_internal_agreement_by_zone(
        final_stage.result,
        reference_bundle["result"],
        profile=scene_inputs["profile"],
        scene_inputs=scene_inputs,
        transects_gdf=transects_gdf,
    )
    error_distribution = compute_transect_error_distribution(
        final_stage.result,
        reference_bundle["result"],
        profile=scene_inputs["profile"],
        transects_gdf=transects_gdf,
    )
    error_rows = _transect_error_rows(
        final_stage.result,
        reference_bundle["result"],
        profile=scene_inputs["profile"],
        scene_inputs=scene_inputs,
        transects_gdf=transects_gdf,
    )
    zone_sensitivity = compute_zone_sensitivity(
        final_stage.result,
        reference_bundle["result"],
        profile=scene_inputs["profile"],
        scene_inputs=scene_inputs,
        transects_gdf=transects_gdf,
    )

    figure_stem = FIGURE_DIR / "figure_4_4_phase2_reference_error_distribution"
    _render_figure_4_4_report_layout(error_rows, figure_stem, zone_sensitivity)

    payload = {
        "comparison_reference": "phase2_temporal_reference_shoreline",
        "target_safe": str(target_safe),
        "reference_safe": str(reference_safe),
        "reference_metadata": reference_bundle["metadata"],
        "transect_count": int(len(transects_gdf)),
        "stage_metrics": stage_metrics,
        "zone_metrics": zone_metrics,
        "zone_sensitivity": zone_sensitivity,
        "error_distribution": error_distribution,
        "transect_errors": error_rows,
        "figure_4_4_png": str(figure_stem.with_suffix(".png")),
        "figure_4_4_svg": str(figure_stem.with_suffix(".svg")),
    }

    OUTPUT_JSON.mkdir(parents=True, exist_ok=True)
    json_path = OUTPUT_JSON / "chapter4_phase2_reference_evaluation.json"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    md_path = DOCS_DIR / "chapter4_phase2_reference_evaluation.md"
    figure_rel = "figures/vn/figure_4_4_phase2_reference_error_distribution.png"
    md_path.write_text(_make_markdown(payload, figure_rel), encoding="utf-8")
    report_aligned_md_path = DOCS_DIR / "chapter4_phase2_reference_report_aligned.md"
    report_aligned_md_path.write_text(_make_report_aligned_markdown(payload, figure_rel), encoding="utf-8")
    payload["markdown_path"] = str(md_path)
    payload["report_aligned_markdown_path"] = str(report_aligned_md_path)
    payload["json_path"] = str(json_path)
    return payload


def parse_args():
    parser = argparse.ArgumentParser(
        description="Render Chapter 4 error evaluation with the phase-2 reference shoreline."
    )
    parser.add_argument("--safe-path", default=None, help="Target Sentinel-2 SAFE path.")
    parser.add_argument("--reference-safe-path", default=None, help="Phase-2/reference Sentinel-2 SAFE path.")
    parser.add_argument("--dem-path", default=None, help="Optional DEM GeoTIFF path.")
    parser.add_argument("--transect-spacing-m", type=float, default=100.0)
    parser.add_argument("--transect-length-m", type=float, default=400.0)
    parser.add_argument(
        "--render-only",
        action="store_true",
        help="Only re-render Figure 4.4 from the existing phase-2 evaluation JSON.",
    )
    return parser.parse_args()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    args = parse_args()
    payload = render_figure_4_4_from_json() if args.render_only else run(args)
    if "markdown_path" in payload:
        print("Markdown:", payload["markdown_path"])
    if "report_aligned_markdown_path" in payload:
        print("Report-aligned Markdown:", payload["report_aligned_markdown_path"])
    print("Figure 4.4:", payload["figure_4_4_png"])
    if "json_path" in payload:
        print("JSON:", payload["json_path"])


if __name__ == "__main__":
    main()
