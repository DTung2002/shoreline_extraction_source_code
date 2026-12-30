# Shoreline extraction

Python source and reproducibility material for a Sentinel-2 shoreline extraction workflow over the Da Nang coastal study area. The workflow combines AWEI_sh water evidence, cloud and land masking, temporal reference guidance, shoreline reconstruction, and optional tidal-datum correction.

This repository contains code, paper drafts, and seven rendered paper figures. Sentinel-2 scenes, DEMs, credentials, intermediate rasters, and full run outputs are local inputs and are not included. The committed figures are derived outputs; rebuilding them requires the corresponding local run artifacts described below.

## Repository contents

- `src/`: pipeline, preprocessing, reconstruction, and evaluation modules.
- `scripts/`: pipeline runners, benchmark helpers, and paper-asset renderers.
- `tests/`: automated checks, including synthetic and optional remote-data checks.
- `docs/paper/`: manuscript drafts, captions, tables, references, and the seven rendered figures.
- `.env.copernicus.example`: credential-free configuration template.

## Environment

Use Python 3.11. Install dependencies with pip or Conda:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
```

For the remote Copernicus pipeline, copy `.env.copernicus.example` to `.env.copernicus` and set valid credentials locally. Put a compatible DEM at `data/dem/danang_dem.tif`, or configure the pipeline to use its available DEM cache. These local files are ignored by Git. Do not commit credentials, acquired data, or run outputs.

The AOI and remote service settings can be set in `.env.copernicus`. A local run can also receive the AOI through `PIPELINE_AOI_GEOJSON`. See the example file for the expected configuration keys.

## Run the pipeline

Run one target and reference date directly:

```powershell
py -m src.pipeline.run_water_detection --date 2026-03-22 --reference-date 2026-03-02 --enable-tidal-correction --tide-method auto --memory-profile 2.5gb
```

The remote workflow needs Copernicus access and suitable local configuration. Results are written below `data/output/` by default. To run the Docker Compose service instead:

```powershell
Copy-Item .env.copernicus.example .env.copernicus
# Edit .env.copernicus and set credentials first.
docker compose run --rm --build shoreline
```

The default batch manifest is `docs/paper/other/batch_cases_2026.csv`:

```powershell
py scripts/run_batch_pipeline.py --manifest docs/paper/other/batch_cases_2026.csv --output-root data/output_batch --resume --continue-on-error
```

For a network-free synthetic validation run:

```powershell
py scripts/run_synthetic_validation.py --output-dir data/output/synthetic_validation
```

## Paper assets

The seven PNGs in `docs/paper/figures/` are the publication-asset renderer's named outputs. The renderer writes these figures and Markdown tables from local pipeline artifacts; it does not download scenes or rerun shoreline extraction.

```powershell
py scripts/paper/render_paper_assets.py --help
py scripts/paper/render_paper_assets.py
```

Rendering requires the archived AWEI case outputs and any current-run artifacts required by the selected renderer options. These data are not bundled here, so a clean public checkout cannot reproduce the figures from source alone. The committed figures are provided for review alongside the code. See [`docs/paper/README.md`](docs/paper/README.md) for the paper package and evidence limits.

The figures report workflow and model diagnostics. They are not independent shoreline-accuracy validation. In particular, synthetic truth tests controlled processing behavior; positional accuracy claims require independent surveyed shorelines and datum-matched comparisons. Figure 6 is a proposed operational extension, not an implemented result.

## Configuration and outputs

Credentials are read from local environment configuration. The pipeline can use a local tide-observation CSV, Open-Meteo Marine, a configured pyTMD model, or a fallback source according to the selected tide method. Check the command-line help and `src/config/config.py` for supported options.

Large and machine-specific files under `data/`, generated previews, and document exports are intentionally ignored. Only source, templates, paper text, tables, and the seven named rendered figures belong in the public repository.
