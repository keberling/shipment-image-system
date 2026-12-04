"""The live view is a sharp JPEG, encoded only when the browser has caught up."""

from pathlib import Path

import cv2
import numpy as np

from sis.camera import encode_preview, exposure_auto_value, fourcc_text, preview_target_width
from sis.config import Settings
from sis.pipeline import Pipeline
from sis.camera import WebcamSource


def test_preview_defaults_to_1920_and_does_not_upscale():
    frame = np.zeros((2160, 3840, 3), np.uint8)
    jpeg, width = encode_preview(frame, 1920, 88)
    image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    assert width == 1920
    assert image.shape[1] == 1920
    assert image.shape[0] == 1080
    assert preview_target_width(3840, 800) == 1920
    assert preview_target_width(3840, 2560) == 2560
    assert preview_target_width(1280, 4000) == 1280


def test_encoder_skips_a_frame_while_the_client_is_behind(tmp_path: Path):
    pipe = Pipeline(Settings.for_test(tmp_path))
    try:
        first = np.zeros((480, 800, 3), np.uint8)
        pipe._publish_preview(first)
        assert pipe.preview_encoded_width == 800
        stale = pipe.preview_jpeg
        pipe._preview_running = True
        pipe._preview_inflight = True
        pipe._publish_preview(np.full((480, 800, 3), 255, np.uint8))
        assert pipe._encode_latest(force=False) is False
        assert pipe.preview_jpeg == stale
        pipe.note_preview_served()
        assert pipe._encode_latest(force=False) is True
        assert pipe.preview_jpeg != stale
    finally:
        pipe.stop()


def test_state_reports_capture_and_inspect_is_full_frame(tmp_path: Path):
    pipe = Pipeline(Settings.for_test(tmp_path))
    try:
        state = pipe.public_state()
        assert state["capture"]["pixel_format"] == "demo"
        assert state["capture"]["preview_quality"] == 88
        still = pipe.inspect_jpeg()
        image = cv2.imdecode(np.frombuffer(still, np.uint8), cv2.IMREAD_COLOR)
        frame = pipe.latest_frame
        assert frame is not None
        assert image.shape[1] == frame.shape[1]
        assert image.shape[0] == frame.shape[0]
    finally:
        pipe.stop()


def test_lock_freezes_focus_exposure_and_white_balance():
    class Cap:
        def __init__(self):
            self.values = {}

        def get(self, key):
            return self.values.get(key, -1)

        def set(self, key, value):
            self.values[key] = value
            return True

    camera = WebcamSource.__new__(WebcamSource)
    camera.cap = Cap()
    camera.focus = 40
    camera.exposure = -6
    camera.white_balance = 4500
    camera.autofocus = True
    camera.auto_exposure = True
    camera.auto_wb = True
    camera.locked = False
    camera.lock_settings(True)
    assert camera.locked is True
    assert camera.autofocus is False
    assert camera.auto_exposure is False
    assert camera.auto_wb is False
    assert camera.cap.values[cv2.CAP_PROP_AUTOFOCUS] == 0
    assert camera.cap.values[cv2.CAP_PROP_FOCUS] == 40
    assert camera.cap.values[cv2.CAP_PROP_EXPOSURE] == -6
    assert camera.cap.values[cv2.CAP_PROP_WB_TEMPERATURE] == 4500
    assert camera.cap.values[cv2.CAP_PROP_AUTO_EXPOSURE] == exposure_auto_value(False)
    assert fourcc_text(cv2.VideoWriter_fourcc(*"MJPG")) == "MJPG"
    assert exposure_auto_value(True, "win32") == 0.75
    assert exposure_auto_value(False, "win32") == 0.25
    assert exposure_auto_value(True, "linux") == 3.0
