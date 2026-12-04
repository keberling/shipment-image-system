# Install the recognition runtime for this PC.
# Quadro P1000 is Pascal (compute 6.1). CUDA 13 removed Pascal, so the pin is
# onnxruntime-gpu 1.22.0, which is the CUDA 12.8 build, plus the pip CUDA and
# cuDNN wheels. No separate CUDA toolkit install.
# Dot-source this file, then call Install-GpuRuntime -Python <venv python>.

function Install-GpuRuntime {
    param([Parameter(Mandatory = $true)][string]$Python)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    . (Join-Path $PSScriptRoot 'Find-NvidiaSmi.ps1')
    $smi = Find-NvidiaSmi
    if (-not $smi) {
        Write-Host "nvidia-smi was not found on PATH, in System32, or in C:\Program Files\NVIDIA Corporation\NVSMI."
        Write-Host "Update the NVIDIA driver if a Quadro is installed. Recognition stays on CPU."
        $ErrorActionPreference = $previous
        return
    }
    $driver = Get-NvidiaDriverVersion -Smi $smi
    Write-Host "NVIDIA driver: $driver (from $smi)"
    if (-not (Test-Cuda12Driver $driver)) {
        Write-Host "This driver is older than 527.41. CUDA 12 cannot run. Update the NVIDIA driver."
        Write-Host "Recognition stays on CPU."
        $ErrorActionPreference = $previous
        return
    }
    $info = & $smi --query-gpu=name,compute_cap,memory.total --format=csv,noheader 2>$null
    if (-not $info) {
        Write-Host "nvidia-smi did not list a GPU. Recognition stays on CPU."
        $ErrorActionPreference = $previous
        return
    }
    $line = ($info | Select-Object -First 1).ToString()
    Write-Host "NVIDIA GPU: $line"
    $parts = $line.Split(',')
    $cap = ''
    if ($parts.Length -ge 2) { $cap = $parts[1].Trim() }
    $major = 0
    if ($cap -match '^(\d+)') { $major = [int]$Matches[1] }
    if ($major -gt 0 -and $major -lt 6) {
        Write-Host "This GPU is older than Pascal. Staying on CPU."
        $ErrorActionPreference = $previous
        return
    }
    if ($cap -like '6.*') {
        Write-Host "Pascal GPU (compute $cap). CUDA 13 cannot run this chip. Installing the CUDA 12 build."
    } else {
        Write-Host "Installing the CUDA 12 build of ONNX Runtime (works on Pascal and newer)."
    }
    Write-Host "VRAM for the models is capped at 2.5 GB in the app so a 4 GB card still has room."
    & $Python -m pip uninstall -y onnxruntime onnxruntime-gpu onnxruntime-directml | Out-Null
    # cuDNN 9.29 installs but every conv fails on Pascal and ORT silently uses CPU.
    # FP32 only. INT8 was slower on this GPU.
    & $Python -m pip install "onnxruntime-gpu==1.22.0" "nvidia-cudnn-cu12==9.10.2.21" "nvidia-cublas-cu12==12.9.2.10" "nvidia-cuda-runtime-cu12==12.9.79" "nvidia-cufft-cu12==11.4.1.4" "nvidia-curand-cu12==10.3.10.19" "nvidia-cuda-nvrtc-cu12==12.9.86" "nvidia-nvjitlink-cu12==12.9.86"
    if ($LASTEXITCODE -ne 0) {
        Write-Host "The GPU runtime did not install. Removing it and restoring CPU onnxruntime 1.22.0."
        & $Python -m pip uninstall -y onnxruntime-gpu | Out-Null
        & $Python -m pip install --upgrade "onnxruntime==1.22.0"
        if ($LASTEXITCODE -ne 0) {
            $ErrorActionPreference = $previous
            throw "pip could not install onnxruntime 1.22.0 after the GPU install failed."
        }
    } else {
        & $Python -m pip uninstall -y onnxruntime | Out-Null
        Write-Host "CUDA 12 wheels are installed. The CPU onnxruntime package is not installed beside them. No CUDA toolkit is required."
    }
    & $Python -m sis.ortcheck
    if ($LASTEXITCODE -ne 0) {
        Write-Host "The GPU build is not onnxruntime 1.22.0. Restoring the CPU pin."
        & $Python -m pip install --upgrade "onnxruntime==1.22.0"
        if ($LASTEXITCODE -ne 0) {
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
        Write-Host "onnxruntime 1.22.0 is installed. CUDA is used when the driver allows it, otherwise CPU."
    }
    $ErrorActionPreference = $previous
}
