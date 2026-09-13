# Phương án nâng cấp source để bài báo có tính ứng dụng cao

## Kết luận ngắn

Source hiện tại đủ để viết một bài theo hướng **mô tả và chứng minh hành vi của quy trình**, nhưng **chưa đủ để viết bài thực nghiệm khẳng định độ chính xác hoặc biến động đường bờ**. Điểm mạnh là pipeline đã có lõi AWEI_sh, lọc mây, đường tham chiếu thời gian, chuẩn hóa thủy triều, DEM, các safeguard hình học và metadata khá chi tiết. Khoảng thiếu quyết định là dữ liệu kiểm chứng độc lập, chuỗi nhiều thời điểm, baseline được chạy thống nhất, mô hình bất định và lớp ứng dụng cho dân cư/tài sản.

Hướng nâng cấp nên chọn là:

> **Từ trích xuất đường nước ở một ảnh sang hệ thống sàng lọc rủi ro ven biển có kiểm chứng: chuỗi đường bờ cùng datum, phân tích theo transect, và ưu tiên can thiệp dựa trên phơi lộ dân cư/tài sản.**

Đây là hướng khác biệt hơn so với việc chỉ lặp lại một nghiên cứu CoastSat dài hạn ở Đà Nẵng.

## 1. Đánh giá source hiện tại

### Những phần đã đủ tốt để phát triển thành đóng góp phương pháp

- Tải Sentinel-2 L2A từ STAC/COG và đưa về cùng AOI, grid, CRS.
- Tạo NDWI, MNDWI và trường điểm liên tục qua hàm sigmoid.
- Dùng AWEI_sh làm lõi, sigmoid chỉ là biểu diễn evidence bounded cho interface contour, và DEM để giảm nhầm bóng núi.
- Phân biệt mây/nodata với đất quan sát rõ, nhờ đó tránh coi vùng thiếu dữ liệu là đất.
- Trích contour dưới pixel, lọc topology và hậu xử lý hình học.
- Dùng ảnh tham chiếu rõ hơn để bổ sung khoảng khuyết nhưng có kiểm tra neo quan sát, mây, cầu nối, detour và reference-shape guard.
- Chuẩn hóa đường tham chiếu về mực nước ảnh mục tiêu trước khi bổ sung.
- Hiệu chỉnh đường cuối về datum chung theo pháp tuyến từng đỉnh và độ dốc cục bộ robust.
- Lưu nguồn triều, datum, số đỉnh dịch/bỏ qua, độ dịch trung bình/cực đại, slope và cờ hình học.
- Đã có code baseline NDWI/MNDWI/AWEI và metric theo transect, dù chưa được nối vào CLI sản xuất.

### Những phần chưa đủ cho một bài thực nghiệm mạnh

1. Chỉ có một lần chạy target-reference trong output hiện tại.
2. Không có đường bờ khảo sát độc lập nên chưa có bias, MAE, RMSE thật.
3. Open-Meteo Marine được metadata đánh dấu chất lượng `medium`; datum ven bờ chưa được đối soát bằng trạm địa phương.
4. Copernicus DEM 30 m có thể không mô tả đúng mặt cắt bãi triều và công trình.
5. Chưa có wave setup/runup trong phép sửa vị trí.
6. Baseline đã viết nhưng pipeline hiện tại không chạy/báo cáo chúng trong cùng giao thức.
7. Chưa có batch time series, rate theo transect và confidence interval.
8. Chưa có dân số, công trình, đường giao thông hoặc lớp ưu tiên quản lý.

Vì vậy, các con số `14 -> 1 đoạn`, `mean shift = 24.70 m`, `max shift = 105.17 m` chỉ là **diagnostic về topology và độ lớn phép hiệu chỉnh**, không phải độ chính xác.

## 2. Bài học rút ra từ bài Nature Communications đính kèm

Bài Li et al. (2024), *Green spaces provide substantial but unequal urban cooling globally*, có bốn lựa chọn thiết kế rất đáng chuyển sang bài đường bờ:

### 2.1 Tách đại lượng vật lý khỏi tác động đến con người

Bài báo không dừng ở NDVI hay nhiệt độ. Họ tách:

- cooling efficiency: chất lượng/hiệu quả vật lý;
- cooling capacity: mức làm mát tổng hợp của hạ tầng xanh;
- cooling benefit: lợi ích có trọng số theo nơi dân cư sinh sống.

Tương ứng với bài đường bờ, nên tách:

- **extraction quality/confidence**: độ tin cậy của đường bờ viễn thám;
- **physical shoreline hazard**: tốc độ lùi, retreat cực đoan và tính dai dẳng;
- **population/asset exposure**: người và tài sản nằm trong vùng có khả năng bị ảnh hưởng;
- **intervention priority**: thứ hạng ưu tiên, nhưng luôn công bố các thành phần riêng.

### 2.2 Phân tầng theo vùng có cơ chế tương đồng

Bài làm mát ước lượng riêng theo local climate zone để không trộn các môi trường đô thị rất khác nhau. Bài đường bờ nên phân tầng thành bãi cát hở, bãi trong vịnh, mũi đá/dốc, bờ kè-cảng và cửa sông. Không nên dùng cùng một slope model hoặc cùng kỳ vọng sai số cho mọi lớp.

### 2.3 Kiểm tra độ bền ở nhiều thang và nhiều giả định

Bài tham khảo lặp phân tích ở 100 m và 1 km, một năm và trung bình ba năm, nhiều bán kính tiếp cận, nhiều cách chọn mốc NDVI. Bài đường bờ nên lặp theo:

- Sentinel-2 so với Sentinel-2 + Landsat;
- cửa sổ thời gian một mùa, một năm và nhiều năm;
- trạm triều, FES/pyTMD và API sàng lọc;
- slope hằng, slope DEM và slope khảo sát;
- tide-only và tide + wave setup;
- khoảng cách exposure 100/300/500 m;
- reference date khác nhau và leave-one-reference-out.

### 2.4 Chạy kịch bản có ý nghĩa quản lý

Bài tham khảo không chỉ mô tả hiện trạng mà còn ước lượng tiềm năng khi tăng số lượng/chất lượng cây xanh. Bài đường bờ có thể chạy các kịch bản minh bạch: không can thiệp, setback khác nhau, nuôi bãi/khôi phục cồn cát, buffer tự nhiên, hoặc bảo vệ công trình chọn lọc. Viễn thám tạo bằng chứng đầu vào; quyết định cuối vẫn cần mô hình trầm tích, kỹ thuật, sinh thái, kinh tế và tham vấn cộng đồng.

Nguồn bài: https://doi.org/10.1038/s41467-024-51355-0

## 3. Định vị bài báo để tránh trùng lặp

Một bài năm 2025 đã dùng CoastSat để phân tích đường bờ Đà Nẵng giai đoạn 2004-2024 và báo cáo xu thế lùi/bồi theo transect. Vì vậy, chỉ thêm nhiều ảnh rồi tính EPR/LRR sẽ khó tạo khác biệt.

Định vị phù hợp hơn là:

> **Một phương pháp cloud-robust và tide-normalized được kiểm chứng cục bộ, đánh giá bằng ablation, sau đó chứng minh giá trị quản lý qua exposure và confidence.**

Ba điểm mới phải được đo, không chỉ mô tả:

1. temporal guide có tăng coverage trong vùng mây mà không làm tăng MAE hay không;
2. reference-to-target tide normalization có giảm bias/variance so với temporal fill không chuẩn hóa hay không;
3. bản đồ ưu tiên thay đổi thế nào khi thêm dân cư/tài sản và evidence confidence vào physical retreat.

Nghiên cứu Đà Nẵng liên quan: https://doi.org/10.26459/hueunijns.v134i1S-3.7938

## 4. Kiến trúc code đề xuất

Không nên sửa ngay vào `orchestrator.py` vốn đã rất lớn. Tạo các module độc lập, có data contract rõ ràng.

```text
src/
|-- timeseries/
|   |-- catalog.py              # scene manifest, acceptance/rejection reasons
|   |-- batch_runner.py         # run many dates reproducibly
|   `-- reference_policy.py     # choose guides without temporal leakage
|-- forcing/
|   |-- water_level.py          # harmonize gauge/FES/API and vertical datum
|   `-- wave_setup.py           # optional, testable setup correction
|-- evaluation/
|   |-- benchmark_runner.py     # all baselines on identical inputs
|   |-- survey_ingest.py        # RTK/UAV/LiDAR reference shoreline contract
|   |-- uncertainty.py          # propagate and summarize error components
|   `-- reports.py              # tidy CSV/JSON/figures with confidence intervals
|-- analysis/
|   |-- shoreline_timeseries.py # transect-date matrix
|   |-- change_rates.py         # NSM, SCE, EPR, LRR, block bootstrap
|   `-- coastal_zones.py        # sandy/rocky/engineered/estuary strata
`-- risk/
    |-- exposure.py             # population/buildings/roads in setback buffers
    |-- priority.py             # separate H, E, V, C and optional composite
    `-- scenarios.py            # setback/intervention scenarios
```

### Data contract tối thiểu cho một shoreline observation

Mỗi đường bờ theo ngày nên có:

```json
{
  "scene_id": "...",
  "acquired_at": "...",
  "shoreline_proxy": "instantaneous waterline corrected to MSL",
  "geometry_path": "...",
  "crs": "EPSG:32648",
  "water_level_m": 0.0,
  "water_level_datum": "...",
  "water_level_source": "gauge|FES|pyTMD|api",
  "wave_setup_m": null,
  "slope_source": "survey|DEM|time-series estimate",
  "valid_transect_fraction": 0.0,
  "positional_uncertainty_m": null,
  "quality_flags": []
}
```

Nếu datum hoặc proxy không rõ, observation không được đi vào phân tích biến động tuyệt đối.

## 5. Lộ trình nâng cấp theo thứ tự ưu tiên

### P0 — Khóa tính tái lập và validation contract

Mục tiêu: trước khi thêm tính năng, bảo đảm mọi lần chạy có scene manifest, config snapshot, vector shoreline và log lý do loại ảnh.

Việc cần làm:

- nối GeoJSON/GPKG output vào production pipeline;
- ghi affine transform, CRS, source URL/checksum và phiên bản code;
- thêm loader cho RTK/UAV/LiDAR reference;
- tạo test fixture nhỏ cho một bãi cát và một đoạn bờ kè;
- phân biệt rõ instantaneous waterline, MSL contour, vegetation line và wet/dry line.

Điều kiện hoàn thành: có thể tái chạy một ngày và thu được cùng manifest, shoreline và metric trong sai số số học cho phép.

### P1 — Benchmark runner và ablation

Mục tiêu: chạy mọi phương pháp trên cùng scene/transect/ground truth.

Ma trận tối thiểu:

| ID | Cấu hình |
|---|---|
| B1 | NDWI-Otsu |
| B2 | MNDWI-Otsu |
| B3 | AWEI-Otsu |
| A1 | AWEI_sh score-only |
| A2 | AWEI_sh + temporal guide, không chuẩn hóa reference tide |
| A3 | AWEI_sh + tide-normalized temporal guide |
| A4 | A3 + final datum correction và safeguard đầy đủ |

Metric: coverage, signed bias, median absolute error, MAE, RMSE, STD, within 10/20/30 m, segment count; bootstrap 95% CI theo ngày và transect.

Điều kiện hoàn thành: không có metric nào dùng consensus nội bộ làm ground truth.

### P2 — Chuỗi nhiều thời điểm và bất định

Mục tiêu: tạo ma trận `transect x acquisition date` có cùng datum và quality flags.

Việc cần làm:

- batch STAC search với rule nhận/loại ảnh cố định;
- chọn reference không làm rò rỉ xu thế; ưu tiên reference gần, rõ, và leave-one-reference-out;
- tính NSM, SCE, EPR, LRR và CI;
- block bootstrap theo thời gian;
- truyền bất định từ water level, slope, georegistration, delineation và survey;
- thêm spatial map của số quan sát và median uncertainty.

Điều kiện hoàn thành: mỗi tốc độ lùi/bồi đi kèm số quan sát, CI và quality class.

### P3 — Water level và wave setup có kiểm định

Mục tiêu: biến correction từ diagnostic thành thành phần được đánh giá.

Việc cần làm:

- ingest CSV trạm triều với metadata datum bắt buộc;
- thêm FES/pyTMD adapter có cache và provenance;
- thêm wave setup dạng tùy chọn, không bật mặc định;
- ablation raw, tide-only, tide+setup;
- kiểm tra riêng theo coastal class.

Điều kiện hoàn thành: correction chỉ được giữ nếu cải thiện hoặc không làm xấu metric ngoài mẫu; nếu tác động hỗn hợp, báo cáo theo lớp bờ.

### P4 — Exposure và sản phẩm ưu tiên

Mục tiêu: tạo đầu ra người quản lý có thể dùng nhưng vẫn audit được.

Lớp đầu vào tối thiểu:

- population grid hoặc dữ liệu dân số phường/xã;
- building footprints và loại sử dụng nếu có;
- đường giao thông, khách sạn/khu du lịch, trường, bệnh viện, utilities;
- công trình bảo vệ bờ và bề rộng bãi;
- ranh management segments.

Đầu ra:

- `hazard.gpkg`: trend và retreat extreme;
- `exposure.gpkg`: dân số/tài sản theo buffer;
- `confidence.gpkg`: validation, coverage, input quality;
- `priority.gpkg`: thành phần và score có version;
- dashboard lọc theo coastal class, scenario và confidence.

Điều kiện hoàn thành: dashboard cho phép tắt composite và xem riêng từng thành phần H, E, V, C.

## 6. Thiết kế nghiên cứu tối thiểu có thể công bố

### Số liệu

- Ít nhất 2-3 năm Sentinel-2 với nhiều mùa; tốt hơn là 5 năm.
- Tối thiểu 20-30 ngày usable sau quality control; nhiều hơn nếu tính trend.
- 3-5 chiến dịch khảo sát phân bố qua mùa/mực nước; lý tưởng là đồng thời với ảnh.
- Transect cách nhau 50-100 m trên bãi cát; tách riêng bờ đá, kè và cửa sông.
- Tối thiểu một tide gauge hoặc mô hình triều được kiểm chứng cục bộ.
- Wave hindcast/buoy để test setup.

### Cách chia dữ liệu

- Không chia ngẫu nhiên pixel vì gây spatial leakage.
- Chia theo ngày và đoạn bờ.
- Reference image dùng để fill không được đồng thời đóng vai ground truth.
- Giữ một mùa hoặc một coastal segment hoàn toàn ngoài quá trình tinh chỉnh tham số.

### Thống kê

- Báo cáo median/IQR cùng mean/SD khi error lệch.
- Bootstrap theo block ngày và đoạn bờ.
- So sánh paired trên cùng transect-date.
- Hiệu chỉnh multiple testing nếu kiểm định nhiều coastal class/ablation.
- Kiểm tra spatial autocorrelation của residual; nếu còn mạnh, dùng spatial block hoặc mô hình phù hợp.

## 7. Các metric ứng dụng đề xuất

### 7.1 Physical hazard

Cho đoạn bờ $j$:

$$
H_j = w_1\,R^-_j + w_2\,F^{extreme}_j + w_3\,P_j,
$$

trong đó $R^-_j$ là tốc độ lùi robust, $F^{extreme}_j$ là tần suất retreat cực đoan và $P_j$ là độ dai dẳng. Chuẩn hóa và công bố từng thành phần.

### 7.2 Exposure

$$
E_j(d,t)=\sum_{i \in buffer(j,d,t)} population_i
$$

hoặc tổng/giá trị tài sản trong buffer kịch bản. Cần báo cáo nhiều khoảng cách $d$ thay vì chọn một ngưỡng duy nhất.

### 7.3 Evidence confidence

Confidence nên giảm khi MAE lớn, ít ngày hợp lệ, tide source yếu, slope không chắc hoặc reference supplement chiếm tỷ lệ cao. Không dùng confidence để “che” lỗi; dùng nó để lọc và ưu tiên kiểm chứng.

### 7.4 Priority

Có thể dùng $Priority = H \times E \times V \times C$, nhưng phải giữ bốn raster/vector riêng. Làm sensitivity ranking khi thay đổi trọng số và công bố độ ổn định thứ hạng.

## 8. Hình và bảng cần bổ sung sau khi nâng cấp

Các Figure 1-6 hiện đã được script render bằng tiếng Anh. Trước khi submit cần thêm:

- Figure 7: box/violin error cho từng baseline và ablation, chia coastal class.
- Figure 8: time series và trend theo transect với CI, observation coverage.
- Figure 9: hazard, exposure, confidence và priority maps đặt cạnh nhau.
- Figure 10: scenario curves/setback và số người/tài sản giảm phơi lộ.
- Supplement: failure cases, leave-one-reference-out, tide/slope/wave setup sensitivity.

## 9. Quy tắc claim để tránh bị phản biện

Được phép viết ngay:

- pipeline đã tạo hai ứng viên và chọn temporal-guided output;
- số đoạn giảm từ 14 xuống 1 trong lần chạy hiện tại;
- metadata ghi các mức triều, độ dịch và nguồn dữ liệu;
- correction dùng pháp tuyến cục bộ và slope robust.

Chưa được viết khi chưa chạy validation:

- “độ chính xác cao”;
- “tốt hơn CoastSat/NDWI/MNDWI/AWEI”;
- “phát hiện xói lở/bồi tụ” từ hai ngày hiện tại;
- “phù hợp vận hành”;
- “sai số dưới pixel” chỉ vì có upsampling;
- “wave/tide corrected accurately” khi chưa đối soát datum và survey.

## 10. Kết quả ưu tiên thực hiện tiếp theo

Nếu chỉ đủ nguồn lực cho một bước, hãy làm **P0 + P1 trên một đoạn bãi cát có RTK/UAV**. Đây là bằng chứng giá trị nhất cho bài báo. Thêm nhiều sơ đồ, nhiều chỉ số hoặc một risk score sẽ không bù được việc thiếu ground truth.

Sau khi có validation, bước có giá trị ứng dụng cao nhất là **P2 + P4**: chuỗi đường bờ theo transect và bản đồ phơi lộ dân cư/tài sản có confidence. Đây là phần chuyển bài từ “một thuật toán trích xuất” thành “một công cụ hỗ trợ quyết định ven biển”.

## Tài liệu chính đã dùng để đề xuất

- Li et al. (2024), urban green cooling: https://doi.org/10.1038/s41467-024-51355-0
- Vos et al. (2023), shoreline algorithm benchmark: https://doi.org/10.1038/s43247-023-01001-2
- Vos et al. (2020), beach slope and tidal correction: https://doi.org/10.1029/2020GL088365
- Castelle et al. (2021), tide/wave/runup uncertainty: https://doi.org/10.1016/j.geomorph.2021.107707
- Nguyen et al. (2025), Da Nang CoastSat study: https://doi.org/10.26459/hueunijns.v134i1S-3.7938
