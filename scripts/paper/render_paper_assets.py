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


def collect_current_run() -> dict:
    selection = load_json(JSON_ROOT / "postprocessing_selection.json")
    final_metadata = load_json(JSON_ROOT / "postprocessed_metadata.json")
    target_metadata = load_json(JSON_ROOT / "target_water_probability_metadata.json")
    summary = selection.get("tidal_summary") or {}
    reference = nested(final_metadata, "postprocess", "temporal_reference_guide", "reference", default={}) or {}
    datum = nested(final_metadata, "postprocess", "tidal_datum_correction", default={}) or {}
    reference_norm = nested(final_metadata, "postprocess", "temporal_reference_guide", "reference_tide_normalization", default={}) or {}
    log_text = (POST_ROOT / "logs" / "run_water_detection.log").read_text(encoding="utf-8", errors="replace")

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
        "probability_segments": nested(candidate_methods, "water_probability", "shoreline_count", default=0),
        "temporal_segments": nested(candidate_methods, "water_probability_temporal", "shoreline_count", default=0),
    }


def render_figure_01(run: dict) -> Path:
    output = FIGURE_ROOT / "fig01_study_area_and_data.png"
    canvas, draw = paper_canvas(
        2400,
        1400,
        "Study area and remote-sensing inputs",
        "Da Nang, central Viet Nam | Sentinel-2 target scene and national locator",
    )
    main_box = (70, 210, 1690, 1320)
    locator_box = (1740, 210, 2330, 880)
    info_box = (1740, 920, 2330, 1320)
    rounded_panel(draw, main_box)
    paste_cover(canvas, PNG_ROOT / "phase1_aoi_rgb.png", (82, 222, 1678, 1308))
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

    rounded_panel(draw, info_box)
    draw.text((1770, 945), "Current demonstration", font=font(29, True), fill=COLORS["navy"])
    rows = [
        ("Target", f"{run['target_date']} | {run['target_scene']}"),
        ("Reference", f"{run['reference_date']} | {run['reference_scene']}"),
        ("Target cloud", f"{run['target_cloud_pct']:.1f}% scene metadata"),
        ("Grid", "10 m UTM 48N target grid"),
        ("Topography", "Copernicus DEM GLO-30"),
        ("Water level", "Open-Meteo Marine (screening quality)"),
    ]
    y = 1004
    for label, value in rows:
        draw.text((1772, y), label, font=font(20, True), fill=COLORS["muted"])
        y = draw_wrapped(draw, (1918, y), value, font(20), COLORS["ink"], 370, 3) + 12
    canvas.save(output, quality=96)
    return output


def render_figure_02() -> Path:
    output = FIGURE_ROOT / "fig02_processing_workflow.png"
    canvas, draw = paper_canvas(
        2400,
        1460,
        "Cloud-robust, tide-normalized shoreline workflow",
        "Implemented processing path in the current repository; the red callout identifies the required evaluation branch.",
    )
    node_w, node_h = 360, 190
    x_positions = [90, 500, 910, 1320, 1730]
    top_y, ref_y = 245, 545
    top_nodes = [
        ("Target Sentinel-2", "B02, B03, B04, B08, B11 and SCL from STAC COG assets"),
        ("Preprocessing", "AOI crop, common grid, reflectance handling, SCL/cloud and nodata masks"),
        ("Spectral evidence", "NDWI and MNDWI; MNDWI is the primary probability core"),
        ("Water probability", "Continuous logit field with NIR, SWIR and high-terrain penalties"),
        ("Observed waterline", "Topology-constrained p(water) = 0.5 contour and geometric refinement"),
    ]
    ref_nodes = [
        ("Reference Sentinel-2", "A clearer acquisition supplies morphology only where target evidence is missing"),
        ("Reference extraction", "Same preprocessing, probability field and shoreline extraction"),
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
        (1850, 900, 2330, 1105, "Traceable outputs", "PNG, JSON diagnostics, shoreline geometry and dashboard", COLORS["green"], COLORS["pale_green"]),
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


def render_figure_03() -> Path:
    output = FIGURE_ROOT / "fig03_representative_outputs.png"
    canvas, draw = paper_canvas(
        2400,
        1510,
        "Representative outputs from the Da Nang demonstration",
        "Panels show existing repository artifacts; the display is diagnostic and is not a substitute for independent shoreline validation.",
    )
    panels = [
        ("A", PNG_ROOT / "phase1_aoi_rgb.png", "Target Sentinel-2 RGB composite"),
        ("B", PNG_ROOT / "postprocessed_probability_map.png", "Temporal-guided water-probability field"),
        ("C", PNG_ROOT / "target_water_probability_shoreline_map.png", "Probability-only shoreline candidate"),
        ("D", PNG_ROOT / "postprocessed_shoreline_map.png", "Selected temporal-guided shoreline"),
    ]
    boxes = [
        (70, 220, 1180, 815),
        (1220, 220, 2330, 815),
        (70, 855, 1180, 1450),
        (1220, 855, 2330, 1450),
    ]
    for (label, path, caption), box in zip(panels, boxes):
        rounded_panel(draw, box)
        paste_cover(canvas, path, (box[0] + 10, box[1] + 10, box[2] - 10, box[3] - 70))
        panel_tag(draw, (box[0] + 25, box[1] + 25), label)
        draw.text((box[0] + 25, box[3] - 55), caption, font=font(26, True), fill=COLORS["ink"])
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


def render_figure_04(run: dict) -> Path:
    output = FIGURE_ROOT / "fig04_method_and_tide_comparison.png"
    canvas, draw = paper_canvas(
        2400,
        1510,
        "Method and tidal-normalization diagnostics",
        "The temporal guide reduces fragmentation in this demonstration; displacement values quantify correction magnitude, not positional accuracy.",
    )
    top_boxes = [(70, 220, 1160, 840), (1240, 220, 2330, 840)]
    sources = [
        ("A", PNG_ROOT / "target_water_probability_shoreline_map.png", f"Probability-only candidate | {run['probability_segments']} segments"),
        ("B", PNG_ROOT / "postprocessed_shoreline_map.png", f"Temporal-guided selection | {run['temporal_segments']} segment"),
    ]
    for (label, path, caption), box in zip(sources, top_boxes):
        rounded_panel(draw, box)
        paste_cover(canvas, path, (box[0] + 10, box[1] + 10, box[2] - 10, box[3] - 72))
        panel_tag(draw, (box[0] + 24, box[1] + 24), label)
        draw.text((box[0] + 24, box[3] - 55), caption, font=font(25, True), fill=COLORS["ink"])

    chart_left = (70, 900, 890, 1440)
    rounded_panel(draw, chart_left)
    _draw_bar_chart(
        draw,
        (100, 930, 860, 1420),
        ["Probability only", "Temporal guided"],
        [float(run["probability_segments"]), float(run["temporal_segments"])],
        [COLORS["amber"], COLORS["cyan"]],
        "Shoreline fragmentation",
        "Segments",
        maximum=max(15.0, float(run["probability_segments"]) + 1),
    )
    chart_right = (940, 900, 1650, 1440)
    rounded_panel(draw, chart_right)
    mean_final = float(run["summary"].get("mean_abs_shift_m") or 0.0)
    max_final = float(run["summary"].get("max_abs_shift_m") or 0.0)
    mean_ref = float(run["summary"].get("reference_mean_abs_shift_m") or 0.0)
    _draw_bar_chart(
        draw,
        (970, 930, 1620, 1420),
        ["Final mean", "Final maximum", "Reference mean"],
        [mean_final, max_final, mean_ref],
        [COLORS["blue"], COLORS["navy"], "#69a8cb"],
        "Horizontal correction magnitude",
        "Meters",
        maximum=max(110.0, max_final * 1.08),
    )
    card = (1700, 900, 2330, 1440)
    rounded_panel(draw, card, fill=COLORS["pale_blue"], outline=COLORS["blue"])
    draw.text((1735, 935), "Run-level traceability", font=font(31, True), fill=COLORS["navy"])
    rows = [
        ("Target tide", f"{float(run['summary'].get('target_tide_level_m') or 0):.3f} m"),
        ("Reference tide", f"{float(run['summary'].get('reference_tide_level_m') or 0):.3f} m"),
        ("Tide difference", f"{float(run['summary'].get('tide_delta_abs_m') or 0):.3f} m"),
        ("Source", str(run["summary"].get("target_tide_source") or "unknown")),
        ("Source quality", str(run["summary"].get("target_tide_source_quality") or "unknown")),
        ("Shifted vertices", f"{int(run['summary'].get('points_shifted') or 0):,}"),
        ("Clipped vertices", f"{int(run['summary'].get('points_clipped_to_max_shift') or 0):,}"),
    ]
    y = 1005
    for label, value in rows:
        draw.text((1738, y), label, font=font(22), fill=COLORS["muted"])
        draw.text((2060, y), value, font=font(22, True), fill=COLORS["ink"])
        y += 55
    draw_wrapped(
        draw,
        (1738, 1390),
        "Independent MAE/RMSE: not available in this run.",
        font(20, True),
        COLORS["red"],
        540,
        4,
    )
    canvas.save(output, quality=96)
    return output


def _blend(low: tuple[int, int, int], high: tuple[int, int, int], fraction: float) -> tuple[int, int, int]:
    fraction = max(0.0, min(1.0, fraction))
    return tuple(round(a + (b - a) * fraction) for a, b in zip(low, high))


def render_figure_05(run: dict) -> Path:
    output = FIGURE_ROOT / "fig05_tidal_sensitivity_and_uncertainty.png"
    canvas, draw = paper_canvas(
        2400,
        1480,
        "Tidal correction sensitivity and uncertainty priorities",
        "Analytical sensitivity under x = delta water level / beach slope. Values are model implications, not validation results.",
    )
    left_box = (70, 220, 1470, 1135)
    right_box = (1520, 220, 2330, 1135)
    rounded_panel(draw, left_box)
    rounded_panel(draw, right_box)
    panel_tag(draw, (95, 245), "A")
    draw.text((185, 252), "Horizontal shift sensitivity", font=font(31, True), fill=COLORS["ink"])
    plot = (190, 350, 1385, 1010)
    px1, py1, px2, py2 = plot
    draw.line((px1, py1, px1, py2), fill=COLORS["ink"], width=4)
    draw.line((px1, py2, px2, py2), fill=COLORS["ink"], width=4)
    max_x, max_y = 1.5, 160.0
    for tick in range(0, 7):
        value = tick * 0.25
        x = px1 + value / max_x * (px2 - px1)
        draw.line((x, py2, x, py2 + 12), fill=COLORS["ink"], width=3)
        draw.text((x, py2 + 24), f"{value:.2f}", font=font(19), fill=COLORS["ink"], anchor="ma")
    for tick in range(0, 9):
        value = tick * 20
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
    draw.text(((px1 + px2) // 2, 1090), "Absolute water-level difference (m)", font=font(24, True), fill=COLORS["ink"], anchor="mm")
    draw.text((px1, py1 - 40), "Theoretical horizontal shift (m)", font=font(21, True), fill=COLORS["muted"])
    legend_x, legend_y = 1020, 380
    for idx, (slope_pct, color) in enumerate(slopes):
        y = legend_y + idx * 45
        draw.line((legend_x, y, legend_x + 55, y), fill=color, width=7)
        draw.text((legend_x + 70, y), f"{slope_pct}% slope", font=font(20, True), fill=COLORS["ink"], anchor="lm")

    panel_tag(draw, (1545, 245), "B")
    draw.text((1635, 252), "Water-level error translated to position", font=font(28, True), fill=COLORS["ink"])
    error_levels = [0.05, 0.10, 0.20, 0.30, 0.50]
    slope_rows = [1, 2, 5, 10, 15]
    grid_left, grid_top = 1650, 390
    cell_w, cell_h = 118, 90
    draw.text((grid_left - 28, grid_top - 50), "Slope", font=font(20, True), fill=COLORS["muted"], anchor="ra")
    for col, error in enumerate(error_levels):
        x = grid_left + col * cell_w
        draw.text((x + cell_w / 2, grid_top - 50), f"{error:.2f} m", font=font(20, True), fill=COLORS["ink"], anchor="ma")
    for row, slope_pct in enumerate(slope_rows):
        y = grid_top + row * cell_h
        draw.text((grid_left - 28, y + cell_h / 2), f"{slope_pct}%", font=font(21, True), fill=COLORS["ink"], anchor="rm")
        for col, error in enumerate(error_levels):
            position_error = error / (slope_pct / 100.0)
            fraction = min(position_error / 50.0, 1.0)
            fill = _blend((231, 244, 236), (196, 69, 54), fraction)
            box = (grid_left + col * cell_w, y, grid_left + (col + 1) * cell_w - 5, y + cell_h - 5)
            draw.rounded_rectangle(box, radius=9, fill=fill, outline=COLORS["white"], width=2)
            draw.text(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), f"{position_error:.1f}", font=font(22, True), fill=COLORS["ink"], anchor="mm")
    draw.text((grid_left + 2.5 * cell_w, grid_top + 5 * cell_h + 24), "Position uncertainty (m)", font=font(22, True), fill=COLORS["muted"], anchor="ma")
    draw_wrapped(
        draw,
        (1558, 930),
        "Implication: local tide-gauge observations and reliable foreshore slopes matter most on low-gradient beaches. Wave setup and datum consistency must be evaluated before interpreting absolute change.",
        font(22),
        COLORS["ink"],
        720,
        7,
    )

    bottom = (70, 1185, 2330, 1415)
    rounded_panel(draw, bottom, fill=COLORS["pale_amber"], outline=COLORS["amber"])
    draw.text((105, 1215), "Current run diagnostics", font=font(29, True), fill=COLORS["amber"])
    values = [
        f"Target-to-datum delta: {float(run['datum'].get('tide_delta_m') or 0):.3f} m",
        f"Mean per-vertex shift: {float(run['datum'].get('mean_abs_shift_m') or 0):.1f} m",
        f"Maximum per-vertex shift: {float(run['datum'].get('max_abs_shift_m') or 0):.1f} m",
        f"Mean local slope diagnostic: {float(run['datum'].get('mean_local_slope_percent') or 0):.1f}%",
    ]
    for idx, value in enumerate(values):
        x = 105 + idx * 550
        draw_wrapped(draw, (x, 1272), value, font(22, True), COLORS["ink"], 500, 5)
    draw.text((105, 1372), "Do not infer accuracy from shift magnitude; validation requires co-temporal surveyed shorelines and datum-matched water levels.", font=font(21, True), fill=COLORS["red"])
    canvas.save(output, quality=96)
    return output


def render_figure_06() -> Path:
    output = FIGURE_ROOT / "fig06_operational_upgrade_framework.png"
    canvas, draw = paper_canvas(
        2400,
        1450,
        "Proposed upgrade: from shoreline geometry to operational coastal priorities",
        "Application framework inspired by impact-weighted remote-sensing studies. This extension is proposed and is not implemented in the current repository.",
    )
    stages = [
        (90, 275, 500, 520, "1. Observation", "Multi-date Sentinel-2/Landsat, local tide, waves, DEM and surveyed shoreline", COLORS["blue"], COLORS["pale_blue"]),
        (565, 275, 975, 520, "2. Shoreline series", "Datum-consistent transect positions with per-date quality flags and uncertainty", COLORS["cyan"], COLORS["pale_green"]),
        (1040, 275, 1450, 520, "3. Physical hazard", "Retreat rate, event-scale retreat, persistence and confidence by coastal segment", COLORS["amber"], COLORS["pale_amber"]),
        (1515, 275, 1925, 520, "4. Exposure", "Population, buildings, roads, tourism assets and critical facilities inside setback zones", COLORS["purple"], COLORS["pale_purple"]),
        (1990, 275, 2310, 520, "5. Priority", "Transparent, uncertainty-aware intervention ranking", COLORS["red"], COLORS["pale_red"]),
    ]
    for left, top, right, bottom, title, body, color, pale in stages:
        draw_node(draw, (left, top, right, bottom), title, body, color, pale)
    for first, second in zip(stages[:-1], stages[1:]):
        draw_arrow(draw, (first[2] + 12, 398), (second[0] - 12, 398), COLORS["navy"])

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


def write_tables(run: dict) -> list[Path]:
    table_paths: list[Path] = []
    table_1 = TABLE_ROOT / "table01_data_inventory.md"
    table_1.write_text(
        "# Table 1. Data inventory and sensor characteristics\n\n"
        + markdown_table(
            ["Dataset", "Role", "Key specification", "Current status"],
            [
                ["Sentinel-2 L2A target", f"Target waterline ({run['target_date']})", "B02/B03/B04/B08 at 10 m; B11 and SCL at 20 m resampled to the target grid; UTM 48N", f"Available: {run['target_scene']}"],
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
        "# Table 2. Method configuration used in the current demonstration\n\n"
        + markdown_table(
            ["Component", "Parameter", "Value", "Source"],
            [
                ["Water probability", "Primary index", "MNDWI", "src/model/probability.py"],
                ["Water probability", "Logit", "12 x MNDWI - 0.5 - 1.5 x NIR - 1.0 x SWIR - terrain penalty", "src/model/probability.py"],
                ["Shoreline contour", "Probability level", "0.5", "src/config/config.py"],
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
                ["Probability-only segments", str(run['probability_segments']), "Fragmentation before temporal guidance", "Pipeline output"],
                ["Selected temporal-guided segments", str(run['temporal_segments']), "Continuity after guidance and refinement", "Pipeline output"],
                ["Target / reference water level", f"{float(run['summary'].get('target_tide_level_m') or 0):.3f} / {float(run['summary'].get('reference_tide_level_m') or 0):.3f} m", "Model water levels used by the run", "Model diagnostic"],
                ["Reference-to-target shift", f"mean {float(run['summary'].get('reference_mean_abs_shift_m') or 0):.2f} m; max {float(run['summary'].get('reference_max_abs_shift_m') or 0):.2f} m", "Magnitude of temporal-guide normalization", "Model diagnostic"],
                ["Final datum shift", f"mean {float(run['summary'].get('mean_abs_shift_m') or 0):.2f} m; max {float(run['summary'].get('max_abs_shift_m') or 0):.2f} m", "Magnitude of final correction", "Model diagnostic"],
                ["Shifted / skipped / clipped vertices", f"{int(run['summary'].get('points_shifted') or 0):,} / {int(run['summary'].get('points_skipped') or 0):,} / {int(run['summary'].get('points_clipped_to_max_shift') or 0):,}", "Correction traceability", "Pipeline output"],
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
                ["Probability only", "Continuous MNDWI-led probability + sub-pixel contour", "Masked topology fill; no temporal completion", "Final datum correction", "Executed in current run", "Ablation against the full pipeline"],
                ["Proposed full pipeline", "Probability + topology + temporal guide + refinement", "Tide-normalized temporal supplementation", "Reference-to-target and final common datum", "Executed in current run", "Primary result with confidence intervals"],
                ["CoastSat", "Supervised/thresholded multispectral shoreline toolkit", "Scene filtering and classification workflow", "Transect-based tide correction", "External literature comparator; not run", "Run on identical scenes or state as contextual literature only"],
            ],
        )
        + "\nDo not populate accuracy cells from unrelated sites. All numeric method comparisons must use identical scenes, shoreline proxies, transects, water-level data, and validation dates.\n",
        encoding="utf-8",
    )
    table_paths.append(table_4)
    return table_paths


def write_manifest(figures: list[Path], tables: list[Path]) -> Path:
    manifest_path = PAPER_ROOT / "asset_manifest.json"
    payload = {
        "purpose": "Paper-planning assets derived from the latest local pipeline outputs",
        "figures": [str(path.relative_to(ROOT).as_posix()) for path in figures],
        "tables": [str(path.relative_to(ROOT).as_posix()) for path in tables],
        "source_files": [
            "data/output/postprocessing/json/postprocessing_selection.json",
            "data/output/postprocessing/json/postprocessed_metadata.json",
            "data/output/postprocessing/json/target_water_probability_metadata.json",
            "data/output/postprocessing/logs/run_water_detection.log",
        ],
        "evidence_warning": "Correction magnitude and continuity diagnostics are not independent positional-accuracy metrics.",
    }
    manifest_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return manifest_path


def validate_inputs() -> None:
    required = [
        JSON_ROOT / "postprocessing_selection.json",
        JSON_ROOT / "postprocessed_metadata.json",
        JSON_ROOT / "target_water_probability_metadata.json",
        POST_ROOT / "logs" / "run_water_detection.log",
        PNG_ROOT / "phase1_aoi_rgb.png",
        PNG_ROOT / "postprocessed_probability_map.png",
        PNG_ROOT / "target_water_probability_shoreline_map.png",
        PNG_ROOT / "postprocessed_shoreline_map.png",
        ROOT / "data" / "cache" / "vietnam_admin" / "boundary_english.geojson",
    ]
    missing = [str(path.relative_to(ROOT)) for path in required if not path.exists()]
    if missing:
        raise FileNotFoundError("Missing required paper-render inputs:\n- " + "\n- ".join(missing))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true", help="Validate inputs without rendering outputs.")
    args = parser.parse_args()
    validate_inputs()
    if args.check_only:
        print("Paper render inputs are available.")
        return 0
    FIGURE_ROOT.mkdir(parents=True, exist_ok=True)
    TABLE_ROOT.mkdir(parents=True, exist_ok=True)
    run = collect_current_run()
    figures = [
        render_figure_01(run),
        render_figure_02(),
        render_figure_03(),
        render_figure_04(run),
        render_figure_05(run),
        render_figure_06(),
    ]
    tables = write_tables(run)
    manifest = write_manifest(figures, tables)
    for path in [*figures, *tables, manifest]:
        print(path.relative_to(ROOT).as_posix())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
