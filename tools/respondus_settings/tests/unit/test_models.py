"""Unit tests for respondus_settings domain models and matching rules."""

from __future__ import annotations

from tools.respondus_settings.models import (
    ITEM_DOWNLOAD_LINK,
    ITEM_GUIDE_CLASSIC,
    ITEM_GUIDE_NEW,
    ITEM_INTRO_VIDEO,
    ITEM_PRACTICE_CLASSIC_QUIZ,
    ITEM_PRACTICE_NEW_QUIZ,
    RespondusItem,
    apply_module_membership,
    match_classic_quiz,
    match_file,
    match_link,
    match_new_quiz,
    match_page,
    missing_item,
)


class TestMatchPage:
    def test_matches_download_keyword(self):
        """A page title containing "Download" matches the download-link item."""
        item = match_page({"id": 1, "title": "Respondus Download Info", "published": True})
        assert item is not None
        assert item.item_name == ITEM_DOWNLOAD_LINK
        assert item.item_type == "Page"
        assert item.item_pub is True

    def test_matches_video_keyword(self):
        """A page title containing "Video" matches the intro-video item and keeps its unpublished state."""
        item = match_page({"id": 2, "title": "Intro Video for Students", "published": False})
        assert item.item_name == ITEM_INTRO_VIDEO
        assert item.item_pub is False

    def test_no_match_returns_none(self):
        """A page with no recognised keyword is not a Respondus item."""
        assert match_page({"id": 3, "title": "Unrelated Page"}) is None

    def test_missing_published_defaults_false(self):
        """A page without a `published` field counts as unpublished."""
        item = match_page({"id": 1, "title": "Download"})
        assert item.item_pub is False


class TestMatchFile:
    def test_matches_guide_classic(self):
        """A filename containing "Guide Classic" matches the classic quick-start guide; visible means published."""
        item = match_file({"id": 1, "filename": "RLDB-Guide Classic-2024.pdf", "hidden": False})
        assert item.item_name == ITEM_GUIDE_CLASSIC
        assert item.item_type == "File"
        assert item.item_pub is True  # not hidden

    def test_matches_guide_dash(self):
        """A filename containing "Guide-" matches the New Quizzes guide; hidden means unpublished."""
        item = match_file({"id": 2, "filename": "RLDB-QuickStartGuide-New.pdf", "hidden": True})
        assert item.item_name == ITEM_GUIDE_NEW
        assert item.item_pub is False  # hidden

    def test_respondus_classic_guide_file_name(self):
        """Respondus's Classic guide ("…Guide-Instructure-Student…") is the Classic guide, not the New one."""
        item = match_file({"id": 5, "filename": "RLDB-QuickStartGuide-Instructure-Student+%281%29.pdf",
                           "display_name": "RLDB-QuickStartGuide-Instructure-Student (1).pdf", "hidden": False})
        assert item.item_name == ITEM_GUIDE_CLASSIC

    def test_display_name_is_matched_too(self):
        """A file whose stored filename differs is recognised by its display name."""
        item = match_file({"id": 6, "filename": "file.pdf", "display_name": "Guide Classic.pdf", "hidden": False})
        assert item.item_name == ITEM_GUIDE_CLASSIC

    def test_hidden_defaults_true_when_missing(self):
        """Reference default: hidden defaults True, so pub defaults False when key absent."""
        item = match_file({"id": 3, "filename": "Guide-something.pdf"})
        assert item.item_pub is False

    def test_no_match_returns_none(self):
        """A file with no recognised keyword is not a Respondus item."""
        assert match_file({"id": 4, "filename": "unrelated.pdf"}) is None


class TestMatchLink:
    def test_matches_lockdown_browser_download(self):
        """An external link titled "Lockdown Browser Download" matches the download-link item."""
        item = match_link({
            "id": 5, "type": "ExternalUrl",
            "title": "Lockdown Browser Download Link", "published": True,
        })
        assert item.item_name == ITEM_DOWNLOAD_LINK
        assert item.item_type == "Link"

    def test_requires_lockdown_browser_phrase(self):
        """A link title must mention "Lockdown Browser" to be considered at all."""
        assert match_link({"id": 6, "title": "Download something else"}) is None

    def test_no_keyword_match_returns_none(self):
        """Contains 'Lockdown Browser' but no recognizable keyword after it."""
        assert match_link({"id": 7, "title": "Lockdown Browser Miscellaneous"}) is None


class TestMatchQuizzes:
    def test_classic_practice_quiz_matches(self):
        """A "Test out" classic quiz matches the classic practice-quiz item."""
        item = match_classic_quiz({"id": 1, "title": "Test out Respondus Classic Quizzes", "published": True})
        assert item.item_name == ITEM_PRACTICE_CLASSIC_QUIZ
        assert item.item_type == "Classic Quiz"

    def test_classic_exam_quiz_does_not_match(self):
        """A regular exam quiz (no 'Test out') is a course-level signal, not an item."""
        assert match_classic_quiz({"id": 2, "title": "Respondus Midterm Exam"}) is None

    def test_new_practice_quiz_matches(self):
        """A "Test out" new quiz matches the new practice-quiz item."""
        item = match_new_quiz({"id": 3, "title": "Test out Respondus New Quizzes", "published": False})
        assert item.item_name == ITEM_PRACTICE_NEW_QUIZ
        assert item.item_type == "New Quiz"
        assert item.item_pub is False

    def test_new_exam_quiz_does_not_match(self):
        """A real Respondus exam in New Quizzes is not reported as an item."""
        assert match_new_quiz({"id": 4, "title": "Respondus Final Exam"}) is None


class TestMissingItem:
    def test_missing_item_exists_false(self):
        """A missing-item placeholder has exists=False, the given name, and no type."""
        item = missing_item("Some Standard Name")
        assert item.exists is False
        assert item.item_name == "Some Standard Name"
        assert item.item_type == ""


class TestApplyModuleMembership:
    def test_matches_by_content_id(self):
        """An item whose id equals a module item's content_id is marked as in that module."""
        item = RespondusItem(item_name="X", item_type="Page", item_id=42)
        modules = [{"published": True, "items": [{"content_id": 42, "title": "X"}]}]
        apply_module_membership(item, modules)
        assert item.in_mod is True
        assert item.mod_pub is True

    def test_matches_by_id_fallback(self):
        """An item whose id equals the module item's own id (links) is also matched."""
        item = RespondusItem(item_name="X", item_type="Link", item_id=99)
        modules = [{"published": False, "items": [{"id": 99, "title": "X"}]}]
        apply_module_membership(item, modules)
        assert item.in_mod is True
        assert item.mod_pub is False

    def test_no_match_leaves_defaults(self):
        """An item not referenced by any module keeps in_mod and mod_pub False."""
        item = RespondusItem(item_name="X", item_type="Page", item_id=1)
        modules = [{"published": True, "items": [{"content_id": 999}]}]
        apply_module_membership(item, modules)
        assert item.in_mod is False
        assert item.mod_pub is False

    def test_renames_item_on_more_specific_module_title(self):
        """A matching module item with a more specific title renames the item to that standard name."""
        item = RespondusItem(item_name="Wrong Name", item_type="Page", item_id=7)
        modules = [{"published": True, "items": [
            {"content_id": 7, "title": "Something with Video in it"},
        ]}]
        apply_module_membership(item, modules)
        assert item.item_name == ITEM_INTRO_VIDEO

    def test_stops_at_first_matching_module(self):
        """Once matched in one module, later modules don't overwrite the result."""
        item = RespondusItem(item_name="X", item_type="Page", item_id=1)
        modules = [
            {"published": True, "items": [{"content_id": 1}]},
            {"published": False, "items": [{"content_id": 1}]},
        ]
        apply_module_membership(item, modules)
        assert item.mod_pub is True  # from the first (published) module, not the second

    def test_a_published_module_wins_over_an_earlier_unpublished_one(self):
        """An item in an instructor-only module and in a published one counts the published one."""
        item = RespondusItem(item_name="X", item_type="Page", item_id=1)
        modules = [
            {"published": False, "items": [{"content_id": 1}]},
            {"published": True, "items": [{"content_id": 1}]},
        ]
        apply_module_membership(item, modules)
        assert item.in_mod is True and item.mod_pub is True

    def test_item_without_id_never_matches_id_less_module_items(self):
        """An item with no id must not "match" a sub-header that has no content_id."""
        item = RespondusItem(item_name="X", item_type="Page", item_id=None)
        modules = [{"published": True, "items": [{"type": "SubHeader", "title": "Week 1"}]}]
        apply_module_membership(item, modules)
        assert item.in_mod is False

    def test_null_items_and_titles_are_tolerated(self):
        """Modules with null `items` and module items with null titles don't crash the check."""
        item = RespondusItem(item_name="X", item_type="Page", item_id=1)
        modules = [
            {"published": True, "items": None},
            {"published": None, "items": [{"content_id": 1, "title": None}]},
        ]
        apply_module_membership(item, modules)
        assert item.in_mod is True
        assert item.mod_pub is False


class TestNullFields:
    def test_null_page_title_is_no_match(self):
        """A page with a null title is skipped, not a TypeError."""
        assert match_page({"id": 1, "title": None}) is None

    def test_null_filename_is_no_match(self):
        """A file with a null filename is skipped."""
        assert match_file({"id": 1, "filename": None}) is None

    def test_null_link_title_is_no_match(self):
        """A module item with a null title is skipped."""
        assert match_link({"id": 1, "title": None}) is None

    def test_null_quiz_titles_are_no_match(self):
        """Classic and new quizzes with null titles are skipped."""
        assert match_classic_quiz({"id": 1, "title": None}) is None
        assert match_new_quiz({"id": 1, "title": None}) is None

    def test_null_published_reads_as_unpublished(self):
        """A null `published` flag is reported as False rather than None."""
        item = match_classic_quiz({"id": 1, "title": "Test out Respondus Classic", "published": None})
        assert item.item_pub is False


class TestToRow:
    def test_row_has_report_columns(self):
        """to_row produces exactly the Items-sheet fields, tagged with the course's SIS id."""
        item = RespondusItem(item_name="N", item_type="File", item_id=1, item_pub=True, in_mod=True)
        assert item.to_row("SIS-9") == {
            "sis_course_id": "SIS-9", "item_name": "N", "in_mod": True, "mod_pub": False,
            "item_pub": True, "exists": True, "item_type": "File",
        }
