"""Nearest-view decisions: match, low confidence, unknown, empty catalog."""

import numpy as np

from sis.embed import l2
from sis.match import Matcher, decide


def test_decide_thresholds():
    assert decide(0.0, 0.0, n_products=0, centered=False, unknown=0.7, unknown_raw=0.9, low_score=0.78, low_margin=0.12) == "empty"
    assert decide(0.4, 0.3, n_products=2, centered=True, unknown=0.7, unknown_raw=0.9, low_score=0.78, low_margin=0.12) == "unknown"
    assert decide(0.95, 0.02, n_products=2, centered=True, unknown=0.7, unknown_raw=0.9, low_score=0.78, low_margin=0.12) == "low_confidence"
    # Soft score, but the runner-up is far away: accept it.
    assert decide(0.74, 0.4, n_products=2, centered=True, unknown=0.7, unknown_raw=0.9, low_score=0.78, low_margin=0.12) == "match"
    # Soft score and a modest gap: ask.
    assert decide(0.74, 0.18, n_products=2, centered=True, unknown=0.7, unknown_raw=0.9, low_score=0.78, low_margin=0.12) == "low_confidence"
    assert decide(0.91, 0.3, n_products=2, centered=True, unknown=0.7, unknown_raw=0.9, low_score=0.78, low_margin=0.12) == "match"
    # One product uses the raw cutoff and ignores margin.
    assert decide(0.95, 0.0, n_products=1, centered=False, unknown=0.7, unknown_raw=0.9, low_score=0.78, low_margin=0.12) == "match"
    assert decide(0.8, 1.0, n_products=1, centered=False, unknown=0.7, unknown_raw=0.9, low_score=0.78, low_margin=0.12) == "unknown"


def test_empty_catalog():
    result = Matcher().match(np.array([1.0, 0.0], np.float32))
    assert result.status == "empty"
    assert result.product_id is None


def test_clear_match_and_unknown_with_centering():
    rng = np.random.default_rng(0)
    matcher = Matcher()
    anchor_a = l2(rng.normal(size=32))
    anchor_b = l2(rng.normal(size=32))
    for _ in range(6):
        matcher.add(1, "Amber", l2(anchor_a + 0.03 * rng.normal(size=32)))
        matcher.add(2, "Navy", l2(anchor_b + 0.03 * rng.normal(size=32)))
    query = l2(anchor_a + 0.02 * rng.normal(size=32))
    result = matcher.match(query)
    assert result.centered
    assert result.product_id == 1
    assert result.name == "Amber"
    assert result.status == "match"
    assert result.margin > 0.12
    assert result.alternatives[0].name == "Amber"

    stranger = l2(rng.normal(size=32))
    unknown = matcher.match(stranger)
    assert unknown.status == "unknown"
    assert unknown.product_id is None
    assert unknown.alternatives  # the nearest names are still offered


def test_low_margin_is_flagged_without_centering():
    matcher = Matcher(center=False, unknown=0.5, unknown_raw=0.5, low_score=0.0, low_margin=0.08)
    matcher.add(1, "Tea", np.array([1.0, 0.0], np.float32))
    matcher.add(2, "Soap", l2(np.array([0.98, 0.20], np.float32)))
    result = matcher.match(l2(np.array([1.0, 0.02], np.float32)))
    assert result.product_id == 1
    assert result.status == "low_confidence"
    assert result.margin < 0.08
    assert {alt.name for alt in result.alternatives[:2]} == {"Tea", "Soap"}


def test_single_product_rejects_a_far_vector():
    matcher = Matcher(center=False)
    matcher.add(7, "Only", np.array([1.0, 0.0, 0.0], np.float32))
    hit = matcher.match(np.array([1.0, 0.0, 0.0], np.float32))
    assert hit.status == "match"
    assert hit.product_id == 7
    miss = matcher.match(np.array([0.0, 1.0, 0.0], np.float32))
    assert miss.status == "unknown"


def test_correction_vector_is_used_on_the_next_query():
    matcher = Matcher(center=False, unknown=0.5, unknown_raw=0.5, low_score=0.0, low_margin=0.02)
    matcher.add(1, "Amber", np.array([1.0, 0.0], np.float32))
    look = np.array([0.0, 1.0], np.float32)
    before = matcher.match(look)
    assert before.status == "unknown"
    matcher.add(2, "Navy", look)
    after = matcher.match(look)
    assert after.product_id == 2
    assert after.status == "match"


def test_remove_product_drops_it_from_the_catalog():
    matcher = Matcher(center=False, unknown=0.5, unknown_raw=0.5, low_score=0.0, low_margin=0.02)
    matcher.add(1, "Amber", np.array([1.0, 0.0], np.float32))
    matcher.add(2, "Navy", np.array([0.0, 1.0], np.float32))
    matcher.remove_product(1)
    result = matcher.match(np.array([1.0, 0.0], np.float32))
    assert result.product_id != 1
    assert result.status == "unknown"
