"""The station must answer even when the camera or a GPU provider fails."""

from pathlib import Path

import logging

from fastapi.testclient import TestClient

from sis.api import create_app
from sis.config import Settings
from sis.kiosk import wait_for_health
from sis.logsetup import configure_logging
from sis.pipeline import Pipeline
from sis import providers


def test_log_file_receives_startup_lines(tmp_path: Path):
    path = configure_logging(tmp_path, "app")
    logging.getLogger("sis").info("hello station")
    for handler in logging.getLogger().handlers:
        handler.flush()
    assert "hello station" in path.read_text(encoding="utf-8")


def test_health_wait_fails_when_nothing_listens():
    assert wait_for_health("http://127.0.0.1:9/api/health", timeout=0.6) is False


def test_webcam_failure_still_serves_health(tmp_path: Path, monkeypatch):
    def explode(*_args, **_kwargs):
        raise RuntimeError("DirectShow driver aborted")

    monkeypatch.setattr("sis.pipeline.open_source", explode)
    settings = Settings.for_test(tmp_path)
    settings.camera = "webcam"
    app = create_app(settings)
    with TestClient(app) as client:
        body = client.get("/api/health").json()
        state = client.get("/api/state").json()
    assert body["ok"] is True
    assert state["camera"] == "synthetic"
    assert "DirectShow" in (state["camera_error"] or "")


def test_pipeline_survives_a_raised_camera(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("sis.pipeline.open_source", lambda *_a, **_k: (_ for _ in ()).throw(OSError("no device")))
    settings = Settings.for_test(tmp_path)
    settings.camera = "webcam"
    pipe = Pipeline(settings)
    try:
        assert pipe.camera_kind == "synthetic"
        assert pipe.camera_error
    finally:
        pipe.stop()


def test_cuda_probe_failure_does_not_select_cuda(monkeypatch):
    providers.reset_provider_cache()
    monkeypatch.setattr(
        providers.ort,
        "get_available_providers",
        lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"],
    )
    monkeypatch.setattr(providers, "probe_provider", lambda *_a, **_k: False)
    labels = [label for _providers, label in providers._attempts(Path("models/embedder.onnx"))]
    assert "CUDA" not in labels
    assert "CPU" in labels


def test_installer_does_not_register_login_tasks():
    install = Path("install.ps1").read_text(encoding="utf-8")
    update = Path("update.ps1").read_text(encoding="utf-8")
    opener = Path("Open-Station.ps1").read_text(encoding="utf-8")
    assert "Register-StationTasks" not in install
    assert "Register-StationTasks" not in update
    assert "Unregister-StationTasks" in install
    assert "Unregister-StationTasks" in update
    assert "Start-DetachedProcess" not in install
    assert "sis.kiosk" not in opener
    assert "Start-Process" in opener and "-Wait" in opener
    assert "browser-profile" in opener
