<#
.SYNOPSIS
  Inventory of the machine that will run recordings: Wi-Fi card (Intel AX200/AX210 can be
  compared later via PicoScenes/FeitCSI on Linux), USB serial ports, tools, free disk.
  Prints nothing private beyond hardware names.
#>
Write-Host '== Wi-Fi adapter =='
$drv = netsh wlan show drivers
($drv | Select-String -Pattern '^\s*Driver\s*:') -replace '^\s*', ''
$name = (($drv | Select-String -Pattern '^\s*Driver\s*:') -split ':', 2)[1]
if ($name -match 'AX200|AX210') {
    Write-Host "-> Intel $($Matches[0]): usable for a later CSI comparison (Linux + PicoScenes/FeitCSI)."
} else {
    Write-Host '-> Not an Intel AX200/AX210: no laptop-side CSI comparison possible.'
}

Write-Host "`n== USB serial ports (boards appear here when plugged in) =="
Get-PnpDevice -Class Ports -PresentOnly -ErrorAction SilentlyContinue |
    Select-Object FriendlyName, InstanceId | Format-Table -AutoSize | Out-String | Write-Host

Write-Host '== USB host controllers / hubs =='
Get-PnpDevice -Class USB -PresentOnly -ErrorAction SilentlyContinue |
    Where-Object { $_.FriendlyName -match 'Host Controller|Root Hub' } |
    Select-Object FriendlyName | Format-Table -AutoSize | Out-String | Write-Host

Write-Host '== Tools =='
foreach ($c in 'git', 'py', 'python') {
    $cmd = Get-Command $c -ErrorAction SilentlyContinue
    Write-Host ("{0,-7} {1}" -f $c, $(if ($cmd) { $cmd.Source } else { 'NOT FOUND' }))
}
& py -0p 2>$null
Write-Host ("ESP-IDF v6.0.3: {0}" -f (Test-Path 'C:\Espressif\tools\Microsoft.v6.0.3.PowerShell_profile.ps1'))

Write-Host "`n== Disk C: free =="
'{0:N0} GB' -f ((Get-PSDrive C).Free / 1GB)
