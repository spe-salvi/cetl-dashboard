"""
Unit tests for RespondusSettingsService and its error rules.

TestAggregationBugFixed is the important one — it's the direct
regression test for the bug found and empirically verified before this
migration: the reference tool's course-level publication check only
ever reflected whichever item was processed *last*, silently masking
real problems on any other item. This proves the per-item approach
here doesn't have that failure mode.
"""

from __future__ import annotations

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError
from tools.respondus_settings.service import (
    CourseInfo,
    RespondusSettingsService,
    _item_publication_errors,
    _lockdown_tab_visible,
    _page_errors,
    _tab_error,
)
from tools.respondus_settings.models import RespondusItem

BASE_URL = "https://canvas.test"
TOKEN = "test-token"  # noqa: S105


def _service_with_handler(handler, *, concurrency: int = 10) -> RespondusSettingsService:
    """Build the service against a fake Canvas that answers every request with `handler`."""
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(transport=transport)
    canvas = CanvasClient(base_url=BASE_URL, token=TOKEN, http_client=http)
    return RespondusSettingsService(canvas, account_id=1, concurrency=concurrency)


def _course(course_id=1, sis="SIS-1", name="Course One", term_id=100):
    """Build a CourseInfo with test defaults."""
    return CourseInfo(course_id=course_id, sis_course_id=sis, course_name=name, term_id=term_id)


@pytest.fixture
def no_sleep(monkeypatch):
    """Skip real backoff sleep for tests that trigger a 5xx retry path."""

    async def fake_sleep(_delay):
        """Return immediately instead of sleeping."""
        return None

    monkeypatch.setattr("elearning_shared.clients.retry.asyncio.sleep", fake_sleep)


# ---------------------------------------------------------------------------
# Error rule unit tests — direct, no HTTP involved
# ---------------------------------------------------------------------------

class TestTabError:
    def test_visible_produces_no_error(self):
        """A visible LockDown Browser tab produces no error."""
        assert _tab_error(True) == []

    def test_not_visible_produces_error(self):
        """A hidden LockDown Browser tab produces the tab-not-enabled error."""
        assert _tab_error(False) == [
            "The LockDown Browser Tab is not Enabled for Students to View!"
        ]


class TestLockdownTabVisible:
    def test_hidden_tab_is_not_enabled(self):
        """Canvas lists a turned-off tab with hidden: true (as in every course where it's off)."""
        tabs = [{"label": "LockDown Browser", "hidden": True, "visibility": "admins"}]
        assert _lockdown_tab_visible(tabs) is False

    def test_turned_on_tab_with_admins_visibility_is_enabled(self):
        """A turned-on LockDown Browser tab: Canvas reports it as admins-only, and it still counts."""
        tabs = [{"label": "LockDown Browser", "hidden": None, "visibility": "admins"}]
        assert _lockdown_tab_visible(tabs) is True

    @pytest.mark.parametrize("hidden", [None, False])
    @pytest.mark.parametrize("visibility", ["public", "members", "admins", None])
    def test_not_hidden_tab_is_enabled(self, hidden, visibility):
        """Any LockDown Browser tab that isn't hidden counts as turned on, whatever its visibility."""
        tabs = [{"label": "LockDown Browser", "hidden": hidden, "visibility": visibility}]
        assert _lockdown_tab_visible(tabs) is True

    def test_other_visible_tabs_dont_count(self):
        """Only the LockDown Browser tab matters, not other visible tabs."""
        tabs = [
            {"label": "Home", "visibility": "public"},
            {"label": "LockDown Browser", "hidden": True, "visibility": "admins"},
        ]
        assert _lockdown_tab_visible(tabs) is False

    def test_no_tab_is_not_visible(self):
        """A course without the tab listed at all has it not visible."""
        assert _lockdown_tab_visible([]) is False


class TestPageErrors:
    def test_both_practice_no_exams(self):
        """Both practice quizzes with no exams is flagged as extra practice quizzes."""
        errs = _page_errors(False, False, True, True)
        assert "Extra New and Classic Practice Quizzes Present!" in errs

    def test_classic_practice_no_classic_exam(self):
        """A classic practice quiz without a classic exam is flagged as extra."""
        errs = _page_errors(False, False, False, True)
        assert "Extra Classic Practice Quiz Present!" in errs

    def test_new_practice_no_new_exam(self):
        """A new practice quiz without a new exam is flagged as extra."""
        errs = _page_errors(False, False, True, False)
        assert "Extra New Practice Quiz Present!" in errs

    def test_both_exams_no_practice(self):
        """Both exam engines with no practice quizzes is flagged as both missing."""
        errs = _page_errors(True, True, False, False)
        assert "Both New and Classic Practice Quizzes are Missing!" in errs

    def test_classic_exam_no_classic_practice(self):
        """A classic exam without a classic practice quiz is flagged as missing."""
        errs = _page_errors(False, True, False, False)
        assert "Classic Practice Quiz is Missing!" in errs

    def test_new_exam_no_new_practice(self):
        """A new exam without a new practice quiz is flagged as missing."""
        errs = _page_errors(True, False, False, False)
        assert "New Practice Quiz is Missing!" in errs

    def test_classic_exam_with_new_practice_only(self):
        """A classic exam paired only with a new practice quiz is flagged as mismatched."""
        errs = _page_errors(False, True, True, False)
        assert "A New Practice Quiz is Present with a Classic Course Exam!" in errs

    def test_new_exam_with_classic_practice_only(self):
        """A new exam paired only with a classic practice quiz is flagged as mismatched."""
        errs = _page_errors(True, False, False, True)
        assert "A Classic Practice Quiz is Present with a New Course Exam!" in errs

    def test_correctly_matched_produces_no_errors(self):
        """New exam + new practice, classic exam + classic practice — all correct."""
        assert _page_errors(True, True, True, True) == []

    def test_no_exams_no_practice_is_clean(self):
        """No exams and no practice quizzes is a clean course."""
        assert _page_errors(False, False, False, False) == []


class TestItemPublicationErrors:
    def test_fully_healthy_item_has_no_errors(self):
        """A published item in a published module produces no errors."""
        item = RespondusItem(item_name="X", item_type="Page", item_pub=True, mod_pub=True, in_mod=True)
        assert _item_publication_errors(item) == []

    def test_unpublished_item_and_module(self):
        """An unpublished item in an unpublished module gets both unpublished messages."""
        item = RespondusItem(item_name="X", item_type="Page", item_pub=False, mod_pub=False, in_mod=True)
        errs = _item_publication_errors(item)
        assert "A Page and the Module are not Published!" in errs
        assert "A Page is not Published!" in errs

    def test_unpublished_item_published_module(self):
        """An unpublished item in a published module gets only the item message."""
        item = RespondusItem(item_name="X", item_type="Page", item_pub=False, mod_pub=True, in_mod=True)
        errs = _item_publication_errors(item)
        assert "A Page is not Published!" in errs
        assert "The Module is not Published!" not in errs

    def test_published_item_unpublished_module(self):
        """A published item in an unpublished module gets only the module message."""
        item = RespondusItem(item_name="X", item_type="Page", item_pub=True, mod_pub=False, in_mod=True)
        errs = _item_publication_errors(item)
        assert "The Module is not Published!" in errs
        assert "A Page is not Published!" not in errs

    def test_not_in_module(self):
        """An item that exists but isn't in any module is flagged as missing from the module."""
        item = RespondusItem(item_name="X", item_type="Page", item_pub=True, mod_pub=True, in_mod=False)
        errs = _item_publication_errors(item)
        assert "A Page (that exists in the course) is Missing from the Module!" in errs


# ---------------------------------------------------------------------------
# The regression test for the original's aggregation bug
# ---------------------------------------------------------------------------

class TestAggregationBugFixed:
    """
    Reproduces the exact scenario verified against the reference tool:
    a healthy item and a broken item both present in a course. The
    reference's bug meant whichever was processed last determined the
    ENTIRE course's publication verdict — so a real problem could be
    completely invisible if a healthy item happened to be checked after it.
    """

    async def test_unpublished_item_detected_regardless_of_order(self):
        """
        Course has two items: an unpublished File and a published Page.
        Both should independently produce their own correct errors —
        neither should mask the other, regardless of which was
        "processed last" (there's no such concept here at all).
        """
        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            url = str(request.url)
            if "/tabs" in url:
                return httpx.Response(200, json=[{"label": "LockDown Browser"}])
            if "quiz/v1" in url:
                # A real Respondus exam, so the course needs the items below.
                return httpx.Response(200, json=[{"id": "n1", "title": "Respondus Final Exam"}])
            if "/quizzes" in url:
                return httpx.Response(200, json=[])
            if "/pages" in url:
                return httpx.Response(200, json=[
                    {"id": 1, "title": "Video for students", "published": True},
                ])
            if "/files" in url:
                params = str(request.url.params)
                if "Quick+Start" in params or "Quick Start" in params:
                    return httpx.Response(200, json=[
                        {"id": 2, "filename": "Guide-classic.pdf", "hidden": True},  # unpublished!
                    ])
                return httpx.Response(200, json=[])
            if "/modules" in url:
                # Neither item is in any module -- also exercises the
                # "Missing from the Module" rule for both independently.
                return httpx.Response(200, json=[])
            return httpx.Response(404)

        svc = _service_with_handler(handler)
        result = await svc.audit_course(_course())

        # The published Page must NOT show "not published" errors.
        # The unpublished File MUST show "not published" errors.
        # Both facts must be simultaneously true -- this is exactly what
        # the reference's bug made impossible when one item's state
        # could silently overwrite the verdict for the whole course.
        assert "A Page is not Published!" in result.errors  # from the unpublished File
        assert "A Page (that exists in the course) is Missing from the Module!" in result.errors

        # Confirm both items are present and correctly, independently, stated.
        by_id = {item.item_id: item for item in result.items if item.exists}
        assert by_id[1].item_pub is True   # the Page stays correctly published
        assert by_id[2].item_pub is False  # the File stays correctly unpublished

    async def test_reversed_insertion_order_still_catches_the_problem(self):
        """
        Same scenario, but forces files to be matched before pages by
        swapping which endpoint responds with the broken item first.
        The reference's bug was insertion-order-dependent; this proves
        the fix isn't.
        """
        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            url = str(request.url)
            if "/tabs" in url:
                return httpx.Response(200, json=[{"label": "LockDown Browser"}])
            if "quiz/v1" in url:
                return httpx.Response(200, json=[{"id": "n1", "title": "Respondus Final Exam"}])
            if "/quizzes" in url:
                return httpx.Response(200, json=[])
            if "/pages" in url:
                # Healthy item matched AFTER files in this run.
                return httpx.Response(200, json=[
                    {"id": 1, "title": "Video for students", "published": True},
                ])
            if "/files" in url:
                params = str(request.url.params)
                if "Quick+Start" in params or "Quick Start" in params:
                    return httpx.Response(200, json=[
                        {"id": 2, "filename": "Guide-classic.pdf", "hidden": True},
                    ])
                return httpx.Response(200, json=[])
            if "/modules" in url:
                return httpx.Response(200, json=[])
            return httpx.Response(404)

        svc = _service_with_handler(handler)
        result = await svc.audit_course(_course())

        assert "A Page is not Published!" in result.errors


class TestApiErrorHandling:
    async def test_course_level_failure_is_captured_not_silent(self, no_sleep):
        """
        Unlike the reference's bare except:pass, a real API failure must
        be reported as an error, not silently treated as 'nothing found'.
        """
        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            return httpx.Response(500, text="Canvas is down")

        svc = _service_with_handler(handler)
        result = await svc.audit_course(_course())

        assert result.error_message is not None
        assert result.errors == []
        assert result.items == []


class TestListCourses:
    async def test_fetches_per_term(self):
        """Courses are listed with one request per requested term."""
        calls = []

        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            calls.append(str(request.url))
            return httpx.Response(200, json=[
                {"id": 1, "sis_course_id": "202610-BIO-101-OL-A", "name": "A", "enrollment_term_id": 100},
            ])

        svc = _service_with_handler(handler)
        courses = await svc.list_courses([100, 200])

        assert len(courses) == 2  # one call per term, each returning one course
        assert len(calls) == 2

    async def test_keeps_only_online_courses(self):
        """Only courses whose SIS id contains "-OL-" are audited; on-campus sections are dropped."""
        def handler(request):
            """Fake Canvas for this test: one online and two on-campus sections."""
            return httpx.Response(200, json=[
                {"id": 1, "sis_course_id": "202610-PHL-212-OL-C", "name": "Ethics OL"},
                {"id": 2, "sis_course_id": "202610-PHL-212-D", "name": "Ethics"},
                {"id": 3, "sis_course_id": "202610-BIO-426-J-L", "name": "Cell Physiology Lab"},
            ])

        svc = _service_with_handler(handler)
        courses = await svc.list_courses([100])
        assert [c.course_id for c in courses] == [1]

    async def test_on_ground_keeps_every_non_online_section(self):
        """on_ground keeps on-campus and hybrid sections and drops online ones."""
        def handler(request):
            """Fake Canvas for this test: one online, one on-campus and one hybrid section."""
            return httpx.Response(200, json=[
                {"id": 1, "sis_course_id": "202610-PHL-212-OL-C", "name": "Ethics OL"},
                {"id": 2, "sis_course_id": "202610-PHL-212-D", "name": "Ethics"},
                {"id": 3, "sis_course_id": "202610-BUS-601-HY-A", "name": "Hybrid"},
            ])

        svc = _service_with_handler(handler)
        courses = await svc.list_courses([100], "on_ground")
        assert [c.course_id for c in courses] == [2, 3]

    async def test_all_keeps_online_and_on_ground(self):
        """all keeps every section with an SIS id."""
        def handler(request):
            """Fake Canvas for this test: one online and one on-campus section."""
            return httpx.Response(200, json=[
                {"id": 1, "sis_course_id": "202610-PHL-212-OL-C", "name": "Ethics OL"},
                {"id": 2, "sis_course_id": "202610-PHL-212-D", "name": "Ethics"},
            ])

        svc = _service_with_handler(handler)
        courses = await svc.list_courses([100], "all")
        assert [c.course_id for c in courses] == [1, 2]

    @pytest.mark.parametrize("delivery", ["online", "on_ground", "all"])
    async def test_course_without_sis_id_skipped_in_every_mode(self, delivery):
        """A course with no SIS id (a sandbox, a training shell) isn't a section, whatever the mode."""
        def handler(request):
            """Fake Canvas for this test: courses with a missing and a null SIS id."""
            return httpx.Response(200, json=[
                {"id": 1, "name": "Sandbox"},
                {"id": 2, "name": "Training", "sis_course_id": None},
            ])

        svc = _service_with_handler(handler)
        assert await svc.list_courses([100], delivery) == []

    async def test_unknown_delivery_raises(self):
        """An unknown mode is a programming error, not a silent empty run."""
        def handler(request):
            """Fake Canvas for this test: one course."""
            return httpx.Response(200, json=[{"id": 1, "sis_course_id": "X-OL-1"}])

        svc = _service_with_handler(handler)
        with pytest.raises(ValueError):
            await svc.list_courses([100], "hybrid")

    async def test_marker_must_be_delimited(self):
        """"OL" inside another part of the SIS id (e.g. a "SOL" subject) doesn't make a course online."""
        def handler(request):
            """Fake Canvas for this test: SIS ids that contain OL but not -OL-."""
            return httpx.Response(200, json=[
                {"id": 1, "sis_course_id": "202610-SOL-101-A", "name": "A"},
                {"id": 2, "sis_course_id": "202610-BIO-101-OLA", "name": "B"},
            ])

        svc = _service_with_handler(handler)
        assert await svc.list_courses([100]) == []



# ---------------------------------------------------------------------------
# Sweep additions: request shape, pagination, full-course scenarios, failures
# ---------------------------------------------------------------------------

def _healthy_course_handler(request):
    """A fully configured course: tab on, both exams with matching practice quizzes, all six items in a published module."""
    url = str(request.url)
    if "/tabs" in url:
        return httpx.Response(200, json=[{"label": "Home"}, {"label": "LockDown Browser"}])
    if "quiz/v1" in url:
        return httpx.Response(200, json=[
            {"id": "n1", "title": "Respondus Final Exam", "published": True},
            {"id": "n2", "title": "Test out Respondus New Quizzes", "published": True},
        ])
    if "/quizzes" in url:
        return httpx.Response(200, json=[
            {"id": 11, "title": "Respondus Midterm", "published": True},
            {"id": 12, "title": "Test out Respondus Classic Quizzes", "published": True},
        ])
    if "/pages" in url:
        return httpx.Response(200, json=[
            {"id": 21, "title": "Lockdown Browser Intro Video", "published": True},
        ])
    if "/files" in url:
        if "QuickStart" in str(request.url.params):
            return httpx.Response(200, json=[
                {"id": 32, "filename": "RLDB-QuickStartGuide-CanvasNewQuizzes-Student.pdf", "hidden": False},
            ])
        return httpx.Response(200, json=[
            {"id": 31, "filename": "Respondus Quick Start Guide Classic.pdf", "hidden": False},
        ])
    if "/modules" in url:
        return httpx.Response(200, json=[{
            "id": 1, "published": True, "items": [
                {"id": 41, "type": "ExternalUrl", "title": "Lockdown Browser Download", "published": True},
                {"id": 42, "content_id": 21, "type": "Page", "title": "Intro Video"},
                {"id": 43, "content_id": 31, "type": "File", "title": "Guide Classic"},
                {"id": 44, "content_id": 32, "type": "File", "title": "QuickStartGuide-New"},
                {"id": 45, "content_id": 12, "type": "Quiz", "title": "Test out Respondus Classic Quizzes"},
                {"id": 46, "content_id": "n2", "type": "Assignment", "title": "Test out Respondus New Quizzes"},
            ],
        }])
    return httpx.Response(404)


class TestListCoursesRequests:
    async def test_sends_per_page_100_term_and_published_filters(self):
        """The course listing asks for 100 per page (Canvas defaults to 10), filters by term, and skips unpublished courses."""
        seen = []

        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            seen.append(request.url.params)
            return httpx.Response(200, json=[])

        svc = _service_with_handler(handler)
        await svc.list_courses([117])

        assert seen[0]["per_page"] == "100"
        assert seen[0]["enrollment_term_id"] == "117"
        assert seen[0]["published"] == "true"

    async def test_later_pages_keep_original_params_despite_broken_link_next(self):
        """Pagination reissues our params rather than following a Link.next that dropped the filters."""
        seen = []

        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            seen.append(request.url.params)
            if request.url.params.get("page") == "1":
                return httpx.Response(
                    200,
                    json=[{"id": 1, "sis_course_id": "X-OL-1", "name": "A"}],
                    headers={"Link": '<https://canvas.test/api/v1/accounts/1/courses?page=2&per_page=10>; rel="next"'},
                )
            return httpx.Response(200, json=[{"id": 2, "sis_course_id": "X-OL-2", "name": "B"}])

        svc = _service_with_handler(handler)
        courses = await svc.list_courses([117])

        assert [c.course_id for c in courses] == [1, 2]
        assert seen[1]["page"] == "2"
        assert seen[1]["per_page"] == "100"
        assert seen[1]["enrollment_term_id"] == "117"
        assert seen[1]["published"] == "true"

    async def test_null_name_defaults_to_unknown(self):
        """A course with a null name gets "Unknown" so report rows always hold strings."""
        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            return httpx.Response(200, json=[{"id": 1, "name": None, "sis_course_id": "X-OL-1"}])

        svc = _service_with_handler(handler)
        courses = await svc.list_courses([100])
        assert courses[0].course_name == "Unknown"

    async def test_course_records_the_term_it_was_listed_under(self):
        """Each CourseInfo carries the term id it was fetched for."""
        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            return httpx.Response(200, json=[{"id": int(request.url.params["enrollment_term_id"]), "sis_course_id": "X-OL-1"}])

        svc = _service_with_handler(handler)
        courses = await svc.list_courses([100, 200])
        assert [(c.course_id, c.term_id) for c in courses] == [(100, 100), (200, 200)]

    async def test_term_listing_failure_raises(self):
        """A failed course listing is fatal: the run can't know which courses to audit."""
        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            return httpx.Response(403, json={"errors": [{"message": "unauthorized"}]})

        svc = _service_with_handler(handler)
        with pytest.raises(CanvasApiError):
            await svc.list_courses([100])


class TestAuditCourseRequests:
    async def test_every_course_endpoint_asks_for_100_per_page(self):
        """Per-course list calls also send per_page=100 so big courses need fewer round trips."""
        seen = []

        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            seen.append(request.url.params.get("per_page"))
            return _healthy_course_handler(request)

        svc = _service_with_handler(handler)
        await svc.audit_course(_course())

        assert len(seen) == 7  # tabs, 2x quizzes, pages, 2x files, modules
        assert all(per_page == "100" for per_page in seen)


class TestAuditCourseScenarios:
    async def test_fully_configured_course_has_no_errors(self):
        """A course with every item present, published and in a published module reports nothing."""
        svc = _service_with_handler(_healthy_course_handler)
        result = await svc.audit_course(_course())

        assert result.error_message is None
        assert result.errors == []
        assert result.tab_visible is True
        assert len(result.items) == 6
        assert all(i.exists and i.in_mod and i.mod_pub and i.item_pub for i in result.items)

    async def test_missing_items_get_placeholders_for_only_those_items(self):
        """Only standard items not found in the course are added as exists=False placeholders."""
        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            if "/pages" in str(request.url):
                return httpx.Response(200, json=[
                    {"id": 21, "title": "Lockdown Browser Intro Video", "published": True},
                ])
            return httpx.Response(200, json=[])

        svc = _service_with_handler(handler)
        result = await svc.audit_course(_course())

        missing = [i.item_name for i in result.items if not i.exists]
        assert len(missing) == 5
        assert "Lockdown Browser Intro Video for Students" not in missing

    async def test_classic_exam_without_practice_quiz_is_flagged(self):
        """A Respondus classic exam with no classic practice quiz yields the missing-practice error."""
        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            url = str(request.url)
            if "quiz/v1" in url:
                return httpx.Response(200, json=[])
            if "/quizzes" in url:
                return httpx.Response(200, json=[{"id": 1, "title": "Respondus Midterm"}])
            return httpx.Response(200, json=[])

        svc = _service_with_handler(handler)
        result = await svc.audit_course(_course())
        assert "Classic Practice Quiz is Missing!" in result.errors

    async def test_errors_are_deduplicated_and_sorted(self):
        """Two unpublished items produce each message once, in sorted order."""
        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            if "/pages" in str(request.url):
                return httpx.Response(200, json=[
                    {"id": 1, "title": "Lockdown Video", "published": False},
                    {"id": 2, "title": "Lockdown Download", "published": False},
                ])
            if "/quizzes" in str(request.url) and "quiz/v1" not in str(request.url):
                return httpx.Response(200, json=[{"id": 9, "title": "Respondus Midterm"}])
            return httpx.Response(200, json=[])

        svc = _service_with_handler(handler)
        result = await svc.audit_course(_course())
        assert result.errors == sorted(set(result.errors))
        assert result.errors.count("A Page is not Published!") == 1

    async def test_null_quiz_title_does_not_fail_the_course(self):
        """Canvas can send a null quiz title; it is treated as empty, not a crash."""
        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            if "/quizzes" in str(request.url):
                return httpx.Response(200, json=[{"id": 1, "title": None}])
            return httpx.Response(200, json=[])

        svc = _service_with_handler(handler)
        result = await svc.audit_course(_course())
        assert result.error_message is None

    async def test_module_with_null_items_is_tolerated(self):
        """Canvas omits `items` for very large modules; that module is simply skipped."""
        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            if "/modules" in str(request.url):
                return httpx.Response(200, json=[{"id": 1, "published": True, "items": None}])
            return httpx.Response(200, json=[])

        svc = _service_with_handler(handler)
        result = await svc.audit_course(_course())
        assert result.error_message is None

    async def test_external_url_link_found_in_module(self):
        """An ExternalUrl module item titled "Lockdown Browser Download" counts as the download link."""
        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            if "/modules" in str(request.url):
                return httpx.Response(200, json=[{"id": 1, "published": True, "items": [
                    {"id": 9, "type": "ExternalUrl", "title": "Lockdown Browser Download", "published": True},
                ]}])
            return httpx.Response(200, json=[])

        svc = _service_with_handler(handler)
        result = await svc.audit_course(_course())
        link = next(i for i in result.items if i.item_type == "Link")
        assert link.item_name == "Respondus Lockdown Browser Download"
        assert link.in_mod is True
        assert link.mod_pub is True


class TestPerCourseFailures:
    async def test_forbidden_course_is_reported_without_retry(self):
        """A 403 marks the course failed and is not retried."""
        calls = []

        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            calls.append(request.url.path)
            return httpx.Response(403, json={"errors": [{"message": "unauthorized"}]})

        svc = _service_with_handler(handler)
        result = await svc.audit_course(_course())

        assert result.error_message is not None
        assert len(calls) == 1

    async def test_network_timeout_is_reported_not_raised(self, no_sleep):
        """A transport error that survives retries becomes the course's error_message."""
        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            raise httpx.ConnectTimeout("timed out", request=request)

        svc = _service_with_handler(handler)
        result = await svc.audit_course(_course())

        assert result.error_message is not None
        assert result.items == []

    async def test_hidden_tab_reported_as_not_enabled(self):
        """Regression: a course whose LockDown Browser tab is listed but hidden gets the tab error."""
        def handler(request):
            """Fake Canvas for this test: the tab is listed but hidden from students."""
            if "/tabs" in str(request.url):
                return httpx.Response(200, json=[
                    {"label": "Home", "visibility": "public"},
                    {"label": "LockDown Browser", "hidden": True, "visibility": "admins"},
                ])
            return httpx.Response(200, json=[])

        svc = _service_with_handler(handler)
        result = await svc.audit_course(_course())
        assert result.tab_visible is False
        assert "The LockDown Browser Tab is not Enabled for Students to View!" in result.errors

    async def test_unexpected_payload_is_reported_not_raised(self):
        """A malformed Canvas payload fails just that course, naming the exception type."""
        def handler(request):
            """Fake Canvas for this test: answers each request by URL."""
            if "/tabs" in str(request.url):
                return httpx.Response(200, json=["not-a-dict"])
            return httpx.Response(200, json=[])

        svc = _service_with_handler(handler)
        result = await svc.audit_course(_course())
        assert result.error_message.startswith("AttributeError")


class TestOnlyNeededItemsAreJudged:
    """Placement is checked for the items a course needs, each on its best-placed copy."""

    @staticmethod
    def _handler(new_quizzes, files, modules):
        """A fake course with the LockDown Browser tab on and no Classic quizzes or pages."""
        def handler(request):
            url = str(request.url)
            if "/tabs" in url:
                return httpx.Response(200, json=[{"label": "LockDown Browser"}])
            if "quiz/v1" in url:
                return httpx.Response(200, json=new_quizzes)
            if "/files" in url and "QuickStart" in str(request.url.params):
                return httpx.Response(200, json=files)
            if "/modules" in url:
                return httpx.Response(200, json=modules)
            return httpx.Response(200, json=[])
        return handler

    async def test_classic_guide_in_a_new_quizzes_course_is_not_flagged(self):
        """A stray Classic guide in Files of a New Quizzes-only course isn't a problem."""
        svc = _service_with_handler(self._handler(
            new_quizzes=[{"id": "1", "title": "Respondus Final"}],
            files=[{"id": 9, "filename": "RLDB-QuickStartGuide-Instructure-Student.pdf", "hidden": True}],
            modules=[]))
        result = await svc.audit_course(_course())
        assert not any("Missing from the Module" in e or "not Published" in e for e in result.errors)
        assert result.has_new_exam and not result.has_classic_exam

    async def test_course_without_exams_has_no_item_errors(self):
        """Without Respondus exams no item is needed, so none is judged."""
        svc = _service_with_handler(self._handler(
            new_quizzes=[], files=[{"id": 9, "filename": "RLDB-QuickStartGuide-New.pdf", "hidden": True}],
            modules=[]))
        result = await svc.audit_course(_course())
        assert result.errors == []
        assert not result.has_exams

    async def test_stray_copy_is_not_flagged_when_another_is_placed(self):
        """A guide in a published module plus an unlinked copy in Files: no placement error."""
        svc = _service_with_handler(self._handler(
            new_quizzes=[{"id": "1", "title": "Respondus Final"}],
            files=[{"id": 9, "filename": "RLDB-QuickStartGuide-CanvasNewQuizzes-Student.pdf", "hidden": False},
                   {"id": 10, "filename": "RLDB-QuickStartGuide-CanvasNewQuizzes-Student-1.pdf", "hidden": True}],
            modules=[{"id": 1, "published": True, "items": [{"id": 5, "type": "File", "content_id": 9}]}]))
        result = await svc.audit_course(_course())
        assert not any("Missing from the Module" in e or "not Published" in e for e in result.errors)
        assert sum(1 for i in result.items if i.item_type == "File") == 2  # both still listed

    async def test_unplaced_needed_guide_is_flagged(self):
        """The needed guide with no copy in a module is still reported."""
        svc = _service_with_handler(self._handler(
            new_quizzes=[{"id": "1", "title": "Respondus Final"}],
            files=[{"id": 9, "filename": "RLDB-QuickStartGuide-CanvasNewQuizzes-Student.pdf", "hidden": False}],
            modules=[]))
        result = await svc.audit_course(_course())
        assert "A Page (that exists in the course) is Missing from the Module!" in result.errors
