"""Second check before a name is accepted.

An embedding guess is not enough. The same crop has to line up with a saved
photo of that product (SIFT or ORB, RANSAC) or share a decoded barcode / QR.
Otherwise the line stays unknown. A wrong confident name is worse than asking.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np


def _gray(image: np.ndarray) -> np.ndarray:
    if image.ndim == 2:
        return image
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


def _detector():
    if hasattr(cv2, "SIFT_create"):
        return cv2.SIFT_create(), cv2.NORM_L2
    return cv2.ORB_create(nfeatures=800), cv2.NORM_HAMMING


def inlier_count(query: np.ndarray, reference: np.ndarray) -> int:
    if query is None or reference is None or query.size == 0 or reference.size == 0:
        return 0
    detector, norm = _detector()
    keys_q, desc_q = detector.detectAndCompute(_gray(query), None)
    keys_r, desc_r = detector.detectAndCompute(_gray(reference), None)
    if desc_q is None or desc_r is None or len(keys_q) < 8 or len(keys_r) < 8:
        return 0
    if desc_q.dtype != desc_r.dtype:
        return 0
    matcher = cv2.BFMatcher(norm)
    pairs = matcher.knnMatch(desc_q, desc_r, k=2)
    good = []
    for pair in pairs:
        if len(pair) < 2:
            continue
        first, second = pair
        if first.distance < 0.75 * second.distance:
            good.append(first)
    if len(good) < 8:
        return len(good)
    src = np.float32([keys_q[item.queryIdx].pt for item in good])
    dst = np.float32([keys_r[item.trainIdx].pt for item in good])
    _matrix, mask = cv2.findHomography(src, dst, cv2.RANSAC, 5.0)
    if mask is None:
        return 0
    return int(mask.ravel().sum())


def verify_gallery(query: np.ndarray, paths: list[Path], min_inliers: int = 12) -> tuple[bool, int]:
    best = 0
    codes = set(decode_codes(query))
    for path in paths[:8]:
        image = cv2.imread(str(path))
        if image is None:
            continue
        best = max(best, inlier_count(query, image))
        if codes and codes.intersection(decode_codes(image)):
            return True, max(best, min_inliers)
        if best >= min_inliers:
            return True, best
    return best >= min_inliers, best


def decode_codes(image: np.ndarray) -> list[str]:
    found: list[str] = []
    if image is None or image.size == 0:
        return found
    try:
        detector = cv2.QRCodeDetector()
        value, _points, _ = detector.detectAndDecode(image)
        if value:
            found.append(str(value))
    except Exception:
        pass
    barcode = getattr(cv2, "barcode", None)
    detector_cls = getattr(barcode, "BarcodeDetector", None) if barcode is not None else None
    if detector_cls is not None:
        try:
            decoded, _points, _types = detector_cls().detectAndDecode(image)
            if decoded is not None:
                for item in list(decoded):
                    if item:
                        found.append(str(item))
        except Exception:
            pass
    return found


def sharp_enough(image: np.ndarray, minimum: float = 12.0) -> bool:
    if image is None or image.size == 0:
        return False
    gray = _gray(image)
    return float(cv2.Laplacian(gray, cv2.CV_32F).var()) >= minimum
