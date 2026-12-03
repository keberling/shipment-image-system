# Print why the station is or is not running, and save the same text.
#   powershell -ExecutionPolicy Bypass -File C:\sis\scripts\Diagnose.ps1
$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
$logDir = Join-Path $Root 'data\logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$out = Join-Path $logDir 'diagnose.txt'
$lines = New-Object System.Collections.Generic.List[string]

function Add-Line([string]$Text) {
    $script:lines.Add($Text)
    Write-Host $Text
}

Add-Line "Shipment Image System diagnose"
Add-Line ("Time: " + (Get-Date).ToString('u'))
Add-Line ("Folder: " + $Root)
Add-Line ""

Add-Line "== Health =="
try {
    $response = Invoke-WebRequest -Uri 'http://127.0.0.1:8741/api/health' -UseBasicParsing -TimeoutSec 3
    Add-Line ("HTTP " + $response.StatusCode)
    Add-Line $response.Content
} catch {
    Add-Line ("ERROR: health check failed. " + $_.Exception.Message)
}
Add-Line ""

Add-Line "== Scheduled tasks =="
foreach ($name in @('ShipmentImageSystem', 'ShipmentImageSystemKiosk')) {
    $task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    if (-not $task) {
        Add-Line ($name + ": not registered")
        continue
    }
    $info = Get-ScheduledTaskInfo -TaskName $name -ErrorAction SilentlyContinue
    Add-Line ($name + " state=" + $task.State)
    if ($info) {
        Add-Line ("  LastRunTime=" + $info.LastRunTime + " LastTaskResult=" + $info.LastTaskResult)
    }
    Add-Line ("  Execute=" + $task.Actions.Execute)
    Add-Line ("  Arguments=" + $task.Actions.Arguments)
    Add-Line ("  WorkingDirectory=" + $task.Actions.WorkingDirectory)
    Add-Line ("  UserId=" + $task.Principal.UserId + " LogonType=" + $task.Principal.LogonType + " RunLevel=" + $task.Principal.RunLevel)
}
Add-Line ""

Add-Line "== Port 8741 =="
$listeners = Get-NetTCPConnection -LocalPort 8741 -State Listen -ErrorAction SilentlyContinue
if ($listeners) {
    foreach ($row in $listeners) {
        Add-Line ("PID " + $row.OwningProcess + " " + $row.LocalAddress)
    }
} else {
    Add-Line "Nothing is listening on port 8741."
}
Add-Line ""

Add-Line "== Python =="
$pythonw = Join-Path $Root '.venv\Scripts\pythonw.exe'
$python = Join-Path $Root '.venv\Scripts\python.exe'
Add-Line ("pythonw: " + $pythonw + " exists=" + (Test-Path -LiteralPath $pythonw))
Add-Line ("python:  " + $python + " exists=" + (Test-Path -LiteralPath $python))
if (Test-Path -LiteralPath $python) {
    $version = & $python -c "import sys; print(sys.version); print(sys.executable)"
    foreach ($row in $version) { Add-Line $row }
    Add-Line "-- onnxruntime import --"
    $imported = & $python -c "import onnxruntime as o; print(o.__version__); print('\n'.join(o.get_available_providers()))" 2>&1
    if ($LASTEXITCODE -ne 0) {
        Add-Line "ERROR: import onnxruntime failed. Recognition must not guess names until this imports."
    }
    foreach ($row in $imported) { Add-Line ([string]$row) }
}
Add-Line ""

Add-Line "== GPU =="
. (Join-Path $PSScriptRoot 'Find-NvidiaSmi.ps1')
$smi = Find-NvidiaSmi
if (-not $smi) {
    Add-Line "nvidia-smi was not found on PATH, in System32, or in NVIDIA Corporation\NVSMI."
    Add-Line "Update the NVIDIA driver"
} else {
    Add-Line ("nvidia-smi: " + $smi)
    $driver = Get-NvidiaDriverVersion -Smi $smi
    Add-Line ("driver: " + $driver)
    if (Test-Cuda12Driver $driver) {
        Add-Line "This driver can run CUDA 12."
    } else {
        Add-Line "This driver is older than 527.41, so CUDA 12 will not be used."
        Add-Line "Update the NVIDIA driver"
    }
}
Add-Line ""

function Add-Tail([string]$Label, [string]$PathName) {
    Add-Line ("== " + $Label + " ==")
    $file = Join-Path $logDir $PathName
    if (-not (Test-Path -LiteralPath $file)) {
        Add-Line ("No file: " + $file)
        Add-Line ""
        return
    }
    Add-Line $file
    $tail = Get-Content -LiteralPath $file -Tail 50 -ErrorAction SilentlyContinue
    if ($tail) { foreach ($row in $tail) { Add-Line $row } }
    Add-Line ""
}

Add-Tail "app.log" "app.log"
Add-Tail "kiosk.log" "kiosk.log"
Add-Tail "install.log" "install.log"

$lines -join "`r`n" | Set-Content -LiteralPath $out -Encoding ASCII
Add-Line ""
Add-Line ("Wrote " + $out)
