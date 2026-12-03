# Start the station, open it in Edge, and stop it when that window closes.
# A desktop shortcut runs this. Nothing starts at sign-in.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root
. (Join-Path $Root 'scripts\StationLaunch.ps1')

$pythonw = Join-Path $Root '.venv\Scripts\pythonw.exe'
$health = 'http://127.0.0.1:8741/api/health'
$page = 'http://127.0.0.1:8741/'

function Test-StationUp {
    try {
        $response = Invoke-WebRequest -Uri $health -UseBasicParsing -TimeoutSec 2
        if ($response.StatusCode -eq 200 -and $response.Content -match '"ok"\s*:\s*true') { return $true }
    } catch { }
    return $false
}

function Stop-StationProcesses {
    foreach ($exeName in @('python.exe', 'pythonw.exe')) {
        Get-CimInstance Win32_Process -Filter "Name = '$exeName'" -ErrorAction SilentlyContinue | ForEach-Object {
            if ($_.CommandLine -and $_.CommandLine -like "*$Root*" -and $_.CommandLine -like '*-m sis*') {
                try { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue } catch { }
            }
        }
    }
}

if (-not (Test-StationUp)) {
    if (-not (Test-Path -LiteralPath $pythonw)) {
        Write-Host "ERROR: $pythonw is missing. Run install.ps1 again."
        exit 1
    }
    $started = Start-DetachedProcess -FilePath $pythonw -Arguments '-m sis' -WorkingDirectory $Root
    Write-Host "Started the station as process $started."
    if (-not (Wait-StationHealth -Url $health -Seconds 120)) {
        Write-Host "ERROR: The station did not answer $health. See ${Root}\data\logs\app.log"
        exit 1
    }
}

$profileDir = Join-Path $Root 'data\browser-profile'
New-Item -ItemType Directory -Force -Path $profileDir | Out-Null
$edge = Join-Path ${env:ProgramFiles(x86)} 'Microsoft\Edge\Application\msedge.exe'
if (-not (Test-Path -LiteralPath $edge)) {
    $edge = Join-Path $env:ProgramFiles 'Microsoft\Edge\Application\msedge.exe'
}

if (Test-Path -LiteralPath $edge) {
    Write-Host "Opening Edge. Close that window to stop the station."
    Start-Process -FilePath $edge -ArgumentList @(
        "--app=$page",
        "--user-data-dir=$profileDir",
        '--no-first-run',
        '--disable-session-crashed-bubble'
    ) -Wait | Out-Null
} else {
    Write-Host "Edge was not found. Opening the default browser."
    Start-Process $page
    Write-Host "Press Enter to stop the station."
    Read-Host | Out-Null
}

Write-Host "Stopping the station."
Stop-StationProcesses
Write-Host "Stopped."
