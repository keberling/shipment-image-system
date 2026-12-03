"""Stable-state change detection.

The heavy recognizer runs once per new object, after the hand is gone and the
picture has stopped moving. A hand, an arm, or a large fast change produces
no item. The new item is the difference between this settled picture and the
previous settled picture, inside the box.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from sis.detect import DetectConfig, signature


@dataclass
class SceneEvent:
    kind: str  # item_added | item_removed
    bbox: tuple[int, int, int, int]
    area_ratio: float
    mask: np.ndarray  # uint8 working-size mask, 255 on the component


def _ratio(a: np.ndarray, b: np.ndarray, pixel: float) -> float:
    delta = np.abs(a.astype(np.int16) - b.astype(np.int16)).mean(axis=2)
    return float((delta > pixel).mean())


def _mask(a: np.ndarray, b: np.ndarray, pixel: float) -> np.ndarray:
    delta = np.abs(a.astype(np.int16) - b.astype(np.int16)).mean(axis=2)
    mask = (delta > pixel).astype(np.uint8) * 255
    kernel = np.ones((3, 3), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    return cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)


def _blobs(mask: np.ndarray, min_area: float, max_area: float) -> list[tuple[int, int, int, int, float, np.ndarray]]:
    total = float(mask.shape[0] * mask.shape[1]) or 1.0
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    found = []
    for label in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[label])
        ratio = area / total
        if ratio < min_area or ratio > max_area:
            continue
        component = np.zeros_like(mask)
        component[labels == label] = 255
        found.append((x, y, w, h, ratio, component))
    found.sort(key=lambda item: item[4], reverse=True)
    return found


class StableScene:
    def __init__(self, config: DetectConfig | None = None) -> None:
        self.config = config or DetectConfig()
        self.phase = "waiting"
        self._prev = None
        self._stable = None
        self._empty = None
        self._count = 0
        self._reported = False

    def reset(self, bgr: np.ndarray) -> None:
        sig = signature(bgr, (self.config.width, self.config.height))
        self._prev = sig
        self._stable = sig.copy()
        self._empty = sig.copy()
        self._count = 0
        self._reported = True
        self.phase = "watching"

    def update(self, bgr: np.ndarray, hand: bool) -> list[SceneEvent]:
        sig = signature(bgr, (self.config.width, self.config.height))
        if self._stable is None or self._prev is None:
            self.reset(bgr)
            return []
        changed = _ratio(sig, self._prev, self.config.motion_pixel)
        self._prev = sig
        # A hand, or a large sudden change (an arm sweeping through), blocks logging.
        if hand or changed >= 0.22:
            self._count = 0
            self._reported = False
            self.phase = "hand" if hand or changed >= 0.22 else "motion"
            if changed >= 0.22 and not hand:
                self.phase = "hand"
            return []
        if changed >= self.config.motion_ratio:
            self._count = 0
            self._reported = False
            self.phase = "motion"
            return []
        self._count += 1
        if self._count < self.config.settle_frames:
            self.phase = "settling"
            return []
        if self._reported:
            self.phase = "watching"
            return []
        self._reported = True
        self.phase = "analyzing"
        events = self._events(sig, self._stable)
        self._stable = sig.copy()
        self.phase = "watching"
        return events

    def foreground(self, bgr: np.ndarray) -> list[SceneEvent]:
        """Objects relative to the empty box, not relative to the last change."""
        if self._empty is None or bgr is None or bgr.size == 0:
            return []
        current = signature(bgr, (self.config.width, self.config.height))
        mask = _mask(current, self._empty, self.config.obj_pixel)
        events = []
        for x, y, w, h, ratio, component in _blobs(mask, self.config.min_area, self.config.max_area):
            events.append(SceneEvent("item_added", (x, y, w, h), ratio, component))
        return events

    def _events(self, current: np.ndarray, previous: np.ndarray) -> list[SceneEvent]:
        added = _mask(current, previous, self.config.obj_pixel)
        # Pixels that were foreground and went back toward the previous picture
        # are the same mask; a removal is a blob in the previous-vs-current mask
        # whose current patch matches the older side. We treat each blob as added
        # when the current frame is the one that differs, which is both directions.
        # Split by which side is closer to the running stable "occupied" brightness:
        # the new pixels are where current differs. Removals use the same mask but
        # we label a blob removed when its box was occupied before and is empty now.
        events: list[SceneEvent] = []
        for x, y, w, h, ratio, component in _blobs(added, self.config.min_area, self.config.max_area):
            before = previous[y : y + h, x : x + w]
            after = current[y : y + h, x : x + w]
            # More edges after the change means something was put in. Fewer edges
            # means something was taken out and the plain carton is showing again.
            e_before = float(cv2.Laplacian(before[:, :, 0], cv2.CV_32F).var()) if before.size else 0.0
            e_after = float(cv2.Laplacian(after[:, :, 0], cv2.CV_32F).var()) if after.size else 0.0
            kind = "item_removed" if e_before > e_after * 1.35 else "item_added"
            events.append(SceneEvent(kind, (x, y, w, h), ratio, component))
        return events


def suppress_background(image: np.ndarray, mask_small: np.ndarray) -> np.ndarray:
    """Keep the item sharp and blur everything outside its mask."""
    if image is None or image.size == 0:
        return image
    height, width = image.shape[:2]
    mask = cv2.resize(mask_small, (width, height), interpolation=cv2.INTER_NEAREST)
    if mask.max() == 0:
        return image
    blurred = cv2.GaussianBlur(image, (0, 0), 11)
    out = blurred
    keep = mask > 0
    out = out.copy()
    out[keep] = image[keep]
    ys, xs = np.where(keep)
    if len(xs) < 10:
        return out
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    pad_x = int(0.06 * (x1 - x0)) + 2
    pad_y = int(0.06 * (y1 - y0)) + 2
    x0 = max(0, x0 - pad_x)
    y0 = max(0, y0 - pad_y)
    x1 = min(width, x1 + pad_x)
    y1 = min(height, y1 + pad_y)
    return out[y0:y1, x0:x1].copy()
