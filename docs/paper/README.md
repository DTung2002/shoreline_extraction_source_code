# Paper materials

This directory holds manuscript drafts and supporting material for documenting the shoreline-extraction workflow. It is a working paper package, not a completed or independently validated accuracy study.

## Public files

- `paper_4part_draft_en.md` and `ieee_content_draft_en.md`: English manuscript drafts. Reconcile these drafts before submission; they cover overlapping material and are not two separate final manuscripts.
- `paper_outline_en.md`: detailed outline and evidence prompts.
- `figure_captions_ieee.md`: draft captions and suggested placement for the rendered figures.
- `figures/fig01_*.png` through `figures/fig07_*.png`: named raster outputs from `scripts/paper/render_paper_assets.py`.
- `tables/`: Markdown tables included as paper-planning outputs.
- `references.bib`: bibliography records used by the drafts.
- `other/`: reproducibility notes, run manifests, and validation plans.

The renderer reads local outputs under `data/`, including archived AWEI case runs, and writes the seven named figures and tables. Those source run artifacts are not committed, so reproducing the current assets requires obtaining or generating the corresponding local inputs first. The renderer does not rerun the remote pipeline.

Preview HTML files, exported Word documents, and the extra images in `figures/` are local working files and are excluded from Git. Only the seven named code-rendered figures are kept in the public figure directory.

## Reading the evidence

The four archived cases share a reference scene. Their reported segment counts and modeled tide corrections describe workflow behavior and sensitivity; they do not measure shoreline positional accuracy. The synthetic benchmark uses controlled or clean-scene proxy truth and is not field validation. Independent, datum-matched shoreline observations are needed for positional-accuracy claims.

Figure 6 presents a proposed operational extension. It should be described as future work, not as functionality demonstrated by the current implementation. Figure 3 includes a source assignment inferred offline from archived geometry and masks; its caption identifies that inference.

The manuscript drafts and tables overlap. Before using them in a paper, check that dates, scenes, parameters, and values agree with the archived-run manifest and current source. In particular, do not infer that a committed figure can be regenerated from a fresh checkout without its local input artifacts.
