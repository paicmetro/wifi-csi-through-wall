<#
.SYNOPSIS
  Create .venv (Python 3.12 preferred, 3.11+ accepted) and install the host package with
  dev tools, then run the tests.
#>
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    if (-not (Test-Path .venv)) {
        $ok = $false
        foreach ($v in '3.12', '3.13', '3.11') {
            & py "-$v" -c "import sys" 2>$null
            if ($LASTEXITCODE -eq 0) { & py "-$v" -m venv .venv; $ok = $true; break }
        }
        if (-not $ok) { throw 'Python 3.11-3.13 not found (py launcher).' }
    }
    & .venv\Scripts\python -m pip install --upgrade pip -q
    & .venv\Scripts\python -m pip install -e "host[dev]" -q
    & .venv\Scripts\python -m pytest host
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
