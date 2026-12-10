"""Optional background removal.

U2-Netp (the small rembg model, about 4 MB) takes about 175 ms on this CPU,
which is over the recognition budget, so the live path does not use it on CPU.
On a CUDA or DirectML session whose own probe is under 80 ms, Accurate mode
turns it on. Otherwise the tight crop is the mask.
"""

from __future__ import annotations

import time
from pathlib import Path

import cv2
import numpy as np

from sis.preprocess import tight_product
from sis.providers import open_session

try:
    import onnxruntime as ort
except ImportError:  # pragma: no cover
    ort = None


class Segmenter:
    def __init__(self, model_path: Path, threads: int = 2) -> None:
        self.model_path = Path(model_path)
        self.session = None
        self.input_name = ""
        self.provider = "CPU"
        self.note = "Background removal model is not downloaded. Using a tight crop."
        self.model_name = "tight crop"
        self.latency_ms = 0.0
        self.enabled = False
        if not self.model_path.is_file() or ort is None:
            return
        try:
            self.session, self.provider, note = open_session(self.model_path, threads)
            self.input_name = self.session.get_inputs()[0].name
            if note:
                self.note = note
        except Exception as exc:
            self.session = None
            self.note = str(exc)
            return
        sample = np.full((180, 240, 3), 140, np.uint8)
        started = time.perf_counter()
        self._run(sample)
        self.latency_ms = (time.perf_counter() - started) * 1000.0
        # The placeholder above must not survive a successful load. open_session
        # returns an empty note when CUDA stays on, and a non-empty string is
        # what left the UI saying the file was missing.
        if self.provider != "CPU" and self.latency_ms < 80.0:
            self.enabled = True
            self.model_name = "U2-Netp"
            self.note = f"Background removal is on ({self.provider}, {self.latency_ms:.0f} ms)."
        else:
            self.model_name = "tight crop"
            self.note = (
                f"U2-Netp is loaded on {self.provider} at {self.latency_ms:.0f} ms. "
                "The live path keeps the tight crop so one item stays under 150 ms. "
                "A GPU whose probe is under 80 ms turns background removal on."
            )

    def isolate(self, bgr: np.ndarray) -> np.ndarray:
        if not self.enabled or self.session is None or bgr is None or bgr.size == 0:
            return tight_product(bgr)
        started = time.perf_counter()
        mask = self._run(bgr)
        self.latency_ms = (time.perf_counter() - started) * 1000.0
        if mask is None:
            return tight_product(bgr)
        foreground = mask > 0.45
        fraction = float(foreground.mean())
        if fraction < 0.04 or fraction > 0.96:
            return tight_product(bgr)
        border = np.median(np.concatenate([bgr[0], bgr[-1]], axis=0).astype(np.float32), axis=0)
        out = bgr.copy()
        out[~foreground] = np.clip(border, 0, 255).astype(np.uint8)
        return tight_product(out)

    def _run(self, bgr: np.ndarray) -> np.ndarray | None:
        if self.session is None:
            return None
        height, width = bgr.shape[:2]
        image = cv2.resize(bgr, (320, 320), interpolation=cv2.INTER_AREA)
        rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        tensor = np.transpose(rgb, (2, 0, 1))[None]
        output = self.session.run(None, {self.input_name: tensor})[0]
        small = np.asarray(output)[0, 0]
        return cv2.resize(small.astype(np.float32), (width, height))
