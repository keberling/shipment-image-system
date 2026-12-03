# Remove old sign-in tasks and put two shortcuts on the desktop.
# ASCII only. Dot-source, then call the functions.

function Unregister-StationTasks {
    foreach ($name in @('ShipmentImageSystem', 'ShipmentImageSystemKiosk', 'ShipmentImageSystemUpdateOnce')) {
        try {
            $task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
            if ($task) {
                Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
                Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
                Write-Host "Removed scheduled task $name"
            }
        } catch {
            Write-Host "WARNING: Could not remove scheduled task $name. $($_.Exception.Message)"
        }
        try {
            & schtasks.exe /Delete /F /TN $name 2>$null | Out-Null
        } catch { }
    }
}

function New-StationShortcut {
    param(
        [Parameter(Mandatory = $true)][string]$Desktop,
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][string]$Arguments,
        [Parameter(Mandatory = $true)][string]$WorkingDirectory,
        [switch]$RunAsAdmin
    )
    if (-not (Test-Path -LiteralPath $Desktop)) { return }
    $shell = New-Object -ComObject WScript.Shell
    $lnk = Join-Path $Desktop ($Name + '.lnk')
    $shortcut = $shell.CreateShortcut($lnk)
    $shortcut.TargetPath = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $shortcut.Arguments = $Arguments
    $shortcut.WorkingDirectory = $WorkingDirectory
    $shortcut.WindowStyle = 7
    $shortcut.Description = $Name
    $shortcut.Save()
    if ($RunAsAdmin) {
        $bytes = [System.IO.File]::ReadAllBytes($lnk)
        $bytes[0x15] = $bytes[0x15] -bor 0x20
        [System.IO.File]::WriteAllBytes($lnk, $bytes)
    }
    Write-Host "Shortcut: $lnk"
}

function Install-DesktopShortcuts {
    param([Parameter(Mandatory = $true)][string]$Root)
    $openArgs = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$Root\Open-Station.ps1`""
    $updateArgs = "-NoProfile -ExecutionPolicy Bypass -NoExit -File `"$Root\update.ps1`""
    $desktops = New-Object System.Collections.Generic.List[string]
    $userDesktop = [Environment]::GetFolderPath('Desktop')
    if ($userDesktop) { $desktops.Add($userDesktop) }
    if ($env:PUBLIC) {
        $publicDesktop = Join-Path $env:PUBLIC 'Desktop'
        if ((Test-Path -LiteralPath $publicDesktop) -and ($desktops -notcontains $publicDesktop)) {
            $desktops.Add($publicDesktop)
        }
    }
    foreach ($desktop in $desktops) {
        try {
            New-StationShortcut -Desktop $desktop -Name 'Shipment Image System' -Arguments $openArgs -WorkingDirectory $Root
            New-StationShortcut -Desktop $desktop -Name 'Update Shipment Image System' -Arguments $updateArgs -WorkingDirectory $Root -RunAsAdmin
        } catch {
            Write-Host "WARNING: Could not write shortcuts on $desktop. $($_.Exception.Message)"
        }
    }
}
