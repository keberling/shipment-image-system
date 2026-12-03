"""Per-stage latency for the packing loop, plus a separation check.

Run from the repo root:

    python scripts/benchmark.py

Recognition is the sum of change detection, embedding, and nearest-neighbor
match. The budget is 100 ms on CPU after the item has already settled.
"""

from __future__ import annotations

import platform
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sis.config import Settings
from sis.detect import ChangeDetector, DetectConfig
from sis.embed import Embedder, classic_embed
from sis.match import Matcher
from sis.sprites import iter_training_views, render_product, render_station, render_unknown


def percentile(values: list[float], pct: float) -> float:
    return float(np.percentile(np.asarray(values, dtype=np.float64), pct))


def stats(name: str, values: list[float]) -> str:
    return (
        f"{name:<22} n={len(values):<4}  "
        f"mean {np.mean(values):6.2f} ms   "
        f"p50 {percentile(values, 50):6.2f}   "
        f"p95 {percentile(values, 95):6.2f}"
    )


def main() -> None:
    settings = Settings.from_env()
    cpu = platform.processor() or platform.machine()
    print("Shipment Image System — latency benchmark")
    print(f"python {platform.python_version()}  ·  {cpu}")

    embedder = Embedder(settings.model_path, settings.classic_weight, settings.ort_threads)
    print(f"embedder: {embedder.model_name}  backend={embedder.backend}  dim={embedder.dim}  threads={settings.ort_threads}")

    detector = ChangeDetector(DetectConfig(settle_frames=settings.settle_frames))
    empty = render_station()
    detector.start(empty)
    # Warm, then time a mix of still frames and a placement.
    for _ in range(10):
        detector.update(empty)
    detect_ms: list[float] = []
    frame = empty
    for index in range(300):
        if index == 40:
            frame = render_station()
            sprite = render_product("Harbor Red Bottle", "front", 1.0, 0)
            frame[120:120 + sprite.shape[0], 160:160 + sprite.shape[1]] = sprite
        started = time.perf_counter()
        detector.update(frame)
        detect_ms.append((time.perf_counter() - started) * 1000.0)

    crop = render_product("Harbor Red Bottle", "front", 1.0, 0)
    for _ in range(5):
        embedder.embed(crop)
        classic_embed(crop)
    embed_ms: list[float] = []
    classic_ms: list[float] = []
    for _ in range(40):
        started = time.perf_counter()
        embedder.embed(crop)
        embed_ms.append((time.perf_counter() - started) * 1000.0)
        started = time.perf_counter()
        classic_embed(crop)
        classic_ms.append((time.perf_counter() - started) * 1000.0)

    rng = np.random.default_rng(0)
    matcher = Matcher()
    for product_id in range(30):
        anchor = rng.normal(size=embedder.dim).astype(np.float32)
        for _ in range(20):
            matcher.add(product_id, f"P{product_id}", anchor + 0.02 * rng.normal(size=embedder.dim))
    query = matcher._vectors[0][0]
    for _ in range(5):
        matcher.match(query)
    match_ms: list[float] = []
    for _ in range(200):
        started = time.perf_counter()
        matcher.match(query)
        match_ms.append((time.perf_counter() - started) * 1000.0)

    print()
    print(stats("change detection", detect_ms))
    print(stats("embedding (fused)", embed_ms))
    print(stats("embedding (classic)", classic_ms))
    print(stats(f"match ({matcher.vector_count} vec)", match_ms))
    total = float(np.mean(detect_ms) + np.mean(embed_ms) + np.mean(match_ms))
    p95 = percentile(detect_ms, 95) + percentile(embed_ms, 95) + percentile(match_ms, 95)
    budget = 100.0
    print()
    print(f"recognition mean {total:.2f} ms   p95-sum {p95:.2f} ms   budget {budget:.0f} ms   {'PASS' if p95 < budget else 'FAIL'}")

    print()
    print("separation on held-out front views (light 0.93, angle 5°)")
    names = ["Northline Amber Jar", "Northline Navy Mailer", "Cedar Tea Tin", "Cedar Soap Bar", "Harbor Red Bottle"]
    gallery = Matcher(
        unknown=settings.unknown_threshold,
        unknown_raw=settings.unknown_threshold_raw,
        low_score=settings.low_score,
        low_margin=settings.low_margin,
    )
    for index, name in enumerate(names, start=1):
        for view in iter_training_views(name):
            gallery.add(index, name, embedder.embed(view))
    correct = 0
    for index, name in enumerate(names, start=1):
        result = gallery.match(embedder.embed(render_product(name, "front", 0.93, 5)))
        ok = result.product_id == index
        correct += int(ok)
        print(
            f"  {'OK' if ok else 'BAD'} {name:<24} {result.status:<16} "
            f"score {result.score:.3f}  margin {result.margin:.3f}  as {result.name}"
        )
    stranger = gallery.match(embedder.embed(render_unknown("hazard")))
    print(f"  unknown hazard             {stranger.status:<16} score {stranger.score:.3f}")
    print(f"catalog {gallery.product_count} products, {gallery.vector_count} views, {correct}/{len(names)} held-out fronts ranked first")


if __name__ == "__main__":
    main()
