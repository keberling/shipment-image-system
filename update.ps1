# Update Shipment Image System on Windows.
# Backs up the database, photos, and settings first. Never deletes them.
# If the new version does not pass the health check, the old version and the backup are restored.
#
#   powershell -ExecutionPolicy Bypass -File .\update.ps1
#   powershell -ExecutionPolicy Bypass -File .\update.ps1 -Zip C:\Users\you\shipment-image-system.zip
param(
    [string]$Zip = "",
    [string]$Source = "",
    [switch]$SimulateHealthFailure
)
$ErrorActionPreference = 'Stop'

$script:backupReady = $false
$script:rolledBack = $false
$script:runtimeTouched = $false
$script:failReason = ""
function Write-InstallLog([string]$Message) {
    $dir = Join-Path $Root 'data\logs'
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $stamp = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
    Add-Content -Path (Join-Path $dir 'install.log') -Value ($stamp + ' ' + $Message) -Encoding ASCII
}
function Fail([string]$Message) {
    $script:failReason = $Message
    Write-Host ""
    Write-Host "ERROR: $Message" -ForegroundColor Red
    Write-InstallLog ("ERROR: " + $Message)
    if ($script:backupReady -and -not $script:rolledBack) {
        Restore-Previous
    }
    exit 1
}

$Root = $PSScriptRoot
if (-not $Root) { $Root = Split-Path -Parent $MyInvocation.MyCommand.Path }
Set-Location $Root
New-Item -ItemType Directory -Force -Path (Join-Path $Root 'data\logs') | Out-Null
try { Start-Transcript -Path (Join-Path $Root 'data\logs\update.log') -Append -Force | Out-Null } catch { }
. (Join-Path $Root 'scripts\Resolve-Python.ps1')

function Read-Version([string]$Dir) {
    $init = Join-Path $Dir 'sis\__init__.py'
    if (-not (Test-Path $init)) { return 'unknown' }
    $text = Get-Content $init -Raw
    if ($text -match '__version__\s*=\s*"([^"]+)"') { return $Matches[1] }
    return 'unknown'
}

function Stop-Station {
    foreach ($name in @('ShipmentImageSystem')) {
        $task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
        if ($task) {
            try { Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue } catch { }
        }
    }
    foreach ($exeName in @('python.exe', 'pythonw.exe')) {
        Get-CimInstance Win32_Process -Filter "Name = '$exeName'" -ErrorAction SilentlyContinue | ForEach-Object {
            if ($_.CommandLine -and $_.CommandLine -like "*$Root*" -and $_.CommandLine -like '*-m sis*') {
                try { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue } catch { }
            }
        }
    }
    Start-Sleep -Seconds 2
}

function Start-Station {
    Write-Host "The station is not started automatically. Use the Shipment Image System desktop shortcut."
}

function Test-Health {
    $port = '8741'
    $conf = Join-Path $Root 'install.conf'
    if (Test-Path $conf) {
        foreach ($line in Get-Content $conf) {
            if ($line -match '^PORT=(.+)$') { $port = $Matches[1].Trim() }
        }
    }
    for ($i = 0; $i -lt 30; $i++) {
        try {
            $r = Invoke-WebRequest -Uri "http://127.0.0.1:$port/api/health" -UseBasicParsing -TimeoutSec 2
            if ($r.StatusCode -eq 200 -and $r.Content -match '"ok"\s*:\s*true') { return $true }
        } catch { }
        Start-Sleep -Seconds 1
    }
    return $false
}

function Invoke-Robo([string]$From, [string]$To, [switch]$Mirror) {
    # /IS /IT replace a file even when a hand edit made the installed copy newer.
    $xd = @('data', '.venv', 'backups', '.git')
    $args = @($From, $To, '/E', '/IS', '/IT', '/NFL', '/NDL', '/NJH', '/NJS', '/NP', '/XD') + $xd
    if ($Mirror) { $args = @($From, $To, '/MIR', '/IS', '/IT', '/NFL', '/NDL', '/NJH', '/NJS', '/NP', '/XD') + $xd }
    & robocopy @args | Out-Null
    if ($LASTEXITCODE -ge 8) {
        Fail "Copying files failed (robocopy exit $LASTEXITCODE). Your backup was not deleted."
    }
    $global:LASTEXITCODE = 0
}

$old = Read-Version $Root
Write-Host "Shipment Image System update"
Write-Host "Previous version: $old"
Write-Host "Install folder: $Root"

Write-Host "Stopping the station."
Stop-Station
. (Join-Path $Root 'scripts\DesktopShortcuts.ps1')
Unregister-StationTasks

$stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$backup = Join-Path $Root "backups\$stamp"
New-Item -ItemType Directory -Force -Path $backup | Out-Null
Write-Host "Backing up the database, photos, and settings to $backup"
$data = Join-Path $Root 'data'
if (Test-Path $data) {
    Copy-Item $data (Join-Path $backup 'data') -Recurse -Force
} else {
    New-Item -ItemType Directory -Force -Path (Join-Path $backup 'data') | Out-Null
}
Copy-Item (Join-Path $Root 'requirements.txt') (Join-Path $backup 'requirements.txt') -Force
Set-Content -Path (Join-Path $backup 'VERSION') -Value $old -Encoding ASCII
$tree = Join-Path $backup 'tree'
New-Item -ItemType Directory -Force -Path $tree | Out-Null
Invoke-Robo $Root $tree
$script:backupReady = $true

$depsChanged = $false

function Restore-Previous {
    if ($script:rolledBack) { exit 1 }
    $script:rolledBack = $true
    Write-Host "ERROR: The new version did not stay up. Putting version $old back." -ForegroundColor Red
    Stop-Station
    Invoke-Robo (Join-Path $backup 'tree') $Root -Mirror
    $liveData = Join-Path $Root 'data'
    if (Test-Path $liveData) { Remove-Item $liveData -Recurse -Force }
    Copy-Item (Join-Path $backup 'data') $liveData -Recurse -Force
    if ($depsChanged -or $script:runtimeTouched) {
        Write-Host "Reinstalling the previous Python packages, including onnxruntime."
        $py = Join-Path $Root '.venv\Scripts\python.exe'
        & $py -m pip install -r (Join-Path $backup 'requirements.txt')
        if ($LASTEXITCODE -ne 0) {
            $msg = "Could not reinstall the previous Python packages. Do not delete $backup"
            Write-Host "ERROR: $msg"
            Write-InstallLog ("ERROR: " + $msg)
        }
    }
    $pythonw = Join-Path $Root '.venv\Scripts\pythonw.exe'
    if (Test-Path -LiteralPath $pythonw) {
        Start-Process -FilePath $pythonw -ArgumentList '-m','sis' -WorkingDirectory $Root -WindowStyle Hidden
        Write-Host "Previous version is starting. No extra console window."
    } else {
        Write-Host "Start it again from the Shipment Image System desktop shortcut."
    }
    $reason = $script:failReason
    if (-not $reason) { $reason = "The new version did not stay up." }
    Write-InstallLog ("Rolled back to version $old. $reason Previous version was started.")
    Write-Host "Rolled back to version $old."
    Write-Host "Training data and settings were restored from $backup"
    Write-Host $reason
    try { Stop-Transcript | Out-Null } catch { }
    exit 1
}

try {
    if (-not $Source -and -not $Zip -and -not $env:SIS_ZIP_URL) {
        $cfg = Join-Path $Root 'data\update-source.json'
        if (Test-Path -LiteralPath $cfg) {
            $raw = Get-Content -LiteralPath $cfg -Raw | ConvertFrom-Json
            if ($raw.mode -eq 'zip' -and $raw.local_zip) {
                $Zip = [string]$raw.local_zip
            } elseif ($raw.zip_url) {
                $env:SIS_ZIP_URL = [string]$raw.zip_url
            }
        }
        if (-not $Source -and -not $Zip -and -not $env:SIS_ZIP_URL) {
            $env:SIS_ZIP_URL = 'https://github.com/keberling/shipment-image-system/archive/refs/heads/main.zip'
        }
    }
    if ($Source) {
        if (-not (Test-Path (Join-Path $Source 'requirements.txt'))) {
            Fail "$Source does not look like the program folder (missing requirements.txt)."
        }
        Write-Host "Applying the folder $Source"
        Invoke-Robo $Source $Root -Mirror
    } elseif ($Zip -or $env:SIS_ZIP_URL) {
        if (-not $Zip) {
            $Zip = Join-Path $backup 'download.zip'
            Write-Host "Downloading $($env:SIS_ZIP_URL)"
            try {
                Invoke-WebRequest -Uri $env:SIS_ZIP_URL -OutFile $Zip -UseBasicParsing
            } catch {
                Fail "Could not download the update. Check the address and the internet. Your data was not deleted. Backup: $backup. Details: $($_.Exception.Message)"
            }
        }
        if (-not (Test-Path $Zip)) { Fail "Zip file not found: $Zip" }
        $stage = Join-Path $env:TEMP ("sis-unpack-" + [guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Force -Path $stage | Out-Null
        try {
            Expand-Archive -Path $Zip -DestinationPath $stage -Force
        } catch {
            Fail "Could not open the zip file $Zip. Details: $($_.Exception.Message)"
        }
        $src = $stage
        if (-not (Test-Path (Join-Path $src 'requirements.txt'))) {
            $found = Get-ChildItem $stage -Recurse -Filter requirements.txt -Depth 2 | Select-Object -First 1
            if (-not $found) { Fail "The zip does not contain the program (no requirements.txt)." }
            $src = $found.DirectoryName
        }
        Write-Host "Applying the zip (the data folder is not replaced)."
        Invoke-Robo $src $Root -Mirror
    } else {
        Fail "No update source was selected. The public copy is https://github.com/keberling/shipment-image-system/archive/refs/heads/main.zip or pass -Zip with a file on this PC. Your data was not deleted. Backup: $backup"
    }

    $new = Read-Version $Root
    Write-Host "New version: $new"
    if ($new -eq 'unknown') { Fail "The new copy does not contain a version. Not starting it." }

    $oldHash = (Get-FileHash (Join-Path $backup 'requirements.txt') -Algorithm SHA256).Hash
    $newHash = (Get-FileHash (Join-Path $Root 'requirements.txt') -Algorithm SHA256).Hash
    $py = Join-Path $Root '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $py)) { Fail "The Python environment is missing at $py. Run install.ps1. Training data in ${Root}\data was not changed." }
    if (-not (Test-PythonCandidate -Path $py)) {
        Fail "The Python at $py does not run, or it is older than 3.10, or it is the Microsoft Store shortcut. Run install.ps1 again. Training data in ${Root}\data was not deleted."
    }
    if ($oldHash -ne $newHash) {
        Write-Host "Python packages changed. Installing them."
        $depsChanged = $true
        & $py -m pip install -r (Join-Path $Root 'requirements.txt')
        if ($LASTEXITCODE -ne 0) { Fail "The new Python packages did not install." }
    } else {
        Write-Host "requirements.txt is unchanged. Still checking that onnxruntime is 1.22.0."
    }
    . (Join-Path $Root 'scripts\Assert-OnnxRuntime.ps1')
    $script:runtimeTouched = $true
    try { Assert-OnnxRuntime -Python $py -Repair } catch { Fail $_.Exception.Message }

    . (Join-Path $Root 'scripts\Install-GpuRuntime.ps1')
    try { Install-GpuRuntime -Python $py } catch {
        Fail ("The GPU wheel failed and the CPU build of onnxruntime 1.22.0 could not be restored. " + $_.Exception.Message)
    }
    try { Assert-OnnxRuntime -Python $py } catch {
        Fail ("onnxruntime is not 1.22.0 after the GPU step. " + $_.Exception.Message)
    }
    Write-Host "Checking recognition files (unchanged checksums are not downloaded)."
    & $py (Join-Path $Root 'scripts\fetch_model.py') --ensure
    if ($LASTEXITCODE -ne 0) { Fail "A required recognition file failed its checksum and could not be downloaded." }

    Write-Host "Checking the database."
    $env:SIS_DATA = Join-Path $Root 'data'
    & $py -m sis.migrate
    if ($LASTEXITCODE -ne 0) { Fail "The database update failed." }

    . (Join-Path $Root 'scripts\Repair-OnnxRuntime.ps1')
    try { Repair-OnnxRuntime -Python $py } catch { Fail $_.Exception.Message }

    Write-Host "Checking that the new version imports."
    & $py -c "import sis, onnxruntime; from sis import __version__; print(__version__)"
    if ($LASTEXITCODE -ne 0) { Fail "The new version did not import." }

    if ($SimulateHealthFailure) {
        Write-Host "Simulated health-check failure (test mode)."
        Restore-Previous
    }

    . (Join-Path $Root 'scripts\DesktopShortcuts.ps1')
    Unregister-StationTasks
    Install-DesktopShortcuts -Root $Root

    Write-Host "Update succeeded." -ForegroundColor Green
    Write-Host "Previous version: $old"
    Write-Host "New version: $new"
    Write-Host "The station was not started. Double-click Shipment Image System on the desktop."
    Write-Host "Close the Edge window to stop it."
    Write-Host "Backup kept at $backup (your photos are still in data\ as well)."
    try { Stop-Transcript | Out-Null } catch { }
} catch {
    Write-Host "ERROR: $($_.Exception.Message)" -ForegroundColor Red
    if (-not $script:rolledBack) { Restore-Previous }
    try { Stop-Transcript | Out-Null } catch { }
    exit 1
}
