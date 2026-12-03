# nvidia-smi is often not on PATH. The Quadro driver puts it here:
#   C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe
# CUDA 12 needs driver 527.41 or newer. 391.33 is too old.
# ASCII only.

function Find-NvidiaSmi {
    $candidates = New-Object System.Collections.Generic.List[string]
    $cmd = Get-Command nvidia-smi -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source) { $candidates.Add([string]$cmd.Source) }
    if ($env:SystemRoot) {
        $candidates.Add((Join-Path $env:SystemRoot 'System32\nvidia-smi.exe'))
    }
    $program = $env:ProgramFiles
    if (-not $program) { $program = 'C:\Program Files' }
    $candidates.Add((Join-Path $program 'NVIDIA Corporation\NVSMI\nvidia-smi.exe'))
    foreach ($path in $candidates) {
        if ($path -and (Test-Path -LiteralPath $path)) { return $path }
    }
    return $null
}

function Test-Cuda12Driver {
    param([string]$Version)
    if ($Version -notmatch '^(\d+)\.(\d+)') { return $false }
    $major = [int]$Matches[1]
    $minor = [int]$Matches[2]
    if ($major -gt 527) { return $true }
    if ($major -eq 527 -and $minor -ge 41) { return $true }
    return $false
}

function Get-NvidiaDriverVersion {
    param([string]$Smi)
    if ($Smi) {
        $raw = & $Smi --query-gpu=driver_version --format=csv,noheader 2>$null
        if ($LASTEXITCODE -eq 0 -and $raw) {
            return ([string](@($raw)[0])).Trim()
        }
    }
    try {
        $row = Get-CimInstance Win32_PnPSignedDriver -ErrorAction SilentlyContinue |
            Where-Object { $_.DeviceName -match 'NVIDIA' } |
            Select-Object -First 1
        if ($row -and $row.DriverVersion) { return [string]$row.DriverVersion }
    } catch { }
    return ''
}
