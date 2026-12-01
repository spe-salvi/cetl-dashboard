"""
Tool-local exceptions for gradebook_export.

Only one tool-specific type is defined — ``GradebookCanvasError``, for a
genuine raise site (a non-2xx response from either the Bearer-token API
calls or the cookie/CSRF-authenticated web-controller calls this tool's
own sync ``CanvasClient`` makes; see ``canvas_client.py``). Everything
else that can fail here raises a built-in exception instead
(``TimeoutError`` for a poll that never finishes, ``RuntimeError`` for a
Canvas job that finishes in a failed state, ``ValueError`` for bad
input), matching the reference tool's own documented decision — see
the reference README's "Notes from the documentation pass": three
unused custom exception classes (``ArchiveWriteError``,
``GradebookJobError``, ``WebSessionError``) were removed there because
the real failure paths already used built-ins and the test suite
asserted on those. Ported forward by *not* inventing parallel custom
types for those paths here either.
"""

from __future__ import annotations

from elearning_shared.exceptions import ElearningError


class GradebookCanvasError(ElearningError):
    """
    Raised when Canvas returns a non-2xx response to either a
    Bearer-token ``/api/v1/`` call or a cookie/CSRF-authenticated
    web-controller call (e.g. ``POST /courses/:id/gradebook_csv``).
    """

    def __init__(self, status_code: int, message: str) -> None:
        """Keep Canvas's HTTP status (the canary checks it for 401/403/422) and build a 'Canvas error N: ...' message."""
        self.status_code = status_code
        super().__init__(f"Canvas error {status_code}: {message}")
