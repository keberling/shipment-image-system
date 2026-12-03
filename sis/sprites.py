"""Synthetic products and a top-down packing station.

The demo camera has no webcam. These drawings are deterministic: the same
product name always looks the same, so a shot taken in Training matches a
shot placed during Packing. They are not photographs. Real cartons are more
distinctive than this; the pictures exist so the flow can be tried on a
machine with no camera.
"""

from __future__ import annotations

import hashlib
import math

import cv2
import numpy as np

FRAME_W = 640
FRAME_H = 480
# Inside of the carton, in full-frame pixels: x, y, w, h.
BOX = (90, 70, 460, 340)
DEFAULT_ROI = {
    "x": BOX[0] / FRAME_W,
    "y": BOX[1] / FRAME_H,
    "w": BOX[2] / FRAME_W,
    "h": BOX[3] / FRAME_H,
}

# Where successive items land so they don't cover each other.
SLOTS = [(120, 96), (360, 108), (150, 248), (370, 252)]

SAMPLE_PRODUCTS = [
    "Northline Amber Jar",
    "Northline Navy Mailer",
    "Cedar Tea Tin",
    "Cedar Soap Bar",
    "Harbor Red Bottle",
]

# Guided capture order. Angle is listed twice because a second tilt is worth it.
SIDES: list[tuple[str, str]] = [
    ("top", "Lay it flat. Top facing the camera, inside the box."),
    ("bottom", "Flip it. Show the bottom."),
    ("front", "Stand it so the front label faces the camera."),
    ("back", "Rotate it. Show the back."),
    ("left", "Show the left side."),
    ("right", "Show the right side."),
    ("angle", "Tilt it about 30 degrees and hold still."),
    ("angle", "Tilt it the other way."),
]

_PRESETS: dict[str, dict] = {
    "Northline Amber Jar": {"base": (30, 140, 220), "accent": (250, 250, 250), "shape": "bottle"},
    "Northline Navy Mailer": {"base": (150, 60, 25), "accent": (240, 230, 210), "shape": "mailer"},
    "Cedar Tea Tin": {"base": (55, 120, 70), "accent": (230, 230, 200), "shape": "tin"},
    "Cedar Soap Bar": {"base": (50, 105, 60), "accent": (210, 200, 160), "shape": "rect"},
    "Harbor Red Bottle": {"base": (35, 35, 190), "accent": (30, 200, 230), "shape": "bottle"},
}

_SHAPES = {
    "bottle": (150, 240),
    "tin": (200, 200),
    "mailer": (260, 170),
    "rect": (220, 140),
    "pouch": (180, 210),
}

_VIEW_PLAN: list[tuple[str, float, float]] = [
    ("top", 0.90, 0),
    ("top", 1.10, 0),
    ("bottom", 0.90, 0),
    ("bottom", 1.10, 0),
    ("front", 0.85, 0),
    ("front", 1.00, 0),
    ("front", 1.15, 0),
    ("front", 1.00, -12),
    ("front", 1.00, 12),
    ("back", 0.90, 0),
    ("back", 1.10, 0),
    ("left", 1.00, 0),
    ("right", 1.00, 0),
    ("angle", 1.00, -8),
    ("angle", 1.00, 8),
    ("angle", 0.90, 16),
]


def _seed(name: str) -> int:
    return int(hashlib.sha256(name.encode("utf-8")).hexdigest()[:8], 16)


def appearance(name: str) -> dict:
    if name in _PRESETS:
        return dict(_PRESETS[name])
    rng = np.random.RandomState(_seed(name))
    shapes = ["rect", "bottle", "tin", "mailer", "pouch"]
    return {
        "base": tuple(int(v) for v in rng.randint(25, 210, size=3)),
        "accent": tuple(int(v) for v in rng.randint(40, 250, size=3)),
        "shape": shapes[int(rng.randint(0, len(shapes)))],
    }


def _color(bgr: tuple[int, int, int], light: float) -> tuple[int, int, int]:
    return tuple(int(max(0, min(255, round(channel * light)))) for channel in bgr)


def render_product(name: str, side: str = "front", light: float = 1.0, angle: float = 0.0) -> np.ndarray:
    """Tight product crop. This is what gets embedded."""
    spec = appearance(name)
    width, height = _SHAPES.get(spec["shape"], (200, 160))
    if side in ("left", "right"):
        width = max(48, int(width * 0.42))
    base = _color(spec["base"], light)
    accent = _color(spec["accent"], light)
    image = np.full((height, width, 3), base, np.uint8)
    edge = tuple(max(0, channel - 45) for channel in base)
    cv2.rectangle(image, (1, 1), (width - 2, height - 2), edge, 3)
    label = name.split()[-1][:10].upper()
    if side in ("front", "angle"):
        cv2.rectangle(
            image,
            (int(width * 0.12), int(height * 0.30)),
            (int(width * 0.88), int(height * 0.82)),
            accent,
            -1,
        )
        cv2.putText(
            image,
            label,
            (max(4, int(width * 0.14)), int(height * 0.66)),
            cv2.FONT_HERSHEY_SIMPLEX,
            max(0.4, min(1.0, width / 280)),
            (20, 20, 20),
            2,
            cv2.LINE_AA,
        )
        shape = spec["shape"]
        if shape == "bottle":
            cv2.circle(image, (width // 2, int(height * 0.42)), max(8, width // 9), (25, 25, 25), -1)
        elif shape == "tin":
            cv2.ellipse(
                image,
                (width // 2, int(height * 0.46)),
                (max(6, width // 8), max(4, height // 14)),
                30,
                0,
                360,
                (25, 90, 40),
                -1,
            )
        elif shape == "mailer":
            cv2.line(image, (int(width * 0.15), int(height * 0.22)), (int(width * 0.85), int(height * 0.22)), accent, 4)
            for index in range(6):
                x0 = int(width * 0.18) + index * int(width * 0.10)
                cv2.rectangle(image, (x0, int(height * 0.36)), (x0 + 4, int(height * 0.50)), (20, 20, 20), -1)
        elif shape == "rect":
            for index in range(4):
                y0 = int(height * 0.40) + index * 8
                cv2.line(image, (int(width * 0.18), y0), (int(width * 0.78), y0 + 4), (40, 40, 40), 2)
        else:
            points = np.array(
                [
                    [width // 2, int(height * 0.36)],
                    [int(width * 0.66), int(height * 0.50)],
                    [width // 2, int(height * 0.62)],
                    [int(width * 0.34), int(height * 0.50)],
                ],
                np.int32,
            )
            cv2.fillPoly(image, [points], (20, 20, 20))
    elif side == "back":
        rng = np.random.RandomState(_seed(name) ^ 0xB0B)
        x = int(width * 0.12)
        for _ in range(16):
            bar = int(rng.randint(1, 5))
            cv2.rectangle(image, (x, int(height * 0.32)), (min(width - 2, x + bar), int(height * 0.70)), (15, 15, 15), -1)
            x += bar + 3
            if x >= width - 8:
                break
        cv2.putText(image, label[:6], (int(width * 0.15), int(height * 0.86)), cv2.FONT_HERSHEY_SIMPLEX, 0.4, accent, 1, cv2.LINE_AA)
    elif side == "top":
        cv2.ellipse(
            image,
            (width // 2, height // 2),
            (max(8, width // 3), max(6, height // 4)),
            0,
            0,
            360,
            accent,
            -1,
        )
        cv2.putText(image, label[:4], (int(width * 0.28), int(height * 0.55)), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (20, 20, 20), 1, cv2.LINE_AA)
    elif side == "bottom":
        cv2.putText(
            image,
            "LOT-" + label[:4],
            (int(width * 0.08), int(height * 0.55)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.4,
            (15, 15, 15),
            1,
            cv2.LINE_AA,
        )
        cv2.rectangle(image, (int(width * 0.10), int(height * 0.65)), (int(width * 0.90), int(height * 0.80)), (30, 30, 30), 1)
    elif side == "left":
        cv2.rectangle(image, (0, 0), (max(8, width // 3), height - 1), accent, -1)
    else:
        cv2.rectangle(image, (width - max(8, width // 3), 0), (width - 1, height - 1), accent, -1)

    if abs(angle) > 0.1:
        matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1.0)
        image = cv2.warpAffine(image, matrix, (width, height), borderValue=base)
    return image


def iter_training_views(name: str):
    for side, light, angle in _VIEW_PLAN:
        yield render_product(name, side, light, angle)


def render_unknown(kind: str = "hazard") -> np.ndarray:
    if kind == "magenta":
        image = np.zeros((180, 160, 3), np.uint8)
        image[:] = (200, 0, 200)
        cv2.rectangle(image, (20, 30), (140, 150), (0, 255, 255), -1)
        cv2.circle(image, (80, 90), 22, (0, 0, 0), -1)
        return image
    image = np.zeros((140, 220, 3), np.uint8)
    image[:] = (0, 220, 255)
    for x in range(0, 220, 18):
        cv2.line(image, (x, 0), (x - 50, 140), (0, 0, 0), 5)
    return image


def render_station() -> np.ndarray:
    """Top-down bench: dark table, open kraft carton, soft inner shadow."""
    rng = np.random.RandomState(1)
    image = np.full((FRAME_H, FRAME_W, 3), (48, 46, 42), np.uint8)
    x, y, w, h = BOX
    # Outer wall, then the floor of the carton.
    cv2.rectangle(image, (x - 18, y - 16), (x + w + 18, y + h + 16), (120, 148, 168), -1)
    cv2.rectangle(image, (x, y), (x + w, y + h), (158, 182, 198), -1)
    cv2.rectangle(image, (x, y), (x + w, y + h), (110, 132, 150), 10)
    noise = rng.randint(-7, 8, size=image.shape).astype(np.int16)
    image = np.clip(image.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    return image


def paste(canvas: np.ndarray, sprite: np.ndarray, x: int, y: int) -> np.ndarray:
    out = canvas
    sh, sw = sprite.shape[:2]
    # Soft contact shadow, clipped to the frame.
    sx0, sy0 = x + 6, y + sh - 4
    sx1, sy1 = min(out.shape[1], x + sw + 10), min(out.shape[0], y + sh + 10)
    if sx0 < sx1 and sy0 < sy1 and sx0 >= 0 and sy0 >= 0:
        shadow = out[sy0:sy1, sx0:sx1].astype(np.int16) - 28
        out[sy0:sy1, sx0:sx1] = np.clip(shadow, 0, 255).astype(np.uint8)
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(out.shape[1], x + sw), min(out.shape[0], y + sh)
    if x0 >= x1 or y0 >= y1:
        return out
    out[y0:y1, x0:x1] = sprite[y0 - y : y0 - y + (y1 - y0), x0 - x : x0 - x + (x1 - x0)]
    return out


def fit_sprite(sprite: np.ndarray, max_w: int = 170, max_h: int = 150) -> np.ndarray:
    height, width = sprite.shape[:2]
    scale = min(max_w / width, max_h / height, 1.0)
    if scale >= 0.999:
        return sprite
    return cv2.resize(sprite, (max(1, int(width * scale)), max(1, int(height * scale))), interpolation=cv2.INTER_AREA)


def observed_crop(sprite: np.ndarray, slot: tuple[int, int] = (200, 140)) -> np.ndarray:
    """Paste a product into the empty carton and return the window a detector would keep.

    Training shots and live crops then live in the same kind of picture: the
    product, a few pixels of cardboard, and the contact shadow.
    """
    canvas = render_station()
    fitted = fit_sprite(sprite)
    x, y = slot
    paste(canvas, fitted, x, y)
    height, width = fitted.shape[:2]
    pad = 10
    x0 = max(0, x - pad)
    y0 = max(0, y - pad)
    x1 = min(canvas.shape[1], x + width + pad)
    y1 = min(canvas.shape[0], y + height + pad + 12)
    return canvas[y0:y1, x0:x1].copy()


def compose(sprites: list[np.ndarray], base: np.ndarray | None = None) -> np.ndarray:
    canvas = render_station() if base is None else base.copy()
    for index, sprite in enumerate(sprites):
        fitted = fit_sprite(sprite)
        x, y = SLOTS[index % len(SLOTS)]
        paste(canvas, fitted, x, y)
    return canvas


def draw_hand(frame: np.ndarray, t: float) -> np.ndarray:
    """A forearm entering from the top of the frame. t is 0 (just in) to 1 (deep)."""
    out = frame.copy()
    height, width = out.shape[:2]
    cy = int(-20 + t * (height * 0.62))
    cx = width // 2 + int(24 * math.sin(t * 2.4))
    skin = (180, 196, 224)
    arm = (165, 184, 214)
    y_arm = max(0, cy)
    cv2.rectangle(out, (cx - 34, 0), (cx + 34, y_arm), arm, -1)
    cv2.ellipse(out, (cx, cy), (118, 146), 0, 0, 360, skin, -1)
    cv2.circle(out, (cx - 48, cy + 18), 20, (190, 206, 230), -1)
    cv2.circle(out, (cx + 46, cy + 24), 16, (190, 206, 230), -1)
    return out


def transition(before: np.ndarray, after: np.ndarray, hold: int = 12) -> list[np.ndarray]:
    """Hand sweeps in over the old scene and leaves over the new one, then holds."""
    frames: list[np.ndarray] = []
    for t in (0.18, 0.42, 0.70, 0.95):
        frames.append(draw_hand(before, t))
    for t in (0.85, 0.50, 0.22):
        frames.append(draw_hand(after, t))
    frames.extend([after.copy() for _ in range(hold)])
    return frames


def side_prompt(shot_index: int) -> tuple[str, str]:
    if shot_index < len(SIDES):
        side, text = SIDES[shot_index]
        return side, text
    return "angle", "Turn it a little further and hold still. Different light is useful too."
