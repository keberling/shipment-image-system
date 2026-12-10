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


def test_logging_setup_writes_each_line_once(tmp_path: Path):
    import logging.config

    from sis.logsetup import uvicorn_log_config

    path = configure_logging(tmp_path, "app")
    configure_logging(tmp_path, "app")
    logging.config.dictConfig(uvicorn_log_config(path))
    configure_logging(tmp_path, "app")
    logging.getLogger("sis").info("once-only-marker")
    logging.getLogger("uvicorn.error").info("once-only-marker")
    for handler in logging.getLogger().handlers:
        handler.flush()
    text = path.read_text(encoding="utf-8")
    assert text.count("once-only-marker") == 2


def test_loaded_background_model_is_not_described_as_missing(tmp_path: Path, monkeypatch):
    import numpy as np

    from sis.segment import Segmenter

    model = tmp_path / "u2netp.onnx"
    model.write_bytes(b"not-a-real-model")

    class _Input:
        name = "input"

    class _Session:
        def get_inputs(self):
            return [_Input()]

        def run(self, *_args, **_kwargs):
            return [np.zeros((1, 1, 8, 8), np.float32)]

    monkeypatch.setattr("sis.segment.ort", object())
    monkeypatch.setattr("sis.segment.open_session", lambda *_a, **_k: (_Session(), "CUDA", ""))
    segmenter = Segmenter(model, threads=1)
    assert segmenter.enabled is True
    assert segmenter.model_name == "U2-Netp"
    assert "not downloaded" not in segmenter.note
    assert "CUDA" in segmenter.note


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
