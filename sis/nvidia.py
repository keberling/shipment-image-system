"""Find nvidia-smi even when it is not on PATH, and decide if CUDA 12 can run.

CUDA 12 needs a driver of 527.41 or newer. The Quadro P1000 on the packing PC
has 391.33 from 2018, which is too old. The tool itself is often at
C:\\Program Files\\NVIDIA Corporation\\NVSMI\\nvidia-smi.exe and not on PATH.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

CUDA12_MIN = (527, 41)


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
    for path in nvidia_smi_candidates():
        if path.is_file():
            return path
    return None


def read_driver_version(smi: Path | None = None) -> str:
    tool = smi if smi is not None else find_nvidia_smi()
    if tool is not None:
        try:
            completed = subprocess.run(
                [str(tool), "--query-gpu=driver_version", "--format=csv,noheader"],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            completed = None
        if completed is not None and completed.returncode == 0:
            line = (completed.stdout or "").strip().splitlines()
            if line:
                return line[0].strip()
    return ""


def gpu_status() -> dict:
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
