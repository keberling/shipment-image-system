# Stop the station from starting at sign-in. Does not delete photos or the database.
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
Write-Host "The station will not start at sign-in."
Write-Host "Your training data is still in ${Root}\data"
Write-Host "To delete it yourself, delete that data folder."
