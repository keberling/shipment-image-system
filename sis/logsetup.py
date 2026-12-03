"""Always write a rotating log under data/logs, even when there is no console.

pythonw.exe has no window, so a crash that only printed to the screen was invisible.
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path


def configure_logging(data_dir: Path, name: str = "app") -> Path:
    log_dir = Path(data_dir) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / f"{name}.log"
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    file_handler = RotatingFileHandler(
        path, maxBytes=1_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    # Uvicorn reconfigures logging later. Keep this handler on the root logger.
    if not any(getattr(handler, "_sis_log", False) for handler in root.handlers):
        file_handler._sis_log = True  # type: ignore[attr-defined]
        root.addHandler(file_handler)
    stream = sys.stderr
    if stream is not None and hasattr(stream, "write"):
        if not any(isinstance(handler, logging.StreamHandler) and not isinstance(handler, RotatingFileHandler) for handler in root.handlers):
            console = logging.StreamHandler(stream)
            console.setFormatter(formatter)
            root.addHandler(console)
    logging.getLogger("sis").info("log file %s", path)
    return path


def uvicorn_log_config(path: Path) -> dict:
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "plain": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"},
        },
        "handlers": {
            "file": {
                "class": "logging.handlers.RotatingFileHandler",
                "filename": str(path),
                "maxBytes": 1_000_000,
                "backupCount": 5,
                "encoding": "utf-8",
                "formatter": "plain",
            }
        },
        "loggers": {
            "uvicorn": {"handlers": ["file"], "level": "INFO", "propagate": True},
            "uvicorn.error": {"handlers": ["file"], "level": "INFO", "propagate": True},
            "uvicorn.access": {"handlers": ["file"], "level": "INFO", "propagate": True},
            "sis": {"handlers": ["file"], "level": "INFO", "propagate": True},
        },
    }
