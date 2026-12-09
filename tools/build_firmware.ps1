<#
.SYNOPSIS
  Clean-configure and build the TX and RX firmware; prints the app sizes.
  Used locally and by CI. Exit code is non-zero if any build fails.
#>
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$failed = @()
foreach ($p in 'tx', 'rx') {
    $dir = Join-Path $root "firmware\$p"
    # Clean build: sdkconfig is regenerated from sdkconfig.defaults, managed components are
    # re-resolved for the active IDF version, so what is built is exactly what is committed.
    foreach ($f in 'sdkconfig', 'sdkconfig.old', 'dependencies.lock', 'build', 'managed_components') {
        Remove-Item (Join-Path $dir $f) -Recurse -Force -ErrorAction SilentlyContinue
    }
    Write-Host "=== building $p ==="
    & (Join-Path $PSScriptRoot 'idf.ps1') $p build
    if ($LASTEXITCODE -ne 0) { $failed += $p }
}
if ($failed) { Write-Host "FAILED: $($failed -join ', ')"; exit 1 }
Write-Host 'All firmware built.'
