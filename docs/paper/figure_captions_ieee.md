# IEEE figure package

This file contains captions and placement guidance for the current AWEI_sh evidence package. Use the figures as draft raster assets at 2400 px width; export to PDF/SVG later if the target IEEE venue requires vector artwork. Keep text legible at one-column or two-column width and do not crop away panel labels or scale bars.

## Recommended order and captions

**Fig. 1.** Study area and five Sentinel-2 RGB inputs. The figure uses a simple 3×2 arrangement containing the Viet Nam national locator and five RGB composites over the common Da Nang coastal AOI: one shared reference scene and four independently processed target scenes.

**Fig. 2.** Implemented cloud-gap-aware shoreline workflow with modelled water-level correction applied to four targets. The batch strip and “×4” output node make explicit that target scenes are loaded and written independently, while the reference branch supplies morphology only where target evidence passes observational, geometric, topological, and water-level compatibility checks. The red callout marks the independent-validation branch required for positional-accuracy claims.

**Fig. 3.** Four-row, four-case processing-output matrix following the implemented sequence: (a) target Sentinel-2 RGB observation, (b) categorical clear/cloud and land-mask evidence with the AWEI_sh-only candidate, (c) the cached reference shoreline after reference-to-target tide normalization, and (d) the final selected shoreline. In (d), red denotes segments classified as observed from the target candidate and green denotes connected/reconstructed segments supported by the temporal branch. The red/green source assignment is an explicit offline inference from final geometry proximity and the clear mask. The upper-west small-harbour contour identified by cross-case comparison is suppressed for cases B–D in this publication overlay only; archived rasters and GeoJSON geometries are unchanged. Each column is one independent target acquisition; the panels are pipeline artifacts, not independent ground-truth shorelines.

**Fig. 4.** Four-case method and modelled water-level diagnostics. (a) AWEI_sh-only versus temporal-guided segment counts by target date. (b) Target and shared-reference modelled water levels supplied to each execution. (c) Final common-datum correction magnitudes. (d) A compact per-case audit table. Shift magnitudes are diagnostics of the correction model rather than error estimates.

**Fig. 5.** Modelled water-level sensitivity with four-case execution audit. (a) Theoretical horizontal displacement as a function of water-level difference and slope assumption, with A–D marking the four reference-normalization diagnostics. (b) Target and shared-reference modelled water levels for each case. The lower cards report per-case water-level difference, the DEM-gradient/1% floor assumption, and correction magnitudes. These are analytical and pipeline diagnostics, not validation results.

**Fig. 6.** Proposed operational extension from shoreline geometry to coastal priorities. The four-case evidence base feeds a future shoreline series, which is then separated into physical hazard, population and asset exposure, and intervention priority. This extension is proposed and is not claimed as implemented in the current repository.

**Fig. 7.** Four independent AWEI_sh final outputs. Each map shows the selected final shoreline for one archived target date processed with the common 2026-03-02 reference scene. The AWEI_sh-only segment count varied from 12 to 19, whereas the temporal-guided selector produced one connected output in all four cases. Clear fraction, cloud metadata, and final mean correction are included as run diagnostics; no panel is an independent ground-truth comparison.

## Suggested in-text placement

- Cite Fig. 1 in Section II for the study area and data.
- Cite Fig. 2 in the method overview before the spectral-index equation.
- Cite Fig. 3 in the multi-case output subsection.
- Cite Fig. 4 when discussing the four-case correction traceability.
- Cite Fig. 5 in the uncertainty subsection, explicitly using “sensitivity” rather than “accuracy.”
- Cite Figs. 3–5 for the main multi-case processing and water-level evidence; use Fig. 7 for the corresponding final-output maps.
- Cite Fig. 6 only in Supplementary material or the practical-implications/future-work subsection and mark it as proposed.

## Evidence wording

Use “selected output,” “connected representation,” “fragmentation diagnostic,” or “workflow behavior.” Avoid “accurate,” “error-free,” “validated,” or “improved positional accuracy” until a datum-matched co-temporal survey is evaluated on fixed transects.
