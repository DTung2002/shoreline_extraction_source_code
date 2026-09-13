param(
    [string]$PythonCommand = "py",
    [switch]$SkipInstall
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$venvRoot = Join-Path $repoRoot ".venv"
$venvPython = Join-Path $venvRoot "Scripts\python.exe"

Push-Location $repoRoot
try {
    if (-not (Test-Path $venvPython)) {
        & $PythonCommand -m venv $venvRoot
        if ($LASTEXITCODE -ne 0) {
            throw "Could not create .venv with '$PythonCommand'."
        }
    }

    if (-not $SkipInstall) {
        & $venvPython -m pip install --upgrade pip
        if ($LASTEXITCODE -ne 0) {
            throw "Could not upgrade pip."
        }
        & $venvPython -m pip install -r requirements.txt
        if ($LASTEXITCODE -ne 0) {
            throw "Could not install requirements.txt."
        }
    }

    if (-not (Test-Path ".env.copernicus")) {
        Copy-Item ".env.copernicus.example" ".env.copernicus"
        Write-Warning "Created .env.copernicus from the example. Fill the CDSE credentials before a remote run."
    }

    & $venvPython -m py_compile src/pipeline/run_water_detection.py src/io/save_raster.py scripts/run_batch_pipeline.py
    if ($LASTEXITCODE -ne 0) {
        throw "Python source validation failed."
    }

    Write-Host "Environment ready: $venvPython"
    Write-Host "Next: edit .env.copernicus, then run scripts/run_batch_pipeline.py"
}
finally {
    Pop-Location
}
