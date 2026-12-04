"""Ties the camera, the change detector, the embedder, and the database together.

The camera loop only embeds a crop after the picture has moved and settled.
Everything else — training shots, corrections, the demo feed — goes through
the same embedder and matcher.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from datetime import datetime, timezone
from collections import deque
from pathlib import Path

import cv2
import numpy as np

from sis.camera import FrameSource, SyntheticSource, WebcamSource, encode_preview, open_source
from sis import __version__
from sis.config import Settings
from sis.db import Database
from sis.detect import ChangeDetector, DetectConfig, SettleWatcher, foreground_bbox, signature
from sis.embed import Embedder, as_bgr, l2
from sis.hands import HandFinder, covers_item, skin_fraction
from sis.handrefine import maybe_refine_hand
from sis.matmask import mask_background, reference_color
from sis.nvidia import gpu_status
from sis.inventory import Inventory, Sighting, Track
from sis.match import Matcher
from sis.preprocess import augment_views, mask_regions, query_views, tight_product
from sis.segment import Segmenter
from sis.updates import default_source, normalize_source, write_source_file
from sis.scene import StableScene, suppress_background
from sis.verify import sharp_enough, verify_gallery
from sis.sprites import (
    DEFAULT_ROI,
    SAMPLE_PRODUCTS,
    compose,
    fit_sprite,
    iter_training_views,
    observed_crop,
    paste,
    render_product,
    render_station,
    render_unknown,
    side_prompt,
    transition,
)


class Pipeline:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        self.db = Database(settings.data_dir / "sis.sqlite")
        boot_note = ""
        try:
            self.embedder = Embedder(
                settings.model_path,
                settings.classic_weight,
                settings.ort_threads,
                accurate_path=settings.accurate_path,
                dinov3_path=settings.dinov3_path,
            )
        except Exception as exc:
            self.embedder = Embedder(None, 1.0, settings.ort_threads)
            boot_note = "Recognition file did not load (" + str(exc) + "). Using the color descriptor."
        saved_profile = self.db.get_setting("embed_profile") or "auto"
        try:
            self.embedder.use_profile(str(saved_profile))
        except Exception as exc:
            self.embedder.use_profile("fast")
            boot_note = boot_note or ("Recognition profile did not load (" + str(exc) + ").")
        saved_backend = self.db.get_setting("embed_backend")
        if isinstance(saved_backend, str) and saved_backend not in ("", "dinov2-small", "mobilenet", "classic", "auto"):
            try:
                from sis.backends import get_spec

                spec = get_spec(saved_backend)
                weight = settings.root / "models" / spec.filename
                if spec.kind == "embed" and weight.is_file():
                    self.embedder.activate(spec, weight)
            except Exception as exc:
                boot_note = boot_note or ("The selected model did not load (" + str(exc) + ").")
        if boot_note:
            self.embedder.note = boot_note
        try:
            self.hands = HandFinder(settings.palm_path, settings.ort_threads)
        except Exception as exc:
            self.hands = HandFinder(Path("models") / "missing-palm.onnx", settings.ort_threads)
            self.hands.note = "Hand detector did not load (" + str(exc) + ")."
        try:
            self.segmenter = Segmenter(settings.segment_path, settings.ort_threads)
        except Exception:
            self.segmenter = Segmenter(Path("models") / "missing-segment.onnx", settings.ort_threads)
        self.matcher = Matcher(
            unknown=settings.unknown_threshold,
            unknown_raw=settings.unknown_threshold_raw,
            low_score=settings.low_score,
            low_margin=settings.low_margin,
        )
        self.detect_cfg = DetectConfig(settle_frames=settings.settle_frames)
        self.detector = ChangeDetector(self.detect_cfg)
        self.scene = StableScene(self.detect_cfg)
        self.mat_reference: np.ndarray | None = None
        self.inventory = Inventory()
        self._inventory_box: int | None = None
        self._inventory_lock = threading.RLock()
        self.watcher = SettleWatcher(self.detect_cfg)

        self._vision_lock = threading.Lock()
        self._embed_lock = threading.Lock()
        self._match_lock = threading.Lock()
        self.stages = {
            "hands_ms": 0.0,
            "scene_ms": 0.0,
            "segment_ms": 0.0,
            "embed_ms": 0.0,
            "match_ms": 0.0,
            "verify_ms": 0.0,
            "frame_ms": 0.0,
            "loop_ms": 0.0,
        }
        self.last_score: float | None = None
        saved_quality = self.db.get_setting("preview_quality")
        self.preview_quality = 88
        if isinstance(saved_quality, (int, float)):
            self.preview_quality = max(70, min(95, int(saved_quality)))
        self.preview_client_width: int | None = None
        self.preview_encoded_width = 0
        self._preview_lock = threading.Lock()
        self._preview_pending: np.ndarray | None = None
        self._preview_seq = 0
        self._encoded_seq = 0
        self._preview_inflight = False
        self._preview_running = False
        self._preview_thread: threading.Thread | None = None
        self._running = False
        self._thread: threading.Thread | None = None

        self.roi = self.db.get_setting("roi", DEFAULT_ROI)
        self.latest_frame: np.ndarray | None = None
        self.preview_jpeg = b""
        self.fps = 0.0
        self.phase = "idle"
        self.watching = False
        self.box_id: int | None = None
        self.mode = "packing"
        self.training: dict | None = None
        self.training_baseline: np.ndarray | None = None
        self.camera_ok = True
        self.camera_error: str | None = None
        self.message = "Station ready."
        self.message_level = "info"
        self.message_until = time.time() + 4
        self.last_latency = {"detect_ms": 0.0, "embed_ms": 0.0, "match_ms": 0.0, "total_ms": 0.0}
        self._recog_ms: deque[float] = deque(maxlen=40)
        self.last_hit: dict | None = None
        self.last_hit_until = 0.0
        self.last_status = ""
        self.item_vectors: dict[int, np.ndarray] = {}
        self._last_vector: dict[int, np.ndarray] = {}
        self._demo_sprites: list[np.ndarray] = []
        self._last_scene: np.ndarray | None = None
        self.training_style = str(self.db.get_setting("training_style") or "place")
        saved_camera = self.db.get_setting("camera")
        saved_resolution = "auto"
        if isinstance(saved_camera, dict) and saved_camera.get("resolution"):
            saved_resolution = str(saved_camera["resolution"])
        self.camera_resolution = saved_resolution
        self.hands_in_frame = False
        self.diagnostics: list[dict] = []
        self._maybe_reembed()
        skipped = 0 if self.matcher.vector_count else self._load_matcher()
        self._calibrate()
        self._write_update_source(self.db.get_setting("update_source") or default_source())
        kind, index = self._resolve_camera()
        try:
            self.source: FrameSource = open_source(
                kind, settings.camera_path, index, resolution=self.camera_resolution
            )
        except Exception as exc:
            self.camera_error = str(exc)
            self.source = SyntheticSource()
            self._note(
                "The camera did not open. The station is up. Use Cameras, or the demo pictures. "
                + str(exc),
                "warn",
            )
        if self.embedder.note and not self.camera_error:
            self._note(self.embedder.note, "warn")
        self.camera_kind = self.source.kind
        self.camera_index = index if self.source.kind == "webcam" else None
        first = self.source.read()
        if first is not None:
            self.latest_frame = first
            self._last_scene = first.copy()
            self._publish_preview(first)
        open_box = self.db.get_open_box()
        if open_box is not None:
            # A box was left open. Don't guess which pixels are already logged.
            self.box_id = int(open_box["id"])
            self.watching = False
            self._note(
                f"Box {open_box['id']} was still open. Press “Resume watching” once the carton is how you left it.",
                "warn",
            )
        if skipped:
            self._note(
                "Some saved photos don't match this model and were skipped. Retrain those products.",
                "warn",
            )
        # Read once at startup. public_state only returns this dict.
        self.gpu = gpu_status()
        self._apply_saved_controls()

    # ----- lifecycle -------------------------------------------------------

    def start_loop(self) -> None:
        if self._running:
            return
        self._running = True
        self._preview_running = True
        self._preview_thread = threading.Thread(target=self._preview_loop, name="sis-preview", daemon=True)
        self._preview_thread.start()
        self._thread = threading.Thread(target=self._loop, name="sis-vision", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        self._preview_running = False
        preview = self._preview_thread
        if preview is not None and preview is not threading.current_thread():
            preview.join(timeout=1)
        self._preview_thread = None
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2)
        self._thread = None
        self.source.close()
        self.db.close()

    def _loop(self) -> None:
        frames = 0
        window = time.perf_counter()
        while self._running:
            started = time.perf_counter()
            frame = self.source.read()
            if frame is None:
                self.camera_ok = False
                time.sleep(0.05)
                continue
            self.camera_ok = True
            self.process_frame(frame)
            frames += 1
            now = time.perf_counter()
            if now - window >= 0.5:
                self.fps = frames / (now - window)
                frames = 0
                window = now
            remaining = (1.0 / max(self.settings.loop_fps, 1.0)) - (time.perf_counter() - started)
            if remaining > 0:
                time.sleep(remaining)

    def process_frame(self, frame: np.ndarray) -> None:
        started = time.perf_counter()
        frame = as_bgr(frame)
        with self._vision_lock:
            self.latest_frame = frame
            mode = self.mode
            watching = self.watching
            box_id = self.box_id
        self._publish_preview(frame)
        if mode == "packing" and watching and box_id is not None:
            self._pack(frame, box_id)
        elif mode == "training" and self.training and self.training.get("auto"):
            self._train_auto(frame)
        elapsed = (time.perf_counter() - started) * 1000.0
        current = dict(self.stages)
        current["loop_ms"] = round(elapsed, 2)
        self.stages = current

    # ----- packing ---------------------------------------------------------

    def open_box(self, frame: np.ndarray | None = None, reset_scene: bool = False) -> dict:
        if self.db.get_open_box() is not None:
            raise ValueError("Close the open box first.")
        if reset_scene and isinstance(self.source, SyntheticSource):
            frame = render_station()
            self.source.set_hold(frame)
            self._demo_sprites = []
        if frame is None:
            frame = self.latest_frame
        if frame is None:
            raise ValueError("No camera frame yet.")
        frame = as_bgr(frame)
        box = self.db.open_box()
        self.inventory = Inventory()
        self._inventory_box = int(box["id"])
        self._arm_detector(frame)
        with self._vision_lock:
            self.box_id = int(box["id"])
            self.mode = "packing"
            self.watching = True
            self.training = None
            self._last_scene = frame.copy()
            self.latest_frame = frame
        self._publish_preview(frame)
        self._note("Box open. Place one item, then take your hand fully out.", "info")
        return box

    def resume_watching(self) -> dict:
        box = self.db.get_open_box()
        if box is None:
            raise ValueError("No box is open.")
        frame = self.latest_frame
        if frame is None:
            raise ValueError("No camera frame yet.")
        self._arm_detector(frame)
        with self._vision_lock:
            self.box_id = int(box["id"])
            self.watching = True
            self.mode = "packing"
        self._note("Watching again. Items already on the list stay. Only new changes count.", "info")
        return box

    def close_box(self) -> dict:
        box = self.db.get_open_box()
        if box is None:
            raise ValueError("No box is open.")
        frame = self.latest_frame
        snapshot = None
        if frame is not None:
            folder = self.settings.data_dir / "snapshots"
            folder.mkdir(parents=True, exist_ok=True)
            snapshot = str(folder / f"{box['id']}.jpg")
            cv2.imwrite(snapshot, self._annotate(frame), [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        self._inventory_lock.acquire()
        try:
            self._sync_inventory(int(box["id"]))
            present = list(self.inventory.present())
        finally:
            self._inventory_lock.release()
        for track in present:
            self.db.add_event(
                int(box["id"]),
                track.id,
                "final",
                track.product_id,
                track.name,
                track.score,
                track.margin,
                track.verified,
                {"x": track.bbox[0], "y": track.bbox[1], "w": track.bbox[2], "h": track.bbox[3]},
            )
        count = len(self.inventory.present()) or self.db.count_active_items(int(box["id"]))
        closed = self.db.close_box(int(box["id"]), snapshot, count)
        self.inventory = Inventory()
        self._inventory_box = None
        with self._vision_lock:
            self.watching = False
            self.box_id = None
            self.phase = "idle"
        self.detector = ChangeDetector(self.detect_cfg)
        if isinstance(self.source, SyntheticSource):
            empty = render_station()
            self.source.set_hold(empty)
            self._last_scene = empty
            self._demo_sprites = []
            self.latest_frame = empty
            self._publish_preview(empty)
        assert closed is not None
        self._note(f"Box {box['id']} closed. {count} item{'s' if count != 1 else ''} saved.", "good")
        return closed

    def rebaseline(self) -> None:
        box = self.db.get_open_box()
        if box is None:
            raise ValueError("Open a box first.")
        frame = self.latest_frame
        if frame is None:
            raise ValueError("No camera frame yet.")
        self._arm_detector(frame)
        with self._vision_lock:
            self.watching = True
            self.box_id = int(box["id"])
        self._note("Background updated. Items already listed stay on the list.", "info")

    def _arm_detector(self, frame: np.ndarray) -> None:
        crop = self.crop_roi(frame)
        with self._vision_lock:
            self.detector.start(crop)
            self.scene.reset(crop)
            self.mat_reference = reference_color(crop)
            self.phase = "watching"

    def _hand_present(self, crop: np.ndarray) -> bool:
        if self.hands.detect(crop):
            return True
        if skin_fraction(crop) >= 0.03:
            return True
        return False

    def _pack(self, frame: np.ndarray, box_id: int) -> None:
        crop = self.crop_roi(frame)
        started = time.perf_counter()
        hand_started = time.perf_counter()
        hand = self._hand_present(crop)
        hands_ms = (time.perf_counter() - hand_started) * 1000.0
        with self._vision_lock:
            events = self.scene.update(crop, hand)
            self.phase = "hand" if hand else self.scene.phase
        detect_ms = (time.perf_counter() - started) * 1000.0
        self.stages = {
            "hands_ms": round(hands_ms, 2),
            "scene_ms": round(max(0.0, detect_ms - hands_ms), 2),
            "segment_ms": 0.0,
            "embed_ms": 0.0,
            "match_ms": 0.0,
            "verify_ms": 0.0,
            "frame_ms": round(detect_ms, 2),
            "loop_ms": round(detect_ms, 2),
        }
        self.last_latency = {
            "detect_ms": round(detect_ms, 2),
            "hands_ms": round(hands_ms, 2),
            "segment_ms": 0.0,
            "embed_ms": 0.0,
            "match_ms": 0.0,
            "verify_ms": 0.0,
            "total_ms": round(detect_ms, 2),
            "provider": self.embedder.provider,
        }
        self.hands_in_frame = hand
        if hand:
            if not str(self.message).startswith("Hand"):
                self._note("Hand detected, waiting...", "warn")
            return
        if not events:
            return
        self.phase = "analyzing"
        sights: list[Sighting] = []
        for comp in self.scene.foreground(crop):
            mapped = self.map_crop(frame, comp.bbox)
            if mapped is None:
                continue
            image, bbox = mapped
            x, y, w, h = comp.bbox
            local = comp.mask[y : y + h, x : x + w]
            if local.size:
                image = suppress_background(image, local)
            judged = self._recognize(box_id, image, bbox, detect_ms)
            sights.append(
                Sighting(
                    bbox=comp.bbox,
                    product_id=judged["product_id"],
                    name=judged["display"],
                    score=float(judged["score"] or 0.0),
                    margin=float(judged["margin"] or 0.0),
                    verified=bool(judged["verified"]),
                    vector=judged["vector"],
                    crop_path=judged["crop_path"],
                )
            )
        with self._inventory_lock:
            self._sync_inventory(box_id)
            changes = self.inventory.reconcile(sights)
            self._persist_inventory(box_id, changes)

    def _sync_inventory(self, box_id: int) -> None:
        if self._inventory_box == box_id:
            return
        self.inventory = Inventory()
        self._inventory_box = box_id
        for row in self.db.list_instances(box_id):
            raw = row.get("bbox_json")
            try:
                parsed = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                parsed = {}
            self.inventory.tracks.append(
                Track(
                    id=int(row["id"]),
                    product_id=None if row["product_id"] is None else int(row["product_id"]),
                    name=row["display_name"],
                    score=float(row["score"] or 0),
                    margin=float(row["margin"] or 0),
                    verified=bool(row["verified"]),
                    bbox=(
                        int(parsed.get("x", 0)),
                        int(parsed.get("y", 0)),
                        int(parsed.get("w", 1)),
                        int(parsed.get("h", 1)),
                    ),
                    state=row["state"],
                    crop_path=row.get("crop_path"),
                )
            )
        if self.inventory.tracks:
            self.inventory._next = max(track.id for track in self.inventory.tracks) + 1

    def _persist_inventory(self, box_id: int, changes) -> None:
        words = {
            "added": "Added",
            "removed": "Removed",
            "readded": "Put back",
            "moved": "Moved",
            "covered": "Covered",
            "uncovered": "Visible again",
        }
        for change in changes:
            bbox = {
                "x": change.bbox[0],
                "y": change.bbox[1],
                "w": change.bbox[2],
                "h": change.bbox[3],
            }
            self.db.add_event(
                box_id,
                change.instance_id,
                change.type,
                change.product_id,
                change.name,
                change.score,
                change.margin,
                change.verified,
                bbox,
            )
            track = self.inventory._get(change.instance_id)
            if track is not None:
                self.db.save_instance(box_id, track)
            if change.type in ("added", "readded"):
                self.db.add_item(
                    box_id,
                    product_id=change.product_id,
                    display_name=change.name,
                    score=change.score,
                    margin=change.margin,
                    alt_name=None,
                    alt_score=None,
                    status="unknown" if change.product_id is None else "matched",
                    crop_path=None if track is None else track.crop_path,
                    bbox=bbox,
                    latency_ms=self.last_latency.get("total_ms"),
                    candidates=None,
                )
            label = words.get(change.type, change.type)
            level = "warn" if change.type in ("removed", "covered") or change.product_id is None else "good"
            self._note(f"{label}: {change.name}", level)

    def inventory_remove(self, instance_id: int) -> None:
        box = self.db.get_open_box()
        if box is None:
            raise ValueError("No box is open.")
        with self._inventory_lock:
            self._sync_inventory(int(box["id"]))
            change = self.inventory.mark_removed(instance_id)
            if change is None:
                raise ValueError("That item is not in the box.")
            self._persist_inventory(int(box["id"]), [change])

    def inventory_delete(self, instance_id: int) -> None:
        box = self.db.get_open_box()
        if box is None:
            raise ValueError("No box is open.")
        with self._inventory_lock:
            self._sync_inventory(int(box["id"]))
            if not self.inventory.delete(instance_id):
                raise ValueError("That item is not in the list.")
            self.db.delete_instance(instance_id)
            self.db.add_event(int(box["id"]), instance_id, "deleted", None, "Deleted", None, None, False, None)

    def inventory_reassign(self, instance_id: int, product_id: int) -> None:
        box = self.db.get_open_box()
        if box is None:
            raise ValueError("No box is open.")
        product = self.db.get_product(product_id)
        if product is None:
            raise ValueError("Unknown product.")
        with self._inventory_lock:
            self._sync_inventory(int(box["id"]))
            change = self.inventory.reassign(instance_id, product_id, product["name"])
            if change is None:
                raise ValueError("That item is not in the list.")
            self._persist_inventory(int(box["id"]), [change])

    def _recognize(self, box_id: int, image: np.ndarray, bbox: dict, detect_ms: float) -> dict:
        prepared, segment_ms = self._clean_product(image)
        result, vector, embed_ms, match_ms = self._match_views(prepared)
        total = detect_ms + embed_ms + match_ms + segment_ms + float(self.stages.get("hands_ms") or 0.0)
        self._recog_ms.append(total)

        alt = result.alternatives[1] if len(result.alternatives) > 1 else None
        verified = False
        inliers = 0
        verify_ms = 0.0
        if not self.embedder.neural_ready:
            display = "Recognition model not loaded"
            status = "unknown"
            product_id = None
        elif result.status in ("unknown", "empty") or result.product_id is None:
            display = "Unrecognized item"
            status = "unknown"
            product_id = None
        else:
            verify_started = time.perf_counter()
            verified, inliers = verify_gallery(prepared, self.shot_files(int(result.product_id)))
            verify_ms = (time.perf_counter() - verify_started) * 1000.0
            total += verify_ms
            cutoff = 0.35
            report = self.matcher.report or {}
            if report.get("cutoff") is not None:
                cutoff = max(0.35, float(report["cutoff"]) - 0.2)
            margin_ok = self.matcher.product_count < 2 or float(result.margin) >= 0.06
            score_ok = float(result.score) >= cutoff
            if verified:
                display = result.name or "Unrecognized item"
                status = "matched"
                product_id = result.product_id
            elif result.status == "match" and score_ok and margin_ok:
                display = result.name or "Unrecognized item"
                status = "matched"
                product_id = result.product_id
            elif result.product_id is not None:
                display = result.name or "Unrecognized, confirm"
                status = "low_confidence"
                product_id = result.product_id
            else:
                display = "Unrecognized item"
                status = "unknown"
                product_id = None
        self.last_score = None if result.score is None else round(float(result.score), 3)
        self.last_latency = {
            "detect_ms": round(detect_ms, 2),
            "hands_ms": round(float(self.stages.get("hands_ms") or 0.0), 2),
            "segment_ms": round(segment_ms, 2),
            "embed_ms": round(embed_ms, 2),
            "match_ms": round(match_ms, 2),
            "verify_ms": round(verify_ms, 2),
            "total_ms": round(total, 2),
            "provider": self.embedder.provider,
            "verify_inliers": inliers,
        }
        self.stages = {
            **self.stages,
            "segment_ms": round(segment_ms, 2),
            "embed_ms": round(embed_ms, 2),
            "match_ms": round(match_ms, 2),
            "verify_ms": self.last_latency["verify_ms"],
            "frame_ms": round(total, 2),
        }

        candidates = [
            {"product_id": alt.product_id, "name": alt.name, "score": round(float(alt.score), 3)}
            for alt in result.alternatives
        ]
        crop_path = self._write_crop(prepared)
        self._record_diagnosis(prepared, result, total, candidates)
        self.last_hit = bbox
        self.last_status = status
        self.last_hit_until = time.time() + 2.8
        return {
            "product_id": product_id,
            "display": display,
            "score": float(result.score),
            "margin": float(result.margin),
            "verified": verified,
            "vector": vector,
            "crop_path": crop_path,
            "status": status,
            "bbox": bbox,
            "latency_ms": total,
            "candidates": candidates,
            "alt_name": None if alt is None else alt.name,
            "alt_score": None if alt is None else float(alt.score),
            "empty": result.status == "empty",
        }

    # ----- training --------------------------------------------------------

    def start_training(self, name: str) -> dict:
        name = " ".join(name.split())
        if not name:
            raise ValueError("Type a product name.")
        if len(name) > 60:
            raise ValueError("Use a shorter name (60 characters or less).")
        existing = self.db.get_product_by_name(name)
        if existing and existing["status"] == "ready" and int(existing["shot_count"]) > 0:
            raise ValueError(f"'{existing['name']}' is already trained. Choose Retrain to replace its photos.")
        product = existing if existing is not None else self.db.create_product(name)
        frame = self.latest_frame if self.latest_frame is not None else render_station()
        if isinstance(self.source, SyntheticSource):
            frame = render_station()
            self.source.set_hold(frame)
            self._last_scene = frame.copy()
        roi = self.crop_roi(frame)
        with self._vision_lock:
            self.mode = "training"
            self.watching = False
            self.training = {
                "id": int(product["id"]),
                "name": product["name"],
                "shots": int(product["shot_count"]),
                "auto": True,
            }
            self.training_baseline = roi.copy()
            self.watcher.reset(roi)
            self.phase = "watching"
        self._note(f"Training {product['name']}. Show each side and hold still, or press Capture.", "info")
        return product

    def set_auto_capture(self, enabled: bool) -> None:
        if not self.training:
            raise ValueError("Start training first.")
        self.training["auto"] = bool(enabled)

    def finish_training(self) -> dict:
        if not self.training:
            raise ValueError("Nothing is being trained.")
        product = self.db.get_product(int(self.training["id"]))
        if product is None:
            raise ValueError("That product was deleted.")
        if int(product["shot_count"]) < self.settings.min_shots:
            raise ValueError(
                f"Need at least {self.settings.min_shots} shots. You have {product['shot_count']}."
            )
        self.db.set_product_status(int(product["id"]), "ready")
        product = self.db.get_product(int(product["id"]))
        assert product is not None
        report = self._calibrate()
        self.training = None
        self.training_baseline = None
        self.mode = "packing"
        if self.box_id is not None and self.latest_frame is not None:
            self._arm_detector(self.latest_frame)
            with self._vision_lock:
                self.watching = True
            self._note(
                f"{product['name']} is ready. The current view is the new background, so only new items count.",
                "good",
            )
        else:
            self._note(f"{product['name']} is ready. {product['shot_count']} photos saved.", "good")
        if report.get("warning"):
            self._note(report["warning"], "warn")
        return product

    def cancel_training(self) -> None:
        self.training = None
        self.training_baseline = None
        self.mode = "packing"
        self.phase = "watching" if self.watching else "idle"
        self._note("Left training. Photos already saved were kept.", "info")

    def capture_manual(self) -> dict:
        if not self.training:
            raise ValueError("Start training first.")
        frame = self.latest_frame
        if frame is None:
            raise ValueError("No camera frame yet.")
        image = self._training_crop(frame)
        if self.training_style != "hold" and self._hand_present(image):
            self.phase = "hand"
            raise ValueError("Hand detected, waiting. Take your hand out of the box, then capture.")
        product = self._enroll(int(self.training["id"]), image, "training", dedupe=True)
        if product is None:
            raise ValueError("That looks the same as the last shot. Turn the product and try again.")
        return product

    def _train_auto(self, frame: np.ndarray) -> None:
        session = self.training
        if not session:
            return
        if int(session["shots"]) >= self.settings.max_shots:
            self.phase = "watching"
            return
        roi = self.crop_roi(frame)
        hits = self._hand_present(roi)
        self.hands_in_frame = bool(hits)
        with self._vision_lock:
            box = self.watcher.update(roi)
            self.phase = self.watcher.phase
        if self.training_style != "hold" and hits:
            self.phase = "hand"
            return
        if box is None:
            return
        mapped = self.map_crop(frame, box)
        image = mapped[0] if mapped is not None else roi
        product = self._enroll(int(session["id"]), image, "training", dedupe=True)
        if product and int(product["shot_count"]) >= self.settings.max_shots:
            self._note(f"{self.settings.max_shots} shots saved. That's plenty — finish, or keep capturing by hand.", "good")

    def _training_crop(self, frame: np.ndarray) -> np.ndarray:
        roi = self.crop_roi(frame)
        if self.training_baseline is None:
            return roi
        size = (self.detect_cfg.width, self.detect_cfg.height)
        box = foreground_bbox(
            signature(roi, size),
            signature(self.training_baseline, size),
            self.detect_cfg.obj_pixel,
            self.detect_cfg.min_area,
        )
        if box is None:
            return roi
        mapped = self.map_crop(frame, box)
        return mapped[0] if mapped is not None else roi

    def retrain(self, product_id: int) -> dict:
        product = self.db.get_product(product_id)
        if product is None:
            raise ValueError("Unknown product.")
        self.db.delete_embeddings(product_id)
        with self._match_lock:
            self.matcher.remove_product(product_id)
        self._last_vector.pop(product_id, None)
        shot_dir = self.settings.data_dir / "shots" / str(product_id)
        if shot_dir.exists():
            for path in shot_dir.glob("*.jpg"):
                path.unlink()
        return self.start_training(product["name"])

    def delete_product(self, product_id: int) -> None:
        product = self.db.get_product(product_id)
        if product is None:
            raise ValueError("Unknown product.")
        self.db.delete_product(product_id)
        with self._match_lock:
            self.matcher.remove_product(product_id)
        self._last_vector.pop(product_id, None)
        if self.training and int(self.training["id"]) == product_id:
            self.training = None
            self.mode = "packing"
        self._note(f"Deleted {product['name']}.", "info")
        self._calibrate()

    def _enroll(self, product_id: int, image: np.ndarray, source: str, dedupe: bool) -> dict | None:
        product = self.db.get_product(product_id)
        if product is None:
            return None
        return self._store_view(product_id, product["name"], image, source, dedupe=dedupe, write_shot=True)

    def _too_similar(self, product_id: int, vector: np.ndarray) -> bool:
        previous = self._last_vector.get(product_id)
        if previous is None:
            return False
        return float(np.dot(l2(previous), l2(vector))) > 0.992

    # ----- corrections -----------------------------------------------------

    def confirm_item(self, item_id: int) -> dict:
        item = self._require_item(item_id)
        updated = self.db.update_item(item_id, status="confirmed")
        assert updated is not None
        vector = self._vector_for_item(item)
        product_id = item.get("product_id")
        if vector is not None and product_id is not None:
            self.db.add_embedding(int(product_id), vector, "confirm")
            with self._match_lock:
                self.matcher.add(int(product_id), item["display_name"], vector)
            self._last_vector[int(product_id)] = vector
        self._note(f"Confirmed {item['display_name']}.", "good")
        return updated

    def dismiss_item(self, item_id: int) -> dict:
        self._require_item(item_id)
        updated = self.db.update_item(item_id, status="dismissed")
        assert updated is not None
        self._note("Removed from the list. It won't be counted.", "info")
        return updated

    def correct_item(self, item_id: int, product_id: int, add_training: bool = True) -> dict:
        item = self._require_item(item_id)
        product = self.db.get_product(product_id)
        if product is None:
            raise ValueError("Unknown product.")
        updated = self.db.update_item(
            item_id,
            product_id=product_id,
            display_name=product["name"],
            status="corrected",
            corrected_from_name=item["display_name"],
        )
        assert updated is not None
        if add_training:
            vector = self._vector_for_item(item)
            if vector is not None:
                self.db.add_embedding(product_id, vector, "correction")
                with self._match_lock:
                    self.matcher.add(product_id, product["name"], vector)
                self._last_vector[product_id] = vector
        self._note(f"Corrected to {product['name']}. The photo was added to its training set.", "good")
        return updated

    def train_from_item(self, item_id: int, name: str) -> dict:
        item = self._require_item(item_id)
        product = self.start_training(name)
        image = None
        if item.get("crop_path"):
            image = cv2.imread(item["crop_path"])
        if image is not None:
            self._enroll(int(product["id"]), image, "training", dedupe=False)
        self.db.update_item(
            item_id,
            product_id=int(product["id"]),
            display_name=product["name"],
            status="corrected",
            corrected_from_name=item["display_name"],
        )
        return self.db.get_product(int(product["id"])) or product

    def _require_item(self, item_id: int) -> dict:
        item = self.db.get_item(item_id)
        if item is None:
            raise ValueError("That line is gone.")
        return item

    def _vector_for_item(self, item: dict) -> np.ndarray | None:
        cached = self.item_vectors.get(int(item["id"]))
        if cached is not None:
            return cached
        path = item.get("crop_path")
        if not path:
            return None
        image = cv2.imread(path)
        if image is None:
            return None
        with self._embed_lock:
            return self.embedder.embed(image)

    # ----- demo feed -------------------------------------------------------

    def load_samples(self) -> int:
        added = 0
        for name in SAMPLE_PRODUCTS:
            existing = self.db.get_product_by_name(name)
            if existing and int(existing["shot_count"]) > 0:
                continue
            product = existing if existing is not None else self.db.create_product(name)
            for view in iter_training_views(name):
                self._enroll(int(product["id"]), observed_crop(view), "training", dedupe=False)
            self.db.set_product_status(int(product["id"]), "ready")
            if self.training and int(self.training["id"]) == int(product["id"]):
                self.training = None
                self.mode = "packing"
            added += 1
        if added:
            self._note(f"Loaded {added} sample product{'s' if added != 1 else ''}.", "good")
        else:
            self._note("Sample products are already loaded.", "info")
        return added

    def play_demo(self) -> None:
        if not isinstance(self.source, SyntheticSource):
            raise ValueError("The packing demo uses the built-in camera. Switch to the demo feed first.")
        self.load_samples()
        if self.db.get_open_box() is not None:
            self.close_box()
        empty = render_station()
        self._demo_sprites = []
        self.open_box(empty, reset_scene=True)
        frames: list[np.ndarray] = []
        current = empty
        sprites: list[np.ndarray] = []
        for name in ("Northline Amber Jar", "Northline Navy Mailer", "Harbor Red Bottle"):
            sprites.append(render_product(name, "front", 0.96, 2.0))
            after = compose(sprites)
            frames.extend(transition(current, after, hold=14))
            current = after
        self._demo_sprites = sprites
        self._last_scene = current
        self.source.play(frames)
        self._note("Demo running. Each item is logged once your hand would have left the box.", "info")

    def place_demo(self, name: str) -> None:
        self._require_synthetic()
        if self.db.get_open_box() is None:
            self.open_box(self.latest_frame if self.latest_frame is not None else render_station(), reset_scene=True)
        if name.strip().lower() in {"unknown", "hazard", "unrecognized"}:
            sprite = render_unknown("hazard")
        else:
            product = self.db.get_product_by_name(name)
            if product is None:
                raise ValueError(f"'{name}' is not trained. Load the samples or train it first.")
            sprite = render_product(product["name"], "front", 0.96, 3.0)
        self._demo_sprites.append(sprite)
        after = compose(self._demo_sprites)
        before = self._last_scene if self._last_scene is not None else render_station()
        assert isinstance(self.source, SyntheticSource)
        self.source.play(transition(before, after, hold=14))
        self._last_scene = after

    def wave_hand(self) -> None:
        self._require_synthetic()
        scene = self._last_scene if self._last_scene is not None else render_station()
        assert isinstance(self.source, SyntheticSource)
        self.source.play(transition(scene, scene, hold=8))

    def show_training_pose(self) -> None:
        self._require_synthetic()
        if not self.training:
            raise ValueError("Start a product in Training first.")
        step = int(self.training["shots"])
        side, _prompt = side_prompt(step)
        light = 0.88 + (step % 3) * 0.11
        angle = -10.0 if step % 2 == 0 else 12.0
        sprite = render_product(self.training["name"], side, light, angle)
        canvas = render_station()
        paste(canvas, fit_sprite(sprite, max_w=280, max_h=240), 180, 110)
        before = self._last_scene if self._last_scene is not None else render_station()
        assert isinstance(self.source, SyntheticSource)
        self.source.play(transition(before, canvas, hold=12))
        self._last_scene = canvas

    def _require_synthetic(self) -> None:
        if not isinstance(self.source, SyntheticSource):
            raise ValueError("That control is for the demo feed. Switch cameras to use it.")

    # ----- camera and region ----------------------------------------------

    def set_roi(self, roi: dict) -> dict:
        points = roi.get("points") if isinstance(roi, dict) else None
        if isinstance(points, list) and len(points) >= 4:
            try:
                clean = [{"x": float(p["x"]), "y": float(p["y"])} for p in points[:4]]
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("Each corner needs x and y.") from exc
            xs = [p["x"] for p in clean]
            ys = [p["y"] for p in clean]
            roi = {
                "x": min(xs),
                "y": min(ys),
                "w": max(xs) - min(xs),
                "h": max(ys) - min(ys),
                "points": clean,
            }
        try:
            x, y, w, h = (float(roi[key]) for key in ("x", "y", "w", "h"))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("The region needs x, y, w, and h.") from exc
        if w < 0.05 or h < 0.05:
            raise ValueError("Draw a larger region inside the carton.")
        x = min(max(x, 0.0), 0.98)
        y = min(max(y, 0.0), 0.98)
        w = min(max(w, 0.05), 1.0 - x)
        h = min(max(h, 0.05), 1.0 - y)
        self.roi = {"x": x, "y": y, "w": w, "h": h}
        if isinstance(roi, dict) and roi.get("points"):
            self.roi["points"] = roi["points"]
        self.db.set_setting("roi", self.roi)
        self.db.set_setting("roi_set", True)
        if self.watching and self.latest_frame is not None:
            self._arm_detector(self.latest_frame)
            self._note("Box region saved and the background was reset.", "info")
        else:
            self._note("Box region saved.", "info")
        return self.roi

    def set_camera(self, kind: str, path: str | None = None, index: int = 0) -> str:
        source = open_source(kind, path, index, resolution=self.camera_resolution)
        with self._vision_lock:
            previous = self.source
            self.source = source
            self.camera_kind = source.kind
            self.camera_index = index if source.kind == "webcam" else None
            self.camera_error = None
            self._demo_sprites = []
        previous.close()
        self.db.set_setting(
            "camera",
            {"kind": source.kind, "index": int(index), "resolution": self.camera_resolution},
        )
        frame = source.read()
        if frame is not None:
            self.latest_frame = frame
            self._last_scene = frame.copy()
            self._publish_preview(frame)
        self._apply_saved_controls()
        if source.kind == "webcam":
            info = source.capture_info()
            logging.getLogger("sis.camera").info(
                "camera selected %sx%s %s %s fps backend %s",
                info.get("width"),
                info.get("height"),
                info.get("pixel_format"),
                info.get("fps"),
                info.get("backend"),
            )
            self._note(
                f"Camera {index}: {info.get('width')}x{info.get('height')} {info.get('pixel_format')} "
                f"at {info.get('fps') or '—'} fps ({info.get('backend')}).",
                "good",
            )
        else:
            self._note("Using the demo pictures.", "info")
        return source.kind

    def finish_setup(self) -> None:
        self.db.set_setting("setup_done", True)
        self._note("Setup saved. You can change the camera or the box region any time.", "good")

    def _resolve_camera(self) -> tuple[str, int]:
        saved = self.db.get_setting("camera")
        kind = self.settings.camera
        index = self.settings.camera_index
        if isinstance(saved, dict):
            if not self.settings.camera_from_env and saved.get("kind"):
                kind = str(saved["kind"])
            if (
                not self.settings.index_from_env
                and kind == "webcam"
                and saved.get("index") is not None
            ):
                index = int(saved["index"])
        return kind, index

    # ----- geometry --------------------------------------------------------

    def roi_pixels(self, frame: np.ndarray) -> tuple[int, int, int, int]:
        height, width = frame.shape[:2]
        x = int(round(float(self.roi["x"]) * width))
        y = int(round(float(self.roi["y"]) * height))
        rw = int(round(float(self.roi["w"]) * width))
        rh = int(round(float(self.roi["h"]) * height))
        x = min(max(x, 0), max(0, width - 2))
        y = min(max(y, 0), max(0, height - 2))
        rw = min(max(rw, 2), width - x)
        rh = min(max(rh, 2), height - y)
        return x, y, rw, rh

    def crop_roi(self, frame: np.ndarray) -> np.ndarray:
        x, y, rw, rh = self.roi_pixels(frame)
        crop = frame[y : y + rh, x : x + rw].copy()
        points = self.roi.get("points") if isinstance(self.roi, dict) else None
        if not points or len(points) < 4:
            return crop
        height, width = frame.shape[:2]
        poly = []
        for point in points[:4]:
            px = int(round(float(point["x"]) * width)) - x
            py = int(round(float(point["y"]) * height)) - y
            poly.append([px, py])
        mask = np.zeros(crop.shape[:2], np.uint8)
        cv2.fillConvexPoly(mask, np.array(poly, np.int32), 255)
        blurred = cv2.GaussianBlur(crop, (0, 0), 21)
        crop[mask == 0] = blurred[mask == 0]
        return crop

    def accuracy_report(self) -> dict:
        if not self.embedder.neural_ready:
            return {"ready": False, "error": "Recognition model not loaded"}
        names = {int(p["id"]): p["name"] for p in self.db.list_products()}
        groups: dict[int, list[np.ndarray]] = {}
        for product_id, _name, vector in self.db.load_embeddings():
            groups.setdefault(int(product_id), []).append(np.asarray(vector, dtype=np.float32))
        labels = sorted(groups)
        matrix = []
        confused = []
        rows = []
        for product_id in labels:
            vectors = groups[product_id]
            correct = 0
            total = 0
            counts = {other: 0 for other in labels}
            for index, vector in enumerate(vectors):
                total += 1
                best_id = None
                best_score = -2.0
                second = -2.0
                query = vector / (np.linalg.norm(vector) + 1e-8)
                for other_id, others in groups.items():
                    scores = []
                    for j, other in enumerate(others):
                        if other_id == product_id and j == index:
                            continue
                        other_n = other / (np.linalg.norm(other) + 1e-8)
                        scores.append(float(np.dot(query, other_n)))
                    if not scores:
                        continue
                    top = max(scores)
                    if top > best_score:
                        second = best_score
                        best_score = top
                        best_id = other_id
                    elif top > second:
                        second = top
                guess = best_id if best_id is not None else product_id
                counts[guess] = counts.get(guess, 0) + 1
                if guess == product_id:
                    correct += 1
                elif best_id is not None:
                    confused.append({"left": names.get(product_id, str(product_id)), "right": names.get(best_id, str(best_id)), "score": round(best_score, 3)})
            matrix.append([counts.get(other, 0) for other in labels])
            rows.append({
                "id": product_id,
                "name": names.get(product_id, str(product_id)),
                "views": total,
                "correct": correct,
                "recall": round(correct / total, 3) if total else None,
            })
        return {
            "ready": True,
            "labels": [names.get(item, str(item)) for item in labels],
            "matrix": matrix,
            "products": rows,
            "pairs": confused[:12],
            "warning": "A view that lands on the wrong name needs more sides, or the two products look alike.",
            "threshold": self.matcher.leave_one_out(0.05),
        }

    def map_crop(self, frame: np.ndarray, box: tuple[int, int, int, int]) -> tuple[np.ndarray, dict] | None:
        rx, ry, rw, rh = self.roi_pixels(frame)
        bx, by, bw, bh = box
        sx = rw / float(self.detect_cfg.width)
        sy = rh / float(self.detect_cfg.height)
        px = int(rx + bx * sx)
        py = int(ry + by * sy)
        pw = max(1, int(bw * sx))
        ph = max(1, int(bh * sy))
        pad_x = int(pw * 0.06) + 2
        pad_y = int(ph * 0.06) + 2
        height, width = frame.shape[:2]
        x0 = max(0, px - pad_x)
        y0 = max(0, py - pad_y)
        x1 = min(width, px + pw + pad_x)
        y1 = min(height, py + ph + pad_y)
        if x1 - x0 < 12 or y1 - y0 < 12:
            return None
        bbox = {"x": x0 / width, "y": y0 / height, "w": (x1 - x0) / width, "h": (y1 - y0) / height}
        return frame[y0:y1, x0:x1].copy(), bbox

    # ----- presentation ----------------------------------------------------

    def _publish_preview(self, frame: np.ndarray) -> None:
        """Queue a frame. Encoding happens off the camera loop once it is running."""
        with self._preview_lock:
            self._preview_pending = frame
            self._preview_seq += 1
            running = self._preview_running
        if not running:
            self._encode_latest(force=True)

    def _preview_loop(self) -> None:
        while self._preview_running:
            if not self._encode_latest(force=False):
                time.sleep(0.015)

    def _encode_latest(self, force: bool) -> bool:
        with self._preview_lock:
            if not force and self._preview_inflight:
                return False
            frame = self._preview_pending
            seq = self._preview_seq
            if frame is None or seq == self._encoded_seq:
                return False
            client = self.preview_client_width
            quality = self.preview_quality
        jpeg, used = encode_preview(frame, client or 1920, quality)
        if not jpeg:
            return False
        with self._preview_lock:
            self.preview_jpeg = jpeg
            self.preview_encoded_width = used
            self._encoded_seq = seq
            self._preview_inflight = True
        return True

    def note_preview_served(self) -> None:
        with self._preview_lock:
            self._preview_inflight = False

    def preview_packet(self) -> tuple[bytes, int]:
        with self._preview_lock:
            return self.preview_jpeg, self._encoded_seq

    def set_preview(self, width: int | None = None, quality: int | None = None) -> dict:
        if quality is not None:
            self.preview_quality = max(70, min(95, int(quality)))
            self.db.set_setting("preview_quality", self.preview_quality)
        if width is not None:
            self.preview_client_width = max(1, min(3840, int(width)))
        return {
            "width": self.preview_client_width or 1920,
            "quality": self.preview_quality,
            "encoded_width": self.preview_encoded_width,
        }

    def inspect_jpeg(self) -> bytes:
        frame = self.latest_frame
        if frame is None:
            raise ValueError("No camera frame yet.")
        ok, encoded = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
        if not ok:
            raise ValueError("Could not save the full-frame still.")
        return encoded.tobytes()

    def _capture_state(self) -> dict:
        info = self.source.capture_info() if hasattr(self.source, "capture_info") else {}
        frame = self.latest_frame
        if frame is not None and not info.get("width"):
            info = dict(info)
            info["height"], info["width"] = int(frame.shape[0]), int(frame.shape[1])
        info = dict(info)
        info["preview_width"] = self.preview_client_width or 1920
        info["preview_quality"] = self.preview_quality
        info["encoded_width"] = self.preview_encoded_width
        return info

    def _apply_saved_controls(self) -> None:
        saved = self.db.get_setting("camera_controls")
        if isinstance(saved, dict) and isinstance(self.source, WebcamSource):
            self.source.apply_saved(saved)

    def set_camera_controls(self, body: dict) -> dict:
        if not isinstance(self.source, WebcamSource):
            raise ValueError("Focus and exposure need the webcam, not the demo pictures.")
        source = self.source
        if body.get("lock") is not None:
            source.lock_settings(bool(body.get("lock")))
        else:
            if body.get("focus") is not None:
                source.set_focus(float(body["focus"]))
            elif body.get("autofocus") is not None:
                source.set_autofocus(bool(body["autofocus"]))
            if body.get("exposure") is not None:
                source.set_exposure(float(body["exposure"]))
            elif body.get("auto_exposure") is not None:
                source.set_auto_exposure(bool(body["auto_exposure"]))
            if body.get("white_balance") is not None:
                source.set_white_balance(float(body["white_balance"]))
            elif body.get("auto_white_balance") is not None:
                source.set_auto_wb(bool(body["auto_white_balance"]))
        state = source.control_state()
        self.db.set_setting("camera_controls", state)
        if state["locked"]:
            self._note("Camera settings locked. Focus, exposure, and white balance stay put.", "good")
        return state

    def _annotate(self, frame: np.ndarray) -> np.ndarray:
        out = frame.copy()
        x, y, w, h = self.roi_pixels(out)
        cv2.rectangle(out, (x, y), (x + w - 1, y + h - 1), (2, 162, 240), 2)
        tick = 16
        for cx, cy, dx, dy in (
            (x, y, 1, 1),
            (x + w - 1, y, -1, 1),
            (x, y + h - 1, 1, -1),
            (x + w - 1, y + h - 1, -1, -1),
        ):
            cv2.line(out, (cx, cy), (cx + dx * tick, cy), (2, 162, 240), 2)
            cv2.line(out, (cx, cy), (cx, cy + dy * tick), (2, 162, 240), 2)
        return out

    def _note(self, text: str, level: str) -> None:
        self.message = text
        self.message_level = level
        self.message_until = time.time() + (8.0 if level == "warn" else 5.0)

    def _clean_product(self, image: np.ndarray) -> tuple[np.ndarray, float]:
        hits = self.hands.detect(image)
        if hits:
            cleaned = mask_regions(image, [hit.box() for hit in hits])
        else:
            cleaned = tight_product(image)
        cleaned = mask_background(cleaned, self.mat_reference)
        started = time.perf_counter()
        if self.segmenter.enabled:
            cleaned = self.segmenter.isolate(cleaned)
        if self.embedder.provider == "CUDA" and hits:
            cleaned = maybe_refine_hand(cleaned, self.embedder.provider, self.settings.root / "models" / "mobilesam.onnx")
        return cleaned, (time.perf_counter() - started) * 1000.0

    def _match_views(self, image: np.ndarray):
        best = None
        best_vector = None
        embed_ms = 0.0
        match_ms = 0.0
        for view in query_views(image):
            started = time.perf_counter()
            with self._embed_lock:
                vector = self.embedder.embed(view)
            embed_ms += (time.perf_counter() - started) * 1000.0
            started = time.perf_counter()
            with self._match_lock:
                result = self.matcher.match(vector)
            match_ms += (time.perf_counter() - started) * 1000.0
            if best is None or result.score > best.score:
                best = result
                best_vector = vector
        return best, best_vector, embed_ms, match_ms

    def _hand_on_item(self, hits, bbox, shape) -> bool:
        if not hits:
            return False
        height, width = shape[:2]
        bx, by, bw, bh = bbox
        sx = width / float(self.detect_cfg.width)
        sy = height / float(self.detect_cfg.height)
        rect = (bx * sx, by * sy, (bx + bw) * sx, (by + bh) * sy)
        return covers_item(hits, rect)

    def _store_view(
        self,
        product_id: int,
        name: str,
        image: np.ndarray,
        source: str,
        dedupe: bool,
        write_shot: bool,
    ) -> dict | None:
        prepared, _segment_ms = self._clean_product(image)
        with self._embed_lock:
            vector = self.embedder.embed(prepared)
        if dedupe and self._too_similar(product_id, vector):
            self._note("Holding the same view. Turn the product for the next shot.", "warn")
            return None
        self.db.add_embedding(product_id, vector, source)
        with self._match_lock:
            self.matcher.add(product_id, name, vector)
        for turn in (1, 2, 3):
            turned = np.ascontiguousarray(np.rot90(prepared, turn))
            with self._embed_lock:
                turned_vector = self.embedder.embed(turned)
            self.db.add_embedding(product_id, turned_vector, "rotate")
            with self._match_lock:
                self.matcher.add(product_id, name, turned_vector)
        self._last_vector[product_id] = vector
        updated = self.db.get_product(product_id)
        assert updated is not None
        if write_shot:
            self._write_shot(product_id, int(updated["shot_count"]), prepared)
        for extra in augment_views(prepared):
            with self._embed_lock:
                extra_vector = self.embedder.embed(extra)
            self.db.add_embedding(product_id, extra_vector, "augment")
            with self._match_lock:
                self.matcher.add(product_id, name, extra_vector)
        if self.training and int(self.training["id"]) == product_id:
            fresh = self.db.get_product(product_id)
            assert fresh is not None
            self.training["shots"] = int(fresh["shot_count"])
            updated = fresh
        if write_shot:
            self._calibrate()
            side, _prompt = side_prompt(int(updated["shot_count"]))
            self._note(f"Captured {updated['shot_count']}/{self.settings.recommend_shots}. Next is {side}.", "good")
        return updated

    def _calibrate(self) -> dict:
        with self._match_lock:
            report = self.matcher.calibrate()
        self.db.set_setting("match_calibration", report)
        return report

    def _maybe_reembed(self) -> int:
        signature = self.embedder.signature
        saved = self.db.get_setting("embed_signature")
        if saved == signature:
            return 0
        rebuilt = 0
        for product in self.db.list_products():
            shots = self.shot_files(int(product["id"]))
            if not shots:
                continue
            self.db.clear_vectors(int(product["id"]))
            self.matcher.remove_product(int(product["id"]))
            for path in shots:
                image = cv2.imread(str(path))
                if image is None:
                    continue
                self._store_view(int(product["id"]), product["name"], image, "training", dedupe=False, write_shot=False)
            rebuilt += 1
        self.db.set_setting("embed_signature", signature)
        if rebuilt:
            self._note(f"Rebuilt {rebuilt} product{'s' if rebuilt != 1 else ''} from saved photos.", "info")
        return rebuilt

    def _write_update_source(self, source: dict) -> dict:
        payload = normalize_source(source)
        self.db.set_setting("update_source", payload)
        write_source_file(self.settings.data_dir, payload)
        return payload

    def set_update_source(self, source: dict) -> dict:
        return self._write_update_source(source)

    def set_training_style(self, style: str) -> str:
        choice = "hold" if style == "hold" else "place"
        self.training_style = choice
        self.db.set_setting("training_style", choice)
        if choice == "place":
            self._note("Place it down. Take your hand out before the photo is saved.", "info")
        else:
            self._note("Hold it up. The hand is painted out of the crop before it is saved.", "info")
        return choice

    def set_embed_profile(self, profile: str) -> str:
        previous = self.embedder.signature
        self.embedder.use_profile(profile)
        self.db.set_setting("embed_profile", self.embedder.profile)
        if self.embedder.signature != previous:
            self.matcher.clear()
            self.db.set_setting("embed_signature", "")
            self._maybe_reembed()
            if self.matcher.vector_count == 0:
                self._load_matcher()
            self._calibrate()
        self._note(f"Recognition is {self.embedder.model_name} on {self.embedder.provider}.", "info")
        return self.embedder.profile

    def set_resolution(self, resolution: str) -> str:
        choice = resolution if resolution in ("auto", "4k", "1440", "1080", "720") else "auto"
        self.camera_resolution = choice
        if self.camera_kind == "webcam":
            self.set_camera("webcam", index=int(self.camera_index or 0))
        else:
            saved = self.db.get_setting("camera") or {}
            if not isinstance(saved, dict):
                saved = {}
            saved["resolution"] = choice
            self.db.set_setting("camera", saved)
        self._note(f"Camera size preference is {choice}. The driver may choose a smaller picture.", "info")
        return choice

    def probe_recognition(self) -> dict:
        frame = self.latest_frame
        if frame is None:
            raise ValueError("No camera frame yet.")
        image = self._training_crop(frame) if self.mode == "training" else self.crop_roi(frame)
        if self.training_style != "hold" and self.mode == "training" and self.hands.detect(image):
            self.phase = "hand"
            raise ValueError("Hand detected, waiting. Move your hand out, then test again.")
        prepared, segment_ms = self._clean_product(image)
        started = time.perf_counter()
        result, _vector, embed_ms, match_ms = self._match_views(prepared)
        total = (time.perf_counter() - started) * 1000.0
        candidates = [
            {"product_id": alt.product_id, "name": alt.name, "score": round(float(alt.score), 3)}
            for alt in result.alternatives
        ]
        self._record_diagnosis(prepared, result, total, candidates)
        return {
            "status": result.status,
            "name": result.name,
            "score": round(float(result.score), 3),
            "alternatives": candidates,
            "latency_ms": round(total, 1),
            "embed_ms": round(embed_ms, 1),
            "match_ms": round(match_ms, 1),
            "segment_ms": round(segment_ms, 1),
            "separability": self.matcher.report,
        }

    def _record_diagnosis(self, image: np.ndarray, result, latency_ms: float, candidates: list) -> None:
        folder = self.settings.data_dir / "diagnostics"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = str(int(time.time() * 1000))
        path = folder / f"{stamp}.jpg"
        cv2.imwrite(str(path), image, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        entry = {
            "id": stamp,
            "file": path.name,
            "status": result.status,
            "name": result.name,
            "score": round(float(result.score), 3),
            "candidates": candidates,
            "latency_ms": round(float(latency_ms), 1),
            "provider": self.embedder.provider,
        }
        (folder / f"{stamp}.json").write_text(json.dumps(entry), encoding="utf-8")
        self.diagnostics.append(entry)
        while len(self.diagnostics) > 24:
            old = self.diagnostics.pop(0)
            for suffix in (".jpg", ".json"):
                stale = folder / f"{old['id']}{suffix}"
                if stale.exists():
                    stale.unlink()

    def teach_label(self, name: str, description: str = "") -> dict:
        """One text label, optionally followed by a photo in Training.

        A text vector is stored only when a CLIP or SigLIP text tower is
        loaded. Otherwise the product is created and the station asks for a photo.
        Open-set rejection still applies to that vector.
        """
        name = " ".join(name.split())
        if not name:
            raise ValueError("Type a product name.")
        description = " ".join(description.split())
        existing = self.db.get_product_by_name(name)
        product = existing or self.db.create_product(name)
        vector = self.embedder.embed_text(f"{name}. {description}".strip(" ."))
        if vector is None:
            self.db.set_product_status(int(product["id"]), "training")
            self._note(f"{name} needs one photo. No text model is loaded.", "warn")
            return {"product": self.db.get_product(int(product["id"])), "text_prior": False}
        if int(vector.shape[0]) != self.embedder.dim:
            raise ValueError("The text model does not match the image embedding size.")
        # A text vector only suggests a name. It is not stored in the gallery,
        # because zero-shot top-1 is about 0.65 and must not decide identity.
        self.db.set_product_status(int(product["id"]), "training")
        self._note(f"{name}: that description can suggest a name. It still needs a photo.", "info")
        fresh = self.db.get_product(int(product["id"]))
        return {"product": fresh, "text_prior": False, "suggestion": name}

    def model_catalog(self) -> dict:
        from sis.backends import catalog

        return {
            "active_id": self.embedder.backend_id,
            "active_name": self.embedder.model_name,
            "provider": self.embedder.provider,
            "text_prior": bool(self.embedder.text_ready),
            "neural_ready": bool(self.embedder.neural_ready),
            "vram_cap_mb": 2500,
            "note": self.embedder.note,
            "models": catalog(self.settings.root),
        }

    def select_model(self, backend_id: str) -> dict:
        from sis.backends import get_spec

        spec = get_spec(backend_id)
        if spec.kind != "embed":
            raise ValueError(f"{spec.title} isolates a picture. It is not a recognition model.")
        if spec.id in ("dinov2-small", "mobilenet"):
            profile = "accurate" if spec.id == "dinov2-small" else "fast"
            self.embedder.use_profile(profile)
        else:
            path = self.settings.root / "models" / spec.filename
            if not path.is_file():
                raise ValueError(f"Put {spec.filename} in the models folder, then choose it again.")
            self.embedder.activate(spec, path)
        self.db.set_setting("embed_backend", self.embedder.backend_id)
        self.db.set_setting("embed_profile", self.embedder.profile)
        rebuilt = self._maybe_reembed()
        self._note(f"Recognition is {self.embedder.model_name} on {self.embedder.provider}.", "info")
        report = self.model_catalog()
        report["rebuilt"] = rebuilt
        return report

    def probe_model(self) -> dict:
        """Time the loaded model once. Does not load a second network."""
        sample = np.full((224, 224, 3), 128, np.uint8)
        with self._embed_lock:
            vector, elapsed = self.embedder.embed_timed(sample)
        return {
            "id": self.embedder.backend_id,
            "name": self.embedder.model_name,
            "provider": self.embedder.provider,
            "latency_ms": round(elapsed, 2),
            "dim": int(vector.shape[0]),
            "vram_cap_mb": 2500,
            "text_prior": bool(self.embedder.text_ready),
            "separability": self.matcher.report,
        }

    def provider_report(self) -> dict:
        return {
            "embedder": {
                "model": self.embedder.model_name,
                "provider": self.embedder.provider,
                "profile": self.embedder.profile,
                "note": self.embedder.note,
            },
            "hands": {
                "model": self.hands.model_name,
                "provider": self.hands.provider,
                "latency_ms": round(self.hands.latency_ms, 2),
                "note": self.hands.note,
            },
            "segmenter": {
                "model": self.segmenter.model_name,
                "provider": self.segmenter.provider,
                "enabled": self.segmenter.enabled,
                "latency_ms": round(self.segmenter.latency_ms, 2),
                "note": self.segmenter.note,
            },
            "vram_limit_mb": 2500,
            "gpu_measured_here": False,
            "gpu": self.gpu,
        }

    def _load_matcher(self) -> int:
        skipped = 0
        for product_id, name, vector in self.db.load_embeddings():
            if int(vector.shape[0]) != self.embedder.dim:
                skipped += 1
                continue
            self.matcher.add(product_id, name, vector)
        return skipped

    def _write_crop(self, image: np.ndarray) -> str:
        folder = self.settings.data_dir / "crops"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{uuid.uuid4().hex}.jpg"
        cv2.imwrite(str(path), image, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        return str(path)

    def _write_shot(self, product_id: int, index: int, image: np.ndarray) -> None:
        folder = self.settings.data_dir / "shots" / str(product_id)
        folder.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(folder / f"{index:03d}.jpg"), image, [int(cv2.IMWRITE_JPEG_QUALITY), 85])

    def shot_files(self, product_id: int) -> list[Path]:
        folder = self.settings.data_dir / "shots" / str(product_id)
        if not folder.exists():
            return []
        return sorted(folder.glob("*.jpg"))

    def _training_status(self, shots: int) -> str:
        if self.phase == "hand" or (self.hands_in_frame and self.training_style != "hold"):
            return "Hand detected, waiting..."
        if self.phase == "settling":
            return "Hold still"
        return f"Captured {shots}/{self.settings.recommend_shots}"

    def public_state(self) -> dict:
        products = self.db.list_products()
        box = self.db.get_open_box()
        items: list[dict] = []
        if box is not None:
            items = [_public_item(item) for item in self.db.list_items(int(box["id"]))]
        active = [item for item in items if item["status"] != "dismissed"]
        inventory_rows = self.db.list_instances(int(box["id"])) if box is not None else []
        present_rows = [row for row in inventory_rows if row["state"] in ("in_box", "covered")]
        counts: dict[str, int] = {}
        if present_rows:
            for row in present_rows:
                counts[row["display_name"]] = counts.get(row["display_name"], 0) + 1
            active_count_override = len(present_rows)
        else:
            for item in active:
                counts[item["display_name"]] = counts.get(item["display_name"], 0) + 1
            active_count_override = len(active)
        frame = self.latest_frame
        height, width = (frame.shape[0], frame.shape[1]) if frame is not None else (480, 640)
        training = None
        if self.training:
            shots = int(self.training["shots"])
            side, prompt = side_prompt(shots)
            training = {
                "id": self.training["id"],
                "name": self.training["name"],
                "shots": shots,
                "auto": bool(self.training.get("auto", True)),
                "side": side,
                "prompt": prompt,
                "minimum": self.settings.min_shots,
                "recommended": self.settings.recommend_shots,
                "maximum": self.settings.max_shots,
                "style": self.training_style,
                "status": self._training_status(shots),
            }
        now = time.time()
        message = self.message if now < self.message_until else ""
        hit = self.last_hit if now < self.last_hit_until else None
        open_id = int(box["id"]) if box is not None else None
        open_count = active_count_override
        recog = list(self._recog_ms)
        return {
            "mode": self.mode,
            "version": __version__,
            "camera": self.camera_kind,
            "camera_index": self.camera_index,
            "camera_backend": getattr(self.source, "backend", ""),
            "camera_ok": self.camera_ok,
            "camera_error": self.camera_error,
            "capture": self._capture_state(),
            "demo": self.camera_kind == "synthetic",
            "fps": round(self.fps, 1),
            "phase": self.phase,
            "watching": self.watching,
            "roi": self.roi,
            "frame": {"width": width, "height": height},
            "message": {"text": message, "level": self.message_level},
            "latency": self.last_latency,
            "stages": dict(self.stages),
            "latency_p50": round(float(np.median(recog)), 2) if recog else None,
            "hit_score": self.last_score if hit else None,
            "model_id": self.embedder.backend_id,
            "text_prior": bool(self.embedder.text_ready),
            "session": _session_stats(box, items),
            "backend": self.embedder.backend,
            "model": self.embedder.model_name,
            "model_ready": bool(self.embedder.neural_ready),
            "model_note": self.embedder.note,
            "embed_dim": self.embedder.dim,
            "provider": self.embedder.provider,
            "runtime": getattr(self.embedder, "runtime_label", self.embedder.provider),
            "providers": self.provider_report(),
            "embed_profile": self.embedder.profile,
            "training_style": self.training_style,
            "camera_resolution": self.camera_resolution,
            "separability": self.matcher.report,
            "hands_in_frame": self.hands_in_frame,
            "products": [
                {
                    "id": int(product["id"]),
                    "name": product["name"],
                    "shots": int(product["shot_count"]),
                    "status": product["status"],
                }
                for product in products
            ],
            "product_count": len(products),
            "vector_count": self.matcher.vector_count,
            "box": None
            if box is None
            else {
                "id": int(box["id"]),
                "status": box["status"],
                "started_at": box["started_at"],
                "items": items,
                "counts": [{"name": name, "count": count} for name, count in counts.items()],
                "active_count": len(active),
                "inventory": _public_inventory(self.db.list_instances(int(box["id"]))),
                "events": [
                    {
                        "id": int(row["id"]),
                        "type": row["event_type"],
                        "instance_id": None if row["instance_id"] is None else int(row["instance_id"]),
                        "name": row["display_name"],
                        "score": None if row["score"] is None else round(float(row["score"]), 3),
                        "created_at": row["created_at"],
                    }
                    for row in self.db.list_events(int(box["id"]))[-40:]
                ],
            },
            "setup_done": bool(self.db.get_setting("setup_done")),
            "roi_set": bool(self.db.get_setting("roi_set")),
            "training": training,
            "hit": hit,
            "hit_status": self.last_status if hit else "",
            "recent_boxes": [
                {
                    "id": int(row["id"]),
                    "status": row["status"],
                    "started_at": row["started_at"],
                    "closed_at": row["closed_at"],
                    "item_count": open_count if open_id is not None and int(row["id"]) == open_id else int(row["item_count"]),
                    "has_snapshot": bool(row["snapshot_path"]),
                }
                for row in self.db.list_boxes(8)
            ],
        }


def _session_stats(box: dict | None, items: list[dict]) -> dict:
    unsure = sum(1 for item in items if item["status"] in ("unknown", "low_confidence"))
    confirmed = sum(1 for item in items if item["status"] in ("matched", "confirmed", "corrected"))
    minutes = 0.0
    per_min = 0.0
    if box is not None and box.get("started_at"):
        try:
            started = datetime.fromisoformat(str(box["started_at"]))
            if started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            minutes = max(0.0, (datetime.now(timezone.utc) - started).total_seconds() / 60.0)
        except ValueError:
            minutes = 0.0
        if minutes > 0:
            per_min = round(len(items) / minutes, 2)
    return {
        "minutes": round(minutes, 2),
        "items_per_min": per_min,
        "unsure": unsure,
        "named": confirmed,
        "lines": len(items),
    }


def _public_inventory(rows: list[dict]) -> list[dict]:
    visible = []
    for row in rows:
        if row["state"] == "removed":
            continue
        visible.append(
            {
                "id": int(row["id"]),
                "name": row["display_name"],
                "state": row["state"],
                "product_id": None if row["product_id"] is None else int(row["product_id"]),
                "score": None if row["score"] is None else round(float(row["score"]), 3),
                "crop": f"/api/instances/{int(row['id'])}/crop" if row.get("crop_path") else None,
            }
        )
    return visible


def _public_item(item: dict) -> dict:
    return {
        "id": int(item["id"]),
        "product_id": None if item["product_id"] is None else int(item["product_id"]),
        "display_name": item["display_name"],
        "score": None if item["score"] is None else round(float(item["score"]), 3),
        "margin": None if item["margin"] is None else round(float(item["margin"]), 3),
        "alt_name": item["alt_name"],
        "alt_score": None if item["alt_score"] is None else round(float(item["alt_score"]), 3),
        "status": item["status"],
        "crop": f"/api/crops/{item['id']}" if item.get("crop_path") else None,
        "latency_ms": None if item["latency_ms"] is None else round(float(item["latency_ms"]), 1),
        "created_at": item["created_at"],
        "corrected_from_name": item["corrected_from_name"],
        "candidates": _candidates(item),
    }


def _candidates(item: dict) -> list:
    raw = item.get("candidates_json")
    if not raw:
        return []
    if isinstance(raw, list):
        return raw
    try:
        parsed = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return []
    return parsed if isinstance(parsed, list) else []

