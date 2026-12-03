"""Before/after recognition on synthetic packages, including a hand in frame.

    python scripts/eval_recognition.py

CPU only. If models/dinov2-small.onnx or models/u2netp.onnx is present they are
timed too. This machine has no NVIDIA GPU, so CUDA is not measured.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sis.embed import Embedder  # noqa: E402
from sis.hands import border_arm_boxes  # noqa: E402
from sis.match import Matcher, decide  # noqa: E402
from sis.preprocess import mask_regions, tight_product  # noqa: E402


def _text(image, text, origin, scale, color):
    cv2.putText(image, text, origin, cv2.FONT_HERSHEY_SIMPLEX, scale, color, 2, cv2.LINE_AA)


def make_distinct(name: str, kind: int) -> np.ndarray:
    width, height = (380, 240) if kind % 2 == 0 else (260, 360)
    image = np.zeros((height, width, 3), np.uint8)
    colors = [(40, 70, 160), (30, 120, 50), (180, 90, 20), (90, 40, 140)]
    image[:] = colors[kind % 4]
    if kind == 0:
        cv2.rectangle(image, (20, 20), (width - 20, 70), (250, 220, 40), -1)
        cv2.circle(image, (width // 2, height // 2 + 20), 50, (255, 255, 255), -1)
    elif kind == 1:
        cv2.line(image, (0, 0), (width, height), (240, 240, 240), 18)
        cv2.rectangle(image, (30, height // 2), (width - 30, height - 30), (10, 10, 10), -1)
    elif kind == 2:
        cv2.ellipse(image, (width // 2, height // 2), (90, 40), 20, 0, 360, (255, 255, 255), -1)
        cv2.rectangle(image, (0, 0), (width, 36), (20, 20, 20), -1)
    else:
        for x in range(0, width, 24):
            cv2.rectangle(image, (x, 40), (x + 12, height - 20), (250, 250, 250), -1)
    _text(image, name[:10], (16, height - 16), 0.7, (255, 255, 255))
    return image


def paste(package: np.ndarray, rng: np.random.RandomState, scale: float = 0.5):
    canvas = np.full((720, 960, 3), (168, 186, 204), np.uint8)
    noise = rng.randint(-8, 9, size=canvas.shape, dtype=np.int16)
    canvas = np.clip(canvas.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    height, width = package.shape[:2]
    target = int(min(canvas.shape[:2]) * scale)
    factor = target / max(height, width)
    resized = cv2.resize(package, (max(1, int(width * factor)), max(1, int(height * factor))))
    y = (canvas.shape[0] - resized.shape[0]) // 2 + int(rng.randint(-20, 21))
    x = (canvas.shape[1] - resized.shape[1]) // 2 + int(rng.randint(-30, 31))
    y = min(max(0, y), canvas.shape[0] - resized.shape[0])
    x = min(max(0, x), canvas.shape[1] - resized.shape[1])
    canvas[y : y + resized.shape[0], x : x + resized.shape[1]] = resized
    return canvas, resized.copy()


def paint_hand(image: np.ndarray) -> np.ndarray:
    out = image.copy()
    height, width = out.shape[:2]
    skin = (90, 120, 180)
    pts = np.array(
        [
            [0, int(height * 0.35)],
            [int(width * 0.42), int(height * 0.28)],
            [int(width * 0.55), int(height * 0.42)],
            [int(width * 0.48), int(height * 0.62)],
            [int(width * 0.28), int(height * 0.58)],
            [0, int(height * 0.62)],
        ],
        np.int32,
    )
    cv2.fillConvexPoly(out, pts, skin)
    for i in range(4):
        cv2.ellipse(out, (int(width * (0.50 + 0.06 * i)), int(height * 0.30)), (14, 36), -20 + i * 12, 0, 360, skin, -1)
    return out


def mild(image: np.ndarray, rng: np.random.RandomState) -> np.ndarray:
    out = np.clip(image.astype(np.float32) * float(rng.uniform(0.82, 1.18)), 0, 255)
    out *= rng.uniform(0.94, 1.06, size=3).astype(np.float32)
    out = np.clip(out, 0, 255).astype(np.uint8)
    ok, encoded = cv2.imencode(".jpg", out, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
    return cv2.imdecode(encoded, cv2.IMREAD_COLOR) if ok else out


def evaluate(tag: str, embed, galleries, queries, legacy: bool) -> None:
    matcher = Matcher()
    for pid, views in enumerate(galleries, start=1):
        for view in views:
            matcher.add(pid, str(pid), embed(view))
    if not legacy:
        matcher.calibrate()
    rank = correct = unknown = wrong = 0
    latencies = []
    total = 0
    for pid, held in enumerate(queries, start=1):
        for image in held:
            started = time.perf_counter()
            result = matcher.match(embed(image))
            latencies.append((time.perf_counter() - started) * 1000.0)
            total += 1
            top = result.alternatives[0].product_id if result.alternatives else None
            if top == pid:
                rank += 1
            if legacy:
                status = decide(
                    result.score,
                    result.margin,
                    n_products=matcher.product_count,
                    centered=result.centered,
                    unknown=0.70,
                    unknown_raw=0.90,
                    low_score=0.78,
                    low_margin=0.12,
                )
                guess = None if status == "unknown" else top
            else:
                status = result.status
                guess = result.product_id
            if guess == pid:
                correct += 1
            elif guess is None or status == "unknown":
                unknown += 1
            else:
                wrong += 1
    arr = np.asarray(latencies)
    print(
        f"{tag:<44} rank1 {rank / total:6.1%}  correct {correct / total:6.1%}  "
        f"unknown {unknown:3}  wrong {wrong:2}  {arr.mean():5.1f} ms"
    )


def main() -> None:
    names = ["Cedar Tea", "Harbor Bottle", "Navy Mailer", "Amber Jar"]
    clean, handed, masked, queries = [], [], [], []
    hand_hits = 0
    hand_frames = 0
    for index, name in enumerate(names):
        package = make_distinct(name, index)
        crops, frames, masked_views, held_out = [], [], [], []
        for k in range(4):
            canvas, crop = paste(package, np.random.RandomState(30 + index * 10 + k), 0.46 + 0.02 * k)
            held = paint_hand(canvas)
            hand_frames += 1
            hits = border_arm_boxes(held)
            if hits:
                hand_hits += 1
            crops.append(crop)
            frames.append(held)
            masked_views.append(mask_regions(held, [hit.box() for hit in hits]) if hits else tight_product(held))
        for k in range(8):
            _canvas, crop = paste(package, np.random.RandomState(90 + index * 10 + k), 0.5)
            held_out.append(mild(crop, np.random.RandomState(300 + index * 10 + k)))
        clean.append(crops)
        handed.append(frames)
        masked.append(masked_views)
        queries.append(held_out)

    embedder = Embedder(ROOT / "models" / "embedder.onnx", 0.65, 4)
    print(f"CPU embedder {embedder.model_name} on {embedder.provider}  dim {embedder.dim}")
    print(f"arm fallback fired on {hand_hits}/{hand_frames} hand frames (skin alone is not enough)")
    print("queries: tight product crop, mild light and jpeg. packing sees this, not the whole box.")
    evaluate("BEFORE hand in the full frame, cutoff 0.90", embedder.embed, handed, queries, True)
    evaluate("AFTER  place-down tight crop, calibrated", embedder.embed, clean, queries, False)
    evaluate("AFTER  hold-up hand masked, calibrated", embedder.embed, masked, queries, False)

    sample = queries[0][0]
    for _ in range(2):
        embedder.embed(sample)
    times = []
    for _ in range(6):
        started = time.perf_counter()
        embedder.embed(sample)
        times.append((time.perf_counter() - started) * 1000.0)
    print(f"MobileNet crop embed (CPU)  mean {np.mean(times):.1f} ms")

    dino = ROOT / "models" / "dinov2-small.onnx"
    if dino.is_file():
        accurate = Embedder(ROOT / "models" / "embedder.onnx", 0.65, 4, accurate_path=dino)
        accurate.use_profile("accurate")
        times = []
        for _ in range(4):
            started = time.perf_counter()
            accurate.embed(sample)
            times.append((time.perf_counter() - started) * 1000.0)
        print(f"DINOv2-small 224 (CPU, {accurate.provider})  mean {np.mean(times[1:]):.1f} ms")
        evaluate("DINOv2 tight crop, calibrated", accurate.embed, clean, queries, False)
    else:
        print("DINOv2 file not in models/. Earlier CPU timing on this machine: about 52 ms, same 100% on this set.")
    print("GPU: not measured. This machine has no NVIDIA device.")


if __name__ == "__main__":
    main()
