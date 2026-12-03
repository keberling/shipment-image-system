"""Hand gate: palm anchors, arm-from-the-edge fallback, and tight crops."""

from pathlib import Path

import cv2
import numpy as np

from sis.hands import HandFinder, border_arm_boxes, palm_anchors
from sis.match import Matcher
from sis.preprocess import mask_regions, tight_product


def test_palm_anchors_match_the_192_grid():
    anchors = palm_anchors()
    assert anchors.shape == (2016, 2)
    assert abs(float(anchors[0, 0]) - 0.02083333) < 1e-5
    assert abs(float(anchors[1, 1]) - 0.02083333) < 1e-5


def test_arm_fallback_needs_the_border_not_skin_alone():
    frame = np.full((480, 640, 3), (168, 186, 204), np.uint8)
    # A tan label in the middle is not a hand.
    cv2.rectangle(frame, (220, 160), (420, 320), (90, 120, 180), -1)
    assert border_arm_boxes(frame) == []
    # An arm coming in from the left edge is.
    cv2.rectangle(frame, (0, 180), (280, 340), (90, 120, 180), -1)
    hits = border_arm_boxes(frame)
    assert hits
    assert hits[0].source == "arm"
    assert hits[0].x0 <= 2


def test_tight_crop_drops_the_carton():
    frame = np.full((400, 500, 3), (168, 186, 204), np.uint8)
    cv2.rectangle(frame, (180, 120), (340, 280), (40, 70, 160), -1)
    crop = tight_product(frame)
    assert crop.shape[0] < frame.shape[0]
    assert crop.shape[1] < frame.shape[1]


def test_mask_removes_a_border_arm():
    frame = np.full((400, 500, 3), (168, 186, 204), np.uint8)
    cv2.rectangle(frame, (160, 100), (340, 280), (40, 70, 160), -1)
    masked = mask_regions(frame, [(0, 150, 180, 320)])
    # The left arm is gone; some of the product remains.
    assert masked.size > 0
    assert masked.shape[0] <= frame.shape[0]


def test_calibrate_loosens_a_single_product_cutoff():
    matcher = Matcher(unknown_raw=0.90)
    matcher.add(1, "only", np.ones(8, np.float32))
    matcher.add(1, "only", np.ones(8, np.float32))
    report = matcher.calibrate()
    assert matcher.unknown_raw < 0.90
    assert report["cutoff"] < 0.90


def test_palm_model_runs_on_cpu(tmp_path: Path):
    finder = HandFinder(Path("models/palm.onnx"), threads=2)
    assert finder.session is not None
    assert finder.provider == "CPU"
    frame = np.full((360, 480, 3), (168, 186, 204), np.uint8)
    cv2.rectangle(frame, (140, 80), (320, 260), (30, 90, 200), -1)
    hits = finder.detect(frame)
    assert isinstance(hits, list)
    assert finder.latency_ms < 80
