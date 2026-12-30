# Table 1. Data inventory and sensor characteristics

| Dataset | Role | Key specification | Current status |
| --- | --- | --- | --- |
| Sentinel-2 L2A target | Target waterline (2026-05-06) | B02/B03/B04/B08 at 10 m; B11/B12 and SCL at 20 m resampled to the target grid; UTM 48N | Available: S2B_48PZC_20260506_0_L2A |
| Sentinel-2 L2A reference | Temporal morphology guide (2026-03-02) | Same spectral workflow; selected for clearer coverage | Available: S2C_48PZC_20260302_0_L2A |
| Copernicus DEM GLO-30 | Topographic false-positive penalty and DEM-derived terrain-gradient support | Approx. 30 m native DEM, cached and aligned to the Sentinel-2 target grid | Available |
| Open-Meteo Marine | Water-level and sea-state diagnostics | sea_level_height_msl plus wave and current variables | Available; source quality recorded as medium |
| Local tide gauge | Datum-consistent water-level validation | Co-temporal observations with documented vertical datum | Missing; highest-priority addition |
| Surveyed shoreline / UAV / RTK-GNSS | Independent geometric validation | Co-temporal MSL or clearly defined shoreline proxy | Missing |
| Population and asset layers | Operational exposure and priority mapping | WorldPop/census, buildings, roads, tourism and critical facilities | Proposed extension |
