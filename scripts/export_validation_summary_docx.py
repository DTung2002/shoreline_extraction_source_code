"""Export the available shoreline-validation evidence to a single DOCX report."""

from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


csv.field_size_limit(max(csv.field_size_limit(), 50_000_000))


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / "docs" / "paper" / "other" / "output"
REPORT_PATH = OUTPUT_DIR / "shoreline_validation_summary_2026.docx"
SYNTHETIC_DIR = ROOT / "data" / "output" / "synthetic_validation"
RUNTIME_DIR = OUTPUT_DIR / "runtime_provenance_guide_2026"
OTHER_OUTPUT = OUTPUT_DIR


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def number(value, digits: int = 2) -> str:
    if value in (None, ""):
        return "—"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


def integer(value) -> str:
    if value in (None, ""):
        return "—"
    try:
        return f"{int(float(value)):,}"
    except (TypeError, ValueError):
        return str(value)


def set_cell_shading(cell, fill: str) -> None:
    properties = cell._tc.get_or_add_tcPr()
    shading = properties.find(qn("w:shd"))
    if shading is None:
        shading = OxmlElement("w:shd")
        properties.append(shading)
    shading.set(qn("w:fill"), fill)


def set_cell_text(cell, text: str, *, bold: bool = False, color: str | None = None) -> None:
    cell.text = ""
    paragraph = cell.paragraphs[0]
    paragraph.paragraph_format.space_after = Pt(0)
    run = paragraph.add_run(str(text))
    run.bold = bold
    run.font.size = Pt(8.5)
    if color:
        run.font.color.rgb = RGBColor.from_string(color)
    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER


def add_table(document: Document, headers: list[str], rows: list[list[str]], *, compact: bool = True):
    table = document.add_table(rows=1, cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.style = "Table Grid"
    for index, header in enumerate(headers):
        set_cell_text(table.rows[0].cells[index], header, bold=True, color="FFFFFF")
        set_cell_shading(table.rows[0].cells[index], "1F4E78")
    for row_index, row in enumerate(rows):
        cells = table.add_row().cells
        for index, value in enumerate(row):
            set_cell_text(cells[index], value)
            if row_index % 2:
                set_cell_shading(cells[index], "EAF2F8")
    if compact:
        for row in table.rows:
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    paragraph.paragraph_format.space_after = Pt(0)
    document.add_paragraph().paragraph_format.space_after = Pt(1)
    return table


def add_heading(document: Document, text: str, level: int = 1) -> None:
    paragraph = document.add_heading(text, level=level)
    paragraph.paragraph_format.keep_with_next = True


def add_note(document: Document, text: str, *, warning: bool = False) -> None:
    paragraph = document.add_paragraph()
    paragraph.paragraph_format.left_indent = Inches(0.18)
    paragraph.paragraph_format.space_after = Pt(6)
    run = paragraph.add_run(text)
    run.font.size = Pt(9)
    run.font.color.rgb = RGBColor.from_string("9C0006" if warning else "404040")


def add_image_if_exists(document: Document, path: Path, caption: str) -> None:
    if not path.exists():
        add_note(document, f"Không tìm thấy hình: {path}", warning=True)
        return
    paragraph = document.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.add_run().add_picture(str(path), width=Inches(6.35))
    caption_paragraph = document.add_paragraph(caption)
    caption_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    caption_paragraph.paragraph_format.space_after = Pt(8)
    caption_paragraph.runs[0].italic = True
    caption_paragraph.runs[0].font.size = Pt(8.5)


def add_bullet(document: Document, text: str) -> None:
    paragraph = document.add_paragraph(style="List Bullet")
    paragraph.paragraph_format.space_after = Pt(2)
    paragraph.add_run(text).font.size = Pt(9.5)


def configure_document(document: Document) -> None:
    section = document.sections[0]
    section.top_margin = Inches(0.65)
    section.bottom_margin = Inches(0.65)
    section.left_margin = Inches(0.7)
    section.right_margin = Inches(0.7)
    normal = document.styles["Normal"]
    normal.font.name = "Arial"
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "Arial")
    normal.font.size = Pt(10)
    for style_name, size, color in (("Title", 20, "1F4E78"), ("Heading 1", 14, "1F4E78"), ("Heading 2", 11, "2F75B5")):
        style = document.styles[style_name]
        style.font.name = "Arial"
        style._element.rPr.rFonts.set(qn("w:eastAsia"), "Arial")
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor.from_string(color)


def build_report() -> Path:
    synthetic_summary = read_csv(SYNTHETIC_DIR / "synthetic_validation_summary.csv")
    synthetic_ablation = read_csv(SYNTHETIC_DIR / "synthetic_ablation_effects.csv")
    synthetic_sensitivity = read_csv(SYNTHETIC_DIR / "synthetic_sensitivity.csv")
    synthetic_dem = read_csv(SYNTHETIC_DIR / "synthetic_dem_sensitivity.csv")
    case_rows = read_csv(OTHER_OUTPUT / "run_summary_2026.csv")
    runtime_segments = read_csv(RUNTIME_DIR / "runtime_segment_provenance_2026.csv")
    runtime_gaps = read_csv(RUNTIME_DIR / "runtime_gap_decisions_2026.csv")
    runtime_events = read_csv(RUNTIME_DIR / "runtime_guide_decisions_2026.csv")
    external_rows = read_csv(ROOT / "data" / "output" / "external_baseline_benchmark" / "external_baseline_metrics.csv")
    structural_comparison_path = ROOT / "data" / "output" / "external_baseline_benchmark" / "coastsat" / "coastsat_vs_pipeline_structural_metrics.csv"
    structural_comparison = read_csv(structural_comparison_path) if structural_comparison_path.exists() else []
    runtime_manifest = read_json(RUNTIME_DIR / "runtime_provenance_manifest_2026.json")
    stac_input_manifest_path = ROOT / "data" / "output" / "coastsat_stac_inputs" / "stac_input_manifest_2026.json"
    stac_input_manifest = read_json(stac_input_manifest_path) if stac_input_manifest_path.exists() else {"cases": []}
    external_by_method = {
        method: [row for row in external_rows if row.get("method") == method]
        for method in ("CoastSat", "SAET")
    }

    document = Document()
    configure_document(document)

    title = document.add_paragraph(style="Title")
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title.add_run("BÁO CÁO TỔNG HỢP KẾT QUẢ KIỂM CHỨNG\nKHUNG TRÍCH XUẤT ĐƯỜNG BỜ")
    subtitle = document.add_paragraph()
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = subtitle.add_run("Đà Nẵng — bốn case Sentinel-2 năm 2026 | Cập nhật 18/09/2026")
    run.bold = True
    run.font.size = Pt(11)
    run.font.color.rgb = RGBColor.from_string("555555")

    add_note(
        document,
        "Mục đích báo cáo: tổng hợp bằng chứng tái lập ở mức thuật toán, synthetic validation, "
        "độ nhạy hình học và provenance runtime. Báo cáo không tuyên bố độ chính xác tuyệt đối "
        "của đường bờ thực tế khi chưa có khảo sát độc lập, tie points hợp lệ và mực nước địa phương.",
    )

    add_heading(document, "1. Kết luận điều hành", 1)
    document.add_paragraph(
        "Khung xử lý đã được kiểm chứng bằng benchmark tổng hợp có đường bờ chuẩn giải tích, "
        "ba họ mặt nạ mây, ba nhánh ablation và phân tích độ nhạy slope–mực nước–DEM. "
        "Bốn archive A–D cũng đã được replay ở tầng temporal guide để xuất quyết định theo gap "
        "và provenance theo segment. Các kết quả này chứng minh tính tái lập và cơ chế hình học "
        "của quy trình; chúng chưa phải ground truth thực địa."
    )
    add_table(
        document,
        ["Nhóm bằng chứng", "Kết quả hiện có", "Diễn giải"],
        [
            ["Synthetic benchmark", "9 mask instances; 3 repeats/mask", "Định lượng hình học với analytic truth"],
            ["Runtime provenance", f"{len(runtime_segments)} segments; {len(runtime_gaps)} gap regions; {len(runtime_events)} guide events", "Replay từ raster archive; Case D decimated"],
            ["STAC CoastSat inputs", f"{len(stac_input_manifest.get('cases', []))}/4 cases; 6 bands + RGB/case", "AOI crops prepared locally; CoastSat extraction adapter đã chạy"],
            ["CoastSat / SAET", f"CoastSat {sum(r.get('status') == 'STRUCTURAL_SCORED_REFERENCE_ONLY' for r in external_by_method['CoastSat'])} structural; SAET {sum(r.get('status', '').startswith('NOT_RUN') for r in external_by_method['SAET'])} NOT_RUN", "CoastSat local core đã chạy; chưa có independent truth"],
            ["Survey / tie points / local gauge", "Chưa có", "Cần dữ liệu bên ngoài trước khi gọi là accuracy"],
        ],
    )

    add_heading(document, "2. Định vị khoa học của bài báo", 1)
    document.add_paragraph(
        "Bài báo nên được định vị là đề xuất khung xử lý, đánh giá tính khả thi, kiểm chứng "
        "hình học có kiểm soát và phân tích độ nhạy. Các con số continuity, fragmentation, "
        "dịch chuyển mực nước và provenance là workflow diagnostics. Chúng không được dùng "
        "như MAE/RMSE thực địa hoặc bằng chứng đo đạc biến động bờ biển tuyệt đối."
    )
    add_bullet(document, "Synthetic truth và clean-scene proxy chỉ đánh giá khả năng xử lý dưới mặt nạ nhân tạo.")
    add_bullet(document, "Bốn case thật dùng chung reference ngày 02/03/2026, nên không phải mẫu thống kê độc lập.")
    add_bullet(document, "Các giá trị water level hiện dùng Open-Meteo Marine, quality=medium, datum toàn cầu; cần kiểm tra datum địa phương.")

    add_heading(document, "3. Synthetic validation và ablation", 1)
    document.add_paragraph(
        "Benchmark dùng ảnh tổng hợp kích thước 240×640 với pixel 10 m, đường bờ chuẩn giải tích, "
        "ba nhóm mặt nạ: block lớn, dải bám ven bờ và scattered clouds; mỗi nhóm có 3 instance. "
        "Ba nhánh so sánh là AWEI_sh-only, reference không hiệu chỉnh mực nước và full reference-to-target normalized."
    )
    add_table(
        document,
        ["Mask", "Nhánh", "Bias (m)", "MAE (m)", "RMSE (m)", "P95 (m)", "Coverage (%)", "ΔK", "Continuity (%)"],
        [
            [r["mask_type"], r["scenario"].replace("_", " "), number(r["mean_Bias_m"]), number(r["mean_MAE_m"]), number(r["mean_RMSE_m"]), number(r["mean_P95_m"]), number(r["mean_coverage_pct"], 1), number(r["mean_delta_K"], 1), number(r["mean_continuity_pct"], 1)]
            for r in synthetic_summary
        ],
    )
    add_note(
        document,
        "Đọc bảng: full branch đạt coverage 100% và continuity 100% trong benchmark kiểm soát. "
        "MAE của full branch khoảng 3.93–3.97 m; nhánh reference không tide có MAE khoảng 6.16–9.70 m. "
        "Đây là sai số với analytic truth, không phải sai số đường bờ thực địa.",
    )
    add_heading(document, "3.1. Ablation effect size", 2)
    add_table(
        document,
        ["Mask instance", "MAE AWEI-only (m)", "MAE ref/no-tide (m)", "MAE full (m)", "Full − no-tide (m)", "Coverage gain vs AWEI (pp)"],
        [
            [r["mask_id"], number(r["mae_awei_sh_only_m"]), number(r["mae_reference_no_tide_m"]), number(r["mae_full_m"]), number(r["full_mae_reduction_vs_no_tide_m"]), number(r["full_coverage_gain_vs_awei_pp"], 1)]
            for r in synthetic_ablation
        ],
    )
    add_note(document, "Giá trị âm ở cột Full − no-tide nghĩa là full branch giảm MAE; coverage gain đo phần đường bờ được bổ sung so với AWEI_sh-only.")
    add_image_if_exists(document, SYNTHETIC_DIR / "synthetic_validation_summary.png", "Hình 1. Tổng hợp synthetic benchmark theo họ mặt nạ và nhánh xử lý.")

    add_heading(document, "4. Phân tích độ nhạy hình học", 1)
    document.add_paragraph(
        "Quan hệ kiểm soát được xác nhận là Δx = Δz/s. Với |Δz| = 0.4 m, dịch chuyển lý tưởng "
        "lần lượt là 80, 40, 20 và 8 m tại slope 0.5%, 1%, 2% và 5%. Perturbed DEM kiểu GLO-30-like "
        "được dùng để minh họa lan truyền sai số; đây không phải đánh giá độ chính xác thực nghiệm của GLO-30."
    )
    representative = [r for r in synthetic_sensitivity if abs(float(r["delta_z_m"]) - 0.4) < 1e-9]
    dem_representative = [r for r in synthetic_dem if abs(float(r["delta_z_m"]) - 0.4) < 1e-9]
    add_table(
        document,
        ["Slope (%)", "Δz (m)", "Ideal Δx (m)", "Observed Δx (m)", "Abs. error (m)"],
        [[number(r["terrain_slope_percent"], 1), number(r["delta_z_m"], 1), number(r["expected_delta_x_m"]), number(r["observed_delta_x_m"]), number(r["absolute_shift_error_m"], 4)] for r in representative],
    )
    add_heading(document, "4.1. Synthetic DEM perturbation", 2)
    add_table(
        document,
        ["Slope (%)", "Ideal Δx (m)", "Perturbed DEM Δx (m)", "DEM-induced error (m)", "Perturbation amplitude (m)"],
        [[number(r["terrain_slope_percent"], 1), number(r["ideal_delta_x_m"]), number(r["perturbed_dem_delta_x_m"]), number(r["dem_induced_shift_error_m"]), number(r["dem_vertical_perturbation_amplitude_m"])] for r in dem_representative],
    )
    add_image_if_exists(document, SYNTHETIC_DIR / "synthetic_sensitivity.png", "Hình 2. Độ nhạy dịch chuyển theo slope và chênh lệch mực nước.")

    add_heading(document, "5. Kết quả bốn case thật tại Đà Nẵng", 1)
    add_table(
        document,
        ["Case/date", "Scene cloud (%)", "AOI clear (%)", "AWEI-only seg.", "Final seg.", "|Δ tide| (m)", "Ref norm mean (m)", "Final mean (m)", "Final max (m)"],
        [
            [f"{r['case_id']} / {r['target_date']}", number(r["scene_cloud_cover_pct"], 1), number(r["aoi_clear_pct_log"], 1), integer(r["awei_only_segments"]), integer(r["final_temporal_segments"]), number(r["tide_delta_abs_m"], 3), number(r["reference_norm_mean_shift_m"], 2), number(r["final_mean_shift_m"], 2), number(r["final_max_shift_m"], 2)]
            for r in case_rows
        ],
    )
    add_note(
        document,
        "Các case đều cho 1 final temporal segment trong archive. Điều này chứng minh hành vi topology/continuity "
        "của workflow nhưng không chứng minh đường bờ đó đúng tuyệt đối. Final max shift 77.45–105.17 m là "
        "dịch chuyển mô hình dựa trên DEM và water level, không phải RMSE vị trí.",
    )

    add_heading(document, "6. Runtime per-gap decisions và segment provenance", 1)
    document.add_paragraph(
        "Đây là replay deterministic của temporal-guide decision stage trên water_score.tif, clear_mask.tif, "
        "nodata_mask.tif, dem.tif và reference cache. A–C dùng native raster; D dùng raster/reference/target "
        "vertex step 4 do chi phí bridge search. Các nhãn dưới đây là provenance của code/replay, không phải nhãn đúng–sai."
    )
    counts_by_case = {case["case_id"]: (sum(s["case_id"] == case["case_id"] for s in runtime_segments), sum(g["case_id"] == case["case_id"] for g in runtime_gaps), sum(e["case_id"] == case["case_id"] for e in runtime_events)) for case in runtime_manifest["cases"]}
    decimation_by_case = {case["case_id"]: case.get("replay_decimation") for case in runtime_manifest["cases"]}
    add_table(
        document,
        ["Case", "Target scene", "Segments", "Gap rows", "Guide events", "Replay"],
        [
            [case["case_id"], case["target_scene_id"], integer(counts_by_case[case["case_id"]][0]), integer(counts_by_case[case["case_id"]][1]), integer(counts_by_case[case["case_id"]][2]), str(decimation_by_case[case["case_id"]]).replace("{'", "").replace("'}", "")]
            for case in runtime_manifest["cases"]
        ],
    )
    add_table(
        document,
        ["Source class", "Count"],
        [[key, integer(value)] for key, value in sorted({r["source_class"]: sum(s["source_class"] == r["source_class"] for s in runtime_segments) for r in runtime_segments}.items())],
    )
    add_table(
        document,
        ["Guide decision", "Count"],
        [[key, integer(value)] for key, value in sorted({r["decision"]: sum(e["decision"] == r["decision"] for e in runtime_events) for r in runtime_events}.items())],
    )
    add_bullet(document, "runtime_segment_provenance_2026.csv: provenance theo segment.")
    add_bullet(document, "runtime_gap_decisions_2026.csv: gap regions và trạng thái intersection với output replay.")
    add_bullet(document, "runtime_guide_decisions_2026.csv: event trực tiếp của bridge/supplement/rejection.")
    add_bullet(document, "case_A–D_runtime_provenance.geojson và *_gaps.geojson: geometry map-ready theo case.")

    add_heading(document, "7. CoastSat/SAET và các cổng kiểm chứng bên ngoài", 1)
    add_table(
        document,
        ["Method", "Rows", "Status", "Lý do"],
        [
            [
                method,
                integer(len(external_by_method[method])),
                "; ".join(f"{status}={sum(r.get('status') == status for r in external_by_method[method])}" for status in sorted({r.get('status', '') for r in external_by_method[method]})),
                "Structural-only: temporal reference; independent truth chưa có" if method == "CoastSat" else "Chưa có command/executable SAET",
            ]
            for method in ("CoastSat", "SAET")
        ],
    )
    add_note(document, "CoastSat đã chạy trên bốn crop STAC bằng local core adapter; kết quả hiện chỉ là structural comparison với temporal reference. Không được dùng các dòng này để kết luận accuracy hoặc ưu thế khi chưa có independent truth.", warning=True)
    add_note(document, "Log CoastSat ghi InconsistentVersionWarning do classifier được huấn luyện/lưu từ scikit-learn cũ (0.22.2.post1) và chạy trong môi trường mới hơn (1.9.1); cần xem đây là giới hạn reproducibility của baseline.", warning=True)
    coast_structural = [r for r in external_by_method["CoastSat"] if r.get("status") == "STRUCTURAL_SCORED_REFERENCE_ONLY"]
    if coast_structural:
        add_heading(document, "7.0.1. Kết quả CoastSat structural", 2)
        add_table(
            document,
            ["Scene", "Status", "Scope", "Segments", "Reference segments", "ΔK", "Continuity (%)"],
            [
                [r["scene_id"], r["status"], r["metric_scope"], integer(r["segment_count"]), integer(r["reference_segment_count"]), integer(r["delta_K"]), number(r["continuity_pct"], 1)]
                for r in coast_structural
            ],
        )
    if structural_comparison:
        add_heading(document, "7.0.2. So sánh CoastSat và pipeline đề xuất", 2)
        add_table(
            document,
            ["Case", "Method", "Segments", "Reference segments", "ΔK", "Total length (m)", "Continuity (%)", "Scope"],
            [
                [r["case_id"], r["method"], integer(r["segment_count"]), integer(r["reference_segment_count"]), integer(r["delta_K"]), number(r["total_length_m"], 1), number(r["continuity_pct"], 1), r["metric_scope"]]
                for r in structural_comparison
            ],
        )
        add_image_if_exists(
            document,
            ROOT / "data" / "output" / "external_baseline_benchmark" / "coastsat" / "coastsat_vs_pipeline_reference.png",
            "Hình 3. CoastSat, pipeline đề xuất và temporal reference trên bốn case; đây là structural comparison, không phải ground-truth accuracy.",
        )
    if stac_input_manifest.get("cases"):
        document.add_paragraph(
            "Bước chuẩn bị input STAC đã hoàn tất cho bốn case. Mỗi case có B02/B03/B04/B08/B11, SCL, RGB ghép, AOI GeoJSON và metadata; các raster đều cùng lưới EPSG:32648, 10 m, 2672×1663. CoastSat local core cũng đã chạy qua adapter SCL-to-QA; đây chưa phải independent-truth accuracy.",
        )
        add_table(
            document,
            ["Case", "Scene ID", "Date", "Cloud (%)", "CRS/shape"],
            [
                [r["case_id"], r["scene_id"], r["date"], number(r.get("scene_cloud_cover_pct"), 1), f"{r.get('coordinate_reference_system')} / {r.get('shape')}" ]
                for r in stac_input_manifest["cases"]
            ],
        )
    add_heading(document, "7.1. Hạn chế và hành động bắt buộc đối với CoastSat", 2)
    document.add_paragraph(
        "Hạn chế hiện tại: benchmark đối sánh CoastSat và SAET vẫn ở trạng thái NOT RUN do thiếu "
        "môi trường thực thi, dữ liệu Sentinel-2 gốc và đường bờ kiểm chứng chung. Các raster đã lưu "
        "trong archive là sản phẩm dẫn xuất của pipeline, không đủ để tái chạy CoastSat một cách công bằng."
    )
    document.add_paragraph(
        "Để hoàn thiện đối sánh trực tiếp với CoastSat trên bốn cảnh mục tiêu, lần chạy tiếp theo phải "
        "giữ cố định scene ID, AOI, CRS/UTM, thời điểm ảnh, định nghĩa đường bờ, tiêu chí cloud masking, "
        "water-level input và các transect đánh giá. CoastSat phải xuất một GeoJSON cho từng scene; sau đó "
        "dùng cùng metric ΔK, continuity, coverage, Bias, MAE, RMSE và P95 trên cùng independent truth."
    )
    add_table(
        document,
        ["Bước bắt buộc", "Đầu ra cần nộp", "Tiêu chí kiểm tra"],
        [
            ["Chuẩn bị CoastSat", "Environment lock + command log", "Phiên bản package và cấu hình được lưu"],
            ["Nạp 4 scene A–D", "SAFE/COG hoặc nguồn tải có scene ID", "Đúng bốn scene mục tiêu và cùng AOI"],
            ["Chạy extraction", "A–D shoreline GeoJSON + metadata", "Có cloud/tide/CRS/provenance theo scene"],
            ["Đối sánh chung", "Comparison CSV + figures", "Cùng transects/truth; không dùng temporal guide làm ground truth"],
            ["Kết luận", "ΔK, continuity và error table", "Chỉ tuyên bố ưu thế nếu CoastSat đã thực sự chạy và metric cùng điều kiện"],
        ],
    )
    add_note(document, "CoastSat đã có output structural cho A–D; SAET vẫn NOT RUN. Các metric vị trí MAE/RMSE/P95 vẫn bị khóa cho đến khi có independent surveyed shoreline.", warning=True)
    add_table(
        document,
        ["Cổng kiểm chứng", "Trạng thái hiện tại", "Đầu vào cần bổ sung"],
        [
            ["Independent surveyed shoreline", "BLOCKED", "RTK/UAV/LiDAR/expert shoreline; CRS, shoreline proxy, uncertainty, acquisition time, datum"],
            ["Co-registration tie points", "BLOCKED", "Stable control/tie points, residuals (m), accepted-point rule, correction flag"],
            ["Local water-level + datum", "BLOCKED", "Gauge observations, station, timestamp, vertical datum, benchmark, uncertainty"],
        ],
    )
    add_note(document, "ORB image-match và same-grid consistency hiện chỉ là diagnostic; không được gọi là validated co-registration.")

    add_heading(document, "8. Danh mục file đầu ra", 1)
    output_files = [
        "data/output/synthetic_validation/synthetic_validation_summary.csv",
        "data/output/synthetic_validation/synthetic_ablation_effects.csv",
        "data/output/synthetic_validation/synthetic_sensitivity.csv",
        "data/output/synthetic_validation/synthetic_dem_sensitivity.csv",
        "docs/paper/other/output/runtime_provenance_guide_2026/runtime_segment_provenance_2026.csv",
        "docs/paper/other/output/runtime_provenance_guide_2026/runtime_gap_decisions_2026.csv",
        "docs/paper/other/output/runtime_provenance_guide_2026/runtime_guide_decisions_2026.csv",
        "docs/paper/other/output/runtime_provenance_guide_2026/runtime_provenance_manifest_2026.json",
        "docs/paper/other/output/validation_gate_status_2026.md",
        "docs/paper/other/validation_inputs/",
        "data/output/coastsat_stac_inputs/stac_input_manifest_2026.json",
        "data/output/coastsat_stac_inputs/case_A..D/<scene_id>/",
        "data/output/external_baseline_benchmark/coastsat/coastsat_run_manifest_2026.json",
        "data/output/external_baseline_benchmark/coastsat/coastsat_vs_pipeline_structural_metrics.csv",
        "data/output/external_baseline_benchmark/coastsat/coastsat_vs_pipeline_reference.png",
    ]
    for path in output_files:
        add_bullet(document, path)

    add_heading(document, "9. Khuyến nghị khi đưa vào bài báo", 1)
    document.add_paragraph(
        "Có thể báo cáo synthetic MAE/RMSE/P95 và quan hệ Δx=Δz/s như kiểm chứng thuật toán có kiểm soát. "
        "Với bốn case Đà Nẵng, chỉ nên báo cáo cloud/clear fraction, số segment, gap decision, source class và "
        "dịch chuyển mô hình. Chỉ sau khi có khảo sát đồng thời, local datum và baseline chạy trên cùng input "
        "mới bổ sung accuracy benchmark hoặc khẳng định ưu thế so với công cụ tiêu chuẩn."
    )
    add_note(document, "Báo cáo được sinh tự động từ các artifact hiện có trong repository; không tự tạo ground truth hoặc số liệu khảo sát.")

    footer = document.sections[0].footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer.add_run("Shoreline extraction validation summary | 18/09/2026").font.size = Pt(8)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    document.save(REPORT_PATH)
    return REPORT_PATH


if __name__ == "__main__":
    print(build_report())
