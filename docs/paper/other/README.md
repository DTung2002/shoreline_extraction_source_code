# Tài liệu bổ sung cho paper

Thư mục này lưu các ghi chú phương pháp, manifest và hướng dẫn cần thiết để đọc hoặc tái lập những phần benchmark được mô tả trong paper. Các scene Sentinel-2, DEM, raster trung gian và output đầy đủ không nằm trong Git; một số script cần các đầu vào cục bộ đó mới chạy được.

## Tệp được công bố

- `algorithm_reproducibility_note_en.md`: mô tả thuật toán và cấu hình được dùng cho các lần chạy đã lưu.
- `source_code_evidence_matrix_vi.md`: đối chiếu yêu cầu bằng chứng với code và dữ liệu hiện có.
- `run_inventory_2026.csv`: inventory của các lần chạy được ghi trong tài liệu.
- `batch_cases_2026.csv`: manifest mẫu cho batch runner.
- `batch_run_guide_vi.md`: hướng dẫn môi trường và chạy batch.
- `external_baseline_manifest_2026.csv`: scene manifest được lưu từ các lần chạy A–D; đây không phải kết quả accuracy benchmark.
- `external_baseline_manifest.example.csv`: mẫu manifest cho baseline bên ngoài.
- `validation_and_data_completion_plan_vi.md`: kế hoạch bổ sung dữ liệu và kiểm định độc lập.
- `synthetic_tidal_test_vi.md`: ghi chú về kiểm tra tổng hợp hiệu chỉnh thủy triều.
- `validation_inputs/`: schema mẫu cho khảo sát đường bờ, tie points và mực nước địa phương.

Các báo cáo Word, bảng sinh thêm, log và chi tiết output replay trong `output/`, `generated/` hoặc `.output_pruned/` là artifact cục bộ; chúng bị ignore và không được tham chiếu như tệp có sẵn trong bản public.

## Giới hạn bằng chứng

Các ghi chú và bảng mô tả trạng thái implementation hoặc diagnostic của pipeline. Temporal guide không phải ground truth độc lập. Synthetic test không thay thế khảo sát đường bờ đồng thời, datum-matched và đánh giá trên transect chung. Không dùng các chỉ số segment, continuity hoặc dịch chuyển mô hình làm bằng chứng về độ chính xác vị trí.
