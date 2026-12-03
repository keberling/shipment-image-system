"""Live inventory: add, remove, put back, duplicate, and cover."""

from sis.inventory import Inventory, Sighting


def see(product_id, name, x, y, w=30, h=30):
    return Sighting((x, y, w, h), product_id, name, score=0.9, verified=True)


def names(inv: Inventory) -> list[tuple[str, str]]:
    return sorted((track.name, track.state) for track in inv.present())


def test_add_remove_readd_duplicate_and_cover():
    box = Inventory()
    added = box.reconcile([see(1, "A", 10, 10)])
    assert [event.type for event in added] == ["added"]
    assert names(box) == [("A", "in_box")]

    both = box.reconcile([see(1, "A", 10, 10), see(2, "B", 80, 10)])
    assert [event.type for event in both] == ["added"]
    assert names(box) == [("A", "in_box"), ("B", "in_box")]
    assert box.counts() == {"A": 1, "B": 1}

    gone = box.reconcile([see(2, "B", 80, 10)])
    assert [event.type for event in gone] == ["removed"]
    assert names(box) == [("B", "in_box")]

    back = box.reconcile([see(2, "B", 80, 10), see(1, "A", 12, 12)])
    assert [event.type for event in back] == ["readded"]
    assert box.counts()["A"] == 1
    assert sum(1 for track in box.tracks if track.name == "A") == 1

    second = box.reconcile([
        see(2, "B", 80, 10),
        see(1, "A", 12, 12),
        see(1, "A", 10, 80),
    ])
    assert [event.type for event in second] == ["added"]
    assert box.counts()["A"] == 2

    first_a = next(track for track in box.tracks if track.name == "A" and track.state == "in_box" and track.bbox[1] < 40)
    covered = box.reconcile([
        see(2, "B", 80, 10),
        see(1, "A", 10, 80),
        see(3, "C", first_a.bbox[0], first_a.bbox[1]),
    ])
    kinds = {event.type for event in covered}
    assert "covered" in kinds
    assert "added" in kinds
    assert names(box).count(("A", "covered")) == 1
    assert ("A", "in_box") in names(box)
    assert ("C", "in_box") in names(box)
    assert box.counts()["A"] == 2

    lifted = box.reconcile([
        see(2, "B", 80, 10),
        see(1, "A", 10, 80),
        see(1, "A", first_a.bbox[0], first_a.bbox[1]),
    ])
    kinds = {event.type for event in lifted}
    assert "removed" in kinds
    assert "uncovered" in kinds
    assert ("C", "in_box") not in names(box)
    assert names(box).count(("A", "in_box")) == 2
    assert box.counts()["A"] == 2


def test_unknown_removal_follows_the_instance():
    box = Inventory()
    box.reconcile([Sighting((5, 5, 20, 20), None, "Unrecognized", verified=False)])
    events = box.reconcile([])
    assert events[0].type == "removed"
    assert events[0].name == "Unrecognized"
    assert box.present() == []


def test_a_move_does_not_change_the_count():
    box = Inventory()
    box.reconcile([see(1, "A", 10, 10)])
    events = box.reconcile([see(1, "A", 70, 70)])
    assert [event.type for event in events] == ["moved"]
    assert box.counts() == {"A": 1}
    assert len(box.tracks) == 1
