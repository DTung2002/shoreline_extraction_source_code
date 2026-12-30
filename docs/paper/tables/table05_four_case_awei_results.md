# Table 5. Four-case AWEI_sh demonstration results

The values below are pipeline diagnostics from four archived target dates processed with the same reference date (2026-03-02). They support reproducibility and sensitivity discussion; they are not independent positional-accuracy metrics.

| Target date | Target scene | Cloud / clear | AWEI-only segments | Selected segments | Target / reference modeled water level (m) | \|Delta modeled water level\| (m) | Final mean / max shift (m) | Boundary-guard snaps | Clipped vertices |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-03-17 | S2B_48PZC_20260317_0_L2A | 24.3% / 85.4% | 13 | 1 | 0.942 / 0.924 | 0.018 | 21.37 / 94.21 | 110 | 0 |
| 2026-03-22 | S2C_48PZC_20260322_0_L2A | 18.7% / 82.0% | 13 | 1 | 1.052 / 0.924 | 0.128 | 21.76 / 105.17 | 94 | 0 |
| 2026-04-16 | S2B_48PZC_20260416_0_L2A | 14.8% / 90.9% | 12 | 1 | 0.774 / 0.924 | 0.149 | 17.83 / 77.45 | 90 | 0 |
| 2026-05-06 | S2B_48PZC_20260506_0_L2A | 25.7% / 63.8% | 19 | 1 | 0.992 / 0.924 | 0.068 | 19.65 / 99.18 | 88 | 0 |

Interpretation: the temporal-guided selector produced one connected output in all four archived cases, while AWEI-only fragmentation varied. The final correction magnitude remains dependent on modelled water level and DEM-derived local terrain gradient.
