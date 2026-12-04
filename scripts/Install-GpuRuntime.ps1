# Install the recognition runtime for this PC.
# Quadro P1000 is Pascal (compute 6.1). CUDA 13 removed Pascal, so the pin is
# onnxruntime-gpu 1.22.0 with cuDNN 9.10.2.21. cuDNN 9.29 installs but every
# convolution fails on Pascal and ONNX Runtime silently uses the CPU.
# If onnxruntime-gpu is already installed, those pins are enforced even when
# nvidia-smi cannot see the card.
# ASCII only. Dot-source, then call Install-GpuRuntime -Python <venv python>.

function Test-PipPackage {
    param(
        [Parameter(Mandatory = $true)][string]$Python,
        [Parameter(Mandatory = $true)][string]$Name
    )
    & $Python -m pip show $Name 1>$null 2>$null
    return ($LASTEXITCODE -eq 0)
}

function Install-PinnedCudaWheels {
    param([Parameter(Mandatory = $true)][string]$Python)
    Write-Host "Enforcing pinned CUDA wheels. cuDNN 9.29 is not used on Pascal."
    & $Python -m pip install --upgrade "onnxruntime-gpu==1.22.0" "nvidia-cudnn-cu12==9.10.2.21" "nvidia-cublas-cu12==12.9.2.10" "nvidia-cuda-runtime-cu12==12.9.79" "nvidia-cufft-cu12==11.4.1.4" "nvidia-curand-cu12==10.3.10.19" "nvidia-cuda-nvrtc-cu12==12.9.86" "nvidia-nvjitlink-cu12==12.9.86"
    if ($LASTEXITCODE -ne 0) { return $false }
    # The CPU distribution must not sit next to the GPU build.
    & $Python -m pip uninstall -y onnxruntime 1>$null 2>$null
    $global:LASTEXITCODE = 0
    return $true
}

function Install-CpuOnnxRuntime {
    param([Parameter(Mandatory = $true)][string]$Python)
    Write-Host "Installing the CPU build of onnxruntime 1.22.0."
    & $Python -m pip uninstall -y onnxruntime-gpu 1>$null 2>$null
    & $Python -m pip install --upgrade "onnxruntime==1.22.0"
    return ($LASTEXITCODE -eq 0)
}

function Get-NvidiaDisplayProblem {
    try {
        $rows = @(Get-PnpDevice -Class Display -ErrorAction SilentlyContinue)
    } catch {
        return ""
    }
    foreach ($dev in $rows) {
        $name = [string]$dev.FriendlyName
        if ($name -notmatch 'NVIDIA') { continue }
        $present = $true
        if ($null -ne $dev.Present) { $present = [bool]$dev.Present }
        $problem = [string]$dev.Problem
        $status = [string]$dev.Status
        if (-not $present -or $problem -match 'PHANTOM' -or $status -eq 'Unknown') {
            return "NVIDIA GPU not detected by Windows - power off fully, or reseat the card"
        }
    }
    return ""
}

function Install-GpuRuntime {
    param([Parameter(Mandatory = $true)][string]$Python)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    . (Join-Path $PSScriptRoot 'Find-NvidiaSmi.ps1')
    $smi = Find-NvidiaSmi
    $driver = ""
    $gpuOk = $false
    if (-not $smi) {
        Write-Host "nvidia-smi was not found on PATH, in System32, or in NVIDIA Corporation\NVSMI."
    } else {
        $raw = & $smi --query-gpu=name,driver_version,compute_cap,memory.total --format=csv,noheader 2>&1
        if ($LASTEXITCODE -ne 0 -or -not $raw) {
            Write-Host "nvidia-smi failed:"
            foreach ($row in @($raw)) { Write-Host ([string]$row) }
        } else {
            $line = ([string](@($raw)[0])).Trim()
            Write-Host "NVIDIA GPU: $line"
            $driver = Get-NvidiaDriverVersion -Smi $smi
            Write-Host "NVIDIA driver: $driver (from $smi)"
            if ($driver -and -not (Test-Cuda12Driver $driver)) {
                Write-Host "NVIDIA driver $driver is older than 527.41. CUDA 12 cannot run. Update the NVIDIA driver."
            } else {
                $parts = $line.Split(',')
                $cap = ""
                if ($parts.Length -ge 3) { $cap = $parts[2].Trim() }
                $major = 0
                if ($cap -match '^(\d+)') { $major = [int]$Matches[1] }
                if ($major -gt 0 -and $major -lt 6) {
                    Write-Host "This GPU is older than Pascal. Staying on CPU unless a GPU wheel is already installed."
                } else {
                    $gpuOk = $true
                    if ($cap -like '6.*') {
                        Write-Host "Pascal GPU (compute $cap). CUDA 13 cannot run this chip. Installing the CUDA 12 build."
                    } else {
                        Write-Host "Installing the CUDA 12 build of ONNX Runtime (works on Pascal and newer)."
                    }
                }
            }
        }
    }
    $hidden = Get-NvidiaDisplayProblem
    if ($hidden) { Write-Host $hidden }
    $gpuPackage = Test-PipPackage -Python $Python -Name "onnxruntime-gpu"
    if ($gpuPackage -or $gpuOk) {
        Write-Host "VRAM for the models is capped at 2.5 GB in the app so a 4 GB card still has room."
        if (-not (Install-PinnedCudaWheels -Python $Python)) {
            Write-Host "The pinned GPU wheels did not install."
            if (-not (Install-CpuOnnxRuntime -Python $Python)) {
                $ErrorActionPreference = $previous
                throw "pip could not install onnxruntime 1.22.0 after the GPU install failed."
            }
            Write-Host "Recognition stays on CPU with onnxruntime 1.22.0."
        } else {
            Write-Host "Pinned CUDA wheels are installed. The CPU onnxruntime package is not beside them."
        }
    } else {
        Write-Host "No usable NVIDIA GPU was found and onnxruntime-gpu is not installed. The CPU build stays."
        if (-not (Test-PipPackage -Python $Python -Name "onnxruntime")) {
            if (-not (Install-CpuOnnxRuntime -Python $Python)) {
                $ErrorActionPreference = $previous
                throw "pip could not install onnxruntime 1.22.0."
            }
        }
    }
    & $Python -m sis.ortcheck
    if ($LASTEXITCODE -ne 0) {
        Write-Host "The runtime check failed. Restoring the CPU build of onnxruntime 1.22.0."
        if (-not (Install-CpuOnnxRuntime -Python $Python)) {
            $ErrorActionPreference = $previous
            throw "pip could not restore onnxruntime 1.22.0."
        }
        & $Python -m sis.ortcheck
        if ($LASTEXITCODE -ne 0) {
            $ErrorActionPreference = $previous
            throw "onnxruntime is not 1.22.0. Recognition will not run on an older build."
        }
        Write-Host "CUDA provider was not usable. Recognition stays on CPU with onnxruntime 1.22.0."
    } else {
        Write-Host "onnxruntime 1.22.0 is installed. CUDA is used when the card and driver allow it."
    }
    $ErrorActionPreference = $previous
}
