# Parse every Windows script the way a developer machine should.
# Windows PowerShell 5.1 reads a BOM-less file as the system ANSI code page.
# These files must stay pure ASCII so that mis-read cannot invent a smart quote.
# PowerShell 7 (pwsh) is used here because it is what CI can install. It still
# rejects a file that already contains a smart quote, which is what 5.1 would see.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$failed = $false
$files = Get-ChildItem -Path $root -Recurse -Include *.ps1, *.bat, *.cmd -File |
    Where-Object { $_.FullName -notmatch '[\\/]\.venv[\\/]' }

if (-not $files) {
    Write-Host "ERROR: no .ps1, .bat, or .cmd files found under $root"
    exit 1
}

foreach ($file in $files) {
    $bytes = [System.IO.File]::ReadAllBytes($file.FullName)
    $high = @($bytes | Where-Object { $_ -gt 127 })
    if ($high.Count -gt 0) {
        Write-Host "ERROR: $($file.FullName) is not pure ASCII ($($high.Count) bytes above 127)."
        Write-Host "Windows PowerShell 5.1 will mis-read those bytes and the script may not parse."
        $failed = $true
        continue
    }
    if ($file.Extension -ne '.ps1') {
        Write-Host "ASCII OK $($file.Name)"
        continue
    }
    $tokens = $null
    $errors = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile($file.FullName, [ref]$tokens, [ref]$errors)
    if ($errors -and $errors.Count -gt 0) {
        Write-Host "ERROR: parse failed for $($file.FullName)"
        $errors | ForEach-Object { Write-Host $_.ToString() }
        $failed = $true
        continue
    }
    if (Get-Module -ListAvailable -Name PSScriptAnalyzer) {
        Import-Module PSScriptAnalyzer
        $issues = @(Invoke-ScriptAnalyzer -Path $file.FullName -Severity Error)
        if ($issues.Count -gt 0) {
            Write-Host "ERROR: PSScriptAnalyzer errors in $($file.Name)"
            $issues | ForEach-Object { Write-Host "$($_.RuleName) line $($_.Line): $($_.Message)" }
            $failed = $true
            continue
        }
    }
    Write-Host "OK $($file.FullName.Substring($root.Length + 1))"
}

if ($failed) { exit 1 }
Write-Host "All Windows scripts parsed."
exit 0
