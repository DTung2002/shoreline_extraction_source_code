# IEEE-ready content draft

This draft is the concise manuscript layer for the current repository state. It is intentionally narrower than a final empirical paper: it reports the four archived AWEI_sh runs, while reserving accuracy and shoreline-change claims for an independent validation experiment.

## Proposed title

**Cloud-Gap-Aware Sentinel-2 Shoreline Mapping Using AWEI_sh and Temporal Morphology Guidance: A Four-Case Demonstration in Da Nang, Viet Nam**

## Abstract

Frequent optical satellite observations can support coastal monitoring, but cloud obstruction, instantaneous water level, uncertain terrain gradient, and fragmented land--water contours complicate the interpretation of satellite-derived shorelines. This paper proposes and tests a Sentinel-2 Level-2A processing framework, with emphasis on feasibility, algorithmic geometry, and sensitivity rather than absolute measurement of real shoreline change. The framework combines the shadow-resistant AWEI_sh water index, a bounded index-derived score, cloud and nodata masking, topology-constrained contour extraction, a temporally adjacent reference shoreline, and DEM-supported modelled water-level correction. The reference shoreline is first shifted to the target acquisition water level and is then used only to supplement target sections that pass geometric and observational safeguards. The selected shoreline is subsequently shifted to a common datum using per-vertex local normals and DEM-derived local terrain gradients. Four target dates in Da Nang (17 March, 22 March, 16 April, and 6 May 2026) were processed with a common 2 March 2026 reference scene, and a controlled synthetic benchmark was added for artificial cloud masks. The AWEI_sh-only candidates contained 12--19 shoreline segments, whereas the temporal-guided selector produced one connected output in all four cases. Modelled target--reference water-level differences ranged from 0.018 to 0.149 m, and final mean and maximum horizontal correction diagnostics ranged from 17.83--21.76 m and 77.45--105.17 m, respectively. These values demonstrate reproducible workflow behavior and correction sensitivity, not absolute positional accuracy. Co-temporal field/survey validation and local datum-controlled water levels remain necessary future work.

**Index Terms--** Sentinel-2, AWEI_sh, shoreline extraction, temporal gap completion, modelled water-level correction, coastal monitoring, Da Nang.

## I. Introduction: application motivation

Shoreline information is used for erosion screening, setback planning, infrastructure inspection, tourism management, and post-event assessment. Field surveys provide strong positional control but are expensive to repeat over an urban coast. Sentinel-2 supplies frequent, freely available multispectral observations, yet its visible waterline is an instantaneous physical proxy affected by tide, waves, beach slope, clouds, shadows, registration, and spectral ambiguity.

The Da Nang coast is a useful stress test because sandy beaches, rocky or vegetated headlands, embayments, engineered shorelines, river mouths, and dense urban development occur within one AOI. A continuous line produced by one image may therefore be useful for screening but unsafe to interpret as a fixed geomorphic boundary. The practical requirement is a traceable system that preserves clear target-date evidence, uses temporal information only in unsupported areas, normalizes water level before geometry is transferred, and exposes the assumptions that control the final line.

The contribution of this work is a reproducible processing design rather than a claim of final shoreline accuracy. The current outputs provide a controlled four-case demonstration, a clean-scene synthetic benchmark with known geometry, and a slope/water-level sensitivity audit. These experiments test feasibility and error propagation; they do not replace co-temporal field validation or prove measured real-world shoreline change.

## II. Contributions

The paper makes the following implementation-level contributions:

1. A shadow-resistant AWEI_sh water-index core using blue, green, NIR, SWIR1, and SWIR2 reflectance, mapped to a bounded score for existing contour interfaces. A terrain penalty is applied only where high elevation and slope jointly indicate a likely water-like topographic shadow.
2. A constrained temporal-completion mechanism. A clearer reference acquisition is processed independently, normalized from its modeled water level to the target modeled water level, and admitted only where target evidence is missing or cloud-influenced and geometric safeguards are satisfied.
3. A common-datum geometric correction that operates per vertex along local shoreline normals and uses robust DEM slope windows, shift smoothing, maximum-shift protection, clear-observation anchoring, reference-shape guards, and a land-boundary guard.
4. An auditable multi-case output package containing shoreline maps, phase products, JSON metadata, logs, correction overlays, and a paper-ready evidence table. This package is directly useful for screening and for planning the next validation campaign.

The operational priority layer that combines physical hazard, exposure, vulnerability, and evidence confidence is a proposed extension, not a result of the current implementation.

## III. Method summary

### A. Spectral water evidence

The production index is the shadow-resistant AWEI variant

\[
\mathrm{AWEI}_{sh}=\rho_{blue}+2.5\rho_{green}-1.5(\rho_{NIR}+\rho_{SWIR1})-0.25\rho_{SWIR2}.
\]

The threshold is AWEI_sh = 0. The implementation maps this index to a bounded score using a sigmoid so that existing contour interfaces can operate on a [0, 1] field. The score is an evidence representation, not a calibrated probability. The 0.5 score level corresponds to the unpenalized AWEI_sh = 0 threshold. NDWI, MNDWI, and alternative thresholding methods remain comparison baselines and are not used as the production core in the reported runs.

### B. Cloud-aware topology and temporal morphology

Sentinel-2 L2A bands and SCL information are resampled to a common target grid. Cloud and nodata masks are retained as spatial evidence rather than treated as ordinary land. The target branch extracts the observed AWEI_sh contour and applies topology and component safeguards. A clearer reference branch is processed with the same spectral representation. Before the reference can fill a target gap, the pipeline checks scene compatibility, water-level validity, anchor distance, cloud context, openness, and reference-shape consistency. This prevents direct substitution of a different date over the entire shoreline.

### C. Modelled water-level normalization and geometry safeguards

The reference shoreline is shifted to the target water level before temporal supplementation. The selected line is then shifted to the configured common datum. For a DEM-derived local terrain-gradient estimate $s$ and water-level difference $\Delta z$, the first-order horizontal displacement is $\Delta x=\Delta z/s$. The implementation estimates the gradient from a robust DEM window and translates each vertex along its local normal. Shift profiles are smoothed, and vertices that cannot be supported by valid slope or geometry checks are skipped or constrained. The output records the source water level, target level, terrain-gradient diagnostics, shifted and skipped vertices, clipped vertices, and safeguard decisions.

## IV. Experimental design and current evidence

Four target acquisitions were processed with the same reference date (2 March 2026), AWEI_sh production core, temporal-guidance policy, and common-datum configuration. The target scenes had scene-level cloud metadata between 14.8% and 25.7%, while the loaded target AOI clear fraction ranged from 63.8% to 90.9%. The reference AOI clear fraction was approximately 99.7% in the archived runs. A separate network-free synthetic run overlays block, shoreline-band, and scattered masks on a known clean scene and evaluates three ablation branches on identical transects.

Table I lists the data inventory, Table II gives the method configuration, and Table V reports the four-case diagnostics. Figures 3–5 expose the four executions through scene-specific outputs, grouped fragmentation/tide/correction plots, and a tide-sensitivity audit; Figure 7 provides the corresponding final-output maps. This design is a reproducibility check across target conditions, not a statistical validation sample: all four cases share one reference date and no independent surveyed shoreline is available.

## V. Results and discussion

### A. Multi-case continuity behavior

The AWEI_sh-only candidates contained 13, 13, 12, and 19 shoreline segments for the four target dates, respectively. The selected temporal-guided output contained one segment in every case. This consistent selection indicates that the temporal branch is active and that the topology/refinement stages can produce a connected representation under the tested cloud conditions. It does not by itself show that the connected line is more accurate. The appropriate validation question is whether the added sections agree with independent observations on fixed transects, particularly within clear target areas and at the boundaries of cloud gaps.

### B. Water-level and correction diagnostics

The target--reference modelled water-level differences were 0.018, 0.128, 0.149, and 0.068 m. Reference-to-target normalization therefore produced mean shifts of 0.42--3.44 m and maximum shifts of 1.82--14.95 m. The final common-datum correction produced mean shifts of 17.83--21.76 m and maximum shifts of 77.45--105.17 m. No archived run clipped vertices at the configured maximum-shift rule. These values are important operational diagnostics: the same water-level offset can produce a much larger horizontal displacement on a low-gradient surface. The archived slope export shows that this variable is a DEM-derived local terrain gradient with a high-impact 1% floor, not a validated beach-face slope. The values must not be reported as MAE, RMSE, or positional error.

The boundary guard snapped 88--110 vertices per run to the supported land boundary. This behavior should be treated as a quality-control signal. It identifies where spectral/topological geometry and the mapped land boundary disagree, and it motivates focused review of the eastern boundary and other complex shore segments. It is not evidence that the guard has recovered the true shoreline.

### C. Practical value of the current output

The immediate practical value is an auditable screening product. A coastal analyst receives a final line together with the RGB image, AWEI_sh score field, candidate and selected shoreline maps, tidal-correction overlays, JSON provenance, and logs. This allows the analyst to distinguish observed target evidence from temporal supplements and to prioritize field checks where the pipeline applied large corrections, boundary snaps, or cloud-gap completion.

For a local authority, the workflow can support three near-term uses: (1) rapid post-event or post-storm screening when field access is limited, (2) identification of shoreline sections that require survey or maintenance attention, and (3) consistent preparation of inputs for later transect-based erosion and exposure analysis. It should not yet be used alone to authorize setback distances, quantify erosion rates, or rank adaptation projects.

## VI. Limitations and validation plan

The current evidence has five central limitations. First, four target dates sharing one reference acquisition do not establish generalization. Second, no co-temporal RTK, UAV, LiDAR, or other surveyed shoreline is available, so bias, MAE, RMSE, and confidence intervals cannot be reported. Third, the water levels come from a model-based marine source recorded with medium quality and require local datum checking. Fourth, a global DEM may not represent intertidal slopes, seawalls, or beach microtopography. Fifth, wave setup, runup, registration error, and spectral delineation uncertainty are not yet propagated into a final uncertainty interval.

The current package additionally contains a full-pipeline synthetic cloud-mask benchmark, offline slope-floor sensitivity, modelled per-vertex displacement, synthetic DEM-gradient perturbation, AWEI baseline comparisons, and an external CoastSat/SAET common-output harness. The synthetic outputs report signed bias, MAE, RMSE, absolute P95, cross-shore offsets, coverage, ΔK, and continuity against analytic or clean-scene truth; they are explicitly algorithmic validation, not field accuracy. The next experiment should ingest datum-documented tide-gauge data and independent shoreline surveys, then evaluate NDWI-Otsu, MNDWI-Otsu, AWEI-Otsu, AWEI_sh-only, CoastSat, SAET, and the full workflow on identical scenes, transects, and validation dates. Only after this survey benchmark should the multi-date output be used to estimate retreat or accretion rates. The proposed exposure layer should then keep physical hazard, exposure, vulnerability, and evidence confidence as separate reportable components.

## VII. Conclusion

The current Da Nang demonstration shows a coherent and traceable AWEI_sh-based workflow for cloud-influenced Sentinel-2 shoreline mapping. Across four archived target dates, the temporal-guided selector produced one connected output while AWEI_sh-only fragmentation varied between 12 and 19 segments. The accompanying modelled water-level and DEM-derived terrain-gradient diagnostics show why common-datum normalization is sensitive before instantaneous waterlines are compared. The practical contribution is an auditable screening pipeline that makes its temporal supplements, geometric corrections, and quality-control decisions visible. Independent survey validation and local water-level control remain essential before the output is promoted from screening evidence to quantitative shoreline change or coastal-risk evidence.

## Recommended paper asset mapping

| Manuscript location | Asset |
| --- | --- |
| Study area and data | `fig01_study_area_and_data.png`, Table 1 |
| Method overview | `fig02_processing_workflow.png`, Table 2 |
| Representative outputs | `fig03_representative_outputs.png` |
| Four-case method and water-level diagnostics | `fig04_method_and_tide_comparison.png`, Table 5 |
| Four-case modelled water-level sensitivity | `fig05_tidal_sensitivity_and_uncertainty.png` |
| Four-case output evidence | `fig03_representative_outputs.png`, `fig07_four_case_awei_evidence.png`, Table 5 |
| Practical extension | `fig06_operational_upgrade_framework.png`, clearly marked proposed |

## Claim-control checklist before submission

- Replace “accuracy,” “error,” and “validated” with “diagnostic,” “shift,” and “workflow evidence” unless a survey benchmark has been completed.
- Report AWEI_sh as the production core; do not describe the bounded score as a calibrated probability.
- State that all four cases use the 2 March 2026 reference scene.
- Keep the 2026-05-06 active output and the four archived snapshots listed in the asset manifest.
- Add surveyed shoreline, local tide datum, baseline comparison, and uncertainty intervals before making empirical performance claims.
