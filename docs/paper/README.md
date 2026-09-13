# Paper preparation package

This folder contains the English manuscript outline, a concise IEEE-ready content draft, figure captions, a Vietnamese application-upgrade plan, English figures, generated Markdown tables, and a BibTeX file.

## Render or refresh all current figures and tables

From the repository root:

```powershell
.\scripts\paper\render_paper_assets.ps1
```

Validate required inputs without writing outputs:

```powershell
.\scripts\paper\render_paper_assets.ps1 -CheckOnly
```

The renderer reads the latest artifacts under `data/output/postprocessing` and the archived directories matching `data/output_awei_target_*`. For a new sequential batch, pass `--cases-root` and `--current-root` (or the equivalent PowerShell parameters) to render directly from isolated case outputs. It does not query STAC or rerun shoreline extraction.

## Main files

- `paper_outline_en.md`: detailed manuscript structure with evidence labels, placeholders, equations, captions, and submission gates.
- `ieee_content_draft_en.md`: concise manuscript-ready abstract, method, four-case results, practical contribution, limitations, and claim-control checklist.
- `paper_4part_draft_en.md`: filled version of the attached four-part IEEE framework, with I. Introduction, II. Methodology, III. Results and Discussion, IV. Conclusion, references, and figure/table placement.
- `figure_captions_ieee.md`: IEEE-style captions and placement guidance for the figure package.
- `paper_asset_review_vi.md`: Vietnamese figure-accuracy audit and recommended main-text/supplementary placement.
- `paper_preview.html`: offline manuscript preview with the draft text, figures, captions, and Table V.
- `paper_4part_preview.html`: offline preview rendered from `paper_4part_draft_en.md`.
- `scripts/paper/render_paper_preview.py`: regenerates either preview; pass `--source` and `--output` for a different manuscript draft.
- `application_upgrade_plan_vi.md`: practical code and study-design roadmap derived from the attached urban-cooling paper.
- `other/`: source-code evidence matrix, implementation/reproducibility note, four-case run manifest, and validation/data-completion plan derived from the requested A--H evidence checklist.
- `other/batch_run_guide_vi.md`: setup and sequential batch-run instructions for four or more cases.
- `other/batch_cases_2026.csv`: default four-case manifest; add rows to run additional dates.
- `references.bib`: core literature records.
- `figures/fig01...fig07`: English, high-resolution draft figures. Figures 1–6 now carry the four-case audit through their inputs, outputs, grouped diagnostics, tide sensitivity, and proposed evidence base; Fig. 7 remains the final-output map panel.
- `tables/table01...table05`: metadata-backed table drafts, including the archived four-case result table.
- `asset_manifest.json`: generated asset list and source files.

## Evidence warning

The current stored run demonstrates workflow behavior. The reduction in segment count and tidal-shift magnitudes are not independent positional-accuracy metrics. Do not fill the paper's accuracy placeholders until datum-matched surveyed shorelines have been evaluated on common transects.

Render the filled four-part framework with:

```powershell
py scripts/paper/render_paper_preview.py --source docs/paper/paper_4part_draft_en.md --output docs/paper/paper_4part_preview.html
Start-Process docs/paper/paper_4part_preview.html
```
