"""Hands in the box.

The palm model is MediaPipe's BlazePalm (Apache-2.0), the 192x192 ONNX from
OpenCV Zoo, about 4 MB. It runs on CUDA when that provider is really there,
otherwise on CPU (about 5 ms here).

A drawn or gloved hand may not fire the neural net. The fallback is not skin
color by itself: a skin-colored region counts only when it also touches the
edge of the picture and is large enough to be an arm coming into the box.
A tan label sitting in the middle does not.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from sis.providers import open_session

try:
    import onnxruntime as ort
except ImportError:  # pragma: no cover
    ort = None


def palm_anchors(size: int = 192) -> np.ndarray:
    """SSD anchors for the 192px MediaPipe palm detector. 2016 of them."""
    anchors = []
    for stride in (8, 16, 16, 16):
        grid = size // stride
        for y in range(grid):
            for x in range(grid):
                cx = (x + 0.5) * stride / size
                cy = (y + 0.5) * stride / size
                anchors.append((cx, cy))
                anchors.append((cx, cy))
    return np.asarray(anchors, dtype=np.float32)


@dataclass
class HandHit:
    x0: int
    y0: int
    x1: int
    y1: int
    score: float
    source: str

    def box(self) -> tuple[int, int, int, int]:
        return (self.x0, self.y0, self.x1, self.y1)


def _nms(hits: list[HandHit], iou: float = 0.3) -> list[HandHit]:
    if not hits:
        return []
    boxes = [[h.x0, h.y0, h.x1 - h.x0, h.y1 - h.y0] for h in hits]
    scores = [float(h.score) for h in hits]
    keep = cv2.dnn.NMSBoxes(boxes, scores, 0.01, iou)
    if keep is None or len(keep) == 0:
        return hits[:1]
    flat = np.array(keep).reshape(-1)
    return [hits[int(i)] for i in flat]


def skin_fraction(bgr: np.ndarray) -> float:
    """Share of the picture that is skin-colored. Cardboard is outside this range."""
    if bgr is None or bgr.size == 0 or bgr.ndim != 3:
        return 0.0
    ycrcb = cv2.cvtColor(bgr, cv2.COLOR_BGR2YCrCb)
    skin = cv2.inRange(ycrcb, (0, 145, 77), (255, 180, 114))
    return float((skin > 0).mean())


def border_arm_boxes(bgr: np.ndarray) -> list[HandHit]:
    """An arm entering from the edge. Skin color alone is not enough."""
    if bgr is None or bgr.size == 0 or bgr.ndim != 3:
        return []
    height, width = bgr.shape[:2]
    ycrcb = cv2.cvtColor(bgr, cv2.COLOR_BGR2YCrCb)
    # Cr high and Cb low. Cardboard sits near Cr 139 / Cb 116 and must not count.
    skin = cv2.inRange(ycrcb, (0, 145, 77), (255, 180, 114))
    kernel = np.ones((5, 5), np.uint8)
    skin = cv2.morphologyEx(skin, cv2.MORPH_OPEN, kernel)
    skin = cv2.morphologyEx(skin, cv2.MORPH_CLOSE, np.ones((11, 11), np.uint8))
    count, _labels, stats, _centroids = cv2.connectedComponentsWithStats(skin, 8)
    area_img = float(height * width)
    hits = []
    for index in range(1, count):
        x, y, bw, bh, area = (int(v) for v in stats[index])
        if area < 0.035 * area_img or area > 0.55 * area_img:
            continue
        if bw < 24 or bh < 24:
            continue
        touches = x <= 2 or y <= 2 or (x + bw) >= width - 2 or (y + bh) >= height - 2
        if not touches:
            continue
        hits.append(HandHit(x, y, x + bw, y + bh, 0.55, "arm"))
    return hits


def covers_item(hits: list[HandHit], item_xyxy: tuple[float, float, float, float], min_ratio: float = 0.12) -> bool:
    ix0, iy0, ix1, iy1 = item_xyxy
    item_area = max(1.0, (ix1 - ix0) * (iy1 - iy0))
    for hit in hits:
        x0 = max(hit.x0, ix0)
        y0 = max(hit.y0, iy0)
        x1 = min(hit.x1, ix1)
        y1 = min(hit.y1, iy1)
        if x1 <= x0 or y1 <= y0:
            continue
        if ((x1 - x0) * (y1 - y0)) / item_area >= min_ratio:
            return True
    return False


class HandFinder:
    def __init__(self, model_path: Path, threads: int = 2) -> None:
        self.model_path = Path(model_path)
        self.session = None
        self.input_name = ""
        self.provider = "CPU"
        self.note = ""
        self.latency_ms = 0.0
        self.anchors = palm_anchors()
        self.model_name = "border arm fallback"
        if self.model_path.is_file() and ort is not None:
            try:
                self.session, self.provider, self.note = open_session(self.model_path, threads)
                self.input_name = self.session.get_inputs()[0].name
                self.model_name = "MediaPipe palm + arm check"
            except Exception as exc:
                self.session = None
                self.note = str(exc)
                self.provider = "CPU"

    def detect(self, bgr: np.ndarray) -> list[HandHit]:
        started = time.perf_counter()
        hits: list[HandHit] = []
        if self.session is not None and bgr is not None and bgr.size:
            hits.extend(self._palm(bgr))
        hits.extend(border_arm_boxes(bgr))
        merged = _nms(hits)
        self.latency_ms = (time.perf_counter() - started) * 1000.0
        return merged

    def _palm(self, bgr: np.ndarray) -> list[HandHit]:
        assert self.session is not None
        height, width = bgr.shape[:2]
        scale = min(192.0 / height, 192.0 / width)
        resized = cv2.resize(bgr, (max(1, int(width * scale)), max(1, int(height * scale))))
        pad_h = 192 - resized.shape[0]
        pad_w = 192 - resized.shape[1]
        top, left = pad_h // 2, pad_w // 2
        canvas = cv2.copyMakeBorder(
            resized,
            top,
            pad_h - top,
            left,
            pad_w - left,
            cv2.BORDER_CONSTANT,
            value=(0, 0, 0),
        )
        rgb = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        blob = rgb[None, :, :, :]
        regress, scores = self.session.run(None, {self.input_name: blob})
        score = 1.0 / (1.0 + np.exp(-scores[0, :, 0].astype(np.float64)))
        keep = score >= 0.5
        if not np.any(keep):
            return []
        box_delta = regress[0, :, 0:4]
        cxy = box_delta[:, :2] / 192.0
        wh = box_delta[:, 2:4] / 192.0
        side = float(max(width, height))
        xy1 = (cxy - wh / 2.0 + self.anchors) * side
        xy2 = (cxy + wh / 2.0 + self.anchors) * side
        bias_x = (left / scale) if scale else 0.0
        bias_y = (top / scale) if scale else 0.0
        xy1 = xy1 - np.array([bias_x, bias_y])
        xy2 = xy2 - np.array([bias_x, bias_y])
        hits = []
        for index in np.where(keep)[0]:
            x0 = int(np.clip(xy1[index, 0], 0, width - 1))
            y0 = int(np.clip(xy1[index, 1], 0, height - 1))
            x1 = int(np.clip(xy2[index, 0], 0, width))
            y1 = int(np.clip(xy2[index, 1], 0, height))
            if x1 - x0 < 8 or y1 - y0 < 8:
                continue
            hits.append(HandHit(x0, y0, x1, y1, float(score[index]), "palm"))
        return hits
