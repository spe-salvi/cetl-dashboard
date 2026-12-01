"""
Shared helper for coercing a user-supplied value (an Excel cell, a
request override field) into a Canvas ID. Used wherever "id" mode lets
someone paste a raw Canvas user ID or sub-account ID instead of a
search term — excel_io.py's batch parsing goes through this.

Ported verbatim from the reference's ``app/ids.py``.
"""

from __future__ import annotations


def to_canvas_id(value: object, label: str) -> int:
    """
    Coerce `value` to a Canvas ID (int). Goes through float() rather
    than a bare int() because openpyxl hands back numeric cells as
    float even when the user typed a plain integer (12345 -> 12345.0)
    — int("12345.0") raises, int(float("12345.0")) doesn't — and this
    handles both that and a plain string/int the same way.

    Raises ValueError, with `label` (e.g. "the Professor column")
    named in the message, on anything that isn't a valid ID —
    including booleans, which pass isinstance(x, int) in Python but
    were never meant to be one here.
    """
    try:
        if isinstance(value, bool):
            raise ValueError
        return int(float(value))
    except (TypeError, ValueError):
        raise ValueError(f"'{value}' in {label} isn't a valid Canvas ID.")
