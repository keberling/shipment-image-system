"""Rotations, mat masking, and a false-accept cutoff from the gallery."""

from pathlib import Path

import numpy as np

from sis.config import Settings
from sis.matmask import mask_background
from sis.match import Matcher
from sis.pipeline import Pipeline


def test_mat_mask_keeps_the_object_and_drops_the_border():
    board = np.full((120, 140, 3), (170, 176, 182), np.uint8)
    board[40:90, 50:100] = (20, 30, 220)
    masked = mask_background(board)
    assert masked.shape[0] < board.shape[0]
    assert masked.shape[1] < board.shape[1]
    center = masked[masked.shape[0] // 2, masked.shape[1] // 2]
    assert int(center[2]) > 150


def test_a_training_shot_is_stored_at_four_rotations(tmp_path: Path):
    pipe = Pipeline(Settings.for_test(tmp_path))
    try:
        product = pipe.db.create_product("Tin")
        image = np.full((90, 70, 3), (160, 168, 176), np.uint8)
        image[25:65, 20:50] = (30, 40, 210)
        pipe._store_view(int(product["id"]), "Tin", image, "training", dedupe=False, write_shot=True)
        # One photo, three extra rotations, plus brightness and small-tilt copies.
        assert pipe.matcher.vector_count >= 4
        saved = pipe.db.get_product(int(product["id"]))
        assert saved is not None
        assert int(saved["shot_count"]) == 1
    finally:
        pipe.stop()


def test_leave_one_out_sets_a_false_accept_cutoff():
    matcher = Matcher(center=False)
    rng = np.random.RandomState(0)
    for _ in range(6):
        matcher.add(1, "A", np.array([1.0, 0.0, 0.0], np.float32) + rng.normal(0, 0.02, 3).astype(np.float32))
        matcher.add(2, "B", np.array([0.0, 1.0, 0.0], np.float32) + rng.normal(0, 0.02, 3).astype(np.float32))
    report = matcher.leave_one_out(0.05)
    assert report["ready"] is True
    assert 0.0 < report["cutoff"] < 1.0
    assert report["target_far"] == 0.05


def test_gpu_runtime_pins_the_pascal_cudnn():
    text = Path("scripts/Install-GpuRuntime.ps1").read_text(encoding="utf-8")
    for pin in (
        "onnxruntime-gpu==1.22.0",
        "nvidia-cudnn-cu12==9.10.2.21",
        "nvidia-cublas-cu12==12.9.2.10",
        "nvidia-cuda-runtime-cu12==12.9.79",
        "nvidia-cufft-cu12==11.4.1.4",
        "nvidia-curand-cu12==10.3.10.19",
        "nvidia-cuda-nvrtc-cu12==12.9.86",
        "nvidia-nvjitlink-cu12==12.9.86",
    ):
        assert pin in text
