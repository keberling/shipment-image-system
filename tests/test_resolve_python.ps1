# Unit-test Python resolution with a fake runner. No real python.exe is launched.
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path (Split-Path -Parent $here) 'scripts\Resolve-Python.ps1')

$failures = 0
function Assert-True {
    param([bool]$Condition, [string]$Message)
    if (-not $Condition) {
        Write-Host "FAIL: $Message"
        $script:failures++
    } else {
        Write-Host "ok: $Message"
    }
}

$stub = 'C:\Users\vexitey\AppData\Local\Microsoft\WindowsApps\python.exe'
$good = 'C:\Program Files\Python312\python.exe'
$old = 'C:\Program Files\Python38\python.exe'
$broken = 'C:\Tools\broken-python.exe'
$pyOk = 'C:\Windows\py.exe'
$pyStub = 'C:\Users\vexitey\AppData\Local\Microsoft\WindowsApps\py.exe'
$storeMessage = 'Python was not found; run without arguments to install from the Microsoft Store, or disable this shortcut from Settings > Apps > Advanced app settings > App execution aliases.'

$runner = {
    param($File, $ArgumentList)
    $argText = [string]($ArgumentList -join ' ')
    $norm = ([string]$File).Replace('/', '\')
    if ($norm -match '(?i)\\WindowsApps\\') {
        return @{ ExitCode = 9009; Output = $storeMessage }
    }
    if ($norm -match '(?i)\\py\.exe$') {
        if ($norm -match '(?i)\\WindowsApps\\') {
            return @{ ExitCode = 9009; Output = $storeMessage }
        }
        return @{ ExitCode = 0; Output = $good }
    }
    if ($norm -eq $old) {
        if ($argText -match '--version') { return @{ ExitCode = 0; Output = 'Python 3.8.10' } }
        if ($argText -match 'version_info') { return @{ ExitCode = 0; Output = '(3, 8)' } }
        if ($argText -match 'calcsize') { return @{ ExitCode = 0; Output = '64' } }
    }
    if ($norm -eq $broken) {
        if ($argText -match '--version') { return @{ ExitCode = 0; Output = 'Python 3.12.10' } }
        return @{ ExitCode = 1; Output = 'No module named venv' }
    }
    if ($norm -eq $good) {
        if ($argText -match '--version') { return @{ ExitCode = 0; Output = 'Python 3.12.10' } }
        if ($argText -match 'version_info') { return @{ ExitCode = 0; Output = '(3, 12)' } }
        if ($argText -match 'calcsize') { return @{ ExitCode = 0; Output = '64' } }
    }
    return @{ ExitCode = 1; Output = 'not python' }
}

Assert-True (Test-WindowsAppsPath $stub) "WindowsApps python.exe is classified as a stub path"
Assert-True (Test-WindowsAppsPath $pyStub) "WindowsApps py.exe is classified as a stub path"
Assert-True (-not (Test-WindowsAppsPath $good)) "Program Files python.exe is not a stub path"
Assert-True (-not (Test-PythonCandidate -Path $stub -Runner $runner)) "stub that fails is rejected"

$onlyStub = Find-RealPython -SkipPathSearch -PathCommands @($stub) -ProgramFiles 'C:\NoSuch' -ProgramFilesX86 '' -LocalAppData 'C:\NoSuchLocal' -PyLauncher '' -Runner $runner
Assert-True ([string]::IsNullOrEmpty($onlyStub)) "a machine with only the Store alias resolves to nothing (got '$onlyStub')"

$picked = Find-RealPython -SkipPathSearch -PathCommands @($stub) -ProgramFiles 'C:\Program Files' -ProgramFilesX86 '' -LocalAppData 'C:\NoSuchLocal' -PyLauncher '' -Runner $runner
Assert-True ($picked -eq $good) "known Python 3.12 is chosen instead of the Store alias (got '$picked')"

$py38 = 'C:\Tools\python38\python.exe'
$tooOld = Find-RealPython -SkipPathSearch -PathCommands @($py38) -ProgramFiles 'C:\NoSuch' -ProgramFilesX86 '' -LocalAppData 'C:\NoSuchLocal' -PyLauncher '' -Runner {
    param($File, $ArgumentList)
    $argText = [string]($ArgumentList -join ' ')
    if ($argText -match '--version') { return @{ ExitCode = 0; Output = 'Python 3.8.10' } }
    if ($argText -match 'version_info') { return @{ ExitCode = 0; Output = '(3, 8)' } }
    if ($argText -match 'calcsize') { return @{ ExitCode = 0; Output = '64' } }
    return @{ ExitCode = 1; Output = 'no' }
}
Assert-True ([string]::IsNullOrEmpty($tooOld)) "Python 3.8 is below 3.10 and is rejected (got '$tooOld')"

$py32 = 'C:\Tools\python32\python.exe'
$bits32 = Find-RealPython -SkipPathSearch -PathCommands @($py32) -ProgramFiles 'C:\NoSuch' -ProgramFilesX86 '' -LocalAppData 'C:\NoSuchLocal' -PyLauncher '' -Runner {
    param($File, $ArgumentList)
    $argText = [string]($ArgumentList -join ' ')
    if ($argText -match '--version') { return @{ ExitCode = 0; Output = 'Python 3.12.10' } }
    if ($argText -match 'version_info') { return @{ ExitCode = 0; Output = '(3, 12)' } }
    if ($argText -match 'calcsize') { return @{ ExitCode = 0; Output = '32' } }
    return @{ ExitCode = 1; Output = 'no' }
}
Assert-True ([string]::IsNullOrEmpty($bits32)) "32-bit Python is rejected because the wheels are 64-bit (got '$bits32')"

$noVenv = Find-RealPython -SkipPathSearch -PathCommands @($broken) -ProgramFiles 'C:\NoSuch' -ProgramFilesX86 '' -LocalAppData 'C:\NoSuchLocal' -PyLauncher '' -Runner $runner
Assert-True ([string]::IsNullOrEmpty($noVenv)) "python that cannot import venv is rejected (got '$noVenv')"

$fromPy = Find-RealPython -SkipPathSearch -PathCommands @($stub) -ProgramFiles 'C:\NoSuch' -ProgramFilesX86 '' -LocalAppData 'C:\NoSuchLocal' -PyLauncher $pyOk -Runner $runner
Assert-True ($fromPy -eq $good) "py -3 result is used when it is a real interpreter (got '$fromPy')"

$fromStorePy = Find-RealPython -SkipPathSearch -PathCommands @($stub) -ProgramFiles 'C:\Program Files' -ProgramFilesX86 '' -LocalAppData 'C:\NoSuchLocal' -PyLauncher $pyStub -Runner $runner
Assert-True ($fromStorePy -eq $good) "Store py.exe is ignored and the real install is used (got '$fromStorePy')"

if ($failures -gt 0) {
    Write-Host "$failures assertion(s) failed"
    exit 1
}
$real = $null
foreach ($name in @('python3', 'python')) {
    $cmd = Get-Command $name -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -and -not (Test-WindowsAppsPath $cmd.Source)) {
        $real = [string]$cmd.Source
        break
    }
}
if ($real) {
    if (-not (Test-PythonCandidate -Path $real)) {
        throw "The real interpreter failed the version and bitness probes: $real"
    }
    Write-Host "ok: real interpreter probes passed for $real"
}

Write-Host "Python resolution tests passed."
exit 0
