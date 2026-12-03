"""Camera listing uses V4L2 on Linux and does not require a plugged-in webcam."""

import sys

import cv2

from sis.camera import backend_name, capture_backend, list_cameras


def test_linux_backend_is_v4l2():
    if not sys.platform.startswith("linux"):
        return
    assert capture_backend() == cv2.CAP_V4L2
    assert backend_name(capture_backend()) == "v4l2"


def test_windows_backend_constant_is_directshow():
    assert backend_name(cv2.CAP_DSHOW) == "dshow"


def test_list_cameras_returns_records():
    found = list_cameras()
    assert isinstance(found, list)
    for camera in found:
        assert {"index", "name", "backend", "ok"} <= set(camera)
        assert camera["backend"] == "v4l2"
