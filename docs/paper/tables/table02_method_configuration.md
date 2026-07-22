# Table 2. Method configuration used in the current demonstration

| Component | Parameter | Value | Source |
| --- | --- | --- | --- |
| Water probability | Primary index | MNDWI | src/model/probability.py |
| Water probability | Logit | 12 x MNDWI - 0.5 - 1.5 x NIR - 1.0 x SWIR - terrain penalty | src/model/probability.py |
| Shoreline contour | Probability level | 0.5 | src/config/config.py |
| Sub-pixel contour | Upsampling factor | 3 | src/config/config.py |
| Terrain penalty | Weight / slope / elevation / cap | 0.5 / 18.0 deg / 8.0 m / 4.0 | Run metadata |
| Tidal correction | Target datum | 0.00 m | Run metadata |
| Tidal correction | Minimum slope / maximum shift | 1.0% / 250 m | CLI defaults and run log |
| Robust local slope | Window / percentile | 2 px / 50th | Run metadata |
| Shift profile | Gaussian smoothing | sigma = 3.0 vertices | Run metadata |
| Geometry refinement | Simplification / smoothing / max join gap | 1.0 px / 1.0 / 180.0 m | Run metadata |
