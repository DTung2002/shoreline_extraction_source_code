# Table 4. Baseline and literature comparison protocol

| Method | Spectral/shoreline strategy | Cloud strategy | Water-level correction | Repository status | Required comparison output |
| --- | --- | --- | --- | --- | --- |
| NDWI-Otsu | NDWI threshold + binary contour | Clear-pixel mask only | None | Implemented as baseline; not reported by current CLI run | Bias, MAE, RMSE, coverage, segment count |
| MNDWI-Otsu | MNDWI threshold + binary contour | Clear-pixel mask only | None | Implemented as baseline; not reported by current CLI run | Same standardized transects and ground truth |
| AWEI-Otsu | AWEI_nsh threshold + binary contour | Clear-pixel mask only | None | Implemented as baseline; not reported by current CLI run | Same standardized transects and ground truth |
| AWEI_sh only | AWEI_sh threshold + bounded score + sub-pixel contour | Masked topology fill; no temporal completion | Final datum correction | Executed in current run | Ablation against the full pipeline |
| Proposed full pipeline | AWEI_sh + topology + temporal guide + refinement | Modelled water-level-normalized temporal supplementation | Reference-to-target and final common datum | Executed in current run | Primary result with confidence intervals |
| CoastSat | Supervised/thresholded multispectral shoreline toolkit | Scene filtering and classification workflow | Transect-based tide correction | Common-output harness available; numeric run requires local CoastSat command and identical inputs | Bias, MAE, RMSE, coverage, ΔK, continuity on identical transects |
| SAET | Standardized shoreline extraction/evaluation toolkit | Tool-specific cloud/scene handling | Tool-specific tide correction | Common-output harness available; numeric run requires local SAET command and identical inputs | Same standardized transects and independent truth |

For the actual four-case benchmark, the A--D scene-ID manifest is generated
from the archived `run_manifest.json` files by
`py scripts/build_real_case_benchmark_manifest.py`. The temporal-guide output
can support structure-only ΔK/continuity diagnostics; it is not independent
positional truth. CoastSat/SAET accuracy cells remain empty until raw inputs
and an independent survey are supplied.

Do not populate accuracy cells from unrelated sites. All numeric method comparisons must use identical scenes, shoreline proxies, transects, water-level data, and validation dates. Synthetic benchmark values are useful for algorithmic geometry but must not be placed next to field-accuracy results without an explicit scope label.
