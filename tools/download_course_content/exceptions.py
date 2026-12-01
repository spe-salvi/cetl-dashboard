"""
Tool-local exceptions for download_course_content.

Ported from the reference's ``errors.py``, subclassing
``elearning_shared.exceptions.ElearningError`` in place of the
reference's own ``DownloadError`` base — its ``CanvasAPIError`` isn't
needed here, since Canvas failures now raise the shared client's own
``CanvasApiError``.
"""

from __future__ import annotations

from elearning_shared.exceptions import ElearningError


class ExportFailedError(ElearningError):
    """Canvas reported that a content export job failed."""


class ExportTimeoutError(ElearningError):
    """
    A content export job did not finish within the allowed time.

    Preserves the reference's documented fix: ``poll_export()``
    previously looped forever (``while True``) waiting for Canvas to
    report an export as completed or failed, which could hang an
    entire run indefinitely if a single course's export got stuck.
    See ``canvas_ops.poll_export``.
    """
