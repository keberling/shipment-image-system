"""Remove the packing mat before an embedding is computed.

Real crops are mostly the same mat, so the background was deciding the name.
A Lab distance from the empty-box color, then a grey fill and a tight crop,
is the same step for a training shot and for a query.
"""

from __future__ import annotations

import cv2
import numpy as np

from sis.preprocess import tight_product


def _lab_of(bgr: np.ndarray) -> np.ndarray:
    color = np.asarray(bgr, dtype=np.uint8).reshape(1, 1, 3)
    return cv2.cvtColor(color, cv2.COLOR_BGR2LAB).astype(np.float32)[0, 0]


def reference_color(image: np.ndarray) -> np.ndarray:
    """Median BGR of the border, which is the mat when the item is centered."""
    bgr = image
    if bgr.ndim == 2:
        bgr = cv2.cvtColor(bgr, cv2.COLOR_GRAY2BGR)
    band = max(4, min(12, bgr.shape[0] // 10, bgr.shape[1] // 10))
    parts = [
        bgr[:band].reshape(-1, 3),
        bgr[-band:].reshape(-1, 3),
        bgr[:, :band].reshape(-1, 3),
        bgr[:, -band:].reshape(-1, 3),
    ]
    return np.median(np.concatenate(parts, axis=0), axis=0).astype(np.uint8)


def mask_background(image: np.ndarray, reference: np.ndarray | None = None) -> np.ndarray:
    if image is None or image.size == 0:
        return image
    bgr = image if image.ndim == 3 else cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    if reference is None:
        reference = reference_color(bgr)
    ref = np.asarray(reference, dtype=np.uint8).reshape(-1)[:3]
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    dist = np.linalg.norm(lab - _lab_of(ref), axis=2)
    blurred = cv2.medianBlur(np.clip(dist, 0, 255).astype(np.uint8), 5)
    foreground = blurred > 22
    fraction = float(foreground.mean())
    if fraction < 0.03 or fraction > 0.94:
        return bgr
    painted = np.full_like(bgr, 128)
    painted[foreground] = bgr[foreground]
    ys, xs = np.where(foreground)
    if len(xs) == 0:
        return bgr
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    if y1 - y0 < 12 or x1 - x0 < 12:
        return bgr
    return tight_product(painted[y0:y1, x0:x1])
