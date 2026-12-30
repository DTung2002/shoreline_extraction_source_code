# Ma trận bằng chứng từ source code và archive

## 1. Quy ước trạng thái

| Trạng thái | Ý nghĩa |
| --- | --- |
| `Có` | Có implementation và artifact đủ để trích dẫn hoặc kiểm tra ngay. |
| `Một phần` | Code có tạo/tính trường đó, nhưng artifact hiện tại chưa lưu đầy đủ hoặc chưa có bảng chuẩn hóa. |
| `Chưa có` | Chưa có code/output dữ liệu cần thiết; không được điền số giả vào bài. |

Đối chiếu được thực hiện trên working tree hiện tại. `git status` cho thấy repo có thay đổi chưa commit; vì vậy khi phát hành cần lưu thêm commit hash, environment lock và log của lần chạy cuối.

### Cập nhật 17/09/2026

Temporal guide hiện lưu `gap_decisions` và `segment_provenance` trong runtime
metadata; `save_method_artifacts()` xuất thêm GeoJSON provenance companion.
Bốn archive cũ được replay bằng
`scripts/build_runtime_provenance_audit.py`, với phạm vi và decimation ghi tại
`output/runtime_provenance_status_2026.md`. Các replay này hoàn thiện audit
code-level nhưng không thay thế ground truth, tie points hoặc local datum.

## 2. Đối chiếu theo yêu cầu bổ sung

### A. Kết quả chi tiết của bốn lần chạy

| Hạng mục yêu cầu | Bằng chứng code/output | Trạng thái | Ghi chú sử dụng trong bài |
| --- | --- | --- | --- |
| Target RGB | `save_method_artifacts()` tạo `phase1_aoi_rgb.png`, `target_awei_overview.png` và bản đồ output. | Có | Dùng cho figure/diagnostic, ghi rõ là RGB hiển thị. |
| Reference RGB | Reference được tải và tạo output trong `data/output_reference_before_awei_20260911`; mỗi target archive cũng ghi reference scene/clear ratio trong JSON. | Một phần | Có ảnh reference trong archive reference; chưa có bảng ghép target--reference hoàn chỉnh. |
| AWEI_sh-only và đường sau chọn | JSON `target_awei_metadata.json`, `postprocessed_metadata.json`, `postprocessing_selection.json` và log ghi số segment, cấu hình, tide shift. | Một phần | Có metric topology/shift; archive không lưu line geometry dạng GeoJSON/GPKG/SHP. |
| Cloud/clear mask | `build_clear_mask()`, `build_scl_clear_mask()` và `_build_exclusion_mask()` tạo mask trong memory. | Một phần | JSON chỉ lưu số pixel/tỷ lệ loại trừ; chưa lưu GeoTIFF/PNG mask gốc. |
| Nodata mask | `nodata_mask = (b02 == 0) & (b03 == 0)`. | Một phần | Log hiện ghi nodata = 0.0%; raster mask chưa được xuất. |
| Valid-observation mask | `_valid_observation_mask()` = `clear & ~nodata & finite(score)`. | Một phần | Có thể tái tạo khi có input raster; chưa có raster input/mask trong archive. |
| JSON/log tham số và từng bước | `postprocessed_metadata.json`, `target_awei_metadata.json`, `postprocessing_selection.json`, `run_water_detection.log`. | Có | Dùng làm provenance hiện tại; scene metadata nằm chủ yếu trong log, không nằm trọn trong method JSON. |
| CRS, kích thước lưới, acquisition time, scene ID | Log ghi target scene ID, datetime, `size=2672x1663`, `crs=EPSG:32648`; reference datetime/ID ghi trong metadata guide. | Có | Cần gom lại thành một scene manifest duy nhất khi đóng gói. |
| GeoTIFF/GeoJSON/Shapefile | `save_vector.py` có hàm chuyển pixel coordinates sang GeoDataFrame và ghi file, nhưng `save_method_artifacts()` hiện chỉ gọi PNG/JPG/JSON. | Chưa có trong archive | Đây là khoảng trống xuất bản, không phải thiếu thuật toán chuyển đổi. |

### B. Gap thực tế

| Trường cần có | Code tương ứng | Trạng thái hiện tại |
| --- | --- | --- |
| Phát hiện cloud-interrupting gap | `detect_shoreline_gap_regions()` trong `src/reconstruction/cloud_mask.py`; có dilation, transition seed, region label và endpoint search. | Có ở mức mask/pixel trong memory. |
| `gap_id`, hình học, kích thước | `gap_regions`, `gap_sizes`, `shoreline_endpoints` được trả về bởi detector. | Một phần; chưa xuất bảng/geometry. |
| `cause` Cloud/nodata/shadow | Code phân biệt clear/cloud/nodata nhưng không gán nhãn nguyên nhân cho từng gap; shadow chỉ xuất hiện như một lớp SCL bị block, không có cột cause. | Chưa có |
| `candidate`, `accepted`, `rejection_reason` | Temporal guide hiện lưu record runtime cho bridge/supplement/rejection; replay A--D xuất bảng `runtime_gap_decisions_2026.csv`. | Có ở runtime/replay; archive cũ không có trace lịch sử nguyên bản. |
| `reference_segment_length_m` | Code có reference segments và bridge lengths; bridge event được lưu trong runtime trace. | Có ở runtime; gap region replay có decision nhưng không phải correctness label. |
| `cloud_overlap_ratio`, endpoint distance | Hàm bridge tính cloud ratio, bridge length và endpoint distance; runtime gap/segment exports giữ các trường quyết định tương ứng. | Có ở runtime/replay |
| Gap table A--D | Archive cũ không có file `gap_metrics.csv`; replay hiện có `runtime_gap_decisions_2026.csv` và GeoJSON theo case. | Có replay; không có nhãn đúng/sai độc lập |

Kết luận: source đủ để instrumentation lại bảng gap, nhưng không thể trích ra một bảng per-gap đầy đủ chỉ từ các JSON hiện tại.

### C. Nhãn nguồn gốc của đường bờ cuối

| Yêu cầu | Bằng chứng | Trạng thái |
| --- | --- | --- |
| OBSERVED | Pipeline giữ target score/shoreline và clear-observation anchors; metadata có `clear_observation_anchor`. | Một phần |
| RECONSTRUCTED | Temporal guide và companion GeoJSON lưu source class theo segment; archive cũ được replay riêng. | Có ở runtime/replay; không phải field validation |
| SMOOTHED/SNAPPED/NORMALIZED | Có metadata cho `shoreline_refinement`, `land_boundary_guard`, `tidal_datum_correction`, `reference_tide_normalization`. | Có ở aggregate level |
| Tính `f_target`, `f_ref` | Runtime segment rows có source class và length của segment cuối; chưa phải phân đoạn theo từng vertex sau mọi stage. | Một phần |
| Ba file observed/reconstructed/final | `save_method_artifacts()` ghi final vector và companion provenance; observed/reconstructed độc lập vẫn cần export riêng nếu muốn báo cáo ba lớp. | Một phần |

Không nên gọi toàn bộ `awei_temporal` là OBSERVED. JSON hiện chứng minh output có bổ sung temporal guide, nhưng chưa cho phép tính tỷ lệ chiều dài theo provenance.

### D. Kiểm chứng hình học

| Nguồn/metric | Bằng chứng code | Trạng thái |
| --- | --- | --- |
| Ground truth RTK/UAV/LiDAR/chuyên gia | Không có dataset trong repository. | Chưa có |
| Synthetic tidal correction | `src/pipeline/test_tidal_correction.py` tạo DEM/shoreline tổng hợp và báo cáo shift. | Có, nhưng chỉ kiểm thử tide correction, không phải validation accuracy của extraction/gap filling. |
| Transect intersections | `src/evaluation/transect_metrics.py` có giao tuyến và bias/MAE/RMSE. | Có implementation |
| Geometry metrics | `src/evaluation/geometry_metrics.py` có Hausdorff/Chamfer và các phép đo hình học. | Có implementation |
| Multi-baseline | `src/evaluation/multi_baseline.py` có NDWI/MNDWI/AWEI-Otsu và consensus nội bộ. | Có implementation; không phải ground truth |
| Cloud-masking experiment | Chưa có runner tạo mức che 10--20%, 30--40%, 50--60% và đánh giá với line đầy đủ. | Chưa có |

### E. Chuẩn hóa mực nước, DEM và slope

| Hạng mục | Bằng chứng | Trạng thái |
| --- | --- | --- |
| Tide source/provenance | `src/reconstruction/tide.py` hỗ trợ CSV quan trắc, Open-Meteo Marine, pyTMD, harmonic/static fallback; metadata ghi source, quality, datum và warning. | Có |
| Source thực tế bốn case | Log/JSON ghi `open_meteo_marine`, `source_quality=medium`, `reference_datum=global_mean_sea_level`, `fallback_used=false`. | Có |
| Exact acquisition time/location | Log ghi acquisition time; tide query dùng scene center suy ra từ raster profile. | Có trong log/logic |
| Request/response JSON của API | Không có response payload gốc trong archive. | Chưa có |
| Datum tương thích DEM--tide | Code ghi warning model-limited; không có local gauge/datum transformation độc lập. | Chưa xác minh |
| Ý nghĩa `target_datum_m=0.0` | Là mức cấu hình dùng cho `tidal_datum_correction`, không tự chứng minh một mốc vật lý địa phương. | Có về mặt code; chưa có chứng nhận datum |
| DEM GeoTIFF | Có Copernicus GLO-30 cache dưới `data/dem/cache/`; pipeline resample bằng bilinear về target profile. | Có |
| DEM sau resample/slope raster | `load_dem_data()` và `compute_slope_from_dem()` tạo trong memory. | Một phần; chưa export slope GeoTIFF |
| Slope method/unit | `np.gradient`, rise/run dimensionless; dùng `degrees(arctan(slope))` cho penalty. | Có |
| Robust local slope | Cửa sổ 2 px, percentile 50; floor 1%, cap shift 250 m; metadata ghi số điểm skipped/clipped. | Có |
| Bảng slope P5/median/mean/P95 và shift distribution | Chưa có exporter thống kê theo case. | Chưa có |

### F. Các phiên bản thuật toán/ablation

| Configuration | Bằng chứng | Trạng thái |
| --- | --- | --- |
| AWEI_sh-only | `run_awei_water_detection()` và archive `target_awei_*`. | Có diagnostic |
| Morphological/topology processing | `extract_shoreline()`, `refine_shorelines()`, land support và component pruning. | Có implementation |
| Temporal gap filling | `run_method_suite()` và `_apply_temporal_reference_guide()`. | Có diagnostic full run |
| Reference-to-target normalization | `apply_tidal_level_normalization()` trước temporal supplement. | Có diagnostic full run |
| Target-to-common-datum | `apply_tidal_datum_correction()` sau chọn line. | Có diagnostic full run |
| Sáu/bốn ablation runs cùng input | CLI hiện lưu AWEI và temporal-guided output; các baseline trong `multi_baseline.py` chưa được chạy và ghi thành bảng trong archive. | Chưa có |
| Runtime theo configuration | Không có benchmark timer chuẩn hóa cho từng ablation trong output contract. | Chưa có |

### G. Tiêu chí chọn ảnh reference

| Tiêu chí | Bằng chứng | Trạng thái |
| --- | --- | --- |
| Candidate search | `search_sentinel2_items()` tìm theo AOI/date/cloud limit; log ghi các candidate cùng cloud cover. | Có |
| Selection rule | `select_best_item()` ưu tiên tile phủ >=75% AOI, sau đó cloud cover thấp nhất. | Có |
| Reference thực tế | Cả bốn case chọn `S2C_48PZC_20260302_0_L2A`, clear ratio 99.6767%. | Có |
| Co-registration | `_scene_grids_match()` kiểm shape, CRS và affine transform. | Có ở mức grid |
| Bảng tất cả candidate/rejection | Log có danh sách candidate; không có CSV/JSON bảng chuẩn hóa. | Một phần |
| Sensitivity nhiều reference/leave-one-reference-out | Chưa có runner. | Chưa có |

Khoảng cách 65 ngày không xuất hiện trong bốn archive này; vì vậy source hiện không cung cấp bằng chứng để khẳng định tính bất biến khi reference cách xa 65 ngày.

### H. Thông tin xuất bản và figure gốc

| Hạng mục | Hiện trạng |
| --- | --- |
| Draft/caption/table | Đã có trong `docs/paper/`. |
| Script figure và dữ liệu đầu vào | Có `scripts/paper/render_paper_assets.py` và manifest; nhiều figure hiện được render từ PNG/JSON archive. |
| Template venue, số trang, ngôn ngữ | Không được định nghĩa trong source code. |
| Tên tác giả, affiliation, email, ORCID, funding, code/data policy | Chưa có trong repository. |
| Ảnh vector/raster gốc cho từng case | Có PNG/JPG diagnostic; chưa có đầy đủ GeoJSON/GeoTIFF source layer. |

## 3. Kết luận có thể dùng trong bản thảo hiện tại

Có thể báo cáo chắc chắn:

- workflow dùng AWEI_sh, cloud/nodata masking, topology-constrained contour, temporal reference guide và hai bước tide normalization;
- bốn target scene có scene ID, acquisition timestamp, CRS `EPSG:32648`, cùng reference ngày 02/03/2026;
- AWEI-only có 12--19 segment, temporal-guided output còn 1 segment ở cả bốn case;
- target/reference tide và aggregate horizontal shifts như trong [`run_inventory_2026.csv`](run_inventory_2026.csv);
- các giá trị trên là execution diagnostics, không phải sai số so với shoreline thật.

Chưa được phép khẳng định:

- MAE/RMSE/bias hoặc Hausdorff accuracy của đường bờ;
- tỷ lệ chiều dài observed/reconstructed;
- số gap được lấp đúng;
- pipeline tốt hơn baseline về vị trí;
- độ tin cậy vật lý của `0.0 m` nếu chưa chứng minh datum tương thích với DEM.
