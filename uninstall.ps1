# Remove leftover sign-in tasks and the desktop shortcuts. Does not delete photos.
$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Write-Host "Removing startup tasks. Photos and the database in ${Root}\data are kept."
foreach ($name in @('ShipmentImageSystem', 'ShipmentImageSystemKiosk', 'ShipmentImageSystemUpdateOnce')) {
    $task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    if ($task) {
        Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
        Write-Host "Removed task $name"
    }
}
foreach ($exeName in @('python.exe', 'pythonw.exe')) {
    Get-CimInstance Win32_Process -Filter "Name = '$exeName'" -ErrorAction SilentlyContinue | ForEach-Object {
        if ($_.CommandLine -and $_.CommandLine -like "*$Root*" -and $_.CommandLine -like '*-m sis*') {
            Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
        }
    }
}
Write-Host "Sign-in tasks are removed. Desktop shortcuts for this user were removed if they were here."
$desktop = [Environment]::GetFolderPath('Desktop')
foreach ($name in @('Shipment Image System.lnk', 'Update Shipment Image System.lnk')) {
    $lnk = Join-Path $desktop $name
    if (Test-Path -LiteralPath $lnk) { Remove-Item -LiteralPath $lnk -Force -ErrorAction SilentlyContinue }
}
Write-Host "Your training data is still in ${Root}\data"
Write-Host "To delete it yourself, delete that data folder."
