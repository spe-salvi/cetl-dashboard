"""
Tests for Tenure & Promotion's overwrite option: after each new copy is
confirmed, old courses directly in the destination sub-account with the
same course code are deleted; everything else is left alone.
"""

from __future__ import annotations

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from tools.portfolio_copy import canvas_ops
from tools.portfolio_copy.exceptions import CourseCopyError
from tools.portfolio_copy.profiles import FACULTY_AWARDS, TENURE_PROMOTION, with_code_prefix
from tools.portfolio_copy.service import PortfolioCopyService

BASE_URL = "https://canvas.test"
DEST = 368

# Portfolios found by the email search, keyed by username.
SOURCES = {
    "jsmith": {"id": 101, "name": "Smith Portfolio", "course_code": "P-JSMITH"},
    "ajones": {"id": 102, "name": "Jones Portfolio", "course_code": "P-AJONES"},
}

# What is already in the destination sub-account (and one child account).
EXISTING = [
    {"id": 501, "name": "Smith Portfolio R", "course_code": "P-JSMITH-R", "account_id": DEST},
    {"id": 502, "name": "Smith Portfolio R", "course_code": "P-JSMITH-R", "account_id": DEST},
    {"id": 503, "name": "Brown Portfolio R", "course_code": "P-BBROWN-R", "account_id": DEST},
    # Same code but in a child sub-account: must never be touched.
    {"id": 504, "name": "Smith Portfolio R", "course_code": "P-JSMITH-R", "account_id": 9999},
    # Close but not exact: case differs.
    {"id": 505, "name": "Jones", "course_code": "p-ajones-r", "account_id": DEST},
]


class FakeCanvas:
    """Fake Canvas that records every call in order and can be told to fail steps."""

    def __init__(self, *, existing=None, fail_list=False, fail_delete=(), migration_state="completed"):
        self.calls: list[tuple[str, str]] = []
        self.existing = EXISTING if existing is None else existing
        self.fail_list = fail_list
        self.fail_delete = set(fail_delete)
        self.migration_state = migration_state
        self._next_id = 900

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append((request.method, path))
        if request.method == "GET" and path == f"/api/v1/accounts/{DEST}":
            return httpx.Response(200, json={"id": DEST})
        if request.method == "GET" and "search_term" in str(request.url):
            term = request.url.params["search_term"]
            return httpx.Response(200, json=[SOURCES[term]] if term in SOURCES else [])
        if request.method == "GET" and path == f"/api/v1/accounts/{DEST}/courses":
            if self.fail_list:
                return httpx.Response(403, json={"errors": "forbidden"})
            return httpx.Response(200, json=self.existing)
        if request.method == "POST" and path.endswith("/courses"):
            self._next_id += 1
            return httpx.Response(200, json={"id": self._next_id})
        if request.method == "POST" and "content_migrations" in path:
            return httpx.Response(200, json={"id": 1, "progress_url": f"{BASE_URL}/api/v1/progress/1"})
        if request.method == "GET" and "/progress/" in path:
            return httpx.Response(200, json={"workflow_state": self.migration_state, "message": "boom"})
        if request.method == "DELETE" and path.startswith("/api/v1/courses/"):
            course_id = int(path.rsplit("/", 1)[1])
            assert request.url.params["event"] == "delete"
            if course_id in self.fail_delete:
                return httpx.Response(403, json={"errors": "forbidden"})
            return httpx.Response(200, json={"delete": True})
        return httpx.Response(404, json={})

    def deleted(self) -> list[int]:
        return [int(p.rsplit("/", 1)[1]) for m, p in self.calls if m == "DELETE"]

    def writes(self) -> list[tuple[str, str]]:
        return [c for c in self.calls if c[0] != "GET"]


def _service(fake, profile=TENURE_PROMOTION):
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    canvas = CanvasClient(base_url=BASE_URL, token="t", http_client=http)  # noqa: S106
    return PortfolioCopyService(canvas=canvas, profile=profile, copy_poll_interval=0, copy_timeout_seconds=0)


@pytest.mark.asyncio
async def test_overwrite_deletes_only_exact_code_matches_in_the_destination():
    """Both old P-JSMITH-R copies in 368 go; the child-account one, other codes and case variants stay."""
    fake = FakeCanvas()
    summary = await _service(fake).run(dry_run=False, emails=["jsmith@x.edu", "ajones@x.edu"], overwrite=True)
    assert sorted(fake.deleted()) == [501, 502]
    by_user = {r.username: r for r in summary.results}
    assert by_user["jsmith"].success and by_user["jsmith"].deleted_ids == [501, 502]
    assert by_user["ajones"].success and by_user["ajones"].deleted_ids == []
    assert summary.overwrite is True and summary.old_courses_deleted == 2


@pytest.mark.asyncio
async def test_overwrite_deletes_only_after_the_copy_is_confirmed():
    """The deletes come after the new course's migration has reported completed."""
    fake = FakeCanvas()
    await _service(fake).run(dry_run=False, emails=["jsmith@x.edu"], overwrite=True)
    first_delete = next(i for i, (m, _) in enumerate(fake.calls) if m == "DELETE")
    last_progress = max(i for i, (_, p) in enumerate(fake.calls) if "/progress/" in p)
    assert last_progress < first_delete


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["failed", "running"])
async def test_failed_or_timed_out_copy_deletes_nothing(state):
    """If the new copy fails (or times out), the old copies are kept."""
    fake = FakeCanvas(migration_state=state)
    summary = await _service(fake).run(dry_run=False, emails=["jsmith@x.edu"], overwrite=True)
    assert fake.deleted() == []
    assert not summary.results[0].success
    assert summary.results[0].deleted_ids == []


@pytest.mark.asyncio
async def test_dry_run_lists_what_would_be_deleted_without_writing():
    """A dry run reads the destination and reports matches, but sends no writes."""
    fake = FakeCanvas()
    summary = await _service(fake).run(dry_run=True, emails=["jsmith@x.edu"], overwrite=True)
    assert fake.writes() == []
    assert summary.results[0].deleted_ids == [501, 502]
    assert summary.old_courses_deleted == 2


@pytest.mark.asyncio
async def test_without_overwrite_nothing_is_listed_or_deleted():
    """Overwrite off: behaves as before, no destination listing and no deletes."""
    fake = FakeCanvas()
    summary = await _service(fake).run(dry_run=False, emails=["jsmith@x.edu"])
    assert fake.deleted() == []
    assert ("GET", f"/api/v1/accounts/{DEST}/courses") not in fake.calls
    assert summary.overwrite is False and summary.results[0].deleted_ids == []


@pytest.mark.asyncio
async def test_unlistable_destination_fails_the_run_before_any_write():
    """If the destination can't be listed, the run stops before creating or deleting anything."""
    fake = FakeCanvas(fail_list=True)
    with pytest.raises(Exception):
        await _service(fake).run(dry_run=False, emails=["jsmith@x.edu"], overwrite=True)
    assert fake.writes() == []


@pytest.mark.asyncio
async def test_failed_delete_marks_the_row_failed_and_keeps_going():
    """A rejected delete is reported (with the new course id) and the other deletes still happen."""
    fake = FakeCanvas(fail_delete={501})
    summary = await _service(fake).run(dry_run=False, emails=["jsmith@x.edu"], overwrite=True)
    row = summary.results[0]
    assert not row.success
    assert row.dest_id == 901 and row.deleted_ids == [502]
    assert "could not delete old course(s) 501" in row.error
    assert summary.copies_failed == 1 and summary.old_courses_deleted == 1


@pytest.mark.asyncio
async def test_overwrite_matches_the_custom_prefix_code():
    """With a custom prefix, the match is on the new code (TP-JSMITH-R), so the old P- copies stay."""
    existing = EXISTING + [{"id": 601, "name": "x", "course_code": "TP-JSMITH-R", "account_id": DEST}]
    fake = FakeCanvas(existing=existing)
    profile = with_code_prefix(TENURE_PROMOTION, "TP-")
    await _service(fake, profile).run(dry_run=False, emails=["jsmith@x.edu"], overwrite=True)
    assert fake.deleted() == [601]


@pytest.mark.asyncio
async def test_overwrite_never_deletes_the_source_portfolio():
    """A source that happens to sit in the destination with the new code is not deleted."""
    existing = [{"id": 101, "name": "Smith", "course_code": "P-JSMITH-R", "account_id": DEST}]
    fake = FakeCanvas(existing=existing)
    await _service(fake).run(dry_run=False, emails=["jsmith@x.edu"], overwrite=True)
    assert fake.deleted() == []


@pytest.mark.asyncio
async def test_profile_without_overwrite_support_refuses_it():
    """Faculty Awards doesn't support overwrite, so asking for it is an error before any Canvas call."""
    fake = FakeCanvas()
    with pytest.raises(ValueError):
        await _service(fake, FACULTY_AWARDS).run(dry_run=True, overwrite=True)
    assert fake.calls == []


@pytest.mark.asyncio
async def test_delete_course_raises_when_canvas_does_not_confirm():
    """delete_course only returns once Canvas answers {"delete": true}."""
    def handler(request):
        return httpx.Response(200, json={})

    canvas = CanvasClient(base_url=BASE_URL, token="t",  # noqa: S106
                          http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    with pytest.raises(CourseCopyError):
        await canvas_ops.delete_course(canvas, 5)
