$ErrorActionPreference = "Stop"
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    python -m PyInstaller --clean --noconfirm scripts/spoolix.spec
    if ($LASTEXITCODE -ne 0) { throw "Spoolix build failed" }
    python scripts/smoke.py dist/Spoolix
    if ($LASTEXITCODE -ne 0) { throw "Spoolix smoke test failed" }
} finally {
    Pop-Location
}
