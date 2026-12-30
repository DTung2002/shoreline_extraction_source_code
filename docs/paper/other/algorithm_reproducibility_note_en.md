# Algorithm and reproducibility note

This note documents the implementation that generated the four archived AWEI_sh demonstrations. It is intentionally written as an implementation record, not as a claim of independent shoreline accuracy.

## 1. Inputs and common grid

The remote pipeline searches Sentinel-2 Level-2A items using the configured AOI and target/reference dates. It selects a tile that covers at least 75% of the AOI when possible and then chooses the lowest scene-level cloud cover among qualifying items. The four archived target scenes use the `48PZC` tile and the same reference scene, `S2C_48PZC_20260302_0_L2A`.

The six spectral inputs are B02, B03, B04, B08, B11, and B12. B02/B03/B04/B08 are native 10 m bands; B11/B12 are read and resampled to the B03 target grid using bilinear resampling. SCL, when available, is resampled with nearest-neighbour resampling. The archived grid is 2672 x 1663 pixels in EPSG:32648.

The code can operate on local `.SAFE` products or remote COG/STAC assets. Remote scene metadata and candidate selection are written to the run log; method JSON files retain processing diagnostics but do not contain the complete STAC item or API response.

## 2. Radiometry and water evidence

Digital numbers are converted to reflectance by dividing by 10,000 when the finite input maximum is greater than 1.5; otherwise the input is treated as already scaled reflectance. The primary index is the shadow-resistant AWEI variant:

$$
\mathrm{AWEI}_{sh}=B02+2.5B03-1.5(B08+B11)-0.25B12.
$$

The configured index threshold is 0.0. The index is mapped to a bounded score for geometry processing:

$$
S=\sigma\left(12(\mathrm{AWEI}_{sh}-0.0)-P_{slope}\right),
$$

where $\sigma$ is the logistic sigmoid. Without the optional terrain penalty, $S\geq0.5$ is exactly equivalent to AWEI_sh $\geq0$; the bounded score is not a calibrated class probability.

The archived runs enable a terrain logit penalty only for pixels whose elevation is above 8 m and whose slope exceeds 18 degrees. The penalty weight is 0.5 and the penalty is capped at 4.0.

## 3. Clear, cloud, nodata and land-support masks

The nodata mask is defined as:

```text
nodata = (B02 == 0) AND (B03 == 0)
```

The clear mask uses SCL/QA information when available and additionally removes high-confidence bright-cloud pixels. If QA/SCL is unavailable, the spectral cloud rules are used directly. The blocked SCL classes are 0, 1, 3, 8, 9, 10 and 11. The valid-observation mask used for observed evidence is:

```text
valid_observation = clear AND NOT nodata AND finite(water_score)
```

For topology guidance, masked score pixels are filled from the nearest valid pixel. This filled field is not treated as direct observation: the exclusion mask can still prevent shoreline vertices from being placed on cloud/nodata pixels. The current archive stores counts and ratios of excluded pixels, not the mask rasters themselves.

Land support combines spectral heuristics (NDVI, green--SWIR contrast and NDWI) with clear pixels at or below the AWEI threshold. Opening, closing and small-object removal regularize the support mask before contour tracing.

## 4. Contour extraction and refinement

The contour engine applies the following implementation-level safeguards:

1. threshold the bounded score at 0.5;
2. remove small water objects and holes, close narrow gaps and prune inland branches with Gaussian scale-space;
3. retain border-connected ocean components and sufficiently large island components;
4. trace level-set contours with `skimage.measure.find_contours`;
5. reject contours with insufficient length or insufficient proximity to land support;
6. preserve at most 64 shoreline segments;
7. use a maximum requested upsampling factor of 3, subject to a processing-pixel guard;
8. remove short cloud-edge fragments when a short segment lies close to the exclusion mask;
9. simplify by 1.0 pixel, smooth with Gaussian sigma 1.0, and merge eligible endpoints up to 180 m with a 75 degree endpoint-angle limit.

The selected line is not chosen by a learned probability. The production selector prefers the temporal-guided AWEI result when it is distinct from the direct AWEI result; otherwise it retains the direct result.

## 5. Temporal reference guidance and gap completion

The reference scene is processed with the same AWEI workflow. Before it supplies a guide path, the reference shoreline is normalized from the reference water level to the target water level when both tide estimates are valid and DEM support is available.

For each eligible shoreline vertex, the implementation computes a local DEM gradient and an uphill-oriented shoreline normal. The first-order shift is:

$$
\Delta x = \frac{z_{source}-z_{target}}{s_{local}},
$$

where $s_{local}$ is the local DEM rise/run slope. The shift is evaluated with a two-pixel window and the 50th percentile in the archived runs, floored at 1% and capped at 250 m. Vertices outside the 20 m elevation eligibility range, with invalid gradients, or without a usable normal are skipped. Valid shift vectors are smoothed along the vertex sequence with Gaussian sigma 3 vertices.

The target temporal guide uses these gates (unless overridden by a run-specific configuration):

| Gate | Archived configuration |
| --- | --- |
| Missing-distance trigger | 25 pixels |
| Allow clear supplement | Yes |
| Maximum endpoint distance | 650 m |
| Maximum guide bridge length | 3000 m |
| Minimum cloud ratio for initial bridge | 0.05 |
| Cloud influence buffer | 18 pixels |
| Post-supplement maximum bridge | 2600 m |
| Post-supplement minimum cloud ratio | 0.04 |
| Clear-supplement openness radius | 70 pixels |
| Minimum mean water fraction for clear supplement | 0.30 |
| Final bridge endpoint distance | 1200 m |
| Final bridge maximum length | 9000 m |

The guide is accepted only when endpoints can be matched and the interpolated path has sufficient cloud support and no excessive unsupported-clear proportion. The implementation also records rejected unanchored, low-openness and tide-mismatched supplements. These values are aggregate diagnostics in the current JSON; they are not yet linked to a persistent `gap_id` table.

## 6. Final common-datum correction

After the target line is selected and refined, the same per-vertex normal-shift formulation moves the line from the instantaneous target water level to the configured common datum. The archived configuration uses:

```text
target_datum_m = 0.0
minimum slope = 1.0 percent
maximum shift = 250 m
maximum eligible elevation = 20 m
slope window = 2 pixels
slope percentile = 50
shift smoothing = Gaussian sigma 3 vertices
```

The value 0.0 m is a configuration target. The source does not establish that it is datum-compatible with a local DEM or gauge. The archived tide source is Open-Meteo Marine `sea_level_height_msl`, recorded as medium quality with a global-mean-sea-level reference and a model-accuracy warning. A local observation CSV and pyTMD pathway are implemented but were not used by the archived four-case runs.

## 7. Output and provenance contract

`save_method_artifacts()` currently writes:

- overview and shoreline-map PNG/JPG files;
- tidal before/after and tidal-metric figures when correction is applied;
- method metadata JSON;
- the run log and selection JSON through the production CLI.

The metadata JSON includes AWEI statistics, cloud-exclusion counts, temporal-guide counts, tide-source fields, slope-window diagnostics, correction shifts, refinement counts, guard decisions and the DEM cache path. Current runs additionally export the final line as GeoJSON and write a companion `*_provenance.geojson` with runtime segment provenance. The temporal-guide metadata contains `gap_decisions` and `segment_provenance`; archived pre-trace runs can only be audited through the replay in `scripts/build_runtime_provenance_audit.py`.

The repository contains `src/io/save_vector.py`, which converts pixel-coordinate shorelines into a GeoDataFrame using the raster affine transform and CRS. `save_method_artifacts()` now writes the ordinary final vector plus a companion provenance GeoJSON. The provenance fields are emitted from runtime decisions; they are not inferred from aggregate counters.

## 8. Evidence boundary

The four-case archive supports claims about execution behavior: cloud fraction/clear fraction, scene identity, number of shoreline segments, guide supplements and modeled horizontal shifts. It does not support independent bias, MAE, RMSE, Hausdorff error, correct-gap rate, observed/reference length fractions or shoreline-change rates. Those require an external datum-matched shoreline or a clearly specified synthetic masking experiment.

## 9. Source map

| Functionality | Primary source |
| --- | --- |
| AWEI_sh formula | `src/features/indices.py::compute_awei_sh` |
| Sentinel-2 bands/resampling | `src/io/s2_reader.py::load_s2_bands_remote` |
| Clear/nodata/land masks | `src/preprocessing/masking.py`, `src/water_detection/scene_loader.py` |
| Bounded water score | `src/model/water_score.py::compute_awei_water_score` |
| Contour/topology | `src/shoreline/levelset.py::extract_shoreline` |
| Temporal guide | `src/water_detection/orchestrator.py::_apply_temporal_reference_guide` |
| Gap detector | `src/reconstruction/cloud_mask.py::detect_shoreline_gap_regions` |
| Tide provenance | `src/reconstruction/tide.py::get_tide_prediction` |
| DEM/slope | `src/reconstruction/dem_integration.py` |
| Per-vertex normalization | `src/postprocess/tidal_datum_correction.py` |
| Geometry refinement | `src/postprocess/smooth.py::refine_shorelines` |
| Vector export capability | `src/io/save_vector.py` |
| Accuracy/baseline utilities | `src/evaluation/transect_metrics.py`, `src/evaluation/geometry_metrics.py`, `src/evaluation/multi_baseline.py` |
