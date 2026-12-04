"""A state poll must not start a program. That was the flashing console in 0.4.2."""

from __future__ import annotations

import inspect
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from sis.api import create_app
from sis.config import Settings
from sis.nvidia import gpu_status, reset_gpu_cache
from sis.pipeline import Pipeline
from sis.procutil import CREATE_NO_WINDOW, CREATE_NEW_CONSOLE, SW_HIDE, updater_console

ROOT = Path(__file__).resolve().parents[1]


def test_api_state_does_not_spawn_a_subprocess(tmp_path: Path, monkeypatch):
    spawned: list[str] = []

    def refuse(*_args, **_kwargs):
        spawned.append("spawn")
        raise AssertionError("the state poll started a subprocess")

    app = create_app(Settings.for_test(tmp_path))
    with TestClient(app) as client:
        monkeypatch.setattr(subprocess, "run", refuse)
        monkeypatch.setattr(subprocess, "Popen", refuse)
        first = client.get("/api/state")
        second = client.get("/api/state")
    assert first.status_code == 200
    assert second.status_code == 200
    assert "gpu" in first.json()["providers"]
    assert spawned == []
    assert "list_cameras" not in inspect.getsource(Pipeline.public_state)
    assert "gpu_status" not in inspect.getsource(Pipeline.public_state)
    assert "subprocess" not in inspect.getsource(Pipeline.provider_report)


def test_driver_lookup_runs_once_and_hides_the_window(tmp_path: Path, monkeypatch):
    reset_gpu_cache()
    tool = tmp_path / "nvidia-smi.exe"
    tool.write_bytes(b"")
    calls: list[dict] = []

    def fake_run(_args, **kwargs):
        calls.append(kwargs)

        class Done:
            returncode = 0
            stdout = "391.33\n"
            stderr = ""

        return Done()

    monkeypatch.setattr("sis.nvidia.subprocess.run", fake_run)
    monkeypatch.setattr("sis.nvidia.find_nvidia_smi", lambda: tool)
    first = gpu_status()
    second = gpu_status()
    assert first["driver"] == "391.33"
    assert first["cuda12"] is False
    assert first["message"] == "Update the NVIDIA driver"
    assert second == first
    assert len(calls) == 1
    reset_gpu_cache()


def test_every_subprocess_hides_its_console():
    offenders = []
    for path in (ROOT / "sis").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "subprocess.run(" in text or "subprocess.Popen(" in text:
            if "no_window(" not in text:
                offenders.append(path.name)
    assert offenders == []
    assert CREATE_NO_WINDOW == 0x08000000
    assert SW_HIDE == 0
    assert CREATE_NEW_CONSOLE == 0x00000010
    hidden = updater_console()
    if hidden:
        assert hidden["creationflags"] & CREATE_NO_WINDOW == 0
        assert hidden["creationflags"] & CREATE_NEW_CONSOLE
    assert "updater_console" in (ROOT / "sis" / "system.py").read_text(encoding="utf-8")
