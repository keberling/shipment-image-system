# Start the station so it is not a child of this console.
# Closing the installer window must not kill it. The exit code 0xC000013A
# (STATUS_CONTROL_C_EXIT) is what Windows reports when a console program
# receives CTRL_CLOSE because its console went away.
# Dot-source this file. It is ASCII on purpose.

function Start-DetachedProcess {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string]$Arguments = '',
        [string]$WorkingDirectory = ''
    )
    if (-not (Test-Path -LiteralPath $FilePath)) {
        throw "Cannot start. File not found: $FilePath"
    }
    if (-not $WorkingDirectory) {
        $WorkingDirectory = Split-Path -Parent $FilePath
    }
    $exe = (Resolve-Path -LiteralPath $FilePath).Path
    $command = '"' + $exe + '"'
    if ($Arguments) { $command = $command + ' ' + $Arguments }
    if (-not ('SisNativeProcess' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public class SisNativeProcess {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct STARTUPINFO {
        public int cb;
        public string lpReserved;
        public string lpDesktop;
        public string lpTitle;
        public int dwX;
        public int dwY;
        public int dwXSize;
        public int dwYSize;
        public int dwXCountChars;
        public int dwYCountChars;
        public int dwFillAttribute;
        public int dwFlags;
        public short wShowWindow;
        public short cbReserved2;
        public IntPtr lpReserved2;
        public IntPtr hStdInput;
        public IntPtr hStdOutput;
        public IntPtr hStdError;
    }
    [StructLayout(LayoutKind.Sequential)]
    public struct PROCESS_INFORMATION {
        public IntPtr hProcess;
        public IntPtr hThread;
        public int dwProcessId;
        public int dwThreadId;
    }
    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    public static extern bool CreateProcess(
        string lpApplicationName,
        string lpCommandLine,
        IntPtr lpProcessAttributes,
        IntPtr lpThreadAttributes,
        bool bInheritHandles,
        uint dwCreationFlags,
        IntPtr lpEnvironment,
        string lpCurrentDirectory,
        ref STARTUPINFO lpStartupInfo,
        out PROCESS_INFORMATION lpProcessInformation);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool CloseHandle(IntPtr hObject);
    public static int Start(string application, string commandLine, string directory) {
        STARTUPINFO si = new STARTUPINFO();
        si.cb = Marshal.SizeOf(typeof(STARTUPINFO));
        PROCESS_INFORMATION pi;
        // DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP.
        // The new process is not attached to this console, so CTRL_CLOSE
        // from this window does not reach it.
        uint flags = 0x00000008 | 0x00000200;
        bool ok = CreateProcess(application, commandLine, IntPtr.Zero, IntPtr.Zero, false, flags, IntPtr.Zero, directory, ref si, out pi);
        if (!ok) { return -Marshal.GetLastWin32Error(); }
        int pid = pi.dwProcessId;
        CloseHandle(pi.hProcess);
        CloseHandle(pi.hThread);
        return pid;
    }
}
'@
    }
    $started = [SisNativeProcess]::Start($exe, $command, $WorkingDirectory)
    if ($started -lt 0) {
        throw "Could not start $exe (Win32 $([Math]::Abs($started)))."
    }
    return $started
}

function Register-StationTasks {
    param(
        [Parameter(Mandatory = $true)][string]$Root,
        [Parameter(Mandatory = $true)][string]$Account
    )
    $pythonw = Join-Path $Root '.venv\Scripts\pythonw.exe'
    if (-not (Test-Path -LiteralPath $pythonw)) {
        throw "pythonw.exe is missing at $pythonw. The console python.exe is not used for startup, because closing a window kills it."
    }
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable -MultipleInstances IgnoreNew
    $settings.ExecutionTimeLimit = 'PT0S'
    $settings.DisallowStartIfOnBatteries = $false
    $settings.StopIfGoingOnBatteries = $false
    $principal = New-ScheduledTaskPrincipal -UserId $Account -LogonType Interactive -RunLevel Limited
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $Account
    $station = New-ScheduledTaskAction -Execute $pythonw -Argument '-m sis' -WorkingDirectory $Root
    Register-ScheduledTask -TaskName 'ShipmentImageSystem' -Action $station -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
    $kiosk = New-ScheduledTaskAction -Execute $pythonw -Argument '-m sis.kiosk' -WorkingDirectory $Root
    Register-ScheduledTask -TaskName 'ShipmentImageSystemKiosk' -Action $kiosk -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
    Write-Host "Sign-in tasks run as $Account, only while that person is signed in, not elevated."
    Write-Host "Each task starts $pythonw (no console window)."
}

function Wait-StationHealth {
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [int]$Seconds = 120
    )
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2
            if ($response.StatusCode -eq 200 -and $response.Content -match '"ok"\s*:\s*true') {
                return $true
            }
        } catch { }
        Start-Sleep -Seconds 1
    }
    return $false
}
