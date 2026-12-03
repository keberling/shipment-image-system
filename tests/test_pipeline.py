"""Packing and training, driven frame by frame with no webcam and no server."""

from pathlib import Path

from sis.config import Settings
from sis.pipeline import Pipeline
from sis.sprites import compose, render_product, render_station, render_unknown, side_prompt, transition


def _feed(pipe: Pipeline, frames) -> None:
    for frame in frames:
        pipe.process_frame(frame)


def _enroll_one(pipe: Pipeline, name: str) -> dict:
    from sis.sprites import iter_training_views, observed_crop

    product = pipe.db.create_product(name)
    for view in iter_training_views(name):
        pipe._enroll(int(product["id"]), observed_crop(view), "training", dedupe=False)
    pipe.db.set_product_status(int(product["id"]), "ready")
    return pipe.db.get_product(int(product["id"]))


def test_schema_reserves_order_tables(tmp_path: Path):
    pipe = Pipeline(Settings.for_test(tmp_path))
    try:
        names = {
            row[0]
            for row in pipe.db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {"products", "embeddings", "boxes", "box_items", "orders", "order_lines", "settings"} <= names
    finally:
        pipe.stop()


def test_packing_recognizes_a_placed_item_and_ignores_a_hand(tmp_path: Path):
    pipe = Pipeline(Settings.for_test(tmp_path))
    try:
        _enroll_one(pipe, "Harbor Red Bottle")
        empty = render_station()
        pipe.open_box(empty)
        # A hand that comes and goes must not create a line.
        _feed(pipe, transition(empty, empty, hold=8))
        box = pipe.db.get_open_box()
        assert box is not None
        assert pipe.db.list_items(int(box["id"])) == []

        placed = compose([render_product("Harbor Red Bottle", "front", 0.96, 2.0)])
        _feed(pipe, transition(empty, placed, hold=14))
        items = pipe.db.list_items(int(box["id"]))
        active = [item for item in items if item["status"] != "dismissed"]
        assert len(active) == 1, [(item["display_name"], item["status"], item["score"]) for item in items]
        assert active[0]["display_name"] == "Harbor Red Bottle"
        assert active[0]["status"] in ("matched", "low_confidence")
        assert active[0]["latency_ms"] is not None
        assert active[0]["latency_ms"] < 100.0
        assert Path(active[0]["crop_path"]).is_file()

        # Another wave of the hand does not log a second copy.
        _feed(pipe, transition(placed, placed, hold=8))
        again = [item for item in pipe.db.list_items(int(box["id"])) if item["status"] != "dismissed"]
        assert len(again) == 1

        stranger = compose([
            render_product("Harbor Red Bottle", "front", 0.96, 2.0),
            render_unknown("hazard"),
        ])
        _feed(pipe, transition(placed, stranger, hold=14))
        final = [item for item in pipe.db.list_items(int(box["id"])) if item["status"] != "dismissed"]
        assert len(final) == 2
        assert final[1]["status"] == "unknown"

        closed = pipe.close_box()
        assert closed["status"] == "closed"
        assert closed["item_count"] == 2
        assert closed["snapshot_path"] and Path(closed["snapshot_path"]).is_file()
    finally:
        pipe.stop()


def test_training_auto_capture_and_finish(tmp_path: Path):
    pipe = Pipeline(Settings.for_test(tmp_path))
    try:
        empty = render_station()
        pipe.latest_frame = empty
        pipe._last_scene = empty.copy()
        product = pipe.start_training("Cedar Soap Bar")
        assert product["status"] == "training"
        # Show eight different poses. Each one should become a shot.
        for shot in range(8):
            side, _prompt = side_prompt(shot)
            sprite = render_product("Cedar Soap Bar", side, 0.9 + (shot % 3) * 0.08, -8 if shot % 2 == 0 else 9)
            from sis.sprites import fit_sprite, paste, render_station as station

            canvas = station()
            paste(canvas, fit_sprite(sprite, max_w=260, max_h=220), 170, 100)
            before = pipe._last_scene if pipe._last_scene is not None else empty
            _feed(pipe, transition(before, canvas, hold=12))
            pipe._last_scene = canvas
        updated = pipe.db.get_product(int(product["id"]))
        assert updated is not None
        assert int(updated["shot_count"]) >= 8, updated["shot_count"]
        finished = pipe.finish_training()
        assert finished["status"] == "ready"
        # The new product can be matched from a fresh render of the front.
        from sis.embed import Embedder  # noqa: F401  (embedder already on the pipe)

        image = render_product("Cedar Soap Bar", "front", 1.0, 0)
        result = pipe.matcher.match(pipe.embedder.embed(image))
        assert result.product_id == int(product["id"])
        assert result.status in ("match", "low_confidence")
    finally:
        pipe.stop()


def test_correction_adds_a_training_vector(tmp_path: Path):
    pipe = Pipeline(Settings.for_test(tmp_path))
    try:
        _enroll_one(pipe, "Northline Amber Jar")
        other = pipe.db.create_product("Northline Navy Mailer")
        empty = render_station()
        pipe.open_box(empty)
        # Place the navy mailer before it has any photos: it should be unknown
        # or called the amber jar. Either way we correct it.
        placed = compose([render_product("Northline Navy Mailer", "front", 1.0, 0)])
        _feed(pipe, transition(empty, placed, hold=14))
        items = pipe.db.list_items(int(pipe.box_id))
        assert items, "expected a detection"
        corrected = pipe.correct_item(int(items[0]["id"]), int(other["id"]), add_training=True)
        assert corrected["display_name"] == "Northline Navy Mailer"
        assert corrected["status"] == "corrected"
        assert int(pipe.db.get_product(int(other["id"]))["shot_count"]) == 1
    finally:
        pipe.stop()
