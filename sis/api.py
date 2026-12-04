"""Local HTTP API and the kiosk page."""

from __future__ import annotations

import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from sis import __version__
from sis.camera import backend_name, capture_backend, list_cameras
from sis.config import ROOT, Settings
from sis.pipeline import Pipeline
from sis.system import launch_update
from sis.updates import check_update

STATIC = ROOT / "static"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.pipeline.start_loop()
        yield
        app.state.pipeline.stop()

    app = FastAPI(title="Shipment Image System", lifespan=lifespan)
    app.state.pipeline = Pipeline(settings)
    app.state.settings = settings

    if STATIC.exists():
        app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.get("/api/health")
    def health() -> dict:
        pipe: Pipeline = app.state.pipeline
        return {
            "ok": True,
            "version": __version__,
            "backend": pipe.embedder.backend,
            "model": pipe.embedder.model_name,
            "model_ready": bool(pipe.embedder.neural_ready),
            "provider": pipe.embedder.provider,
            "runtime": getattr(pipe.embedder, "runtime_label", pipe.embedder.provider),
            "camera": pipe.camera_kind,
        }

    @app.get("/api/state")
    def state() -> dict:
        return app.state.pipeline.public_state()

    @app.get("/api/stream")
    def stream() -> StreamingResponse:
        return StreamingResponse(
            _mjpeg(app.state.pipeline),
            media_type="multipart/x-mixed-replace; boundary=frame",
        )

    @app.post("/api/box/start")
    def box_start() -> dict:
        return _call(lambda: _box_payload(app.state.pipeline.open_box(reset_scene=True)))

    @app.post("/api/box/resume")
    def box_resume() -> dict:
        return _call(lambda: _box_payload(app.state.pipeline.resume_watching()))

    @app.post("/api/box/close")
    def box_close() -> dict:
        return _call(lambda: _box_payload(app.state.pipeline.close_box()))

    @app.post("/api/box/rebaseline")
    def box_rebaseline() -> dict:
        return _call(app.state.pipeline.rebaseline) or {"ok": True}

    @app.get("/api/accuracy")
    def accuracy() -> dict:
        return _call(app.state.pipeline.accuracy_report)

    @app.post("/api/inventory/{instance_id}/remove")
    def inventory_remove(instance_id: int) -> dict:
        return _call(lambda: app.state.pipeline.inventory_remove(instance_id)) or {"ok": True}

    @app.post("/api/inventory/{instance_id}/delete")
    def inventory_delete(instance_id: int) -> dict:
        return _call(lambda: app.state.pipeline.inventory_delete(instance_id)) or {"ok": True}

    @app.post("/api/inventory/{instance_id}/reassign")
    async def inventory_reassign(instance_id: int, request: Request) -> dict:
        body = await request.json()
        return _call(lambda: app.state.pipeline.inventory_reassign(instance_id, int(body.get("product_id", 0)))) or {"ok": True}

    @app.get("/api/instances/{instance_id}/crop")
    def instance_crop(instance_id: int) -> FileResponse:
        pipe: Pipeline = app.state.pipeline
        box = pipe.db.get_open_box()
        rows = pipe.db.list_instances(int(box["id"])) if box else []
        match = next((row for row in rows if int(row["id"]) == instance_id), None)
        if match is None or not match.get("crop_path"):
            raise HTTPException(status_code=404, detail="No picture for that item.")
        return FileResponse(match["crop_path"])

    @app.get("/api/boxes/{box_id}/packing.csv")
    def packing_csv(box_id: int) -> PlainTextResponse:
        pipe: Pipeline = app.state.pipeline
        lines = ["time,event,instance,product,score,verified"]
        for row in pipe.db.list_events(box_id):
            name = str(row["display_name"]).replace('"', "'")
            score = "" if row["score"] is None else f"{float(row['score']):.3f}"
            lines.append(
                f"{row['created_at']},{row['event_type']},{row['instance_id'] or ''},{name},{score},{row['verified']}"
            )
        return PlainTextResponse("\n".join(lines) + "\n", media_type="text/csv")

    @app.post("/api/roi")
    async def set_roi(request: Request) -> dict:
        body = await request.json()
        return _call(lambda: app.state.pipeline.set_roi(body))

    @app.get("/api/cameras")
    def cameras() -> dict:
        pipe: Pipeline = app.state.pipeline
        active = pipe.camera_index if pipe.camera_kind == "webcam" else None
        found = list_cameras(active_index=active, active_ok=pipe.camera_kind == "webcam" and pipe.camera_ok)
        return {
            "backend": backend_name(capture_backend()),
            "current_index": active,
            "cameras": found,
            "hint": ""
            if found
            else "No webcam was found. Plug it into a USB port, wait a few seconds, and press Refresh.",
        }

    @app.post("/api/camera")
    async def set_camera(request: Request) -> dict:
        body = await request.json()
        kind = str(body.get("kind", "auto"))
        path = body.get("path")
        index = int(body.get("index", 0))
        resolution = body.get("resolution")
        if resolution:
            app.state.pipeline.camera_resolution = str(resolution)
        return _call(lambda: {"kind": app.state.pipeline.set_camera(kind, path, index)})

    @app.post("/api/preview")
    async def preview_settings(request: Request) -> dict:
        body = await request.json()
        width = body.get("width")
        quality = body.get("quality")
        return _call(
            lambda: app.state.pipeline.set_preview(
                None if width is None else int(width),
                None if quality is None else int(quality),
            )
        )

    @app.get("/api/inspect")
    def inspect() -> Response:
        payload = _call(app.state.pipeline.inspect_jpeg)
        return Response(content=payload, media_type="image/jpeg")

    @app.post("/api/camera/controls")
    async def camera_controls(request: Request) -> dict:
        body = await request.json()
        return _call(lambda: app.state.pipeline.set_camera_controls(body))

    @app.post("/api/camera/resolution")
    async def camera_resolution(request: Request) -> dict:
        body = await request.json()
        choice = _call(lambda: app.state.pipeline.set_resolution(str(body.get("resolution", "auto"))))
        return {"resolution": choice}

    @app.post("/api/training/style")
    async def training_style(request: Request) -> dict:
        body = await request.json()
        choice = _call(lambda: app.state.pipeline.set_training_style(str(body.get("style", "place"))))
        return {"style": choice}

    @app.post("/api/training/probe")
    def training_probe() -> dict:
        return _call(app.state.pipeline.probe_recognition)

    @app.post("/api/settings/embed-profile")
    async def embed_profile(request: Request) -> dict:
        body = await request.json()
        choice = _call(lambda: app.state.pipeline.set_embed_profile(str(body.get("profile", "auto"))))
        return {"profile": choice}

    @app.get("/api/models")
    def models() -> dict:
        return _call(app.state.pipeline.model_catalog)

    @app.post("/api/models/select")
    async def select_model(request: Request) -> dict:
        body = await request.json()
        return _call(lambda: app.state.pipeline.select_model(str(body.get("id", ""))))

    @app.post("/api/models/probe")
    def probe_model() -> dict:
        return _call(app.state.pipeline.probe_model)

    @app.post("/api/products/label")
    async def teach_label(request: Request) -> dict:
        body = await request.json()
        result = _call(
            lambda: app.state.pipeline.teach_label(str(body.get("name", "")), str(body.get("description", "")))
        )
        return {"product": _product(result["product"]), "text_prior": result["text_prior"]}

    @app.get("/api/diagnostics")
    def diagnostics() -> dict:
        pipe: Pipeline = app.state.pipeline
        return {
            "providers": pipe.provider_report(),
            "latency": pipe.last_latency,
            "separability": pipe.matcher.report,
            "items": [
                {**entry, "url": f"/api/diagnostics/{entry['file']}"}
                for entry in reversed(pipe.diagnostics[-24:])
            ],
        }

    @app.get("/api/diagnostics/{name}")
    def diagnostic_file(name: str) -> FileResponse:
        if "/" in name or ".." in name or not name.endswith(".jpg"):
            raise HTTPException(status_code=404, detail="Not found")
        path = app.state.settings.data_dir / "diagnostics" / name
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(path)

    @app.get("/api/system/update-check")
    def update_check() -> dict:
        pipe: Pipeline = app.state.pipeline
        source = pipe.db.get_setting("update_source")
        return check_update(source)

    @app.post("/api/system/update-source")
    async def update_source(request: Request) -> dict:
        body = await request.json()
        saved = _call(lambda: app.state.pipeline.set_update_source(body))
        return {"source": saved}

    @app.post("/api/setup/done")
    def setup_done() -> dict:
        app.state.pipeline.finish_setup()
        return {"ok": True}

    @app.post("/api/system/update")
    def system_update() -> dict:
        root = app.state.settings.root
        try:
            log_path = launch_update(root)
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "started": True,
            "log": log_path,
            "message": "Update started. This page will disconnect and come back. Do not unplug the computer.",
        }

    @app.get("/api/products")
    def products() -> dict:
        return {"products": app.state.pipeline.public_state()["products"]}

    @app.post("/api/products")
    async def create_product(request: Request) -> dict:
        body = await request.json()
        product = _call(lambda: app.state.pipeline.start_training(str(body.get("name", ""))))
        return {"product": _product(product)}

    @app.post("/api/products/{product_id}/capture")
    def capture(product_id: int) -> dict:
        pipe: Pipeline = app.state.pipeline
        if not pipe.training or int(pipe.training["id"]) != product_id:
            raise HTTPException(status_code=400, detail="That product is not the one being trained.")
        return _call(lambda: {"product": _product(pipe.capture_manual())})

    @app.post("/api/products/{product_id}/auto")
    async def auto(product_id: int, request: Request) -> dict:
        body = await request.json()
        pipe: Pipeline = app.state.pipeline
        if not pipe.training or int(pipe.training["id"]) != product_id:
            raise HTTPException(status_code=400, detail="That product is not the one being trained.")
        return _call(lambda: pipe.set_auto_capture(bool(body.get("enabled", True)))) or {"ok": True}

    @app.post("/api/products/{product_id}/finish")
    def finish(product_id: int) -> dict:
        pipe: Pipeline = app.state.pipeline
        if not pipe.training or int(pipe.training["id"]) != product_id:
            raise HTTPException(status_code=400, detail="That product is not the one being trained.")
        return _call(lambda: {"product": _product(pipe.finish_training())})

    @app.post("/api/products/{product_id}/retrain")
    def retrain(product_id: int) -> dict:
        return _call(lambda: {"product": _product(app.state.pipeline.retrain(product_id))})

    @app.post("/api/training/cancel")
    def cancel_training() -> dict:
        app.state.pipeline.cancel_training()
        return {"ok": True}

    @app.delete("/api/products/{product_id}")
    def delete_product(product_id: int) -> dict:
        return _call(lambda: app.state.pipeline.delete_product(product_id)) or {"ok": True}

    @app.get("/api/products/{product_id}/shots")
    def shots(product_id: int) -> dict:
        files = app.state.pipeline.shot_files(product_id)
        return {"shots": [f"/api/shots/{product_id}/{path.name}" for path in files]}

    @app.post("/api/items/{item_id}/confirm")
    def confirm(item_id: int) -> dict:
        return _call(lambda: {"item": app.state.pipeline.confirm_item(item_id)})

    @app.post("/api/items/{item_id}/dismiss")
    def dismiss(item_id: int) -> dict:
        return _call(lambda: {"item": app.state.pipeline.dismiss_item(item_id)})

    @app.post("/api/items/{item_id}/correct")
    async def correct(item_id: int, request: Request) -> dict:
        body = await request.json()
        product_id = int(body.get("product_id", 0))
        add_training = bool(body.get("add_training", True))
        return _call(lambda: {"item": app.state.pipeline.correct_item(item_id, product_id, add_training)})

    @app.post("/api/items/{item_id}/train")
    async def train_item(item_id: int, request: Request) -> dict:
        body = await request.json()
        product = _call(lambda: app.state.pipeline.train_from_item(item_id, str(body.get("name", ""))))
        return {"product": _product(product)}

    @app.post("/api/demo/samples")
    def demo_samples() -> dict:
        return _call(lambda: {"added": app.state.pipeline.load_samples()})

    @app.post("/api/demo/play")
    def demo_play() -> dict:
        return _call(app.state.pipeline.play_demo) or {"ok": True}

    @app.post("/api/demo/place")
    async def demo_place(request: Request) -> dict:
        body = await request.json()
        return _call(lambda: app.state.pipeline.place_demo(str(body.get("name", "")))) or {"ok": True}

    @app.post("/api/demo/hand")
    def demo_hand() -> dict:
        return _call(app.state.pipeline.wave_hand) or {"ok": True}

    @app.post("/api/demo/pose")
    def demo_pose() -> dict:
        return _call(app.state.pipeline.show_training_pose) or {"ok": True}

    @app.get("/api/crops/{item_id}")
    def crop(item_id: int) -> FileResponse:
        item = app.state.pipeline.db.get_item(item_id)
        if item is None or not item.get("crop_path"):
            raise HTTPException(status_code=404, detail="No photo for that line.")
        path = _under_data(Path(item["crop_path"]), app.state.settings.data_dir)
        if path is None:
            raise HTTPException(status_code=404, detail="Photo missing.")
        return FileResponse(path, media_type="image/jpeg")

    @app.get("/api/snapshots/{box_id}")
    def snapshot(box_id: int) -> FileResponse:
        box = app.state.pipeline.db.get_box(box_id)
        if box is None or not box.get("snapshot_path"):
            raise HTTPException(status_code=404, detail="No snapshot.")
        path = _under_data(Path(box["snapshot_path"]), app.state.settings.data_dir)
        if path is None:
            raise HTTPException(status_code=404, detail="Snapshot missing.")
        return FileResponse(path, media_type="image/jpeg")

    @app.get("/api/shots/{product_id}/{name}")
    def shot(product_id: int, name: str) -> FileResponse:
        if "/" in name or ".." in name:
            raise HTTPException(status_code=404, detail="Not found.")
        path = _under_data(
            app.state.settings.data_dir / "shots" / str(product_id) / name,
            app.state.settings.data_dir,
        )
        if path is None:
            raise HTTPException(status_code=404, detail="Shot missing.")
        return FileResponse(path, media_type="image/jpeg")

    @app.get("/api/boxes/{box_id}")
    def box_detail(box_id: int) -> dict:
        box = app.state.pipeline.db.get_box(box_id)
        if box is None:
            raise HTTPException(status_code=404, detail="No such box.")
        items = app.state.pipeline.db.list_items(box_id)
        return {
            "box": {
                "id": int(box["id"]),
                "status": box["status"],
                "started_at": box["started_at"],
                "closed_at": box["closed_at"],
                "item_count": int(box["item_count"]),
                "snapshot": f"/api/snapshots/{box_id}" if box.get("snapshot_path") else None,
            },
            "items": [
                {
                    "id": int(item["id"]),
                    "display_name": item["display_name"],
                    "status": item["status"],
                    "score": item["score"],
                    "created_at": item["created_at"],
                }
                for item in items
            ],
        }

    return app


def _mjpeg(pipe: Pipeline):
    last = -1
    while True:
        payload, seq = pipe.preview_packet()
        if payload and seq != last:
            header = (
                b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                + str(len(payload)).encode()
                + b"\r\n\r\n"
            )
            yield header + payload + b"\r\n"
            last = seq
            pipe.note_preview_served()
        else:
            time.sleep(0.02)


def _call(fn):
    try:
        return fn()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _product(product: dict) -> dict:
    return {
        "id": int(product["id"]),
        "name": product["name"],
        "shots": int(product["shot_count"]),
        "status": product["status"],
    }


def _box_payload(box: dict) -> dict:
    return {
        "id": int(box["id"]),
        "status": box["status"],
        "started_at": box["started_at"],
        "closed_at": box.get("closed_at"),
        "item_count": int(box.get("item_count") or 0),
    }


def _under_data(path: Path, root: Path) -> Path | None:
    try:
        resolved = path.resolve()
        base = root.resolve()
    except OSError:
        return None
    if resolved.is_file() and resolved.is_relative_to(base):
        return resolved
    return None
