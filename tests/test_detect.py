"""Change detection: hands leave, items stay, exposure gain is not an item."""

import numpy as np

from sis.detect import ChangeDetector, DetectConfig, SettleWatcher


def cfg(**overrides) -> DetectConfig:
    base = dict(
        width=100,
        height=80,
        settle_frames=3,
        motion_pixel=8.0,
        motion_ratio=0.02,
        obj_pixel=10.0,
        min_area=0.02,
        max_area=0.55,
        hand_area=0.16,
        border_px=1,
        disturb_area=0.70,
    )
    base.update(overrides)
    return DetectConfig(**base)


def blank(color=(190, 200, 210)) -> np.ndarray:
    rng = np.random.default_rng(0)
    image = np.zeros((80, 100, 3), np.uint8)
    image[:] = color
    noise = rng.integers(-3, 4, size=image.shape, dtype=np.int16)
    return np.clip(image.astype(np.int16) + noise, 0, 255).astype(np.uint8)


def paint(image: np.ndarray, x: int, y: int, w: int, h: int, color) -> np.ndarray:
    out = image.copy()
    out[y : y + h, x : x + w] = color
    return out


def settle(detector: ChangeDetector, frame: np.ndarray, calm: int = 3):
    events = list(detector.update(frame))
    for _ in range(calm):
        events.extend(detector.update(frame))
    return events


def test_identical_frames_do_not_fire():
    detector = ChangeDetector(cfg())
    empty = blank()
    detector.start(empty)
    for _ in range(8):
        assert detector.update(empty) == []
    assert detector.phase == "watching"


def test_small_noise_is_not_motion():
    detector = ChangeDetector(cfg())
    empty = blank()
    detector.start(empty)
    rng = np.random.default_rng(1)
    noisy = np.clip(empty.astype(np.int16) + rng.integers(-4, 5, empty.shape), 0, 255).astype(np.uint8)
    assert detector.update(noisy) == []


def test_placed_object_is_one_item():
    detector = ChangeDetector(cfg())
    empty = blank()
    detector.start(empty)
    obj = paint(empty, 22, 24, 30, 28, (30, 40, 210))
    events = settle(detector, obj, calm=3)
    added = [event for event in events if event.kind == "item_added"]
    assert len(added) == 1, [(event.kind, round(event.area_ratio, 3)) for event in events]
    # Holding still does not log it again.
    assert detector.update(obj) == []
    assert detector.update(obj) == []


def test_second_object_is_separate():
    detector = ChangeDetector(cfg())
    empty = blank()
    detector.start(empty)
    first = paint(empty, 10, 20, 24, 22, (20, 40, 200))
    assert any(event.kind == "item_added" for event in settle(detector, first))
    second = paint(first, 60, 40, 26, 24, (180, 140, 20))
    events = settle(detector, second)
    added = [event for event in events if event.kind == "item_added"]
    assert len(added) == 1


def test_hand_that_enters_and_leaves_is_not_an_item():
    detector = ChangeDetector(cfg())
    empty = blank()
    detector.start(empty)
    # A large shape hanging off the top edge, then gone.
    hand_a = paint(empty, 5, 0, 90, 50, (170, 190, 220))
    hand_b = paint(empty, 8, 0, 88, 58, (165, 185, 215))
    assert detector.update(hand_a) == []
    assert detector.update(hand_b) == []
    events = settle(detector, empty, calm=3)
    assert [event.kind for event in events if event.kind == "item_added"] == []


def test_hand_resting_then_leaving_does_not_add_an_item():
    detector = ChangeDetector(cfg())
    empty = blank()
    detector.start(empty)
    hand = paint(empty, 0, 0, 70, 55, (170, 190, 220))
    rested = settle(detector, hand, calm=3)
    assert [event.kind for event in rested] == [] or all(
        event.kind != "item_added" for event in rested
    )
    left = settle(detector, empty, calm=3)
    assert [event for event in left if event.kind == "item_added"] == []


def test_removing_an_item_is_reported():
    detector = ChangeDetector(cfg())
    empty = blank()
    detector.start(empty)
    obj = paint(empty, 22, 24, 30, 28, (30, 40, 210))
    assert any(event.kind == "item_added" for event in settle(detector, obj))
    events = settle(detector, empty, calm=3)
    assert any(event.kind == "item_removed" for event in events)


def test_exposure_gain_is_not_an_item():
    detector = ChangeDetector(cfg())
    empty = blank()
    detector.start(empty)
    bright = np.clip(empty.astype(np.float32) * 1.35, 0, 255).astype(np.uint8)
    events = settle(detector, bright, calm=4)
    assert [event for event in events if event.kind == "item_added"] == [], [
        (event.kind, round(event.area_ratio, 3)) for event in events
    ]


def test_object_under_exposure_gain_still_counts_when_placed():
    detector = ChangeDetector(cfg())
    empty = blank()
    bright = np.clip(empty.astype(np.float32) * 1.25, 0, 255).astype(np.uint8)
    detector.start(bright)
    obj = paint(bright, 22, 24, 30, 28, (30, 40, 210))
    events = settle(detector, obj, calm=3)
    assert any(event.kind == "item_added" for event in events)


def test_settle_watcher_fires_once_per_new_view():
    watcher = SettleWatcher(cfg())
    empty = blank()
    watcher.reset(empty)
    assert watcher.update(empty) is None
    obj = paint(empty, 20, 18, 36, 30, (40, 180, 30))
    assert watcher.update(obj) is None  # motion
    fired = None
    for _ in range(3):
        box = watcher.update(obj)
        if box is not None:
            fired = box
    assert fired is not None
    assert fired[2] > 10 and fired[3] > 10
    assert watcher.update(obj) is None
    # Coming back to the same view does not count as a new shot.
    assert watcher.update(empty) is None
    repeated = None
    for _ in range(4):
        box = watcher.update(obj)
        if box is not None:
            repeated = box
    assert repeated is None
    other = paint(empty, 55, 40, 30, 26, (20, 20, 200))
    assert watcher.update(other) is None
    fired_other = None
    for _ in range(3):
        box = watcher.update(other)
        if box is not None:
            fired_other = box
    assert fired_other is not None
