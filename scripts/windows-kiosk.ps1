# Opens Edge or Chrome full screen once the station is answering.
# Closing the browser opens it again. Create data\kiosk.off to stop that.
$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
$off = Join-Path $Root 'data\kiosk.off'
$port = '8741'
$conf = Join-Path $Root 'install.conf'
if (Test-Path $conf) {
    foreach ($line in Get-Content $conf) {
        if ($line -match '^PORT=(.+)$') { $port = $Matches[1].Trim() }
    }
}
$url = "http://127.0.0.1:$port/"
$deadline = (Get-Date).AddMinutes(2)
while ((Get-Date) -lt $deadline) {
    if (Test-Path $off) { Write-Host "data\kiosk.off is present. Not opening the browser."; exit 0 }
    try {
        $r = Invoke-WebRequest -Uri ($url + 'api/health') -UseBasicParsing -TimeoutSec 2
        if ($r.StatusCode -eq 200) { break }
    } catch { }
    Start-Sleep -Seconds 1
}
$edge = Join-Path ${env:ProgramFiles(x86)} 'Microsoft\Edge\Application\msedge.exe'
if (-not (Test-Path $edge)) { $edge = Join-Path $env:ProgramFiles 'Microsoft\Edge\Application\msedge.exe' }
$chrome = Join-Path $env:ProgramFiles 'Google\Chrome\Application\chrome.exe'
$browser = $null
$browserArgs = @()
if (Test-Path $edge) {
    $browser = $edge
    $browserArgs = @('--kiosk', $url, '--edge-kiosk-type=fullscreen', '--no-first-run')
} elseif (Test-Path $chrome) {
    $browser = $chrome
    $browserArgs = @("--app=$url", '--kiosk', '--no-first-run', '--disable-session-crashed-bubble')
} else {
    Write-Host "ERROR: Neither Microsoft Edge nor Google Chrome was found. The page is $url"
    exit 1
}
while ($true) {
    if (Test-Path $off) { exit 0 }
    Write-Host "Opening $browser"
    Start-Process -FilePath $browser -ArgumentList $browserArgs -PassThru -Wait | Out-Null
    Start-Sleep -Seconds 2
}
