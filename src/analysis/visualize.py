import matplotlib.pyplot as plt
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
    prob=None,
    masks=None,
    title="Final Overlay",
    save_path=None,
    max_dim=2048,
    prob_label="Water Probability Map",
    prob_vmin=0.0,
    prob_vmax=1.0,
):
    h_img, w_img = rgb.shape[:2]
    step = _display_step(h_img, w_img, max_dim)

    display_raw_rgb = _rgb_for_display(raw_rgb[::step, ::step, :])
    display_rgb = _rgb_for_display(rgb[::step, ::step, :])
    display_prob = None if prob is None else np.nan_to_num(prob[::step, ::step], nan=0.0)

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

    if display_prob is not None:
        prob_im = axes[1, 0].imshow(
            display_prob,
            cmap="viridis",
            vmin=prob_vmin,
            vmax=prob_vmax,
        )
        _set_paper_panel(axes[1, 0], "(C)", prob_label)
    else:
        prob_im = None
        _set_paper_panel(axes[1, 0], "(C)", prob_label)

    axes[1, 1].imshow(display_raw_rgb)
    if step == 1:
        display_shoreline = shoreline
    else:
        display_shoreline = []
        for segment in shoreline or []:
            display_shoreline.append(np.asarray(segment, dtype=np.float32) / float(step))
    _plot_segments(axes[1, 1], display_shoreline)
    _set_paper_panel(axes[1, 1], "(D)", title)

    if prob_im is not None:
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
        cbar = fig.colorbar(prob_im, cax=cax, orientation="horizontal")
        cbar.ax.xaxis.set_ticks_position("top")
        cbar.ax.tick_params(labelsize=5.8, length=1.6, pad=1)

    if save_path:
        save_path = Path(save_path)
        save_path.parent.mkdir(parents=True, exist_ok=True)
        plt.savefig(save_path, dpi=300, facecolor="white")
        plt.close()
    else:
        plt.show()


def export_water_probability_map(prob, save_path, max_dim=2048):
    """Centralized styling for the standalone probability map."""
    prob = np.asarray(prob, dtype=np.float32)
    h_img, w_img = prob.shape
    step = _display_step(h_img, w_img, max_dim)
    display_prob = np.nan_to_num(prob[::step, ::step], nan=0.0)
    display_h, display_w = display_prob.shape
    h_img, w_img = display_h, display_w
    aspect = h_img / w_img
    fig_w = 10.0
    fig_h = 10.0 * aspect

    fig, ax = plt.subplots(figsize=(fig_w, fig_h), dpi=300)
    im = ax.imshow(display_prob, cmap="viridis", vmin=0.0, vmax=1.0)
    
    # Use make_axes_locatable to append colorbar to the right of the plot
    from mpl_toolkits.axes_grid1 import make_axes_locatable
    divider = make_axes_locatable(ax)
    cax = divider.append_axes("right", size="5%", pad=0.1)
    
    cbar = fig.colorbar(im, cax=cax, orientation="vertical")
    cbar.set_label("Water Probability", fontsize=12, weight='bold')
    cbar.ax.tick_params(labelsize=10)
    
    ax.set_title("Water Probability Map", fontweight='bold', fontsize=14)
    ax.axis("off")
    
    # Re-balance margins to ensure the image+colorbar unit is centered on the 3000x3000px canvas
    plt.subplots_adjust(left=0.05, right=0.93, top=0.9, bottom=0.05)

    save_path = Path(save_path)
    save_path.parent.mkdir(parents=True, exist_ok=True)
    # Avoid bbox_inches="tight" to ensure consistent pixel dimensions
    plt.savefig(save_path, dpi=300)
    plt.close()
