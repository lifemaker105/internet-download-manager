$ErrorActionPreference = "Stop"
$env:QT_QPA_PLATFORM = "offscreen"
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    python -m pytest -q
    if ($LASTEXITCODE -ne 0) { throw "Spoolix test suite failed" }
} finally {
    Pop-Location
}
