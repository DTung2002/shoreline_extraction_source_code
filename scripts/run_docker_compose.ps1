$ErrorActionPreference = "Stop"

$serviceName = "shoreline"
$dashboardPath = Join-Path $PSScriptRoot "..\data\output\demo\shoreline_pipeline_demo.html"
$dashboardPath = [System.IO.Path]::GetFullPath($dashboardPath)
$dashboardAliasPath = Join-Path $PSScriptRoot "..\data\output\shoreline_pipeline_demo.html"
$dashboardAliasPath = [System.IO.Path]::GetFullPath($dashboardAliasPath)

docker compose run --rm --build $serviceName
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

$exitCode = $LASTEXITCODE
if ($exitCode -eq 0) {
    if (Test-Path $dashboardPath) {
        Start-Process $dashboardPath
    }
    elseif (Test-Path $dashboardAliasPath) {
        Start-Process $dashboardAliasPath
    }
    else {
        Write-Warning "Pipeline succeeded but no dashboard HTML was found under data/output."
    }
}

exit $exitCode
