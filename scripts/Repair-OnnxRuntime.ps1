# Make `import onnxruntime` work. Do nothing if it already imports.
# If it does not: install the current VC++ x64 redist, then the pip msvc-runtime
# package, and copy those DLLs next to onnxruntime. Verify again.
# ASCII only.

function Repair-OnnxRuntime {
    param([Parameter(Mandatory = $true)][string]$Python)

    function Test-Import {
        & $Python -c "import onnxruntime as ort; print(ort.__version__)" 2>&1 | Out-Null
        return ($LASTEXITCODE -eq 0)
    }

    if (Test-Import) {
        Write-Host "onnxruntime already imports. Leaving the installed files alone."
        return
    }

    Write-Host "onnxruntime did not import. Installing the Visual C++ 2015-2022 x64 runtime."
    $redist = Join-Path $env:TEMP 'vc_redist.x64.exe'
    try {
        Invoke-WebRequest -Uri 'https://aka.ms/vs/17/release/vc_redist.x64.exe' -OutFile $redist -UseBasicParsing
        Unblock-File -LiteralPath $redist -ErrorAction SilentlyContinue
        $proc = Start-Process -FilePath $redist -ArgumentList @('/install', '/quiet', '/norestart') -Wait -PassThru
        Write-Host "Visual C++ installer exit $($proc.ExitCode)."
    } catch {
        Write-Host "WARNING: Could not run the Visual C++ installer. $($_.Exception.Message)"
    }
    if (Test-Import) {
        Write-Host "onnxruntime imports after the Visual C++ runtime install."
        return
    }

    Write-Host "Still failing. Installing the msvc-runtime package and copying its DLLs next to onnxruntime."
    & $Python -m pip install msvc-runtime
    $site = & $Python -c "import sysconfig; print(sysconfig.get_path('purelib'))"
    if ($LASTEXITCODE -ne 0 -or -not $site) {
        throw "Could not find the Python package folder, and import onnxruntime still fails."
    }
    $site = $site.ToString().Trim()
    $capi = Join-Path $site 'onnxruntime\capi'
    if (-not (Test-Path -LiteralPath $capi)) {
        throw "onnxruntime is not installed in $site, and import still fails."
    }
    $names = @('vcruntime140.dll', 'vcruntime140_1.dll', 'msvcp140.dll', 'msvcp140_1.dll')
    $found = @{}
    Get-ChildItem -Path $site -Recurse -File -Include $names -ErrorAction SilentlyContinue | ForEach-Object {
        if (-not $found.ContainsKey($_.Name)) { $found[$_.Name] = $_.FullName }
    }
    $system32 = Join-Path $env:SystemRoot 'System32'
    foreach ($name in $names) {
        if (-not $found.ContainsKey($name)) {
            $sys = Join-Path $system32 $name
            if (Test-Path -LiteralPath $sys) { $found[$name] = $sys }
        }
    }
    foreach ($name in $names) {
        if (-not $found.ContainsKey($name)) {
            Write-Host "WARNING: $name was not found to copy."
            continue
        }
        $dest = Join-Path $capi $name
        Copy-Item -LiteralPath $found[$name] -Destination $dest -Force
        Write-Host "Copied $name into onnxruntime\capi"
    }
    if (-not (Test-Import)) {
        throw "import onnxruntime still fails after the Visual C++ runtime and the DLL copy. See the log. The station will not guess item names without this library."
    }
    Write-Host "onnxruntime imports after the DLL copy."
}
