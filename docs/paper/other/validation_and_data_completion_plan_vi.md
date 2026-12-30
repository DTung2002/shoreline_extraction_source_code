# Trạng thái cập nhật 17/09/2026

Đã bổ sung runner synthetic benchmark, ablation/sensitivity, runtime trace
cho temporal guide và replay per-gap/per-segment trên bốn archive A--D. Các
artifact replay nằm tại `output/runtime_provenance_guide_2026/`. Đây là bằng
chứng thực thi code từ raster đã lưu; không phải khảo sát độc lập và không
thể thay thế control points, số liệu mực nước địa phương hoặc baseline ngoài.

Các mục còn khóa vì thiếu dữ liệu/ứng dụng đầu vào được ghi trong
`output/validation_gate_status_2026.md` và các schema trống ở
`validation_inputs/`.

# Kế hoạch hoàn thiện dữ liệu và kiểm chứng

Tài liệu này chuyển yêu cầu bổ sung thành các đầu ra cụ thể. Mục tiêu là để lần chạy tiếp theo có thể đóng gói thành một ZIP tái lập được, không phải chỉ có ảnh minh họa.

## 1. Gói tối thiểu cho mỗi case

```text
case_A/
├── scene_manifest.json
├── inputs/
│   ├── target_rgb.png
│   ├── reference_rgb.png
│   ├── cloud_mask.tif
│   ├── nodata_mask.tif
│   ├── valid_observation_mask.tif
│   ├── dem_resampled.tif
│   └── slope_rise_run.tif
├── geometries/
│   ├── observed.geojson
│   ├── reconstructed.geojson
│   └── final.geojson
├── metrics/
│   ├── gap_metrics.csv
│   ├── slope_statistics.csv
│   ├── displacement_statistics.csv
│   └── run_summary.json
├── diagnostics/
│   ├── method_metadata.json
│   ├── selection.json
│   └── run.log
└── figures/
    └── source_png/
```

Trong đó `case_id` phải giữ cố định A--D; mọi bảng phải dùng UTC, mét và CRS ghi trong `scene_manifest.json`.

## 2. Trường bắt buộc cần thêm vào output

### Scene manifest

```text
case_id
target_scene_id
reference_scene_id
target_acquired_at_utc
reference_acquired_at_utc
target_cloud_cover_pct
target_aoi_clear_pct
reference_aoi_clear_pct
crs
raster_width
raster_height
affine_transform
aoi_geojson
stac_api
tide_source
tide_request_timestamp_utc
tide_reference_datum
tide_value_m
tide_quality
dem_path_or_tile
code_commit
environment_file
```

`affine_transform` và CRS cần lấy trực tiếp từ raster profile, không chỉ lấy từ log.

### Gap metrics

Mỗi dòng là một gap ứng viên, không phải một tổng hợp của cả case:

```text
case_id,gap_id,candidate,accepted,cause,gap_length_m,
endpoint_distance_m,cloud_overlap_ratio,reference_date,
reference_segment_id,reference_segment_length_m,rejection_reason,
geometry_wkt_or_geojson
```

`cause` nên dùng vocabulary cố định: `cloud`, `nodata`, `shadow`, `mixed`, `other`. Nếu source không phân biệt được cloud và shadow ở mức gap thì ghi `mixed/unknown`, không tự gán `shadow`.

### Geometry provenance

Mỗi segment hoặc vertex cần có tối thiểu:

```text
case_id,segment_id,source_class,source_scene_id,
normalization_stage,smoothed,snapped,accepted
```

`source_class` chỉ nhận `OBSERVED`, `RECONSTRUCTED`, `SMOOTHED`, `SNAPPED`, `NORMALIZED`. Nếu một đoạn trải qua nhiều bước, giữ `source_class` ban đầu và lưu các bước sau trong các cột boolean/stage; không dùng một nhãn duy nhất để che mất lịch sử.

## 3. Các thay đổi code cần thực hiện trước khi tuyên bố đã đáp ứng yêu cầu

1. Mở rộng `save_method_artifacts()` để xuất GeoJSON/GPKG cho observed, reconstructed và final lines.
2. Xuất cloud, nodata, valid-observation, DEM và slope bằng GeoTIFF với profile/CRS của target.
3. Đưa `scene_id`, acquisition time, CRS, affine transform và scene-center vào method metadata thay vì chỉ ghi trong log.
4. Trong temporal guide, tạo một record cho từng supplement/bridge với endpoint, bridge length, cloud ratio, reference segment và lý do loại.
5. Lưu provenance khi merge line; không cố phục hồi `f_target`/`f_ref` từ số segment hoặc số vertex aggregate.
6. Thêm exporter thống kê slope và displacement theo case: P5, median, mean, P95, max, tỷ lệ áp slope floor và tỷ lệ chạm shift cap.
7. Thêm experiment runner cho ablation và lưu cùng một scene/input manifest cho mọi configuration.
8. Lưu STAC candidate list và tide API request/response đã loại bỏ thông tin nhạy cảm.

## 4. Kiểm chứng ưu tiên

### Mức 1: tái lập và provenance

- Chạy lại bốn ngày với cùng reference 02/03/2026.
- Kiểm tra grid target/reference: shape, CRS, affine transform.
- Kiểm tra `nodata`, `clear`, `valid-observation` không chồng lấn sai.
- Kiểm tra mọi vertex `OBSERVED` nằm ngoài cloud/nodata và mọi vertex `RECONSTRUCTED` có reference support.
- Kiểm tra output GeoJSON đọc lại được bằng CRS đã khai báo.

### Mức 2: gap masking experiment

Dùng một scene ít mây hoặc line quan sát đầy đủ làm pseudo-ground-truth. Che có chủ đích các đoạn theo các kịch bản:

- 10--20% chiều dài;
- 30--40%;
- 50--60%;
- một cloud cắt ngang line;
- nhiều đám mây nhỏ;
- cloud tại đoạn cong/công trình.

Với mỗi kịch bản, lưu mask đã dùng, seed, geometry đầy đủ và kết quả pipeline. Báo cáo coverage, tỷ lệ gap lấp đúng, MAE/P95/Hausdorff và tỷ lệ phần bổ sung đi ra ngoài vùng che.

Pseudo-ground-truth chỉ được dùng để đánh giá khả năng phục hồi dưới mask nhân tạo; không được gọi là khảo sát thực địa.

### Mức 3: ground truth độc lập

Ưu tiên một trong các nguồn sau: RTK-GNSS, UAV, LiDAR hoặc line chuyên gia cùng ngày/định nghĩa shoreline rõ ràng. Bắt buộc kèm thời gian thu thập, CRS, shoreline proxy, sai số dự kiến, vertical datum và chênh thời gian với Sentinel-2.

Chỉ sau bước này mới điền bias, MAE, RMSE, Hausdorff và confidence interval vào bài.

## 5. Ablation tối thiểu

Mọi cấu hình phải dùng cùng target/reference, AOI, grid, tide input, DEM và transects.

| Mã | Cấu hình | Câu hỏi |
| --- | --- | --- |
| M1 | AWEI_sh-only | Index đơn thuần phân mảnh đến mức nào? |
| M2 | AWEI_sh + morphology/topology | Lọc component có tạo khác biệt gì? |
| M3 | M2 + temporal guide, chưa normalize reference | Gap filling tự nó cải thiện gì? |
| M4 | M3 + reference-to-target normalization | Tide normalization ảnh hưởng ra sao? |
| M5 | M4 + final target-to-common-datum | Correction cuối thay đổi kết quả thế nào? |
| M6 | Full pipeline + guards/provenance | Các guard làm giảm lỗi/coverage hay chỉ thay đổi topology? |

Mỗi dòng kết quả cần có số component/segment, tổng chiều dài, số gap candidate/accepted, tỷ lệ reconstructed, coverage, error với validation source và runtime. Không dùng consensus của các spectral baseline làm ground truth.

## 6. Kiểm tra datum và slope

Trước khi diễn giải khoảng dịch 17.83--21.76 m (mean) và 77.45--105.17 m (max) của bốn case, cần xác nhận:

- `sea_level_height_msl` và DEM cùng hệ cao độ hay chỉ cùng tên MSL;
- mức `target_datum_m=0.0` có ý nghĩa địa vật lý hay chỉ là cấu hình;
- DEM đã resample từ tile nào, nodata xử lý ra sao;
- slope là rise/run hay độ, và có thống nhất khi tính shift;
- số vertex dùng slope floor 1% và số vertex bị giới hạn 250 m.

Nếu chưa chứng minh được tương thích datum, dùng thuật ngữ `internal model-based normalization` và tách nó khỏi accuracy correction.

## 7. Tiêu chí khóa bản thảo

Chỉ chuyển từ “demonstration” sang bài báo định lượng khi tất cả điều kiện sau đạt:

- có ít nhất một nguồn validation độc lập hoặc một masking experiment được mô tả đầy đủ;
- có observed/reconstructed/final geometry và gap table per-case;
- có bias, MAE, RMSE, coverage và P95 theo cùng transects;
- ablation chạy trên cùng input;
- mọi figure chỉ rõ observed, modeled diagnostic hay scenario;
- code commit, config, scene list, log, mask, vector và raster đầu vào được đóng gói.
