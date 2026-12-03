"""Crops and light tweaks shared by training and packing.

Training used to save whatever was inside the box, including the hand.
Packing embeds the tight new object. These helpers make both sides use the
same kind of picture: the product, with the hand painted out when it is still
touching the item.
"""

from __future__ import annotations

import cv2
import numpy as np


def tight_product(bgr: np.ndarray) -> np.ndarray:
    """Crop to the region that is not the border color (the carton)."""
    if bgr is None or bgr.size == 0 or bgr.ndim != 3:
        return bgr
    height, width = bgr.shape[:2]
    if height < 16 or width < 16:
        return bgr
    border = np.concatenate(
        [bgr[0, :, :], bgr[-1, :, :], bgr[:, 0, :], bgr[:, -1, :]],
        axis=0,
    ).astype(np.float32)
    median = np.median(border, axis=0)
    diff = np.abs(bgr.astype(np.float32) - median).sum(axis=2)
    mask = diff > 42.0
    mask[:2, :] = False
    mask[-2:, :] = False
    mask[:, :2] = False
    mask[:, -2:] = False
    ys, xs = np.where(mask)
    if len(xs) < 30:
        return bgr
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    pad_x = int(0.04 * (x1 - x0))
    pad_y = int(0.04 * (y1 - y0))
    x0 = max(0, x0 - pad_x)
    y0 = max(0, y0 - pad_y)
    x1 = min(width, x1 + pad_x)
    y1 = min(height, y1 + pad_y)
    area = (x1 - x0) * (y1 - y0)
    if area > 0.92 * height * width or area < 0.02 * height * width:
        return bgr
    return bgr[y0:y1, x0:x1].copy()


def mask_regions(bgr: np.ndarray, boxes: list[tuple[int, int, int, int]]) -> np.ndarray:
    """Replace skin-colored pixels inside each hand box, then tighten.

    The box is only a hint. Painting the whole rectangle would erase the
    package the hand is holding. Skin color is used here only inside a box
    that a hand detector already marked.
    """
    if bgr is None or bgr.size == 0 or not boxes:
        return tight_product(bgr)
    out = bgr.copy()
    height, width = out.shape[:2]
    ycrcb = cv2.cvtColor(out, cv2.COLOR_BGR2YCrCb)
    skin = cv2.inRange(ycrcb, (0, 145, 77), (255, 180, 114))
    border = np.median(np.concatenate([out[0], out[-1]], axis=0).astype(np.float32), axis=0)
    fill = np.clip(border, 0, 255).astype(np.uint8)
    for x0, y0, x1, y1 in boxes:
        bw = max(1, x1 - x0)
        bh = max(1, y1 - y0)
        x0 = max(0, x0 - int(bw * 0.06))
        y0 = max(0, y0 - int(bh * 0.06))
        x1 = min(width, x1 + int(bw * 0.06))
        y1 = min(height, y1 + int(bh * 0.06))
        if x1 <= x0 or y1 <= y0:
            continue
        patch = out[y0:y1, x0:x1]
        patch[skin[y0:y1, x0:x1] > 0] = fill
    return tight_product(out)


def augment_views(bgr: np.ndarray) -> list[np.ndarray]:
    """A few brightness and tilt copies. Not counted as extra photos."""
    if bgr is None or bgr.size == 0:
        return []
    views = []
    for gain in (0.84, 1.16):
        views.append(np.clip(bgr.astype(np.float32) * gain, 0, 255).astype(np.uint8))
    height, width = bgr.shape[:2]
    center = (width / 2.0, height / 2.0)
    for angle in (7.0, -7.0):
        matrix = cv2.getRotationMatrix2D(center, angle, 1.0)
        views.append(cv2.warpAffine(bgr, matrix, (width, height), borderMode=cv2.BORDER_REPLICATE))
    return views


def query_views(bgr: np.ndarray) -> list[np.ndarray]:
    """The stored crop, plus a slightly tighter center, for the match."""
    tight = tight_product(bgr)
    views = [tight]
    height, width = tight.shape[:2]
    if min(height, width) > 48:
        y0, y1 = int(height * 0.08), int(height * 0.92)
        x0, x1 = int(width * 0.08), int(width * 0.92)
        if y1 > y0 and x1 > x0:
            views.append(tight[y0:y1, x0:x1])
    return views
