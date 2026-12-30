# Table 6. Synthetic cloud-mask validation and ablation

The values below are the deterministic default run (`seed=20260302`, three
replicates per mask family, 10 m pixels). They are algorithmic metrics against a
known analytic shoreline, not independent field-survey accuracy.

| Branch | Bias (m) | MAE (m) | RMSE (m) | P95 (m) | Transect coverage (%) | ΔK | Continuity (%) | Within 10 m (%) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| AWEI_sh-only | -3.960 | 3.960 | 4.139 | 5.809 | 70.370 | 1.778 | 57.490 | 100.0 |
| Reference supplementation, no tide correction | 1.822 | 7.385 | 9.027 | 16.818 | 100.000 | 0.000 | 100.000 | 70.6 |
| Full reference-to-target tide normalization | -3.956 | 3.956 | 4.150 | 5.991 | 100.000 | 0.000 | 100.000 | 100.0 |

Positive cross-shore bias follows the right-hand normal of the reference line.
The full branch reduces MAE by 3.429 m versus the unnormalized reference branch
in this controlled run and increases coverage by 29.630 percentage points over
AWEI_sh-only. Its MAE is nearly unchanged relative to AWEI_sh-only because that
branch scores only the already visible transects; the added cloud-gap coverage
must therefore be interpreted jointly with MAE and coverage.
