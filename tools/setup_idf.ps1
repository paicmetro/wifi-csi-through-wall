<#
.SYNOPSIS
  Install the ESP-IDF version this project uses (ESP32-C5 target only), reproducibly.

  Uses Espressif's ESP-IDF Installation Manager (EIM) CLI, the official installer for
  IDF >= 6.0 on Windows. Downloads the pinned EIM release from GitHub if needed and checks
  that it is signed by Espressif before running it.
#>
param(
    [string]$IdfVersion = 'v6.0.3',
    [string]$EimVersion = 'v0.23.2',
    [string]$InstallRoot = 'C:\Espressif'
)
$ErrorActionPreference = 'Stop'
$eimDir = Join-Path $InstallRoot 'eim-cli'
$eim = Join-Path $eimDir 'eim.exe'

if (-not (Test-Path $eim)) {
    New-Item -ItemType Directory -Force $eimDir | Out-Null
    $url = "https://github.com/espressif/idf-im-ui/releases/download/$EimVersion/eim-cli-windows-x64-$EimVersion.exe"
    Write-Host "Downloading EIM CLI $EimVersion ..."
    Invoke-WebRequest -Uri $url -OutFile $eim -UseBasicParsing
}
$sig = Get-AuthenticodeSignature $eim
if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch 'Espressif Systems') {
    throw "EIM signature check failed: $($sig.Status) $($sig.SignerCertificate.Subject)"
}

$activate = Join-Path $InstallRoot "tools\Microsoft.$IdfVersion.PowerShell_profile.ps1"
if (Test-Path $activate) {
    Write-Host "ESP-IDF $IdfVersion already installed ($activate)."
    exit 0
}
& $eim install -i $IdfVersion -t esp32c5 -p $InstallRoot -n true --do-not-track true --cleanup true
if ($LASTEXITCODE -ne 0) { throw "EIM install failed ($LASTEXITCODE)" }
Write-Host "Installed. Build with: tools\build_firmware.ps1"
