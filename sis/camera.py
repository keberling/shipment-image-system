"""Frame sources: webcam, a video file, an image folder, or the built-in demo."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

import cv2
import numpy as np

from sis.procutil import no_window
from sis.sprites import render_station

# Camera enumeration opens devices and, on Windows, may start PowerShell.
# Cache it. The state poll must never call list_cameras.
_CAMERA_TTL = 120.0
_CAMERA_CACHE: dict[tuple, tuple[float, list]] = {}


class FrameSource:
    kind = "base"

    def read(self) -> np.ndarray | None:
        raise NotImplementedError

    def close(self) -> None:
        return None


class SyntheticSource(FrameSource):
    """Holds a still picture, or plays a queued list of frames once."""

    kind = "synthetic"
    backend = "demo"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._queue: deque[np.ndarray] = deque()
        self._hold = render_station()

    def read(self) -> np.ndarray:
        with self._lock:
            if self._queue:
                frame = self._queue.popleft()
                if not self._queue:
                    self._hold = frame
                return frame.copy()
            return self._hold.copy()

    def play(self, frames: list[np.ndarray]) -> None:
        with self._lock:
            self._queue = deque(frame.copy() for frame in frames)
            if frames:
                self._hold = frames[-1].copy()

    def set_hold(self, frame: np.ndarray) -> None:
        with self._lock:
            self._queue.clear()
            self._hold = frame.copy()

    def pending(self) -> int:
        with self._lock:
            return len(self._queue)


RES_ORDER = {
    "auto": [(3840, 2160), (2560, 1440), (1920, 1080), (1280, 720)],
    "4k": [(3840, 2160), (2560, 1440), (1920, 1080)],
    "1440": [(2560, 1440), (1920, 1080), (1280, 720)],
    "1080": [(1920, 1080), (1280, 720)],
    "720": [(1280, 720)],
}


def apply_capture_format(cap: cv2.VideoCapture, preference: str) -> tuple[int, int, str]:
    """Ask for MJPG at 4K, then step down. Preview is downscaled later.

    DirectShow often ignores a size the camera does not offer. The returned
    pair is what the driver actually selected. Embeddings use a crop of this
    frame, not the 160x120 motion image, so a 4K frame does not make matching
    slower by itself. Decoding 4K MJPG is the cost; pick 1440 or 1080 if the
    preview stutters.
    """
    fourcc = cv2.VideoWriter_fourcc(*"MJPG")
    cap.set(cv2.CAP_PROP_FOURCC, fourcc)
    order = RES_ORDER.get(preference, RES_ORDER["auto"])
    chosen = (0, 0)
    for width, height in order:
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        cap.set(cv2.CAP_PROP_FPS, 30)
        actual_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        actual_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        chosen = (actual_w, actual_h)
        if actual_w >= int(width * 0.9) and actual_h >= int(height * 0.9):
            break
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return chosen[0], chosen[1], "MJPG"


class WebcamSource(FrameSource):
    kind = "webcam"

    def __init__(self, index: int = 0, resolution: str = "auto") -> None:
        self.index = index
        self.resolution = resolution if resolution in RES_ORDER else "auto"
        api = capture_backend()
        self.backend = backend_name(api)
        self.cap = cv2.VideoCapture(index, api)
        # Some Windows cameras only show up through Media Foundation.
        # DirectShow is tried first, which is what the kiosk is set up for.
        msmf = getattr(cv2, "CAP_MSMF", None)
        if not self.cap.isOpened() and sys.platform == "win32" and msmf is not None and api != msmf:
            self.cap.release()
            self.cap = cv2.VideoCapture(index, msmf)
            if self.cap.isOpened():
                self.backend = "msmf"
        if not self.cap.isOpened() and api != cv2.CAP_ANY and sys.platform != "win32":
            self.cap.release()
            self.cap = cv2.VideoCapture(index)
            self.backend = "default"
        self.width, self.height, self.pixel_format = apply_capture_format(self.cap, self.resolution)
        # Autofocus hunting looks like motion and delays every placement.
        self.cap.set(cv2.CAP_PROP_AUTOFOCUS, 0)

    def read(self) -> np.ndarray | None:
        if not self.cap.isOpened():
            return None
        ok, frame = self.cap.read()
        if not ok or frame is None:
            return None
        return frame

    def close(self) -> None:
        self.cap.release()


class FolderSource(FrameSource):
    """Plays images in a folder, one per read(), then holds the last."""

    kind = "folder"

    def __init__(self, path: str) -> None:
        folder = Path(path)
        exts = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
        self.paths = sorted(p for p in folder.iterdir() if p.suffix.lower() in exts) if folder.is_dir() else []
        self.index = 0
        self._hold: np.ndarray | None = None

    def read(self) -> np.ndarray | None:
        if not self.paths:
            return self._hold.copy() if self._hold is not None else None
        if self.index >= len(self.paths):
            return self._hold.copy() if self._hold is not None else None
        frame = cv2.imread(str(self.paths[self.index]))
        self.index += 1
        if frame is None:
            return self.read()
        self._hold = frame
        return frame.copy()


class VideoSource(FrameSource):
    kind = "video"

    def __init__(self, path: str) -> None:
        self.path = path
        self.cap = cv2.VideoCapture(path)

    def read(self) -> np.ndarray | None:
        if not self.cap.isOpened():
            return None
        ok, frame = self.cap.read()
        if not ok or frame is None:
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = self.cap.read()
            if not ok or frame is None:
                return None
        return frame

    def close(self) -> None:
        self.cap.release()


def capture_backend() -> int:
    """DirectShow on Windows, V4L2 on Linux."""
    if sys.platform == "win32":
        return int(cv2.CAP_DSHOW)
    if sys.platform.startswith("linux"):
        return int(cv2.CAP_V4L2)
    return int(cv2.CAP_ANY)


def backend_name(api: int) -> str:
    if api == int(cv2.CAP_DSHOW):
        return "dshow"
    if api == int(cv2.CAP_V4L2):
        return "v4l2"
    msmf = getattr(cv2, "CAP_MSMF", None)
    if msmf is not None and api == int(msmf):
        return "msmf"
    return "default"


def webcam_devices() -> list[int]:
    if not sys.platform.startswith("linux"):
        return []
    devices = []
    dev = Path("/dev")
    if not dev.exists():
        return []
    for node in sorted(dev.glob("video*")):
        suffix = node.name.replace("video", "")
        if suffix.isdigit():
            devices.append(int(suffix))
    return devices


def _linux_camera_name(index: int) -> str:
    path = Path(f"/sys/class/video4linux/video{index}/name")
    try:
        name = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        name = ""
    return name or f"Camera {index}"


def _probe(index: int, api: int) -> bool:
    cap = None
    try:
        cap = cv2.VideoCapture(index, api)
        if not cap.isOpened():
            return False
        ok, frame = cap.read()
        return bool(ok and frame is not None and getattr(frame, "size", 0) > 0)
    except Exception:
        return False
    finally:
        if cap is not None:
            cap.release()


def _windows_friendly_names() -> list[str]:
    """Best-effort camera names. DirectShow index order is what the app opens."""
    try:
        from pygrabber.dshow_graph import FilterGraph  # type: ignore

        return [str(name) for name in FilterGraph().get_input_devices()]
    except Exception:
        pass
    try:
        script = (
            "Get-CimInstance Win32_PnPEntity | "
            "Where-Object { $_.PNPClass -eq 'Camera' -or $_.PNPClass -eq 'Image' } | "
            "Select-Object -ExpandProperty Name"
        )
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", script],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
            **no_window(),
        )
        names = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
        return names
    except Exception:
        return []


def list_cameras(active_index: int | None = None, active_ok: bool = False) -> list[dict]:
    """Cameras the operator can pick. Does not steal the camera already in use.

    Cached for two minutes. Not called from /api/state.
    """
    key = (active_index, bool(active_ok), sys.platform)
    cached = _CAMERA_CACHE.get(key)
    now = time.monotonic()
    if cached is not None and now - cached[0] < _CAMERA_TTL:
        return cached[1]
    if sys.platform == "win32":
        found = _list_windows(active_index, active_ok)
    elif sys.platform.startswith("linux"):
        found = _list_linux(active_index, active_ok)
    else:
        found = _list_probed(capture_backend(), 6, active_index, active_ok)
    _CAMERA_CACHE[key] = (now, found)
    return found


def _list_linux(active_index: int | None, active_ok: bool) -> list[dict]:
    found = []
    for index in webcam_devices():
        name = _linux_camera_name(index)
        # Metadata nodes on UVC webcams are not pictures.
        if "metadata" in name.lower():
            found.append({"index": index, "name": name, "backend": "v4l2", "ok": False})
            continue
        if active_index == index and active_ok:
            ok = True
        else:
            ok = _probe(index, cv2.CAP_V4L2)
        found.append({"index": index, "name": name, "backend": "v4l2", "ok": ok})
    return found


def _list_windows(active_index: int | None, active_ok: bool) -> list[dict]:
    names = _windows_friendly_names()
    found = []
    misses = 0
    for index in range(8):
        backend = "dshow"
        if active_index == index and active_ok:
            ok = True
        else:
            ok = _probe(index, cv2.CAP_DSHOW)
            if not ok:
                msmf = getattr(cv2, "CAP_MSMF", None)
                if msmf is not None and _probe(index, msmf):
                    ok = True
                    backend = "msmf"
        if ok or active_index == index:
            misses = 0
            name = names[index] if index < len(names) else f"Camera {index}"
            found.append({"index": index, "name": name, "backend": backend, "ok": ok})
        else:
            misses += 1
            if misses >= 2 and index >= 1:
                break
    return found


def _list_probed(api: int, limit: int, active_index: int | None, active_ok: bool) -> list[dict]:
    found = []
    name = backend_name(api)
    for index in range(limit):
        ok = True if active_index == index and active_ok else _probe(index, api)
        if ok:
            found.append({"index": index, "name": f"Camera {index}", "backend": name, "ok": True})
    return found


def _probe_webcam(index: int, timeout: float = 8.0) -> bool:
    """Open DirectShow in a child process. A driver crash there does not kill the station."""
    code = (
        "import sys,cv2\n"
        "index=int(sys.argv[1])\n"
        "cap=cv2.VideoCapture(index, cv2.CAP_DSHOW)\n"
        "ok=cap.isOpened()\n"
        "got=False\n"
        "if ok:\n"
        "    got, frame=cap.read()\n"
        "    got=bool(got) and frame is not None\n"
        "cap.release()\n"
        "sys.exit(0 if got else 1)\n"
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-c", code, str(index)],
            timeout=timeout,
            capture_output=True,
            check=False,
            **no_window(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def open_source(kind: str, path: str | None = None, index: int = 0, resolution: str = "auto") -> FrameSource:
    requested = kind
    if kind == "auto":
        if sys.platform.startswith("linux"):
            kind = "webcam" if webcam_devices() else "synthetic"
        else:
            kind = "webcam"
    if kind == "webcam":
        if sys.platform == "win32" and not _probe_webcam(index):
            raise RuntimeError(
                f"Camera {index} did not open through DirectShow. "
                "The station is still running. Plug the webcam in and pick it under Cameras, or use the demo pictures."
            )
        try:
            source = WebcamSource(index, resolution=resolution)
            frame = source.read()
        except Exception as exc:
            raise RuntimeError(
                f"Camera {index} failed ({exc}). The station is still running. Use the demo pictures."
            ) from exc
        if frame is None:
            source.close()
            if requested == "auto":
                return SyntheticSource()
            raise RuntimeError(
                f"Camera {index} did not return a frame. Check the USB cable, or use the demo feed."
            )
        return source
    if kind == "folder":
        if not path:
            raise RuntimeError("An image folder path is required.")
        return FolderSource(path)
    if kind == "video":
        if not path:
            raise RuntimeError("A video path is required.")
        return VideoSource(path)
    if kind == "synthetic":
        return SyntheticSource()
    raise RuntimeError(f"Unknown camera kind '{kind}'.")
