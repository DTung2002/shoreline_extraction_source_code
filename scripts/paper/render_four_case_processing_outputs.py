"""Render the four-case processing-output figure from archived batch data.

Run from the repository root with::

    py scripts/paper/render_four_case_processing_outputs.py

The renderer uses only the existing PNG/JSON/log artifacts under
``data/output_batch/case_[A-D]``.  It does not rerun the shoreline pipeline.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = ROOT / "docs" / "paper" / "figures" / "four_case_processing_outputs.png"
CASE_NAMES = ("case_A", "case_B", "case_C", "case_D")

COLORS = {
    "navy": "#0e274e",
    "blue": "#0f5a97",
    "border": "#a9c8e5",
    "orange": "#d96d00",
    "green": "#087a55",
    "ink": "#122546",
    "paper": "#ffffff",
}


def _font_path(bold: bool = False) -> Path:
    candidates = [
        Path("C:/Windows/Fonts/timesbd.ttf" if bold else "C:/Windows/Fonts/times.ttf"),
        Path("C:/Windows/Fonts/georgiab.ttf" if bold else "C:/Windows/Fonts/georgia.ttf"),
        Path(
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"
            if bold
            else "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"
        ),
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise FileNotFoundError("No supported serif font was found.")


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(_font_path(bold)), size=size)


def _load_case(case_name: str) -> dict:
    root = ROOT / "data" / "output_batch" / case_name / "postprocessing"
    json_root = root / "json"
    png_root = root / "png"
    log_path = root / "logs" / "run_water_detection.log"

    required = [
        json_root / "postprocessing_selection.json",
        png_root / "target_awei_shoreline_map.png",
        png_root / "postprocessed_shoreline_map.png",
        log_path,
    ]
    missing = [str(path.relative_to(ROOT)) for path in required if not path.exists()]
    if missing:
        raise FileNotFoundError("Missing four-case figure inputs:\n- " + "\n- ".join(missing))

    selection = json.loads((json_root / "postprocessing_selection.json").read_text(encoding="utf-8"))
    log_text = log_path.read_text(encoding="utf-8", errors="replace")

    def match(pattern: str, cast=str):
        result = re.findall(pattern, log_text)
        if not result:
            raise ValueError(f"Could not read {pattern!r} from {log_path.relative_to(ROOT)}")
        return cast(result[-1])

    candidate_methods = selection.get("candidate_methods") or {}
    tidal_summary = selection.get("tidal_summary") or {}
    selected_method = selection.get("selected_method")
    if selected_method != "awei_temporal":
        raise ValueError(f"{case_name} is not temporal-guided: selected_method={selected_method!r}")

    return {
        "case_name": case_name,
        "target_date": match(r"Target date: (\d{4}-\d{2}-\d{2})"),
        "clear_pct": match(r"Scene loaded: .*?clear=([0-9.]+)%", float),
        "awei_segments": int((candidate_methods.get("awei") or {}).get("shoreline_count", 0)),
        "temporal_segments": int((candidate_methods.get("awei_temporal") or {}).get("shoreline_count", 0)),
        "tide_delta_m": float(tidal_summary.get("tide_delta_abs_m", 0.0)),
        "candidate_path": png_root / "target_awei_shoreline_map.png",
        "final_path": png_root / "postprocessed_shoreline_map.png",
    }


def _fit_map(source_path: Path, size: tuple[int, int]) -> Image.Image:
    source = Image.open(source_path).convert("RGB")
    return ImageOps.fit(source, size, method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))


def _draw_text(draw: ImageDraw.ImageDraw, xy: tuple[int, int], text: str, size: int, *, bold=False, fill: str):
    draw.text(xy, text, font=font(size, bold), fill=fill)


def _render_case(canvas: Image.Image, draw: ImageDraw.ImageDraw, case: dict, box: tuple[int, int, int, int], label: str):
    left, top, right, bottom = box
    draw.rounded_rectangle(box, radius=14, fill=COLORS["paper"], outline=COLORS["border"], width=3)

    tag_box = (left + 17, top + 12, left + 91, top + 72)
    draw.rounded_rectangle(tag_box, radius=10, fill=COLORS["blue"])
    _draw_text(draw, (left + 39, top + 14), label, 42, bold=True, fill="#ffffff")
    _draw_text(
        draw,
        (left + 108, top + 23),
        f"Target acquisition: {case['target_date']}",
        29,
        bold=True,
        fill=COLORS["ink"],
    )

    image_left = left + 18
    image_top = top + 121
    image_right = right - 18
    image_bottom = bottom - 76
    image_gap = 32
    image_width = (image_right - image_left - image_gap) // 2
    image_height = image_bottom - image_top
    candidate_box = (image_left, image_top, image_left + image_width, image_bottom)
    final_box = (image_left + image_width + image_gap, image_top, image_right, image_bottom)

    canvas.paste(_fit_map(case["candidate_path"], (image_width, image_height)), candidate_box[:2])
    canvas.paste(_fit_map(case["final_path"], (final_box[2] - final_box[0], image_height)), final_box[:2])

    _draw_text(draw, (candidate_box[0], top + 86), "AWEI_sh-only", 27, bold=True, fill=COLORS["orange"])
    _draw_text(draw, (final_box[0], top + 86), "Temporal-guided final", 27, bold=True, fill=COLORS["green"])
    _draw_text(
        draw,
        (candidate_box[0], bottom - 52),
        f"{case['awei_segments']} fragmented segments | clear {case['clear_pct']:.1f}%",
        22,
        bold=True,
        fill=COLORS["orange"],
    )
    _draw_text(
        draw,
        (final_box[0], bottom - 52),
        f"{case['temporal_segments']} connected segment | tide Δ {case['tide_delta_m']:.3f} m",
        22,
        bold=True,
        fill=COLORS["green"],
    )


def render(output_path: Path, width: int = 2400, height: int = 1350) -> Path:
    cases = [_load_case(case_name) for case_name in CASE_NAMES]
    canvas = Image.new("RGB", (width, height), COLORS["paper"])
    draw = ImageDraw.Draw(canvas)

    margin_x = 30
    _draw_text(draw, (40, 10), "Four-case processing outputs: cloud evidence to selected shoreline", 54, bold=True, fill=COLORS["navy"])
    _draw_text(
        draw,
        (41, 76),
        "Each card shows two scene-specific artifacts from one independent execution: the AWEI_sh-only candidate and the final postprocessed temporal-guided output.",
        24,
        fill="#3d587c",
    )

    grid_top = 145
    gap_x = 24
    gap_y = 24
    card_width = (width - (2 * margin_x) - gap_x) // 2
    card_height = (height - grid_top - margin_x - gap_y) // 2
    boxes = [
        (margin_x, grid_top, margin_x + card_width, grid_top + card_height),
        (margin_x + card_width + gap_x, grid_top, width - margin_x, grid_top + card_height),
        (margin_x, grid_top + card_height + gap_y, margin_x + card_width, height - margin_x),
        (margin_x + card_width + gap_x, grid_top + card_height + gap_y, width - margin_x, height - margin_x),
    ]
    for case, box, label in zip(cases, boxes, "ABCD"):
        _render_case(canvas, draw, case, box, label)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output_path, format="PNG", optimize=True, dpi=(300, 300))
    return output_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output PNG path.")
    parser.add_argument("--width", type=int, default=2400, help="Output width in pixels.")
    parser.add_argument("--height", type=int, default=1350, help="Output height in pixels.")
    args = parser.parse_args()
    output_path = args.output if args.output.is_absolute() else ROOT / args.output
    output_path = render(output_path.resolve(), args.width, args.height)
    print(output_path.relative_to(ROOT).as_posix())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
