# Chạy tuần tự nhiều case và tạo output cho paper

## 1. Chuẩn bị môi trường

Từ thư mục gốc repository:

```powershell
.\scripts\setup_environment.ps1
.\.venv\Scripts\Activate.ps1
```

Nếu chưa có credential, script sẽ tạo `.env.copernicus` từ file mẫu. Cần điền thông tin CDSE trước khi truy vấn Sentinel-2. AOI có thể đặt trong `PIPELINE_AOI_GEOJSON` của `.env.copernicus`.

## 2. Manifest case

Danh sách mặc định nằm tại [`batch_cases_2026.csv`](batch_cases_2026.csv):

```csv
case_id,target_date,reference_date
case_A,2026-03-17,2026-03-02
case_B,2026-03-22,2026-03-02
case_C,2026-04-16,2026-03-02
case_D,2026-05-06,2026-03-02
```

Có thể thêm bao nhiêu dòng tùy ý. Mỗi `case_id` phải duy nhất; mỗi case được chạy tuần tự và ghi vào thư mục riêng.

## 3. Chạy 4 case

```powershell
py scripts/run_batch_pipeline.py `
  --manifest docs/paper/other/batch_cases_2026.csv `
  --output-root data/output_batch `
  --resume `
  --continue-on-error
```

Nếu muốn dùng Python trong virtual environment, thay `py` bằng `\.venv\Scripts\python.exe`.

Kiểm tra lệnh trước khi chạy thật:

```powershell
py scripts/run_batch_pipeline.py --dry-run
```

## 4. Cấu trúc output mỗi case

Mỗi case thành công có:

- `postprocessing/png/`: RGB, AWEI, water-score, đường bờ trước/sau và biểu đồ thủy triều;
- `postprocessing/json/`: metadata từng method, lựa chọn cuối, cấu hình và `run_manifest.json`;
- `postprocessing/geojson/`: đường bờ observed và final trong CRS của target;
- `postprocessing/raster/`: AWEI, water-score, clear/nodata/valid mask, land mask, DEM và slope nếu có;
- `demo/shoreline_pipeline_demo.html`: dashboard;
- `postprocessing/logs/run_water_detection.log`: log riêng của case.

Summary toàn batch:

- `data/output_batch/batch_summary.csv`;
- `data/output_batch/batch_summary.json`.

Batch runner chỉ báo `success` khi process kết thúc thành công và các artifact cốt lõi của case đều tồn tại. `--resume` chỉ bỏ qua case đã đạt điều kiện này.

Batch dùng cache chung cho reference tại `data/cache/temporal_reference`, vì vậy reference date giống nhau không bị tải và xử lý lại ở cả bốn case. Timeout HTTP của GDAL có thể điều chỉnh bằng `GDAL_HTTP_CONNECTTIMEOUT`, `GDAL_HTTP_TIMEOUT`, `GDAL_HTTP_LOW_SPEED_LIMIT` và `GDAL_HTTP_LOW_SPEED_TIME` trong `.env.copernicus`.

## 5. Render paper từ batch output

Sau khi có ít nhất bốn case:

```powershell
py scripts/paper/render_paper_assets.py `
  --cases-root data/output_batch `
  --current-root data/output_batch/case_D
py scripts/paper/render_paper_preview.py
```

`--current-root` là case dùng làm nguồn cho bảng “current run”; các figure multi-case lấy từ `--cases-root`.

Không dùng các chẩn đoán continuity/tide trong batch như accuracy nếu chưa có ground truth độc lập.
