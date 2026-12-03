"""Schema migrations are recorded and can be run twice."""

from pathlib import Path

from sis.db import Database
from sis.migrate import migrate


def test_baseline_migration_is_idempotent(tmp_path: Path):
    database = Database(tmp_path / "sis.sqlite")
    assert database.schema_version() == 4
    database.close()
    again = Database(tmp_path / "sis.sqlite")
    assert again.schema_version() == 4
    again.close()
    assert migrate(tmp_path) == 4
