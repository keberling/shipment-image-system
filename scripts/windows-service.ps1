# Keeps the station running. The scheduled task starts this at sign-in.
# If Python exits, it is started again. Training data is not touched.
$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$env:SIS_HOST = '127.0.0.1'
$env:SIS_CAMERA = 'auto'
$env:SIS_PORT = '8741'
$conf = Join-Path $Root 'install.conf'
if (Test-Path $conf) {
    foreach ($line in Get-Content $conf) {
        if ($line -match '^PORT=(.+)$') { $env:SIS_PORT = $Matches[1].Trim() }
    }
}
$python = Join-Path $Root '.venv\Scripts\python.exe'
. (Join-Path $PSScriptRoot 'Resolve-Python.ps1')
if (-not (Test-Path -LiteralPath $python)) {
    Write-Host "ERROR: $python is missing. Run install.ps1 again."
    exit 1
}
if (-not (Test-PythonCandidate -Path $python)) {
    Write-Host "ERROR: $python is not a working 64-bit Python 3.10 or newer. The Microsoft Store shortcut does not count. Run install.ps1 again."
    exit 1
}
while ($true) {
    Write-Host "Starting Shipment Image System on port $env:SIS_PORT"
    & $python -m sis
    Write-Host "The station stopped (exit $LASTEXITCODE). Starting it again in 3 seconds."
    Start-Sleep -Seconds 3
}
