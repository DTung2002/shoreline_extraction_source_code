# Kiểm thử tổng hợp hiệu chỉnh thủy triều

Tài liệu này bổ sung bằng chứng có thể tái lập từ `src/pipeline/test_tidal_correction.py` trong trường hợp chưa có dữ liệu thực tế độc lập. Đây là kiểm thử cơ chế hiệu chỉnh trên DEM tổng hợp, không phải chỉ số độ chính xác của đường bờ ngoài thực địa.

## Cấu hình kiểm thử

- DEM tổng hợp kích thước `160 x 240`.
- Đường bờ tổng hợp gồm `120` đỉnh.
- Kích thước pixel mô phỏng: `10 m`.
- Mực nước nguồn `-0.3 m`, chuyển đến mực nước cảnh đích `0.6 m`, sau đó chuẩn hóa về mốc chung `0.0 m`.
- Công thức trong source: `horizontal_shift_m = (source_level_m - target_level_m) / local_slope_rise_run`.
- Giới hạn dịch chuyển cấu hình: `250 m`; cả hai giai đoạn đều có làm trơn hồ sơ dịch chuyển.

## Kết quả do code ghi nhận

| Giai đoạn | Delta mực nước | Điểm dịch chuyển | Bỏ qua | Bị giới hạn | Dịch chuyển trung bình/tối đa |
| --- | ---: | ---: | ---: | ---: | ---: |
| Reference → target tide | `-0.9 m` | 120 | 0 | 0 | `90.0 / 90.0 m` |
| Target tide → common datum | `+0.6 m` | 120 | 0 | 0 | `60.0 / 60.0 m` |

Độ dốc cục bộ trung bình được ghi nhận xấp xỉ `0.8%`; hình học được đánh dấu tương thích và không có điểm bị bỏ qua hoặc cắt theo giới hạn `250 m`.

## Tái lập

Từ thư mục gốc repository:

```powershell
py -m src.pipeline.test_tidal_correction
py scripts/paper/build_other_evidence.py
```

Kết quả gốc:

- [`tidal_correction_report.json`](../../../data/output/tidal_test/tidal_correction_report.json)
- [`synthetic_tidal_correction.png`](../../../data/output/tidal_test/synthetic_tidal_correction.png)

Bản sao phục vụ bảng supplement:

- [`synthetic_tidal_test_summary.json`](generated/synthetic_tidal_test_summary.json)
- [`synthetic_tidal_test_summary.csv`](generated/synthetic_tidal_test_summary.csv)

## Giới hạn diễn giải

Kiểm thử này chỉ xác nhận rằng hàm hiệu chỉnh có thể thực hiện hai phép chuẩn hóa trên dữ liệu tổng hợp và ghi lại các chẩn đoán tương ứng. Nó không thay thế ground truth, không chứng minh sai số vị trí, tỷ lệ phục hồi gap, độ đúng của DEM/thủy triều hoặc độ chính xác của đường bờ trên bốn cảnh Sentinel-2.
