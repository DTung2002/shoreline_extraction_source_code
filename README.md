# Shoreline Extraction

This repo now exposes two separate Docker Compose workflows:

- `shoreline`: the full remote STAC pipeline
- `shoreline_tidal_test`: an isolated tidal-correction test

## Required Files

Create these files in the project root.

`.env`

```env
TARGET_DATE=2026-03-22
REFERENCE_DATE=2026-05-26
DEM_FILENAME=danang_dem.tif
MEMORY_PROFILE=2.5gb
```

`.env.copernicus`

```env
COPERNICUS_STAC_API_URL=https://stac.dataspace.copernicus.eu/v1/
COPERNICUS_USERNAME=your-email@example.com
COPERNICUS_PASSWORD=your-password
COPERNICUS_CLIENT_ID=cdse-public
COPERNICUS_CLIENT_SECRET=
PIPELINE_AOI_GEOJSON={"type":"Polygon","coordinates":[[[108.347168,16.039877],[108.099976,16.039877],[108.099976,16.186317],[108.347168,16.186317],[108.347168,16.039877]]]}
```

Place the DEM at:

```text
data/dem/danang_dem.tif
```

## Full Pipeline

Run the complete pipeline with:

```powershell
docker compose run --rm --build shoreline
```

This service runs the equivalent of:

```powershell
docker run --rm --dns 8.8.8.8 -v ${PWD}/data/output:/app/data/output -v ${PWD}/data/dem:/app/data/dem --env-file .env.copernicus tung02/shoreline-extraction:latest --date "2026-03-22" --reference-date "2026-05-26" --dem-path "/app/data/dem/danang_dem.tif" --enable-tidal-correction --memory-profile "2.5gb"
```

The pipeline now uses `--tide-method auto` by default. `auto` prefers a local
observation CSV from `TIDE_OBSERVATION_CSV`, then Open-Meteo Marine
`sea_level_height_msl`, then a configured pyTMD model, and only then the
low-quality harmonic fallback. If the configured `--dem-path` is missing, the
pipeline falls back to the Copernicus DEM cache so tidal datum correction can
still use a DEM-supported local slope.

When Open-Meteo Marine is used, the same API request also stores sea-state
diagnostics (`wave_height`, `wave_period`, swell/wind-wave height, and current
velocity) in the shoreline metadata. The tidal shift uses a robust local beach
slope by default: `--tidal-slope-window-px 2` and
`--tidal-slope-percentile 50` estimate a median DEM slope in a local window
instead of trusting one potentially noisy DEM pixel.

For highest-accuracy local validation, provide a tide-gauge CSV with columns
like:

```csv
timestamp,tide_level_m
2026-03-22T03:00:00Z,1.02
2026-03-22T04:00:00Z,1.10
```

Then run with:

```powershell
$env:TIDE_OBSERVATION_CSV="data/tide/danang_water_level.csv"
conda run -n shoreline python -m src.pipeline.run_water_detection --date "2026-03-22" --reference-date "2026-05-26" --enable-tidal-correction --tide-method auto --memory-profile "2.5gb"
```

### Open the HTML dashboard after success

```powershell
docker compose run --rm --build shoreline

if ($LASTEXITCODE -eq 0) {
    if (Test-Path (Join-Path $PWD "data\output\demo\shoreline_pipeline_demo.html")) {
        Start-Process (Join-Path $PWD "data\output\demo\shoreline_pipeline_demo.html")
    }
    elseif (Test-Path (Join-Path $PWD "data\output\shoreline_pipeline_demo.html")) {
        Start-Process (Join-Path $PWD "data\output\shoreline_pipeline_demo.html")
    }
}
```

Single-line form:

```powershell
docker compose run --rm --build shoreline; if ($LASTEXITCODE -eq 0) { if (Test-Path (Join-Path $PWD "data\output\demo\shoreline_pipeline_demo.html")) { Start-Process (Join-Path $PWD "data\output\demo\shoreline_pipeline_demo.html") } elseif (Test-Path (Join-Path $PWD "data\output\shoreline_pipeline_demo.html")) { Start-Process (Join-Path $PWD "data\output\shoreline_pipeline_demo.html") } }
```

You can also use the helper script:

```powershell
.\scripts\run_docker_compose.ps1
```

The pipeline now writes the dashboard to both of these host paths:

```text
data/output/demo/shoreline_pipeline_demo.html
data/output/shoreline_pipeline_demo.html
```

The second file is a stable alias added to make host-side opening more reliable.

## Paper Preparation Package

The repository includes a five-section English manuscript outline, a Vietnamese
application-upgrade plan, metadata-backed tables, and six English draft
figures under `docs/paper/`.

Refresh the figures and tables from the latest stored pipeline outputs with:

```powershell
.\scripts\paper\render_paper_assets.ps1
```

The renderer does not rerun the remote pipeline. It reads the latest PNG, JSON,
and log artifacts under `data/output/postprocessing` and keeps correction
diagnostics separate from independent accuracy metrics.

## Tidal-Correction Test Only

Run only the isolated tidal-correction test with:

```powershell
docker compose run --rm --build shoreline_tidal_test
```

This does not query remote Sentinel-2 scenes. It runs a synthetic shoreline/DEM case and writes:

```text
data/output/tidal_test/synthetic_tidal_correction.png
data/output/tidal_test/tidal_correction_report.json
```

Use this when you want to validate just the tidal normalization logic without running the full acquisition pipeline.

## What the Full Pipeline Does

```text
Target scene
  -> water probability
  -> shoreline extraction
Reference scene
  -> shoreline extraction/completion
  -> normalize reference shoreline to target tide
  -> fill cloud-covered target sections
  -> refine shoreline geometry
  -> optional final normalization to common datum
  -> write diagnostics and HTML dashboard
```

## Docker Compose Services

`shoreline`

- uses remote target/reference dates from `.env`
- mounts `data/output` and `data/dem`
- enables final tidal correction

`shoreline_tidal_test`

- runs only `src.pipeline.test_tidal_correction`
- writes tidal test artifacts to `data/output/tidal_test`

## Output Structure

```text
data/output/
|- demo/
|  `- shoreline_pipeline_demo.html
|- shoreline_pipeline_demo.html
|- postprocessing/
|  |- png/
|  |- jpg/
|  |- json/
|  `- logs/
`- tidal_test/
   |- synthetic_tidal_correction.png
   `- tidal_correction_report.json
```
