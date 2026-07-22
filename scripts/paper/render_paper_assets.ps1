param(
    [switch]$CheckOnly
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$renderer = Join-Path $PSScriptRoot "render_paper_assets.py"
$arguments = @($renderer)
if ($CheckOnly) {
    $arguments += "--check-only"
}

Push-Location $repoRoot
try {
    & py @arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Paper asset renderer failed with exit code $LASTEXITCODE."
    }
}
finally {
    Pop-Location
}
