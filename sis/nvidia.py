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
from pathlib import Path

from sis.procutil import no_window

CUDA12_MIN = (527, 41)
_MISSING = object()
_smi_cache: object = _MISSING
_driver_cache: dict[str, str] = {}
_gpu_cache: dict | None = None


def reset_gpu_cache() -> None:
    global _smi_cache, _gpu_cache
    _smi_cache = _MISSING
    _driver_cache.clear()
    _gpu_cache = None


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
    tool = smi if smi is not None else find_nvidia_smi()
    key = "" if tool is None else str(tool)
    if key in _driver_cache:
        return _driver_cache[key]
    version = _read_driver_uncached(tool)
    _driver_cache[key] = version
    return version


def _read_driver_uncached(tool: Path | None) -> str:
    if tool is None:
        return ""
    try:
        completed = subprocess.run(
            [str(tool), "--query-gpu=driver_version", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
            **no_window(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if completed.returncode != 0:
        return ""
    line = (completed.stdout or "").strip().splitlines()
    if not line:
        return ""
    return line[0].strip()


def gpu_status() -> dict:
    """Cached for the process. Safe to read from a polled request."""
    global _gpu_cache
    if _gpu_cache is not None:
        return _gpu_cache
    _gpu_cache = _gpu_status_uncached()
    return _gpu_cache


def _gpu_status_uncached() -> dict:
    smi = find_nvidia_smi()
    driver = read_driver_version(smi)
    ready = driver_supports_cuda12(driver)
    message = ""
    if smi is None and not driver:
        message = "nvidia-smi was not found. The NVIDIA driver is probably not installed."
    elif not ready:
        message = "Update the NVIDIA driver"
    return {
        "smi": "" if smi is None else str(smi),
        "driver": driver,
        "cuda12": ready,
        "minimum": "527.41",
        "message": message,
    }
