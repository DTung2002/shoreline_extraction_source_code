"""Render the concise paper draft and evidence assets as an offline HTML preview.

Run from the repository root with::

    py scripts/paper/render_paper_preview.py

The preview is intended for drafting and review. It is not a final IEEE PDF
typeset, and it keeps equations as readable source text instead of pretending
that an unvalidated metric is a final result.
"""

from __future__ import annotations

import argparse
import html
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
PAPER_ROOT = ROOT / "docs" / "paper"
DEFAULT_SOURCE = PAPER_ROOT / "ieee_content_draft_en.md"
TABLE_5 = PAPER_ROOT / "tables" / "table05_four_case_awei_results.md"
DEFAULT_OUTPUT = PAPER_ROOT / "paper_preview.html"


FIGURE_CAPTIONS = {
    "fig01_study_area_and_data.png": "Fig. 1. Study area, Viet Nam locator, and five Sentinel-2 RGB inputs in a 3×2 arrangement.",
    "fig02_processing_workflow.png": "Fig. 2. Implemented workflow applied independently to four target acquisitions.",
    "fig03_representative_outputs.png": "Fig. 3. Four-row, four-case processing matrix: RGB input, categorical mask evidence with the AWEI_sh candidate, normalized temporal guidance, and the provenance-colored final shoreline.",
    "fig04_method_and_tide_comparison.png": "Fig. 4. Four-case fragmentation, modelled water-level, correction-magnitude, and audit diagnostics.",
    "fig05_tidal_sensitivity_and_uncertainty.png": "Fig. 5. Modelled water-level sensitivity with four-case execution audit.",
    "fig06_operational_upgrade_framework.png": "Fig. 6. Proposed operational extension; not implemented in the current repository.",
    "fig07_four_case_awei_evidence.png": "Fig. 7. Four independent final AWEI_sh outputs.",
}


def inline_markdown(value: str) -> str:
    escaped = html.escape(value, quote=False)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", escaped)
    escaped = re.sub(r"\[([^]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', escaped)
    return escaped


def render_table(lines: list[str]) -> str:
    rows = []
    for line in lines:
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if cells and not all(set(cell) <= {"-", ":", " "} for cell in cells):
            rows.append(cells)
    if not rows:
        return ""
    header, body = rows[0], rows[1:]
    parts = ["<table><thead><tr>"]
    parts.extend(f"<th>{inline_markdown(cell)}</th>" for cell in header)
    parts.append("</tr></thead><tbody>")
    for row in body:
        parts.append("<tr>")
        parts.extend(f"<td>{inline_markdown(cell)}</td>" for cell in row)
        parts.append("</tr>")
    parts.append("</tbody></table>")
    return "".join(parts)


def render_table_file(path: Path) -> str:
    lines = path.read_text(encoding="utf-8").splitlines()
    table_start = next((idx for idx, line in enumerate(lines) if line.startswith("|")), None)
    if table_start is None:
        return ""
    table_lines = []
    for line in lines[table_start:]:
        if not line.startswith("|"):
            break
        table_lines.append(line)
    return render_table(table_lines)


def figure_card(filename: str) -> str:
    caption = FIGURE_CAPTIONS[filename]
    return (
        '<figure class="evidence-figure">'
        f'<img src="figures/{filename}" alt="{html.escape(caption)}">'
        f"<figcaption>{inline_markdown(caption)}</figcaption>"
        "</figure>"
    )


def render_markdown(lines: list[str]) -> str:
    output: list[str] = []
    paragraph: list[str] = []
    list_items: list[str] = []
    list_kind: str | None = None
    table_lines: list[str] = []
    in_equation = False
    equation_lines: list[str] = []
    skip_proposed_title = False

    def flush_paragraph():
        if paragraph:
            output.append(f"<p>{inline_markdown(' '.join(paragraph))}</p>")
            paragraph.clear()

    def flush_list():
        nonlocal list_kind
        if list_items:
            tag = list_kind or "ul"
            output.append(f"<{tag}>" + "".join(f"<li>{item}</li>" for item in list_items) + f"</{tag}>")
            list_items.clear()
        list_kind = None

    def flush_table():
        if table_lines:
            output.append(render_table(table_lines))
            table_lines.clear()

    def flush_equation():
        nonlocal in_equation
        if equation_lines:
            output.append(f'<div class="equation">{html.escape(" ".join(equation_lines))}</div>')
            equation_lines.clear()
        in_equation = False

    for raw_line in lines:
        line = raw_line.rstrip()
        if in_equation:
            if line.strip() in {r"\]", "$$"}:
                flush_equation()
            else:
                equation_lines.append(line.strip())
            continue
        if line.strip() in {r"\[", "$$"}:
            flush_paragraph()
            flush_list()
            flush_table()
            in_equation = True
            continue
        if skip_proposed_title:
            if line.startswith("## "):
                skip_proposed_title = False
            else:
                continue
        if line.startswith("# "):
            continue
        if line == "## Proposed title":
            flush_paragraph()
            flush_list()
            flush_table()
            skip_proposed_title = True
            continue
        if line.startswith("## ") or line.startswith("### "):
            flush_paragraph()
            flush_list()
            flush_table()
            level = 2 if line.startswith("## ") else 3
            heading = line[level + 1 :].strip()
            output.append(f"<h{level}>{inline_markdown(heading)}</h{level}>")
            if heading == "I. Introduction: application motivation":
                output.append(figure_card("fig01_study_area_and_data.png"))
            elif heading == "III. Method summary":
                output.append(figure_card("fig02_processing_workflow.png"))
            elif heading == "B. Data and Preprocessing":
                output.append(figure_card("fig01_study_area_and_data.png"))
            elif heading == "C. Proposed Framework":
                output.append(figure_card("fig02_processing_workflow.png"))
            elif heading == "A. Multi-case continuity behavior":
                output.append(figure_card("fig03_representative_outputs.png"))
            elif heading == "B. Water-level and correction diagnostics":
                output.append(figure_card("fig04_method_and_tide_comparison.png"))
                output.append('<h4>Table V. Four-case diagnostics</h4>')
                output.append(render_table_file(TABLE_5))
                output.append(figure_card("fig05_tidal_sensitivity_and_uncertainty.png"))
            elif heading == "C. Practical value of the current output":
                output.append(figure_card("fig06_operational_upgrade_framework.png"))
            elif heading == "C. Quantitative and Qualitative Results":
                output.append(figure_card("fig03_representative_outputs.png"))
                output.append(figure_card("fig04_method_and_tide_comparison.png"))
                output.append('<h4>Table III. Four-case diagnostics</h4>')
                output.append(render_table_file(TABLE_5))
                output.append(figure_card("fig05_tidal_sensitivity_and_uncertainty.png"))
                output.append('<div class="supplementary-note">Optional supplementary evidence</div>')
                output.append(figure_card("fig07_four_case_awei_evidence.png"))
            elif heading == "D. Discussion and Limitations":
                output.append(figure_card("fig06_operational_upgrade_framework.png"))
            elif heading == "VI. Limitations and validation plan":
                output.append('<div class="supplementary-note">Optional supplementary evidence</div>')
                output.append(figure_card("fig07_four_case_awei_evidence.png"))
            continue
        if not line.strip():
            flush_paragraph()
            flush_list()
            flush_table()
            continue
        if line.startswith("|"):
            flush_paragraph()
            flush_list()
            table_lines.append(line)
            continue
        ordered = re.match(r"^\d+\.\s+(.*)$", line)
        bullet = re.match(r"^[-*]\s+(.*)$", line)
        if ordered or bullet:
            flush_paragraph()
            flush_table()
            wanted_kind = "ol" if ordered else "ul"
            if list_kind and list_kind != wanted_kind:
                flush_list()
            list_kind = wanted_kind
            list_items.append(inline_markdown((ordered or bullet).group(1)))
            continue
        flush_list()
        flush_table()
        paragraph.append(line.strip())

    flush_paragraph()
    flush_list()
    flush_table()
    flush_equation()
    return "\n".join(output)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        type=Path,
        default=DEFAULT_SOURCE,
        help="Markdown manuscript source; defaults to docs/paper/ieee_content_draft_en.md.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="HTML output path; defaults to docs/paper/paper_preview.html.",
    )
    args = parser.parse_args()
    source = args.source if args.source.is_absolute() else ROOT / args.source
    output_path = args.output if args.output.is_absolute() else ROOT / args.output
    source_lines = source.resolve().read_text(encoding="utf-8").splitlines()
    content = render_markdown(source_lines)
    page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Shoreline Mapping — Paper Preview</title>
<style>
:root {{ --ink:#17212b; --muted:#5d6875; --line:#cbd4dc; --blue:#2b6cb0; --pale:#e9f2f8; --amber:#d8902f; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; background:#eef2f5; color:var(--ink); font-family:Arial,Helvetica,sans-serif; line-height:1.46; }}
.paper {{ max-width:1000px; margin:28px auto; padding:58px 72px 80px; background:#fff; box-shadow:0 2px 18px #10203020; }}
h1 {{ margin:0 0 12px; font-size:31px; line-height:1.15; }}
h2 {{ margin:34px 0 11px; padding-top:10px; border-top:2px solid var(--line); font-size:22px; }}
h3 {{ margin:28px 0 9px; color:#123b63; font-size:18px; }}
h4 {{ margin:24px 0 8px; color:#123b63; font-size:16px; }}
p {{ margin:9px 0; }}
.subtitle {{ color:var(--muted); font-size:16px; margin-bottom:22px; }}
.status {{ padding:13px 16px; border-left:5px solid var(--amber); background:#fbf1df; color:#4c3820; margin:20px 0 28px; }}
.evidence-figure {{ margin:24px 0 30px; padding:10px 12px 12px; border:1px solid var(--line); background:#f8fafb; break-inside:avoid; }}
.evidence-figure img {{ display:block; width:100%; height:auto; }}
figcaption {{ margin-top:9px; color:#43515e; font-size:13px; }}
table {{ width:100%; border-collapse:collapse; margin:12px 0 22px; font-size:12px; overflow-wrap:anywhere; }}
th,td {{ border:1px solid var(--line); padding:6px 7px; vertical-align:top; text-align:left; }}
th {{ background:var(--pale); color:#123b63; }}
code {{ background:#f0f3f5; padding:1px 4px; border-radius:3px; }}
.equation {{ margin:15px 8%; padding:10px 14px; background:#f5f7f8; border-left:3px solid var(--blue); font-family:Consolas,monospace; overflow-wrap:anywhere; }}
.supplementary-note {{ margin-top:30px; padding:8px 12px; color:#123b63; background:var(--pale); font-weight:bold; }}
ul,ol {{ margin-top:7px; }}
a {{ color:#1e5f9d; }}
@media print {{ body {{ background:#fff; }} .paper {{ margin:0; max-width:none; box-shadow:none; }} .evidence-figure img {{ max-height:245mm; object-fit:contain; }} }}
</style>
</head>
<body>
<main class="paper">
<h1>Cloud-Gap-Aware Sentinel-2 Shoreline Mapping Using AWEI_sh and Temporal Morphology Guidance</h1>
<div class="subtitle">A Four-Case Demonstration in Da Nang, Viet Nam · manuscript drafting preview</div>
<div class="status"><strong>Draft evidence status.</strong> Four archived target acquisitions are rendered as separate executions. The figures demonstrate workflow behavior and correction diagnostics; independent positional accuracy, erosion rates, and operational priorities remain unvalidated or proposed.</div>
{content}
</main>
</body>
</html>
"""
    output_path.resolve().parent.mkdir(parents=True, exist_ok=True)
    output_path.resolve().write_text(page, encoding="utf-8")
    try:
        print(output_path.resolve().relative_to(ROOT).as_posix())
    except ValueError:
        print(output_path.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
