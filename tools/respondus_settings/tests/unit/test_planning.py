"""The update's rules: what each course needs, worked out from its audit (no Canvas)."""

from __future__ import annotations

import pytest

from tools.respondus_settings.models import (
    ITEM_DOWNLOAD_LINK,
    ITEM_GUIDE_CLASSIC,
    ITEM_GUIDE_NEW,
    ITEM_INTRO_VIDEO,
    ITEM_PRACTICE_CLASSIC_QUIZ,
    ITEM_PRACTICE_NEW_QUIZ,
)
from tools.respondus_settings.planning import (
    SourceError,
    new_module_position,
    plan_course,
    read_source,
    source_item_name,
)
from tools.respondus_settings.service import CourseInfo, CourseSnapshot, evaluate_course

CLASSIC_GUIDE_TITLE = "Respondus Lockdown Browser Quick Start Guide Classic Quizzes"
NEW_GUIDE_TITLE = "RLDB-QuickStartGuide-CanvasNewQuizzes-Student.pdf"
CLASSIC_PRACTICE = "Test out Respondus Classic Quizzes - Requires Respondus LockDown Browser + Webcam"
NEW_PRACTICE = "Test out Respondus New Quizzes - Requires Respondus LockDown Browser + Webcam"
DOWNLOAD_URL = "https://download.respondus.com/lockdown/download.php?id=857798048"
VIDEO_URL = "https://www.respondus.com/products/lockdown-browser/student-movie.shtml"

# The source course's module, shaped like E-Learning File Sharing's (course 1411).
SOURCE_MODULES = [
    {"id": 1, "name": "Week 1", "position": 1, "items": []},
    {"id": 15328, "name": "Respondus Lockdown Browser", "position": 23, "published": True, "items": [
        {"id": 80915, "type": "ExternalUrl", "title": "Respondus Lockdown Browser Download",
         "external_url": DOWNLOAD_URL, "new_tab": True},
        {"id": 98519, "type": "ExternalUrl", "title": "Lockdown Browser Intro Video for Students",
         "external_url": VIDEO_URL, "new_tab": True},
        {"id": 80916, "type": "File", "content_id": 218667, "title": CLASSIC_GUIDE_TITLE},
        {"id": 98518, "type": "File", "content_id": 218668, "title": NEW_GUIDE_TITLE},
        {"id": 248096, "type": "Assignment", "content_id": 75684, "title": NEW_PRACTICE},
        {"id": 360968, "type": "Quiz", "content_id": 30145, "title": CLASSIC_PRACTICE},
    ]},
]
SOURCE = read_source({"id": 1411, "name": "E-Learning File Sharing"}, SOURCE_MODULES)

TAB_ON = {"id": "context_external_tool_186", "label": "LockDown Browser", "hidden": None}
TAB_OFF = {**TAB_ON, "hidden": True}
COURSE_INFO = {"id": 900, "name": "Course Information", "position": 2, "published": True, "items": []}


def audit(*, classic=(), new=(), pages=(), files=(), modules=(COURSE_INFO,), tabs=(TAB_ON,)):
    """The audit of a fake course built from these lists."""
    snapshot = CourseSnapshot(tabs=list(tabs), classic_quizzes=list(classic), new_quizzes=list(new),
                              pages=list(pages), files=list(files), modules=list(modules))
    return evaluate_course(CourseInfo(course_id=5, sis_course_id="S", course_name="C", term_id=1), snapshot)


def kinds(plan):
    """The action kinds of a plan, in order."""
    return [a["kind"] for a in plan["actions"]]


CLASSIC_EXAM = {"id": 1, "title": "Midterm - Requires Respondus LockDown Browser", "published": True}
NEW_EXAM = {"id": "500", "title": "Final - Requires Respondus LockDown Browser", "published": True}


class TestReadSource:
    def test_maps_each_standard_item(self):
        """Every item of the source module is recognised, with what is needed to copy it."""
        assert SOURCE["module"] == "Respondus Lockdown Browser"
        assert SOURCE["missing"] == []
        assert SOURCE["items"][ITEM_DOWNLOAD_LINK]["external_url"] == DOWNLOAD_URL
        assert SOURCE["items"][ITEM_GUIDE_CLASSIC]["content_id"] == 218667
        assert SOURCE["items"][ITEM_GUIDE_NEW]["content_id"] == 218668
        assert SOURCE["items"][ITEM_PRACTICE_NEW_QUIZ]["content_id"] == 75684
        assert SOURCE["items"][ITEM_PRACTICE_CLASSIC_QUIZ]["content_id"] == 30145

    def test_missing_items_are_listed(self):
        """A source module without the practice quizzes says so."""
        modules = [{**SOURCE_MODULES[1], "items": SOURCE_MODULES[1]["items"][:4]}]
        source = read_source({"id": 1}, modules)
        assert source["missing"] == [ITEM_PRACTICE_CLASSIC_QUIZ, ITEM_PRACTICE_NEW_QUIZ]

    def test_no_respondus_module_is_an_error(self):
        """A source course without the module can't be used."""
        with pytest.raises(SourceError, match="no “Respondus Lockdown Browser” module"):
            read_source({"id": 1, "name": "Empty"}, [SOURCE_MODULES[0]])

    @pytest.mark.parametrize("item, name", [
        ({"type": "ExternalUrl", "title": "Lockdown Browser Download"}, ITEM_DOWNLOAD_LINK),
        ({"type": "Page", "title": "LockDown Browser Intro Video"}, ITEM_INTRO_VIDEO),
        ({"type": "File", "title": "RLDB-QuickStartGuide-Instructure-Student (1).pdf"}, ITEM_GUIDE_CLASSIC),
        ({"type": "Quiz", "title": "Midterm - Requires Respondus"}, None),
        ({"type": "SubHeader", "title": "Lockdown Browser Download"}, None),
    ])
    def test_source_item_name(self, item, name):
        """Items are recognised by type and title; exams and headers aren't items."""
        assert source_item_name(item) == name


class TestNothingToDo:
    def test_course_without_exams_is_left_alone(self):
        """No Respondus exam: no tab, no module, nothing, even with the tab off."""
        plan = plan_course(audit(tabs=[TAB_OFF]), SOURCE)
        assert plan == {"actions": [], "notes": [], "review": []}

    def test_fully_set_up_course(self):
        """Every needed item published in a published module: nothing to change."""
        module = {"id": 7, "name": "Respondus Lockdown Browser", "position": 3, "published": True, "items": [
            {"id": 71, "type": "ExternalUrl", "title": "Respondus Lockdown Browser Download", "published": True},
            {"id": 72, "type": "ExternalUrl", "title": "Lockdown Browser Intro Video for Students", "published": True},
            {"id": 73, "type": "File", "content_id": 31, "title": CLASSIC_GUIDE_TITLE},
            {"id": 74, "type": "Quiz", "content_id": 2, "title": CLASSIC_PRACTICE},
        ]}
        result = audit(classic=[CLASSIC_EXAM, {"id": 2, "title": CLASSIC_PRACTICE, "published": True}],
                       files=[{"id": 31, "filename": "RLDB-QuickStartGuide-Instructure-Student.pdf",
                               "hidden": False}],
                       modules=[COURSE_INFO, module])
        assert result.errors == []
        assert plan_course(result, SOURCE) == {"actions": [], "notes": [], "review": []}


class TestEmptyCourse:
    def test_classic_course_gets_the_whole_module(self):
        """Tab, new module after Course Information, links, Classic guide and practice quiz, in order."""
        plan = plan_course(audit(classic=[CLASSIC_EXAM], tabs=[TAB_OFF]), SOURCE)
        assert kinds(plan) == ["enable_tab", "create_module", "publish_module",
                               "add_link", "add_link", "copy_file", "copy_quiz"]
        tab, create, _, download, video, guide, quiz = plan["actions"]
        assert tab["tab_id"] == "context_external_tool_186"
        assert (create["position"], create["name"]) == (3, "Respondus Lockdown Browser")
        assert create["label"] == "Create the “Respondus Lockdown Browser” module after “Course Information”"
        assert (download["url"], video["url"]) == (DOWNLOAD_URL, VIDEO_URL)
        assert (guide["source_id"], guide["title"]) == (218667, CLASSIC_GUIDE_TITLE)
        assert (quiz["source_id"], quiz["engine"]) == (30145, "classic")

    def test_both_engines_get_both_guides_and_quizzes(self):
        """A course with Classic and New Quizzes exams gets each engine's guide and practice quiz."""
        plan = plan_course(audit(classic=[CLASSIC_EXAM], new=[NEW_EXAM]), SOURCE)
        copies = [(a["kind"], a["source_id"]) for a in plan["actions"] if a["kind"].startswith("copy")]
        assert copies == [("copy_file", 218667), ("copy_file", 218668),
                          ("copy_quiz", 30145), ("copy_quiz", 75684)]

    def test_new_quizzes_course_gets_only_new_items(self):
        """A New Quizzes-only course doesn't get the Classic guide or practice quiz."""
        plan = plan_course(audit(new=[NEW_EXAM]), SOURCE)
        names = [a.get("name") for a in plan["actions"] if a.get("name")]
        assert ITEM_GUIDE_CLASSIC not in names and ITEM_PRACTICE_CLASSIC_QUIZ not in names
        assert ITEM_GUIDE_NEW in names and ITEM_PRACTICE_NEW_QUIZ in names

    def test_item_missing_from_the_source_is_a_note(self):
        """When the source has no copy of an item, the plan says so instead of copying."""
        source = read_source({"id": 1}, [{**SOURCE_MODULES[1], "items": SOURCE_MODULES[1]["items"][:4]}])
        plan = plan_course(audit(classic=[CLASSIC_EXAM]), source)
        assert "copy_quiz" not in kinds(plan)
        assert plan["notes"] == [f"“{ITEM_PRACTICE_CLASSIC_QUIZ}” is missing, and the source course has none to copy"]

    def test_course_without_the_tool_gets_a_note(self):
        """A course whose navigation doesn't list LockDown Browser can't have its tab turned on."""
        plan = plan_course(audit(classic=[CLASSIC_EXAM], tabs=[]), SOURCE)
        assert "enable_tab" not in kinds(plan)
        assert "can't be turned on" in plan["notes"][0]


class TestExistingItems:
    RESPONDUS_MODULE = {"id": 7, "name": "Respondus Lockdown Browser", "position": 3, "published": True,
                        "items": [
                            {"id": 71, "type": "ExternalUrl", "title": "Respondus Lockdown Browser Download",
                             "published": True},
                            {"id": 72, "type": "ExternalUrl", "title": "Lockdown Browser Intro Video for Students",
                             "published": True},
                        ]}

    def test_guide_only_in_files_is_put_in_the_module(self):
        """A New Quizzes guide sitting in Files goes into the existing module, titled like the source's."""
        result = audit(new=[NEW_EXAM, {"id": "9", "title": NEW_PRACTICE, "published": True}],
                       files=[{"id": 40, "filename": NEW_GUIDE_TITLE, "hidden": False}],
                       modules=[COURSE_INFO, {**self.RESPONDUS_MODULE, "items": [
                           *self.RESPONDUS_MODULE["items"],
                           {"id": 75, "type": "Assignment", "content_id": "9", "title": NEW_PRACTICE}]}])
        plan = plan_course(result, SOURCE)
        assert kinds(plan) == ["add_item"]
        [action] = plan["actions"]
        assert (action["type"], action["content_id"], action["title"]) == ("File", 40, NEW_GUIDE_TITLE)
        assert action["label"].endswith("(now in no module)")

    def test_unpublished_respondus_module_is_published(self):
        """Items already in an unpublished Respondus module only need the module published."""
        module = {**self.RESPONDUS_MODULE, "published": False, "items": [
            *self.RESPONDUS_MODULE["items"],
            {"id": 73, "type": "Quiz", "content_id": 2, "title": CLASSIC_PRACTICE},
            {"id": 74, "type": "File", "content_id": 31, "title": CLASSIC_GUIDE_TITLE}]}
        result = audit(classic=[CLASSIC_EXAM, {"id": 2, "title": CLASSIC_PRACTICE, "published": True}],
                       files=[{"id": 31, "filename": "Guide Classic.pdf", "hidden": False}],
                       modules=[COURSE_INFO, module])
        plan = plan_course(result, SOURCE)
        assert [(a["kind"], a.get("module_id")) for a in plan["actions"]] == [("publish_module", 7)]

    def test_item_in_an_unpublished_other_module_is_added_to_ours(self):
        """A practice quiz kept only in an instructor-only module is added to the Respondus module too."""
        hidden = {"id": 8, "name": "Online Instructor Resources [DO NOT PUBLISH]", "position": 1,
                  "published": False, "items": [{"id": 81, "type": "Quiz", "content_id": 2, "title": CLASSIC_PRACTICE}]}
        result = audit(classic=[CLASSIC_EXAM, {"id": 2, "title": CLASSIC_PRACTICE, "published": False}],
                       files=[{"id": 31, "filename": "Guide Classic.pdf", "hidden": False}],
                       modules=[hidden, COURSE_INFO, {**self.RESPONDUS_MODULE, "items": [
                           *self.RESPONDUS_MODULE["items"],
                           {"id": 74, "type": "File", "content_id": 31, "title": CLASSIC_GUIDE_TITLE}]}])
        plan = plan_course(result, SOURCE)
        assert kinds(plan) == ["add_item", "publish"]
        add, publish = plan["actions"]
        assert (add["type"], add["content_id"]) == ("Quiz", 2)
        assert "now only in “Online Instructor Resources [DO NOT PUBLISH]”" in add["label"]
        assert (publish["item_type"], publish["id"]) == ("Classic Quiz", 2)

    def test_link_in_an_unpublished_other_module_is_copied_not_published(self):
        """A link only in an unpublished module gets a published copy in ours; the original is left."""
        hidden = {"id": 8, "name": "Instructor Resources", "position": 1, "published": False, "items": [
            {"id": 81, "type": "ExternalUrl", "title": "Respondus Lockdown Browser Download",
             "external_url": "https://example.test/dl", "published": False}]}
        module = {**self.RESPONDUS_MODULE, "items": [self.RESPONDUS_MODULE["items"][1]]}
        result = audit(classic=[CLASSIC_EXAM, {"id": 2, "title": CLASSIC_PRACTICE, "published": True}],
                       files=[{"id": 31, "filename": "Guide Classic.pdf", "hidden": False}],
                       modules=[hidden, COURSE_INFO, {**module, "items": [
                           *module["items"],
                           {"id": 73, "type": "Quiz", "content_id": 2},
                           {"id": 74, "type": "File", "content_id": 31, "title": CLASSIC_GUIDE_TITLE}]}])
        plan = plan_course(result, SOURCE)
        assert kinds(plan) == ["add_link"]
        assert plan["actions"][0]["url"] == "https://example.test/dl"

    def test_page_items_are_published_by_url(self):
        """An unpublished Download page in a published module is published through its url."""
        module = {**self.RESPONDUS_MODULE, "items": [
            {"id": 71, "type": "Page", "content_id": 60, "title": "Lockdown Browser Download"},
            self.RESPONDUS_MODULE["items"][1],
            {"id": 73, "type": "Quiz", "content_id": 2},
            {"id": 74, "type": "File", "content_id": 31, "title": CLASSIC_GUIDE_TITLE}]}
        result = audit(classic=[CLASSIC_EXAM, {"id": 2, "title": CLASSIC_PRACTICE, "published": True}],
                       pages=[{"id": 60, "url": "lockdown-download", "title": "Lockdown Browser Download",
                               "published": False}],
                       files=[{"id": 31, "filename": "Guide Classic.pdf", "hidden": False}],
                       modules=[COURSE_INFO, module])
        plan = plan_course(result, SOURCE)
        assert [(a["kind"], a.get("page_url")) for a in plan["actions"]] == [("publish", "lockdown-download")]

    def test_a_stray_second_copy_is_ignored(self):
        """A guide placed in the module plus a stray copy in Files needs nothing."""
        module = {**self.RESPONDUS_MODULE, "items": [
            *self.RESPONDUS_MODULE["items"],
            {"id": 73, "type": "Quiz", "content_id": 2},
            {"id": 74, "type": "File", "content_id": 31, "title": CLASSIC_GUIDE_TITLE}]}
        result = audit(classic=[CLASSIC_EXAM, {"id": 2, "title": CLASSIC_PRACTICE, "published": True}],
                       files=[{"id": 31, "filename": "RLDB-QuickStartGuide-Instructure-Student.pdf", "hidden": False},
                              {"id": 32, "filename": "RLDB-QuickStartGuide-Instructure-Student (1).pdf",
                               "hidden": True}],
                       modules=[COURSE_INFO, module])
        assert result.errors == []
        assert plan_course(result, SOURCE)["actions"] == []

    def test_extra_practice_quiz_outside_the_module_is_deleted(self):
        """A New Quizzes practice quiz in a Classic-only course is deleted, unpublished or not."""
        result = audit(classic=[CLASSIC_EXAM], new=[{"id": "9", "title": NEW_PRACTICE, "published": False}])
        plan = plan_course(result, SOURCE)
        delete = [a for a in plan["actions"] if a["kind"] == "delete"]
        assert delete == [{"kind": "delete", "item_type": "New Quiz", "id": "9", "title": NEW_PRACTICE,
                           "module_items": [],
                           "label": f"Delete the New Quizzes practice quiz “{NEW_PRACTICE}” from the course "
                                    "(no New Quizzes exams)"}]
        assert all(a.get("name") != ITEM_PRACTICE_NEW_QUIZ for a in plan["actions"])


RESPONDUS = {"id": 7, "name": "Respondus Lockdown Browser", "position": 3, "published": True}
LINKS = [
    {"id": 71, "type": "ExternalUrl", "title": "Respondus Lockdown Browser Download", "published": True},
    {"id": 72, "type": "ExternalUrl", "title": "Lockdown Browser Intro Video for Students", "published": True},
]
CLASSIC_GUIDE_FILE = {"id": 31, "filename": "RLDB-QuickStartGuide-Instructure-Student.pdf", "hidden": False}
NEW_GUIDE_FILE = {"id": 32, "filename": NEW_GUIDE_TITLE, "hidden": False}


class TestModuleHoldsOnlyWhatIsNeeded:
    def test_unused_engine_items_are_deleted(self):
        """Classic exams only: the New Quizzes guide and practice quiz are deleted, out of their modules first."""
        module = {**RESPONDUS, "items": [
            *LINKS,
            {"id": 73, "type": "File", "content_id": 31, "title": CLASSIC_GUIDE_TITLE},
            {"id": 74, "type": "File", "content_id": 32, "title": NEW_GUIDE_TITLE},
            {"id": 75, "type": "Quiz", "content_id": 2, "title": CLASSIC_PRACTICE},
            {"id": 76, "type": "Assignment", "content_id": 9, "title": NEW_PRACTICE},
        ]}
        result = audit(classic=[CLASSIC_EXAM, {"id": 2, "title": CLASSIC_PRACTICE, "published": True}],
                       new=[{"id": "9", "title": NEW_PRACTICE, "published": True}],
                       files=[CLASSIC_GUIDE_FILE, NEW_GUIDE_FILE], modules=[COURSE_INFO, module])
        plan = plan_course(result, SOURCE)
        assert [(a["kind"], a["item_type"], a["id"], a["module_items"]) for a in plan["actions"]] == [
            ("delete", "File", 32, [[7, 74]]), ("delete", "New Quiz", "9", [[7, 76]])]
        assert plan["actions"][0]["label"] == (f"Delete the New Quizzes guide “{NEW_GUIDE_TITLE}” from the course "
                                               "(no New Quizzes exams)")
        assert plan["review"] == []

    def test_every_copy_of_an_unused_guide_is_deleted(self):
        """Stray copies in Files go too; a guide only in the module (not found in Files) by its title."""
        module = {**RESPONDUS, "items": [
            *LINKS,
            {"id": 73, "type": "File", "content_id": 31, "title": CLASSIC_GUIDE_TITLE},
            {"id": 74, "type": "File", "content_id": 40, "title": NEW_GUIDE_TITLE},
            {"id": 75, "type": "Quiz", "content_id": 2, "title": CLASSIC_PRACTICE},
        ]}
        result = audit(classic=[CLASSIC_EXAM, {"id": 2, "title": CLASSIC_PRACTICE, "published": True}],
                       files=[CLASSIC_GUIDE_FILE, NEW_GUIDE_FILE,
                              {"id": 33, "filename": "RLDB-QuickStartGuide-CanvasNewQuizzes-Student-1.pdf"}],
                       modules=[COURSE_INFO, module])
        deleted = [(a["item_type"], a["id"]) for a in plan_course(result, SOURCE)["actions"] if a["kind"] == "delete"]
        assert deleted == [("File", 32), ("File", 33), ("File", 40)]

    def test_an_instructor_guide_is_never_deleted(self):
        """Respondus's instructor guide isn't the student guide (PSY-224-OL-A, 2026)."""
        result = audit(classic=[CLASSIC_EXAM],
                       files=[{"id": 34, "filename": "RLDB-QuickStartGuide-Instructor-CanvasNewQuizzes.pdf"}])
        assert not [a for a in plan_course(result, SOURCE)["actions"] if a["kind"] == "delete"]

    def test_a_module_title_does_not_override_the_file(self):
        """A module item titled like the New guide that is really the Classic guide file is kept."""
        module = {**RESPONDUS, "items": [*LINKS, {"id": 73, "type": "File", "content_id": 31, "title": NEW_GUIDE_TITLE},
                                         {"id": 75, "type": "Quiz", "content_id": 2, "title": CLASSIC_PRACTICE}]}
        result = audit(classic=[CLASSIC_EXAM, {"id": 2, "title": CLASSIC_PRACTICE, "published": True}],
                       files=[CLASSIC_GUIDE_FILE], modules=[COURSE_INFO, module])
        assert not [a for a in plan_course(result, SOURCE)["actions"] if a["kind"] == "delete"]

    def test_both_engines_keep_everything(self):
        """Classic and New Quizzes exams: both guides and both practice quizzes stay."""
        module = {**RESPONDUS, "items": [
            *LINKS,
            {"id": 73, "type": "File", "content_id": 31, "title": CLASSIC_GUIDE_TITLE},
            {"id": 74, "type": "File", "content_id": 32, "title": NEW_GUIDE_TITLE},
            {"id": 75, "type": "Quiz", "content_id": 2, "title": CLASSIC_PRACTICE},
            {"id": 76, "type": "Assignment", "content_id": 9, "title": NEW_PRACTICE},
        ]}
        result = audit(classic=[CLASSIC_EXAM, {"id": 2, "title": CLASSIC_PRACTICE, "published": True}],
                       new=[NEW_EXAM, {"id": "9", "title": NEW_PRACTICE, "published": True}],
                       files=[CLASSIC_GUIDE_FILE, NEW_GUIDE_FILE], modules=[COURSE_INFO, module])
        assert result.errors == []
        assert plan_course(result, SOURCE)["actions"] == []



class TestRenamedPracticeQuiz:
    def test_quiz_in_the_module_is_taken_as_the_practice_quiz(self):
        """No "Test out" quiz: the Classic quiz in the Respondus module is the practice quiz, flagged to check."""
        module = {**RESPONDUS, "items": [*LINKS, {"id": 75, "type": "Quiz", "content_id": 2,
                                                   "title": "Respondus Practice"}]}
        result = audit(classic=[CLASSIC_EXAM, {"id": 2, "title": "Respondus Practice", "published": True}],
                       files=[CLASSIC_GUIDE_FILE], modules=[COURSE_INFO, module])
        assert result.has_classic_practice
        assert "Classic Practice Quiz is Missing!" not in result.errors
        plan = plan_course(result, SOURCE)
        assert "copy_quiz" not in kinds(plan)
        assert plan["review"] == [
            "“Respondus Practice” is taken to be the Classic practice quiz because it is in the Respondus "
            "module: check that it is one (if not, add the practice quiz by hand)"]

    def test_a_renamed_practice_quiz_is_not_an_exam(self):
        """A quiz in the module that mentions Respondus is the practice quiz, not an exam."""
        module = {**RESPONDUS, "items": [{"id": 75, "type": "Assignment", "content_id": 9,
                                          "title": "Watch Respondus Demo"}]}
        result = audit(new=[{"id": "9", "title": "Watch Respondus Demo", "published": True}],
                       modules=[COURSE_INFO, module])
        assert not result.has_exams

    def test_test_out_quiz_wins_over_an_exam_in_the_module(self):
        """A real exam kept in the Respondus module stays an exam when a "Test out" quiz is there."""
        module = {**RESPONDUS, "items": [
            {"id": 75, "type": "Assignment", "content_id": 9, "title": NEW_PRACTICE},
            {"id": 76, "type": "Assignment", "content_id": 500, "title": NEW_EXAM["title"]}]}
        result = audit(new=[NEW_EXAM, {"id": "9", "title": NEW_PRACTICE, "published": True}],
                       modules=[COURSE_INFO, module])
        assert result.has_new_exam
        assert result.renamed_practice == []
        assert plan_course(result, SOURCE)["review"] == []

    def test_engine_comes_from_canvas_not_the_title(self):
        """A New Quiz titled like the Classic practice quiz is the New Quizzes practice quiz."""
        title = "Test out Respondus Classic Quizzes - Requires Respondus LockDown Browser + Webcam"
        module = {**RESPONDUS, "items": [{"id": 75, "type": "Assignment", "content_id": 9, "title": title}]}
        result = audit(new=[NEW_EXAM, {"id": "9", "title": title, "published": True}],
                       modules=[COURSE_INFO, module])
        practice = [i for i in result.items if i.exists and i.item_type == "New Quiz"]
        assert [i.item_name for i in practice] == [ITEM_PRACTICE_NEW_QUIZ]
        assert "copy_quiz" not in kinds(plan_course(result, SOURCE))

    def test_renamed_quiz_of_an_unused_engine_is_left_alone(self):
        """A guessed practice quiz is never deleted, only flagged."""
        module = {**RESPONDUS, "items": [{"id": 76, "type": "Assignment", "content_id": 9,
                                          "title": "Lockdown check"}]}
        result = audit(classic=[CLASSIC_EXAM], new=[{"id": "9", "title": "Lockdown check", "published": True}],
                       modules=[COURSE_INFO, module])
        plan = plan_course(result, SOURCE)
        assert not [a for a in plan["actions"] if a["kind"] == "delete"]
        assert plan["review"] == [
            "“Lockdown check” is in the Respondus module but the course has no New Quizzes exams: "
            "left as it is, check whether it belongs there"]

    def test_copy_next_to_a_lookalike_is_flagged(self):
        """A practice quiz is copied in even when one may be there under another name, and that's flagged."""
        lookalike = {"id": 3, "title": "PRACTICE RESPONDUS EXAM - Requires Respondus LockDown Browser",
                     "published": True}
        result = audit(classic=[CLASSIC_EXAM, lookalike])
        plan = plan_course(result, SOURCE)
        assert "copy_quiz" in kinds(plan)
        assert plan["review"] == [
            f"A Classic practice quiz is copied in, but “{lookalike['title']}” may already be one: "
            "if it is, delete one of the two"]


class TestNewModulePosition:
    def test_after_course_information(self):
        """Right after the first Course Information module."""
        modules = [{"name": "Instructor Resources", "position": 1}, {"name": "Course Information", "position": 2},
                   {"name": "Week 1", "position": 3}]
        assert new_module_position(modules) == (3, "Course Information")

    def test_after_start_here(self):
        """"Start Here" counts as course information too."""
        assert new_module_position([{"name": "Start Here!", "position": 1}]) == (2, "Start Here!")

    def test_top_when_there_is_none(self):
        """No course-information module: the new one goes first."""
        assert new_module_position([{"name": "Week 1", "position": 1}]) == (1, None)
        assert new_module_position([]) == (1, None)
