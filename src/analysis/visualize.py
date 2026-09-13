import matplotlib.pyplot as plt
import matplotlib.patheffects as path_effects
import numpy as np
import textwrap
from pathlib import Path
from matplotlib.colors import ListedColormap
from shapely.geometry import LineString, MultiLineString

# Set global styles for paper-ready figures
plt.rcParams.update({
    'font.size': 8.5,                # Base font size for paper
    'font.family': 'sans-serif',
    'font.sans-serif': ['Arial', 'Helvetica', 'DejaVu Sans'],
    'axes.titlesize': 8.5,
    'axes.titleweight': 'bold',
    'figure.titlesize': 9,
    'figure.titleweight': 'bold',
    'axes.labelsize': 8.5,
    'xtick.labelsize': 8,
    'ytick.labelsize': 8,
    'legend.fontsize': 8,
})


def _display_step(height, width, max_dim):
    return max(1, int(np.ceil(max(height, width) / float(max_dim))))


def _format_overview_panel_title(panel_id, title, max_line_length=42, max_lines=3):
    normalized = " ".join(str(title).split())
    wrapped_lines = textwrap.wrap(
        normalized,
        width=max_line_length,
        break_long_words=False,
        break_on_hyphens=False,
    )
    if not wrapped_lines:
        return panel_id

    if len(wrapped_lines) > max_lines:
        wrapped_lines = wrapped_lines[:max_lines]
        wrapped_lines[-1] = wrapped_lines[-1].rstrip(" .,:;") + "..."

    wrapped_lines[0] = f"{panel_id} {wrapped_lines[0]}"
    return "\n".join(wrapped_lines)


def _rgb_for_display(rgb):
    rgb = np.asarray(rgb, dtype=np.float32)
    rgb = np.clip(rgb, 0.0, 1.0)
    return np.nan_to_num(rgb, nan=0.0, posinf=1.0, neginf=0.0)


def _draw_mask_overlay(ax, mask, color, alpha=0.22):
    if mask is None:
        return
    mask = np.asarray(mask, dtype=bool)
    overlay = np.ma.masked_where(~mask, mask)
    ax.imshow(
        overlay,
        cmap=ListedColormap([color]),
        interpolation="nearest",
        alpha=alpha,
    )


def _set_paper_panel(ax, label, title):
    ax.set_title(
        _format_overview_panel_title(label, title, max_line_length=34, max_lines=2),
        loc="left",
        pad=3,
        fontsize=7.5,
        fontweight="bold",
    )
    ax.set_xticks([])
    ax.set_yticks([])
    for spine in ax.spines.values():
        spine.set_visible(True)
        spine.set_linewidth(0.35)
        spine.set_edgecolor("#444444")


def _plot_segments(ax, shoreline):
    if isinstance(shoreline, LineString):
        x, y = shoreline.xy
        ax.plot(x, y, color="#e41a1c", linewidth=1.2, label="Extracted Shoreline")
    elif isinstance(shoreline, MultiLineString):
        for i, line in enumerate(shoreline.geoms):
            x, y = line.xy
            ax.plot(x, y, color="#e41a1c", linewidth=1.2, label="Extracted Shoreline" if i == 0 else "")
    elif shoreline is not None:
        for i, seg in enumerate(shoreline):
            x, y = zip(*seg)
            ax.plot(x, y, color="#e41a1c", linewidth=1.2, label="Extracted Shoreline" if i == 0 else "")


def _plot_array_segments(
    ax,
    shoreline,
    *,
    color,
    label,
    linewidth=1.1,
    alpha=0.95,
    linestyle="-",
    halo=True,
):
    for idx, segment in enumerate(shoreline or []):
        arr = np.asarray(segment, dtype=np.float32)
        if arr.ndim != 2 or arr.shape[0] < 2:
            continue
        line = ax.plot(
            arr[:, 0],
            arr[:, 1],
            color=color,
            linewidth=linewidth,
            alpha=alpha,
            linestyle=linestyle,
            label=label if idx == 0 else "",
        )[0]
        if halo:
            line.set_path_effects([
                path_effects.Stroke(linewidth=linewidth + 1.8, foreground="white", alpha=0.90),
                path_effects.Normal(),
            ])


def plot_tidal_correction_overlay(
    rgb,
    before_shorelines,
    after_shorelines,
    save_path,
    *,
    title="Tidal datum correction: before vs after",
    tide_level_m=None,
    mean_shift_m=None,
    max_shift_m=None,
    max_dim=2048,
):
    h_img, w_img = rgb.shape[:2]
    step = _display_step(h_img, w_img, max_dim)
    display_rgb = _rgb_for_display(rgb[::step, ::step, :])

    def _scale_segments(shorelines):
        if step == 1:
            return shorelines
        return [np.asarray(segment, dtype=np.float32) / float(step) for segment in shorelines or []]

    aspect = h_img / w_img
    fig_w = 8.0
    fig_h = max(4.0, fig_w * aspect)
    fig, ax = plt.subplots(figsize=(fig_w, fig_h), dpi=300)
    fig.set_facecolor("white")
    ax.imshow(display_rgb)
    _plot_array_segments(
        ax,
        _scale_segments(before_shorelines),
        color="#b2182b",
        label="Before tidal correction",
        linewidth=1.45,
        alpha=0.98,
        linestyle="--",
    )
    _plot_array_segments(
        ax,
        _scale_segments(after_shorelines),
        color="#2166ac",
        label="After tidal correction",
        linewidth=1.55,
        alpha=0.98,
    )

    subtitle_parts = []
    if tide_level_m is not None:
        subtitle_parts.append(f"tide={float(tide_level_m):.2f} m")
    if mean_shift_m is not None:
        subtitle_parts.append(f"mean shift={float(mean_shift_m):.1f} m")
    if max_shift_m is not None:
        subtitle_parts.append(f"max shift={float(max_shift_m):.1f} m")
    if subtitle_parts:
        title = f"{title}\n" + " | ".join(subtitle_parts)
    ax.set_title(title, loc="left", fontsize=9, fontweight="bold", pad=6)
    ax.legend(loc="lower right", frameon=True, framealpha=0.88)
    ax.set_xticks([])
    ax.set_yticks([])
    for spine in ax.spines.values():
        spine.set_visible(False)
    plt.subplots_adjust(left=0, right=1, top=0.94, bottom=0)

    save_path = Path(save_path)
    save_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(save_path, dpi=300, facecolor="white")
    plt.close()


def plot_tidal_correction_metrics(
    save_path,
    *,
    tide_metadata,
    reference_metadata=None,
    title="Tidal datum correction summary",
):
    tide_metadata = tide_metadata or {}
    reference_metadata = reference_metadata or {}

    def _pretty_label(value):
        text = str(value)
        replacements = {
            "open_meteo_marine": "Open-Meteo Marine",
            "global_mean_sea_level": "Global mean sea level",
            "observed_csv": "Observed tide-gauge CSV",
        }
        return replacements.get(text, text.replace("_", " "))

    points_shifted = int(tide_metadata.get("points_shifted", 0) or 0)
    points_clipped = int(tide_metadata.get("points_clipped_to_max_shift", 0) or 0)
    tide_level = float(tide_metadata.get("tide_level_m", 0.0) or 0.0)
    mean_shift = float(tide_metadata.get("mean_abs_shift_m", 0.0) or 0.0)
    max_shift = float(tide_metadata.get("max_abs_shift_m", 0.0) or 0.0)
    source = _pretty_label(tide_metadata.get("tide_source") or tide_metadata.get("tide_method") or "unknown")
    quality = _pretty_label(tide_metadata.get("tide_source_quality") or "unknown")
    datum = _pretty_label(tide_metadata.get("tide_reference_datum") or tide_metadata.get("target_datum_m") or "unknown")
    geometry = "compatible" if tide_metadata.get("geometry_compatible", False) else "not compatible"

    ref_shift = float(reference_metadata.get("mean_abs_shift_m", 0.0) or 0.0)
    ref_delta = abs(float(reference_metadata.get("water_level_delta_m", 0.0) or 0.0))

    fig, axes = plt.subplots(
        1,
        2,
        figsize=(7.2, 3.6),
        dpi=300,
        gridspec_kw={"width_ratios": [1.25, 1.0]},
    )
    fig.set_facecolor("white")
    fig.suptitle(title, x=0.04, y=0.98, ha="left", fontsize=11, fontweight="bold")

    labels = ["Final mean\nshift", "Final max\nshift", "Reference mean\nnormalization"]
    values = [mean_shift, max_shift, ref_shift]
    colors = ["#2166ac", "#053061", "#67a9cf"]
    bars = axes[0].bar(labels, values, color=colors, width=0.62)
    axes[0].set_ylabel("Horizontal shift (m)", fontsize=9)
    axes[0].set_title("Shoreline displacement", loc="left", fontsize=9, fontweight="bold")
    axes[0].grid(axis="y", color="#d9d9d9", linewidth=0.7)
    axes[0].set_axisbelow(True)
    axes[0].spines["top"].set_visible(False)
    axes[0].spines["right"].set_visible(False)
    for bar, value in zip(bars, values):
        axes[0].text(
            bar.get_x() + bar.get_width() / 2.0,
            bar.get_height(),
            f"{value:.1f}",
            ha="center",
            va="bottom",
            fontsize=8.5,
            fontweight="bold",
        )

    axes[1].axis("off")
    rows = [
        ("Tide level", f"{tide_level:.2f} m"),
        ("Tide source", str(source)),
        ("Source quality", str(quality)),
        ("Reference datum", str(datum)),
        ("Shifted vertices", f"{points_shifted:,}"),
        ("Clipped vertices", f"{points_clipped:,}"),
        ("Geometry", geometry),
        ("Ref tide delta", f"{ref_delta:.2f} m"),
    ]
    y = 0.92
    for label, value in rows:
        axes[1].text(0.0, y, label, fontsize=8.2, color="#4d4d4d", ha="left", va="top")
        axes[1].text(0.48, y, value, fontsize=8.4, color="#111111", ha="left", va="top", fontweight="bold")
        y -= 0.105
    axes[1].text(
        0.0,
        0.02,
        "Generated from pipeline metadata after DEM-supported tidal datum correction.",
        fontsize=7.3,
        color="#666666",
        ha="left",
        va="bottom",
        wrap=True,
    )

    plt.subplots_adjust(left=0.08, right=0.98, top=0.84, bottom=0.16, wspace=0.28)
    save_path = Path(save_path)
    save_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(save_path, dpi=300, facecolor="white")
    plt.close()

def plot_shoreline(rgb, shoreline, save_path=None):
    # Adjusted figsize to standard double-column width (e.g., 7-8 inches)
    fig, ax = plt.subplots(figsize=(8, 8), dpi=300)
    ax.imshow(rgb)
    _plot_segments(ax, shoreline)
    ax.axis("off")
    plt.subplots_adjust(left=0, right=1, top=1, bottom=0)
    
    if save_path is not None:
        save_path = Path(save_path)
        save_path.parent.mkdir(parents=True, exist_ok=True)
        plt.savefig(save_path, bbox_inches="tight", pad_inches=0, dpi=300)
        plt.close()
    else:
        plt.show()

def plot_water_detection_overview(
    raw_rgb,
    rgb,
    shoreline,
    water_score=None,
    masks=None,
    title="Final Overlay",
    save_path=None,
    max_dim=2048,
    water_score_label="AWEI Water Score Map",
    water_score_vmin=0.0,
    water_score_vmax=1.0,
):
    h_img, w_img = rgb.shape[:2]
    step = _display_step(h_img, w_img, max_dim)

    display_raw_rgb = _rgb_for_display(raw_rgb[::step, ::step, :])
    display_rgb = _rgb_for_display(rgb[::step, ::step, :])
    display_score = None if water_score is None else np.nan_to_num(water_score[::step, ::step], nan=0.0)

    aspect = h_img / w_img
    fig_w = 7.2
    fig_h = fig_w * aspect + 0.15

    fig, axes = plt.subplots(
        2,
        2,
        figsize=(fig_w, fig_h),
        dpi=300,
        constrained_layout=True,
    )
    fig.set_facecolor("white")
    fig.set_constrained_layout_pads(w_pad=0.01, h_pad=0.01, wspace=0.01, hspace=0.02)

    axes[0, 0].imshow(display_raw_rgb)
    _set_paper_panel(axes[0, 0], "(A)", "Raw RGB composite")

    axes[0, 1].imshow(display_raw_rgb)
    if masks is not None:
        clear_mask = masks.get("clear")
        land_mask = masks.get("land")
        if clear_mask is not None:
            clear_ds = clear_mask[::step, ::step]
            _draw_mask_overlay(axes[0, 1], ~clear_ds, "#f0f0f0", alpha=0.42)
        if land_mask is not None:
            land_ds = land_mask[::step, ::step]
            _draw_mask_overlay(axes[0, 1], land_ds, "#2ca25f", alpha=0.20)
    _set_paper_panel(axes[0, 1], "(B)", "Clear/cloud and land masks")

    if display_score is not None:
        score_im = axes[1, 0].imshow(
            display_score,
            cmap="viridis",
            vmin=water_score_vmin,
            vmax=water_score_vmax,
        )
        _set_paper_panel(axes[1, 0], "(C)", water_score_label)
    else:
        score_im = None
        _set_paper_panel(axes[1, 0], "(C)", water_score_label)

    axes[1, 1].imshow(display_raw_rgb)
    if step == 1:
        display_shoreline = shoreline
    else:
        display_shoreline = []
        for segment in shoreline or []:
            display_shoreline.append(np.asarray(segment, dtype=np.float32) / float(step))
    _plot_segments(axes[1, 1], display_shoreline)
    _set_paper_panel(axes[1, 1], "(D)", title)

    if score_im is not None:
        from mpl_toolkits.axes_grid1.inset_locator import inset_axes
        cax = inset_axes(
            axes[1, 0],
            width="56%",
            height="2.8%",
            loc="lower center",
            bbox_to_anchor=(0.0, 0.06, 1.0, 1.0),
            bbox_transform=axes[1, 0].transAxes,
            borderpad=0,
        )
        cbar = fig.colorbar(score_im, cax=cax, orientation="horizontal")
        cbar.ax.xaxis.set_ticks_position("top")
        cbar.ax.tick_params(labelsize=5.8, length=1.6, pad=1)

    if save_path:
        save_path = Path(save_path)
        save_path.parent.mkdir(parents=True, exist_ok=True)
        plt.savefig(save_path, dpi=300, facecolor="white")
        plt.close()
    else:
        plt.show()


def export_awei_map(
    water_score,
    save_path,
    max_dim=2048,
    *,
    colorbar_label="Water Score",
    title="Water Score Map",
):
    """Render the bounded score derived from the active water index."""
    water_score = np.asarray(water_score, dtype=np.float32)
    h_img, w_img = water_score.shape
    step = _display_step(h_img, w_img, max_dim)
    display_score = np.nan_to_num(water_score[::step, ::step], nan=0.0)
    display_h, display_w = display_score.shape
    h_img, w_img = display_h, display_w
    aspect = h_img / w_img
    fig_w = 10.0
    fig_h = 10.0 * aspect

    fig, ax = plt.subplots(figsize=(fig_w, fig_h), dpi=300)
    im = ax.imshow(display_score, cmap="viridis", vmin=0.0, vmax=1.0)
    
    # Use make_axes_locatable to append colorbar to the right of the plot
    from mpl_toolkits.axes_grid1 import make_axes_locatable
    divider = make_axes_locatable(ax)
    cax = divider.append_axes("right", size="5%", pad=0.1)
    
    cbar = fig.colorbar(im, cax=cax, orientation="vertical")
    cbar.set_label(colorbar_label, fontsize=12, weight='bold')
    cbar.ax.tick_params(labelsize=10)
    
    ax.set_title(title, fontweight='bold', fontsize=14)
    ax.axis("off")
    
    # Re-balance margins to ensure the image+colorbar unit is centered on the 3000x3000px canvas
    plt.subplots_adjust(left=0.05, right=0.93, top=0.9, bottom=0.05)

    save_path = Path(save_path)
    save_path.parent.mkdir(parents=True, exist_ok=True)
    # Avoid bbox_inches="tight" to ensure consistent pixel dimensions
    plt.savefig(save_path, dpi=300)
    plt.close()
