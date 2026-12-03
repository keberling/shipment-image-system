# Find a real CPython. The Microsoft Store "python.exe" under WindowsApps is a
# stub: it exists on disk, then exits and tells you to install from the Store.
# Windows PowerShell 5.1 will happily return that path from Get-Command.
# Callers must use the full path this function returns, not the name "python".

function Join-InstallPath {
    param([string]$Parent, [string]$Child)
    if ([string]::IsNullOrWhiteSpace($Parent)) { return $Child }
    $parentTrim = $Parent.TrimEnd('\', '/')
    $childTrim = $Child.TrimStart('\', '/')
    # Drive-letter paths must not go through Join-Path on a non-Windows host
    # (the test runner) and do not need it on Windows either.
    if ($parentTrim -match '^[A-Za-z]:' -or $parentTrim.Contains('\') -or $childTrim.Contains('\')) {
        return ($parentTrim + '\' + $childTrim)
    }
    return (Join-Path $parentTrim $childTrim)
}

function Test-WindowsAppsPath {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { return $true }
    $norm = $Path.Replace('/', '\')
    return $norm -match '(?i)(^|\\)WindowsApps(\\|$)'
}

function Invoke-PythonRaw {
    param(
        [string]$File,
        [string[]]$ArgumentList,
        [scriptblock]$Runner
    )
    if ($Runner) {
        $result = & $Runner $File $ArgumentList
        $code = 1
        $text = ''
        if ($result -is [hashtable] -or $result -is [System.Collections.Specialized.OrderedDictionary]) {
            if ($null -ne $result.ExitCode) { $code = [int]$result.ExitCode }
            if ($null -ne $result.Output) { $text = [string]$result.Output }
        }
        return @{ ExitCode = $code; Output = $text }
    }
    $code = 1
    $text = ''
    $prev = $null
    $havePref = $false
    try {
        if (Test-Path -Path 'variable:PSNativeCommandUseErrorActionPreference') {
            $prev = $PSNativeCommandUseErrorActionPreference
            $havePref = $true
            $PSNativeCommandUseErrorActionPreference = $false
        }
        $text = [string](& $File @ArgumentList 2>&1 | Out-String)
        if ($null -eq $LASTEXITCODE) { $code = 0 } else { $code = [int]$LASTEXITCODE }
    } catch {
        $code = 1
        $text = [string]$_.Exception.Message
    } finally {
        if ($havePref) { $PSNativeCommandUseErrorActionPreference = $prev }
    }
    return @{ ExitCode = $code; Output = $text }
}

function Test-StoreStubText {
    param([string]$Text)
    if ([string]::IsNullOrEmpty($Text)) { return $false }
    if ($Text -match 'Python was not found') { return $true }
    if ($Text -match 'Microsoft Store') { return $true }
    if ($Text -match 'App execution aliases') { return $true }
    return $false
}

function Test-PythonCandidate {
    param(
        [string]$Path,
        [scriptblock]$Runner
    )
    if (Test-WindowsAppsPath $Path) { return $false }
    if (-not $Runner) {
        if ([string]::IsNullOrWhiteSpace($Path)) { return $false }
        if (-not (Test-Path -LiteralPath $Path)) { return $false }
    }
    $versionRun = Invoke-PythonRaw -File $Path -ArgumentList @('--version') -Runner $Runner
    if ($versionRun.ExitCode -ne 0) { return $false }
    if (Test-StoreStubText $versionRun.Output) { return $false }

    $probe = Invoke-PythonRaw -File $Path -ArgumentList @(
        '-c', 'import venv, ensurepip, sys; print(sys.version_info[:2])'
    ) -Runner $Runner
    if ($probe.ExitCode -ne 0) { return $false }
    if (Test-StoreStubText $probe.Output) { return $false }
    if ($probe.Output -notmatch '\((\d+),\s*(\d+)\)') { return $false }
    $major = [int]$Matches[1]
    $minor = [int]$Matches[2]
    if ($major -lt 3) { return $false }
    if ($major -eq 3 -and $minor -lt 10) { return $false }

    $bits = Invoke-PythonRaw -File $Path -ArgumentList @(
        '-c', 'import struct; print(struct.calcsize(''P'')*8)'
    ) -Runner $Runner
    if ($bits.ExitCode -ne 0) { return $false }
    if ($bits.Output -notmatch '(?m)^\s*64\s*$') { return $false }
    return $true
}

function Find-RealPython {
    param(
        [string]$ProgramFiles,
        [string]$ProgramFilesX86,
        [string]$LocalAppData,
        [string]$PyLauncher,
        [string[]]$PathCommands,
        [switch]$SkipPathSearch,
        [scriptblock]$Runner
    )
    if (-not $PSBoundParameters.ContainsKey('ProgramFiles')) { $ProgramFiles = [string]$env:ProgramFiles }
    if (-not $PSBoundParameters.ContainsKey('ProgramFilesX86')) { $ProgramFilesX86 = [string]${env:ProgramFiles(x86)} }
    if (-not $PSBoundParameters.ContainsKey('LocalAppData')) { $LocalAppData = [string]$env:LocalAppData }

    $launchers = @()
    if ($PSBoundParameters.ContainsKey('PyLauncher')) {
        if ($PyLauncher) { $launchers += $PyLauncher }
    } elseif (-not $SkipPathSearch) {
        $pyCmd = Get-Command py -ErrorAction SilentlyContinue
        if ($pyCmd -and $pyCmd.Source) { $launchers += [string]$pyCmd.Source }
        if ($env:SystemRoot) {
            $defaultPy = Join-InstallPath $env:SystemRoot 'py.exe'
            if ($defaultPy -notin $launchers) { $launchers += $defaultPy }
        }
    }
    foreach ($launcher in $launchers) {
        if (Test-WindowsAppsPath $launcher) { continue }
        $asked = Invoke-PythonRaw -File $launcher -ArgumentList @(
            '-3', '-c', 'import sys; print(sys.executable)'
        ) -Runner $Runner
        if ($asked.ExitCode -ne 0) { continue }
        if (Test-StoreStubText $asked.Output) { continue }
        $exe = $null
        foreach ($line in ($asked.Output -split '\r?\n')) {
            $trim = $line.Trim()
            if ($trim) { $exe = $trim }
        }
        if ($exe -and (Test-PythonCandidate -Path $exe -Runner $Runner)) { return $exe }
    }

    $versions = @('Python312', 'Python313', 'Python311', 'Python310', 'Python314')
    $candidates = New-Object System.Collections.Generic.List[string]
    foreach ($root in @($ProgramFiles, $ProgramFilesX86)) {
        if ([string]::IsNullOrWhiteSpace($root)) { continue }
        foreach ($ver in $versions) {
            $candidates.Add((Join-InstallPath (Join-InstallPath $root $ver) 'python.exe'))
        }
    }
    if (-not [string]::IsNullOrWhiteSpace($LocalAppData)) {
        foreach ($ver in $versions) {
            $candidates.Add((Join-InstallPath $LocalAppData "Programs\Python\$ver\python.exe"))
        }
    }
    foreach ($candidate in $candidates) {
        if (Test-PythonCandidate -Path $candidate -Runner $Runner) { return $candidate }
    }

    $discovered = @()
    if ($PSBoundParameters.ContainsKey('PathCommands')) {
        $discovered = @($PathCommands)
    } elseif (-not $SkipPathSearch) {
        foreach ($name in @('python', 'python3')) {
            $cmd = Get-Command $name -ErrorAction SilentlyContinue
            if ($cmd -and $cmd.Source) { $discovered += [string]$cmd.Source }
        }
    }
    foreach ($candidate in $discovered) {
        if (Test-PythonCandidate -Path $candidate -Runner $Runner) { return $candidate }
    }
    return $null
}
