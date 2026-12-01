"""Ported from the reference — app/ids.py's to_canvas_id() coercion rules."""

import pytest

from tools.portfolio_provisioning.ids import to_canvas_id


def test_to_canvas_id_plain_int():
    """An int passes through unchanged."""
    assert to_canvas_id(12345, "label") == 12345


def test_to_canvas_id_string():
    """A numeric string is converted to an int."""
    assert to_canvas_id("12345", "label") == 12345


def test_to_canvas_id_float_from_excel():
    """A whole-number float from Excel is converted to an int."""
    assert to_canvas_id(12345.0, "label") == 12345


def test_to_canvas_id_rejects_bool():
    """True/False are rejected even though Python treats them as ints."""
    with pytest.raises(ValueError, match="label"):
        to_canvas_id(True, "label")


def test_to_canvas_id_rejects_garbage():
    """Non-numeric text is rejected with the label in the message."""
    with pytest.raises(ValueError, match="label"):
        to_canvas_id("not-a-number", "label")


def test_to_canvas_id_rejects_none():
    """An empty (None) cell is rejected."""
    with pytest.raises(ValueError):
        to_canvas_id(None, "label")
