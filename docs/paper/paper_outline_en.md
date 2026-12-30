# Cloud-Gap-Aware Sentinel-2 Shoreline Mapping for Coastal Screening in Da Nang, Viet Nam

## Status and evidence rules

This document is a manuscript-ready outline, not a claim that the study is complete. It uses three explicit evidence labels during drafting:

- **AVAILABLE**: supported by current source code, metadata, logs, or rendered outputs.
- **TO RUN**: implemented or specified, but a standardized experiment still has to be executed.
- **PROPOSED**: an application-oriented extension that is not yet implemented.

Remove these labels only after the corresponding evidence has been generated and archived. In particular, shoreline continuity and tidal-shift magnitude must not be described as positional accuracy. The current repository does not contain an independent surveyed shoreline, so field bias, MAE, and RMSE remain unavailable; the synthetic benchmark reports separate algorithmic metrics against controlled truth.

The current `data/output` run and four archived `data/output_awei_target_*` snapshots are AWEI_sh runs. Their continuity and tidal-shift values are workflow diagnostics; they must not be relabeled as positional accuracy without an independent survey benchmark.

## Candidate titles

**Method-focused title for the present code base**

Cloud-Gap-Aware Sentinel-2 Shoreline Mapping Using Temporal Morphology Guidance: A Da Nang Demonstration

**Preferred application title after the proposed upgrade**

From Satellite Waterlines to Coastal Priorities: Uncertainty-Aware Shoreline Monitoring and Population-Weighted Exposure in Da Nang, Viet Nam

**Short title**

Modelled Water-Level Shoreline Monitoring in Da Nang

## Draft abstract

Frequent satellite observations can support coastal management, but cloud obstruction, instantaneous water levels, uncertain terrain gradients, and fragmented land-water contours complicate the interpretation of satellite-derived shorelines. We present a Sentinel-2 Level-2A workflow that combines a shadow-resistant AWEI_sh water-index field, a bounded score for existing contour interfaces, cloud and nodata masking, coastal-topology constraints, a temporally adjacent reference shoreline, and DEM-supported modelled water-level correction. Unlike direct substitution from a reference image, the reference shoreline is first shifted to the target acquisition water level and is then used only to supplement missing or cloud-influenced target sections subject to geometric and observational safeguards. The selected shoreline is subsequently normalized to a common vertical datum using per-vertex local normals and DEM-derived local terrain gradients.

Across four archived AWEI_sh target dates (2026-03-17, 2026-03-22, 2026-04-16, and 2026-05-06), the AWEI_sh-only candidates contained 12--19 segments, whereas the temporal-guided selector produced one segment in every case. Modeled target--reference water-level differences ranged from 0.018 to 0.149 m. Final mean and maximum horizontal correction diagnostics ranged from 17.83--21.76 m and 77.45--105.17 m, respectively. These values quantify workflow behavior and correction magnitude rather than positional accuracy because the water-level source was model-based and no independent co-temporal survey was available. The workflow provides a traceable foundation for repeated shoreline monitoring, but operational use requires local tide-gauge data, survey-based validation, wave-setup evaluation, multi-date change analysis, and explicit linkage to exposed population and assets.

**Keywords:** Sentinel-2; shoreline extraction; temporal gap filling; modelled water-level correction; coastal monitoring; uncertainty; Da Nang

**Positioning statement:** This manuscript is a processing-framework study focused on feasibility, geometric correctness, controlled synthetic validation, and sensitivity analysis. It does not claim absolute measurement of real shoreline change. Co-temporal field/survey validation and datum-controlled local water levels are required in future work.

## Research questions

1. Does modelled-water-level-normalized temporal morphology guidance reduce cloud-related shoreline fragmentation without degrading agreement with clear-pixel observations?
2. How much apparent shoreline displacement is introduced by water-level normalization, and how sensitive is it to water-level and DEM-derived terrain-gradient uncertainty?
3. How does the full workflow compare with NDWI-Otsu, MNDWI-Otsu, AWEI-Otsu, and the AWEI_sh-only ablation under identical scenes and validation data?
4. After a multi-date extension, which coastal segments combine persistent retreat, high exposure, and sufficient evidence confidence to justify operational priority?

Questions 1--2 are addressed in the current package with a full-pipeline synthetic benchmark. Its analytic or clean-scene reference is controlled algorithmic truth, not an independent field reference.

## Claimed contributions

The first three contributions and the synthetic-validation runner are supported by the present implementation. The operational priority layer remains a proposed application extension.

1. A shadow-resistant AWEI_sh water-index representation using blue, green, NIR, SWIR1, and SWIR2, with a bounded compatibility score for the existing contour/reconstruction interfaces and high-terrain controls.
2. A cloud-gap completion strategy that normalizes the temporal reference shoreline to the target water level before using its morphology.
3. Per-vertex common-datum correction using local shoreline normals, robust DEM slope windows, geometric safeguards, and traceable metadata.
4. **[PROPOSED]** An operational coastal-priority layer that separates physical shoreline hazard, human/asset exposure, vulnerability, and evidence confidence.
5. A reproducible synthetic-validation runner that overlays block, shoreline-band, and scattered cloud masks and reports transect-based cross-shore Bias, MAE, RMSE, P95, coverage, fragmentation ΔK, continuity, and slope/DEM sensitivity for three ablation branches.

---

# I. Introduction

## 1.1 Application context and problem

Coastal managers need repeatable shoreline information for erosion screening, setback planning, infrastructure maintenance, tourism management, and post-event assessment. Field surveys offer strong positional control but are often too sparse in space or time to characterize an entire urban coast. Sentinel-2 provides frequent, freely available multispectral imagery at 10-20 m resolution, making it attractive for regional monitoring. However, the shoreline visible in an optical image is an instantaneous waterline rather than a fixed geomorphic boundary. Its position is affected by tide, wave setup and runup, beach slope, image georegistration, atmospheric conditions, clouds, shadows, and the selected spectral proxy.

The Da Nang coast is a demanding application environment because urban beaches, rocky or forested headlands, embayments, engineered shorelines, river mouths, and frequent tropical cloud cover occur within the same area of interest. A workflow that produces a visually continuous line from one image can still be physically biased. Therefore, the scientific problem is not merely to extract a line, but to preserve observed target-date evidence, control the use of temporal information, normalize water levels transparently, and quantify uncertainty before the result is used as evidence of erosion or accretion.

## 1.2 Previous work

Water-index approaches commonly use NDWI, MNDWI, or AWEI to separate water and land [McFeeters, 1996; Xu, 2006; Feyisa et al., 2014]. Established satellite-derived-shoreline systems such as CoastSat combine multispectral processing, sub-pixel shoreline mapping, filtering, transect analysis, and tidal correction [Vos et al., 2019a]. A standardized benchmark of five shoreline algorithms showed that performance depends strongly on site conditions and that common inputs, ground truth, and metrics are essential for fair comparisons [Vos et al., 2023]. Water-level correction is particularly sensitive to foreshore slope, and wave setup can improve or degrade estimates depending on the site and pre-existing bias [Vos et al., 2020; Castelle et al., 2021; Vos et al., 2023].

A recent Da Nang study applied CoastSat to Landsat and Sentinel-2 imagery for 2004-2024 and reported spatially contrasting erosion and accretion trends [Nguyen et al., 2025]. This makes a single-date extraction study alone insufficiently novel. The present work should therefore be positioned around a different contribution: cloud-gap-aware target-evidence preservation, reference-to-target modelled water-level normalization before temporal supplementation, explicit uncertainty, and a proposed operational exposure product.

## 1.3 Research gap

Three gaps motivate the study.

First, a clearer image can fill cloud-obstructed shoreline sections, but direct replacement risks importing genuine temporal change or a different tidal position into the target result. A temporal guide should be normalized to the target water level and restricted to zones where target evidence is missing or demonstrably unreliable.

Second, many workflows report a corrected shoreline without retaining sufficient information to audit the correction. Operational interpretation requires the water-level source, reference datum, local slope method, shifted and skipped vertices, displacement distribution, clipping, and geometry-validity checks.

Third, a technically accurate shoreline is not yet a decision product. Application value emerges only when repeated shoreline change is linked to the location of people, buildings, roads, tourism facilities, and other vulnerable assets, while keeping hazard, exposure, vulnerability, and confidence as separately interpretable components.

## 1.4 Objective and hypotheses

The immediate objective is to characterize whether a modelled-water-level-normalized temporal guide changes shoreline completeness under cloud obstruction while maintaining clear-observation consistency. The current archive supports workflow diagnostics, not a claim of improved positional accuracy. The extended objective is to transform a validated multi-date shoreline series into an uncertainty-aware coastal-priority map.

The hypotheses are:

- H1: temporal guidance reduces shoreline fragmentation and increases transect coverage relative to the AWEI_sh-only candidate.
- H2: normalizing the reference shoreline before supplementation reduces systematic cross-shore disagreement caused by different acquisition water levels.
- H3: improvements in continuity do not necessarily imply lower positional error; independent surveyed validation is required.
- H4: operational priorities differ from physical retreat hotspots after population and asset exposure are incorporated.

## 1.5 Contributions and paper organization

End the introduction with the four contributions listed above and a one-sentence guide to Sections II-V. Avoid describing the current method as “accurate,” “validated,” or “operational” until the corresponding experiments are complete.

![Figure 1. Study area and remote-sensing inputs.](figures/fig01_study_area_and_data.png)

Include [Table 1](tables/table01_data_inventory.md) at the end of this section or in Section II.

---

# II. Study Area and Data

## 2.1 Study area

The configured area of interest covers approximately 108.100-108.347 degrees E and 16.040-16.186 degrees N in Da Nang, central Viet Nam. It includes Da Nang Bay, the Son Tra Peninsula, urban ocean-facing beaches, the lower Han River corridor, harbor and engineered shorelines, and cloud-prone inland terrain. The processing grid is UTM zone 48N (EPSG:32648). **[TO ADD: coast length, land area, tidal regime, seasonal monsoon and wave-climate description from authoritative local or national sources.]**

For analysis, divide the coast into morphology and management strata rather than treating the AOI as homogeneous:

1. open sandy urban beaches;
2. semi-enclosed bay beaches;
3. rocky or steep headlands;
4. engineered harbor and revetment sections;
5. river and estuary margins.

This stratification is important because the waterline proxy, foreshore slope, wave processes, and plausible intervention differ among classes. It plays a role analogous to local climate zones in the urban-cooling reference study: it controls within-city heterogeneity before relationships are aggregated.

## 2.2 Sentinel-2 imagery

The paper evidence uses four archived target acquisitions: `S2B_48PZC_20260317_0_L2A`, `S2C_48PZC_20260322_0_L2A`, `S2B_48PZC_20260416_0_L2A`, and `S2B_48PZC_20260506_0_L2A`. All four use the common reference scene `S2C_48PZC_20260302_0_L2A`, with an approximately 99.68% reference AOI clear fraction. Target scene cloud-cover metadata ranges from 14.8% to 25.7%, and loaded target AOI clear fraction ranges from 63.8% to 90.9%.

The pipeline accesses cloud-optimized GeoTIFF assets through a STAC API. It uses B02 (blue), B03 (green), B04 (red), B08 (near infrared), B11 (SWIR1), B12 (SWIR2), and the Scene Classification Layer. All inputs are cropped and aligned to a common 10 m target grid. B11, B12, and SCL are resampled with methods appropriate to continuous reflectance and categorical masks, respectively.

**[TO RUN for the empirical paper]** Extend the four-case archive into a larger multi-date collection rather than treating these four target-reference demonstrations as a trend sample. Predefine inclusion rules based on AOI clear fraction, water-level range, sun glint, acquisition geometry, and minimum alongshore coverage. Archive both accepted and rejected scene lists to prevent selection bias.

## 2.3 Topography, tide, waves, and auxiliary data

The current run uses a cached Copernicus DEM GLO-30 product aligned to the Sentinel-2 grid. It supports a high-elevation/steep-terrain score penalty and provides a DEM-derived local terrain-gradient variable for water-level displacement. Because a global DEM may not resolve the intertidal profile or coastal structures, the resulting gradient should be treated as a prior, not a validated beach-face slope, until compared with beach profiles, LiDAR, UAV photogrammetry, or RTK-GNSS observations.

Water levels and sea-state diagnostics were obtained from Open-Meteo Marine in the current run. The metadata labels the source quality as `medium` and the reference datum as `global_mean_sea_level`. This source is suitable for workflow screening but should not be the sole basis for absolute coastal-change claims. The preferred hierarchy for publication is local tide-gauge observations with a documented datum, a validated regional or global tide model, and only then a generic marine API or harmonic fallback.

The current run also stores wave height, period, direction, wind-wave height, swell height, and current velocity. These variables are diagnostic only; wave setup is not yet included in the horizontal correction.

## 2.4 Validation data

No independent surveyed shoreline is included in the current repository. The empirical study must add co-temporal, datum-matched reference shorelines derived from at least one of the following:

- RTK-GNSS or total-station beach surveys;
- UAV orthomosaics and digital surface models tied to ground control;
- airborne or terrestrial LiDAR;
- manually interpreted very-high-resolution imagery with an explicit proxy and interpreter uncertainty.

The target validation proxy must match the corrected satellite shoreline definition. For example, a satellite waterline corrected to mean sea level should be compared with an MSL contour from a survey, not an unspecified vegetation edge.

## 2.5 Operational exposure data — proposed extension

To support practical decisions, add gridded population, building footprints and use classes, road networks, tourism facilities, hospitals, schools, utilities, and coastal-defense assets. Record the reference year, positional resolution, completeness, and privacy constraints for each dataset. Exposure must be calculated inside transparent setback or scenario buffers rather than being embedded in an opaque composite score.

---

# III. Methodology

## 3.1 Overall workflow

Figure 2 summarizes the implemented workflow. A target branch extracts observed water evidence; a reference branch extracts a clearer shoreline and normalizes it to the target water level; the branches merge only during constrained temporal completion. The selected target shoreline is then refined and normalized to a common datum. Every correction step writes diagnostic metadata.

![Figure 2. Implemented shoreline workflow and required evaluation branch.](figures/fig02_processing_workflow.png)

Include [Table 2](tables/table02_method_configuration.md) after this overview.

## 3.2 Preprocessing and masks

All spectral bands are read as reflectance-compatible arrays, cropped to the AOI, and aligned to the green-band grid. RGB composites are generated for visual checks. SCL classes 0, 1, 3, 8, 9, 10, and 11 are blocked as nodata, defective, shadow, cloud, cirrus, or snow/ice categories. A spectral clear-mask fallback is available where SCL or QA information is incomplete. Cloud masks are retained separately from land support and nodata masks so that the pipeline can distinguish missing observations from observed non-water surfaces.

Document the resampling algorithm used for each band, the reflectance scaling, the target affine transform, and any scene co-registration. **[TO ADD]** Quantify inter-scene registration error using stable control features or an image-registration procedure, since apparent shoreline change can otherwise inherit sensor misalignment.

## 3.3 Spectral indices and bounded AWEI water score

The normalized difference water index and modified normalized difference water index are

$$
NDWI = \frac{\rho_{green}-\rho_{NIR}}{\rho_{green}+\rho_{NIR}},
$$

$$
MNDWI = \frac{\rho_{green}-\rho_{SWIR}}{\rho_{green}+\rho_{SWIR}}.
$$

The production model uses the shadow-resistant AWEI variant

$$
AWEI_{sh} = \rho_{blue} + 2.5\rho_{green} - 1.5(\rho_{NIR}+\rho_{SWIR1}) - 0.25\rho_{SWIR2}.
$$

The decision threshold is $AWEI_{sh}=0$. The implementation maps the index to a bounded compatibility score for downstream interfaces that require a [0,1] field:

$$
z = 12(AWEI_{sh} - 0.0) - \Pi_{terrain},
$$

and the bounded compatibility score is

$$
S_{AWEI}=\frac{1}{1+e^{-z}}.
$$

The terrain penalty is applied only where both elevation and slope exceed configured coastal thresholds. This suppresses water-like mountain shadows without penalizing low-elevation beaches. The current configuration uses a weight of 0.5, a slope threshold of 18 degrees, an elevation threshold of 8 m, and a maximum logit penalty of 4. Before the terrain penalty, score 0.5 is exactly equivalent to the AWEI_sh threshold of zero. NDWI and MNDWI remain available as comparison baselines, not as the production core.

The bounded score should be described as AWEI evidence, not as calibrated probability: the sigmoid maps a hand-specified index score into [0,1] without probabilistic labels. Report calibration only if Brier score, reliability curves, or an equivalent procedure is added.

## 3.4 Topology-constrained shoreline extraction

The pipeline thresholds the bounded AWEI_sh score at 0.5, applies morphological cleanup, retains the coastal water domain, suppresses unsupported inland branches, and extracts sub-pixel contours after threefold upsampling. Cloud-influenced vertices can be excluded or retained only when the selected workflow permits controlled completion. Short, isolated, or unsupported components are filtered before geometric refinement.

The sub-pixel contour is a geometric interpolation of the image-derived field; it does not create new observational information beyond the native sensor resolution. State this limitation explicitly.

## 3.5 Temporal morphology guidance

The clearer reference scene is processed independently using the same spectral workflow. Before its shoreline can guide the target, the pipeline checks its water-level metadata, grid compatibility, and local DEM support. The reference shoreline is then shifted from the reference acquisition water level to the target water level.

Temporal supplementation is restricted by missing-distance thresholds, endpoint distances, maximum bridge length, cloud-influence ratios, clear-region openness, observed anchors, and reference-shape safeguards. The reference therefore supplies morphology where target observations are absent; it is not a wholesale replacement for the target shoreline. Detours, spikes, and near-closed loops associated with cloud edges are regularized only when supported by the reference and the cloud context.

An ablation must evaluate at least:

1. AWEI_sh-only shoreline;
2. temporal guide without water-level normalization;
3. modelled-water-level-normalized temporal guide;
4. modelled-water-level-normalized guide plus final geometry safeguards.

## 3.6 Modelled water-level normalization and common-datum correction

For a vertical water-level difference $\Delta z$ and local rise/run slope $s$, the first-order cross-shore displacement is

$$
\Delta x = \frac{\Delta z}{s}.
$$

The implementation applies this displacement per vertex along the local shoreline normal. The slope variable is a DEM-derived local terrain gradient, not a validated beach-face slope. It is estimated robustly from a DEM window with a 2-pixel radius and the 50th percentile, subject to a minimum slope of 1%, a maximum horizontal shift of 250 m, and a maximum reference elevation of 20 m. The shift profile is smoothed with $\sigma=3$ vertices and is rejected or clipped when geometric safeguards fail.

Two physically different corrections must be reported separately:

- reference-to-target normalization before temporal supplementation;
- target-to-common-datum correction after the final target shoreline is selected.

**[PROPOSED]** Add wave setup as a separately switchable correction and compare tide-only with tide-plus-setup against ground truth. Do not assume that adding setup always improves accuracy.

## 3.7 Multi-baseline evaluation

The repository contains NDWI-Otsu, MNDWI-Otsu, MNDWI fixed-zero, AWEI-Otsu, and matched-refinement baselines, but the current production CLI does not execute or report them. Integrate these baselines into a reproducible experiment runner.

For each validation date:

1. construct fixed cross-shore transects from a stable baseline;
2. intersect the predicted and reference shorelines with identical transects;
3. report valid-intersection coverage;
4. calculate signed bias, median absolute error, MAE, RMSE, standard deviation, and percentages within 10, 20, and 30 m;
5. bootstrap transects and dates for 95% confidence intervals;
6. report results by coastal morphology class as well as globally.

Do not use a consensus of spectral baselines as “ground truth.” Consensus is useful as an internal stability diagnostic, whereas accuracy requires an external reference.

## 3.8 Multi-date shoreline change — proposed extension

After per-date validation, calculate shoreline position time series at each transect. Recommended change metrics are:

- net shoreline movement (NSM);
- shoreline change envelope (SCE);
- end-point rate (EPR) for a transparent two-date summary;
- linear regression rate (LRR) with confidence intervals for multi-date trends;
- event-scale maximum retreat and recovery time;
- fraction of valid observations and median positional uncertainty.

Trend estimation must avoid treating dense clusters of observations as independent if they share the same storm, tide source, or reference image. Use temporal block bootstrapping or an equivalent dependence-aware method.

## 3.9 Operational hazard, exposure, and priority — proposed extension

Keep physical and social components separate.

Define a transparent physical hazard score $H_j$ for coastal segment $j$ from robust negative trend, extreme retreat frequency, and persistence. Define exposure $E_j$ as the population or asset quantity within an observed or scenario-based retreat buffer. Define vulnerability $V_j$ from explicit, reviewable classes such as critical-facility function, evacuation difficulty, or construction type. Let $C_j$ be evidence confidence derived from validation error, observation count, temporal coverage, and input quality.

A screening priority may be written as

$$
P_j = H_j E_j V_j C_j,
$$

but publish $H_j$, $E_j$, $V_j$, and $C_j$ separately. The composite score is for ranking, not a physical law.

The design lesson from Li et al. (2024) is to distinguish a physical environmental effect from the benefit or impact experienced by people. For shoreline management, a high retreat rate on an unoccupied segment and a moderate retreat rate in front of dense infrastructure are different decision problems.

## 3.10 Robustness and uncertainty analysis

Pre-register the following tests:

- one-year versus multi-year scene windows;
- Sentinel-2-only versus Sentinel-2 plus Landsat;
- 10 m versus coarser analysis grids;
- local tide gauge versus FES/pyTMD versus screening marine API;
- constant slope versus DEM-local slope versus surveyed profiles;
- tide-only versus tide-plus-wave-setup correction;
- NDWI, MNDWI, AWEI, AWEI_sh-only, and the full pipeline;
- alternative reference dates and leave-one-reference-out tests;
- 100, 300, and 500 m exposure/accessibility neighborhoods;
- sensitivity of priority rankings to hazard, exposure, vulnerability, and confidence weights.

The positional uncertainty induced by water-level error alone is approximately $\sigma_z/s$. Figure 5 demonstrates why low-gradient terrain gradients are most sensitive. The archived slope-floor sensitivity is an offline modelled diagnostic, not a full-pipeline rerun. A fuller propagation should include water-level error, terrain-gradient error, georegistration, spectral delineation, and survey uncertainty.

---

# IV. Results and Discussion

This section deliberately merges the requested Results and Discussion chapters. Each result subsection should present the map or number, state its evidentiary status, interpret it, compare it with previous work, and finish with a limitation or practical implication.

## 4.1 Current map products

The four archived AWEI_sh runs each produced an RGB input, clear/cloud and land-support diagnostics, a temporal reference guide, an AWEI_sh-only candidate, a selected shoreline, and before/after tidal-correction overlays. Figure 3 reorganizes the visual scene evidence into four rows following the implemented processing order for all four target dates: target RGB observation; categorical clear/cloud and land-mask evidence with the AWEI_sh-only candidate; the cached reference shoreline after reference-to-target normalization; and the final selected shoreline colored red for observed segments and green for connected/reconstructed segments. The red/green source assignment is an explicit offline inference from final geometry proximity and the clear mask, not an archived per-vertex pipeline label. The upper-west small-harbour contour identified by cross-case comparison is suppressed for cases B–D in this publication overlay only; archived rasters and GeoJSON geometries remain unchanged.

![Figure 3. Four-row four-case processing outputs.](figures/fig03_representative_outputs.png)

The selected line follows the main coastal and island boundaries across the AOI, including cloud-influenced areas. Visual continuity alone does not establish that all supplements correspond to the target-date waterline. Report zoomed examples from at least one sandy beach, one engineered shore, one rocky headland, and one cloud gap, paired with surveyed or manually reviewed evidence.

## 4.2 Candidate selection and fragmentation

Across the four archived AWEI_sh cases, the score-only candidate has 12--19 segments and the selected temporal-guided candidate has one segment in every case. These counts are continuity diagnostics and must not be presented as AWEI_sh positional accuracy. The final reference-shape guard rejects candidates that drift excessively from the phase-2 reference, while clear-observation anchors and the land-boundary guard constrain the selected line.

This is evidence that the workflow changes topology and continuity, not evidence that error decreased. The key test is whether transect coverage improves while bias and MAE remain stable or decrease in independently observed clear and cloudy zones.

![Figure 4. Four-case method and modelled water-level diagnostics.](figures/fig04_method_and_tide_comparison.png)

## 4.3 Water-level normalization diagnostics

Across the four cases, the modeled target--reference water-level difference ranged from 0.018 to 0.149 m. Reference normalization produced mean shifts of 0.42--3.44 m and maximum shifts of 1.82--14.95 m. The final common-datum step produced mean shifts of 17.83--21.76 m and maximum shifts of 77.45--105.17 m, with no clipped vertices in the archived runs. The range is physically plausible under the inverse slope relationship: the same vertical water-level offset produces a much larger horizontal displacement on a low-gradient surface. However, a global DEM and model water level can amplify uncertainty in exactly these areas.

![Figure 5. Modelled water-level sensitivity with four-case execution audit.](figures/fig05_tidal_sensitivity_and_uncertainty.png)

Interpret the shift distribution spatially. The current package supplies offline slope-floor and per-vertex modelled displacement diagnostics; it does not contain the archived before/after coordinate arrays. Add alongshore plots of the DEM-derived terrain gradient, applied shift, skipped vertices, water-level source quality, and shoreline class when the runtime trace is retained. Extremely large shifts should trigger a review flag even if they remain below the global cap.

## 4.4 Synthetic ablation results and field accuracy gate

Insert [Table 3](tables/table03_current_run_results.md) for current diagnostics and [Table 6](tables/table06_synthetic_validation.md) for the controlled algorithmic benchmark. The synthetic table may be reported now, but the field-accuracy block below remains a submission gate.

In the default synthetic run, the full reference-to-target normalized branch reduced MAE by 3.429 m relative to reference supplementation without tide normalization and increased valid-transect coverage by 29.630 percentage points relative to AWEI_sh-only. Its MAE was effectively unchanged relative to AWEI_sh-only because that comparison scores only transects where the target-only line exists. This is the correct interpretation of missing-data coverage and avoids treating unobserved cloud gaps as zero error.

> **Required result block:** Across $N$ co-temporal validation dates and $M$ independent transects, the full workflow achieved bias = **[TBD]** m, MAE = **[TBD]** m, RMSE = **[TBD]** m, and valid-transect coverage = **[TBD]**%. Relative to AWEI_sh-only extraction, modelled-water-level-normalized temporal guidance changed MAE by **[TBD]** m and coverage by **[TBD]** percentage points. Effects were strongest in **[TBD coastal class]** and weakest in **[TBD coastal class]**.

Populate [Table 4](tables/table04_comparison_protocol.md) only with methods run on identical data. Report effect sizes and confidence intervals, not just p-values. If CoastSat cannot be executed on the same scenes, discuss it as contextual literature rather than placing unrelated published errors next to the current method.

## 4.5 Multi-date shoreline dynamics — proposed application result

After implementing the batch time-series module, present:

- a map of median shoreline-change rate and 95% confidence interval by transect;
- time series for representative stable, erosional, accretional, and engineered sections;
- event-scale retreat/recovery around high-wave periods;
- observation count, quality, and uncertainty maps;
- comparison with the 2004-2024 Da Nang CoastSat study without duplicating its contribution.

The novelty should be tested explicitly: does the cloud/tide-aware method recover more valid observations, reduce water-level-related variance, or change hotspot confidence compared with a standard workflow?

## 4.6 Operational exposure and intervention priorities — proposed application result

Figure 6 illustrates the proposed extension from physical geometry to decisions.

![Figure 6. Proposed operational upgrade framework.](figures/fig06_operational_upgrade_framework.png)

Report separate maps for physical hazard, exposed population, exposed assets, vulnerability, and evidence confidence before showing any composite priority. Scenario maps may compare:

1. present shoreline trend with no intervention;
2. setback enforcement at alternative distances;
3. localized beach nourishment or dune restoration;
4. nature-based buffers where morphologically suitable;
5. engineered protection only where consequence and feasibility justify it.

The analysis should not imply that a remotely sensed trend alone proves causality or selects a specific intervention. Local sediment budgets, engineering constraints, ecological impacts, community priorities, and legal responsibilities require additional evidence.

## 4.7 Comparison with prior research

The present method shares the use of multispectral water evidence, sub-pixel contouring, transects, and water-level correction with established shoreline systems. Its intended distinguishing feature is controlled temporal completion: the reference is normalized using modelled water levels before it is allowed to supplement cloud-related gaps, and its use is audited through observed anchors, cloud context, topology, and metadata.

The 2023 benchmark provides a demanding standard: use common inputs, external ground truth, multiple sites or coastal settings, and reproducible metrics. The Da Nang CoastSat study already provides a long historical trend analysis, so the proposed paper should emphasize methodological evidence under clouds and water-level variability, uncertainty-aware local validation, and decision-weighted exposure rather than claiming novelty from multi-decadal mapping alone.

The urban-green cooling paper contributes a transferable application logic. It separates cooling efficiency, total cooling capacity, and population-weighted benefit; controls within-city heterogeneity using local climate zones; tests multiple spatial grains and time windows; and evaluates improvement scenarios. The analogous shoreline paper should separate extraction quality, physical coastal hazard, and population/asset-weighted impact; stratify by coastal morphology; repeat robustness tests; and explore transparent adaptation scenarios.

## 4.8 Generalizability

The spectral and geometric workflow is potentially transferable to other optically visible coasts, but configuration and expected error will vary with turbidity, waves, tidal range, beach slope, shoreline type, engineered structures, shadow, and water-land contrast. Test generalization on at least one open sandy beach outside the calibration AOI and one non-sandy or engineered segment. Report failure cases rather than averaging them away.

## 4.9 Limitations

The current evidence has six major limitations:

1. four target-reference demonstrations share one reference date and are insufficient for trend or generalization claims;
2. no independent surveyed shoreline is available;
3. the water-level source is model-based and marked medium quality;
4. the global DEM may not represent intertidal slopes or structures;
5. wave setup, runup, and georegistration uncertainty are not incorporated into the final uncertainty;
6. the current CLI does not execute the implemented baselines or multi-date analysis.

These limitations determine the upgrade order in the accompanying application plan.

---

# V. Conclusion

## 5.1 Draft conclusion supported by current evidence

This study presents a traceable Sentinel-2 shoreline workflow that combines AWEI_sh water evidence, cloud-aware topology, modelled-water-level-normalized temporal morphology guidance, robust DEM-supported horizontal correction, and explicit diagnostic metadata. Across four archived Da Nang target cases, temporal guidance produced one selected segment while AWEI_sh-only fragmentation varied from 12 to 19 segments. Modelled water-level correction produced spatially variable horizontal displacements up to 105.17 m. The magnitude of these shifts shows that instantaneous water level and DEM-derived terrain gradient cannot be ignored when comparing satellite waterlines.

The current results demonstrate workflow behavior, not absolute positional accuracy. Independent co-temporal shoreline surveys, datum-controlled water levels, standardized baseline comparisons, multi-date testing, and propagated uncertainty are required before the method can support empirical accuracy or shoreline-trend claims.

## 5.2 Application contribution after upgrade

After validation and time-series extension, the workflow can support coastal management by separating physical retreat hazard from the distribution of exposed people and assets and from the confidence of the underlying evidence. This separation makes the outputs more useful and auditable than a single shoreline map or opaque risk score.

## 5.3 Future development

Priority developments are local gauge and survey ingestion, benchmark automation, multi-date transect analysis, wave-setup ablation, uncertainty propagation, morphology-aware models, and exposure/scenario mapping. These steps should be completed in that order because application complexity cannot compensate for missing geometric validation.

---

# Figure and table plan

| Item | Content | Status | Paper location |
|---|---|---|---|
| Figure 1 | Study-area RGB, Viet Nam locator, and current input summary | Rendered | Section II |
| Figure 2 | Implemented workflow plus required evaluation branch | Rendered | Section III |
| Table 1 | Data inventory and sensor specifications | Generated | Section II |
| Table 2 | Method parameters and configuration | Generated | Section III |
| Figure 3 | Four-row four-case target RGB, mask evidence, normalized guidance, and provenance-colored final shoreline matrix | Rendered | Section IV.1 |
| Table 3 | Current diagnostics and missing independent metrics | Generated | Section IV.2-4 |
| Figure 4 | Four-case fragmentation, modelled water levels, correction magnitudes, and audit table | Rendered | Section IV.2-3 |
| Figure 5 | Modelled water-level/terrain-gradient sensitivity, four-case audit, and correction signatures | Rendered | Section IV.3 |
| Table 4 | Standardized baseline and literature-comparison protocol | Generated; numeric experiment pending | Section IV.4 |
| Table 6 | Synthetic cloud-mask ablation: Bias, MAE, RMSE, P95, cross-shore coverage, ΔK, and continuity | Generated by `scripts/run_synthetic_validation.py` | Section IV.4 |
| Figure 6 | Proposed hazard-exposure-priority framework | Rendered as proposed concept | Supplement / Section IV.6 |
| Figure 7 | Four independent final AWEI_sh outputs and reproducibility evidence | Rendered | Section IV.2 |
| Figure 8 | Synthetic cloud-mask error distributions and ablation by mask family | Generated by `scripts/run_synthetic_validation.py` | Supplement / Section IV.4 |
| Future Figure 9 | Multi-date change rate, uncertainty, and representative time series | PROPOSED | Section IV.5 |
| Future Figure 10 | Population/asset exposure and intervention scenarios | PROPOSED | Section IV.6 |

# Minimum submission gates

- [ ] At least one independent, datum-matched validation source is available.
- [ ] Bias, MAE, RMSE, coverage, and confidence intervals are reported by coastal class.
- [ ] NDWI, MNDWI, AWEI, AWEI_sh-only, and full-pipeline comparisons use identical inputs.
- [ ] Temporal-reference leakage is excluded through date-level separation and leave-one-reference-out testing.
- [ ] Tide-source and slope sensitivity are quantified; wave setup is tested rather than assumed.
- [ ] At least one multi-date period supports any erosion/accretion statement.
- [ ] All figures identify whether values are observed, modeled diagnostics, or scenarios.
- [ ] Synthetic results are labelled algorithmic validation and are not substituted for field accuracy.
- [ ] Code, configuration, scene list, rejection log, vector outputs, and figure scripts are archived.

# Core references

The complete citation records are in [references.bib](references.bib).

- Castelle, B. et al. (2021). Satellite-derived shoreline detection at a high-energy meso-macrotidal beach. *Geomorphology*, 383, 107707. https://doi.org/10.1016/j.geomorph.2021.107707
- Feyisa, G. L. et al. (2014). Automated Water Extraction Index: A new technique for surface water mapping using Landsat imagery. *Remote Sensing of Environment*, 140, 23-35. https://doi.org/10.1016/j.rse.2013.08.029
- Li, Y. et al. (2024). Green spaces provide substantial but unequal urban cooling globally. *Nature Communications*, 15, 7108. https://doi.org/10.1038/s41467-024-51355-0
- McFeeters, S. K. (1996). The use of the Normalized Difference Water Index (NDWI) in the delineation of open water features. *International Journal of Remote Sensing*, 17(7), 1425-1432. https://doi.org/10.1080/01431169608948714
- Nguyen, V. A., Tran, T. T., & Trieu, X. H. (2025). Shoreline change analysis in Da Nang, Vietnam, using CoastSat: A framework for assessing algal bloom risk. *Hue University Journal of Science: Natural Science*, 134(1S-3), 25-37. https://doi.org/10.26459/hueunijns.v134i1S-3.7938
- Vos, K. et al. (2019a). CoastSat: A Google Earth Engine-enabled Python toolkit to extract shorelines from publicly available satellite imagery. *Environmental Modelling & Software*, 122, 104528. https://doi.org/10.1016/j.envsoft.2019.104528
- Vos, K. et al. (2019b). Sub-annual to multi-decadal shoreline variability from publicly available satellite imagery. *Coastal Engineering*, 150, 160-174. https://doi.org/10.1016/j.coastaleng.2019.04.004
- Vos, K. et al. (2020). Beach slopes from satellite-derived shorelines. *Geophysical Research Letters*, 47, e2020GL088365. https://doi.org/10.1029/2020GL088365
- Vos, K. et al. (2023). Benchmarking satellite-derived shoreline mapping algorithms. *Communications Earth & Environment*, 4, 345. https://doi.org/10.1038/s43247-023-01001-2
- Xu, H. (2006). Modification of normalised difference water index (NDWI) to enhance open water features in remotely sensed imagery. *International Journal of Remote Sensing*, 27(14), 3025-3033. https://doi.org/10.1080/01431160600589179
