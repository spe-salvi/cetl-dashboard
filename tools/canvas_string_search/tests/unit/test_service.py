"""Unit tests for canvas_string_search service functions (course lookup, item fetching, matching)."""

from __future__ import annotations

import httpx
import pytest

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError
from tools.canvas_string_search.service import (
    _match_row,
    _strip_html,
    fetch_course_items,
    linkify,
    resolve_course_id,
    search_items_in_course,
    string_find,
)

BASE_URL = "https://canvas.test"
TOKEN = "test-token"  # noqa: S105


def _client_with_handler(handler) -> CanvasClient:
    """Build a CanvasClient whose HTTP requests are answered by `handler` instead of the network."""
    transport = httpx.MockTransport(handler)
    http = httpx.AsyncClient(transport=transport)
    return CanvasClient(base_url=BASE_URL, token=TOKEN, http_client=http)


@pytest.fixture
def no_retry_sleep(monkeypatch):
    """Make the shared retry decorator's backoff sleep zero seconds so 5xx tests run fast."""
    monkeypatch.setattr("elearning_shared.clients.retry.random.uniform", lambda a, b: 0)


def _search(items, term="ohiolink", course_id=1, **kw):
    """Run search_items_in_course for a fake course with the given item lists."""
    return search_items_in_course(
        course_sis_id="S1", course_id=course_id, search_term=term, items=items, **kw,
    )


# ---------------------------------------------------------------------------
# _strip_html / linkify
# ---------------------------------------------------------------------------

class TestStripHtml:
    def test_removes_tags(self):
        """Tags are dropped and only the visible text is kept."""
        assert _strip_html("<p>Hello <b>world</b></p>") == "Hello world"

    def test_handles_empty(self):
        """An empty string strips to an empty string."""
        assert _strip_html("") == ""

    def test_plain_text_unchanged(self):
        """Text with no tags comes back unchanged."""
        assert _strip_html("no tags here") == "no tags here"

    def test_decodes_html_entities(self):
        """Entities like &amp; are decoded in the stripped text."""
        assert _strip_html("<p>R&amp;D</p>") == "R&D"


class TestLinkify:
    def test_wraps_http_url(self):
        """A plain http URL becomes an anchor that opens in a new tab."""
        result = linkify("Visit http://example.com for more")
        assert '<a href="http://example.com"' in result
        assert 'target="_blank"' in result

    def test_no_url_unchanged(self):
        """Text without URLs is returned as-is."""
        assert linkify("no url here") == "no url here"

    def test_multiple_urls(self):
        """Every URL in the text gets its own anchor."""
        result = linkify("http://a.com and http://b.com")
        assert result.count("<a href=") == 2


# ---------------------------------------------------------------------------
# _match_row — the core matching logic
# ---------------------------------------------------------------------------

class TestMatchRow:
    def test_finds_in_description(self):
        """A term only in the body is reported as found in the Description."""
        row = _match_row(
            course_sis_id="S1", course_id=1, search_term="ohiolink",
            description="Check out ohiolink for articles", title="Resources",
            name="Resources", item_type="Page", url="http://x",
        )
        assert row is not None
        assert row.string_in == "Description"

    def test_finds_in_title(self):
        """A term only in the title is reported as found in the Title."""
        row = _match_row(
            course_sis_id="S1", course_id=1, search_term="ohiolink",
            description="No match here", title="OhioLink Resources",
            name="OhioLink Resources", item_type="Page", url="",
        )
        assert row is not None
        assert row.string_in == "Title"

    def test_finds_in_both(self):
        """A term in both places is reported as 'Description,Title'."""
        row = _match_row(
            course_sis_id="S1", course_id=1, search_term="ohiolink",
            description="ohiolink link", title="OhioLink page",
            name="OhioLink page", item_type="Page", url="",
        )
        assert row.string_in == "Description,Title"

    def test_case_insensitive(self):
        """Matching ignores case on both the term and the text."""
        row = _match_row(
            course_sis_id="S1", course_id=1, search_term="OHIOLINK",
            description="a ohiolink link", title="", name="X", item_type="Page", url="",
        )
        assert row is not None

    def test_no_match_returns_none(self):
        """An item that doesn't contain the term produces no row."""
        row = _match_row(
            course_sis_id="S1", course_id=1, search_term="nomatch",
            description="nothing here", title="nothing", name="X", item_type="Page", url="",
        )
        assert row is None

    def test_empty_description_and_title_returns_none(self):
        """An item with neither body nor title is skipped."""
        row = _match_row(
            course_sis_id="S1", course_id=1, search_term="x",
            description=None, title=None, name="X", item_type="Link", url="",
        )
        assert row is None

    def test_counts_occurrences(self):
        """num_appears counts every occurrence in the body."""
        row = _match_row(
            course_sis_id="S1", course_id=1, search_term="cat",
            description="cat cat cat", title="", name="X", item_type="Page", url="",
        )
        assert row.num_appears == 3

    def test_count_adds_title_occurrences_to_description_occurrences(self):
        """num_appears is body occurrences plus title occurrences."""
        row = _match_row(
            course_sis_id="S1", course_id=1, search_term="cat",
            description="<p>cat</p> cat", title="Cat and cat", name="X", item_type="Page", url="",
        )
        assert row.num_appears == 4

    def test_count_does_not_double_count_html_and_text_forms(self):
        """A term in visible text is counted once even though it is in both the HTML and stripped text."""
        row = _match_row(
            course_sis_id="S1", course_id=1, search_term="ohiolink",
            description="<p>ohiolink</p>", title="", name="X", item_type="Page", url="",
        )
        assert row.num_appears == 1

    def test_matches_across_html_boundary(self):
        """A term that only appears inside an href attribute is still found via the raw HTML."""
        row = _match_row(
            course_sis_id="S1", course_id=1, search_term="ohiolink",
            description='<a href="http://ohiolink.edu">click</a>', title="",
            name="X", item_type="Page", url="",
        )
        assert row is not None

    def test_matches_entity_encoded_text_via_stripped_form(self):
        """'R&D' stored as 'R&amp;D' in HTML is found through the stripped text."""
        row = _match_row(
            course_sis_id="S1", course_id=1, search_term="R&D",
            description="<p>Our R&amp;D lab</p>", title="", name="X", item_type="Page", url="",
        )
        assert row is not None
        assert row.string_in == "Description"
        assert row.num_appears == 1

    def test_matches_non_ascii_term_case_insensitively(self):
        """Accented characters match regardless of case."""
        row = _match_row(
            course_sis_id="S1", course_id=1, search_term="café",
            description="Meet at the CAFÉ", title="", name="X", item_type="Page", url="",
        )
        assert row is not None

    def test_row_keeps_original_search_term_casing(self):
        """The row reports the term as the user typed it, not lowercased."""
        row = _match_row(
            course_sis_id="S1", course_id=1, search_term="OhioLink",
            description="ohiolink", title="", name="X", item_type="Page", url="u",
        )
        assert row.search_term == "OhioLink"

    def test_null_name_and_url_become_empty_strings(self):
        """Canvas nulls for name/url are coerced to '' so the row validates as a response."""
        row = _match_row(
            course_sis_id="S1", course_id=1, search_term="ohiolink",
            description="ohiolink", title=None, name=None, item_type="Discussion", url=None,
        )
        assert row.item_name == ""
        assert row.item_url == ""


# ---------------------------------------------------------------------------
# resolve_course_id
# ---------------------------------------------------------------------------

class TestResolveCourseId:
    async def test_resolves_existing_course(self):
        """A known SIS ID resolves to the course's numeric Canvas id."""
        def handler(request):
            return httpx.Response(200, json={"id": 42, "name": "Ethics"})

        canvas = _client_with_handler(handler)
        course_id = await resolve_course_id(canvas, account_id=1, sis_course_id="ETH-101")
        assert course_id == 42

    async def test_requests_account_scoped_sis_path(self):
        """The lookup goes through the given account's sis_course_id: endpoint."""
        seen = []

        def handler(request):
            seen.append(request.url.path)
            return httpx.Response(200, json={"id": 42})

        canvas = _client_with_handler(handler)
        await resolve_course_id(canvas, account_id=7, sis_course_id="202610-PHL-212-A")
        assert seen == ["/api/v1/accounts/7/courses/sis_course_id:202610-PHL-212-A"]

    async def test_url_encodes_sis_id_with_reserved_characters(self):
        """A SIS ID containing '/', '#' or a space is percent-encoded into the path."""
        seen = []

        def handler(request):
            seen.append(request.url.raw_path.decode())
            return httpx.Response(200, json={"id": 42})

        canvas = _client_with_handler(handler)
        course_id = await resolve_course_id(canvas, account_id=1, sis_course_id="A/B #1")
        assert course_id == 42
        assert seen == ["/api/v1/accounts/1/courses/sis_course_id:A%2FB%20%231"]

    async def test_returns_none_on_404(self):
        """A 404 means the SIS ID doesn't exist; it returns None instead of raising."""
        def handler(request):
            return httpx.Response(404, json={"errors": "not found"})

        canvas = _client_with_handler(handler)
        course_id = await resolve_course_id(canvas, account_id=1, sis_course_id="NOPE")
        assert course_id is None

    async def test_returns_none_when_response_has_no_id(self):
        """A 200 body without an id is treated as not found."""
        def handler(request):
            return httpx.Response(200, json={"name": "weird"})

        canvas = _client_with_handler(handler)
        assert await resolve_course_id(canvas, account_id=1, sis_course_id="X") is None

    async def test_returns_none_when_response_is_not_an_object(self):
        """A 200 body that isn't a JSON object is treated as not found."""
        def handler(request):
            return httpx.Response(200, json=[{"id": 1}])

        canvas = _client_with_handler(handler)
        assert await resolve_course_id(canvas, account_id=1, sis_course_id="X") is None

    async def test_propagates_other_errors(self, no_retry_sleep):
        """A 5xx (after retries) is raised, not mistaken for 'not found'."""
        def handler(request):
            return httpx.Response(500, json={"errors": "server error"})

        canvas = _client_with_handler(handler)
        with pytest.raises(CanvasApiError):
            await resolve_course_id(canvas, account_id=1, sis_course_id="ETH-101")

    async def test_propagates_403(self):
        """A 403 (token lacks access) is raised with its status code."""
        def handler(request):
            return httpx.Response(403, json={"errors": "unauthorized"})

        canvas = _client_with_handler(handler)
        with pytest.raises(CanvasApiError) as excinfo:
            await resolve_course_id(canvas, account_id=1, sis_course_id="ETH-101")
        assert excinfo.value.status_code == 403


# ---------------------------------------------------------------------------
# fetch_course_items
# ---------------------------------------------------------------------------

class TestFetchCourseItems:
    async def test_one_endpoint_failing_does_not_abort_others(self):
        """A 404 from the New Quizzes API yields [] for that type while the rest still load."""
        def handler(request):
            if "quiz/v1" in str(request.url):
                return httpx.Response(404, json={"errors": "New Quizzes not enabled"})
            return httpx.Response(200, json=[{"id": 1, "name": "A"}])

        canvas = _client_with_handler(handler)
        items = await fetch_course_items(canvas, 1)
        assert items["new_quizzes"] == []
        assert items["assignments"] == [{"id": 1, "name": "A"}]

    async def test_all_seven_keys_present(self):
        """The result always has one key per searchable item type."""
        def handler(request):
            return httpx.Response(200, json=[])

        canvas = _client_with_handler(handler)
        items = await fetch_course_items(canvas, 1)
        assert set(items.keys()) == {
            "assignments", "discussions", "pages",
            "classic_quizzes", "new_quizzes", "modules", "announcements",
        }

    async def test_requests_page_bodies_module_items_and_course_announcements(self):
        """Pages ask for bodies, modules ask for items, and announcements are scoped to the course."""
        params_by_path = {}

        def handler(request):
            params_by_path[request.url.path] = dict(request.url.params)
            return httpx.Response(200, json=[])

        canvas = _client_with_handler(handler)
        await fetch_course_items(canvas, 5)
        assert params_by_path["/api/v1/courses/5/pages"]["include[]"] == "body"
        assert params_by_path["/api/v1/courses/5/modules"]["include[]"] == "items"
        assert params_by_path["/api/v1/announcements"]["context_codes[]"] == "course_5"
        assert "/api/quiz/v1/courses/5/quizzes" in params_by_path

    async def test_follows_pagination(self):
        """Items from every page of a paginated endpoint are combined."""
        def handler(request):
            if request.url.path.endswith("/assignments"):
                page = request.url.params.get("page")
                if page == "1":
                    return httpx.Response(
                        200, json=[{"id": 1}],
                        headers={"Link": f'<{BASE_URL}/api/v1/courses/1/assignments?page=2>; rel="next"'},
                    )
                return httpx.Response(200, json=[{"id": 2}])
            return httpx.Response(200, json=[])

        canvas = _client_with_handler(handler)
        items = await fetch_course_items(canvas, 1)
        assert [a["id"] for a in items["assignments"]] == [1, 2]

    async def test_forbidden_endpoint_yields_empty_list(self):
        """A 403 on one item type (e.g. discussions hidden) leaves that type empty."""
        def handler(request):
            if "discussion_topics" in request.url.path:
                return httpx.Response(403, json={"errors": "unauthorized"})
            return httpx.Response(200, json=[])

        canvas = _client_with_handler(handler)
        items = await fetch_course_items(canvas, 1)
        assert items["discussions"] == []


# ---------------------------------------------------------------------------
# search_items_in_course
# ---------------------------------------------------------------------------

class TestSearchItemsInCourse:
    def test_assignment_matches(self):
        """An assignment's description is searched and labelled 'Assignment'."""
        items = {"assignments": [{"name": "Essay", "description": "see ohiolink", "html_url": "u"}]}
        rows = _search(items)
        assert len(rows) == 1
        assert rows[0].item_type == "Assignment"

    def test_quiz_assignment_skipped_to_avoid_double_count(self):
        """A quiz's assignment copy is skipped because the quiz itself is searched separately."""
        items = {"assignments": [
            {"name": "Quiz 1", "description": "ohiolink", "is_quiz_assignment": True, "html_url": "u"},
        ]}
        assert _search(items) == []

    def test_discussion_assignment_skipped(self):
        """A graded discussion's assignment copy is skipped; the discussion itself is searched."""
        items = {"assignments": [
            {"name": "Discuss", "description": "ohiolink", "submission_types": ["discussion_topic"]},
        ]}
        assert _search(items) == []

    def test_assignment_with_null_submission_types_is_searched(self):
        """submission_types: null doesn't crash the discussion check."""
        items = {"assignments": [
            {"name": "Essay", "description": "ohiolink", "submission_types": None, "html_url": "u"},
        ]}
        assert len(_search(items)) == 1

    def test_discussion_searches_message(self):
        """A discussion's message body is searched and its title is the item name."""
        items = {"discussions": [{"title": "Week 1", "message": "<p>ohiolink</p>", "html_url": "d"}]}
        rows = _search(items)
        assert (rows[0].item_type, rows[0].item_name, rows[0].item_url) == ("Discussion", "Week 1", "d")

    def test_page_searches_body(self):
        """A page's body is searched and labelled 'Page'."""
        items = {"pages": [{"title": "Syllabus", "body": "ohiolink", "html_url": "p"}]}
        rows = _search(items)
        assert (rows[0].item_type, rows[0].item_name) == ("Page", "Syllabus")

    def test_page_without_body_matches_on_title_only(self):
        """A page whose body Canvas omitted can still match on its title."""
        items = {"pages": [{"title": "OhioLink guide", "html_url": "p"}]}
        rows = _search(items)
        assert rows[0].string_in == "Title"

    def test_classic_quiz_searches_description(self):
        """A classic quiz's description is searched and labelled 'Classic Quiz'."""
        items = {"classic_quizzes": [{"title": "Q1", "description": "ohiolink", "html_url": "q"}]}
        assert _search(items)[0].item_type == "Classic Quiz"

    def test_new_quiz_searches_instructions(self):
        """A New Quiz's instructions are searched and labelled 'New Quiz'."""
        items = {"new_quizzes": [{"id": 9, "title": "Final", "instructions": "use ohiolink"}]}
        rows = _search(items)
        assert rows[0].item_type == "New Quiz"
        assert rows[0].string_in == "Description"

    def test_new_quiz_falls_back_to_constructed_url(self):
        """Without a base URL, a New Quiz gets a relative assignment path as its link."""
        items = {"new_quizzes": [{"id": 9, "title": "Ohiolink Quiz", "instructions": ""}]}
        rows = _search(items, course_id=5)
        assert rows[0].item_url == "courses/5/assignments/9"

    def test_new_quiz_url_is_absolute_when_base_url_given(self):
        """With the Canvas base URL, a New Quiz link points at its full assignment URL."""
        items = {"new_quizzes": [{"id": 9, "title": "Ohiolink Quiz", "instructions": ""}]}
        rows = _search(items, course_id=5, canvas_base_url="https://canvas.test/")
        assert rows[0].item_url == "https://canvas.test/courses/5/assignments/9"

    def test_new_quiz_prefers_its_own_html_url(self):
        """If Canvas does send an html_url for a New Quiz, that is used."""
        items = {"new_quizzes": [{"id": 9, "title": "Ohiolink", "html_url": "real"}]}
        rows = _search(items, canvas_base_url="https://canvas.test")
        assert rows[0].item_url == "real"

    def test_module_link_only_matches_external_url_items(self):
        """Only ExternalUrl module items are searched, by title, and labelled 'Link'."""
        items = {"modules": [{"items": [
            {"type": "ExternalUrl", "title": "OhioLink Portal", "html_url": "u"},
            {"type": "Page", "title": "ohiolink page ref"},  # not an ExternalUrl — skipped
        ]}]}
        rows = _search(items)
        assert len(rows) == 1
        assert rows[0].item_type == "Link"

    def test_module_with_missing_or_null_items_is_skipped(self):
        """Modules where Canvas left out the items list don't crash the search."""
        items = {"modules": [{"name": "Big module"}, {"name": "Null", "items": None}]}
        assert _search(items) == []

    def test_announcement_searches_message(self):
        """An announcement's message is searched and labelled 'Announcement'."""
        items = {"announcements": [{"title": "Welcome", "message": "ohiolink", "html_url": "a"}]}
        assert _search(items)[0].item_type == "Announcement"

    def test_empty_items_returns_no_rows(self):
        """A course with no fetched items produces no rows."""
        assert _search({}) == []

    def test_matches_from_every_item_type_are_collected(self):
        """Matches across all seven types are returned together, in type order."""
        items = {
            "assignments": [{"name": "A", "description": "ohiolink"}],
            "discussions": [{"title": "D", "message": "ohiolink"}],
            "pages": [{"title": "P", "body": "ohiolink"}],
            "classic_quizzes": [{"title": "CQ", "description": "ohiolink"}],
            "new_quizzes": [{"id": 1, "title": "NQ", "instructions": "ohiolink"}],
            "modules": [{"items": [{"type": "ExternalUrl", "title": "ohiolink"}]}],
            "announcements": [{"title": "AN", "message": "ohiolink"}],
        }
        assert [r.item_type for r in _search(items)] == [
            "Assignment", "Discussion", "Page", "Classic Quiz", "New Quiz", "Link", "Announcement",
        ]


# ---------------------------------------------------------------------------
# string_find — end to end
# ---------------------------------------------------------------------------

class TestStringFind:
    async def test_course_not_found(self):
        """An unresolvable SIS ID returns (False, []) without fetching items."""
        def handler(request):
            return httpx.Response(404, json={})

        canvas = _client_with_handler(handler)
        found, rows = await string_find(
            canvas, account_id=1, find_string="ohiolink", course_sis_id="NOPE",
        )
        assert found is False
        assert rows == []

    async def test_finds_matches_across_item_types(self):
        """A resolved course is fetched and searched, with rows tagged by SIS and Canvas id."""
        def handler(request):
            url = str(request.url)
            if "sis_course_id" in url:
                return httpx.Response(200, json={"id": 42})
            if "assignments" in url:
                return httpx.Response(200, json=[{"name": "A", "description": "ohiolink here", "html_url": "u1"}])
            return httpx.Response(200, json=[])

        canvas = _client_with_handler(handler)
        found, rows = await string_find(
            canvas, account_id=1, find_string="ohiolink", course_sis_id="ETH-101",
        )
        assert found is True
        assert len(rows) == 1
        assert rows[0].course_sis_id == "ETH-101"
        assert rows[0].course_id == 42

    async def test_no_matches_still_reports_course_found(self):
        """A course with no matches is still reported as found."""
        def handler(request):
            url = str(request.url)
            if "sis_course_id" in url:
                return httpx.Response(200, json={"id": 42})
            return httpx.Response(200, json=[])

        canvas = _client_with_handler(handler)
        found, rows = await string_find(
            canvas, account_id=1, find_string="nomatch", course_sis_id="ETH-101",
        )
        assert found is True
        assert rows == []

    async def test_duplicate_items_are_deduped(self):
        """The same item returned twice (e.g. overlapping pages) yields one row."""
        page = {"title": "Syllabus", "body": "ohiolink", "html_url": "p1"}

        def handler(request):
            url = str(request.url)
            if "sis_course_id" in url:
                return httpx.Response(200, json={"id": 42})
            if request.url.path.endswith("/pages"):
                return httpx.Response(200, json=[page, dict(page)])
            return httpx.Response(200, json=[])

        canvas = _client_with_handler(handler)
        _, rows = await string_find(canvas, account_id=1, find_string="ohiolink", course_sis_id="S")
        assert len(rows) == 1

    async def test_new_quiz_link_uses_client_base_url(self):
        """New Quiz rows get an absolute link built from the client's Canvas base URL."""
        def handler(request):
            url = str(request.url)
            if "sis_course_id" in url:
                return httpx.Response(200, json={"id": 42})
            if "quiz/v1" in url:
                return httpx.Response(200, json=[{"id": 7, "title": "Ohiolink quiz"}])
            return httpx.Response(200, json=[])

        canvas = _client_with_handler(handler)
        _, rows = await string_find(canvas, account_id=1, find_string="ohiolink", course_sis_id="S")
        assert rows[0].item_url == f"{BASE_URL}/courses/42/assignments/7"

    async def test_lookup_error_other_than_404_propagates(self):
        """A 403 on the course lookup is raised to the caller rather than reported as not found."""
        def handler(request):
            return httpx.Response(403, json={"errors": "unauthorized"})

        canvas = _client_with_handler(handler)
        with pytest.raises(CanvasApiError):
            await string_find(canvas, account_id=1, find_string="x", course_sis_id="S")
