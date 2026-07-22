# Table 4. Baseline and literature comparison protocol

| Method | Spectral/shoreline strategy | Cloud strategy | Water-level correction | Repository status | Required comparison output |
| --- | --- | --- | --- | --- | --- |
| NDWI-Otsu | NDWI threshold + binary contour | Clear-pixel mask only | None | Implemented as baseline; not reported by current CLI run | Bias, MAE, RMSE, coverage, segment count |
| MNDWI-Otsu | MNDWI threshold + binary contour | Clear-pixel mask only | None | Implemented as baseline; not reported by current CLI run | Same standardized transects and ground truth |
| AWEI-Otsu | AWEI_nsh threshold + binary contour | Clear-pixel mask only | None | Implemented as baseline; not reported by current CLI run | Same standardized transects and ground truth |
| Probability only | Continuous MNDWI-led probability + sub-pixel contour | Masked topology fill; no temporal completion | Final datum correction | Executed in current run | Ablation against the full pipeline |
| Proposed full pipeline | Probability + topology + temporal guide + refinement | Tide-normalized temporal supplementation | Reference-to-target and final common datum | Executed in current run | Primary result with confidence intervals |
| CoastSat | Supervised/thresholded multispectral shoreline toolkit | Scene filtering and classification workflow | Transect-based tide correction | External literature comparator; not run | Run on identical scenes or state as contextual literature only |

Do not populate accuracy cells from unrelated sites. All numeric method comparisons must use identical scenes, shoreline proxies, transects, water-level data, and validation dates.
