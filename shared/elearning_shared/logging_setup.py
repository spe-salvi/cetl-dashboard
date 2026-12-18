"""
Logging configuration for the CETL dashboard.

Attaches a rotating file handler to Python's root logger so records from
our own code and from libraries alike funnel to the same file with the
same format. Per-logger levels are set so libraries stay quiet (WARNING+)
while our own packages log at the requested level.

Log format
----------
    2026-09-11 14:22:01 WARNING  elearning_shared.clients.retry — HTTP 429 on attempt 1/3 ...
    2026-09-11 14:22:03 WARNING  tools.canvas_tab_auditor.service — course 12345 has no tabs ...

Modules should use ``logging.getLogger(__name__)``. Records inherit the
level from their package root (``elearning_shared`` or ``tools``) and
propagate up to the root handler installed here.

Usage
-----
Call once at application startup, before any tool work begins::

    from elearning_shared.logging_setup import setup_logging
    import logging

    setup_logging()                          # WARNING+ from our code and libraries
    setup_logging(level=logging.DEBUG)       # DEBUG+ from our code, WARNING+ from libraries
    setup_logging(log_dir="logs")            # custom directory
"""

from __future__ import annotations

import logging
import logging.handlers
from datetime import datetime, timezone
from pathlib import Path


_DEFAULT_LOG_DIR = "logs"
_DEFAULT_LEVEL = logging.WARNING
_LIBRARY_LEVEL = logging.WARNING
_FORMAT = "%(asctime)s %(levelname)-8s %(name)s — %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

# Rotate at midnight UTC, keep 14 days of history.
_BACKUP_COUNT = 14

# The package logger roots our own code lives under. "api" is the FastAPI
# shell (startup, activity log, permissions); without it those records stop
# at the root logger's WARNING floor and never reach the file.
_OUR_LOGGER_ROOTS: tuple[str, ...] = ("elearning_shared", "tools", "api")


def setup_logging(
    *,
    level: int = _DEFAULT_LEVEL,
    log_dir: str | Path = _DEFAULT_LOG_DIR,
) -> Path:
    """
    Configure file-based logging for the CETL dashboard.

    Creates ``log_dir`` if it does not exist, then attaches a
    ``TimedRotatingFileHandler`` to Python's root logger that writes to
    ``<log_dir>/elearning_<YYYY-MM-DD>.log`` and rotates at midnight UTC.

    Idempotent — safe to call multiple times; the file handler is only
    attached once per process.

    Parameters
    ----------
    level:
        Minimum log level to record for our own code (``elearning_shared``,
        ``tools`` and ``api``). Defaults to ``logging.WARNING``. Pass
        ``logging.DEBUG`` to capture API calls and retry attempts.
        Third-party libraries always log at ``WARNING+``.
    log_dir:
        Directory where log files are written. Created if absent.
        Defaults to ``"logs"`` relative to the working directory.

    Returns
    -------
    Path
        The path to the active log file.
    """
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    log_file = log_dir / f"elearning_{today}.log"

    formatter = logging.Formatter(_FORMAT, datefmt=_DATE_FORMAT)

    handler = logging.handlers.TimedRotatingFileHandler(
        filename=log_file,
        when="midnight",
        utc=True,
        backupCount=_BACKUP_COUNT,
        encoding="utf-8",
    )
    handler.setFormatter(formatter)

    # Attach to the root logger so everything (our code + libraries)
    # funnels into the same file with the same format.
    root_logger = logging.getLogger()
    root_logger.setLevel(_LIBRARY_LEVEL)  # library floor; overridden per-logger below

    # Avoid adding duplicate handlers if setup_logging() is called twice.
    if not any(
        isinstance(h, logging.handlers.TimedRotatingFileHandler)
        for h in root_logger.handlers
    ):
        root_logger.addHandler(handler)

    # Lift our own packages to the requested level without affecting
    # third-party libraries.
    for name in _OUR_LOGGER_ROOTS:
        logging.getLogger(name).setLevel(level)

    logging.getLogger(_OUR_LOGGER_ROOTS[0]).info(
        "Logging initialised — level=%s file=%s",
        logging.getLevelName(level),
        log_file,
    )

    return log_file
