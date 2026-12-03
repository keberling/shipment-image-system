"""What is in the box right now.

Each physical item is one instance. Putting it back uses the same instance
(re-added). A second copy is a new instance only when the count really goes up.
Something sitting on top marks the lower item covered, not removed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


def _iou(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    x0, y0 = max(ax, bx), max(ay, by)
    x1, y1 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    inter = max(0, x1 - x0) * max(0, y1 - y0)
    union = aw * ah + bw * bh - inter
    if union <= 0:
        return 0.0
    return inter / union


def _center(box: tuple[int, int, int, int]) -> tuple[float, float]:
    return (box[0] + box[2] / 2.0, box[1] + box[3] / 2.0)


def _dist(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    ax, ay = _center(a)
    bx, by = _center(b)
    return ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5


def _cosine(a: np.ndarray | None, b: np.ndarray | None) -> float | None:
    if a is None or b is None:
        return None
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom < 1e-8:
        return None
    return float(np.dot(a, b) / denom)


@dataclass
class Sighting:
    bbox: tuple[int, int, int, int]
    product_id: int | None
    name: str
    score: float = 0.0
    margin: float = 0.0
    verified: bool = False
    vector: np.ndarray | None = None
    crop_path: str | None = None


@dataclass
class Track:
    id: int
    product_id: int | None
    name: str
    score: float
    margin: float
    verified: bool
    bbox: tuple[int, int, int, int]
    state: str  # in_box | covered | removed
    vector: np.ndarray | None = None
    crop_path: str | None = None


@dataclass
class InventoryEvent:
    type: str  # added | removed | readded | moved | covered | uncovered
    instance_id: int
    name: str
    product_id: int | None
    score: float
    margin: float
    verified: bool
    bbox: tuple[int, int, int, int]


@dataclass
class Inventory:
    tracks: list[Track] = field(default_factory=list)
    _next: int = 1

    def present(self) -> list[Track]:
        return [track for track in self.tracks if track.state in ("in_box", "covered")]

    def counts(self) -> dict[str, int]:
        totals: dict[str, int] = {}
        for track in self.present():
            totals[track.name] = totals.get(track.name, 0) + 1
        return totals

    def reconcile(self, sights: list[Sighting]) -> list[InventoryEvent]:
        live = [track for track in self.tracks if track.state in ("in_box", "covered")]
        matched_s: set[int] = set()
        matched_t: set[int] = set()
        pairs: list[tuple[int, int]] = []
        candidates = []
        for si, sight in enumerate(sights):
            for ti, track in enumerate(live):
                if sight.product_id != track.product_id:
                    continue
                overlap = _iou(sight.bbox, track.bbox)
                if overlap >= 0.25:
                    candidates.append((overlap, -_dist(sight.bbox, track.bbox), si, ti))
        candidates.sort(reverse=True)
        for _overlap, _neg, si, ti in candidates:
            if si in matched_s or ti in matched_t:
                continue
            matched_s.add(si)
            matched_t.add(ti)
            pairs.append((si, ti))

        # Same product, one sight and one track left: it moved, even across the box.
        by_s: dict[int | None, list[int]] = {}
        by_t: dict[int | None, list[int]] = {}
        for si in range(len(sights)):
            if si not in matched_s:
                by_s.setdefault(sights[si].product_id, []).append(si)
        for ti, track in enumerate(live):
            if ti not in matched_t:
                by_t.setdefault(track.product_id, []).append(ti)
        for key in set(by_s) | set(by_t):
            left_s = by_s.get(key, [])
            left_t = by_t.get(key, [])
            if len(left_s) == 1 and len(left_t) == 1:
                si, ti = left_s[0], left_t[0]
                if _same_appearance(sights[si], live[ti]):
                    matched_s.add(si)
                    matched_t.add(ti)
                    pairs.append((si, ti))

        events: list[InventoryEvent] = []
        for si, ti in pairs:
            sight = sights[si]
            track = live[ti]
            moved = _dist(sight.bbox, track.bbox) > 12
            was = track.state
            track.bbox = sight.bbox
            track.score = sight.score
            track.margin = sight.margin
            track.verified = sight.verified
            track.name = sight.name
            if sight.vector is not None:
                track.vector = sight.vector
            track.state = "in_box"
            if was == "covered":
                events.append(_event("uncovered", track))
            elif moved:
                events.append(_event("moved", track))

        unmatched_sights = [sights[i] for i in range(len(sights)) if i not in matched_s]
        unmatched_tracks = [live[i] for i in range(len(live)) if i not in matched_t]
        covered_ids: set[int] = set()
        for track in unmatched_tracks:
            sitting_on = any(
                sight.product_id != track.product_id and _iou(sight.bbox, track.bbox) >= 0.2
                for sight in unmatched_sights
            )
            if sitting_on and track.state != "removed":
                track.state = "covered"
                covered_ids.add(track.id)
                events.append(_event("covered", track))
            else:
                track.state = "removed"
                events.append(_event("removed", track))

        for sight in unmatched_sights:
            restored = self._take_removed(sight)
            if restored is not None:
                restored.bbox = sight.bbox
                restored.crop_path = sight.crop_path or restored.crop_path
                restored.score = sight.score
                restored.margin = sight.margin
                restored.verified = sight.verified
                restored.name = sight.name
                restored.state = "in_box"
                if sight.vector is not None:
                    restored.vector = sight.vector
                events.append(_event("readded", restored))
            else:
                track = Track(
                    id=self._next,
                    product_id=sight.product_id,
                    name=sight.name,
                    score=sight.score,
                    margin=sight.margin,
                    verified=sight.verified,
                    bbox=sight.bbox,
                    state="in_box",
                    vector=sight.vector,
                    crop_path=sight.crop_path,
                )
                self._next += 1
                self.tracks.append(track)
                events.append(_event("added", track))
        return events

    def mark_removed(self, instance_id: int) -> InventoryEvent | None:
        track = self._get(instance_id)
        if track is None or track.state == "removed":
            return None
        track.state = "removed"
        return _event("removed", track)

    def delete(self, instance_id: int) -> bool:
        before = len(self.tracks)
        self.tracks = [track for track in self.tracks if track.id != instance_id]
        return len(self.tracks) != before

    def reassign(self, instance_id: int, product_id: int, name: str) -> InventoryEvent | None:
        track = self._get(instance_id)
        if track is None:
            return None
        track.product_id = product_id
        track.name = name
        track.verified = True
        return _event("readded", track)

    def _take_removed(self, sight: Sighting) -> Track | None:
        removed = [track for track in self.tracks if track.state == "removed" and track.product_id == sight.product_id]
        removed = [track for track in removed if _same_appearance(sight, track)]
        if not removed:
            return None
        return removed[-1]

    def _get(self, instance_id: int) -> Track | None:
        for track in self.tracks:
            if track.id == instance_id:
                return track
        return None


def _same_appearance(sight: Sighting, track: Track) -> bool:
    score = _cosine(sight.vector, track.vector)
    if score is None:
        return True
    return score >= 0.72


def _event(kind: str, track: Track) -> InventoryEvent:
    return InventoryEvent(
        kind,
        track.id,
        track.name,
        track.product_id,
        track.score,
        track.margin,
        track.verified,
        track.bbox,
    )
