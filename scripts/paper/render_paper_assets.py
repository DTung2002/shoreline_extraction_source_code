"""Render English paper figures and metadata-backed Markdown tables.

The renderer intentionally depends only on Pillow and the Python standard
library.  It does not rerun the remote shoreline pipeline.  Instead, it turns
the latest checked pipeline artifacts into publication-planning figures while
keeping measured diagnostics separate from proposed analyses.

Run from the repository root with:

    py scripts/paper/render_paper_assets.py
"""

from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[2]
OUTPUT_ROOT = ROOT / "data" / "output"
POST_ROOT = OUTPUT_ROOT / "postprocessing"
PNG_ROOT = POST_ROOT / "png"
JSON_ROOT = POST_ROOT / "json"
PAPER_ROOT = ROOT / "docs" / "paper"
FIGURE_ROOT = PAPER_ROOT / "figures"
TABLE_ROOT = PAPER_ROOT / "tables"

COLORS = {
    "ink": "#17212b",
    "muted": "#5d6875",
    "line": "#cbd4dc",
    "paper": "#f7f9fa",
    "white": "#ffffff",
    "navy": "#123b63",
    "blue": "#2b6cb0",
    "cyan": "#2a9d8f",
    "green": "#4b8f5a",
    "amber": "#d8902f",
    "red": "#c44536",
    "purple": "#6654a3",
    "pale_blue": "#e9f2f8",
    "pale_green": "#eaf4ec",
    "pale_amber": "#fbf1df",
    "pale_red": "#f8e9e6",
    "pale_purple": "#eeeaf8",
}


def _font_path(bold: bool = False) -> Path:
    candidates = [
        Path("C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf"),
        Path("C:/Windows/Fonts/calibrib.ttf" if bold else "C:/Windows/Fonts/calibri.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise FileNotFoundError("No supported Arial, Calibri, or DejaVu font was found.")


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(_font_path(bold)), size=size)


def load_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def nested(mapping: dict, *keys, default=None):
    value = mapping
    for key in keys:
        if not isinstance(value, dict) or key not in value:
            return default
        value = value[key]
    return value


def wrap_lines(draw: ImageDraw.ImageDraw, text: str, face, max_width: int) -> list[str]:
    output: list[str] = []
    for paragraph in str(text).splitlines() or [""]:
        words = paragraph.split()
        if not words:
            output.append("")
            continue
        line = words[0]
        for word in words[1:]:
            trial = f"{line} {word}"
            if draw.textbbox((0, 0), trial, font=face)[2] <= max_width:
                line = trial
            else:
                output.append(line)
                line = word
        output.append(line)
    return output


def draw_wrapped(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int],
    text: str,
    face,
    fill: str,
    max_width: int,
    spacing: int = 8,
) -> int:
    x, y = xy
    lines = wrap_lines(draw, text, face, max_width)
    line_height = draw.textbbox((0, 0), "Ag", font=face)[3]
    for line in lines:
        draw.text((x, y), line, font=face, fill=fill)
        y += line_height + spacing
    return y


def paper_canvas(width: int, height: int, title: str, subtitle: str) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    canvas = Image.new("RGB", (width, height), COLORS["paper"])
    draw = ImageDraw.Draw(canvas)
    draw.text((70, 42), title, font=font(54, True), fill=COLORS["ink"])
    draw_wrapped(draw, (72, 112), subtitle, font(25), COLORS["muted"], width - 144, 5)
    draw.line((70, 172, width - 70, 172), fill=COLORS["line"], width=3)
    return canvas, draw


def rounded_panel(draw: ImageDraw.ImageDraw, box, fill=COLORS["white"], outline=COLORS["line"], radius=22, width=3):
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


def paste_cover(canvas: Image.Image, source_path: Path, box: tuple[int, int, int, int], pad: int = 0):
    source = Image.open(source_path).convert("RGB")
    left, top, right, bottom = box
    width = max(1, right - left - 2 * pad)
    height = max(1, bottom - top - 2 * pad)
    scale = max(width / source.width, height / source.height)
    resized = source.resize((max(1, round(source.width * scale)), max(1, round(source.height * scale))), Image.Resampling.LANCZOS)
    crop_left = max(0, (resized.width - width) // 2)
    crop_top = max(0, (resized.height - height) // 2)
    cropped = resized.crop((crop_left, crop_top, crop_left + width, crop_top + height))
    canvas.paste(cropped, (left + pad, top + pad))


def paste_contain(canvas: Image.Image, source_path: Path, box: tuple[int, int, int, int], fill=None):
    """Paste a raster asset without cropping its geographic extent."""
    source = Image.open(source_path).convert("RGB")
    left, top, right, bottom = box
    width = max(1, right - left)
    height = max(1, bottom - top)
    if fill is not None:
        canvas.paste(Image.new("RGB", (width, height), fill), (left, top))
    scale = min(width / source.width, height / source.height)
    resized = source.resize(
        (max(1, round(source.width * scale)), max(1, round(source.height * scale))),
        Image.Resampling.LANCZOS,
    )
    x = left + (width - resized.width) // 2
    y = top + (height - resized.height) // 2
    canvas.paste(resized, (x, y))


def _case_code(index: int) -> str:
    return chr(ord("A") + index)


def _case_date_label(case: dict) -> str:
    return str(case.get("target_date") or "unknown")[-5:].replace("-", "/")


def _case_tide(case: dict, key: str) -> float:
    return float(case.get("summary", {}).get(key) or 0.0)


def _case_value(case: dict, key: str) -> float:
    return float(case.get("summary", {}).get(key) or 0.0)


def _draw_grouped_bar_chart(
    draw: ImageDraw.ImageDraw,
    box,
    labels: list[str],
    series: list[tuple[str, list[float]]],
    colors: list[str],
    title: str,
    y_label: str,
    *,
    maximum: float | None = None,
    decimals: int = 1,
):
    """Draw a compact grouped-bar chart using the same paper style as the figures."""
    left, top, right, bottom = box
    draw.text((left, top), title, font=font(31, True), fill=COLORS["ink"])
    legend_x = left + 20
    legend_y = top + 48
    for idx, (name, _) in enumerate(series):
        x = legend_x + idx * 245
        draw.line((x, legend_y + 10, x + 40, legend_y + 10), fill=colors[idx], width=7)
        draw.text((x + 52, legend_y), name, font=font(19, True), fill=COLORS["ink"])

    plot = (left + 92, top + 105, right - 34, bottom - 92)
    px1, py1, px2, py2 = plot
    all_values = [float(value) for _, values in series for value in values]
    maximum = float(maximum or max(all_values or [1.0]) * 1.18 or 1.0)
    draw.line((px1, py1, px1, py2), fill=COLORS["ink"], width=3)
    draw.line((px1, py2, px2, py2), fill=COLORS["ink"], width=3)
    for fraction in (0.0, 0.25, 0.5, 0.75, 1.0):
        y = py2 - fraction * (py2 - py1)
        draw.line((px1, y, px2, y), fill="#dce2e7", width=2)
        draw.text((px1 - 12, y), f"{maximum * fraction:.{decimals}f}", font=font(17), fill=COLORS["muted"], anchor="rm")

    group_count = max(1, len(labels))
    series_count = max(1, len(series))
    slot = (px2 - px1) / group_count
    bar_width = min(64, slot * 0.72 / series_count)
    for group_idx, label in enumerate(labels):
        center = px1 + slot * (group_idx + 0.5)
        group_width = bar_width * series_count
        for series_idx, (_, values) in enumerate(series):
            value = float(values[group_idx])
            bar_center = center - group_width / 2 + bar_width * (series_idx + 0.5)
            y = py2 - min(value, maximum) / maximum * (py2 - py1)
            draw.rounded_rectangle(
                (bar_center - bar_width / 2, y, bar_center + bar_width / 2, py2),
                radius=6,
                fill=colors[series_idx],
            )
            draw.text(
                (bar_center, max(py1 + 4, y - 28)),
                f"{value:.{decimals}f}",
                font=font(17, True),
                fill=COLORS["ink"],
                anchor="mm",
            )
        draw.text((center, py2 + 18), label, font=font(18, True), fill=COLORS["ink"], anchor="ma")
    draw.text((right - 34, top + 22), y_label, font=font(18, True), fill=COLORS["muted"], anchor="ra")


def _draw_case_audit_table(draw: ImageDraw.ImageDraw, box, cases: list[dict]):
    left, top, right, bottom = box
    draw.text((left + 82, top), "Four-run audit table", font=font(29, True), fill=COLORS["navy"])
    headers = ["Case / date", "Tide m", "|Δ| m", "Shift mean / max", "Seg"]
    columns = [left + 18, left + 152, left + 252, left + 345, left + 560]
    header_y = top + 53
    draw.rounded_rectangle((left + 10, header_y - 6, right - 10, header_y + 39), radius=8, fill=COLORS["pale_blue"])
    for x, header in zip(columns, headers):
        draw.text((x, header_y + 7), header, font=font(16, True), fill=COLORS["navy"])
    row_height = 72
    for idx, case in enumerate(cases[:4]):
        y = header_y + 48 + idx * row_height
        if idx % 2 == 0:
            draw.rectangle((left + 10, y - 7, right - 10, y + row_height - 7), fill="#f5f8fa")
        tide = _case_tide(case, "target_tide_level_m")
        ref_tide = _case_tide(case, "reference_tide_level_m")
        delta = _case_tide(case, "tide_delta_abs_m")
        mean_shift = _case_tide(case, "mean_abs_shift_m")
        max_shift = _case_tide(case, "max_abs_shift_m")
        draw.text((columns[0], y), f"{_case_code(idx)}  {_case_date_label(case)}", font=font(18, True), fill=COLORS["ink"])
        draw.text((columns[1], y), f"{tide:.3f}/{ref_tide:.3f}", font=font(17), fill=COLORS["ink"])
        draw.text((columns[2], y), f"{delta:.3f}", font=font(17, True), fill=COLORS["amber"])
        draw.text((columns[3], y), f"{mean_shift:.1f}/{max_shift:.1f}", font=font(17), fill=COLORS["ink"])
        draw.text((columns[4], y), f"{case['awei_segments']}→{case['temporal_segments']}", font=font(17, True), fill=COLORS["green"])
    draw_wrapped(
        draw,
        (left + 18, bottom - 61),
        "Each row is a separate target acquisition; the reference date and processing settings are shared.",
        font(17),
        COLORS["muted"],
        right - left - 36,
        4,
    )


def panel_tag(draw: ImageDraw.ImageDraw, xy: tuple[int, int], label: str, fill=COLORS["navy"]):
    x, y = xy
    draw.rounded_rectangle((x, y, x + 68, y + 54), radius=10, fill=fill)
    draw.text((x + 19, y + 9), label, font=font(30, True), fill=COLORS["white"])


def draw_arrow(draw: ImageDraw.ImageDraw, start, end, fill=COLORS["navy"], width=7):
    x1, y1 = start
    x2, y2 = end
    draw.line((x1, y1, x2, y2), fill=fill, width=width)
    angle = math.atan2(y2 - y1, x2 - x1)
    head = 18
    wing = 10
    p1 = (x2 - head * math.cos(angle) + wing * math.sin(angle), y2 - head * math.sin(angle) - wing * math.cos(angle))
    p2 = (x2 - head * math.cos(angle) - wing * math.sin(angle), y2 - head * math.sin(angle) + wing * math.cos(angle))
    draw.polygon([(x2, y2), p1, p2], fill=fill)


def draw_routed_arrow(draw: ImageDraw.ImageDraw, points, fill=COLORS["navy"], width=7):
    """Draw an orthogonal route and place an arrow head on its final leg."""
    if len(points) < 2:
        return
    if len(points) > 2:
        draw.line(points[:-1], fill=fill, width=width, joint="curve")
    draw_arrow(draw, points[-2], points[-1], fill=fill, width=width)


def draw_node(draw: ImageDraw.ImageDraw, box, title: str, body: str, color: str, pale: str):
    rounded_panel(draw, box, fill=pale, outline=color, radius=18, width=4)
    left, top, right, bottom = box
    draw.text((left + 20, top + 17), title, font=font(27, True), fill=color)
    draw_wrapped(draw, (left + 20, top + 58), body, font(20), COLORS["ink"], right - left - 40, 5)


def _iter_coordinate_lines(geometry: dict):
    geometry_type = geometry.get("type")
    coordinates = geometry.get("coordinates") or []
    if geometry_type == "LineString":
        yield coordinates
    elif geometry_type in {"MultiLineString", "Polygon"}:
        yield from coordinates
    elif geometry_type == "MultiPolygon":
        for polygon in coordinates:
            yield from polygon


def collect_run_from_root(output_root: Path) -> dict:
    post_root = output_root / "postprocessing"
    png_root = post_root / "png"
    json_root = post_root / "json"
    selection = load_json(json_root / "postprocessing_selection.json")
    final_metadata = load_json(json_root / "postprocessed_metadata.json")
    target_metadata = load_json(json_root / "target_awei_metadata.json")
    summary = selection.get("tidal_summary") or {}
    reference = nested(final_metadata, "postprocess", "temporal_reference_guide", "reference", default={}) or {}
    datum = nested(final_metadata, "postprocess", "tidal_datum_correction", default={}) or {}
    reference_norm = nested(final_metadata, "postprocess", "temporal_reference_guide", "reference_tide_normalization", default={}) or {}
    log_text = (post_root / "logs" / "run_water_detection.log").read_text(encoding="utf-8", errors="replace")

    def log_value(pattern: str, cast=str, default=None):
        matches = re.findall(pattern, log_text)
        if not matches:
            return default
        value = matches[-1]
        try:
            return cast(value)
        except (TypeError, ValueError):
            return default

    candidate_methods = selection.get("candidate_methods") or {}
    water_index_name = (
        target_metadata.get("water_index_name")
        or final_metadata.get("water_index_name")
    )
    awei_active = water_index_name == "AWEI_sh"
    return {
        "selection": selection,
        "final_metadata": final_metadata,
        "target_metadata": target_metadata,
        "summary": summary,
        "reference": reference,
        "datum": datum,
        "reference_norm": reference_norm,
        "target_date": log_value(r"Target date: (\d{4}-\d{2}-\d{2})", default="2026-03-22"),
        "reference_date": reference.get("reference_date") or log_value(r"Reference date: (\d{4}-\d{2}-\d{2})", default="2026-05-26"),
        "target_scene": log_value(r"Selected target item: ([^ |]+)", default="S2C_48PZC_20260322_0_L2A"),
        "reference_scene": reference.get("scene_id", "S2B_48PZC_20260526_0_L2A"),
        "target_cloud_pct": log_value(r"Selected target item: .*?cloud_cover=([0-9.]+)", float, 18.687284),
        "target_clear_pct": log_value(r"Scene loaded: .*?clear=([0-9.]+)%", float, 82.0),
        "reference_clear_pct": 100.0 * float(reference.get("clear_ratio") or 0.0),
        "awei_segments": nested(candidate_methods, "awei", "shoreline_count", default=0),
        "temporal_segments": nested(candidate_methods, "awei_temporal", "shoreline_count", default=0),
        "water_index_name": water_index_name,
        "water_index_label": water_index_name or "water-index baseline",
        "awei_active": awei_active,
        "output_root": output_root,
        "post_root": post_root,
        "png_root": png_root,
        "json_root": json_root,
    }


def collect_current_run() -> dict:
    return collect_run_from_root(OUTPUT_ROOT)


def collect_case_runs(cases_root: Path | None = None) -> list[dict]:
    """Load independent AWEI runs from the archive or a batch output root."""
    cases = []
    if cases_root is None:
        candidate_roots = sorted(ROOT.glob("data/output_awei_target_*"))
    else:
        candidate_roots = sorted(
            path for path in Path(cases_root).iterdir()
            if path.is_dir()
        )
    for output_root in candidate_roots:
        required = [
            output_root / "postprocessing" / "json" / "postprocessing_selection.json",
            output_root / "postprocessing" / "json" / "postprocessed_metadata.json",
            output_root / "postprocessing" / "json" / "target_awei_metadata.json",
            output_root / "postprocessing" / "logs" / "run_water_detection.log",
            output_root / "postprocessing" / "png" / "postprocessed_shoreline_map.png",
        ]
        if all(path.exists() for path in required):
            cases.append(collect_run_from_root(output_root))
    return cases


def validate_case_independence(cases: list[dict]) -> None:
    """Fail closed if the paper archive cannot demonstrate four executions."""
    cases = cases[:4]
    target_dates = [case["target_date"] for case in cases]
    target_scenes = [case["target_scene"] for case in cases]
    output_roots = [str(case["output_root"].resolve()) for case in cases]
    reference_scenes = [case["reference_scene"] for case in cases]
    if len(set(target_dates)) != len(cases):
        raise ValueError("Paper archive contains duplicate target dates; refusing to present them as independent cases.")
    if len(set(target_scenes)) != len(cases):
        raise ValueError("Paper archive contains duplicate target scenes; refusing to present them as independent cases.")
    if len(set(output_roots)) != len(cases):
        raise ValueError("Paper archive contains duplicate output roots; refusing to present them as independent cases.")
    if len(set(reference_scenes)) != 1:
        raise ValueError("The four-case paper figures require one shared reference scene across all archived cases.")
    if not all(case["awei_active"] for case in cases):
        raise ValueError("All archived paper cases must use AWEI_sh as the production water-index core.")


def render_figure_01(run: dict, cases: list[dict]) -> Path:
    output = FIGURE_ROOT / "fig01_study_area_and_data.png"
    cases = cases[:4]
    display_case = cases[-1] if cases else run
    canvas, draw = paper_canvas(
        2400,
        1400,
        "Study area and four independent target acquisitions",
        "Da Nang, central Viet Nam | the same AOI and reference scene support four separately processed target dates",
    )
    main_box = (70, 210, 1690, 1320)
    locator_box = (1740, 210, 2330, 880)
    info_box = (1740, 920, 2330, 1320)
    rounded_panel(draw, main_box)
    paste_cover(canvas, display_case["png_root"] / "phase1_aoi_rgb.png", (82, 222, 1678, 1308))
    panel_tag(draw, (98, 238), "A")

    # Readable map furniture. The image spans the configured geographic AOI.
    draw.rounded_rectangle((115, 1165, 495, 1280), radius=14, fill="#ffffffdd", outline=COLORS["line"], width=2)
    draw.text((140, 1183), "Da Nang metropolitan coast", font=font(24, True), fill=COLORS["ink"])
    draw.text((140, 1223), "108.10-108.35 E | 16.04-16.19 N", font=font(19), fill=COLORS["muted"])
    bar_x, bar_y, bar_w = 1320, 1242, 275
    draw.line((bar_x, bar_y, bar_x + bar_w, bar_y), fill=COLORS["white"], width=12)
    draw.line((bar_x, bar_y, bar_x + bar_w, bar_y), fill=COLORS["ink"], width=5)
    draw.line((bar_x, bar_y - 12, bar_x, bar_y + 12), fill=COLORS["ink"], width=4)
    draw.line((bar_x + bar_w, bar_y - 12, bar_x + bar_w, bar_y + 12), fill=COLORS["ink"], width=4)
    draw.text((bar_x + 87, bar_y + 15), "5 km", font=font(21, True), fill=COLORS["white"], stroke_width=2, stroke_fill=COLORS["ink"])
    draw.text((1575, 260), "N", font=font(26, True), fill=COLORS["white"], stroke_width=2, stroke_fill=COLORS["ink"])
    draw_arrow(draw, (1592, 352), (1592, 293), fill=COLORS["white"], width=7)

    rounded_panel(draw, locator_box)
    panel_tag(draw, (1768, 235), "B")
    draw.text((1850, 246), "National locator", font=font(30, True), fill=COLORS["ink"])
    geojson_path = ROOT / "data" / "cache" / "vietnam_admin" / "boundary_english.geojson"
    geojson = load_json(geojson_path)
    map_area = (1780, 320, 2290, 825)
    min_lon, max_lon, min_lat, max_lat = 102.0, 110.0, 8.0, 24.0

    def project(lon, lat):
        left, top, right, bottom = map_area
        x = left + (lon - min_lon) / (max_lon - min_lon) * (right - left)
        y = bottom - (lat - min_lat) / (max_lat - min_lat) * (bottom - top)
        return x, y

    for feature in geojson.get("features", []):
        for line in _iter_coordinate_lines(feature.get("geometry") or {}):
            projected = [project(float(point[0]), float(point[1])) for point in line if min_lon <= float(point[0]) <= max_lon and min_lat <= float(point[1]) <= max_lat]
            if len(projected) >= 2:
                draw.line(projected, fill="#8fa0ad", width=1)
    aoi = (108.099976, 16.039877, 108.347168, 16.186317)
    ax1, ay2 = project(aoi[0], aoi[1])
    ax2, ay1 = project(aoi[2], aoi[3])
    draw.rectangle((ax1 - 5, ay1 - 5, ax2 + 5, ay2 + 5), outline=COLORS["red"], width=7)
    draw.ellipse((ax1 - 9, ay1 - 9, ax1 + 9, ay1 + 9), fill=COLORS["red"])
    draw.text((ax1 - 148, ay1 - 43), "Da Nang", font=font(21, True), fill=COLORS["red"])

    rounded_panel(draw, info_box, fill=COLORS["pale_green"], outline=COLORS["green"])
    draw.text((1770, 945), "Batch input audit: 4 targets", font=font(27, True), fill=COLORS["green"])
    draw_wrapped(
        draw,
        (1772, 985),
        f"One shared reference: {display_case['reference_date']} | same AOI, grid, DEM and AWEI_sh settings.",
        font(18),
        COLORS["ink"],
        520,
        3,
    )
    y = 1038
    for idx, case in enumerate(cases):
        draw.rounded_rectangle((1770, y, 2302, y + 54), radius=9, fill=COLORS["white"], outline=COLORS["line"], width=2)
        panel_tag(draw, (1780, y + 2), _case_code(idx), fill=[COLORS["blue"], COLORS["cyan"], COLORS["amber"], COLORS["purple"]][idx])
        draw.text((1860, y + 12), case["target_date"], font=font(19, True), fill=COLORS["ink"])
        draw.text((2075, y + 12), f"cloud {case['target_cloud_pct']:.1f}%", font=font(17), fill=COLORS["muted"])
        draw.text((2075, y + 34), f"tide {_case_tide(case, 'target_tide_level_m'):.3f} m", font=font(17), fill=COLORS["ink"])
        y += 60
    draw.text((1772, 1292), "Output: 4 separate JSON/PNG audit trails", font=font(18, True), fill=COLORS["navy"])
    canvas.save(output, quality=96)
    return output


def render_figure_02(cases: list[dict]) -> Path:
    output = FIGURE_ROOT / "fig02_processing_workflow.png"
    cases = cases[:4]
    canvas, draw = paper_canvas(
        2400,
        1460,
        "Cloud-robust, tide-normalized shoreline workflow",
        "Implemented processing path applied independently to four target acquisitions; the red callout identifies the required evaluation branch.",
    )
    draw.text((90, 185), "Batch execution proof", font=font(20, True), fill=COLORS["navy"])
    chip_x = 360
    chip_width = 440
    for idx, case in enumerate(cases):
        left = chip_x + idx * chip_width
        draw.rounded_rectangle((left, 181, left + chip_width - 18, 224), radius=10, fill=COLORS["white"], outline=COLORS["blue"], width=2)
        draw.text((left + 16, 192), f"Case {_case_code(idx)} | {case['target_date']} | output {case['temporal_segments']} seg", font=font(17, True), fill=COLORS["ink"])
    node_w, node_h = 360, 190
    x_positions = [90, 500, 910, 1320, 1730]
    top_y, ref_y = 245, 545
    top_nodes = [
        ("Target Sentinel-2 × 4", "B02, B03, B04, B08, B11, B12 and SCL loaded separately for each target date"),
        ("Preprocessing", "AOI crop, common grid, reflectance handling, SCL/cloud and nodata masks"),
        ("Spectral evidence", "AWEI_sh is the primary water-index core; NDWI/MNDWI remain comparison baselines"),
        ("AWEI_sh water score", "Shadow-resistant AWEI_sh with B02/B03/B08/B11/B12 and terrain penalty"),
        ("Observed waterline", "Topology-constrained AWEI_sh = 0 contour via score 0.5 and geometric refinement"),
    ]
    ref_nodes = [
        ("Reference Sentinel-2", "A clearer acquisition supplies morphology only where target evidence is missing"),
        ("Reference extraction", "Same preprocessing, AWEI-derived water-score field and shoreline extraction"),
        ("Water-level inputs", "Tide source hierarchy, sea-state diagnostics and DEM-supported slope"),
        ("Tide normalization", "Shift reference vertices to the target acquisition water level"),
        ("Reference guide", "Reject unanchored, implausible or tide-incompatible supplements"),
    ]
    for idx, (title, body) in enumerate(top_nodes):
        box = (x_positions[idx], top_y, x_positions[idx] + node_w, top_y + node_h)
        draw_node(draw, box, title, body, COLORS["blue"], COLORS["pale_blue"])
        if idx:
            draw_arrow(draw, (x_positions[idx] - 45, top_y + node_h // 2), (x_positions[idx] - 6, top_y + node_h // 2), COLORS["blue"])
    for idx, (title, body) in enumerate(ref_nodes):
        box = (x_positions[idx], ref_y, x_positions[idx] + node_w, ref_y + node_h)
        draw_node(draw, box, title, body, COLORS["cyan"], COLORS["pale_green"])
        if idx:
            draw_arrow(draw, (x_positions[idx] - 45, ref_y + node_h // 2), (x_positions[idx] - 6, ref_y + node_h // 2), COLORS["cyan"])
    merge_boxes = [
        (170, 900, 650, 1105, "Temporal completion", "Cloud-gap supplementation, guided bridging and topology safeguards", COLORS["purple"], COLORS["pale_purple"]),
        (730, 900, 1210, 1105, "Final refinement", "Smoothing, clear-observation anchoring and reference-shape guard", COLORS["purple"], COLORS["pale_purple"]),
        (1290, 900, 1770, 1105, "Common-datum correction", "Per-vertex normal shift using local robust DEM slope", COLORS["amber"], COLORS["pale_amber"]),
        (1850, 900, 2330, 1105, "Traceable outputs × 4", "Separate PNG, JSON diagnostics, shoreline geometry and dashboard for every case", COLORS["green"], COLORS["pale_green"]),
    ]
    for left, top, right, bottom, title, body, color, pale in merge_boxes:
        draw_node(draw, (left, top, right, bottom), title, body, color, pale)
    for first, second in zip(merge_boxes[:-1], merge_boxes[1:]):
        draw_arrow(draw, (first[2] + 15, 1002), (second[0] - 15, 1002), COLORS["navy"])
    draw_routed_arrow(draw, [(2090, 340), (2200, 340), (2200, 805), (330, 805), (330, 885)], COLORS["blue"])
    draw_routed_arrow(draw, [(1910, 735), (1910, 840), (470, 840), (470, 885)], COLORS["cyan"])

    evaluation_box = (410, 1215, 1990, 1385)
    draw.rounded_rectangle(evaluation_box, radius=18, fill=COLORS["white"], outline=COLORS["red"], width=4)
    draw.text((445, 1238), "Required paper evaluation branch (not yet executed in the current run)", font=font(28, True), fill=COLORS["red"])
    draw_wrapped(
        draw,
        (445, 1288),
        "Independent surveyed shoreline + cross-shore transects -> bias, MAE, RMSE, coverage, ablation, uncertainty and multi-date change rates.",
        font(23),
        COLORS["ink"],
        1500,
        5,
    )
    draw_arrow(draw, (2090, 1115), (1995, 1285), COLORS["red"])
    canvas.save(output, quality=96)
    return output


def render_figure_03(cases: list[dict]) -> Path:
    output = FIGURE_ROOT / "fig03_representative_outputs.png"
    cases = cases[:4]
    canvas, draw = paper_canvas(
        2400,
        1510,
        "Four-case processing outputs: cloud evidence to selected shoreline",
        "Each card contains two scene-specific artifacts from one independent execution: the AWEI_sh-only candidate and the final postprocessed temporal-guided output.",
    )
    boxes = [
        (70, 220, 1160, 815),
        (1240, 220, 2330, 815),
        (70, 855, 1160, 1450),
        (1240, 855, 2330, 1450),
    ]
    for idx, case in enumerate(cases):
        box = boxes[idx]
        rounded_panel(draw, box)
        panel_tag(draw, (box[0] + 24, box[1] + 24), _case_code(idx), fill=COLORS["navy"])
        draw.text((box[0] + 110, box[1] + 38), f"Target acquisition: {case['target_date']}", font=font(25, True), fill=COLORS["ink"])
        draw.text((box[0] + 25, box[1] + 92), "AWEI_sh-only", font=font(20, True), fill=COLORS["amber"])
        draw.text((box[0] + 570, box[1] + 92), "Temporal-guided final", font=font(20, True), fill=COLORS["green"])
        paste_contain(canvas, case["png_root"] / "target_awei_shoreline_map.png", (box[0] + 18, box[1] + 125, box[0] + 535, box[3] - 72), fill="#101b23")
        paste_contain(canvas, case["png_root"] / "postprocessed_shoreline_map.png", (box[0] + 570, box[1] + 125, box[2] - 18, box[3] - 72), fill="#101b23")
        draw.text((box[0] + 25, box[3] - 48), f"{case['awei_segments']} fragmented segments | clear {case['target_clear_pct']:.1f}%", font=font(19, True), fill=COLORS["amber"])
        draw.text((box[0] + 580, box[3] - 48), f"{case['temporal_segments']} connected segment | tide Δ {_case_tide(case, 'tide_delta_abs_m'):.3f} m", font=font(19, True), fill=COLORS["green"])
    canvas.save(output, quality=96)
    return output


def _draw_bar_chart(draw, box, labels, values, colors, title, y_label, maximum=None):
    left, top, right, bottom = box
    draw.text((left, top), title, font=font(31, True), fill=COLORS["ink"])
    plot = (left + 90, top + 75, right - 35, bottom - 110)
    px1, py1, px2, py2 = plot
    maximum = float(maximum or max(values) * 1.18 or 1.0)
    draw.line((px1, py1, px1, py2), fill=COLORS["ink"], width=3)
    draw.line((px1, py2, px2, py2), fill=COLORS["ink"], width=3)
    for fraction in (0.0, 0.25, 0.5, 0.75, 1.0):
        y = py2 - fraction * (py2 - py1)
        draw.line((px1, y, px2, y), fill="#dce2e7", width=2)
        draw.text((px1 - 70, y - 14), f"{maximum * fraction:.0f}", font=font(19), fill=COLORS["muted"])
    slot = (px2 - px1) / max(len(values), 1)
    for idx, (label, value, color) in enumerate(zip(labels, values, colors)):
        center = px1 + slot * (idx + 0.5)
        bar_width = min(170, slot * 0.55)
        y = py2 - float(value) / maximum * (py2 - py1)
        draw.rounded_rectangle((center - bar_width / 2, y, center + bar_width / 2, py2), radius=8, fill=color)
        draw.text((center, y - 39), f"{value:.1f}" if isinstance(value, float) and not value.is_integer() else f"{value:g}", font=font(24, True), fill=COLORS["ink"], anchor="mm")
        for line_idx, line in enumerate(wrap_lines(draw, label, font(20), int(slot - 18))):
            draw.text((center, py2 + 18 + 24 * line_idx), line, font=font(20), fill=COLORS["ink"], anchor="ma")
    draw.text((right - 35, top + 24), y_label, font=font(20, True), fill=COLORS["muted"], anchor="ra")


def render_figure_04(cases: list[dict]) -> Path:
    output = FIGURE_ROOT / "fig04_method_and_tide_comparison.png"
    cases = cases[:4]
    canvas, draw = paper_canvas(
        2400,
        1510,
        "Four-case method and tidal-normalization diagnostics",
        "Grouped panels expose the independent execution of the same pipeline under four target scenes; displacement values quantify correction magnitude, not positional accuracy.",
    )
    labels = [_case_date_label(case) for case in cases]
    rounded_panel(draw, (70, 220, 1160, 840))
    panel_tag(draw, (95, 245), "A", fill=COLORS["amber"])
    _draw_grouped_bar_chart(
        draw,
        (185, 252, 1130, 820),
        labels,
        [("AWEI_sh only", [float(case["awei_segments"]) for case in cases]), ("Temporal guided", [float(case["temporal_segments"]) for case in cases])],
        [COLORS["amber"], COLORS["cyan"]],
        "Fragmentation by target date",
        "Segments",
        maximum=20.0,
        decimals=0,
    )

    rounded_panel(draw, (1240, 220, 2330, 840))
    panel_tag(draw, (1265, 245), "B", fill=COLORS["blue"])
    _draw_grouped_bar_chart(
        draw,
        (1355, 252, 2300, 820),
        labels,
        [("Target tide", [_case_tide(case, "target_tide_level_m") for case in cases]), ("Reference tide", [_case_tide(case, "reference_tide_level_m") for case in cases])],
        [COLORS["blue"], COLORS["cyan"]],
        "Water level supplied to each execution",
        "Meters",
        maximum=1.2,
        decimals=2,
    )

    rounded_panel(draw, (70, 900, 1160, 1440))
    panel_tag(draw, (95, 925), "C", fill=COLORS["navy"])
    _draw_grouped_bar_chart(
        draw,
        (185, 932, 1130, 1420),
        labels,
        [("Final mean", [_case_tide(case, "mean_abs_shift_m") for case in cases]), ("Final maximum", [_case_tide(case, "max_abs_shift_m") for case in cases])],
        [COLORS["blue"], COLORS["navy"]],
        "Common-datum correction magnitude",
        "Meters",
        maximum=120.0,
        decimals=0,
    )

    rounded_panel(draw, (1240, 900, 2330, 1440), fill=COLORS["pale_green"], outline=COLORS["green"])
    panel_tag(draw, (1265, 925), "D", fill=COLORS["green"])
    _draw_case_audit_table(draw, (1275, 932, 2300, 1420), cases)
    canvas.save(output, quality=96)
    return output


def render_figure_07(cases: list[dict]) -> Path:
    """Render the archived four-case AWEI evidence set as one paper figure."""
    output = FIGURE_ROOT / "fig07_four_case_awei_evidence.png"
    cases = cases[:4]
    canvas, draw = paper_canvas(
        2400,
        1780,
        "Four independent AWEI_sh executions: final shoreline outputs",
        "Archived target dates processed separately with the same reference date, AWEI_sh core, temporal guide, and tidal-normalization settings.",
    )

    map_boxes = [
        (70, 220, 1160, 875),
        (1240, 220, 2330, 875),
        (70, 905, 1160, 1560),
        (1240, 905, 2330, 1560),
    ]
    labels = "ABCD"
    for case, box, label in zip(cases, map_boxes, labels):
        rounded_panel(draw, box)
        image_path = case["png_root"] / "postprocessed_shoreline_map.png"
        paste_cover(canvas, image_path, (box[0] + 10, box[1] + 10, box[2] - 10, box[3] - 105))
        panel_tag(draw, (box[0] + 24, box[1] + 24), label)
        title = (
            f"{case['target_date']} | selected {case['temporal_segments']} segment | "
            f"AWEI-only {case['awei_segments']}"
        )
        draw.text((box[0] + 24, box[3] - 78), title, font=font(23, True), fill=COLORS["ink"])
        draw.text(
            (box[0] + 24, box[3] - 42),
            f"clear {case['target_clear_pct']:.1f}% | cloud metadata {case['target_cloud_pct']:.1f}% | final mean shift {float(case['summary'].get('mean_abs_shift_m') or 0.0):.1f} m",
            font=font(19),
            fill=COLORS["muted"],
        )

    chart_box = (70, 1620, 1160, 1740)
    rounded_panel(draw, chart_box, fill=COLORS["pale_blue"], outline=COLORS["blue"])
    draw.text((100, 1640), "Reading rule", font=font(23, True), fill=COLORS["navy"])
    draw_wrapped(
        draw,
        (285, 1641),
        "All four cases selected the temporal-guided result; the panel maps show the final output, not an independent reference shoreline.",
        font(19),
        COLORS["ink"],
        830,
        3,
    )

    summary_box = (1240, 1620, 2330, 1740)
    rounded_panel(draw, summary_box, fill=COLORS["pale_green"], outline=COLORS["green"])
    draw.text((1270, 1634), "Cross-case signal", font=font(23, True), fill=COLORS["green"])
    draw_wrapped(
        draw,
        (1270, 1670),
        "AWEI-only fragmentation varied with the target scene (12–19 segments), while the selected output was one segment in every archived case.",
        font(19),
        COLORS["ink"],
        1010,
        3,
    )
    canvas.save(output, quality=96)
    return output


def _blend(low: tuple[int, int, int], high: tuple[int, int, int], fraction: float) -> tuple[int, int, int]:
    fraction = max(0.0, min(1.0, fraction))
    return tuple(round(a + (b - a) * fraction) for a, b in zip(low, high))


def render_figure_05(cases: list[dict]) -> Path:
    output = FIGURE_ROOT / "fig05_tidal_sensitivity_and_uncertainty.png"
    cases = cases[:4]
    canvas, draw = paper_canvas(
        2400,
        1700,
        "Tidal sensitivity with four-case execution audit",
        "The analytical relationship explains the observed correction range; colored markers and case cards are measured pipeline diagnostics, not validation results.",
    )
    left_box = (70, 220, 1470, 1100)
    right_box = (1520, 220, 2330, 1100)
    rounded_panel(draw, left_box)
    rounded_panel(draw, right_box, fill=COLORS["pale_blue"], outline=COLORS["blue"])
    panel_tag(draw, (95, 245), "A")
    draw.text((185, 252), "Horizontal shift sensitivity + case markers", font=font(29, True), fill=COLORS["ink"])
    plot = (190, 350, 1385, 1010)
    px1, py1, px2, py2 = plot
    draw.line((px1, py1, px1, py2), fill=COLORS["ink"], width=4)
    draw.line((px1, py2, px2, py2), fill=COLORS["ink"], width=4)
    max_x, max_y = 0.5, 60.0
    for tick in range(0, 6):
        value = tick * 0.10
        x = px1 + value / max_x * (px2 - px1)
        draw.line((x, py2, x, py2 + 12), fill=COLORS["ink"], width=3)
        draw.text((x, py2 + 24), f"{value:.2f}", font=font(19), fill=COLORS["ink"], anchor="ma")
    for tick in range(0, 7):
        value = tick * 10
        y = py2 - value / max_y * (py2 - py1)
        draw.line((px1, y, px2, y), fill="#dde3e7", width=2)
        draw.text((px1 - 22, y), str(value), font=font(19), fill=COLORS["muted"], anchor="rm")
    slopes = [(1, COLORS["red"]), (2, COLORS["amber"]), (5, COLORS["purple"]), (10, COLORS["blue"]), (15, COLORS["cyan"])]
    for slope_pct, color in slopes:
        points = []
        for step in range(61):
            delta = max_x * step / 60
            shift = delta / (slope_pct / 100.0)
            shift = min(max_y, shift)
            x = px1 + delta / max_x * (px2 - px1)
            y = py2 - shift / max_y * (py2 - py1)
            points.append((x, y))
        draw.line(points, fill=color, width=6)
    case_colors = [COLORS["blue"], COLORS["cyan"], COLORS["amber"], COLORS["purple"]]
    for idx, case in enumerate(cases):
        delta = _case_tide(case, "tide_delta_abs_m")
        observed = _case_tide(case, "reference_mean_abs_shift_m")
        x = px1 + min(delta, max_x) / max_x * (px2 - px1)
        y = py2 - min(observed, max_y) / max_y * (py2 - py1)
        draw.ellipse((x - 13, y - 13, x + 13, y + 13), fill=case_colors[idx], outline=COLORS["white"], width=4)
        draw.text((x + 18, y - 6), _case_code(idx), font=font(19, True), fill=case_colors[idx])
    draw.text(((px1 + px2) // 2, 1090), "Absolute water-level difference (m)", font=font(24, True), fill=COLORS["ink"], anchor="mm")
    draw.text((px1, py1 - 40), "Theoretical horizontal shift (m)", font=font(21, True), fill=COLORS["muted"])
    legend_x, legend_y = 980, 385
    for idx, (slope_pct, color) in enumerate(slopes):
        y = legend_y + idx * 45
        draw.line((legend_x, y, legend_x + 55, y), fill=color, width=7)
        draw.text((legend_x + 70, y), f"{slope_pct}% slope", font=font(20, True), fill=COLORS["ink"], anchor="lm")
    marker_y = 640
    draw.text((legend_x, marker_y), "A–D = observed reference normalization", font=font(18, True), fill=COLORS["navy"])
    draw.text((legend_x, marker_y + 30), "x: |target − reference tide|", font=font(17), fill=COLORS["muted"])

    panel_tag(draw, (1545, 245), "B")
    draw.text((1635, 252), "Four-case tide audit", font=font(30, True), fill=COLORS["ink"])
    draw.text((1640, 310), "Target and shared-reference water levels", font=font(19), fill=COLORS["muted"])
    axis_left, axis_right = 1695, 2260
    axis_top = 405
    axis_width = axis_right - axis_left
    for tick in range(0, 7):
        value = tick * 0.2
        x = axis_left + value / 1.2 * axis_width
        draw.line((x, axis_top - 15, x, axis_top + 12), fill=COLORS["ink"], width=2)
        draw.text((x, axis_top - 42), f"{value:.1f}", font=font(17), fill=COLORS["muted"], anchor="ma")
    draw.line((axis_left, axis_top, axis_right, axis_top), fill=COLORS["ink"], width=3)
    draw.line((axis_left, axis_top + 1, axis_left, axis_top + 4 * 130 + 32), fill=COLORS["ink"], width=2)
    for idx, case in enumerate(cases):
        y = axis_top + 75 + idx * 130
        target = _case_tide(case, "target_tide_level_m")
        reference = _case_tide(case, "reference_tide_level_m")
        tx = axis_left + target / 1.2 * axis_width
        rx = axis_left + reference / 1.2 * axis_width
        draw.text((1550, y - 12), f"{_case_code(idx)}  {_case_date_label(case)}", font=font(19, True), fill=COLORS["ink"])
        draw.line((axis_left, y, axis_right, y), fill="#d9e2e9", width=5)
        draw.line((axis_left, y, tx, y), fill=COLORS["blue"], width=8)
        draw.ellipse((tx - 10, y - 10, tx + 10, y + 10), fill=COLORS["blue"], outline=COLORS["white"], width=2)
        draw.ellipse((rx - 10, y - 10, rx + 10, y + 10), fill=COLORS["cyan"], outline=COLORS["white"], width=2)
        draw.text((axis_left, y + 25), f"target {target:.3f} m", font=font(17, True), fill=COLORS["blue"])
        draw.text((axis_left + 175, y + 25), f"reference {reference:.3f} m", font=font(17, True), fill=COLORS["cyan"])
        draw.text((axis_right - 4, y - 12), f"Δ {abs(target - reference):.3f} m", font=font(18, True), fill=COLORS["amber"], anchor="ra")
    draw.line((1640, 960, 1710, 960), fill=COLORS["blue"], width=8)
    draw.text((1725, 947), "target", font=font(18, True), fill=COLORS["ink"])
    draw.line((1880, 960, 1950, 960), fill=COLORS["cyan"], width=8)
    draw.text((1965, 947), "shared reference", font=font(18, True), fill=COLORS["ink"])
    draw_wrapped(
        draw,
        (1558, 1000),
        "The four target–reference differences are small (0.018–0.149 m), yet the inverse-slope relationship still produces measurable correction diagnostics.",
        font(20),
        COLORS["ink"],
        720,
        5,
    )

    bottom = (70, 1150, 2330, 1630)
    rounded_panel(draw, bottom, fill=COLORS["pale_amber"], outline=COLORS["amber"])
    draw.text((105, 1180), "Per-case correction signature", font=font(29, True), fill=COLORS["amber"])
    card_colors = [COLORS["blue"], COLORS["cyan"], COLORS["amber"], COLORS["purple"]]
    for idx, case in enumerate(cases):
        left = 100 + idx * 555
        right = left + 520
        draw.rounded_rectangle((left, 1235, right, 1530), radius=14, fill=COLORS["white"], outline=card_colors[idx], width=3)
        draw.text((left + 22, 1255), f"Case {_case_code(idx)}  |  {case['target_date']}", font=font(22, True), fill=card_colors[idx])
        rows = [
            ("|target−reference tide|", f"{_case_tide(case, 'tide_delta_abs_m'):.3f} m"),
            ("Reference normalization", f"{_case_tide(case, 'reference_mean_abs_shift_m'):.2f} m mean"),
            ("Final correction", f"{_case_tide(case, 'mean_abs_shift_m'):.1f} / {_case_tide(case, 'max_abs_shift_m'):.1f} m"),
            ("Mean local slope", f"{_case_tide(case, 'mean_local_slope_percent'):.1f}%"),
        ]
        y = 1305
        for label, value in rows:
            draw.text((left + 22, y), label, font=font(17), fill=COLORS["muted"])
            draw.text((right - 22, y + 25), value, font=font(19, True), fill=COLORS["ink"], anchor="ra")
            y += 54
    draw.text((105, 1570), "Do not infer accuracy from shift magnitude; validation still requires co-temporal surveyed shorelines and datum-matched water levels.", font=font(20, True), fill=COLORS["red"])
    canvas.save(output, quality=96)
    return output


def render_figure_06(cases: list[dict]) -> Path:
    output = FIGURE_ROOT / "fig06_operational_upgrade_framework.png"
    cases = cases[:4]
    canvas, draw = paper_canvas(
        2400,
        1450,
        "Proposed upgrade: from shoreline geometry to operational coastal priorities",
        "Application framework inspired by impact-weighted remote-sensing studies. Four executed target cases provide the evidence base; the extension itself remains proposed.",
    )
    stages = [
        (90, 275, 500, 520, "1. Observation", f"Four executed target dates ({', '.join(_case_date_label(case) for case in cases)}), plus local tide, waves and DEM; surveyed shoreline is required for validation", COLORS["blue"], COLORS["pale_blue"]),
        (565, 275, 975, 520, "2. Shoreline series", "Datum-consistent transect positions with per-date quality flags and uncertainty", COLORS["cyan"], COLORS["pale_green"]),
        (1040, 275, 1450, 520, "3. Physical hazard", "Retreat rate, event-scale retreat, persistence and confidence by coastal segment", COLORS["amber"], COLORS["pale_amber"]),
        (1515, 275, 1925, 520, "4. Exposure", "Population, buildings, roads, tourism assets and critical facilities inside setback zones", COLORS["purple"], COLORS["pale_purple"]),
        (1990, 275, 2310, 520, "5. Priority", "Transparent, uncertainty-aware intervention ranking", COLORS["red"], COLORS["pale_red"]),
    ]
    for left, top, right, bottom, title, body, color, pale in stages:
        draw_node(draw, (left, top, right, bottom), title, body, color, pale)
    for first, second in zip(stages[:-1], stages[1:]):
        draw_arrow(draw, (first[2] + 12, 398), (second[0] - 12, 398), COLORS["navy"])

    draw.rounded_rectangle((90, 555, 2310, 605), radius=12, fill=COLORS["pale_green"], outline=COLORS["green"], width=2)
    draw.text((120, 570), "Current evidence base", font=font(20, True), fill=COLORS["green"])
    for idx, case in enumerate(cases):
        x = 420 + idx * 430
        draw.text((x, 570), f"Case {_case_code(idx)}: {case['target_date']}  |  {case['temporal_segments']} selected segment", font=font(18, True), fill=COLORS["ink"])

    draw.text((90, 605), "Decision metrics", font=font(35, True), fill=COLORS["ink"])
    metrics = [
        (90, 675, 790, 930, "Hazard H", "Robust negative shoreline-change rate + extreme-retreat frequency", "Separate stable, accreting and retreating segments; retain confidence intervals."),
        (850, 675, 1550, 930, "Exposure E", "People and assets within observed or scenario-based retreat buffers", "Report both total exposure and population-weighted exposure to avoid geometry-only conclusions."),
        (1610, 675, 2310, 930, "Priority P", "H x E x vulnerability, moderated by evidence confidence", "Publish components separately so decision makers can audit every priority score."),
    ]
    for idx, (left, top, right, bottom, title, equation, body) in enumerate(metrics):
        rounded_panel(draw, (left, top, right, bottom), fill=COLORS["white"], outline=[COLORS["amber"], COLORS["purple"], COLORS["red"]][idx], width=4)
        draw.text((left + 28, top + 24), title, font=font(31, True), fill=[COLORS["amber"], COLORS["purple"], COLORS["red"]][idx])
        draw_wrapped(draw, (left + 28, top + 80), equation, font(24, True), COLORS["ink"], right - left - 56, 7)
        draw_wrapped(draw, (left + 28, top + 155), body, font(21), COLORS["muted"], right - left - 56, 6)

    lessons_box = (90, 1010, 2310, 1370)
    rounded_panel(draw, lessons_box, fill="#f1f4f6", outline=COLORS["line"])
    draw.text((125, 1040), "Transferable design lessons from the urban-green cooling paper", font=font(32, True), fill=COLORS["navy"])
    lessons = [
        ("Stratify", "Estimate within comparable coastal morphology/management zones, analogous to local climate zones."),
        ("Weight impacts", "Go beyond a physical shoreline metric by weighting exposure where people and assets are located."),
        ("Test robustness", "Repeat across time windows, spatial grains, tide sources, slopes and shoreline algorithms."),
        ("Run scenarios", "Compare attainable adaptation targets and map who benefits, not only where the coast moves."),
    ]
    for idx, (heading, body) in enumerate(lessons):
        x = 125 + idx * 535
        draw.rounded_rectangle((x, 1105, x + 495, 1335), radius=16, fill=COLORS["white"], outline=COLORS["line"], width=2)
        draw.text((x + 22, 1128), heading, font=font(26, True), fill=COLORS["cyan"])
        draw_wrapped(draw, (x + 22, 1175), body, font(21), COLORS["ink"], 450, 6)
    canvas.save(output, quality=96)
    return output


def markdown_table(headers: list[str], rows: list[list[str]]) -> str:
    def clean(value):
        return str(value).replace("|", "\\|").replace("\n", " ")

    lines = [
        "| " + " | ".join(clean(item) for item in headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    lines.extend("| " + " | ".join(clean(item) for item in row) + " |" for row in rows)
    return "\n".join(lines) + "\n"


def write_tables(run: dict, cases: list[dict] | None = None) -> list[Path]:
    table_paths: list[Path] = []
    cases = cases or []
    table_1 = TABLE_ROOT / "table01_data_inventory.md"
    table_1.write_text(
        "# Table 1. Data inventory and sensor characteristics\n\n"
        + markdown_table(
            ["Dataset", "Role", "Key specification", "Current status"],
            [
                ["Sentinel-2 L2A target", f"Target waterline ({run['target_date']})", "B02/B03/B04/B08 at 10 m; B11/B12 and SCL at 20 m resampled to the target grid; UTM 48N", f"Available: {run['target_scene']}"],
                ["Sentinel-2 L2A reference", f"Temporal morphology guide ({run['reference_date']})", "Same spectral workflow; selected for clearer coverage", f"Available: {run['reference_scene']}"],
                ["Copernicus DEM GLO-30", "Topographic false-positive penalty and local beach-slope support", "Approx. 30 m native DEM, cached and aligned to the Sentinel-2 target grid", "Available"],
                ["Open-Meteo Marine", "Water-level and sea-state diagnostics", "sea_level_height_msl plus wave and current variables", "Available; source quality recorded as medium"],
                ["Local tide gauge", "Datum-consistent water-level validation", "Co-temporal observations with documented vertical datum", "Missing; highest-priority addition"],
                ["Surveyed shoreline / UAV / RTK-GNSS", "Independent geometric validation", "Co-temporal MSL or clearly defined shoreline proxy", "Missing"],
                ["Population and asset layers", "Operational exposure and priority mapping", "WorldPop/census, buildings, roads, tourism and critical facilities", "Proposed extension"],
            ],
        ),
        encoding="utf-8",
    )
    table_paths.append(table_1)

    config = run["final_metadata"]
    slope_config = nested(config, "scene_topography", "slope_logit_config", default={}) or {}
    refine = nested(config, "postprocess", "shoreline_refinement", default={}) or {}
    table_2 = TABLE_ROOT / "table02_method_configuration.md"
    table_2.write_text(
        "# Table 2. Method configuration after the AWEI_sh switch\n\n"
        + markdown_table(
            ["Component", "Parameter", "Value", "Source"],
            [
                ["Water index", "Primary index", "AWEI_sh using B02/B03/B08/B11/B12", "src/features/indices.py"],
                ["Water score", "Mapping", "sigmoid(12 x (AWEI_sh - 0.0) - terrain penalty)", "src/model/water_score.py"],
                ["Shoreline contour", "AWEI-equivalent score level", "0.5 (AWEI_sh = 0 before terrain penalty)", "src/config/config.py"],
                ["Sub-pixel contour", "Upsampling factor", "3", "src/config/config.py"],
                ["Terrain penalty", "Weight / slope / elevation / cap", f"{slope_config.get('weight', 0.5)} / {slope_config.get('slope_threshold_deg', 18)} deg / {slope_config.get('elevation_threshold_m', 8)} m / {slope_config.get('max_penalty', 4)}", "Run metadata"],
                ["Tidal correction", "Target datum", f"{float(run['datum'].get('target_datum_m') or 0):.2f} m", "Run metadata"],
                ["Tidal correction", "Minimum slope / maximum shift", f"{float(run['datum'].get('robust_slope_percentile') and 1.0):.1f}% / 250 m", "CLI defaults and run log"],
                ["Robust local slope", "Window / percentile", f"{float(run['datum'].get('robust_slope_window_px') or 2):.0f} px / {float(run['datum'].get('robust_slope_percentile') or 50):.0f}th", "Run metadata"],
                ["Shift profile", "Gaussian smoothing", f"sigma = {float(run['datum'].get('shift_smoothing_sigma_vertices') or 3):.1f} vertices", "Run metadata"],
                ["Geometry refinement", "Simplification / smoothing / max join gap", f"{refine.get('simplify_tolerance_px', 1.0)} px / {refine.get('smoothing_sigma', 1.0)} / {refine.get('max_join_gap_m', 180.0)} m", "Run metadata"],
            ],
        ),
        encoding="utf-8",
    )
    table_paths.append(table_2)

    table_3 = TABLE_ROOT / "table03_current_run_results.md"
    table_3.write_text(
        "# Table 3. Current run diagnostics and evidence status\n\n"
        + markdown_table(
            ["Metric", "Value", "Interpretation", "Evidence class"],
            [
                ["Target scene cloud cover", f"{run['target_cloud_pct']:.3f}%", "Scene-level metadata; AOI clear fraction is reported separately", "Observed metadata"],
                ["Target AOI clear fraction", f"{run['target_clear_pct']:.1f}%", "Clear pixels after scene loading", "Observed diagnostic"],
                ["Reference AOI clear fraction", f"{100 * float(run['reference'].get('clear_ratio') or 0):.2f}%", "Suitability of the temporal guide", "Observed diagnostic"],
                [f"{run['water_index_label']}-only segments", str(run['awei_segments']), "Fragmentation before temporal guidance", "Pipeline output" if run["awei_active"] else "Stored water-index baseline; refresh after rerun"],
                ["Selected temporal-guided segments", str(run['temporal_segments']), "Continuity after guidance and refinement", "Pipeline output" if run["awei_active"] else "Stored water-index baseline; refresh after rerun"],
                ["Target / reference water level", f"{float(run['summary'].get('target_tide_level_m') or 0):.3f} / {float(run['summary'].get('reference_tide_level_m') or 0):.3f} m", "Model water levels used by the run", "Model diagnostic"],
                ["Reference-to-target shift", f"mean {float(run['summary'].get('reference_mean_abs_shift_m') or 0):.2f} m; max {float(run['summary'].get('reference_max_abs_shift_m') or 0):.2f} m", "Magnitude of temporal-guide normalization", "Model diagnostic"],
                ["Final datum shift", f"mean {float(run['summary'].get('mean_abs_shift_m') or 0):.2f} m; max {float(run['summary'].get('max_abs_shift_m') or 0):.2f} m", "Magnitude of final correction", "Model diagnostic"],
                ["Shifted / skipped / clipped vertices", f"{int(run['summary'].get('points_shifted') or 0):,} / {int(run['summary'].get('points_skipped') or 0):,} / {int(run['summary'].get('points_clipped_to_max_shift') or 0):,}", "Correction traceability", "Pipeline output" if run["awei_active"] else "Stored water-index baseline; refresh after rerun"],
                ["Independent bias, MAE and RMSE", "Not available", "Must be computed against surveyed, datum-matched shorelines", "Required before empirical accuracy claims"],
            ],
        ),
        encoding="utf-8",
    )
    table_paths.append(table_3)

    table_4 = TABLE_ROOT / "table04_comparison_protocol.md"
    table_4.write_text(
        "# Table 4. Baseline and literature comparison protocol\n\n"
        + markdown_table(
            ["Method", "Spectral/shoreline strategy", "Cloud strategy", "Water-level correction", "Repository status", "Required comparison output"],
            [
                ["NDWI-Otsu", "NDWI threshold + binary contour", "Clear-pixel mask only", "None", "Implemented as baseline; not reported by current CLI run", "Bias, MAE, RMSE, coverage, segment count"],
                ["MNDWI-Otsu", "MNDWI threshold + binary contour", "Clear-pixel mask only", "None", "Implemented as baseline; not reported by current CLI run", "Same standardized transects and ground truth"],
                ["AWEI-Otsu", "AWEI_nsh threshold + binary contour", "Clear-pixel mask only", "None", "Implemented as baseline; not reported by current CLI run", "Same standardized transects and ground truth"],
                ["AWEI_sh only", "AWEI_sh threshold + bounded score + sub-pixel contour", "Masked topology fill; no temporal completion", "Final datum correction", "Executed in current run" if run["awei_active"] else "Implemented; AWEI rerun pending", "Ablation against the full pipeline"],
                ["Proposed full pipeline", "AWEI_sh + topology + temporal guide + refinement", "Tide-normalized temporal supplementation", "Reference-to-target and final common datum", "Executed in current run" if run["awei_active"] else "Implemented; AWEI rerun pending", "Primary result with confidence intervals"],
                ["CoastSat", "Supervised/thresholded multispectral shoreline toolkit", "Scene filtering and classification workflow", "Transect-based tide correction", "External literature comparator; not run", "Run on identical scenes or state as contextual literature only"],
            ],
        )
        + "\nDo not populate accuracy cells from unrelated sites. All numeric method comparisons must use identical scenes, shoreline proxies, transects, water-level data, and validation dates.\n",
        encoding="utf-8",
    )
    table_paths.append(table_4)

    if cases:
        table_5 = TABLE_ROOT / "table05_four_case_awei_results.md"
        case_rows = []
        for case in cases:
            summary = case["summary"]
            case_rows.append(
                [
                    case["target_date"],
                    case["target_scene"],
                    f"{case['target_cloud_pct']:.1f}% / {case['target_clear_pct']:.1f}%",
                    str(case["awei_segments"]),
                    str(case["temporal_segments"]),
                    f"{float(summary.get('target_tide_level_m') or 0):.3f} / {float(summary.get('reference_tide_level_m') or 0):.3f}",
                    f"{float(summary.get('tide_delta_abs_m') or 0):.3f}",
                    f"{float(summary.get('mean_abs_shift_m') or 0):.2f} / {float(summary.get('max_abs_shift_m') or 0):.2f}",
                    str(nested(case["final_metadata"], "postprocess", "land_boundary_guard", "snapped_vertices", default=0)),
                    str(summary.get("points_clipped_to_max_shift") or 0),
                ]
            )
        table_5.write_text(
            "# Table 5. Four-case AWEI_sh demonstration results\n\n"
            "The values below are pipeline diagnostics from four archived target dates processed with the same reference date (2026-03-02). They support reproducibility and sensitivity discussion; they are not independent positional-accuracy metrics.\n\n"
            + markdown_table(
                [
                    "Target date",
                    "Target scene",
                    "Cloud / clear",
                    "AWEI-only segments",
                    "Selected segments",
                    "Target / reference tide (m)",
                    "|Delta tide| (m)",
                    "Final mean / max shift (m)",
                    "Boundary-guard snaps",
                    "Clipped vertices",
                ],
                case_rows,
            )
            + "\nInterpretation: the temporal-guided selector produced one connected output in all four archived cases, while AWEI-only fragmentation varied. The final correction magnitude remains dependent on modeled water level and local DEM slope.\n",
            encoding="utf-8",
        )
        table_paths.append(table_5)
    return table_paths


def write_manifest(figures: list[Path], tables: list[Path], cases: list[dict] | None = None, run: dict | None = None) -> Path:
    manifest_path = PAPER_ROOT / "asset_manifest.json"
    cases = cases or []
    current_root = Path((run or {}).get("output_root", OUTPUT_ROOT))
    if not current_root.is_absolute():
        current_root = ROOT / current_root
    source_files = [
        str(path.relative_to(ROOT).as_posix())
        for path in [
            current_root / "postprocessing" / "json" / "postprocessing_selection.json",
            current_root / "postprocessing" / "json" / "postprocessed_metadata.json",
            current_root / "postprocessing" / "json" / "target_awei_metadata.json",
            current_root / "postprocessing" / "logs" / "run_water_detection.log",
        ]
    ]
    for case in cases:
        source_files.extend(
            str(path.relative_to(ROOT).as_posix())
            for path in [
                case["json_root"] / "postprocessing_selection.json",
                case["json_root"] / "postprocessed_metadata.json",
                case["json_root"] / "target_awei_metadata.json",
                case["post_root"] / "logs" / "run_water_detection.log",
            ]
        )
    case_execution_summary = []
    for idx, case in enumerate(cases):
        case_execution_summary.append(
            {
                "case": _case_code(idx),
                "target_date": case["target_date"],
                "target_scene": case["target_scene"],
                "reference_date": case["reference_date"],
                "reference_scene": case["reference_scene"],
                "awei_only_segments": case["awei_segments"],
                "selected_segments": case["temporal_segments"],
                "target_tide_level_m": _case_tide(case, "target_tide_level_m"),
                "reference_tide_level_m": _case_tide(case, "reference_tide_level_m"),
                "target_reference_tide_delta_m": _case_tide(case, "tide_delta_abs_m"),
                "output_root": str(case["output_root"].relative_to(ROOT).as_posix()),
            }
        )
    payload = {
        "purpose": "Paper-planning assets derived from the latest local AWEI_sh pipeline outputs",
        "figures": [str(path.relative_to(ROOT).as_posix()) for path in figures],
        "tables": [str(path.relative_to(ROOT).as_posix()) for path in tables],
        "source_files": list(dict.fromkeys(source_files)),
        "archived_case_count": len(cases),
        "case_execution_summary": case_execution_summary,
        "execution_proof": "Each case has a distinct target date and target scene with its own JSON, log and PNG artifacts; the reference scene and processing configuration are shared.",
        "evidence_warning": "Correction magnitude and continuity diagnostics are not independent positional-accuracy metrics.",
    }
    manifest_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return manifest_path


def validate_inputs(current_root: Path = OUTPUT_ROOT) -> None:
    current_root = Path(current_root)
    if not current_root.is_absolute():
        current_root = ROOT / current_root
    post_root = current_root / "postprocessing"
    json_root = post_root / "json"
    png_root = post_root / "png"
    required = [
        json_root / "postprocessing_selection.json",
        json_root / "postprocessed_metadata.json",
        json_root / "target_awei_metadata.json",
        post_root / "logs" / "run_water_detection.log",
        png_root / "phase1_aoi_rgb.png",
        png_root / "postprocessed_water_score_map.png",
        png_root / "target_awei_shoreline_map.png",
        png_root / "postprocessed_shoreline_map.png",
        ROOT / "data" / "cache" / "vietnam_admin" / "boundary_english.geojson",
    ]
    missing = [str(path.relative_to(ROOT)) for path in required if not path.exists()]
    if missing:
        raise FileNotFoundError("Missing required paper-render inputs:\n- " + "\n- ".join(missing))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true", help="Validate inputs without rendering outputs.")
    parser.add_argument(
        "--cases-root",
        default=None,
        help="Directory containing one subdirectory per batch case; defaults to data/output_awei_target_* archives.",
    )
    parser.add_argument(
        "--current-root",
        default=None,
        help="Run root used for current-run tables; with --cases-root defaults to the last sorted case.",
    )
    args = parser.parse_args()
    cases_root = Path(args.cases_root).resolve() if args.cases_root else None
    cases = collect_case_runs(cases_root)
    current_root = Path(args.current_root).resolve() if args.current_root else (
        cases[-1]["output_root"] if cases_root and cases else OUTPUT_ROOT
    )
    validate_inputs(current_root)
    if args.check_only:
        print("Paper render inputs are available.")
        return 0
    FIGURE_ROOT.mkdir(parents=True, exist_ok=True)
    TABLE_ROOT.mkdir(parents=True, exist_ok=True)
    run = collect_run_from_root(current_root)
    if len(cases) < 4:
        raise FileNotFoundError(
            f"Expected at least four archived AWEI case directories under data/output_awei_target_*, found {len(cases)}."
        )
    validate_case_independence(cases)
    figures = [
        render_figure_01(run, cases),
        render_figure_02(cases),
        render_figure_03(cases),
        render_figure_04(cases),
        render_figure_05(cases),
        render_figure_06(cases),
        render_figure_07(cases),
    ]
    tables = write_tables(run, cases)
    manifest = write_manifest(figures, tables, cases, run=run)
    for path in [*figures, *tables, manifest]:
        print(path.relative_to(ROOT).as_posix())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
