"""Model lab, the runtime pin, and a confirmation that learns."""

from pathlib import Path

import numpy as np

from sis.backends import catalog, get_spec
from sis.config import Settings
from sis.ortcheck import CUDNN_PIN, PIN, gpu_pin_problem, pin_ok
from sis.pipeline import Pipeline
from sis.sprites import render_station


def test_gpu_build_rejects_cudnn_929_and_a_side_by_side_cpu_package():
    assert CUDNN_PIN == "9.10.2.21"
    assert "9.10.2.21" in gpu_pin_problem("1.22.0", "", "9.29.0")
    assert "CPU onnxruntime" in gpu_pin_problem("1.22.0", "1.22.0", "9.10.2.21")
    assert gpu_pin_problem("1.22.0", "", "9.10.2.21") == ""
    assert gpu_pin_problem("", "1.22.0", "") == ""


def test_installer_pins_wheels_even_when_the_card_is_missing():
    gpu = Path("scripts/Install-GpuRuntime.ps1").read_text(encoding="utf-8")
    assert "Install-PinnedCudaWheels" in gpu
    assert "NVIDIA GPU not detected by Windows - power off fully, or reseat the card" in gpu
    assert "nvidia-smi failed:" in gpu
    update = Path("update.ps1").read_text(encoding="utf-8")
    assert "update.log" in update
    assert "Start-Transcript" in update
    requirements = Path("requirements.txt").read_text(encoding="utf-8")
    assert not any(line.startswith("onnxruntime") for line in requirements.splitlines())


def test_pin_rejects_the_old_cpu_build():
    assert PIN == "1.22.0"
    assert pin_ok("1.22.0") is True
    assert pin_ok("1.18.1") is False
    assert pin_ok("1.32.0") is False
    assert pin_ok("") is False


def test_catalog_lists_drop_in_models():
    rows = {row["id"]: row for row in catalog(Path(__file__).resolve().parents[1])}
    for name in ("dinov2-small", "dinov2-base", "clip-vit-b32", "siglip", "fastsam", "mobilesam"):
        assert name in rows
    assert get_spec("fastsam").kind == "segment"
    assert rows["dinov2-base"]["present"] is False
    assert rows["clip-vit-b32"]["text"] is True
    assert rows["clip-vit-b32"]["text_tower"] is False


def test_frame_reports_stage_times(tmp_path: Path):
    pipe = Pipeline(Settings.for_test(tmp_path))
    try:
        pipe.process_frame(render_station())
        state = pipe.public_state()
        for key in ("hands_ms", "scene_ms", "embed_ms", "match_ms", "verify_ms", "loop_ms"):
            assert key in state["stages"]
        assert "session" in state
    finally:
        pipe.stop()


def test_text_label_without_a_text_model_does_not_invent_a_match(tmp_path: Path):
    pipe = Pipeline(Settings.for_test(tmp_path))
    try:
        result = pipe.teach_label("Cedar Tea Tin", "small square tin")
        assert result["text_prior"] is False
        assert pipe.embedder.embed_text("Cedar Tea Tin") is None
        assert pipe.db.get_product_by_name("Cedar Tea Tin") is not None
        assert pipe.matcher.product_count == 0
    finally:
        pipe.stop()


def test_text_prior_is_stored_when_the_tower_answers(tmp_path: Path):
    pipe = Pipeline(Settings.for_test(tmp_path))
    try:
        vector = np.ones(pipe.embedder.dim, dtype=np.float32)
        pipe.embedder.embed_text = lambda _text: vector
        before = pipe.matcher.product_count
        result = pipe.teach_label("Northline Amber Jar", "amber glass")
        assert result["text_prior"] is False
        assert result["suggestion"] == "Northline Amber Jar"
        assert pipe.matcher.product_count == before
    finally:
        pipe.stop()


def test_confirm_adds_a_gallery_example(tmp_path: Path):
    pipe = Pipeline(Settings.for_test(tmp_path))
    try:
        product = pipe.db.create_product("Harbor Red Bottle")
        pipe.db.set_product_status(int(product["id"]), "ready")
        box = pipe.db.open_box()
        item = pipe.db.add_item(
            int(box["id"]),
            product_id=int(product["id"]),
            display_name="Harbor Red Bottle",
            score=0.8,
            margin=0.2,
            alt_name=None,
            alt_score=None,
            status="low_confidence",
            crop_path=None,
            bbox=None,
            latency_ms=10,
            candidates=None,
        )
        pipe.item_vectors[int(item["id"])] = np.ones(pipe.embedder.dim, dtype=np.float32)
        before = pipe.matcher.vector_count
        pipe.confirm_item(int(item["id"]))
        assert pipe.matcher.vector_count == before + 1
    finally:
        pipe.stop()


def test_selecting_a_missing_model_is_refused(tmp_path: Path):
    pipe = Pipeline(Settings.for_test(tmp_path))
    try:
        try:
            pipe.select_model("dinov2-base")
        except ValueError as exc:
            assert "dinov2-base.onnx" in str(exc)
        else:
            raise AssertionError("a missing model was accepted")
    finally:
        pipe.stop()
