"""
Which Canvas a run reads and changes: Live (the dashboard's own Canvas),
Beta or Test, so a tool's bulk update can be tried out before it touches
live courses.

This is an exception to the dashboard's "no Canvas instance choice" form
convention (CONVENTIONS.md), kept to the tools that write in bulk:
Catechism Assessment and Respondus Settings. Promoted from
``tools/catechism_assessment/instance.py`` when Respondus became the
second consumer.

Beta and Test are copies of Live taken at their last refresh (Beta weekly,
Test every few weeks), so course and term ids match Live but anything
created since the refresh is missing there.
"""

from __future__ import annotations

import os
from urllib.parse import urlsplit, urlunsplit

from elearning_shared.clients.canvas_client import CanvasClient

INSTANCES = ("live", "beta", "test")
LABELS = {"live": "Live", "beta": "Beta", "test": "Test"}


def _derived_url(live_base_url: str, instance: str) -> str | None:
    """
    Instructure's naming: https://school.instructure.com has Beta at
    https://school.beta.instructure.com and Test at
    https://school.test.instructure.com. None if the live URL isn't of
    that form (then CANVAS_BASE_URL_<INSTANCE> must be set).
    """
    parts = urlsplit(live_base_url)
    host = parts.hostname or ""
    suffix = ".instructure.com"
    if not host.endswith(suffix) or host.count(".") != 2:
        return None
    school = host[: -len(suffix)]
    return urlunsplit((parts.scheme, f"{school}.{instance}{suffix}", "", "", ""))


def target(instance: str, live_base_url: str) -> tuple[str, str] | None:
    """
    ``(base_url, token)`` for Beta or Test, or None if it can't be worked out.

    URL: ``CANVAS_BASE_URL_<INSTANCE>``, else derived from the live URL.
    Token: ``CANVAS_TOKEN_<INSTANCE>``, else the live ``CANVAS_TOKEN``
    (a refresh copies live's tokens into Beta and Test, so a live token
    made before the last refresh works there).
    """
    if instance not in ("beta", "test"):
        return None
    key = instance.upper()
    url = (os.environ.get(f"CANVAS_BASE_URL_{key}") or "").rstrip("/") or _derived_url(live_base_url, instance)
    token = os.environ.get(f"CANVAS_TOKEN_{key}") or os.environ.get("CANVAS_TOKEN")
    if not url or not token:
        return None
    return url, token


def describe(instance: str, canvas: CanvasClient) -> dict:
    """``{"key", "label", "host", "configured"}`` for one instance; never the token."""
    if instance == "live":
        return {"key": "live", "label": LABELS["live"], "host": urlsplit(canvas.base_url).hostname,
                "configured": True}
    found = target(instance, canvas.base_url)
    return {"key": instance, "label": LABELS[instance],
            "host": urlsplit(found[0]).hostname if found else None, "configured": found is not None}


def not_configured_message(instance: str) -> str:
    """What to set when Beta or Test can't be used."""
    key = instance.upper()
    return (f"Canvas {LABELS.get(instance, instance)} is not configured: set CANVAS_BASE_URL_{key} "
            f"(and CANVAS_TOKEN_{key} if the live token doesn't work there).")


def client_for(instance: str, canvas: CanvasClient) -> CanvasClient:
    """
    The client for a run: Live is the shared injected client; Beta or Test
    is a client for that Canvas that borrows the shared connection pool
    (so nothing needs closing) but not the persistent cache, whose keys
    don't include the host. Raises ValueError if the instance can't be used.
    """
    if instance == "live":
        return canvas
    found = target(instance, canvas.base_url)
    if found is None:
        raise ValueError(not_configured_message(instance))
    base_url, token = found
    return CanvasClient(base_url=base_url, token=token, cache=None, http_client=canvas.http_client)
