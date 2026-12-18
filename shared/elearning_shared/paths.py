"""
Where the dashboard keeps its files on disk.

Everything the dashboard writes — the SQLite cache, logs, tool data
(e.g. the accommodations approved report, LPI spreadsheets, ReadyGo
run history) and the
temporary working folders for download archives — hangs off one
optional setting, ``CETL_DATA_DIR``:

    CETL_DATA_DIR=D:\\cetl-dashboard-data

    <CETL_DATA_DIR>\\cache\\cache.db        SQLite cache
    <CETL_DATA_DIR>\\activity\\activity.db  who did what (back this up)
    <CETL_DATA_DIR>\\permissions\\permissions.json  who may use which tools (back this up)
    <CETL_DATA_DIR>\\logs\\                 daily log files
    <CETL_DATA_DIR>\\data\\<tool>\\          per-tool data (back this up)
    <CETL_DATA_DIR>\\tmp\\                  job working folders (cleared at startup)

On a server this keeps all state out of the code folder, so a new
version can be deployed without touching data, and backup is one folder.

When ``CETL_DATA_DIR`` is unset (a developer laptop), every path falls
back to the original layout relative to the working directory
(``cache.db``, ``logs/``, ``data/<tool>/``, system temp), so nothing
changes for local development.

Per-item overrides still win when set: ``CACHE_PATH``,
``ACTIVITY_DB_PATH``, ``PERMISSIONS_PATH``, ``LOG_DIR``, ``ACCOMMODATIONS_AUDIT_DATA_PATH``,
``LPI_MANAGEMENT_DATA_PATH``, ``READYGO_DATA_PATH``.
"""

from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

import elearning_shared.config  # noqa: F401  -- loads .env before any path is resolved

logger = logging.getLogger(__name__)


def data_root() -> Path | None:
    """The ``CETL_DATA_DIR`` folder, or None when unset (laptop layout)."""
    raw = os.environ.get("CETL_DATA_DIR", "").strip()
    return Path(raw) if raw else None


def cache_path() -> Path:
    """SQLite cache file: ``CACHE_PATH`` > ``<root>/cache/cache.db`` > ``cache.db``."""
    explicit = os.environ.get("CACHE_PATH", "").strip()
    if explicit:
        return Path(explicit)
    root = data_root()
    if root is None:
        return Path("cache.db")
    path = root / "cache" / "cache.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def activity_db_path() -> Path:
    """
    Activity log database: ``ACTIVITY_DB_PATH`` > ``<root>/activity/activity.db``
    > ``activity.db``.
    """
    explicit = os.environ.get("ACTIVITY_DB_PATH", "").strip()
    if explicit:
        return Path(explicit)
    root = data_root()
    if root is None:
        return Path("activity.db")
    path = root / "activity" / "activity.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def permissions_path() -> Path:
    """
    Per-tool permissions file: ``PERMISSIONS_PATH`` >
    ``<root>/permissions/permissions.json`` > ``permissions.json``.
    Not created until an admin first saves permissions.
    """
    explicit = os.environ.get("PERMISSIONS_PATH", "").strip()
    if explicit:
        return Path(explicit)
    root = data_root()
    return (root / "permissions" / "permissions.json") if root else Path("permissions.json")


def log_dir() -> Path:
    """Log folder: ``LOG_DIR`` > ``<root>/logs`` > ``logs``."""
    explicit = os.environ.get("LOG_DIR", "").strip()
    if explicit:
        return Path(explicit)
    root = data_root()
    return root / "logs" if root else Path("logs")


def tool_data_dir(tool: str, override_env: str | None = None) -> Path:
    """
    A tool's persistent data folder: ``<override_env>`` > ``<root>/data/<tool>``
    > ``data/<tool>``.
    """
    if override_env:
        explicit = os.environ.get(override_env, "").strip()
        if explicit:
            return Path(explicit)
    root = data_root()
    return (root / "data" / tool) if root else Path("data") / tool


def temp_dir() -> Path | None:
    """
    Parent folder for per-job working directories (pass as ``dir=`` to
    ``tempfile.mkdtemp``): ``<root>/tmp``, or None to use the system temp
    folder when ``CETL_DATA_DIR`` is unset.
    """
    root = data_root()
    if root is None:
        return None
    path = root / "tmp"
    path.mkdir(parents=True, exist_ok=True)
    return path


def clear_temp_dir() -> None:
    """
    Remove leftover job working folders from a previous run.

    Job results live in memory, so after a restart nothing can reach
    these folders any more. Only touches ``<CETL_DATA_DIR>/tmp`` — never
    the system temp folder.
    """
    root = data_root()
    if root is None:
        return
    tmp = root / "tmp"
    if not tmp.is_dir():
        return
    removed = 0
    for child in tmp.iterdir():
        if child.is_dir():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink(missing_ok=True)
        removed += 1
    if removed:
        logger.info("Cleared %d leftover item(s) from %s", removed, tmp)
