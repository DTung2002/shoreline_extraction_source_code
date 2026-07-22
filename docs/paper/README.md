# Paper preparation package

This folder contains a five-section English paper outline, a Vietnamese application-upgrade plan, English figures, generated Markdown tables, and a BibTeX file.

## Render or refresh all current figures and tables

From the repository root:

```powershell
.\scripts\paper\render_paper_assets.ps1
```

Validate required inputs without writing outputs:

```powershell
.\scripts\paper\render_paper_assets.ps1 -CheckOnly
```

The renderer reads the latest artifacts under `data/output/postprocessing`. Rerun it after the shoreline pipeline produces a new target/reference result. It does not query STAC or rerun shoreline extraction.

## Main files

- `paper_outline_en.md`: detailed five-section manuscript structure with current evidence, placeholders, equations, captions, and submission gates.
- `application_upgrade_plan_vi.md`: practical code and study-design roadmap derived from the attached urban-cooling paper.
- `references.bib`: core literature records.
- `figures/fig01...fig06`: English, high-resolution draft figures.
- `tables/table01...table04`: metadata-backed table drafts.
- `asset_manifest.json`: generated asset list and source files.

## Evidence warning

The current stored run demonstrates workflow behavior. The reduction in segment count and tidal-shift magnitudes are not independent positional-accuracy metrics. Do not fill the paper's accuracy placeholders until datum-matched surveyed shorelines have been evaluated on common transects.
