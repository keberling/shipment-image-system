"""Always write a rotating log under data/logs, even when there is no console.

pythonw.exe has no window, so a crash that only printed to the screen was invisible.
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path


def _same_log(handler: logging.Handler, path: Path) -> bool:
    base = getattr(handler, "baseFilename", None)
    if not base:
        return False
    try:
        return Path(base).resolve() == path.resolve()
    except OSError:
        return str(base) == str(path)


def _drop_duplicate_file_handlers(path: Path) -> None:
    """Leave at most one handler for this file, and only on the root logger."""
    root = logging.getLogger()
    loggers: list[logging.Logger] = [root]
    for candidate in logging.Logger.manager.loggerDict.values():
        if isinstance(candidate, logging.Logger):
            loggers.append(candidate)
    kept = False
    for logger in loggers:
        for handler in list(logger.handlers):
            if not _same_log(handler, path):
                continue
            if logger is root and not kept:
                kept = True
                handler._sis_log = True  # type: ignore[attr-defined]
                continue
            logger.removeHandler(handler)
            handler.close()


def configure_logging(data_dir: Path, name: str = "app") -> Path:
    log_dir = Path(data_dir) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / f"{name}.log"
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    _drop_duplicate_file_handlers(path)
    if not any(_same_log(handler, path) for handler in root.handlers):
        file_handler = RotatingFileHandler(
            path, maxBytes=1_000_000, backupCount=5, encoding="utf-8"
        )
        file_handler.setFormatter(formatter)
        file_handler._sis_log = True  # type: ignore[attr-defined]
        root.addHandler(file_handler)
    stream = sys.stderr
    if stream is not None and hasattr(stream, "write"):
        if not any(
            isinstance(handler, logging.StreamHandler) and not isinstance(handler, RotatingFileHandler)
            for handler in root.handlers
        ):
            console = logging.StreamHandler(stream)
            console.setFormatter(formatter)
            root.addHandler(console)
    logging.getLogger("sis").info("log file %s", path)
    return path


def uvicorn_log_config(path: Path) -> dict:
    """One file handler, on the root logger.

    Child loggers only propagate. Giving uvicorn.error and uvicorn their own
    copies of the same file, with propagate still on, wrote every line three
    times.
    """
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
        "root": {"handlers": ["file"], "level": "INFO"},
        "loggers": {
            "uvicorn": {"handlers": [], "level": "INFO", "propagate": True},
            "uvicorn.error": {"handlers": [], "level": "INFO", "propagate": True},
            "uvicorn.access": {"handlers": [], "level": "INFO", "propagate": True},
            "sis": {"handlers": [], "level": "INFO", "propagate": True},
        },
    }
