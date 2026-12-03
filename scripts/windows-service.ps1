# Manual start. The sign-in task does not run this file.
# It starts pythonw detached and exits, so closing this window does not stop the station.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
. (Join-Path $PSScriptRoot 'StationLaunch.ps1')
$pythonw = Join-Path $Root '.venv\Scripts\pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonw)) {
    Write-Host "ERROR: $pythonw is missing. Run install.ps1 again."
    exit 1
}
$pidStarted = Start-DetachedProcess -FilePath $pythonw -Arguments '-m sis' -WorkingDirectory $Root
Write-Host "Started process $pidStarted. Closing this window does not stop it."
Write-Host "Page: http://127.0.0.1:8741/"
Write-Host "Log: ${Root}\data\logs\app.log"
exit 0
