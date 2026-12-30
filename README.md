# Shoreline Extraction

This repo now exposes two separate Docker Compose workflows:

- `shoreline`: the full remote STAC pipeline
- `shoreline_tidal_test`: an isolated tidal-correction test

## Required Files

Create these files in the project root.

Copy `.env.copernicus.example` to `.env.copernicus` and set your Copernicus
credentials locally. `.env` and `.env.copernicus` are machine-local files and
must not be committed. The example file contains placeholders only.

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

The single-case entrypoint accepts `--output-root`. This keeps each run isolated;
the default remains `data/output` for backward compatibility.

For four cases or more, use the sequential batch runner:

```powershell
.\scripts\setup_environment.ps1
py scripts/run_batch_pipeline.py --manifest docs/paper/other/batch_cases_2026.csv --output-root data/output_batch --resume --continue-on-error
```

Each case writes its own PNG/JPG, JSON, GeoJSON, GeoTIFF, dashboard and log.
The batch is successful only when every requested case has the required paper
artifacts. See `docs/paper/other/batch_run_guide_vi.md` for environment,
manifest and paper-render instructions.

The same batch can run in Docker:

```powershell
docker compose run --rm --build shoreline_batch
```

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
still use the DEM for coastal-elevation filtering and shoreline-normal orientation.

When Open-Meteo Marine is used, the same API request also stores sea-state
diagnostics (`wave_height`, `wave_period`, swell/wind-wave height, and current
velocity) in the shoreline metadata. The tidal shift uses the empirical Da Nang
beach-slope midpoint (2.25%, with a 1.5--3% reference range) by default, rather
than using the noisy pixel-scale GLO-30 gradient in `x = delta_z / slope`.
Use `--beach-slope-percent` to change the fixed value, or explicitly select the
legacy DEM-based estimate with `--tidal-slope-source dem` together with
`--tidal-slope-window-px 2` and `--tidal-slope-percentile 50`.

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

The repository includes an English manuscript outline, a Vietnamese
application-upgrade plan, metadata-backed tables, and seven case-aware English
draft figures under `docs/paper/`. The renderer uses the four archived
`data/output_awei_target_*` runs so the multi-case evidence is carried through
the study-area, output, fragmentation, tidal, sensitivity, and operational
figures rather than appearing only in Fig. 7.

Refresh the figures and tables from the latest stored pipeline outputs with:

```powershell
.\scripts\paper\render_paper_assets.ps1
```

Render the current manuscript draft with its figures and Table V as an offline
HTML preview:

```powershell
py .\scripts\paper\render_paper_preview.py
Start-Process .\docs\paper\paper_preview.html
```

Render the filled four-part IEEE framework draft:

```powershell
py .\scripts\paper\render_paper_preview.py --source .\docs\paper\paper_4part_draft_en.md --output .\docs\paper\paper_4part_preview.html
Start-Process .\docs\paper\paper_4part_preview.html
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

To export the focused report describing the DEM-role separation update, after
running the isolated tidal test and the related tests, use:

```powershell
py scripts/export_dem_role_separation_docx.py
```

The report is written to
`docs/paper/other/output/dem_role_separation_update_2026.docx`. It records the
fixed 2.25% beach-slope configuration, the retained DEM normal/elevation roles,
the test results, and the fact that FABDEM and spatial smoothing remain disabled
in the baseline.

## Synthetic Validation and Ablation

Run the comprehensive, network-free synthetic benchmark with:

```powershell
py scripts/run_synthetic_validation.py --output-dir data/output/synthetic_validation
```

The runner masks a known clean shoreline with large blocks, shoreline-following
bands, and scattered clouds. It evaluates AWEI_sh-only, temporal supplementation
without water-level normalization, and the full reference-to-target normalized
branch on identical masks. It writes MAE, RMSE, signed bias, absolute P95,
cross-shore offsets, transect coverage, fragmentation $ΔK$, continuity, ablation
effect sizes, and slope/DEM sensitivity tables and plots. Use
`--scene-npz <file>` to replay the same masks on a clean scene export. An NPZ
without an independently surveyed `truth_shoreline` is explicitly labelled as a
clean-scene proxy.

The NPZ interface requires `water_score` (2-D); optional arrays include
`truth_shoreline` (N×2 pixel coordinates), `reference_water_score`, `dem_data`,
`vis_rgb`, `raw_rgb`, `clear_mask`, `nodata_mask`, and `land_mask`.

For the archived 02/03/2026 scene output, the same runner accepts
`--pipeline-output-root` and converts the projected GeoJSON truth proxy back
to pixel coordinates:

```powershell
py scripts/run_synthetic_validation.py `
  --pipeline-output-root data/output/synthetic_reference_20260917_spectral `
  --truth-geojson data/output/synthetic_reference_20260917_spectral/postprocessing/geojson/target_awei_observed_shoreline.geojson `
  --output-dir data/output/synthetic_validation_clear_scene_20260302
```

The archived spectral-mask run reports 99.7% native clear pixels. If a different
archive has less than 95% native clear coverage, use
`--allow-native-mask-repair` only after recording that repair in the provenance;
the resulting scene is a clean-scene proxy rather than field truth.

Outputs are written under `data/output/synthetic_validation/`. Synthetic truth
validates processing geometry and controlled error propagation; it is not field
validation and does not justify absolute shoreline-change claims.

## Runtime Gap Decisions and Segment Provenance

Replay the temporal-guide decision stage on the archived A--D rasters with:

```powershell
py scripts/build_runtime_provenance_audit.py `
  --guide-only `
  --output-dir docs/paper/other/output/runtime_provenance_guide_2026
```

The output contains aggregate per-gap decisions, direct bridge/supplement
events, segment provenance, map-ready GeoJSON, and a manifest with scene IDs
and replay resolution. This is a
runtime replay of the current guide logic from archived rasters; it is not an
independent shoreline truth set. Case D is recorded with bounded raster and
reference-vertex decimation because the native bridge search is expensive.
See `docs/paper/other/output/runtime_provenance_status_2026.md` for the exact
scope and counts.

Export the consolidated Word report with:

```powershell
py scripts/export_validation_summary_docx.py
```

The report is written to
`docs/paper/other/output/shoreline_validation_summary_2026.docx`.

## CoastSat / SAET Common Benchmark Harness

The repository does not silently install or invoke external shoreline packages.
Build the manifest from the archived A--D runs and the same AOI/environment:

```powershell
py scripts/build_real_case_benchmark_manifest.py
```

This records the actual target scene IDs and the shared 2026-03-02 temporal
guide. The four AOI-cropped STAC inputs can be prepared automatically with:

```powershell
py scripts/prepare_coastsat_stac_inputs.py
```

This writes B02/B03/B04/B08, SCL, an RGB composite, AOI GeoJSON, and scene
metadata under `data/output/coastsat_stac_inputs/case_A..D/`. The input crops
are georeferenced to the common EPSG:32648, 10 m grid. An independent survey
is still required, so `truth_geojson` remains empty.

When Miniforge and a CoastSat source checkout are available, the local CoastSat
core adapter can be run without Google Earth Engine:

```powershell
conda run --no-capture-output -n coastsat311 python scripts/run_coastsat_local_baseline.py `
  --coastsat-source C:\path\to\CoastSat
```

It writes one `shoreline.geojson` per scene under
`data/output/external_baseline_benchmark/coastsat/`. The adapter maps Sentinel-2
L2A SCL cloud classes to CoastSat-compatible QA/cloud-probability inputs; its
structural comparison remains separate from independent-truth accuracy.
Then run the harness with a configured external command or precomputed output:

```powershell
py scripts/run_external_baseline_benchmark.py `
  --coastsat-command 'your CoastSat command --scene-id "{scene_id}" --out "{predicted_geojson}"' `
  --saet-command 'your SAET command --scene-id "{scene_id}" --out "{predicted_geojson}"'
```

Command templates may use `{scene_id}`, `{scene_path}`, `{truth_geojson}`,
`{reference_geojson}`, `{pipeline_geojson}`, `{aoi_geojson}`, `{output_dir}`, and
`{predicted_geojson}`. If only the
temporal guide is available, the result is structure-only (fragmentation and
continuity) and not positional accuracy; independent RTK/UAV/LiDAR truth is
required for the `SCORED` accuracy status. The harness scores both methods with
the same truth transects and reports $ΔK$ and continuity. Missing commands or
outputs are recorded as `NOT_RUN`; they are never treated as evidence of
superiority.

The local CoastSat core has now produced A--D outputs. CoastSat rows are
`STRUCTURAL_SCORED_REFERENCE_ONLY` against the temporal guide; SAET remains
`NOT_RUN_MISSING_COMMAND_OR_OUTPUT`. No positional accuracy or superiority
claim is permitted until independent truth is supplied.

## What the Full Pipeline Does

```text
Target scene
  -> AWEI_sh water index (B02/B03/B08/B11/B12)
  -> bounded AWEI score for contour/reconstruction compatibility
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

`shoreline_batch`

- reads `docs/paper/other/batch_cases_2026.csv`;
- runs cases sequentially without sharing or deleting another case's outputs;
- writes isolated results under `data/output_batch/<case_id>` and batch summaries.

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
data/output_batch/
|- case_A/
|- case_B/
|- case_C/
|- case_D/
|- batch_summary.csv
`- batch_summary.json
```
