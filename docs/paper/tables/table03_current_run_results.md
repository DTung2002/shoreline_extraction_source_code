# Table 3. Current run diagnostics and evidence status

| Metric | Value | Interpretation | Evidence class |
| --- | --- | --- | --- |
| Target scene cloud cover | 25.705% | Scene-level metadata; AOI clear fraction is reported separately | Observed metadata |
| Target AOI clear fraction | 63.8% | Clear pixels after scene loading | Observed diagnostic |
| Reference AOI clear fraction | 99.68% | Suitability of the temporal guide | Observed diagnostic |
| AWEI_sh-only segments | 19 | Fragmentation before temporal guidance | Pipeline output |
| Selected temporal-guided segments | 1 | Continuity after guidance and refinement | Pipeline output |
| Target / reference water level | 0.992 / 0.924 m | Model water levels used by the run | Model diagnostic |
| Reference-to-target shift | mean 1.56 m; max 6.79 m | Magnitude of temporal-guide normalization | Model diagnostic |
| Final datum shift | mean 19.65 m; max 99.18 m | Magnitude of final correction | Model diagnostic |
| Shifted / skipped / clipped vertices | 15,879 / 7,974 / 0 | Correction traceability | Pipeline output |
| Independent bias, MAE and RMSE | Not available | Must be computed against surveyed, datum-matched shorelines | Required before empirical accuracy claims |
