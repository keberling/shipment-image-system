# Paste into an Administrator PowerShell window, or run:
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\bootstrap.ps1
# Downloads the public project. No token. No git.
$ErrorActionPreference = 'Stop'

function Fail([string]$Message) {
    Write-Host ""
    Write-Host "ERROR: $Message" -ForegroundColor Red
    exit 1
}

$id = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($id)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Fail "Right-click PowerShell, choose Run as administrator, then paste this again."
}

$zipUrl = 'https://github.com/keberling/shipment-image-system/archive/refs/heads/main.zip'
$z = Join-Path $env:TEMP 'sis-main.zip'
$stage = Join-Path $env:TEMP 'sis-extract'
Write-Host "Downloading $zipUrl"
Invoke-WebRequest -UseBasicParsing -Uri $zipUrl -OutFile $z
if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
Expand-Archive -LiteralPath $z -DestinationPath $stage -Force
$src = (Get-ChildItem -LiteralPath $stage -Directory | Select-Object -First 1).FullName
if (-not $src) { Fail "The download did not contain the program folder." }
New-Item -ItemType Directory -Force -Path 'C:\sis' | Out-Null
& robocopy $src 'C:\sis' /E /NFL /NDL /NJH /NJS /nc /ns /np
if ($LASTEXITCODE -ge 8) { Fail "Could not copy the program to C:\sis (robocopy $LASTEXITCODE)." }
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File 'C:\sis\install.ps1'
if ($LASTEXITCODE -ne 0) { Fail "install.ps1 failed. Read the ERROR line above." }
