"""Apply database migrations. Safe to run more than once.

The update script runs this after the new code is in place and before the
station starts again. Opening the database applies any new schema steps.
"""

from __future__ import annotations

from sis.config import Settings
from sis.db import Database


def migrate(data_dir=None) -> int:
    settings = Settings.from_env()
    path = (data_dir or settings.data_dir) / "sis.sqlite"
    database = Database(path)
    try:
        version = database.schema_version()
    finally:
        database.close()
    return version


def main() -> None:
    version = migrate()
    print(f"Database schema version {version}")


if __name__ == "__main__":
    main()
