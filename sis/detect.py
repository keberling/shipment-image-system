"""Change detection inside the box.

Recognition never runs on every frame. A frame is interesting only after
something moves and then holds still:

* frame-to-frame change means a hand or a placement is in progress
* once the picture settles, new blobs versus the empty-box reference are items
* a blob that touches the edge and is large is treated as a hand or arm
* a blob that covers most of the box is a lighting or scene shift, not an item

The empty reference is an illumination-normalized signature, so a camera
auto-exposure gain does not look like a new object.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass
class DetectConfig:
    width: int = 160
    height: int = 120
    # Pixel difference on the normalized signature (0–255).
    motion_pixel: float = 8.0
    # Fraction of the box that must be changing between frames to call it motion.
    motion_ratio: float = 0.02
    settle_frames: int = 3
    obj_pixel: float = 10.0
    min_area: float = 0.02
    # Larger than this, a blob is not a single product.
    max_area: float = 0.55
    # Touching the box edge and at least this big → hand / arm.
    hand_area: float = 0.16
    border_px: int = 2
    # Almost the whole view changed → lighting or the carton moved.
    disturb_area: float = 0.70


@dataclass
class DetectEvent:
    kind: str  # item_added | item_removed | scene_disturbed
    bbox: tuple[int, int, int, int]  # x, y, w, h in working-image pixels
    area_ratio: float


def signature(bgr: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """Illumination-normalized LAB image at the detector's working size.

    The L channel is divided by a heavy blur so a global gain cancels out.
    A and B keep the color, which is what separates a product from the carton.
    """
    width, height = size
    small = cv2.resize(bgr, (width, height), interpolation=cv2.INTER_AREA)
    lab = cv2.cvtColor(small, cv2.COLOR_BGR2LAB)
    ell, aa, bb = cv2.split(lab)
    sigma = max(4.0, 0.08 * max(width, height))
    bg = cv2.GaussianBlur(ell, (0, 0), sigma)
    bg = np.maximum(bg, 1)
    ell_n = np.clip(ell.astype(np.float32) * 128.0 / bg.astype(np.float32), 0, 255).astype(np.uint8)
    sig = cv2.merge([ell_n, aa, bb])
    return cv2.GaussianBlur(sig, (3, 3), 0)


def _mag(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return np.abs(a.astype(np.int16) - b.astype(np.int16)).mean(axis=2)


def _components(mask: np.ndarray) -> list[tuple[int, int, int, int, float, np.ndarray]]:
    """Return (x, y, w, h, area_ratio, component_mask) for each blob."""
    if mask.dtype != np.uint8:
        mask = mask.astype(np.uint8)
    total = float(mask.shape[0] * mask.shape[1])
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    blobs = []
    for label in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[label])
        if area <= 0:
            continue
        blobs.append((x, y, w, h, area / total, labels == label))
    blobs.sort(key=lambda b: b[4], reverse=True)
    return blobs


def _touches_border(x: int, y: int, w: int, h: int, width: int, height: int, border: int) -> bool:
    return x <= border or y <= border or (x + w) >= width - border or (y + h) >= height - border


def foreground_bbox(
    current: np.ndarray,
    baseline: np.ndarray,
    pixel: float,
    min_area: float,
) -> tuple[int, int, int, int] | None:
    """Tight box around pixels that differ from a baseline signature."""
    mask = _mag(current, baseline) > pixel
    if float(mask.mean()) < min_area:
        return None
    ys, xs = np.nonzero(mask)
    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    return (x0, y0, x1 - x0 + 1, y1 - y0 + 1)


class ChangeDetector:
    """Empty-box reference plus occupancy. Call start() when a box is opened."""

    def __init__(self, cfg: DetectConfig | None = None) -> None:
        self.cfg = cfg or DetectConfig()
        self.phase = "idle"
        self.empty: np.ndarray | None = None
        self.prev: np.ndarray | None = None
        self.occupancy: np.ndarray | None = None
        self.in_motion = False
        self.still = 0

    def start(self, bgr: np.ndarray) -> None:
        sig = signature(bgr, (self.cfg.width, self.cfg.height))
        self.empty = sig
        self.prev = sig
        self.occupancy = np.zeros(sig.shape[:2], dtype=bool)
        self.in_motion = False
        self.still = 0
        self.phase = "watching"

    def rebaseline(self, bgr: np.ndarray) -> None:
        """Treat the current picture as the new empty box. The item log is kept by the caller."""
        self.start(bgr)

    def update(self, bgr: np.ndarray) -> list[DetectEvent]:
        if bgr is None or bgr.size == 0 or self.empty is None or self.occupancy is None:
            self.phase = "idle"
            return []
        sig = signature(bgr, (self.cfg.width, self.cfg.height))
        assert self.prev is not None
        moved = float((_mag(sig, self.prev) > self.cfg.motion_pixel).mean()) >= self.cfg.motion_ratio
        self.prev = sig
        if moved:
            self.in_motion = True
            self.still = 0
            self.phase = "motion"
            return []
        if not self.in_motion:
            self.phase = "watching"
            return []
        self.still += 1
        self.phase = "settling"
        if self.still < self.cfg.settle_frames:
            return []
        self.in_motion = False
        self.still = 0
        self.phase = "watching"
        return self._evaluate(sig)

    def _evaluate(self, sig: np.ndarray) -> list[DetectEvent]:
        assert self.empty is not None and self.occupancy is not None
        cfg = self.cfg
        height, width = sig.shape[:2]
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        raw = (_mag(sig, self.empty) > cfg.obj_pixel).astype(np.uint8)
        raw = cv2.morphologyEx(raw, cv2.MORPH_OPEN, kernel)
        raw = cv2.morphologyEx(raw, cv2.MORPH_CLOSE, kernel)

        grown = cv2.dilate(self.occupancy.astype(np.uint8), kernel)
        added = ((raw == 1) & (grown == 0)).astype(np.uint8)
        shrunk = cv2.erode(raw, kernel)
        removed = (self.occupancy & (shrunk == 0)).astype(np.uint8)

        events: list[DetectEvent] = []
        accepted = np.zeros_like(self.occupancy)
        disturbed = False

        for x, y, w, h, area, comp in _components(added):
            if area < cfg.min_area:
                continue
            border = _touches_border(x, y, w, h, width, height, cfg.border_px)
            if area >= cfg.disturb_area:
                disturbed = True
                continue
            if area > cfg.max_area or (border and area >= cfg.hand_area):
                continue
            self.occupancy[comp] = True
            accepted[comp] = True
            events.append(DetectEvent("item_added", (x, y, w, h), area))

        if disturbed and not events:
            events.append(DetectEvent("scene_disturbed", (0, 0, width, height), float(raw.mean())))
            return events

        for x, y, w, h, area, comp in _components(removed):
            if area < cfg.min_area:
                continue
            # Don't report a removal of pixels we just accepted (morphology edges).
            if np.any(accepted & comp):
                continue
            self.occupancy[comp] = False
            events.append(DetectEvent("item_removed", (x, y, w, h), area))
        return events


class SettleWatcher:
    """Fires once each time the picture moves and then holds on something new.

    Used by training. Unlike ChangeDetector it does not keep an occupancy map:
    the operator replaces the product instead of accumulating items.
    """

    def __init__(self, cfg: DetectConfig | None = None) -> None:
        self.cfg = cfg or DetectConfig()
        self.phase = "idle"
        self.prev: np.ndarray | None = None
        self.last_shot: np.ndarray | None = None
        self.in_motion = False
        self.still = 0

    def reset(self, bgr: np.ndarray | None = None) -> None:
        self.prev = signature(bgr, (self.cfg.width, self.cfg.height)) if bgr is not None else None
        self.last_shot = None if self.prev is None else self.prev.copy()
        self.in_motion = False
        self.still = 0
        self.phase = "watching" if bgr is not None else "idle"

    def update(self, bgr: np.ndarray) -> tuple[int, int, int, int] | None:
        """Return the changed region's box in working pixels, or None."""
        sig = signature(bgr, (self.cfg.width, self.cfg.height))
        if self.prev is None:
            self.prev = sig
            self.last_shot = sig.copy()
            self.phase = "watching"
            return None
        moved = float((_mag(sig, self.prev) > self.cfg.motion_pixel).mean()) >= self.cfg.motion_ratio
        self.prev = sig
        if moved:
            self.in_motion = True
            self.still = 0
            self.phase = "motion"
            return None
        if not self.in_motion:
            self.phase = "watching"
            return None
        self.still += 1
        self.phase = "settling"
        if self.still < self.cfg.settle_frames:
            return None
        self.in_motion = False
        self.still = 0
        self.phase = "watching"
        assert self.last_shot is not None
        box = foreground_bbox(sig, self.last_shot, self.cfg.obj_pixel, self.cfg.min_area)
        self.last_shot = sig.copy()
        return box
