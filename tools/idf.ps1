<#
.SYNOPSIS
  Run idf.py for one firmware project with the ESP-IDF environment activated.

.EXAMPLE
  tools\idf.ps1 rx build
  tools\idf.ps1 rx -p COM7 flash monitor
  tools\idf.ps1 tx menuconfig
#>
param(
    [Parameter(Mandatory = $true, Position = 0)][ValidateSet('tx', 'rx')][string]$Project,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$IdfArgs
)
$ErrorActionPreference = 'Stop'
# v6.0.x, not 6.1: Espressif's prebuilt esp_csi_gain_ctrl (AGC/FFT gain readout) exists for
# ESP32-C5 only up to IDF 6.0. See docs/PROGRESS.md.
$IdfVersion = 'v6.0.3'
$activate = "C:\Espressif\tools\Microsoft.$IdfVersion.PowerShell_profile.ps1"
if (-not (Test-Path $activate)) {
    throw "ESP-IDF $IdfVersion not found ($activate). Run tools\setup_idf.ps1 first."
}
. $activate *> $null
$root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $root "firmware\$Project")
try {
    if (-not $IdfArgs) { $IdfArgs = @('build') }
    idf.py @IdfArgs
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
