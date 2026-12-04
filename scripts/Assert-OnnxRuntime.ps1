# Fail unless this venv has onnxruntime 1.22.0.
# An update used to skip pip when requirements.txt was unchanged, so 1.18.1
# could stay installed. -Repair installs the pin once, then checks again.
# ASCII only.

function Assert-OnnxRuntime {
    param(
        [Parameter(Mandatory = $true)][string]$Python,
        [switch]$Repair
    )
    & $Python -m sis.ortcheck
    if ($LASTEXITCODE -eq 0) { return }
    if (-not $Repair) {
        throw "onnxruntime is not version 1.22.0. The station will not keep an older build."
    }
    Write-Host "onnxruntime is not 1.22.0. Installing the pinned build."
    & $Python -m pip install --upgrade "onnxruntime==1.22.0"
    if ($LASTEXITCODE -ne 0) {
        throw "pip could not install onnxruntime 1.22.0."
    }
    & $Python -m sis.ortcheck
    if ($LASTEXITCODE -ne 0) {
        throw "onnxruntime is still not 1.22.0 after pip install."
    }
}
