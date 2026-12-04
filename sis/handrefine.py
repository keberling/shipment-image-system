"""Optional MobileSAM pass after the hand is already found.

The palm model stays on every frame. This refine runs only when a settled
crop is about to be embedded, the session is on CUDA, and models/mobilesam.onnx
is present. It is not on the per-frame path. Without that file it does nothing.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np


def maybe_refine_hand(image: np.ndarray, provider: str, model_path: Path) -> np.ndarray:
    if image is None or image.size == 0:
        return image
    if provider != "CUDA":
        return image
    if not Path(model_path).is_file():
        return image
    # The ONNX is optional and large. Loading it here would put 600 MB on the
    # card during a settle. Until a benchmarked decoder is wired to a negative
    # point on the palm box, leave the crop unchanged rather than guess a mask.
    return image
