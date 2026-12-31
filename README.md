# Shoreline extraction

Python source for a Sentinel-2 shoreline extraction workflow over the Da Nang coastal study area. The workflow combines AWEI_sh water evidence, cloud and land masking, temporal reference guidance, shoreline reconstruction, and optional tidal-datum correction.

## Repository contents

- `src/`: pipeline, preprocessing, reconstruction, and evaluation modules.
- `scripts/`: pipeline runners, benchmark helpers, and paper-asset tools.
- `tests/`: automated checks, including synthetic and optional remote-data checks.
- `config/batch_cases_2026.csv`: default four-case batch manifest.
- `data/paper/figures/`: seven code-rendered figures retained for the paper.
- `.env.copernicus.example`: credential-free configuration template.

Manuscripts and generated documentation are maintained outside this source repository. Sentinel-2 scenes, DEMs, credentials, intermediate rasters, and run outputs are local inputs and are not included. Under `data/`, only the seven named paper figures are tracked.

## Environment

Use Python 3.11. Install dependencies with pip or Conda:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
```

For the remote Copernicus pipeline, copy `.env.copernicus.example` to `.env.copernicus` and set valid credentials locally. Put a compatible DEM at `data/dem/danang_dem.tif`, or configure the pipeline to use its available DEM cache. These local files are ignored by Git. Do not commit credentials, acquired data, or run outputs.

## Run the pipeline

Run one target and reference date directly:

```powershell
py -m src.pipeline.run_water_detection --date 2026-03-22 --reference-date 2026-03-02 --enable-tidal-correction --tide-method auto --memory-profile 2.5gb
```

Results are written below `data/output/` by default. For Docker Compose, create and edit `.env.copernicus` first, then run:

```powershell
docker compose run --rm --build shoreline
```

Run the default batch sequentially with:

```powershell
py scripts/run_batch_pipeline.py --manifest config/batch_cases_2026.csv --output-root data/output_batch --resume --continue-on-error
```

Run the network-free synthetic benchmark with:

```powershell
py scripts/run_synthetic_validation.py --output-dir data/output/synthetic_validation
```

## Reproducibility and evidence limits

Paper-asset scripts are retained under `scripts/paper/`. The main renderer writes figures to `data/paper/figures/` and tables/manifests to `data/paper/`; only the seven named figures are tracked. Rendering requires archived local pipeline outputs under `data/`, so a clean checkout cannot recreate those figures without the corresponding inputs.

The archived figures and tables describe workflow behavior and model diagnostics. They do not establish independent shoreline positional accuracy. Synthetic truth tests controlled processing behavior, and positional-accuracy claims require independent surveyed shorelines with datum-matched comparisons.
