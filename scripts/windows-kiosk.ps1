# Manual kiosk start. The sign-in task runs pythonw -m sis.kiosk directly.
# This file starts that same program detached and then exits.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
. (Join-Path $PSScriptRoot 'StationLaunch.ps1')
$pythonw = Join-Path $Root '.venv\Scripts\pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonw)) {
    Write-Host "ERROR: $pythonw is missing. Run install.ps1 again."
    exit 1
}
$pidStarted = Start-DetachedProcess -FilePath $pythonw -Arguments '-m sis.kiosk' -WorkingDirectory $Root
Write-Host "Kiosk watcher is process $pidStarted."
Write-Host "Log: ${Root}\data\logs\kiosk.log"
exit 0
