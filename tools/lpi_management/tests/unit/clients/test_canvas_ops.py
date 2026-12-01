"""
Ported from the reference's tests/clients/test_canvas.py, adapted onto
the shared CanvasClient/httpx.MockTransport pattern used elsewhere in
this monorepo: instead of handing fetch_instructor_names a raw
httpx.AsyncClient, we build a CanvasClient whose underlying http_client
is the mock-transport client, and pass that in (see canvas_ops.py's
module docstring for the adaptation rationale).
"""
import httpx
import pandas as pd
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError

from tools.lpi_management.canvas_ops import fetch_instructor_names, normalize_sis_id

FAKE_CANVAS_USERS = {
    "300001": (200, {"id": 1, "name": "Dana Sample", "sortable_name": "Sample, Dana"}),
    "33870": (200, {"id": 2, "name": "Jane Smith", "sortable_name": "Smith, Jane"}),
    "999999": (404, None),  # an ID Canvas has never heard of
}


def fake_canvas_handler(request: httpx.Request) -> httpx.Response:
    """Answer a user lookup from FAKE_CANVAS_USERS, keyed by the SIS ID at the end of the URL."""
    sis_id = request.url.path.rsplit(":", 1)[-1]
    status, body = FAKE_CANVAS_USERS.get(sis_id, (404, None))
    if body is None:
        return httpx.Response(status)
    return httpx.Response(status, json=body)


def make_fake_canvas(handler=fake_canvas_handler) -> CanvasClient:
    """Build a CanvasClient backed by an httpx MockTransport running `handler`."""
    transport = httpx.MockTransport(handler)
    http_client = httpx.AsyncClient(transport=transport)
    return CanvasClient(base_url="https://fake.instructure.com", token="fake-token", http_client=http_client)


def test_normalize_sis_id_strips_the_float_decimal():
    """A float SIS ID like 300001.0 becomes the plain string "300001"."""
    assert normalize_sis_id(300001.0) == "300001"
    assert normalize_sis_id("300001") == "300001"


@pytest.mark.asyncio
async def test_found_and_missing_instructors():
    """Known IDs get names; a 404 ID is recorded with a blank name instead of failing."""
    canvas = make_fake_canvas()
    result = await fetch_instructor_names([300001.0, "33870", "999999"], canvas)

    lookup = dict(zip(result["sis_id"], result["name"]))
    assert lookup["300001"] == "Dana Sample"
    assert lookup["33870"] == "Jane Smith"
    assert pd.isna(lookup["999999"])  # 404 -> recorded as missing, not a crash


@pytest.mark.asyncio
async def test_sortable_name_splits_into_last_and_first():
    """Canvas's "Last, First" sortable_name is split into last_name and first_name."""
    canvas = make_fake_canvas()
    result = await fetch_instructor_names([300001.0], canvas)

    row = result.iloc[0]
    assert row["last_name"] == "Sample"
    assert row["first_name"] == "Dana"


@pytest.mark.asyncio
async def test_duplicate_ids_are_only_looked_up_once():
    """The same instructor on many sections costs only one Canvas call."""
    call_count = {"n": 0}

    def counting_handler(request: httpx.Request) -> httpx.Response:
        """Fake Canvas that counts how many lookups it receives."""
        call_count["n"] += 1
        return httpx.Response(200, json={"id": 1, "name": "Dana Sample", "sortable_name": "Sample, Dana"})

    canvas = make_fake_canvas(counting_handler)

    await fetch_instructor_names([300001.0, 300001.0, 300001.0], canvas)

    assert call_count["n"] == 1


@pytest.mark.asyncio
async def test_server_error_raises_canvas_api_error():
    """A Canvas 500 is raised as CanvasApiError rather than treated as a missing user."""
    def error_handler(request: httpx.Request) -> httpx.Response:
        """Fake Canvas that always returns 500."""
        return httpx.Response(500)

    canvas = make_fake_canvas(error_handler)

    with pytest.raises(CanvasApiError):
        await fetch_instructor_names([300001.0], canvas)


@pytest.mark.asyncio
async def test_empty_id_list_returns_empty_result_not_crashed():
    """No IDs in gives an empty table with the expected columns."""
    canvas = make_fake_canvas()
    result = await fetch_instructor_names([], canvas)

    assert len(result) == 0
    assert list(result.columns) == ["sis_id", "name", "last_name", "first_name"]
