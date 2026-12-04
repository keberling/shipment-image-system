"""Start an update without being killed when the station service stops."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from sis.procutil import no_window, updater_console


def launch_update(root: Path) -> str:
    """Return the log path. The updater is a separate process.

    Stopping the station kills its own process. On Linux the updater is a
    transient systemd unit or a detached shell. On Windows it is a separate
    PowerShell process, not a scheduled task, so it keeps running after
    pythonw is stopped.
    """
    log_dir = root / "backups"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "update.log"
    if sys.platform == "win32":
        script = root / "update.ps1"
        if not script.is_file():
            raise RuntimeError("update.ps1 is not in the install folder, so the update cannot start.")
        _launch_windows(script, log_path)
        return str(log_path)
    script = root / "update.sh"
    if not script.is_file():
        raise RuntimeError("update.sh is not in the install folder, so the update cannot start.")
    _launch_linux(root, script, log_path)
    return str(log_path)


def _launch_linux(root: Path, script: Path, log_path: Path) -> None:
    log = open(log_path, "ab")
    try:
        completed = subprocess.run(
            [
                "systemd-run",
                "--collect",
                "--unit=sis-update",
                f"--working-directory={root}",
                "/bin/bash",
                str(script),
            ],
            check=False,
            stdout=log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            **no_window(),
        )
    except FileNotFoundError:
        completed = None
    if completed is not None and completed.returncode == 0:
        log.close()
        return
    # No systemd (a developer machine, or a container). Detach anyway.
    subprocess.Popen(
        ["/bin/bash", str(script)],
        cwd=str(root),
        start_new_session=True,
        stdout=log,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        **no_window(),
    )


def _launch_windows(script: Path, log_path: Path) -> None:
    # Not a scheduled task, and not attached to this process. update.ps1
    # stops pythonw; this PowerShell has its own process group, so it keeps going.
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    powershell = str(Path(system_root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("ab") as handle:
        handle.write(b"Starting the updater in its own window.\n")
    # One visible updater window. stdout stays on that console so the operator
    # can read it. The script also appends the same story to install.log.
    subprocess.Popen(
        [
            powershell,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
        ],
        cwd=str(script.parent),
        close_fds=False,
        **updater_console(),
    )
