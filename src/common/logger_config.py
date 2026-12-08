"""Logging set-up shared by PRISM pipelines.

- Console: INFO (DEBUG with ``verbose=True``), message only.
- File: DEBUG, ``<log_dir>/<prefix>_YYYYMMDD_HHMMSS.log``, with time, logger and level.

Modules log through ``logging.getLogger(__name__)``; calling :func:`setup_logging`
once at the entry point attaches the handlers to the ``src`` package logger, so
every module under ``src/`` writes to the same console and file.
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

PACKAGE_LOGGER = "src"
_HANDLER_TAG = "_prism_handler"


def setup_logging(
    log_dir: str | Path,
    prefix: str = "pipeline",
    verbose: bool = False,
    timestamp: str | None = None,
) -> Path:
    """Attach console and file handlers to the package logger.

    Calling it again (for example from tests) replaces the handlers it added
    before, so lines are never duplicated. Returns the log file path.
    """
    timestamp = timestamp or run_timestamp()
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / f"{prefix}_{timestamp}.log"

    logger = logging.getLogger(PACKAGE_LOGGER)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    for handler in [h for h in logger.handlers if getattr(h, _HANDLER_TAG, False)]:
        logger.removeHandler(handler)
        handler.close()

    console = logging.StreamHandler()
    console.setLevel(logging.DEBUG if verbose else logging.INFO)
    console.setFormatter(logging.Formatter("%(message)s"))

    file_handler = logging.FileHandler(log_file, mode="a", encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(
        logging.Formatter(
            "%(asctime)s - %(name)s - %(levelname)s - %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )

    for handler in (console, file_handler):
        setattr(handler, _HANDLER_TAG, True)
        logger.addHandler(handler)
    return log_file


def run_timestamp() -> str:
    """Timestamp used in log and summary file names."""
    return datetime.now().strftime("%Y%m%d_%H%M%S")
