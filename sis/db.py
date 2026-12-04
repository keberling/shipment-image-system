"""SQLite storage.

Orders and order lines are created now and unused by the packing screen.
A later pass can attach an open box to an order and compare the item log
with the expected quantities. Nothing in the current flow depends on them.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

import numpy as np


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _row(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    return {key: row[key] for key in row.keys()}


class Database:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.lock = threading.Lock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.execute("PRAGMA busy_timeout = 3000")
        self._migrate()

    def close(self) -> None:
        with self.lock:
            self.conn.close()

    def _migrate(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                shot_count INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'training'
            );

            CREATE TABLE IF NOT EXISTS embeddings (
                id INTEGER PRIMARY KEY,
                product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
                vector BLOB NOT NULL,
                dim INTEGER NOT NULL,
                source TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_emb_product ON embeddings(product_id);

            -- Reserved for a later "expected order" screen. Not written today.
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY,
                external_ref TEXT,
                customer_name TEXT,
                status TEXT NOT NULL DEFAULT 'open',
                created_at TEXT NOT NULL,
                notes TEXT
            );

            CREATE TABLE IF NOT EXISTS order_lines (
                id INTEGER PRIMARY KEY,
                order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
                product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
                product_name TEXT NOT NULL,
                expected_qty INTEGER NOT NULL,
                UNIQUE(order_id, product_name)
            );
            CREATE INDEX IF NOT EXISTS idx_lines_order ON order_lines(order_id);

            CREATE TABLE IF NOT EXISTS boxes (
                id INTEGER PRIMARY KEY,
                order_id INTEGER REFERENCES orders(id) ON DELETE SET NULL,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                closed_at TEXT,
                snapshot_path TEXT,
                item_count INTEGER NOT NULL DEFAULT 0,
                note TEXT
            );

            CREATE TABLE IF NOT EXISTS box_items (
                id INTEGER PRIMARY KEY,
                box_id INTEGER NOT NULL REFERENCES boxes(id) ON DELETE CASCADE,
                product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
                display_name TEXT NOT NULL,
                score REAL,
                margin REAL,
                alt_name TEXT,
                alt_score REAL,
                status TEXT NOT NULL,
                crop_path TEXT,
                bbox_json TEXT,
                latency_ms REAL,
                created_at TEXT NOT NULL,
                corrected_from_name TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_items_box ON box_items(box_id);

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            );
            """
        )
        self.conn.commit()
        self._apply_versioned_migrations()

    def schema_version(self) -> int:
        with self.lock:
            row = self.conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
        if row is None or row["v"] is None:
            return 0
        return int(row["v"])

    def _apply_versioned_migrations(self) -> None:
        """Forward-only schema steps. Each step runs once. Safe to call again.

        Version 1 is the baseline created above (products, embeddings, boxes,
        settings). Later releases append a new version here. The update script
        calls this before it restarts the station. A failed update restores
        the database file from the backup, so a bad migration is undone.
        """
        current = self.schema_version()
        if current < 1:
            with self.lock:
                self.conn.execute(
                    "INSERT INTO schema_migrations(version, name, applied_at) VALUES(1, ?, ?)",
                    ("baseline", _now()),
                )
                self.conn.commit()
            current = 1
        if current < 2:
            with self.lock:
                columns = [row[1] for row in self.conn.execute("PRAGMA table_info(box_items)")]
                if "candidates_json" not in columns:
                    self.conn.execute("ALTER TABLE box_items ADD COLUMN candidates_json TEXT")
                self.conn.execute(
                    "INSERT INTO schema_migrations(version, name, applied_at) VALUES(2, ?, ?)",
                    ("item candidates", _now()),
                )
                self.conn.commit()
            current = 2
        if current < 3:
            with self.lock:
                self.conn.execute(
                    "INSERT INTO schema_migrations(version, name, applied_at) VALUES(3, ?, ?)",
                    ("open-set recognition", _now()),
                )
                self.conn.commit()
            current = 3
        if current < 4:
            with self.lock:
                self.conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS box_instances (
                        id INTEGER PRIMARY KEY,
                        box_id INTEGER NOT NULL REFERENCES boxes(id) ON DELETE CASCADE,
                        product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
                        display_name TEXT NOT NULL,
                        score REAL,
                        margin REAL,
                        verified INTEGER NOT NULL DEFAULT 0,
                        state TEXT NOT NULL,
                        bbox_json TEXT,
                        crop_path TEXT,
                        added_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS box_events (
                        id INTEGER PRIMARY KEY,
                        box_id INTEGER NOT NULL REFERENCES boxes(id) ON DELETE CASCADE,
                        instance_id INTEGER,
                        event_type TEXT NOT NULL,
                        product_id INTEGER,
                        display_name TEXT NOT NULL,
                        score REAL,
                        margin REAL,
                        verified INTEGER NOT NULL DEFAULT 0,
                        bbox_json TEXT,
                        created_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_events_box ON box_events(box_id);
                    """
                )
                self.conn.execute(
                    "INSERT INTO schema_migrations(version, name, applied_at) VALUES(4, ?, ?)",
                    ("live inventory", _now()),
                )
                self.conn.commit()

    def get_setting(self, key: str, default=None):
        with self.lock:
            row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        if row is None:
            return default
        return json.loads(row["value"])

    def set_setting(self, key: str, value) -> None:
        payload = json.dumps(value)
        with self.lock:
            self.conn.execute(
                "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, payload),
            )
            self.conn.commit()

    def list_products(self) -> list[dict]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM products ORDER BY name COLLATE NOCASE").fetchall()
        return [_row(row) for row in rows]  # type: ignore[misc]

    def get_product(self, product_id: int) -> dict | None:
        with self.lock:
            row = self.conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
        return _row(row)

    def get_product_by_name(self, name: str) -> dict | None:
        with self.lock:
            row = self.conn.execute("SELECT * FROM products WHERE name = ?", (name.strip(),)).fetchone()
        return _row(row)

    def create_product(self, name: str) -> dict:
        now = _now()
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO products(name, created_at, updated_at, shot_count, status) VALUES(?, ?, ?, 0, 'training')",
                (name.strip(), now, now),
            )
            self.conn.commit()
            product_id = int(cur.lastrowid)
        product = self.get_product(product_id)
        assert product is not None
        return product

    def set_product_status(self, product_id: int, status: str) -> None:
        with self.lock:
            self.conn.execute(
                "UPDATE products SET status = ?, updated_at = ? WHERE id = ?",
                (status, _now(), product_id),
            )
            self.conn.commit()

    def delete_product(self, product_id: int) -> None:
        with self.lock:
            self.conn.execute("DELETE FROM products WHERE id = ?", (product_id,))
            self.conn.commit()

    def add_embedding(self, product_id: int, vector: np.ndarray, source: str) -> int:
        array = np.asarray(vector, dtype=np.float32).reshape(-1)
        now = _now()
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO embeddings(product_id, vector, dim, source, created_at) VALUES(?, ?, ?, ?, ?)",
                (product_id, array.tobytes(), int(array.shape[0]), source, now),
            )
            self.conn.execute(
                """
                UPDATE products
                SET shot_count = (
                    SELECT COUNT(*) FROM embeddings
                    WHERE product_id = ? AND source NOT IN ('augment', 'rotate', 'text')
                ),
                updated_at = ?
                WHERE id = ?
                """,
                (product_id, now, product_id),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def delete_embeddings(self, product_id: int) -> None:
        now = _now()
        with self.lock:
            self.conn.execute("DELETE FROM embeddings WHERE product_id = ?", (product_id,))
            self.conn.execute(
                "UPDATE products SET shot_count = 0, status = 'training', updated_at = ? WHERE id = ?",
                (now, product_id),
            )
            self.conn.commit()

    def clear_vectors(self, product_id: int) -> None:
        """Drop embeddings but keep the product and its saved photos."""
        now = _now()
        with self.lock:
            self.conn.execute("DELETE FROM embeddings WHERE product_id = ?", (product_id,))
            self.conn.execute(
                "UPDATE products SET shot_count = 0, updated_at = ? WHERE id = ?",
                (now, product_id),
            )
            self.conn.commit()

    def load_embeddings(self) -> list[tuple[int, str, np.ndarray]]:
        with self.lock:
            rows = self.conn.execute(
                """
                SELECT e.vector, e.dim, e.product_id, p.name
                FROM embeddings e JOIN products p ON p.id = e.product_id
                ORDER BY e.id
                """
            ).fetchall()
        loaded = []
        for row in rows:
            vector = np.frombuffer(row["vector"], dtype=np.float32).copy()
            if vector.shape[0] != row["dim"]:
                continue
            loaded.append((int(row["product_id"]), str(row["name"]), vector))
        return loaded

    def get_open_box(self) -> dict | None:
        with self.lock:
            row = self.conn.execute(
                "SELECT * FROM boxes WHERE status = 'open' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return _row(row)

    def open_box(self) -> dict:
        now = _now()
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO boxes(status, started_at, item_count) VALUES('open', ?, 0)",
                (now,),
            )
            self.conn.commit()
            box_id = int(cur.lastrowid)
        box = self.get_box(box_id)
        assert box is not None
        return box

    def get_box(self, box_id: int) -> dict | None:
        with self.lock:
            row = self.conn.execute("SELECT * FROM boxes WHERE id = ?", (box_id,)).fetchone()
        return _row(row)

    def close_box(self, box_id: int, snapshot_path: str | None, item_count: int) -> dict | None:
        with self.lock:
            self.conn.execute(
                """
                UPDATE boxes
                SET status = 'closed', closed_at = ?, snapshot_path = ?, item_count = ?
                WHERE id = ?
                """,
                (_now(), snapshot_path, item_count, box_id),
            )
            self.conn.commit()
        return self.get_box(box_id)

    def list_boxes(self, limit: int = 12) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM boxes ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [_row(row) for row in rows]  # type: ignore[misc]

    def add_item(
        self,
        box_id: int,
        *,
        product_id: int | None,
        display_name: str,
        score: float,
        margin: float,
        alt_name: str | None,
        alt_score: float | None,
        status: str,
        crop_path: str | None,
        bbox: dict | None,
        latency_ms: float | None,
        candidates: list | None = None,
    ) -> dict:
        now = _now()
        with self.lock:
            cur = self.conn.execute(
                """
                INSERT INTO box_items(
                    box_id, product_id, display_name, score, margin, alt_name, alt_score,
                    status, crop_path, bbox_json, latency_ms, created_at, candidates_json
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    box_id,
                    product_id,
                    display_name,
                    score,
                    margin,
                    alt_name,
                    alt_score,
                    status,
                    crop_path,
                    json.dumps(bbox) if bbox else None,
                    latency_ms,
                    now,
                    json.dumps(candidates) if candidates else None,
                ),
            )
            self.conn.commit()
            item_id = int(cur.lastrowid)
        item = self.get_item(item_id)
        assert item is not None
        return item

    def get_item(self, item_id: int) -> dict | None:
        with self.lock:
            row = self.conn.execute("SELECT * FROM box_items WHERE id = ?", (item_id,)).fetchone()
        return _row(row)

    def update_item(self, item_id: int, **fields) -> dict | None:
        allowed = {
            "product_id",
            "display_name",
            "score",
            "margin",
            "alt_name",
            "alt_score",
            "status",
            "corrected_from_name",
        }
        sets = []
        values = []
        for key, value in fields.items():
            if key not in allowed:
                raise KeyError(key)
            sets.append(f"{key} = ?")
            values.append(value)
        if not sets:
            return self.get_item(item_id)
        values.append(item_id)
        with self.lock:
            self.conn.execute(f"UPDATE box_items SET {', '.join(sets)} WHERE id = ?", values)
            self.conn.commit()
        return self.get_item(item_id)

    def list_items(self, box_id: int) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM box_items WHERE box_id = ? ORDER BY id",
                (box_id,),
            ).fetchall()
        return [_row(row) for row in rows]  # type: ignore[misc]

    def count_active_items(self, box_id: int) -> int:
        with self.lock:
            row = self.conn.execute(
                "SELECT COUNT(*) AS n FROM box_items WHERE box_id = ? AND status != 'dismissed'",
                (box_id,),
            ).fetchone()
        return int(row["n"])

    def add_event(
        self,
        box_id: int,
        instance_id: int | None,
        event_type: str,
        product_id: int | None,
        display_name: str,
        score: float | None,
        margin: float | None,
        verified: bool,
        bbox: dict | None,
    ) -> None:
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO box_events(
                    box_id, instance_id, event_type, product_id, display_name,
                    score, margin, verified, bbox_json, created_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    box_id,
                    instance_id,
                    event_type,
                    product_id,
                    display_name,
                    score,
                    margin,
                    1 if verified else 0,
                    json.dumps(bbox) if bbox else None,
                    _now(),
                ),
            )
            self.conn.commit()

    def list_events(self, box_id: int) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM box_events WHERE box_id = ? ORDER BY id",
                (box_id,),
            ).fetchall()
        return [_row(row) for row in rows]  # type: ignore[misc]

    def save_instance(self, box_id: int, track) -> None:
        now = _now()
        bbox = {"x": track.bbox[0], "y": track.bbox[1], "w": track.bbox[2], "h": track.bbox[3]}
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO box_instances(
                    id, box_id, product_id, display_name, score, margin, verified,
                    state, bbox_json, crop_path, added_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    product_id=excluded.product_id,
                    display_name=excluded.display_name,
                    score=excluded.score,
                    margin=excluded.margin,
                    verified=excluded.verified,
                    state=excluded.state,
                    bbox_json=excluded.bbox_json,
                    crop_path=excluded.crop_path,
                    updated_at=excluded.updated_at
                """,
                (
                    track.id,
                    box_id,
                    track.product_id,
                    track.name,
                    track.score,
                    track.margin,
                    1 if track.verified else 0,
                    track.state,
                    json.dumps(bbox),
                    track.crop_path,
                    now,
                    now,
                ),
            )
            self.conn.commit()

    def list_instances(self, box_id: int) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM box_instances WHERE box_id = ? ORDER BY id",
                (box_id,),
            ).fetchall()
        return [_row(row) for row in rows]  # type: ignore[misc]

    def delete_instance(self, instance_id: int) -> None:
        with self.lock:
            self.conn.execute("DELETE FROM box_instances WHERE id = ?", (instance_id,))
            self.conn.commit()
