"""Unit tests for the upload_blanks background job."""

from __future__ import annotations

import pytest

from elearning_shared.jobs import JobRegistry
from tools.upload_blanks import service
from tools.upload_blanks.exceptions import PlanError
from tools.upload_blanks.orchestration import run_upload_blanks
from tools.upload_blanks.tests.fake_canvas import ASSIGNMENT_ID, COURSE_ID, FakeCanvas


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    """Point the job at account 1 and start each test with an empty search cache."""
    monkeypatch.setenv("CANVAS_ACCOUNT_ID", "1")
    service.clear_list_cache()


def _request(student_ids, omit_ids=()):
    """An upload request for the fake course's assignment."""
    return {"course_id": COURSE_ID, "assignment_id": ASSIGNMENT_ID,
            "student_ids": list(student_ids), "omit_ids": list(omit_ids)}


async def _run(fake, request):
    """Run the job to completion through a real JobRegistry; return (job, events)."""
    canvas = fake.client()
    registry = JobRegistry()
    job = registry.submit(tool="upload_blanks", work=lambda j: run_upload_blanks(j, request, canvas=canvas))
    events = [e async for e in job.stream()]
    return job, events


def _by_id(job):
    """Result rows keyed by student id."""
    return {r["student_id"]: r for r in job.result["rows"]}


async def test_uploads_for_every_previewed_student():
    """Every previewed student who still needs one gets a blank."""
    fake = FakeCanvas()
    job, events = await _run(fake, _request([1, 2, 3]))
    assert sorted(fake.submitted_for) == [1, 2, 3]
    assert job.result["stats"]["counts"] == {"uploaded": 3, "failed": 0, "skipped": 0}
    assert all(r["status"] == "uploaded" and r["submitted_at"] for r in job.result["rows"])
    progress = [e.data for e in events if e.type == "progress" and "completed" in e.data]
    assert progress[-1]["completed"] == 3 and progress[-1]["pct"] == 100


async def test_student_who_submitted_since_preview_is_skipped():
    """Someone who submitted after the preview is not given a blank."""
    fake = FakeCanvas()
    fake.submit(2)
    job, _ = await _run(fake, _request([1, 2, 3]))
    assert sorted(fake.submitted_for) == [1, 3]
    assert _by_id(job)[2]["status"] == "skipped"
    assert _by_id(job)[2]["detail"] == "Submitted since the preview"


async def test_student_not_in_preview_is_never_uploaded_for():
    """A student who became eligible after the preview is left out and counted."""
    fake = FakeCanvas()
    job, events = await _run(fake, _request([1, 2]))
    assert sorted(fake.submitted_for) == [1, 2]
    assert 3 not in _by_id(job)
    assert job.result["stats"]["not_previewed"] == 1
    assert any(e.type == "warning" and "after the preview" in e.data["message"] for e in events)


async def test_student_who_left_the_course_is_skipped():
    """A previewed student no longer enrolled is skipped with the reason."""
    fake = FakeCanvas()
    fake.enrollments = fake.enrollments[:2]
    job, _ = await _run(fake, _request([1, 2, 3]))
    assert _by_id(job)[3]["detail"] == "No longer an active student in the course"


async def test_omitted_students_are_not_uploaded_for():
    """Omitted students are never uploaded for, even if previewed ids include them."""
    fake = FakeCanvas()
    job, _ = await _run(fake, _request([1, 2], omit_ids=[2]))
    assert fake.submitted_for == [1]
    assert _by_id(job)[2]["detail"] == "Omitted"


async def test_one_failure_does_not_stop_the_others():
    """A student Canvas rejects is reported failed; the rest still upload."""
    fake = FakeCanvas()
    fake.fail_upload_for = {2}
    job, events = await _run(fake, _request([1, 2, 3]))
    assert job.status.value == "succeeded"
    assert sorted(fake.submitted_for) == [1, 3]
    assert _by_id(job)[2]["status"] == "failed" and "400" in _by_id(job)[2]["detail"]
    assert job.result["stats"]["counts"]["failed"] == 1
    assert any(e.type == "warning" and "failed" in e.data["message"] for e in events)


async def test_unuploadable_assignment_fails_the_job():
    """If the assignment stopped accepting uploads, the whole run fails with the reason."""
    fake = FakeCanvas()
    fake.assignment["submission_types"] = ["online_text_entry"]
    job, _ = await _run(fake, _request([1]))
    assert job.status.value == "failed"
    assert "does not accept file uploads" in job.error
    assert fake.submitted_for == []


async def test_nobody_left_to_upload():
    """When everyone previewed has since submitted, nothing is uploaded and nothing fails."""
    fake = FakeCanvas()
    for uid in (1, 2, 3):
        fake.submit(uid)
    job, _ = await _run(fake, _request([1, 2, 3]))
    assert fake.submitted_for == []
    assert job.result["stats"]["counts"] == {"uploaded": 0, "failed": 0, "skipped": 3}


async def test_stats_describe_the_run():
    """Stats carry the assignment and the plan's group sizes."""
    fake = FakeCanvas()
    fake.submit(3)
    job, _ = await _run(fake, _request([1, 2]))
    stats = job.result["stats"]
    assert stats["assignment"]["name"] == "Paper 1"
    assert (stats["student_count"], stats["already_submitted"], stats["omitted"]) == (3, 1, 0)


def test_plan_error_is_an_elearning_error():
    """PlanError is an ElearningError, so the registry reports it as the job's error message."""
    from elearning_shared.exceptions import ElearningError
    assert issubclass(PlanError, ElearningError)
