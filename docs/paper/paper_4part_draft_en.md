# Cloud-Gap-Aware Sentinel-2 Shoreline Mapping Using AWEI_sh and Temporal Morphology Guidance: A Four-Case Demonstration in Da Nang, Viet Nam

**Do Dinh Tung**  
*[Affiliation and e-mail to be completed before submission]*

## Abstract

Frequent optical satellite observations can support coastal monitoring, but cloud obstruction, instantaneous water level, uncertain terrain gradient, and fragmented land--water contours complicate the interpretation of satellite-derived shorelines. This paper proposes a Sentinel-2 Level-2A processing framework and evaluates its feasibility and geometric sensitivity rather than claiming absolute measurement of real shoreline change. The framework combines the shadow-resistant Automated Water Extraction Index (AWEI_sh), a bounded index-derived evidence score, cloud and nodata masking, topology-constrained contour extraction, a temporally adjacent reference shoreline, and DEM-supported modelled water-level correction. The reference shoreline is first shifted to the target acquisition water level and is then used only to supplement target sections that pass geometric and observational safeguards. The selected shoreline is subsequently shifted to a common datum using local shoreline normals and DEM-derived local terrain gradients. Four target dates in Da Nang (17 March, 22 March, 16 April, and 6 May 2026) were processed as separate executions with a common 2 March 2026 reference scene, and a controlled synthetic benchmark was added to quantify algorithmic behavior under artificial cloud masks. AWEI_sh-only candidates contained 12--19 segments, whereas the temporal-guided selector produced one connected output in all four cases. Modelled target--reference water-level differences ranged from 0.018 to 0.149 m, and final mean and maximum horizontal correction diagnostics ranged from 17.83--21.76 m and 77.45--105.17 m, respectively. These values demonstrate reproducible workflow behavior and correction sensitivity, not absolute positional accuracy. The procedure still requires co-temporal field/survey validation and datum-controlled local water levels in future work.

**Index Terms--** Sentinel-2, AWEI_sh, shoreline extraction, temporal gap completion, modelled water-level correction, coastal monitoring, Da Nang.

## I. INTRODUCTION

### A. Background and Motivation

Shoreline information supports erosion screening, setback planning, infrastructure inspection, tourism management, and post-event assessment. Field surveys provide strong positional control but are expensive to repeat over an urban coast. Sentinel-2 provides frequent, freely available multispectral observations at a spatial scale suitable for regional screening. However, the shoreline visible in an optical image is an instantaneous waterline rather than a fixed geomorphic boundary. Its position is affected by tide, wave setup and runup, beach slope, image registration, atmospheric conditions, clouds, shadows, and the selected spectral proxy.

The Da Nang coast is a useful stress test because sandy beaches, rocky or vegetated headlands, embayments, engineered shorelines, river-influenced sections, and dense urban development occur within one area of interest (AOI). A continuous line extracted from a single image may therefore be useful for screening but unsafe to interpret as a fixed coastal boundary. The practical requirement is a traceable system that preserves clear target-date evidence, uses temporal information only in unsupported sections, normalizes water level before geometry is transferred, and exposes the assumptions controlling the final line.

### B. Related Work

Water-index shoreline extraction commonly uses the Normalized Difference Water Index (NDWI), the Modified NDWI (MNDWI), or the Automated Water Extraction Index (AWEI) to separate water and land [1]--[3]. Established satellite-derived shoreline systems such as CoastSat combine multispectral processing, sub-pixel shoreline mapping, filtering, transect analysis, and tidal correction [4]. Multi-date shoreline studies demonstrate the value of repeated public satellite observations, but they also show that scene quality, shoreline proxy, tidal state, and beach slope affect the estimated position [5], [6]. Evaluations at energetic beaches further emphasize that wave processes and site-specific conditions can influence satellite-derived shoreline detection [7]. A standardized benchmark of shoreline algorithms similarly shows that common scenes, ground truth, transects, and metrics are essential for fair comparison [8].

Previous work in Da Nang has used CoastSat for multi-year shoreline-change analysis and reported spatially contrasting erosion and accretion patterns [9]. A single-date extraction study alone would therefore provide limited methodological novelty. The present work is instead positioned around target-evidence preservation under cloud influence, modelled-water-level-normalized temporal supplementation, explicit geometric safeguards, and auditable multi-case execution.

### C. Research Gap

Three practical gaps motivate this study. First, direct use of a clearer image from another date can replace target geometry instead of completing only unsupported sections. Second, reference-to-target water-level normalization is often not separated from the final correction to a common datum, making the source of apparent displacement difficult to audit. Third, a final shoreline map without scene-specific logs, masks, shift diagnostics, and safeguard counts cannot show whether a result came from the target observation or from a temporal supplement.

The current study addresses these gaps as an algorithmic framework study. Its evidence consists of four-case feasibility diagnostics, a controlled synthetic validation with known clean-scene geometry, and a sensitivity analysis of the $Δx=Δz/s$ correction. The synthetic benchmark can test reconstruction geometry and error propagation, but it cannot represent atmospheric, wave, registration, or geomorphic uncertainty. The study therefore does not claim absolute positional accuracy or measured real-world shoreline change; co-temporal field/survey validation remains a required future step.

### D. Objectives and Contributions

The objective is to prepare and examine a reproducible four-case Sentinel-2 shoreline workflow in which target observations remain primary, a temporal reference is normalized before controlled supplementation, and geometric corrections are recorded as diagnostics. The contributions are:

1. An AWEI_sh-based water-evidence core using Sentinel-2 blue, green, NIR, SWIR1, and SWIR2 reflectance, mapped to a bounded score for downstream contour interfaces. The score is explicitly treated as evidence, not as a calibrated probability.
2. A constrained temporal-completion mechanism. A clearer reference acquisition is processed independently, shifted from its modelled water level to the target modelled water level, and admitted only where target evidence is missing or cloud-influenced and geometric safeguards are satisfied.
3. A common-datum geometric correction that operates per shoreline vertex along local normals and uses robust DEM slope windows, shift smoothing, maximum-shift protection, clear-observation anchoring, reference-shape guards, and a land-boundary guard.
4. An auditable four-case output package containing scene-specific maps, phase products, JSON metadata, logs, correction overlays, offline sensitivity diagnostics, and an execution manifest that distinguishes four target runs from the one shared reference scene.

The exposure-priority layer shown in Fig. 6 is a proposed operational extension and is not a result of the current implementation.

### E. Paper Organization

Section II formulates the shoreline problem and describes the data, preprocessing, proposed framework, and algorithm. Section III reports the four-case experiment, synthetic benchmark, sensitivity analysis, and their limitations. Section IV concludes the paper and defines the field validation required for future accuracy claims.

## II. METHODOLOGY

### A. Problem Formulation

Let $I_t$ denote a target Sentinel-2 acquisition, $I_r$ a temporally adjacent reference acquisition, $M_t$ and $M_r$ their cloud/nodata support masks, and $D$ a digital elevation model aligned to the processing grid. The target branch extracts an observed shoreline candidate $L_t^{obs}$ from AWEI_sh evidence. The reference branch independently extracts $L_r$, which is first transformed to the target water level to obtain $L_r^{tide}$. The final selected shoreline is formed as

\[
L_t^{sel}=\mathcal{S}\left(L_t^{obs}, L_r^{tide}, M_t, D\right),
\]

where $\mathcal{S}$ is a guarded selector that preserves supported target sections and permits reference supplementation only in approved gaps. A final datum operator $\mathcal{C}$ then produces

\[
L_t^{datum}=\mathcal{C}\left(L_t^{sel}, D, z_t, z_0\right),
\]

where $z_t$ is the target modeled water level and $z_0=0$ m is the configured common datum in the archived runs. The two operations are reported separately: reference-to-target normalization precedes temporal supplementation, whereas target-to-common-datum correction is applied after the selected target shoreline is assembled.

The formulation distinguishes three outputs: the target-only observation, the temporally supplemented selected shoreline, and the common-datum shoreline. This distinction is necessary to avoid treating one reference shoreline as four independent observations.

### B. Data and Preprocessing

The AOI covers approximately 108.100--108.347° E and 16.040--16.186° N in Da Nang, Viet Nam. All processing uses UTM zone 48N (EPSG:32648) and a common 10 m target grid. The four target acquisitions and the shared reference are listed in Table I. Each target has its own output root, JSON metadata, log, and PNG products; the reference scene is shared only as a temporal guide.

**TABLE I. DATA INVENTORY AND FOUR-CASE EXECUTION DESIGN**

| Item | Role or case | Scene/date | Archived status |
| --- | --- | --- | --- |
| Case A | Target | S2B_48PZC_20260317_0_L2A / 2026-03-17 | Separate execution |
| Case B | Target | S2C_48PZC_20260322_0_L2A / 2026-03-22 | Separate execution |
| Case C | Target | S2B_48PZC_20260416_0_L2A / 2026-04-16 | Separate execution |
| Case D | Target | S2B_48PZC_20260506_0_L2A / 2026-05-06 | Separate execution |
| Shared reference | Temporal morphology guide | S2C_48PZC_20260302_0_L2A / 2026-03-02 | Shared by A--D, processed independently |
| Sentinel-2 bands | Spectral input | B02/B03/B04/B08 at 10 m; B11/B12 and SCL resampled to target grid | Available |
| Copernicus DEM GLO-30 | Terrain prior and DEM-derived local terrain-gradient support | Cached and aligned to the target grid | Available |
| Open-Meteo Marine | Modeled water level and sea-state diagnostics | `sea_level_height_msl` and related variables | Available; source quality recorded as medium |
| Surveyed shoreline and local tide gauge | Independent validation | Co-temporal geometry and datum-controlled water level | Not available in current evidence |

All spectral bands are read as reflectance-compatible arrays, cropped to the AOI, and aligned to the green-band grid. RGB composites are generated for visual checks. Sentinel-2 Scene Classification Layer classes 0, 1, 3, 8, 9, 10, and 11 are blocked as nodata, defective, shadow, cloud, cirrus, or snow/ice categories. A spectral clear-mask fallback is available when SCL or QA information is incomplete. Cloud masks are retained separately from land support and nodata masks so that missing observations are not confused with observed non-water surfaces.

### C. Proposed Framework

Fig. 2 summarizes the implemented workflow. The target and reference branches share the spectral representation but are executed independently. The target branch computes AWEI_sh, applies cloud-aware topology and contour extraction, and retains the target evidence. The reference branch performs the same operations on the clearer reference acquisition. The reference shoreline is then normalized from the reference water level to the target water level before it is considered for temporal completion. The selector uses missing-distance, endpoint-distance, bridge-length, cloud-influence, openness, anchor, and reference-shape safeguards. The selected line is refined and shifted to the common datum, after which the pipeline writes maps, metadata, and logs.

Fig. 1 provides the study-area and input audit, while Fig. 2 shows the batch-execution proof. The batch panel is important: it records four distinct target dates and target scenes, four output roots, and one shared reference scene. Thus, the paper's four cases are not one shoreline copied into four labels.

The production core is inherited from the AWEI_sh formulation [3] and standard Sentinel-2/DEM processing. The bounded score interface, cloud-aware temporal selector, reference-to-target modelled water-level normalization, per-vertex common-datum correction, and audit manifest are the adapted components implemented in this repository. The proposed framework should therefore be interpreted as an engineering integration and controlled demonstration rather than as a newly calibrated physical shoreline model.

### D. Algorithm Description

#### 1) AWEI_sh evidence and terrain control

The shadow-resistant AWEI variant is

\[
\mathrm{AWEI}_{sh}=\rho_{blue}+2.5\rho_{green}-1.5(\rho_{NIR}+\rho_{SWIR1})-0.25\rho_{SWIR2}.
\]

For Sentinel-2, the production bands are B02, B03, B08, B11, and B12. The decision threshold is AWEI_sh = 0. To support downstream interfaces requiring a [0, 1] field, the implementation uses

\[
z=12(\mathrm{AWEI}_{sh}-0.0)-\Pi_{terrain}, \qquad
S_{AWEI}=\frac{1}{1+e^{-z}}.
\]

Before the terrain penalty, $S_{AWEI}=0.5$ is exactly equivalent to AWEI_sh = 0. The optional terrain penalty is active only where high elevation and steep slope jointly indicate a likely water-like topographic shadow. The archived configuration uses weight 0.5, a slope threshold of 18°, an elevation threshold of 8 m, and a maximum logit penalty of 4. The bounded score is not a calibrated probability because no probabilistic labels or calibration experiment are available.

#### 2) Topology-constrained contour extraction

The bounded AWEI_sh field is thresholded at 0.5, followed by morphological cleanup, coastal-water-domain selection, unsupported inland-branch suppression, and component filtering. Sub-pixel contours are extracted after threefold upsampling. This upsampling interpolates the image-derived field; it does not add observational information beyond the native sensor resolution. Short, isolated, or unsupported components are removed before geometric refinement.

#### 3) Temporal morphology guidance

The clearer reference shoreline is transformed from $z_r$ to the target level $z_t$ before it can supplement the target. The selector keeps target-supported sections and considers the normalized reference only around missing or cloud-influenced target sections. It checks maximum endpoint distance, bridge length, cloud-influence ratio, clear-region openness, observed anchors, and reference-shape consistency. The reference is consequently a morphology guide, not a wholesale replacement for the target acquisition.

#### 4) Modelled water-level normalization and geometric correction

For a vertical water-level difference $\Delta z$ and local rise/run slope $s$, the first-order horizontal displacement is

\[
\Delta x=\frac{\Delta z}{s}.
\]

The implementation applies this displacement per vertex along the local shoreline normal. The local slope variable is a DEM-derived local terrain gradient, not a validated beach-face slope. It is estimated from a robust DEM window with a 2-pixel radius and the 50th percentile, subject to a minimum slope of 1%, a maximum horizontal shift of 250 m, and a maximum reference elevation of 20 m. The shift profile is smoothed with $\sigma=3$ vertices. Clear-observation anchoring, reference-shape checks, and a land-boundary guard constrain the final geometry. The guard records snapped vertices and clipping; these counts are quality-control diagnostics, not error measurements.

**TABLE II. ARCHIVED METHOD CONFIGURATION**

| Component | Parameter | Value |
| --- | --- | --- |
| Water index | Primary index | AWEI_sh using B02/B03/B08/B11/B12 |
| Water score | Mapping | sigmoid(12 × AWEI_sh − terrain penalty) |
| Contour level | Bounded score | 0.5; equivalent to AWEI_sh = 0 before terrain penalty |
| Contour | Upsampling factor | 3 |
| Terrain penalty | Weight / slope / elevation / cap | 0.5 / 18° / 8 m / 4.0 |
| Reference normalization | Enabled | Yes, when valid tide metadata is available |
| Final datum | Target datum | 0.00 m |
| Modelled water-level correction | Minimum terrain gradient / maximum shift | 1.0% / 250 m |
| DEM-derived terrain gradient | Window / percentile | 2 pixels / 50th percentile |
| Shift profile | Gaussian smoothing | $\sigma=3.0$ vertices |
| Geometry refinement | Simplification / smoothing / maximum join gap | 1.0 pixel / 1.0 / 180 m |

## III. RESULTS AND DISCUSSION

### A. Experimental Setup

The archived experiment contains four target acquisitions processed as separate pipeline executions with the same AWEI_sh core, temporal-guidance policy, refinement settings, common datum, and shared reference date of 2 March 2026. The target scene IDs, output roots, segment counts, tide values, and correction diagnostics are stored in `docs/paper/asset_manifest.json`. The execution validator requires unique target dates, unique target scenes, unique output roots, one shared reference scene, and AWEI_sh provenance for all four cases.

Scene-level cloud metadata ranged from 14.8% to 25.7%, and the loaded target-AOI clear fraction ranged from 63.8% to 90.9%. The shared reference had an AOI clear fraction of approximately 99.7%. These values establish different target observation conditions, but the four cases are not an independent statistical sample because they share one reference acquisition and no independent survey benchmark.

### B. Evaluation Metrics and Baselines

The current evidence uses workflow diagnostics: AWEI_sh-only candidate segment count, selected segment count, target and reference modeled water levels, absolute target--reference tide difference, reference-normalization shift, final common-datum shift, boundary-guard snap count, clipped-vertex count, and clear fraction. These metrics test execution behavior and correction sensitivity. They do not measure shoreline positional accuracy.

The repository contains comparison implementations or protocols for NDWI-Otsu, MNDWI-Otsu, AWEI-Otsu, AWEI_sh-only, and common-output CoastSat/SAET adapters. The synthetic runner executes the internal spectral baselines on identical masked scenes; the external four-case harness requires locally configured CoastSat/SAET commands and independent truth GeoJSON. A fair external comparison must use identical scenes, transects, water-level data, shoreline proxies, and validation dates. A consensus of spectral baselines must not be called ground truth.

Independent survey metrics are not available for the four Da Nang scenes. The new synthetic benchmark therefore reports signed cross-shore bias, MAE, RMSE, absolute P95, transect coverage, fragmentation $ΔK$, and continuity against a known analytic shoreline. These are controlled algorithmic metrics, not field accuracy. A visually continuous line or a clean-scene proxy is not sufficient evidence for absolute shoreline accuracy.

### C. Quantitative and Qualitative Results

**TABLE III. FOUR-CASE AWEI_sh DEMONSTRATION RESULTS**

| Case/date | Cloud / clear | AWEI-only segments | Selected segments | Target / reference modeled water level (m) | |Δ modeled water level| (m) | Final mean / max shift (m) | Boundary snaps | Clipped vertices |
| --- | --- | ---: | ---: | --- | ---: | --- | ---: | ---: |
| A / 2026-03-17 | 24.3% / 85.4% | 13 | 1 | 0.942 / 0.924 | 0.018 | 21.37 / 94.21 | 110 | 0 |
| B / 2026-03-22 | 18.7% / 82.0% | 13 | 1 | 1.052 / 0.924 | 0.128 | 21.76 / 105.17 | 94 | 0 |
| C / 2026-04-16 | 14.8% / 90.9% | 12 | 1 | 0.774 / 0.924 | 0.149 | 17.83 / 77.45 | 90 | 0 |
| D / 2026-05-06 | 25.7% / 63.8% | 19 | 1 | 0.992 / 0.924 | 0.068 | 19.65 / 99.18 | 88 | 0 |

Fig. 3 presents the four cases as a four-row evidence matrix following the implemented sequence: target Sentinel-2 RGB observation; categorical clear/cloud and land-mask evidence with the archived AWEI_sh-only candidate; the cached reference shoreline after reference-to-target tide normalization; and the final selected shoreline. In the final row, red denotes segments classified as observed from the target candidate and green denotes connected/reconstructed segments supported by the temporal branch. The red/green source assignment is an explicit offline inference from final geometry proximity and the clear mask. The upper-west small-harbour contour identified by cross-case comparison is suppressed for cases B–D in this publication overlay only; archived rasters and GeoJSON geometries are unchanged. Candidate fragmentation varies from 12 to 19 segments, while the selector produces one connected output in every archived case. This demonstrates that the temporal branch and topology/refinement stages were active in all four executions, but it does not demonstrate that the connected output is more accurate. The validation question is whether the reconstructed sections agree with independent observations on fixed transects, especially inside cloud gaps and near cloud boundaries.

Fig. 4 combines the four-case fragmentation counts, modelled water levels, correction magnitudes, and audit values. The target--reference modelled water-level differences are 0.018, 0.128, 0.149, and 0.068 m for Cases A--D. Reference-to-target normalization produces mean shifts of 0.42--3.44 m and maximum shifts of 1.82--14.95 m. The final common-datum correction produces mean shifts of 17.83--21.76 m and maximum shifts of 77.45--105.17 m. No archived run clips vertices at the configured maximum-shift rule.

Fig. 5 exposes the sensitivity relationship between water-level difference and slope-controlled displacement. The same vertical difference can result in a larger horizontal shift on a lower-gradient surface. The figure reports the DEM-derived terrain-gradient assumption and the configured 1% slope floor rather than a mean beach slope. The per-case water-level audit and correction signatures identify where a large correction or a boundary snap should trigger analyst review. The 88--110 boundary-guard snaps per run are therefore reported as quality-control signals, not as evidence that the guard recovered the true shoreline.

Fig. 7 shows the four independent final AWEI_sh output maps. Together with Fig. 1 and the execution strip in Fig. 2, these maps establish that the paper contains four separately processed target cases. Fig. 6 is intentionally different: it is a proposed operational extension linking validated shoreline change to hazard, exposure, vulnerability, and evidence confidence. It is not an implemented result and must be labeled as such in the submitted paper.

### D. Synthetic validation and sensitivity benchmark

The reproducible benchmark in `data/output/synthetic_validation/` starts from a clean scene with a known shoreline and overlays three mask families: large blocks, a finite band following the shoreline, and scattered cloud objects. Each mask is evaluated with the same reference transects and the same three ablation branches: AWEI_sh-only, temporal reference supplementation without water-level normalization, and the full branch with reference-to-target water-level normalization. The reported metrics are signed cross-shore bias, MAE, RMSE, absolute P95, transect coverage, $ΔK=K_{pred}-K_{truth}$, and longest-component continuity.

In the default analytic experiment (Table 6), the full branch reduces MAE relative to the unnormalized reference branch by approximately 1.8--6.0 m across the tested mask instances while increasing coverage to 100%. Compared with AWEI_sh-only, the full branch preserves comparable error on the transects that were already observed and adds the previously missing transects; this distinction is important because missing observations should not be presented as zero error. The values are a demonstration of processing geometry and controlled error propagation, not a claim that the method is more accurate than a field survey or that it will reduce error on every natural scene.

The sensitivity sweep confirms the first-order relation $Δx=Δz/s$: for $Δz=0.4$ m, the ideal displacement is 80, 40, 20, and 8 m at slopes of 0.5%, 1%, 2%, and 5%, respectively. A controlled GLO-30-like DEM perturbation is also plotted to show how slope-gradient uncertainty propagates into horizontal displacement. This is a mechanism test only; empirical Copernicus GLO-30 accuracy at Da Nang must be assessed against surveyed profiles or higher-resolution elevation data.

### E. Discussion and Limitations

The main supported finding is reproducibility of workflow behavior across four target dates: each target was processed independently, the AWEI_sh-only candidate fragmentation varied, the temporal-guided selector produced one connected output, and all cases retained scene-specific run metadata. The second supported finding is operational sensitivity: modelled water-level differences and DEM-derived local terrain gradients materially affect the magnitude of the reported geometric correction.

The evidence does not support the stronger claims that temporal guidance improves shoreline accuracy, removes cloud-related bias, recovers the geomorphic shoreline, or yields an erosion rate. Five limitations are central.

1. The four cases share one reference acquisition, so the experiment demonstrates multi-case execution but not broad temporal or geographic generalization.
2. No independent co-temporal shoreline survey is available; therefore positional bias, MAE, RMSE, coverage accuracy, and confidence intervals cannot be calculated honestly.
3. Water levels come from a model-based marine source recorded with medium quality and a `global_mean_sea_level` reference datum. Local tide-gauge observations with a documented datum are needed for publication-grade water-level normalization.
4. The global DEM may not resolve intertidal profiles, seawalls, structures, or small topographic transitions. The resulting terrain gradient should be treated as a prior, not a validated beach-face slope, until checked against beach profiles, LiDAR, UAV photogrammetry, or RTK-GNSS observations.
5. Wave setup, runup, sensor co-registration, atmospheric residuals, and spectral delineation uncertainty are not yet propagated into a final uncertainty interval.

The current package also contains the full-pipeline synthetic cloud-mask benchmark, slope-floor sensitivity, modelled per-vertex displacement, synthetic DEM-gradient perturbation, inferred gap/provenance, AWEI baseline-agreement, image-match, and reference-plan diagnostics. The synthetic benchmark is controlled algorithmic validation, not independent field validation, and the external CoastSat/SAET harness has no scored rows until commands and common truth data are supplied. The required field experiment should compare NDWI-Otsu, MNDWI-Otsu, AWEI-Otsu, AWEI_sh-only, CoastSat, SAET, and the full pipeline on identical scenes and fixed transects. It should use local datum-controlled water levels and an independent shoreline reference, then report signed bias, median absolute error, MAE, RMSE, valid-intersection coverage, tolerance percentages, and bootstrap confidence intervals by coastal class. Only after this benchmark should the multi-date output be used to estimate retreat or accretion rates. Exposure and vulnerability layers should remain separate from physical shoreline evidence until their data quality and uncertainty are documented.

## IV. CONCLUSION

This paper prepared and examined a traceable Sentinel-2 shoreline workflow that combines AWEI_sh evidence, cloud-aware topology, modelled-water-level-normalized temporal morphology guidance, and DEM-supported common-datum correction. The four archived target dates were separate executions with distinct target scenes and output artifacts, while the 2 March 2026 scene served as one explicitly shared temporal reference. Across these cases, AWEI_sh-only fragmentation varied from 12 to 19 segments and the temporal-guided selector produced one connected output in every case. Modelled target--reference water-level differences and final correction magnitudes were recorded separately to expose the sensitivity of the geometry to water level and DEM-derived local terrain gradient.

The current contribution is workflow reproducibility and auditability for coastal screening. The reported continuity and displacement values are diagnostics, not positional accuracy or erosion measurements. Independent surveyed shorelines, local tide-gauge data, co-registration checks, wave-process treatment, and standardized transect validation are required before the workflow can support empirical accuracy claims, shoreline-change rates, setback distances, or coastal-risk prioritization.

## Acknowledgment

*[To be completed with project, institution, data, and computing acknowledgments.]*

## References

[1] S. K. McFeeters, “The use of the Normalized Difference Water Index (NDWI) in the delineation of open water features,” *International Journal of Remote Sensing*, vol. 17, no. 7, pp. 1425--1432, 1996, doi: 10.1080/01431169608948714.

[2] H. Xu, “Modification of normalised difference water index (NDWI) to enhance open water features in remotely sensed imagery,” *International Journal of Remote Sensing*, vol. 27, no. 14, pp. 3025--3033, 2006, doi: 10.1080/01431160600589179.

[3] G. L. Feyisa, H. Meilby, R. Fensholt, and S. R. Proud, “Automated Water Extraction Index: A new technique for surface water mapping using Landsat imagery,” *Remote Sensing of Environment*, vol. 140, pp. 23--35, 2014, doi: 10.1016/j.rse.2013.08.029.

[4] K. Vos, K. D. Splinter, M. D. Harley, J. A. Simmons, and I. L. Turner, “CoastSat: A Google Earth Engine-enabled Python toolkit to extract shorelines from publicly available satellite imagery,” *Environmental Modelling & Software*, vol. 122, Art. no. 104528, 2019, doi: 10.1016/j.envsoft.2019.104528.

[5] K. Vos, M. D. Harley, K. D. Splinter, J. A. Simmons, and I. L. Turner, “Sub-annual to multi-decadal shoreline variability from publicly available satellite imagery,” *Coastal Engineering*, vol. 150, pp. 160--174, 2019, doi: 10.1016/j.coastaleng.2019.04.004.

[6] K. Vos, M. D. Harley, K. D. Splinter, A. Walker, and I. L. Turner, “Beach slopes from satellite-derived shorelines,” *Geophysical Research Letters*, vol. 47, Art. no. e2020GL088365, 2020, doi: 10.1029/2020GL088365.

[7] B. Castelle, G. Masselink, T. Scott, C. Stokes, A. Konstantinou, V. Marieu, and S. Bujan, “Satellite-derived shoreline detection at a high-energy meso-macrotidal beach,” *Geomorphology*, vol. 383, Art. no. 107707, 2021, doi: 10.1016/j.geomorph.2021.107707.

[8] K. Vos, K. D. Splinter, J. Palomar-Vazquez, *et al.*, “Benchmarking satellite-derived shoreline mapping algorithms,” *Communications Earth & Environment*, vol. 4, Art. no. 345, 2023, doi: 10.1038/s43247-023-01001-2.

[9] V. A. Nguyen, T. T. Tran, and X. H. Trieu, “Shoreline change analysis in Da Nang, Vietnam, using CoastSat: A framework for assessing algal bloom risk,” *Hue University Journal of Science: Natural Science*, vol. 134, no. 1S-3, pp. 25--37, 2025, doi: 10.26459/hueunijns.v134i1S-3.7938.

## Figure and Table Placement Plan

| IEEE manuscript location | Asset | Role in the paper |
| --- | --- | --- |
| Section II-B | Fig. 1, `fig01_study_area_and_data.png` | AOI, four target inputs, and shared-reference audit |
| Section II-C | Fig. 2, `fig02_processing_workflow.png` | Implemented workflow and proof of four target executions |
| Section III-C | Fig. 3, `fig03_representative_outputs.png` | Four-row four-case RGB, mask evidence, normalized guidance, and provenance-colored final output matrix |
| Section III-C | Fig. 4, `fig04_method_and_tide_comparison.png` | Four-case fragmentation, tide, correction, and audit diagnostics |
| Section III-C / Supplement | Fig. 5, `fig05_tidal_sensitivity_and_uncertainty.png` | Modelled water-level sensitivity and correction audit |
| Supplement / Future Work | Fig. 6, `fig06_operational_upgrade_framework.png` | Proposed future operational extension; not an implemented result |
| Supplement | Fig. 7, `fig07_four_case_awei_evidence.png` | Four independent final output maps |
| Section III-C | Table III | Core four-case diagnostic values |

**Submission control note:** Before converting this draft to the IEEE two-column template, replace the affiliation and acknowledgment placeholders, verify every scene/date against the final manifest, add the independent validation experiment if available, and retain the wording that distinguishes workflow diagnostics from positional accuracy.
