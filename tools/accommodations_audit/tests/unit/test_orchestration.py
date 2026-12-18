"""
Unit tests for orchestration.run_audit -- the whole pipeline submitted as a job.

Canvas is replaced by an in-memory ``_FakeRepo`` (swapped in for
``CanvasRepo``), the stored approved report by a monkeypatched
``report_store.load_stored``, and the job by a recorder that captures
emitted events. Nothing touches the network or the data directory.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from tools.accommodations_audit import orchestration as orch
from tools.accommodations_audit.gold_standard import (
    ApprovedAccommodation,
    GoldStandardLoadResult,
)
from tools.accommodations_audit.models.audit import AuditRow
from tools.accommodations_audit.models.canvas import Course, Quiz, Submission, Term, User
from tools.accommodations_audit.repos.base import AccommodationType

COURSE = Course(
    course_id=10, name="Ethics", course_code="PHL 212",
    sis_course_id="202610-PHL-212-OL-C", enrollment_term_id=5,
)


def _submission(user_id: int, extra_time: int) -> Submission:
    """A completed classic-quiz submission for quiz 100 with the given extra minutes."""
    return Submission(
        user_id=user_id, course_id=10, quiz_id=100, engine="classic",
        submission_id=user_id, attempt=1, extra_attempts=0, extra_time=extra_time,
        date="past", attempts_left=0, participant_session_id=None, quiz_session_id=None,
    )



def _collapsed(types: list[str]) -> list[str]:
    """Event types with repeats in a row folded into one ("progress" x N -> "progress")."""
    return [t for i, t in enumerate(types) if i == 0 or types[i - 1] != t]


def _step_progress(job) -> list[dict]:
    """The progress events after "start" (the per-quiz and per-step ones)."""
    kinds = [k for k, _ in job.events]
    after = kinds.index("start") + 1
    return [data for kind, data in job.events[after:] if kind == "progress"]


class _FakeRepo:
    """In-memory stand-in for CanvasRepo: one course, one classic quiz, three students."""

    def __init__(self):
        """Seed the course/quiz/submission/user data and an empty LTI warning list."""
        self.lti_warnings: list[str] = []
        self.list_courses_calls: list[int] = []
        self.users = {
            1: User(id=1, sortable_name="Smith, Jo", sis_user_id="S1"),
            2: User(id=2, sortable_name="Doe, Al", sis_user_id="S2"),
            3: User(id=3, sortable_name="Student, Test", sis_user_id=None),
        }

    async def list_courses(self, *, term_id, engine):
        """Return the single course for term 5, nothing for other terms."""
        self.list_courses_calls.append(term_id)
        return [COURSE] if term_id == 5 else []

    async def get_course_by_id(self, course_id):
        """Return the course if the ID matches."""
        return COURSE if course_id == 10 else None

    async def get_course(self, *, term_id, course_id, engine):
        """Return the course if the ID matches."""
        return COURSE if course_id == 10 else None

    async def list_quizzes(self, *, course_id, engine):
        """One classic quiz in course 10; no New Quizzes."""
        if engine != "classic":
            return []
        return [Quiz(course_id=10, quiz_id=100, engine="classic", title="Quiz 1")]

    async def get_quiz(self, *, course_id, quiz_id, engine):
        """Look the quiz up in list_quizzes."""
        return next((q for q in await self.list_quizzes(course_id=course_id, engine=engine)
                     if q.quiz_id == quiz_id), None)

    async def list_submissions(self, *, course_id, quiz_id, engine):
        """Student 1 has extra time, student 2 doesn't, student 3 is the test student."""
        return [_submission(1, 30), _submission(2, 0), _submission(3, 0)]

    async def list_participants(self, *, course_id, quiz_id, engine):
        """No LTI participants (classic-only fixture)."""
        return []

    async def list_items(self, *, course_id, quiz_id, engine):
        """No New Quiz items (classic-only fixture)."""
        return []

    async def list_terms(self):
        """The one term the course belongs to."""
        return [Term(term_id=5, name="Fall 2026", sis_term_id=None)]

    async def get_user(self, user_id):
        """Return the seeded user profile."""
        return self.users.get(user_id)


class _RecordingJob:
    """Minimal job: run_audit only needs an id and emit()."""

    def __init__(self):
        """Start with no recorded events."""
        self.id = "job-1"
        self.events: list[tuple[str, dict]] = []

    def emit(self, event_type, **data):
        """Record the event instead of queueing it for SSE."""
        self.events.append((event_type, data))

    def types(self) -> list[str]:
        """The event types emitted so far, in order."""
        return [t for t, _ in self.events]


class _FakeProvider:
    """Stand-in for LtiParticipantProvider that records whether it was closed."""

    instances: list["_FakeProvider"] = []

    def __init__(self, **kwargs):
        """Remember construction args and register this instance."""
        self.kwargs = kwargs
        self.closed = False
        _FakeProvider.instances.append(self)

    async def close(self):
        """Mark the provider (and its browser) as closed."""
        self.closed = True


@pytest.fixture
def repo(monkeypatch):
    """Patch run_audit's collaborators and hand back the fake repo it will use."""
    fake = _FakeRepo()
    built = {}

    def _make_repo(client, **kwargs):
        """Capture CanvasRepo's construction kwargs and return the fake."""
        built.update(kwargs)
        return fake

    fake.built_with = built
    _FakeProvider.instances = []
    monkeypatch.setattr(orch, "CanvasRepo", _make_repo)
    monkeypatch.setattr(orch, "LtiParticipantProvider", _FakeProvider)
    monkeypatch.setattr(orch, "LtiIdCache", lambda cache: None)
    monkeypatch.setattr(
        orch, "settings",
        SimpleNamespace(canvas_account_id=1, canvas_base_url="https://canvas.test"),
    )
    monkeypatch.setattr(orch.report_store, "load_stored", lambda: None)
    return fake


def _canvas_and_cache():
    """Objects with just the counters RunMetrics reads at snapshot time."""
    canvas = SimpleNamespace(request_count=0, error_count=0, http_client=None)
    cache = SimpleNamespace(hits=0, misses=0)
    return canvas, cache


async def _run(request_data: dict, job=None):
    """Run the audit with fake canvas/cache and return (result, job)."""
    job = job or _RecordingJob()
    canvas, cache = _canvas_and_cache()
    result = await orch.run_audit(job, request_data, canvas=canvas, cache=cache)
    return result, job


def _approved(student_id="S1", course_key="PHL-212-OL-C", request_id="R1"):
    """One approved extra-time record from the gold-standard report."""
    return ApprovedAccommodation(
        request_id=request_id, student_id=student_id, last_name="Smith", first_name="Jo",
        email=None, semester_requested=None, nonacademic=False, course_raw=None,
        course_key=course_key, instructor=None, campus=None,
        accommodation_raw="Extended Test Time 1.5x",
        accommodation_type=AccommodationType.EXTRA_TIME, approved_at=None,
    )


def _report(records):
    """Wrap records as a parsed stored report."""
    return GoldStandardLoadResult(
        records=records, total_rows=len(records), approved_rows=len(records),
        canvas_relevant_rows=len(records), unparseable_course_rows=0,
    )


CLASSIC_EXTRA_TIME = {"engine": "classic", "types": ["extra_time"]}


# ---------------------------------------------------------------------------
# Course-scoped run
# ---------------------------------------------------------------------------

class TestCourseScopedRun:
    """Auditing one course end to end."""

    async def test_rows_are_enriched_and_serialised(self, repo):
        """Each row carries course, quiz, term and student display fields as plain JSON values."""
        result, _ = await _run({"course": "10", **CLASSIC_EXTRA_TIME})

        by_user = {r["user_id"]: r for r in result["rows"]}
        row = by_user[1]
        assert row["accommodation_type"] == "extra_time"
        assert row["has_accommodation"] is True
        assert row["details"] == {"extra_time": 30}
        assert row["course_name"] == "Ethics"
        assert row["sis_course_id"] == "202610-PHL-212-OL-C"
        assert row["quiz_title"] == "Quiz 1"
        assert row["term_name"] == "Fall 2026"
        assert row["user_name"] == "Smith, Jo"
        assert row["sis_user_id"] == "S1"
        assert by_user[2]["has_accommodation"] is False

    async def test_quiz_search_keeps_course_details_and_reconciles(self, repo, monkeypatch):
        """One quiz still carries the course, so its SIS ID matches the CAS approval (not "missing")."""
        monkeypatch.setattr(orch.report_store, "load_stored", lambda: _report([_approved()]))
        result, _ = await _run({"course": "10", "quiz": "100", **CLASSIC_EXTRA_TIME})

        row = next(r for r in result["rows"] if r["user_id"] == 1)
        assert (row["course_name"], row["sis_course_id"], row["term_name"]) == (
            "Ethics", "202610-PHL-212-OL-C", "Fall 2026")
        assert result["reconciliation"]["summary"]["ok"] == 1

    async def test_test_student_rows_are_dropped(self, repo):
        """A student with no SIS user ID (Canvas's test student) is filtered out of the result."""
        result, _ = await _run({"course": "10", **CLASSIC_EXTRA_TIME})
        assert sorted(r["user_id"] for r in result["rows"]) == [1, 2]

    async def test_events_are_start_progress_enrich(self, repo):
        """A planning message, start (with step total), progress per quiz and per step, then enrich."""
        _, job = await _run({"course": "10", **CLASSIC_EXTRA_TIME})
        assert _collapsed(job.types()) == ["progress", "start", "progress", "enrich"]
        assert job.events[0][1]["desc"] == "Finding courses and quizzes…"
        start = next(data for kind, data in job.events if kind == "start")
        assert start["total"] == 1 and start["engines"] == ["classic"]
        step_events = _step_progress(job)
        last = step_events[-1]
        assert (last["completed"], last["total"], last["pct"]) == (1, 1, 100)
        assert last["desc"].endswith(": done")

    async def test_progress_moves_quiz_by_quiz(self, repo):
        """Inside one course the bar moves per quiz, before the course is finished."""
        _, job = await _run({"course": "10", **CLASSIC_EXTRA_TIME})
        quiz_events = [e for e in _step_progress(job) if ": quiz " in e["desc"]]
        assert quiz_events, "expected at least one per-quiz progress event"
        assert all(e["completed"] == 0 for e in quiz_events)
        pcts = [e["pct"] for e in _step_progress(job)]
        assert pcts == sorted(pcts)

    async def test_result_shape_without_report(self, repo):
        """With no stored report, the result notes the scope and has no reconciliation."""
        result, _ = await _run({"course": "10", **CLASSIC_EXTRA_TIME})
        assert result["scope_mode"] == "course"
        assert result["course_given"] is True
        assert result["reconciliation"] is None
        assert result["warnings"] == []
        assert result["metrics"]["counters"]["row_count"] == 2

    async def test_completion_log_line_formats(self, repo, caplog):
        """The 'complete' log message renders (regression: elapsed_seconds was passed uncalled)."""
        with caplog.at_level(logging.INFO, logger="tools.accommodations_audit.orchestration"):
            await _run({"course": "10", **CLASSIC_EXTRA_TIME})
        messages = [r.getMessage() for r in caplog.records]
        assert any("complete: 2 rows" in m for m in messages)

    async def test_lti_warnings_are_returned(self, repo):
        """Problems the repo recorded while reading LTI data come back as result warnings."""
        repo.lti_warnings.append("New quiz 7: couldn't read participants")
        result, _ = await _run({"course": "10", **CLASSIC_EXTRA_TIME})
        assert result["warnings"] == ["New quiz 7: couldn't read participants"]


# ---------------------------------------------------------------------------
# Term-scoped and empty runs
# ---------------------------------------------------------------------------

class TestTermScopedRun:
    """Auditing a whole term without a stored report."""

    async def test_term_without_report_sweeps_every_course(self, repo):
        """A term-only request with no report lists the term's courses and audits them."""
        result, _ = await _run({"term": "5", **CLASSIC_EXTRA_TIME})
        assert repo.list_courses_calls == [5]
        assert result["scope_mode"] == "term"
        assert result["course_given"] is False
        assert len(result["rows"]) == 2

    async def test_empty_term_reports_zero_steps(self, repo):
        """A term with no courses finishes with no rows and no progress after the planning message."""
        result, job = await _run({"term": "999", **CLASSIC_EXTRA_TIME})
        assert result["rows"] == []
        assert job.events[1] == ("start", {"total": 0, "engines": ["classic"]})
        assert _step_progress(job) == []


# ---------------------------------------------------------------------------
# Report-scoped runs
# ---------------------------------------------------------------------------

class TestReportScopedRun:
    """Auditing exactly the courses named by the stored approved-accommodations report."""

    async def test_without_stored_report_raises(self, repo):
        """report_scoped with nothing stored is a ValueError (the job fails with that message)."""
        with pytest.raises(ValueError, match="no report is stored"):
            await _run({"term": "5", "report_scoped": True, **CLASSIC_EXTRA_TIME})

    async def test_without_term_raises(self, repo, monkeypatch):
        """report_scoped needs a term to look the report's courses up in."""
        monkeypatch.setattr(orch.report_store, "load_stored", lambda: _report([_approved()]))
        with pytest.raises(ValueError, match="term is required"):
            await _run({"report_scoped": True, **CLASSIC_EXTRA_TIME})

    async def test_compares_against_report(self, repo, monkeypatch):
        """The report's course is audited and its approval for S1 is reconciled as ok."""
        monkeypatch.setattr(orch.report_store, "load_stored", lambda: _report([_approved()]))
        result, _ = await _run({"term": "5", "report_scoped": True, **CLASSIC_EXTRA_TIME})

        assert result["scope_mode"] == "report"
        comparison = result["reconciliation"]
        assert comparison["summary"]["ok"] == 1
        assert comparison["scope"]["mode"] == "report"
        assert comparison["scope"]["report_rows_compared"] == 1

    async def test_unresolved_report_courses_become_a_warning(self, repo, monkeypatch):
        """Report courses that don't exist in the term are listed in a warning, not silently skipped."""
        monkeypatch.setattr(
            orch.report_store, "load_stored",
            lambda: _report([_approved(), _approved(course_key="BIO-101-OL-A", request_id="R2")]),
        )
        result, _ = await _run({"term": "5", "report_scoped": True, **CLASSIC_EXTRA_TIME})

        assert result["reconciliation"]["scope"]["unresolved_course_keys"] == ["BIO-101-OL-A"]
        assert len(result["warnings"]) == 1
        assert "1 course(s)" in result["warnings"][0]
        assert "BIO-101-OL-A" in result["warnings"][0]


# ---------------------------------------------------------------------------
# LTI provider lifecycle
# ---------------------------------------------------------------------------

class TestLtiProvider:
    """When the New Quiz LTI browser is started, and that it is always closed."""

    async def test_classic_only_run_builds_no_provider(self, repo):
        """A classic-only audit never needs New Quiz LTI data, so no browser is created."""
        await _run({"course": "10", **CLASSIC_EXTRA_TIME})
        assert _FakeProvider.instances == []
        assert repo.built_with["new_quiz_client"] is None

    async def test_new_engine_without_extra_time_builds_no_provider(self, repo):
        """New Quizzes only need LTI data for extra time; other types skip the browser."""
        await _run({"course": "10", "engine": "new", "types": ["spell_check"]})
        assert _FakeProvider.instances == []

    async def test_new_engine_extra_time_provider_is_wired_and_closed(self, repo):
        """New-engine extra-time audits hand the provider to the repo and close it afterwards."""
        await _run({"course": "10", "engine": "new", "types": ["extra_time"]})
        assert len(_FakeProvider.instances) == 1
        provider = _FakeProvider.instances[0]
        assert repo.built_with["new_quiz_client"] is provider
        assert provider.closed is True

    async def test_provider_is_closed_when_the_audit_fails(self, repo, monkeypatch):
        """The LTI browser is closed even if the pipeline raises partway through."""
        async def boom(**_kwargs):
            """Simulate a Canvas failure while listing quizzes."""
            raise RuntimeError("canvas down")

        monkeypatch.setattr(repo, "list_quizzes", boom)
        with pytest.raises(RuntimeError, match="canvas down"):
            await _run({"course": "10", "engine": "all", "types": ["extra_time"]})
        assert _FakeProvider.instances[0].closed is True


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class TestParseIdOrQuery:
    """_parse_id_or_query splits a form value into an ID or a name search."""

    def test_integer_string_is_an_id(self):
        """A numeric string is treated as a Canvas ID."""
        assert orch._parse_id_or_query("15435") == (15435, None)

    def test_text_is_a_query(self):
        """Anything non-numeric is a name/code search."""
        assert orch._parse_id_or_query("Fall 2026") == (None, "Fall 2026")

    def test_none_is_neither(self):
        """A missing value is neither an ID nor a query."""
        assert orch._parse_id_or_query(None) == (None, None)


class TestFilterReportableRows:
    """_filter_reportable_rows removes Canvas test-student rows."""

    @pytest.mark.parametrize("sis", [None, "None", "  "])
    def test_student_without_real_sis_id_is_dropped(self, sis):
        """Rows for a user whose SIS ID is missing, 'None', or blank are removed."""
        assert orch._filter_reportable_rows([AuditRow(user_id=1, sis_user_id=sis)]) == []

    def test_spell_check_rows_are_kept(self):
        """Quiz-item rows (no user) stay even though they have no SIS ID."""
        row = AuditRow(user_id=None, item_id=5)
        assert orch._filter_reportable_rows([row]) == [row]

    def test_real_student_is_kept(self):
        """A row with a genuine SIS ID is kept."""
        row = AuditRow(user_id=1, sis_user_id="S1")
        assert orch._filter_reportable_rows([row]) == [row]


# ---------------------------------------------------------------------------
# Split tests in the CAS comparison
# ---------------------------------------------------------------------------

from tools.accommodations_audit.models.canvas import (  # noqa: E402
    Enrollment, QuizAssignment, StudentOverride,
)


def _quiz_assignment(quiz_id, title, *, only_for=None, override_due=None, everyone_due="2026-03-01T04:59:00Z"):
    """A classic quiz assignment in course 10, optionally with one student's override."""
    overrides = ()
    if only_for is not None:
        overrides = (StudentOverride(override_id=quiz_id, student_ids=(only_for,),
                                     due_at=override_due, unlock_at=None, lock_at=None),)
    return QuizAssignment(
        course_id=10, assignment_id=quiz_id + 1000, quiz_id=quiz_id, engine="classic",
        title=title, due_at=everyone_due, unlock_at=None, lock_at=None,
        only_visible_to_overrides=False, overrides=overrides,
    )


def _split_record(student_id="S1"):
    """An approved split-test record for Jo Smith in PHL-212-OL-C."""
    rec = _approved(student_id=student_id, request_id="R9")
    rec.accommodation_type = AccommodationType.SPLIT_TEST
    rec.accommodation_raw = "Tests Divided for Separate Days"
    return rec


@pytest.fixture
def split_repo(repo):
    """The fake repo with a quiz list (one split copy for Jo Smith) and enrollments."""
    repo.assignment_calls = []
    repo.quiz_assignments = [
        _quiz_assignment(100, "Quiz 1"),
        _quiz_assignment(101, "Quiz 1 - Jo Smith (Part 1)"),
    ]

    async def list_quiz_assignments(*, course_id):
        """Every quiz in course 10 (records the call)."""
        repo.assignment_calls.append(course_id)
        return list(repo.quiz_assignments) if course_id == 10 else []

    async def list_enrollments(user_id, term_id=None):
        """Every seeded student takes course 10."""
        return [Enrollment(user_id=user_id, course_id=10)]

    repo.list_quiz_assignments = list_quiz_assignments
    repo.list_enrollments = list_enrollments
    return repo


class TestSplitTestComparison:
    """Split test is checked from the course quiz list; extra attempts are gone from the comparison."""

    async def test_split_copy_found_is_ok(self, split_repo, monkeypatch):
        """With only split test selected, no quiz is evaluated but the copy is found."""
        monkeypatch.setattr(orch.report_store, "load_stored", lambda: _report([_split_record()]))
        result, _ = await _run({"course": "10", "engine": "classic", "types": ["split_test"]})

        assert result["rows"] == []
        assert result["types"] == ["split_test"]
        [finding] = result["reconciliation"]["findings"]
        assert (finding["kind"], finding["quiz_id"]) == ("ok", 101)
        assert split_repo.assignment_calls == [10]
        assert {q["quiz_id"] for q in result["quiz_catalog"]} == {100, 101}

    async def test_only_selected_types_are_compared(self, split_repo, monkeypatch):
        """Unselected CAS approvals (split test here) don't show up as unchecked findings."""
        monkeypatch.setattr(
            orch.report_store, "load_stored", lambda: _report([_approved(), _split_record()]),
        )
        result, _ = await _run({"course": "10", **CLASSIC_EXTRA_TIME})

        comparison = result["reconciliation"]
        assert {f["accommodation_type"] for f in comparison["findings"]} == {"extra_time"}
        assert comparison["scope"]["report_rows_total"] == 1
        assert result["quiz_catalog"] is None
        assert split_repo.assignment_calls == []

    async def test_extra_attempt_is_not_a_comparison_type(self, split_repo):
        """An old 'extra_attempt' type is ignored by the comparison (it lives in the extensions report)."""
        result, _ = await _run({"course": "10", "engine": "classic", "types": ["extra_attempt", "extra_time"]})
        assert result["types"] == ["extra_time"]
        assert {r["accommodation_type"] for r in result["rows"]} == {"extra_time"}

    async def test_student_only_quiz_resolves_to_sis_id(self, split_repo, monkeypatch):
        """A copy assigned to one student is tagged with that student's SIS ID."""
        split_repo.quiz_assignments = [
            QuizAssignment(course_id=10, assignment_id=2000, quiz_id=200, engine="classic",
                           title="Midterm accommodation", due_at=None, unlock_at=None, lock_at=None,
                           only_visible_to_overrides=True,
                           overrides=(StudentOverride(1, (1,), None, None, None),)),
        ]
        monkeypatch.setattr(orch.report_store, "load_stored", lambda: _report([_split_record()]))
        result, _ = await _run({"course": "10", "engine": "classic", "types": ["split_test"]})

        assert result["quiz_catalog"][0]["student_only_sis_ids"] == ["S1"]
        assert result["reconciliation"]["findings"][0]["kind"] == "possible_match"

    async def test_user_search_with_only_split_test_still_compares(self, split_repo, monkeypatch):
        """A user search produces no rows for split test, but the searched student is still in scope."""
        monkeypatch.setattr(
            orch.report_store, "load_stored",
            lambda: _report([_split_record(), _split_record(student_id="S2")]),
        )
        result, _ = await _run({"user": "1", "engine": "classic", "types": ["split_test"]})

        assert result["searched_student_ids"] == ["S1"]
        findings = result["reconciliation"]["findings"]
        assert [(f["student_id"], f["kind"]) for f in findings] == [("S1", "ok")]


# ---------------------------------------------------------------------------
# Extensions & attempts report
# ---------------------------------------------------------------------------

async def _run_ext(request_data: dict):
    """Run the extensions report with fake canvas/cache and return (result, job)."""
    job = _RecordingJob()
    canvas, cache = _canvas_and_cache()
    result = await orch.run_extensions_report(job, request_data, canvas=canvas, cache=cache)
    return result, job


@pytest.fixture
def ext_repo(split_repo):
    """Student 2 has extra attempts; student 1 has a later due date; the test student has both."""
    split_repo.quiz_assignments = [
        _quiz_assignment(100, "Quiz 1", only_for=1, override_due="2026-03-04T04:59:00Z"),
        _quiz_assignment(102, "Quiz 2", only_for=3),
    ]

    async def list_submissions(*, course_id, quiz_id, engine):
        """Students 2 and 3 (the test student) were given 2 extra attempts."""
        subs = [_submission(1, 0), _submission(2, 0), _submission(3, 0)]
        return [
            s if s.user_id == 1 else Submission(
                **{**{f: getattr(s, f) for f in s.__dataclass_fields__}, "extra_attempts": 2})
            for s in subs
        ]

    split_repo.list_submissions = list_submissions
    return split_repo


class TestExtensionsReport:
    """run_extensions_report: who has a later date or extra attempts on a quiz, with no CAS report."""

    async def test_lists_extensions_and_attempts(self, ext_repo):
        """One row per granted student; students with neither, and the test student, are left out."""
        result, _ = await _run_ext({"course": "10", "engine": "classic"})

        assert result["report_kind"] == "extensions"
        assert result["reconciliation"] is None
        got = sorted((r["user_name"], r["accommodation_type"], r["quiz_id"]) for r in result["rows"])
        assert got == [("Doe, Al", "extra_attempt", 100), ("Smith, Jo", "date_extension", 100)]
        ext = next(r for r in result["rows"] if r["accommodation_type"] == "date_extension")
        assert ext["details"]["due_at"] == "2026-03-04T04:59:00Z"
        assert ext["details"]["compared_to_everyone"] == "later"
        assert ext["sis_user_id"] == "S1"

    async def test_classic_only_never_starts_the_lti_browser(self, ext_repo):
        """Classic quizzes need only REST data: no LTI provider, no browser login."""
        await _run_ext({"course": "10", "engine": "classic"})
        assert _FakeProvider.instances == []
        assert ext_repo.built_with["new_quiz_client"] is None

    async def test_new_quizzes_use_the_lti_login_and_close_it(self, ext_repo):
        """New Quiz attempts set on the Moderate page need the LTI participant data."""
        await _run_ext({"course": "10", "engine": "all"})
        [provider] = _FakeProvider.instances
        assert ext_repo.built_with["new_quiz_client"] is provider
        assert provider.closed

    async def test_lti_provider_closed_even_on_failure(self, ext_repo, monkeypatch):
        """A failure mid-report still closes the browser."""
        async def boom(**kwargs):
            """Simulate the Assignments call failing."""
            raise RuntimeError("canvas down")

        monkeypatch.setattr(ext_repo, "list_quiz_assignments", boom)
        with pytest.raises(RuntimeError):
            await _run_ext({"course": "10", "engine": "all"})
        assert _FakeProvider.instances[0].closed

    async def test_lti_warnings_are_reported(self, ext_repo):
        """Participant lookups that failed show up as warnings, not silent gaps."""
        ext_repo.lti_warnings.append("New quiz 5 (course 10): couldn't read participants.")
        result, _ = await _run_ext({"course": "10", "engine": "classic"})
        assert result["warnings"] == ["New quiz 5 (course 10): couldn't read participants."]

    async def test_same_date_overrides_are_left_out(self, ext_repo):
        """An override that keeps everyone's due date isn't reported as an extension."""
        ext_repo.quiz_assignments = [
            _quiz_assignment(100, "Quiz 1", only_for=1, override_due="2026-03-01T04:59:00Z"),
        ]
        result, _ = await _run_ext({"course": "10", "engine": "classic"})
        assert [r["accommodation_type"] for r in result["rows"]] == ["extra_attempt"]

    async def test_section_dates_are_the_baseline(self, ext_repo):
        """On a quiz with dates per section, a student is compared with their own section's dates."""
        from dataclasses import replace
        from tools.accommodations_audit.models.canvas import SectionOverride

        late_section = SectionOverride(override_id=7, section_id=55, due_at="2026-03-05T04:59:00Z",
                                       unlock_at=None, lock_at=None)
        quiz = _quiz_assignment(100, "Quiz 1", only_for=1, override_due="2026-03-04T04:59:00Z")
        ext_repo.quiz_assignments = [replace(
            quiz, only_visible_to_overrides=True, section_overrides=(late_section,),
            other_override_count=1,
        )]
        section_calls = []

        async def list_student_sections(*, course_id):
            """Student 1 is in the section whose quiz is due Mar 5."""
            section_calls.append(course_id)
            return {1: frozenset({55})}

        ext_repo.list_student_sections = list_student_sections
        result, _ = await _run_ext({"course": "10", "engine": "all"})
        # Due Mar 4 is earlier than the section's Mar 5, so it isn't an extension.
        assert [r["accommodation_type"] for r in result["rows"]] == ["extra_attempt"]
        assert section_calls == [10]

    async def test_canvas_error_skips_the_course_with_a_warning(self, ext_repo):
        """One course Canvas can't read is skipped and named; the report still finishes."""
        from elearning_shared.exceptions import CanvasApiError

        async def broken(**kwargs):
            """Simulate a 500 on the course's submissions."""
            raise CanvasApiError("Canvas API error 500", status_code=500)

        ext_repo.list_submissions = broken
        result, _ = await _run_ext({"course": "10", "engine": "classic"})
        assert result["rows"] == []
        assert any(w.startswith("Skipped ") and "500" in w for w in result["warnings"])

    async def test_reads_each_course_once_for_both_engines(self, ext_repo):
        """The Assignments call covers both engines, so it's made once per course."""
        await _run_ext({"course": "10", "engine": "all"})
        assert ext_repo.assignment_calls == [10]

    async def test_user_search_keeps_only_that_student(self, ext_repo):
        """A user search reports only the searched student's grants."""
        result, _ = await _run_ext({"user": "2", "engine": "classic"})
        assert [(r["user_id"], r["accommodation_type"]) for r in result["rows"]] == [(2, "extra_attempt")]

    async def test_user_and_quiz_search_keeps_only_that_quiz(self, ext_repo):
        """Student 1's extension is on quiz 100; searching them on quiz 102 finds nothing."""
        on_100, _ = await _run_ext({"user": "1", "course": "10", "quiz": "100", "engine": "classic"})
        assert [(r["user_id"], r["quiz_id"], r["accommodation_type"]) for r in on_100["rows"]] == [
            (1, 100, "date_extension")]
        on_102, _ = await _run_ext({"user": "1", "course": "10", "quiz": "102", "engine": "classic"})
        assert on_102["rows"] == []

    async def test_quiz_search_attempt_rows_keep_course_details(self, ext_repo):
        """Attempt rows from a one-quiz search carry the course, like date-extension rows."""
        result, _ = await _run_ext({"course": "10", "quiz": "100", "engine": "classic"})
        attempts = [r for r in result["rows"] if r["accommodation_type"] == "extra_attempt"]
        assert attempts and all(
            (r["course_name"], r["sis_course_id"]) == ("Ethics", "202610-PHL-212-OL-C") for r in attempts)

    async def test_quiz_search_keeps_only_that_quiz(self, ext_repo):
        """A quiz search reports only that quiz's grants (quiz 102's only override is the test student's)."""
        result, _ = await _run_ext({"course": "10", "quiz": "102", "engine": "classic"})
        assert result["rows"] == []

    async def test_emits_start_progress_enrich(self, ext_repo):
        """Same event sequence as the audit, so the page's progress bar works unchanged."""
        _, job = await _run_ext({"course": "10", "engine": "classic"})
        assert _collapsed(job.types()) == ["progress", "start", "progress", "enrich"]
        assert _step_progress(job)[-1]["pct"] == 100


async def test_lookups_run_together_once_per_id():
    """Course and profile lookups are sent at once, one per distinct ID."""
    import asyncio
    from types import SimpleNamespace as NS

    class Repo:
        def __init__(self):
            self.in_flight = self.peak = 0
            self.course_calls, self.user_calls = [], []

        async def _wait(self):
            self.in_flight += 1
            self.peak = max(self.peak, self.in_flight)
            await asyncio.sleep(0.01)
            self.in_flight -= 1

        async def get_course_by_id(self, course_id):
            self.course_calls.append(course_id)
            await self._wait()
            return NS(course_id=course_id)

        async def get_user(self, user_id):
            self.user_calls.append(user_id)
            await self._wait()
            return NS(sis_user_id=f"S{user_id}" if user_id != 3 else None)

    repo = Repo()
    steps = [NS(course_id=c, course=None) for c in (1, 2, 1, 3)]
    courses = await orch._courses_from_steps(repo, steps)
    assert set(courses) == {1, 2, 3} and sorted(repo.course_calls) == [1, 2, 3]
    assert repo.peak == 3

    repo.peak = 0
    assert await orch._sis_ids_by_user(repo, [1, 2, 1, 3]) == {1: "S1", 2: "S2", 3: None}
    assert sorted(repo.user_calls) == [1, 2, 3] and repo.peak == 3
