# Fail unless this venv has a usable onnxruntime 1.22.0.
# When onnxruntime-gpu is installed, nvidia-cudnn-cu12 must be 9.10.2.21
# and the CPU onnxruntime package must be absent.
# -Repair installs the CPU build, or re-pins the GPU wheels, then checks again.
# ASCII only.

function Assert-OnnxRuntime {
    param(
        [Parameter(Mandatory = $true)][string]$Python,
        [switch]$Repair
    )
    $output = & $Python -m sis.ortcheck 2>&1 | Out-String
    if ($LASTEXITCODE -eq 0) {
        Write-Host $output
        return
    }
    Write-Host $output
    if (-not $Repair) {
        throw "onnxruntime is not the pinned build."
    }
    if ($output -match 'action=pin-gpu') {
        . (Join-Path $PSScriptRoot 'Install-GpuRuntime.ps1')
        if (-not (Install-PinnedCudaWheels -Python $Python)) {
            throw "Could not install the pinned CUDA wheels (cuDNN 9.10.2.21)."
        }
    } else {
        Write-Host "Installing the CPU build of onnxruntime 1.22.0."
        & $Python -m pip install --upgrade "onnxruntime==1.22.0"
        if ($LASTEXITCODE -ne 0) {
            throw "pip could not install onnxruntime 1.22.0."
        }
    }
    & $Python -m sis.ortcheck
    if ($LASTEXITCODE -ne 0) {
        throw "onnxruntime is still not the pinned build after repair."
    }
}
