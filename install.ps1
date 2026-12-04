# Install Shipment Image System on Windows 11.
# Run from the folder that contains this file, in PowerShell as Administrator:
#   powershell -ExecutionPolicy Bypass -File .\install.ps1
#Requires -Version 5.1
$ErrorActionPreference = 'Stop'

function Fail([string]$Message) {
    Write-Host ""
    Write-Host "ERROR: $Message" -ForegroundColor Red
    if ($script:Root) {
        $dir = Join-Path $script:Root 'data\logs'
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
        $stamp = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
        Add-Content -Path (Join-Path $dir 'install.log') -Value ($stamp + ' ERROR: ' + $Message) -Encoding ASCII
        Write-Host "Installer log: $(Join-Path $dir 'install.log')"
        Write-Host "Station log:   $(Join-Path $script:Root 'data\logs\app.log')"
    }
    try { Stop-Transcript | Out-Null } catch { }
    exit 1
}

function Step([string]$Message) {
    Write-Host ""
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Test-Administrator {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $p = New-Object Security.Principal.WindowsPrincipal($id)
    return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Refresh-Path {
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = "$machine;$user"
}

function Install-VcRedist {
    $redist = Join-Path $env:TEMP 'vc_redist.x64.exe'
    $url = 'https://aka.ms/vs/17/release/vc_redist.x64.exe'
    Write-Host "Installing the Visual C++ 2015-2022 x64 runtime (needed by the camera and recognition libraries)."
    try {
        Invoke-WebRequest -Uri $url -OutFile $redist -UseBasicParsing
        Unblock-File -LiteralPath $redist -ErrorAction SilentlyContinue
        $proc = Start-Process -FilePath $redist -ArgumentList @('/install', '/quiet', '/norestart') -Wait -PassThru
        if ($proc.ExitCode -eq 0 -or $proc.ExitCode -eq 1638 -or $proc.ExitCode -eq 3010) {
            Write-Host "Visual C++ runtime is ready (exit $($proc.ExitCode))."
            return
        }
        Write-Host "WARNING: The Visual C++ installer returned $($proc.ExitCode). The import check later will stop the install if onnxruntime still cannot load."
    } catch {
        Write-Host "WARNING: Could not install the Visual C++ runtime. Details: $($_.Exception.Message)"
    }
}

function Test-OnnxRuntime([string]$Python) {
    $output = & $Python -c "import onnxruntime as ort; print(ort.__version__)" 2>&1
    if ($LASTEXITCODE -eq 0) {
        Write-Host "onnxruntime imports ($output)."
        return $true
    }
    Write-Host "onnxruntime failed to import: $output"
    return $false
}

function Enable-LongPaths {
    try {
        New-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem' -Name 'LongPathsEnabled' -Value 1 -PropertyType DWord -Force | Out-Null
        Write-Host "Long path support is on."
    } catch {
        Write-Host "WARNING: Could not turn on long path support. Install from a short folder such as C:\sis if pip fails with a path error."
    }
}

function Install-Python312 {
    Refresh-Path
    $existing = Find-RealPython
    if ($existing) {
        Write-Host "Python is already installed: $existing"
        return $existing
    }
    Step "No working Python 3.10 or newer was found. The Microsoft Store shortcut is ignored. Installing Python 3.12"
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($winget) {
        Write-Host "Trying winget (this can take a few minutes)..."
        & winget install --id Python.Python.3.12 -e --scope machine --accept-package-agreements --accept-source-agreements --disable-interactivity
        if ($LASTEXITCODE -ne 0) {
            Write-Host "winget did not finish cleanly (exit $LASTEXITCODE). Looking for python.exe anyway, then trying python.org."
        }
        Refresh-Path
        $existing = Find-RealPython
        if ($existing) { return $existing }
    } else {
        Write-Host "winget is not available. Downloading the Python installer from python.org."
    }
    $installer = Join-Path $env:TEMP 'python-3.12.10-amd64.exe'
    $url = 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe'
    try {
        Invoke-WebRequest -Uri $url -OutFile $installer -UseBasicParsing
        Unblock-File -LiteralPath $installer -ErrorAction SilentlyContinue
    } catch {
        Fail "Could not download Python from $url. Check the internet connection and run install.ps1 again. Details: $($_.Exception.Message)"
    }
    Write-Host "Running the Python installer for all users..."
    $proc = Start-Process -FilePath $installer -ArgumentList @(
        '/quiet', 'InstallAllUsers=1', 'PrependPath=1', 'Include_pip=1', 'Include_launcher=1', 'Include_test=0'
    ) -Wait -PassThru
    if ($proc.ExitCode -ne 0 -and $proc.ExitCode -ne 3010) {
        Fail "The Python installer failed (exit $($proc.ExitCode)). Download Python 3.12 from https://www.python.org/downloads/windows/ and choose Install for all users, then run install.ps1 again."
    }
    if ($proc.ExitCode -eq 3010) {
        Write-Host "The Python installer asked for a restart later. This window will keep going with the python.exe that was just installed."
    }
    Refresh-Path
    $existing = Find-RealPython
    if (-not $existing) {
        Fail "Python 3.12 still was not found at C:\Program Files\Python312\python.exe. The Microsoft Store alias was not used. Run install.ps1 again. If it fails the same way, install Python 3.12 for all users from python.org and rerun this script."
    }
    return $existing
}

if (-not (Test-Administrator)) {
    Fail "Run this in PowerShell as Administrator. Right-click PowerShell, choose Run as administrator, then run install.ps1 again."
}

$script:Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = $script:Root
Set-Location $Root
New-Item -ItemType Directory -Force -Path (Join-Path $Root 'data\logs') | Out-Null
try { Start-Transcript -Path (Join-Path $Root 'data\logs\install.log') -Append -Force | Out-Null } catch { }
. (Join-Path $Root 'scripts\Resolve-Python.ps1')
if (-not (Test-Path (Join-Path $Root 'requirements.txt'))) {
    Fail "install.ps1 must stay in the program folder. It is looking for requirements.txt next to itself and did not find it."
}

Step "Installing into ${Root}"
Enable-LongPaths
$python = Install-Python312
Write-Host "Using $python"
Install-VcRedist

$venvDir = Join-Path $Root '.venv'
$venvPy = Join-Path $venvDir 'Scripts\python.exe'
$venvOk = $false
if (Test-Path -LiteralPath $venvPy) {
    $venvOk = Test-PythonCandidate -Path $venvPy
}
if (-not $venvOk) {
    if (Test-Path -LiteralPath $venvDir) {
        Write-Host "Removing a Python environment that does not run."
        Remove-Item -LiteralPath $venvDir -Recurse -Force -ErrorAction SilentlyContinue
        if (Test-Path -LiteralPath $venvDir) {
            Fail "Could not delete ${Root}\.venv. Close any Python window using it, delete that folder, and run install.ps1 again."
        }
    }
    Step "Creating the Python environment"
    & $python -m venv $venvDir
    if ($LASTEXITCODE -ne 0 -or -not (Test-PythonCandidate -Path $venvPy)) {
        Fail "Could not create the Python environment with ${python}. Delete ${Root}\.venv if it exists and run install.ps1 again."
    }
}

Step "Installing Python packages (first run downloads them; later the station is offline)"
& $venvPy -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) {
    Fail "pip could not start. Check the internet connection and run install.ps1 again."
}
& $venvPy -m pip install -r (Join-Path $Root 'requirements.txt')
if ($LASTEXITCODE -ne 0) {
    Fail "The Python packages did not install. opencv and onnxruntime need 64-bit Python 3.10 or newer wheels, plus the Visual C++ 2015-2022 x64 runtime. Check the internet connection. If the log mentions a missing DLL, install https://aka.ms/vs/17/release/vc_redist.x64.exe and run install.ps1 again."
}
. (Join-Path $Root 'scripts\Assert-OnnxRuntime.ps1')
try {
    Assert-OnnxRuntime -Python $venvPy -Repair
} catch {
    Fail "$($_.Exception.Message) See ${Root}\data\logs\install.log"
}
Get-ChildItem -Path (Join-Path $Root '.venv') -Recurse -File -ErrorAction SilentlyContinue | Unblock-File -ErrorAction SilentlyContinue
. (Join-Path $Root 'scripts\Repair-OnnxRuntime.ps1')
try {
    Repair-OnnxRuntime -Python $venvPy
} catch {
    Fail "$($_.Exception.Message) See ${Root}\data\logs\install.log"
}

Step "Choosing CPU or the NVIDIA GPU (Quadro P1000 uses the CUDA 12 build)"
. (Join-Path $Root 'scripts\Install-GpuRuntime.ps1')
try {
    Install-GpuRuntime -Python $venvPy
} catch {
    Fail ("The GPU wheel failed and the CPU build of onnxruntime 1.22.0 could not be restored. " + $_.Exception.Message)
}
try {
    Assert-OnnxRuntime -Python $venvPy
} catch {
    Fail "$($_.Exception.Message) See ${Root}\data\logs\install.log"
}
try {
    Repair-OnnxRuntime -Python $venvPy
} catch {
    Fail "$($_.Exception.Message) See ${Root}\data\logs\install.log"
}

Step "Checking recognition files (download only when the checksum does not match)"
& $venvPy (Join-Path $Root 'scripts\fetch_model.py') --ensure
if ($LASTEXITCODE -ne 0) {
    Fail "A required recognition file is missing and could not be downloaded. Check the internet connection and run install.ps1 again."
}

New-Item -ItemType Directory -Force -Path (Join-Path $Root 'data'), (Join-Path $Root 'backups') | Out-Null
Set-Content -Path (Join-Path $Root 'install.conf') -Value "PORT=8741" -Encoding ASCII

Step "Removing old sign-in tasks and adding desktop shortcuts"
. (Join-Path $Root 'scripts\DesktopShortcuts.ps1')
Unregister-StationTasks
Install-DesktopShortcuts -Root $Root

Write-Host ""
Write-Host "Installed." -ForegroundColor Green
Write-Host "It does not start at sign-in. Double-click Shipment Image System on the desktop."
Write-Host "Close the Edge window to stop it."
Write-Host "To update, double-click Update Shipment Image System (it asks for Administrator and stops the app first)."
Write-Host "Page, once it is open: http://127.0.0.1:8741/"
Write-Host "Photos and settings: ${Root}\data"
Write-Host "Logs: ${Root}\data\logs\app.log and ${Root}\data\logs\install.log"
Write-Host "If something looks wrong: powershell -ExecutionPolicy Bypass -File `"${Root}\scripts\Diagnose.ps1`""
try { Stop-Transcript | Out-Null } catch { }
