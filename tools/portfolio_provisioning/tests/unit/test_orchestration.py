"""Unit tests for run_portfolio_provisioning_batch: events emitted, result shape, stats, and cancellation."""

from __future__ import annotations

import asyncio

import httpx

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.jobs import JobRegistry, JobStatus
from tools.portfolio_provisioning.models import ProvisionRequest
from tools.portfolio_provisioning.orchestration import run_portfolio_provisioning_batch

BASE_URL = "https://canvas.test"
TOKEN = "test-token"  # noqa: S105

SUB_ACCOUNTS = [
    {"id": 5, "name": "History", "parent_account_id": 212},
    {"id": 7, "name": "Theology", "parent_account_id": 300},
    {"id": 8, "name": "Theology", "parent_account_id": 301},
]
USERS = {
    "jsmith": [{"id": 100, "name": "John Smith", "email": "j@x.edu", "login_id": "jsmith"}],
    "smith": [
        {"id": 100, "name": "John Smith", "email": "j@x.edu", "login_id": "jsmith"},
        {"id": 101, "name": "Jane Smith", "email": "jane@x.edu", "login_id": "jasmith"},
    ],
}


def _handler(request: httpx.Request) -> httpx.Response:
    """Fake Canvas: sub-account tree, user search keyed by term, and successful writes."""
    path = request.url.path
    if path.endswith("/sub_accounts"):
        return httpx.Response(200, json=SUB_ACCOUNTS)
    if path.endswith("/users"):
        return httpx.Response(200, json=USERS.get(request.url.params["search_term"], []))
    if request.method == "POST" and path.endswith("/courses"):
        return httpx.Response(200, json={"id": 999})
    if request.method == "POST" and path.endswith("/enrollments"):
        return httpx.Response(200, json={"id": 5000})
    return httpx.Response(404)


def _canvas(handler=_handler) -> CanvasClient:
    """CanvasClient backed by the given fake handler."""
    return CanvasClient(
        base_url=BASE_URL, token=TOKEN,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


async def _run(requests, *, dry_run=True, skipped=None, canvas=None):
    """Submit the batch through a real JobRegistry, wait for it, and return (job, events)."""
    registry = JobRegistry()

    async def work(job):
        """Job body: the function under test."""
        return await run_portfolio_provisioning_batch(
            job, requests, dry_run, skipped or [], canvas=canvas or _canvas(),
        )

    job = registry.submit(tool="portfolio_provisioning", work=work)
    events = [e async for e in job.stream()]
    return job, events


MIXED = [
    ProvisionRequest(professor_query="jsmith", department_query="History"),
    ProvisionRequest(professor_query="smith", department_query="History"),
    ProvisionRequest(professor_query="nobody", department_query="History"),
    ProvisionRequest(professor_query="jsmith", department_query="Theology"),
]


async def test_emits_start_progress_per_row_and_result():
    """The stream is start, one progress per row (with pct), then the terminal result."""
    job, events = await _run(MIXED)
    types = [e.type for e in events]
    assert types == ["start", "progress", "progress", "progress", "progress", "result"]
    assert events[0].data == {"total": 4, "skipped": 0}
    assert [e.data["pct"] for e in events[1:5]] == [25, 50, 75, 100]
    assert events[1].data["desc"] == "jsmith -> History"
    assert job.status == JobStatus.SUCCEEDED


async def test_skipped_rows_emit_warning_and_are_returned():
    """Blank rows skipped at upload produce a warning event and appear in the result."""
    skipped = ["Row 3: blank Department"]
    job, events = await _run(MIXED[:1], skipped=skipped)
    warning = next(e for e in events if e.type == "warning")
    assert "1 row(s) skipped" in warning.data["message"]
    assert job.result["skipped"] == skipped
    assert job.result["stats"]["skipped"] == 1


async def test_stats_and_row_statuses_for_mixed_outcomes():
    """Success, professor ambiguity, not-found and department ambiguity are counted and labelled correctly."""
    job, _ = await _run(MIXED)
    result = job.result
    assert result["stats"] == {
        "dry_run": True, "total": 4, "succeeded": 1, "needs_review": 2, "failed": 1, "skipped": 0,
    }
    rows = result["rows"]
    assert [r["status"] for r in rows] == ["success", "needs_review", "failed", "needs_review"]
    assert rows[0]["course_code"] == "P-jsmith"
    assert rows[1]["ambiguous_field"] == "professor"
    assert rows[1]["candidate_ids"] == [100, 101]
    assert rows[2]["ambiguous_field"] is None
    assert rows[3]["ambiguous_field"] == "department"
    assert rows[3]["resolved_user"] == "John Smith"


async def test_report_rows_use_spaced_status_and_fold_candidates_into_detail():
    """report_rows say 'needs review' and list the candidates in the detail text for the xlsx."""
    job, _ = await _run(MIXED[1:2])
    [report] = job.result["report_rows"]
    assert report["status"] == "needs review"
    assert "Candidates: John Smith (j@x.edu); Jane Smith (jane@x.edu)" in report["detail"]
    assert report["course_id"] == ""


async def test_live_run_records_new_course_id():
    """Outside dry run the created course ID appears on the row and stats say dry_run False."""
    job, _ = await _run(MIXED[:1], dry_run=False)
    assert job.result["rows"][0]["course_id"] == 999
    assert job.result["stats"]["dry_run"] is False


async def test_cancel_during_a_write_stops_the_batch_before_later_rows():
    """Cancelling while a course create is in flight ends the job; no enrollment or later row is written."""
    posts: list[str] = []
    create_started = asyncio.Event()

    async def slow_handler(request: httpx.Request) -> httpx.Response:
        """Like _handler, but the course create hangs until cancelled."""
        if request.method == "POST":
            posts.append(request.url.path)
            if request.url.path.endswith("/courses"):
                create_started.set()
                await asyncio.sleep(3600)
        return _handler(request)

    registry = JobRegistry()
    requests = [
        ProvisionRequest(professor_query="jsmith", department_query="History"),
        ProvisionRequest(professor_query="jsmith", department_query="History"),
    ]

    async def work(job):
        """Job body: the function under test with the hanging Canvas."""
        return await run_portfolio_provisioning_batch(job, requests, False, [], canvas=_canvas(slow_handler))

    job = registry.submit(tool="portfolio_provisioning", work=work)
    await asyncio.wait_for(create_started.wait(), timeout=2)
    assert job.cancel() is True
    events = [e async for e in job.stream()]

    assert job.status == JobStatus.CANCELLED
    assert events[-1].type == "cancelled"
    assert posts == ["/api/v1/accounts/5/courses"]
