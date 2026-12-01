"""Unit tests for upload_blanks' Canvas lookups, the upload plan, and the blank-PDF upload."""

from __future__ import annotations

import pytest

from elearning_shared.exceptions import CanvasApiError
from tools.upload_blanks import service
from tools.upload_blanks.exceptions import PlanError, SearchError, UploadError
from tools.upload_blanks.service import UploadBlanksService, assignment_problem, make_blank_pdf
from tools.upload_blanks.tests.fake_canvas import (
    ASSIGNMENT_ID, BASE_URL, COURSE_ID, FILE_HOST, TOKEN, FakeCanvas, enrollment, form_of, student,
)


@pytest.fixture(autouse=True)
def _fresh_cache():
    """Each test starts with an empty search-list cache."""
    service.clear_list_cache()
    yield
    service.clear_list_cache()


@pytest.fixture
def fake():
    """A fresh fake Canvas."""
    return FakeCanvas()


def _svc(fake):
    """The lookup service over the fake Canvas, for account 1."""
    return UploadBlanksService(fake.client(), account_id=1)


class TestBlankPdf:
    def test_is_a_small_valid_looking_pdf(self):
        """The blank is a PDF with a header, one page and an EOF marker."""
        pdf = make_blank_pdf()
        assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF")
        assert b"/Type /Page " in pdf and len(pdf) < 1000


class TestAssignmentProblem:
    def test_upload_assignment_is_fine(self):
        """An online_upload assignment with no type limit can take a PDF."""
        assert assignment_problem({"submission_types": ["online_upload"]}) is None

    def test_no_file_uploads(self):
        """A discussion-only assignment can't."""
        assert "does not accept file uploads" in assignment_problem({"submission_types": ["discussion_topic"]})

    def test_pdf_not_in_allowed_types(self):
        """An assignment limited to docx can't take a PDF; '.PDF' in the list is fine."""
        assert "PDF is not allowed" in assignment_problem(
            {"submission_types": ["online_upload"], "allowed_extensions": ["docx"]})
        assert assignment_problem({"submission_types": ["online_upload"], "allowed_extensions": [".PDF"]}) is None

    def test_null_submission_types(self):
        """Canvas nulling submission_types counts as no uploads, not a crash."""
        assert assignment_problem({"submission_types": None}) is not None


class TestLookups:
    async def test_terms_newest_first_with_current_flagged(self, fake):
        """Terms come newest first; the latest one that has started is current, not the future one."""
        terms = await _svc(fake).list_terms()
        assert [t["name"] for t in terms] == ["Fall 2099", "Fall 2026", "Spring 2026"]
        assert [t["name"] for t in terms if t["current"]] == ["Fall 2026"]

    async def test_course_by_canvas_id(self, fake):
        """A number is looked up as a Canvas course ID."""
        r = await _svc(fake).search_courses("10")
        assert r["match"]["sis_course_id"] == "202610-HST-106-A"
        assert r["match"]["term"] == "Fall 2026"

    async def test_unknown_number_falls_back_to_text_search(self, fake):
        """A number that isn't a course ID is searched as text."""
        r = await _svc(fake).search_courses("106")
        assert r["match"]["id"] == COURSE_ID

    async def test_short_query_is_rejected(self, fake):
        """Fewer than three characters can't be searched."""
        with pytest.raises(SearchError):
            await _svc(fake).search_courses("hs")

    async def test_code_without_hyphen_is_retried(self, fake):
        """'HST106' finds HST-106 through the hyphenated retry."""
        r = await _svc(fake).search_courses("HST106")
        assert r["match"]["id"] == COURSE_ID
        searched = [r.url.params.get("search_term") for r in fake.requests_to(f"{BASE_URL}/api/v1/accounts/1/courses")]
        assert searched == ["HST106", "HST-106"]

    async def test_course_search_sends_per_page_and_term(self, fake):
        """Course searches ask for 100 per page and pass the term filter."""
        await _svc(fake).search_courses("history", term_id=2)
        req = fake.requests_to(f"{BASE_URL}/api/v1/accounts/1/courses")[0]
        assert req.url.params["per_page"] == "100"
        assert req.url.params["enrollment_term_id"] == "2"
        assert req.url.params.get_list("include[]") == ["term", "total_students"]

    async def test_assignment_search_marks_uploadable(self, fake):
        """Assignments that can't take a PDF are flagged, with the reason."""
        r = await _svc(fake).search_assignments(COURSE_ID, "")
        by_id = {a["id"]: a for a in r["options"]}
        assert by_id[ASSIGNMENT_ID]["uploadable"] is True
        assert by_id[21]["uploadable"] is False and "file uploads" in by_id[21]["problem"]

    async def test_assignment_list_is_cached_between_keystrokes(self, fake):
        """Two searches in a row fetch the assignment list once."""
        svc = _svc(fake)
        await svc.search_assignments(COURSE_ID, "pap")
        await svc.search_assignments(COURSE_ID, "paper")
        assert len(fake.requests_to(f"{BASE_URL}/api/v1/courses/{COURSE_ID}/assignments")) == 1

    async def test_student_search_excludes_test_student_and_other_roles(self, fake):
        """The Test Student and non-student enrollments never appear."""
        fake.enrollments.append(enrollment(student(99, "Test Student")))
        fake.enrollments.append(enrollment(student(98, "Tina Teacher"), type_="TeacherEnrollment"))
        r = await _svc(fake).search_students(COURSE_ID, "")
        assert [s["id"] for s in r["options"]] == [1, 2, 3]
        req = fake.requests_to(f"{BASE_URL}/api/v1/courses/{COURSE_ID}/enrollments")[0]
        assert req.url.params.get_list("type[]") == ["StudentEnrollment"]
        assert req.url.params.get_list("state[]") == ["active"]


class TestBuildPlan:
    async def test_splits_targets_submitted_and_omitted(self, fake):
        """Each student lands in exactly one group."""
        fake.submit(2)
        plan = await _svc(fake).build_plan(COURSE_ID, ASSIGNMENT_ID, omit_ids={3})
        assert plan["student_count"] == 3
        assert [s["id"] for s in plan["targets"]] == [1]
        assert [s["id"] for s in plan["already_submitted"]] == [2]
        assert [s["id"] for s in plan["omitted"]] == [3]
        assert plan["assignment"]["name"] == "Paper 1"

    async def test_pending_review_counts_as_submitted(self, fake):
        """A submission awaiting review is not overwritten with a blank."""
        fake.submissions[0]["workflow_state"] = "pending_review"
        plan = await _svc(fake).build_plan(COURSE_ID, ASSIGNMENT_ID, omit_ids=set())
        assert 1 not in [s["id"] for s in plan["targets"]]

    async def test_never_uses_cached_students(self, fake):
        """The plan reads students fresh even if a search cached them a moment ago."""
        svc = _svc(fake)
        await svc.search_students(COURSE_ID, "")
        fake.enrollments = fake.enrollments[:1]
        plan = await svc.build_plan(COURSE_ID, ASSIGNMENT_ID, omit_ids=set())
        assert plan["student_count"] == 1

    async def test_unuploadable_assignment_raises(self, fake):
        """An assignment that can't take a PDF stops the plan with the reason."""
        fake.assignment["submission_types"] = ["online_text_entry"]
        with pytest.raises(PlanError, match="does not accept file uploads"):
            await _svc(fake).build_plan(COURSE_ID, ASSIGNMENT_ID, omit_ids=set())


class TestUpload:
    async def test_three_steps_and_token_never_sent_to_file_host(self, fake):
        """Canvas gets the slot request and submission (with the token); the file host gets the file without it."""
        sub = await service.upload_blank_for_student(fake.client(), COURSE_ID, ASSIGNMENT_ID, 1, make_blank_pdf())
        assert sub["submitted_at"] == "2026-10-27T10:00:00Z"
        assert fake.submitted_for == [1]

        upload = fake.requests_to(FILE_HOST)
        assert len(upload) == 1
        assert "authorization" not in {k.lower() for k in upload[0].headers}
        assert b'filename="blank.pdf"' in upload[0].content and b"%PDF-1.4" in upload[0].content

        slot = [r for r in fake.requests if r.url.path.endswith("/submissions/1/files")][0]
        assert slot.headers["Authorization"] == f"Bearer {TOKEN}"
        assert form_of(slot) == {"name": "blank.pdf", "size": str(len(make_blank_pdf())),
                                 "content_type": "application/pdf"}
        final = [r for r in fake.requests if r.method == "POST" and r.url.path.endswith(f"{ASSIGNMENT_ID}/submissions")][0]
        assert form_of(final) == {"submission[submission_type]": "online_upload",
                                  "submission[file_ids][]": "901", "submission[user_id]": "1"}

    async def test_older_redirect_confirm_flow(self, fake):
        """When the file host redirects back to Canvas, the upload is confirmed there."""
        fake.redirect_confirm = True
        await service.upload_blank_for_student(fake.client(), COURSE_ID, ASSIGNMENT_ID, 2, make_blank_pdf())
        confirm = [r for r in fake.requests if r.url.path.endswith("/create_success")][0]
        assert confirm.headers["Authorization"] == f"Bearer {TOKEN}"
        assert fake.submitted_for == [2]

    async def test_redirect_away_from_canvas_is_refused(self, fake, monkeypatch):
        """A confirm redirect to another host is refused rather than sent the token."""
        fake.redirect_confirm = True
        original = fake.handler

        def handler(request):
            """Redirect the file upload to a foreign host."""
            if str(request.url).startswith(FILE_HOST):
                fake.requests.append(request)
                import httpx
                return httpx.Response(302, headers={"Location": "https://evil.test/steal"})
            return original(request)
        monkeypatch.setattr(fake, "handler", handler)
        with pytest.raises(UploadError, match="away from Canvas"):
            await service.upload_blank_for_student(fake.client(), COURSE_ID, ASSIGNMENT_ID, 1, make_blank_pdf())
        assert not fake.requests_to("https://evil.test")

    async def test_canvas_rejection_raises(self, fake):
        """A submission Canvas rejects surfaces as CanvasApiError."""
        fake.fail_upload_for = {3}
        with pytest.raises(CanvasApiError):
            await service.upload_blank_for_student(fake.client(), COURSE_ID, ASSIGNMENT_ID, 3, make_blank_pdf())
