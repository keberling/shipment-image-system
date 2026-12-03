# Install the recognition runtime for this PC.
# Quadro P1000 is Pascal (compute 6.1). CUDA 13 removed Pascal, so the pin is
# onnxruntime-gpu 1.22.0, which is the CUDA 12.8 build, plus the pip CUDA and
# cuDNN wheels. No separate CUDA toolkit install.
# Dot-source this file, then call Install-GpuRuntime -Python <venv python>.

function Install-GpuRuntime {
    param([Parameter(Mandatory = $true)][string]$Python)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
    if (-not $smi) {
        Write-Host "No nvidia-smi. Trying DirectML for an Intel GPU, then CPU."
        & $Python -m pip install "onnxruntime-directml==1.22.0"
        if ($LASTEXITCODE -ne 0) {
            & $Python -m pip install onnxruntime-directml
        }
        if ($LASTEXITCODE -ne 0) {
            Write-Host "DirectML is not available. Recognition stays on CPU."
            & $Python -m pip install "onnxruntime>=1.18"
        }
        $ErrorActionPreference = $previous
        return
    }
    $info = & nvidia-smi --query-gpu=name,compute_cap,memory.total --format=csv,noheader 2>$null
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
    & $Python -m pip install "onnxruntime-gpu==1.22.0" "nvidia-cuda-runtime-cu12" "nvidia-cublas-cu12" "nvidia-cudnn-cu12" "nvidia-cuda-nvrtc-cu12" "nvidia-cufft-cu12" "nvidia-curand-cu12"
    if ($LASTEXITCODE -ne 0) {
        Write-Host "The GPU runtime did not install. Restoring the CPU runtime."
        & $Python -m pip install "onnxruntime>=1.18"
    } else {
        Write-Host "CUDA runtime wheels are installed. A separate CUDA toolkit is not required."
    }
    $ErrorActionPreference = $previous
}
