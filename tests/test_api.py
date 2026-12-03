"""The local API starts a box and shuts it again without a webcam."""

from pathlib import Path

from fastapi.testclient import TestClient

from sis.api import create_app
from sis.config import Settings


def test_health_box_roundtrip_and_page(tmp_path: Path):
    app = create_app(Settings.for_test(tmp_path))
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["ok"] is True
        assert health.json()["version"]
        assert health.json()["camera"] == "synthetic"
        cameras = client.get("/api/cameras")
        assert cameras.status_code == 200
        assert isinstance(cameras.json()["cameras"], list)
        assert cameras.json()["backend"] == "v4l2"

        page = client.get("/")
        assert page.status_code == 200
        assert "Shipment Image System" in page.text

        opened = client.post("/api/box/start")
        assert opened.status_code == 200, opened.text
        assert opened.json()["status"] == "open"

        state = client.get("/api/state").json()
        assert state["box"]["status"] == "open"
        assert state["watching"] is True
        assert state["demo"] is True

        refused = client.post("/api/box/start")
        assert refused.status_code == 400

        closed = client.post("/api/box/close")
        assert closed.status_code == 200
        assert closed.json()["status"] == "closed"

        missing = client.post("/api/products", json={"name": "  "})
        assert missing.status_code == 400
        chosen = client.post("/api/camera", json={"kind": "synthetic", "index": 0})
        assert chosen.status_code == 200
        saved = client.get("/api/state").json()
        assert saved["camera"] == "synthetic"
        assert saved["version"]
