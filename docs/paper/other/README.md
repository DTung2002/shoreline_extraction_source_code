# Bộ tài liệu bổ sung cho bài báo

Thư mục này được lập từ source code và các archive đang có trong `data/`, nhằm trả lời yêu cầu bổ sung dữ liệu/phương pháp cho bốn lần chạy ngày 17/03, 22/03, 16/04 và 06/05/2026.

## Thứ tự đọc

- [`source_code_evidence_matrix_vi.md`](source_code_evidence_matrix_vi.md): ma trận đối chiếu từng yêu cầu A--H với implementation và artifact hiện có.
- [`algorithm_reproducibility_note_en.md`](algorithm_reproducibility_note_en.md): mô tả thuật toán và cấu hình bằng tiếng Anh, có thể dùng làm phần Methods/Supplementary Methods.
- [`run_inventory_2026.csv`](run_inventory_2026.csv): manifest số liệu trích từ log và JSON của bốn archive AWEI_sh.
- [`validation_and_data_completion_plan_vi.md`](validation_and_data_completion_plan_vi.md): kế hoạch hoàn thiện gap table, provenance, validation và ablation trước khi nộp.
- [`generated/README.md`](generated/README.md): chỉ mục các bảng dữ liệu được sinh tự động từ archive local.
- [`synthetic_tidal_test_vi.md`](synthetic_tidal_test_vi.md): kết quả kiểm thử tổng hợp cho hai giai đoạn hiệu chỉnh thủy triều.
- [`batch_run_guide_vi.md`](batch_run_guide_vi.md): hướng dẫn setup môi trường và chạy tuần tự bốn case hoặc nhiều hơn.
- [`batch_cases_2026.csv`](batch_cases_2026.csv): manifest mẫu; thêm dòng để mở rộng số case.
- [`external_baseline_manifest_2026.csv`](external_baseline_manifest_2026.csv): manifest được dựng từ bốn `run_manifest.json` thực tế A--D; dùng temporal guide chỉ cho kiểm tra cấu trúc khi chưa có đường bờ khảo sát độc lập.
- [`output/runtime_provenance_guide_2026/`](output/runtime_provenance_guide_2026/): runtime replay của quyết định theo từng gap và provenance theo segment cho A--D; xem `output/runtime_provenance_status_2026.md` để biết độ phân giải replay và giới hạn diễn giải.
- [`validation_inputs/`](validation_inputs/): schema trống cho khảo sát đường bờ độc lập, tie points/co-registration và số liệu mực nước địa phương có mốc cao độ.

## Phạm vi bằng chứng

Các tài liệu này chỉ sử dụng:

- source code trong `src/`, `tests/` và script trong `scripts/paper/`;
- JSON/log/ảnh đã lưu trong `data/output_awei_target_*` và `data/output/`;
- các bảng và bản nháp hiện có trong `docs/paper/`.

Không suy diễn ground truth, sai số vị trí, tỷ lệ phục hồi gap hay nhãn OBSERVED/RECONSTRUCTED khi các trường đó chưa được pipeline lưu ra. Vì vậy, số segment và độ dịch thủy triều trong manifest được gọi là diagnostic/reproducibility evidence, không phải accuracy metrics.

## Archive đã kiểm tra

| Case | Archive | Target scene | Reference scene |
| --- | --- | --- | --- |
| A | `data/output_awei_target_20260317_20260911` | `S2B_48PZC_20260317_0_L2A` | `S2C_48PZC_20260302_0_L2A` |
| B | `data/output_awei_target_20260322_20260911` | `S2C_48PZC_20260322_0_L2A` | `S2C_48PZC_20260302_0_L2A` |
| C | `data/output_awei_target_20260416_20260911` | `S2B_48PZC_20260416_0_L2A` | `S2C_48PZC_20260302_0_L2A` |
| D | `data/output_awei_target_20260506_20260911` | `S2B_48PZC_20260506_0_L2A` | `S2C_48PZC_20260302_0_L2A` |

Mỗi archive hiện có PNG/JPG, JSON và log. Các đường dẫn vector, raster mask và DEM được tham chiếu hoặc sử dụng trong code nhưng không phải tất cả đều được đóng gói trong từng archive.

## Cách refresh tài liệu nền

Từ thư mục gốc repository:

```powershell
.\scripts\paper\render_paper_assets.ps1
```

Lệnh trên cập nhật bảng/figure trong `docs/paper/`; nó không tự sinh ground truth, gap table chi tiết hoặc GeoTIFF mask. Chi tiết các bước cần bổ sung nằm trong kế hoạch validation.

Để sinh lại các bảng có thể trích xuất từ archive hiện có:

```powershell
py scripts/paper/build_other_evidence.py
```
