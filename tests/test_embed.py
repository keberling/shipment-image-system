"""Real photos-of-drawings: the right product ranks first, a stranger does not."""

import numpy as np

from sis.config import ROOT
from sis.embed import Embedder
from sis.match import Matcher
from sis.sprites import iter_training_views, render_product, render_unknown


def _enroll(matcher: Matcher, embedder: Embedder, names: list[str]) -> None:
    for index, name in enumerate(names, start=1):
        for view in iter_training_views(name):
            matcher.add(index, name, embedder.embed(view))


def test_products_separate_and_unknown_is_rejected():
    embedder = Embedder(ROOT / "models" / "embedder.onnx", classic_weight=0.65, threads=2)
    matcher = Matcher()
    names = ["Northline Amber Jar", "Northline Navy Mailer", "Harbor Red Bottle", "Cedar Tea Tin"]
    _enroll(matcher, embedder, names)
    assert matcher.product_count == 4

    for index, name in enumerate(names, start=1):
        query = embedder.embed(render_product(name, "front", light=0.93, angle=5))
        result = matcher.match(query)
        assert result.product_id == index, (name, result.name, result.score, result.margin, result.status)
        assert result.status in ("match", "low_confidence")

    stranger = embedder.embed(render_unknown("hazard"))
    unknown = matcher.match(stranger)
    assert unknown.status == "unknown"
    assert unknown.score < 0.70

    # A near-duplicate query of a trained front is a confident match.
    amber = embedder.embed(render_product("Northline Amber Jar", "front", 1.0, 0))
    solid = matcher.match(amber)
    assert solid.product_id == 1
    assert solid.status == "match"
    assert solid.score > solid.alternatives[1].score
    assert not np.isnan(solid.score)
