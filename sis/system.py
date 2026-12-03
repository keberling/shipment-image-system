"""Start an update without being killed when the station service stops."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def launch_update(root: Path) -> str:
    """Return the log path. The updater is a separate process.

    Stopping the station service kills processes in its group. On Linux the
    updater is a transient systemd unit. On Windows it is a one-shot
    scheduled task, so it keeps running after the station task is stopped.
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
    )


def _launch_windows(script: Path, log_path: Path) -> None:
    command = (
        "powershell.exe -NoProfile -ExecutionPolicy Bypass "
        f"-File \"{script}\" *>> \"{log_path}\""
    )
    # /Run starts it now. The task is not a child of the station, so it
    # survives when update.ps1 stops the station task.
    create = subprocess.run(
        [
            "schtasks",
            "/Create",
            "/F",
            "/TN",
            "ShipmentImageSystemUpdateOnce",
            "/TR",
            command,
            "/SC",
            "ONCE",
            "/ST",
            "00:00",
            "/RL",
            "LIMITED",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if create.returncode != 0:
        detail = (create.stderr or create.stdout or "").strip()
        raise RuntimeError(
            "Could not schedule the update. "
            + (detail or "schtasks failed.")
            + " You can still update by opening PowerShell and running update.ps1."
        )
    run = subprocess.run(
        ["schtasks", "/Run", "/TN", "ShipmentImageSystemUpdateOnce"],
        capture_output=True,
        text=True,
        check=False,
    )
    if run.returncode != 0:
        detail = (run.stderr or run.stdout or "").strip()
        raise RuntimeError(detail or "The update task could not be started.")
