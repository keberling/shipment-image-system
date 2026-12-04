"""Nearest-view matching.

Each enrolled photo is one vector. A query scores a product by its closest
view, which is what you want when the visible side changes from box to box.

With two or more products the catalog is mean-centered before the dot product.
That removes the component every package shares and widens the gap between a
true view and a lookalike. Thresholds then turn the score into match,
low_confidence, or unknown.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from sis.embed import l2


@dataclass
class Alternative:
    product_id: int
    name: str
    score: float


@dataclass
class MatchResult:
    status: str  # empty | unknown | low_confidence | match
    product_id: int | None
    name: str | None
    score: float
    margin: float
    centered: bool
    alternatives: list[Alternative] = field(default_factory=list)


# A gap this wide means the runner-up is not a real alternative, even if the
# absolute score is only moderate (extra cardboard in the crop pulls it down).
CLEAR_MARGIN = 0.25


def decide(
    score: float,
    margin: float,
    *,
    n_products: int,
    centered: bool,
    unknown: float,
    unknown_raw: float,
    low_score: float,
    low_margin: float,
) -> str:
    if n_products <= 0:
        return "empty"
    cutoff = unknown if centered else unknown_raw
    if score < cutoff:
        return "unknown"
    # A single enrolled product has no rival, so margin is not meaningful.
    if n_products >= 2 and margin < low_margin:
        return "low_confidence"
    if score < low_score and not (n_products >= 2 and margin >= CLEAR_MARGIN):
        return "low_confidence"
    return "match"


class Matcher:
    def __init__(
        self,
        unknown: float = 0.70,
        unknown_raw: float = 0.90,
        low_score: float = 0.78,
        low_margin: float = 0.12,
        center: bool | None = None,
    ) -> None:
        self.unknown = unknown
        self.unknown_raw = unknown_raw
        self.low_score = low_score
        self.low_margin = low_margin
        # None → center automatically once two products have vectors.
        self.force_center = center
        self._base_unknown = float(unknown)
        self._base_unknown_raw = float(unknown_raw)
        self._base_low = float(low_score)
        self.report: dict = {}
        self._names: dict[int, str] = {}
        self._vectors: dict[int, list[np.ndarray]] = {}
        self._dirty = True
        self._matrix: np.ndarray | None = None
        self._owners: np.ndarray | None = None
        self._mean: np.ndarray | None = None
        self._centered = False

    def clear(self) -> None:
        self._names.clear()
        self._vectors.clear()
        self._dirty = True

    def remove_product(self, product_id: int) -> None:
        self._names.pop(product_id, None)
        self._vectors.pop(product_id, None)
        self._dirty = True

    def add(self, product_id: int, name: str, vector: np.ndarray) -> None:
        self._names[product_id] = name
        self._vectors.setdefault(product_id, []).append(l2(vector))
        self._dirty = True

    @property
    def product_count(self) -> int:
        return sum(1 for vectors in self._vectors.values() if vectors)

    @property
    def vector_count(self) -> int:
        return sum(len(vectors) for vectors in self._vectors.values())

    def _rebuild(self) -> None:
        ids: list[int] = []
        rows: list[np.ndarray] = []
        for product_id, vectors in self._vectors.items():
            if not vectors:
                continue
            for vector in vectors:
                ids.append(product_id)
                rows.append(np.asarray(vector, dtype=np.float32))
        self._centered = False
        self._mean = None
        if not rows:
            self._matrix = None
            self._owners = None
            self._dirty = False
            return
        matrix = np.stack(rows)
        use_center = self.force_center if self.force_center is not None else self.product_count >= 2
        if use_center:
            mean = matrix.mean(axis=0)
            centered = np.stack([l2(row - mean) for row in matrix])
            self._matrix = centered
            self._mean = mean.astype(np.float32)
            self._centered = True
        else:
            self._matrix = np.stack([l2(row) for row in matrix])
        self._owners = np.asarray(ids, dtype=np.int64)
        self._dirty = False

    def calibrate(self) -> dict:
        """Set the unknown cutoff from this catalog, instead of a fixed 0.90.

        A single real package often lands between 0.70 and 0.88 once the light
        shifts. The old 0.90 rule called that unrecognized. The cutoff sits
        between same-product and other-product scores when both exist.
        """
        self.unknown = self._base_unknown
        self.unknown_raw = self._base_unknown_raw
        self.low_score = self._base_low
        if self._dirty:
            self._rebuild()
        if self._matrix is None or self._owners is None or self.vector_count < 2:
            if self.product_count <= 1:
                self.unknown_raw = min(self.unknown_raw, 0.62)
                self.low_score = min(self.low_score, 0.70)
            self.report = {
                "cutoff": round(float(self.unknown_raw if not self._centered else self.unknown), 3),
                "warning": "" if self.product_count != 1 else "Only one product so far.",
                "products": self.product_count,
                "gap": None,
            }
            return self.report
        sims = self._matrix @ self._matrix.T
        owners = self._owners
        same: list[float] = []
        cross: list[float] = []
        count = int(sims.shape[0])
        for index in range(count):
            row = sims[index]
            same_scores = [float(row[j]) for j in range(count) if owners[j] == owners[index] and j != index]
            cross_scores = [float(row[j]) for j in range(count) if owners[j] != owners[index]]
            if same_scores:
                same.append(max(same_scores))
            if cross_scores:
                cross.append(max(cross_scores))
        if not same:
            self.unknown_raw = min(self.unknown_raw, 0.62)
            cutoff = self.unknown_raw
            gap = None
            warning = ""
        else:
            self_floor = float(np.percentile(np.asarray(same), 10))
            cross_ceil = float(np.max(cross)) if cross else 0.0
            cutoff = (self_floor + cross_ceil) / 2.0 if cross else self_floor - 0.08
            cutoff = min(cutoff, self_floor - 0.03)
            cutoff = float(np.clip(cutoff, 0.45, 0.82))
            gap = None if not cross else self_floor - cross_ceil
            warning = ""
            if gap is not None and gap < 0.06:
                warning = (
                    "These products look alike under the camera. "
                    "Show a side with the label, or retrain the one that is wrong."
                )
        self.unknown = float(cutoff)
        self.unknown_raw = float(cutoff)
        if self.product_count < 2:
            self.low_score = min(self._base_low, float(cutoff) + 0.06)
        self.report = {
            "cutoff": round(float(cutoff), 3),
            "warning": warning,
            "products": self.product_count,
            "gap": None if gap is None else round(float(gap), 3),
        }
        return self.report

    def leave_one_out(self, target_far: float = 0.05) -> dict:
        """Pick a cutoff from this gallery. target_far is the share of other-product views we may accept."""
        if self._dirty:
            self._rebuild()
        if self._matrix is None or self._owners is None or self.vector_count < 4:
            return {"ready": False, "cutoff": self.unknown, "target_far": target_far, "known": 0, "other": 0}
        known: list[float] = []
        other: list[float] = []
        matrix = self._matrix
        owners = self._owners
        for index in range(int(matrix.shape[0])):
            scores = matrix @ matrix[index]
            same = [
                float(scores[j])
                for j in range(int(scores.shape[0]))
                if owners[j] == owners[index] and j != index
            ]
            cross = [
                float(scores[j])
                for j in range(int(scores.shape[0]))
                if owners[j] != owners[index]
            ]
            if same:
                known.append(max(same))
            if cross:
                other.append(max(cross))
        if not known or not other:
            return {"ready": False, "cutoff": self.unknown, "target_far": target_far, "known": len(known), "other": len(other)}
        unknowns = np.sort(np.asarray(other, dtype=np.float32))
        # The cutoff sits where about target_far of other-product scores are still above it.
        position = int(round((1.0 - float(target_far)) * (len(unknowns) - 1)))
        position = min(max(position, 0), len(unknowns) - 1)
        cutoff = float(unknowns[position])
        known_arr = np.asarray(known, dtype=np.float32)
        kept = float((known_arr >= cutoff).mean())
        self.unknown = cutoff
        self.unknown_raw = cutoff
        self.report = {
            "cutoff": round(cutoff, 3),
            "target_far": target_far,
            "known_kept": round(kept, 3),
            "products": self.product_count,
            "warning": "" if kept >= 0.9 else "The cutoff that holds the false-accept target also drops some real shots. Confirm those.",
        }
        return {
            "ready": True,
            "cutoff": round(cutoff, 3),
            "target_far": target_far,
            "known_kept": round(kept, 3),
            "known": len(known),
            "other": len(other),
        }

    def match(self, vector: np.ndarray) -> MatchResult:
        if self._dirty:
            self._rebuild()
        if self._matrix is None or self._owners is None or self.product_count == 0:
            return MatchResult("empty", None, None, 0.0, 0.0, False, [])

        query = l2(vector)
        if self._centered and self._mean is not None:
            query = l2(query - self._mean)
        scores = self._matrix @ query

        best: dict[int, float] = {}
        for product_id, score in zip(self._owners.tolist(), scores.tolist(), strict=True):
            if product_id not in best or score > best[product_id]:
                best[product_id] = float(score)
        ranked = sorted(best.items(), key=lambda item: item[1], reverse=True)
        alternatives = [
            Alternative(product_id, self._names.get(product_id, "?"), score)
            for product_id, score in ranked[:3]
        ]
        top_id, top_score = ranked[0]
        second = ranked[1][1] if len(ranked) > 1 else top_score
        margin = float(top_score - second) if len(ranked) > 1 else 1.0
        status = decide(
            top_score,
            margin,
            n_products=len(ranked),
            centered=self._centered,
            unknown=self.unknown,
            unknown_raw=self.unknown_raw,
            low_score=self.low_score,
            low_margin=self.low_margin,
        )
        if status == "unknown":
            return MatchResult(status, None, None, top_score, margin, self._centered, alternatives)
        return MatchResult(
            status,
            top_id,
            self._names.get(top_id, "?"),
            top_score,
            margin,
            self._centered,
            alternatives,
        )
