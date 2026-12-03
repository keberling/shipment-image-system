"""python -m sis, or pythonw -m sis when there must be no console."""

from __future__ import annotations

import logging
import sys

import uvicorn

from sis.config import Settings
from sis.logsetup import configure_logging, uvicorn_log_config


def main() -> None:
    settings = Settings.from_env()
    log_path = configure_logging(settings.data_dir, "app")
    log = logging.getLogger("sis")
    log.info("starting on %s:%s", settings.host, settings.port)

    def _hook(exc_type, exc, tb):
        logging.getLogger("sis").critical("unhandled error", exc_info=(exc_type, exc, tb))
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = _hook
    try:
        uvicorn.run(
            "sis.api:create_app",
            factory=True,
            host=settings.host,
            port=settings.port,
            log_config=uvicorn_log_config(log_path),
        )
    except Exception:
        log.exception("the station stopped")
        raise


if __name__ == "__main__":
    main()
