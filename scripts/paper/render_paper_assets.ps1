param(
    [switch]$CheckOnly,
    [string]$CasesRoot,
    [string]$CurrentRoot
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$renderer = Join-Path $PSScriptRoot "render_paper_assets.py"
$arguments = @($renderer)
if ($CheckOnly) {
    $arguments += "--check-only"
}
if ($CasesRoot) {
    $arguments += @("--cases-root", $CasesRoot)
}
if ($CurrentRoot) {
    $arguments += @("--current-root", $CurrentRoot)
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
