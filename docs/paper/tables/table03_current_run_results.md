# Table 3. Current run diagnostics and evidence status

| Metric | Value | Interpretation | Evidence class |
| --- | --- | --- | --- |
| Target scene cloud cover | 18.687% | Scene-level metadata; AOI clear fraction is reported separately | Observed metadata |
| Target AOI clear fraction | 82.0% | Clear pixels after scene loading | Observed diagnostic |
| Reference AOI clear fraction | 98.25% | Suitability of the temporal guide | Observed diagnostic |
| Probability-only segments | 14 | Fragmentation before temporal guidance | Pipeline output |
| Selected temporal-guided segments | 1 | Continuity after guidance and refinement | Pipeline output |
| Target / reference water level | 1.052 / 0.618 m | Model water levels used by the run | Model diagnostic |
| Reference-to-target shift | mean 17.08 m; max 43.32 m | Magnitude of temporal-guide normalization | Model diagnostic |
| Final datum shift | mean 24.70 m; max 105.17 m | Magnitude of final correction | Model diagnostic |
| Shifted / skipped / clipped vertices | 12,301 / 9,400 / 0 | Correction traceability | Pipeline output |
| Independent bias, MAE and RMSE | Not available | Must be computed against surveyed, datum-matched shorelines | Required before empirical accuracy claims |
