"""Unit tests for the logging setup."""

from __future__ import annotations

import logging
import logging.handlers

import pytest

from elearning_shared.logging_setup import setup_logging


@pytest.fixture
def clean_loggers():
    """Reset root and our named loggers so each test starts fresh."""
    yield
    for name in ("elearning_shared", "tools", "api", ""):
        lg = logging.getLogger(name)
        for h in list(lg.handlers):
            if isinstance(h, logging.handlers.TimedRotatingFileHandler):
                h.close()
                lg.removeHandler(h)
        lg.setLevel(logging.WARNING)


class TestSetupBasics:
    def test_creates_log_directory(self, clean_loggers, tmp_path):
        """setup_logging creates the log folder if missing."""
        log_dir = tmp_path / "logs"
        assert not log_dir.exists()
        setup_logging(log_dir=log_dir)
        assert log_dir.exists()

    def test_returns_log_file_path(self, clean_loggers, tmp_path):
        """setup_logging returns the path of today's log file."""
        log_file = setup_logging(log_dir=tmp_path)
        assert log_file.parent == tmp_path
        assert log_file.name.startswith("elearning_")
        assert log_file.name.endswith(".log")

    def test_attaches_rotating_file_handler_to_root(self, clean_loggers, tmp_path):
        """A rotating file handler is attached to the root logger."""
        setup_logging(log_dir=tmp_path)
        root = logging.getLogger()
        rotating = [
            h for h in root.handlers
            if isinstance(h, logging.handlers.TimedRotatingFileHandler)
        ]
        assert len(rotating) == 1

    def test_idempotent_across_multiple_calls(self, clean_loggers, tmp_path):
        """Calling setup_logging twice attaches only one file handler."""
        setup_logging(log_dir=tmp_path)
        setup_logging(log_dir=tmp_path)
        setup_logging(log_dir=tmp_path)
        root = logging.getLogger()
        rotating = [
            h for h in root.handlers
            if isinstance(h, logging.handlers.TimedRotatingFileHandler)
        ]
        assert len(rotating) == 1


class TestLoggerLevels:
    def test_our_packages_set_to_requested_level(self, clean_loggers, tmp_path):
        """The elearning_shared, tools and api loggers get the requested level."""
        setup_logging(level=logging.DEBUG, log_dir=tmp_path)
        assert logging.getLogger("elearning_shared").level == logging.DEBUG
        assert logging.getLogger("tools").level == logging.DEBUG
        assert logging.getLogger("api").level == logging.DEBUG

    def test_root_stays_at_library_floor(self, clean_loggers, tmp_path):
        """The root logger stays at WARNING so libraries stay quiet."""
        # Even when we ask for DEBUG on our code, the root stays at WARNING
        # so third-party libraries don't spam the file.
        setup_logging(level=logging.DEBUG, log_dir=tmp_path)
        assert logging.getLogger().level == logging.WARNING

    def test_default_level_is_warning(self, clean_loggers, tmp_path):
        """With no level given, our loggers default to WARNING."""
        setup_logging(log_dir=tmp_path)
        assert logging.getLogger("elearning_shared").level == logging.WARNING


class TestPropagationToFile:
    def _flush(self):
        """Flush every root handler so records are on disk before the file is read."""
        for h in logging.getLogger().handlers:
            h.flush()

    def test_shared_module_logger_records_to_file(self, clean_loggers, tmp_path):
        """A record from an elearning_shared logger lands in the log file."""
        log_file = setup_logging(level=logging.INFO, log_dir=tmp_path)
        logging.getLogger("elearning_shared.cache.persistent").info("hello world")
        self._flush()
        assert "hello world" in log_file.read_text(encoding="utf-8")

    def test_tool_module_logger_records_to_file(self, clean_loggers, tmp_path):
        """A record from a tools logger lands in the log file."""
        log_file = setup_logging(level=logging.INFO, log_dir=tmp_path)
        logging.getLogger("tools.canvas_tab_auditor.service").info("tool started")
        self._flush()
        assert "tool started" in log_file.read_text(encoding="utf-8")

    def test_api_module_logger_records_to_file(self, clean_loggers, tmp_path):
        """A record from the API shell (e.g. the permissions startup line) lands in the log file."""
        log_file = setup_logging(level=logging.INFO, log_dir=tmp_path)
        logging.getLogger("api.main").info("Permissions: not enforced, 2 bootstrap admin(s)")
        self._flush()
        assert "2 bootstrap admin(s)" in log_file.read_text(encoding="utf-8")

    def test_debug_from_our_code_appears_when_verbose(self, clean_loggers, tmp_path):
        """DEBUG records from our code are written when level=DEBUG."""
        log_file = setup_logging(level=logging.DEBUG, log_dir=tmp_path)
        logging.getLogger("elearning_shared.cache.persistent").debug("cache HIT")
        self._flush()
        assert "cache HIT" in log_file.read_text(encoding="utf-8")

    def test_debug_from_library_filtered_at_default_level(self, clean_loggers, tmp_path):
        """DEBUG records from a third-party library are filtered out."""
        log_file = setup_logging(level=logging.DEBUG, log_dir=tmp_path)
        # A third-party logger with no explicit level inherits from root (WARNING).
        logging.getLogger("httpx._client").debug("request sent")
        self._flush()
        assert "request sent" not in log_file.read_text(encoding="utf-8")

    def test_format_includes_logger_name_and_level(self, clean_loggers, tmp_path):
        """Each line includes the logger name and level."""
        log_file = setup_logging(level=logging.INFO, log_dir=tmp_path)
        logging.getLogger("elearning_shared.foo").warning("look at this")
        self._flush()
        content = log_file.read_text(encoding="utf-8")
        assert "WARNING" in content
        assert "elearning_shared.foo" in content
        assert "look at this" in content
