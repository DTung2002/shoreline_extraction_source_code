# Rà soát bộ hình và nội dung paper

## Kết luận nhanh

Bộ hình hiện tại đã đủ để bắt đầu soạn một paper dạng **four-case workflow demonstration**. Nội dung của Fig. 1–5 và Fig. 7 khớp với bốn thư mục output archive và không còn phụ thuộc vào một “latest active run” duy nhất. Tuy nhiên, bộ dữ liệu hiện tại chưa đủ để gọi là validation/accuracy paper.

Khuyến nghị khi đưa vào bản paper chính:

- Giữ Fig. 1–5 trong main text.
- Dùng Fig. 7 làm supplementary hoặc gộp với Fig. 3 nếu số trang bị giới hạn; Fig. 3 hiện trình bày RGB, mask evidence, temporal guidance và final shoreline phân màu theo nguồn hình học ở cả bốn case.
- Chỉ dùng Fig. 6 ở phần outlook/future work vì đây là framework đề xuất, chưa phải kết quả đã triển khai.

## Kiểm tra tính chính xác

| Figure | Nội dung đã kiểm tra | Nguồn kiểm tra | Trạng thái |
| --- | --- | --- | --- |
| Fig. 1 | Bốn target date/scene, cùng reference 2026-03-02, cloud và tide từng case | `asset_manifest.json`, bốn `run_water_detection.log` | Đúng |
| Fig. 2 | Batch strip, target branch chạy ×4, output riêng cho từng case | `render_paper_assets.py`, bốn output root | Đúng ở mức workflow/provenance |
| Fig. 3 | Mỗi case có `target_awei_shoreline_map.png` và `postprocessed_shoreline_map.png` riêng; segment count 13/13/12/19 → 1/1/1/1 | Bốn thư mục `data/output_awei_target_*` | Đúng |
| Fig. 4 | Fragmentation, target/reference tide, final mean/max shift và audit table theo từng date | `postprocessing_selection.json` của bốn case | Đúng |
| Fig. 5 | Δtide, reference normalization, local slope và final correction theo case; marker A–D là diagnostics | `tidal_summary` và metadata correction | Đúng, không phải accuracy |
| Fig. 6 | Framework hazard–exposure–priority | Nội dung đề xuất | Đúng nếu ghi rõ proposed/future work |
| Fig. 7 | Final selected shoreline của bốn target scene | `postprocessed_shoreline_map.png` của bốn case | Đúng, nhưng có phần trùng Fig. 3 |

Các giá trị cốt lõi đang dùng:

| Case | Target date | Target/reference tide (m) | Δtide (m) | AWEI-only → selected |
| --- | --- | ---: | ---: | ---: |
| A | 2026-03-17 | 0.942 / 0.924 | 0.018 | 13 → 1 |
| B | 2026-03-22 | 1.052 / 0.924 | 0.128 | 13 → 1 |
| C | 2026-04-16 | 0.775 / 0.924 | 0.149 | 12 → 1 |
| D | 2026-05-06 | 0.992 / 0.924 | 0.068 | 19 → 1 |

## Cách diễn giải an toàn

Nên dùng các cụm:

- “four independent archived executions”;
- “workflow reproducibility”;
- “fragmentation/continuity diagnostic”;
- “modeled tidal-correction magnitude”;
- “selected connected output”.

Chưa nên dùng:

- accuracy, error, validated, improved positional accuracy;
- erosion/accretion rate;
- ground-truth shoreline;
- claim rằng temporal guide làm giảm MAE.

Lý do: bốn case dùng chung một reference date, water level lấy từ marine model quality `medium`, chưa có shoreline survey đồng thời và chưa có transect benchmark độc lập.

## Thứ tự soạn paper đề nghị

1. Dùng `ieee_content_draft_en.md` làm phần thân ngắn.
2. Chèn Fig. 1–2 vào Study Area/Method.
3. Chèn Fig. 3–5 và Table 5 vào Results and Discussion.
4. Đưa Fig. 6 vào Future Work/Operational extension, có nhãn `PROPOSED`.
5. Đưa Fig. 7 vào Supplementary nếu Fig. 3 đã đủ bản đồ final.
6. Chỉ sau khi có survey, local tide datum và transect metrics mới mở rộng sang accuracy paper.
