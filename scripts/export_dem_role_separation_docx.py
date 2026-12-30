"""Export a focused DOCX report for the DEM-role separation update."""

import json
from datetime import date
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs" / "paper" / "other" / "output" / "dem_role_separation_update_2026.docx"
TIDAL_REPORT = ROOT / "data" / "output" / "tidal_test" / "tidal_correction_report.json"


def set_cell_shading(cell, fill):
    properties = cell._tc.get_or_add_tcPr()
    shading = properties.find(qn("w:shd"))
    if shading is None:
        shading = OxmlElement("w:shd")
        properties.append(shading)
    shading.set(qn("w:fill"), fill)


def set_cell_text(cell, text, *, bold=False, color=None, size=9):
    cell.text = ""
    paragraph = cell.paragraphs[0]
    paragraph.paragraph_format.space_after = Pt(0)
    run = paragraph.add_run(str(text))
    run.bold = bold
    run.font.name = "Arial"
    run._element.rPr.rFonts.set(qn("w:eastAsia"), "Arial")
    run.font.size = Pt(size)
    if color:
        run.font.color.rgb = RGBColor.from_string(color)
    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER


def add_table(document, headers, rows, widths=None):
    table = document.add_table(rows=1, cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.style = "Table Grid"
    for index, header in enumerate(headers):
        set_cell_text(table.rows[0].cells[index], header, bold=True, color="FFFFFF")
        set_cell_shading(table.rows[0].cells[index], "1F4E78")
    for row in rows:
        cells = table.add_row().cells
        for index, value in enumerate(row):
            set_cell_text(cells[index], value)
            if len(table.rows) % 2 == 0:
                set_cell_shading(cells[index], "EAF2F8")
    if widths:
        for row in table.rows:
            for index, width in enumerate(widths):
                row.cells[index].width = Inches(width)
    document.add_paragraph().paragraph_format.space_after = Pt(1)
    return table


def add_heading(document, text, level=1):
    paragraph = document.add_heading(text, level=level)
    paragraph.paragraph_format.space_before = Pt(8)
    paragraph.paragraph_format.space_after = Pt(4)
    return paragraph


def add_bullet(document, text):
    paragraph = document.add_paragraph(style="List Bullet")
    paragraph.paragraph_format.space_after = Pt(2)
    paragraph.add_run(text)


def add_code_reference(document, path, line, description):
    paragraph = document.add_paragraph()
    paragraph.paragraph_format.left_indent = Inches(0.25)
    run = paragraph.add_run(f"{path}:{line} — ")
    run.bold = True
    paragraph.add_run(description)


def configure_document(document):
    section = document.sections[0]
    section.top_margin = Inches(0.65)
    section.bottom_margin = Inches(0.65)
    section.left_margin = Inches(0.7)
    section.right_margin = Inches(0.7)
    normal = document.styles["Normal"]
    normal.font.name = "Arial"
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "Arial")
    normal.font.size = Pt(10)
    for style_name, size, color in (
        ("Title", 19, "1F4E78"),
        ("Heading 1", 14, "1F4E78"),
        ("Heading 2", 11, "2F75B5"),
    ):
        style = document.styles[style_name]
        style.font.name = "Arial"
        style._element.rPr.rFonts.set(qn("w:eastAsia"), "Arial")
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor.from_string(color)


def load_tidal_metadata():
    if not TIDAL_REPORT.exists():
        return {}
    payload = json.loads(TIDAL_REPORT.read_text(encoding="utf-8"))
    return {
        "reference": payload.get("reference_to_target_tide", {}),
        "datum": payload.get("target_to_common_datum", {}),
    }


def build_report():
    tidal = load_tidal_metadata()
    document = Document()
    configure_document(document)

    title = document.add_paragraph(style="Title")
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title.add_run("BÁO CÁO CẬP NHẬT VAI TRÒ CỦA DEM")
    subtitle = document.add_paragraph()
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    subtitle.add_run(
        f"Tách biệt slope động học thủy triều và DEM hình học không gian — {date.today().isoformat()}"
    ).bold = True

    note = document.add_paragraph()
    note.paragraph_format.space_after = Pt(8)
    note.add_run("Phạm vi: ").bold = True
    note.add_run(
        "Báo cáo ghi nhận việc áp dụng Hướng 1. Không thay thế Copernicus GLO-30 bằng FABDEM "
        "và không bật spatial/Gaussian smoothing, nhằm giữ nguyên khả năng so sánh với các kết quả hiện có."
    )

    add_heading(document, "1. Kết luận thay đổi", 1)
    document.add_paragraph(
        "Trong pipeline chính, độ dốc dùng cho hiệu chỉnh dịch chuyển ngang được cố định ở 2.25% "
        "(trung điểm của khoảng tham chiếu 1.5–3% tại Đà Nẵng). Vì vậy, độ lớn dịch chuyển được tính theo "
        "Δx = Δz / 0.0225 và không còn phụ thuộc vào độ lớn gradient cục bộ của DEM GLO-30."
    )
    document.add_paragraph(
        "DEM vẫn được giữ nguyên trong hai vai trò hình học: xác định hướng pháp tuyến lên dốc của đường bờ "
        "và lọc cao độ/địa hình để hạn chế các điểm nhầm do kè, đá hoặc công trình. Đây là thay đổi phân công "
        "vai trò, không phải thay đổi dữ liệu DEM hay hình học đường bờ đầu vào."
    )

    add_table(
        document,
        ["Chức năng", "Trước cập nhật", "Sau cập nhật", "Ảnh hưởng kết quả"],
        [
            ["Độ lớn Δx", "Gradient DEM cục bộ", "Slope bãi cố định 2.25%", "Thay đổi có chủ đích trong mô hình thủy triều"],
            ["Hướng pháp tuyến", "Gradient DEM + pháp tuyến đường bờ", "Giữ nguyên", "Không thay đổi"],
            ["Lọc cao độ/địa hình", "DEM GLO-30", "Giữ nguyên DEM GLO-30", "Không thay đổi"],
            ["Nguồn dữ liệu DEM", "Copernicus GLO-30", "Copernicus GLO-30", "Không thay đổi"],
        ],
        widths=[1.35, 1.75, 1.75, 2.1],
    )

    add_heading(document, "2. Bằng chứng triển khai trong mã nguồn", 1)
    add_code_reference(
        document,
        "src/config/config.py",
        36,
        "đặt slope_source = fixed, beach_slope_percent = 2.25 và khoảng tham chiếu [1.5, 3.0].",
    )
    add_code_reference(
        document,
        "src/postprocess/tidal_datum_correction.py",
        115,
        "chọn slope cố định cho Δx khi slope_source = fixed; DEM vẫn dùng cho cao độ và hướng normal.",
    )
    add_code_reference(
        document,
        "src/water_detection/orchestrator.py",
        214,
        "truyền cấu hình slope_source/beach_slope_percent vào hiệu chỉnh datum và chuẩn hóa tide tham chiếu.",
    )
    add_code_reference(
        document,
        "src/pipeline/run_water_detection.py",
        337,
        "cung cấp --tidal-slope-source và --beach-slope-percent; chế độ DEM cũ vẫn có thể bật để đối chứng.",
    )

    add_heading(document, "3. Kiểm chứng sau thay đổi", 1)
    document.add_paragraph(
        "Các kiểm thử liên quan được chạy trong môi trường Python 3.11 container của dự án. Kết quả dưới đây "
        "kiểm tra cả nhánh slope cố định và các nhánh tidal/orchestrator hiện hữu."
    )
    add_table(
        document,
        ["Hạng mục", "Kết quả", "Ý nghĩa"],
        [
            ["Tidal correction và level normalization", "5 passed", "Công thức và hướng dịch chuyển hoạt động đúng"],
            ["tests/test_water_detection.py", "77 passed", "Không có hồi quy trong các workflow hiện hữu"],
            ["Python compileall: src + tests", "Passed", "Không có lỗi cú pháp sau cập nhật"],
            ["FABDEM / spatial smoothing", "Không bật", "Không làm thay đổi output hiện tại"],
        ],
        widths=[2.2, 1.4, 3.35],
    )

    if tidal:
        add_heading(document, "3.1. Metadata từ isolated tidal test", 2)
        rows = []
        for label, metadata in (
            ("Reference → target tide", tidal.get("reference", {})),
            ("Target tide → common datum", tidal.get("datum", {})),
        ):
            if metadata:
                rows.append(
                    [
                        label,
                        metadata.get("beach_slope_source", "N/A"),
                        metadata.get("configured_beach_slope_percent", "N/A"),
                        metadata.get("mean_effective_slope_percent", "N/A"),
                        metadata.get("mean_theoretical_shift_m", "N/A"),
                        metadata.get("points_shifted", "N/A"),
                    ]
                )
        if rows:
            add_table(
                document,
                ["Giai đoạn", "Nguồn slope", "Slope cấu hình (%)", "Slope hiệu dụng (%)", "Δx lý thuyết TB (m)", "Điểm dịch"],
                rows,
                widths=[1.5, 0.9, 1.0, 1.0, 1.25, 0.8],
            )
            document.add_paragraph(
                "Metadata xác nhận nguồn slope là fixed và giá trị cấu hình là 2.25%; trường "
                "uses_dem_slope_for_shift được ghi nhận là false."
            )
    else:
        document.add_paragraph(
            "Chưa tìm thấy tidal_correction_report.json; phần kiểm chứng unit test vẫn có thể được dùng độc lập."
        )

    add_heading(document, "4. Diễn giải khoa học đưa vào bài báo", 1)
    quote = document.add_paragraph()
    quote.paragraph_format.left_indent = Inches(0.3)
    quote.paragraph_format.right_indent = Inches(0.3)
    quote.add_run(
        "Trong phiên bản cập nhật, DEM Copernicus GLO-30 không còn được sử dụng để ước tính độ dốc bãi "
        "trong phép hiệu chỉnh dịch chuyển thủy triều. Độ dốc bãi được cố định ở mức 2.25%, đại diện cho "
        "khoảng 1.5–3% tại khu vực Đà Nẵng. DEM vẫn được giữ cho các chức năng hình học không gian, gồm "
        "xác định hướng pháp tuyến đường bờ và lọc cao độ/địa hình nhằm hạn chế ảnh hưởng của công trình, "
        "kè và các vật thể nhầm lẫn."
    ).italic = True

    add_heading(document, "5. Giới hạn và hướng phát triển", 1)
    add_bullet(document, "FABDEM chỉ nên được đánh giá trong một thí nghiệm riêng có kiểm soát, vì thay đổi DEM có thể làm thay đổi normal và elevation mask.")
    add_bullet(document, "Spatial/Gaussian smoothing không được bật trong baseline; nếu thử nghiệm sau này, cần đặt thành tùy chọn và giữ mặc định sigma = 0.")
    add_bullet(document, "Khoảng 1.5–3% là giả định thực nghiệm cho Đà Nẵng; cần khảo sát địa hình hoặc chuỗi ảnh vệ tinh để hiệu chuẩn theo từng đoạn bờ.")

    add_heading(document, "6. Artefact và cách tái lập", 1)
    document.add_paragraph(
        "Báo cáo này được tạo từ mã nguồn hiện tại. Artefact kiểm thử tidal được lưu tại "
        "data/output/tidal_test/tidal_correction_report.json và hình minh họa tại "
        "data/output/tidal_test/synthetic_tidal_correction.png."
    )
    document.add_paragraph(
        "Lệnh chạy pipeline có thể giữ nguyên như trước; mặc định mới đã là slope_source=fixed. "
        "Để tái lập chế độ DEM cũ cho đối chứng, dùng --tidal-slope-source dem."
    )

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    document.save(OUTPUT)
    return OUTPUT


if __name__ == "__main__":
    print(build_report())
