"""Find nvidia-smi even when it is not on PATH, and decide if CUDA 12 can run.

CUDA 12 needs a driver of 527.41 or newer. The Quadro P1000 on the packing PC
has 391.33 from 2018, which is too old. The tool itself is often at
C:\\Program Files\\NVIDIA Corporation\\NVSMI\\nvidia-smi.exe and not on PATH.

The result is cached for the life of the process. /api/state must not be the
thing that starts nvidia-smi: pythonw would flash a console on every poll.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from sis.procutil import no_window

CUDA12_MIN = (527, 41)
_MISSING = object()
_smi_cache: object = _MISSING
_driver_cache: dict[str, str] = {}
_driver_error: dict[str, str] = {}
_gpu_cache: dict | None = None
_block_reason: str | None = None
_windows_state: str | None = None


def reset_gpu_cache() -> None:
    global _smi_cache, _gpu_cache, _block_reason, _windows_state
    _smi_cache = _MISSING
    _driver_cache.clear()
    _driver_error.clear()
    _gpu_cache = None
    _block_reason = None
    _windows_state = None


def parse_driver_version(text: str) -> tuple[int, ...] | None:
    if not text:
        return None
    for token in text.replace(",", " ").split():
        parts = token.strip().split(".")
        if len(parts) >= 2 and all(part.isdigit() for part in parts[:2]):
            return tuple(int(part) for part in parts[:2])
    return None


def driver_supports_cuda12(version: str | None) -> bool:
    parsed = parse_driver_version(version or "")
    if parsed is None:
        return False
    return parsed >= CUDA12_MIN


def nvidia_smi_candidates() -> list[Path]:
    found: list[Path] = []
    which = shutil.which("nvidia-smi")
    if which:
        found.append(Path(which))
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    for path in (
        Path(system_root) / "System32" / "nvidia-smi.exe",
        Path(program_files) / "NVIDIA Corporation" / "NVSMI" / "nvidia-smi.exe",
    ):
        if path not in found:
            found.append(path)
    return found


def find_nvidia_smi() -> Path | None:
    global _smi_cache
    if _smi_cache is not _MISSING:
        return _smi_cache  # type: ignore[return-value]
    found = None
    for path in nvidia_smi_candidates():
        if path.is_file():
            found = path
            break
    _smi_cache = found
    return found


def read_driver_version(smi: Path | None = None) -> str:
    version, _error = read_driver_report(smi)
    return version


def read_driver_error(smi: Path | None = None) -> str:
    _version, error = read_driver_report(smi)
    return error


def read_driver_report(smi: Path | None = None) -> tuple[str, str]:
    tool = smi if smi is not None else find_nvidia_smi()
    key = "" if tool is None else str(tool)
    if key in _driver_cache:
        return _driver_cache[key], _driver_error.get(key, "")
    version, error = _read_driver_uncached(tool)
    _driver_cache[key] = version
    _driver_error[key] = error
    return version, error


def _read_driver_uncached(tool: Path | None) -> tuple[str, str]:
    if tool is None:
        return "", ""
    try:
        completed = subprocess.run(
            [str(tool), "--query-gpu=driver_version", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
            **no_window(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return "", str(exc)
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        return "", detail or f"nvidia-smi exited {completed.returncode}"
    line = (completed.stdout or "").strip().splitlines()
    if not line:
        return "", "nvidia-smi returned no driver version"
    return line[0].strip(), ""


def windows_nvidia_absent() -> bool:
    """True when Windows lists an NVIDIA display device that is phantom or not present.

    Cached. The PowerShell call is hidden, and it is not made from the state poll.
    """
    global _windows_state
    if _windows_state is not None:
        return _windows_state == "absent"
    _windows_state = "unknown"
    if sys.platform != "win32":
        return False
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    powershell = str(Path(system_root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")
    script = (
        "Get-PnpDevice -Class Display -ErrorAction SilentlyContinue | "
        "Where-Object { $_.FriendlyName -like '*NVIDIA*' } | "
        "ForEach-Object { Write-Output ($_.Status + '|' + [string]$_.Present + '|' + [string]$_.Problem) }"
    )
    try:
        completed = subprocess.run(
            [powershell, "-NoProfile", "-Command", script],
            capture_output=True,
            text=True,
            timeout=12,
            check=False,
            **no_window(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    saw = False
    for line in (completed.stdout or "").splitlines():
        parts = [part.strip() for part in line.split("|")]
        if len(parts) < 3:
            continue
        saw = True
        status, present, problem = parts[0], parts[1], parts[2]
        if present.lower() == "false" or "PHANTOM" in problem.upper() or status.lower() == "unknown":
            _windows_state = "absent"
            return True
    if not saw:
        _windows_state = "none"
    return False


def cuda_block_reason() -> str:
    """Why CUDA must not be selected. Empty when the driver is new enough to try."""
    global _block_reason
    if _block_reason is not None:
        return _block_reason
    smi = find_nvidia_smi()
    absent = windows_nvidia_absent()
    if smi is None:
        _block_reason = "NVIDIA GPU not detected" if absent else "no nvidia-smi"
        return _block_reason
    driver, error = read_driver_report(smi)
    if not driver:
        if absent:
            _block_reason = "NVIDIA GPU not detected"
        elif error:
            _block_reason = "nvidia-smi failed: " + error.splitlines()[0][:180]
        else:
            _block_reason = "no nvidia-smi"
        return _block_reason
    if not driver_supports_cuda12(driver):
        _block_reason = f"driver too old ({driver}; CUDA 12 needs 527.41)"
        return _block_reason
    _block_reason = ""
    return _block_reason


def gpu_status() -> dict:
    """Cached for the process. Safe to read from a polled request."""
    global _gpu_cache
    if _gpu_cache is not None:
        return _gpu_cache
    _gpu_cache = _gpu_status_uncached()
    return _gpu_cache


def _gpu_status_uncached() -> dict:
    smi = find_nvidia_smi()
    driver, error = read_driver_report(smi)
    ready = driver_supports_cuda12(driver) and not cuda_block_reason()
    reason = cuda_block_reason()
    message = ""
    if reason == "NVIDIA GPU not detected":
        message = "NVIDIA GPU not detected by Windows - power off fully, or reseat the card"
    elif reason.startswith("driver too old"):
        message = "Update the NVIDIA driver"
    elif reason.startswith("no nvidia-smi"):
        message = "nvidia-smi was not found. The NVIDIA driver is probably not installed."
    elif reason.startswith("nvidia-smi failed"):
        message = reason
    return {
        "smi": "" if smi is None else str(smi),
        "driver": driver,
        "smi_error": error,
        "cuda12": ready,
        "reason": reason,
        "minimum": "527.41",
        "message": message,
    }
