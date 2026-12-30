# Table 2. Method configuration after the AWEI_sh switch

| Component | Parameter | Value | Source |
| --- | --- | --- | --- |
| Water index | Primary index | AWEI_sh using B02/B03/B08/B11/B12 | src/features/indices.py |
| Water score | Mapping | sigmoid(12 x (AWEI_sh - 0.0) - terrain penalty) | src/model/water_score.py |
| Shoreline contour | AWEI-equivalent score level | 0.5 (AWEI_sh = 0 before terrain penalty) | src/config/config.py |
| Sub-pixel contour | Upsampling factor | 3 | src/config/config.py |
| Terrain penalty | Weight / slope / elevation / cap | 0.5 / 18.0 deg / 8.0 m / 4.0 | Run metadata |
| Modelled water-level correction | Target common datum | 0.00 m | Run metadata |
| Modelled water-level correction | Minimum terrain-gradient / maximum shift | 1.0% / 250 m | CLI defaults and run log |
| DEM-derived terrain gradient | Window / percentile | 2 px / 50th | Run metadata |
| Shift profile | Gaussian smoothing | sigma = 3.0 vertices | Run metadata |
| Geometry refinement | Simplification / smoothing / max join gap | 1.0 px / 1.0 / 180.0 m | Run metadata |
