"""
Domain models for the Respondus LockDown Browser settings audit.

Six standardized items make up a properly-configured course: a download
link, an intro video page, two quick-start-guide files (classic/new
quiz engine), and two practice quizzes (classic/new engine). This
module defines the standardized identity of each one and the matching
rules used to recognize them from raw Canvas API payloads.

Ported from the reference tool's ``modules_classes.py`` with one
structural change: the reference used five near-identical classes
(``Page``, ``File``, ``Link``, ``ClassicQuiz``, ``NewQuiz``) that never
had type-specific behavior after construction — everything downstream
read their attributes uniformly. Collapsed here to one ``RespondusItem``
dataclass plus small ``match_*`` functions. Same matching rules,
faithfully ported; see ``service.py`` for why this also fixes a real
bug in the original's course-level publication check.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Standardized item identities — verbatim from the reference's name_list.
# ---------------------------------------------------------------------------

ITEM_DOWNLOAD_LINK = "Respondus Lockdown Browser Download"
ITEM_INTRO_VIDEO = "Lockdown Browser Intro Video for Students"
ITEM_GUIDE_CLASSIC = "Respondus Lockdown Browser Quick Start Guide Classic Quizzes"
ITEM_GUIDE_NEW = "RLDB-QuickStartGuide-CanvasNewQuizzes-Student"
ITEM_PRACTICE_NEW_QUIZ = "Test out Respondus New Quizzes - Requires Respondus LockDown Browser + Webcam"
ITEM_PRACTICE_CLASSIC_QUIZ = "Test out Respondus Classic Quizzes - Requires Respondus LockDown Browser + Webcam"

# Order matters — this is the order items appear in the Items report sheet.
STANDARD_ITEM_NAMES = [
    ITEM_DOWNLOAD_LINK,
    ITEM_INTRO_VIDEO,
    ITEM_GUIDE_CLASSIC,
    ITEM_GUIDE_NEW,
    ITEM_PRACTICE_NEW_QUIZ,
    ITEM_PRACTICE_CLASSIC_QUIZ,
]

# Fuzzy keyword -> standardized name, used for title/filename matching.
# Verbatim from the reference's unique_word_list / name_list pairing.
KEYWORD_TO_NAME: dict[str, str] = {
    "Download": ITEM_DOWNLOAD_LINK,
    "Video": ITEM_INTRO_VIDEO,
    "Guide Classic": ITEM_GUIDE_CLASSIC,
    "Guide-": ITEM_GUIDE_NEW,
    "Respondus New": ITEM_PRACTICE_NEW_QUIZ,
    "Respondus Classic": ITEM_PRACTICE_CLASSIC_QUIZ,
}


@dataclass
class RespondusItem:
    """One matched Respondus-related item (link, page, file, or practice quiz)."""

    item_name: str
    item_type: str  # 'Link' | 'Page' | 'File' | 'Classic Quiz' | 'New Quiz'
    item_id: int | str | None = None
    item_pub: bool = False
    in_mod: bool = False
    mod_pub: bool = False
    exists: bool = True  # always True for a matched item; False only for "missing" placeholders

    def to_row(self, sis_course_id: str) -> dict:
        """Flatten this item into one row of the report's Items sheet."""
        return {
            "sis_course_id": sis_course_id,
            "item_name": self.item_name,
            "in_mod": self.in_mod,
            "mod_pub": self.mod_pub,
            "item_pub": self.item_pub,
            "exists": self.exists,
            "item_type": self.item_type,
        }


def missing_item(name: str) -> RespondusItem:
    """A placeholder for a standardized item that wasn't found in the course."""
    return RespondusItem(item_name=name, item_type="", exists=False)


# ---------------------------------------------------------------------------
# Matching functions — one per Canvas entity type.
#
# Each returns a RespondusItem on a match, or None. All matching rules are
# ported verbatim from modules_classes.py's page_data/file_data/link_data/
# classic_quiz_data/new_quiz_data methods.
# ---------------------------------------------------------------------------

def match_page(data: dict[str, Any]) -> RespondusItem | None:
    """Pages are pre-filtered server-side by search_term='Lockdown'."""
    title = data.get("title") or ""
    for keyword in ("Download", "Video"):  # only these two apply to pages
        if keyword in title:
            return RespondusItem(
                item_name=KEYWORD_TO_NAME[keyword],
                item_type="Page",
                item_id=data.get("id"),
                item_pub=bool(data.get("published")),
            )
    return None


def match_file(data: dict[str, Any]) -> RespondusItem | None:
    """Files are pre-filtered server-side by search_term='Quick Start' or 'QuickStart'."""
    filename = data.get("filename") or ""
    for keyword in ("Guide Classic", "Guide-"):  # only these two apply to files
        if keyword in filename:
            return RespondusItem(
                item_name=KEYWORD_TO_NAME[keyword],
                item_type="File",
                item_id=data.get("id"),
                # Canvas's file API reports `hidden`, not `published` —
                # visible-to-students means not hidden.
                item_pub=not data.get("hidden", True),
            )
    return None


def match_link(module_item: dict[str, Any]) -> RespondusItem | None:
    """
    Links are found by scanning every module's items for an ExternalUrl
    whose title mentions "Lockdown Browser" — there's no dedicated Canvas
    endpoint to search external-URL module items directly.
    """
    title = module_item.get("title") or ""
    if "Lockdown Browser" not in title:
        return None
    for keyword, name in KEYWORD_TO_NAME.items():
        if keyword in title:
            return RespondusItem(
                item_name=name,
                item_type="Link",
                item_id=module_item.get("id"),
                item_pub=bool(module_item.get("published")),
            )
    return None


def match_classic_quiz(data: dict[str, Any]) -> RespondusItem | None:
    """
    Only matches the *practice* classic quiz — a regular Respondus exam
    quiz is a course-level signal (see service.py's page_errors check),
    never an item to report on individually.
    """
    title = data.get("title") or ""
    if "Test out" not in title:
        return None
    return RespondusItem(
        item_name=ITEM_PRACTICE_CLASSIC_QUIZ,
        item_type="Classic Quiz",
        item_id=data.get("id"),
        item_pub=bool(data.get("published")),
    )


def match_new_quiz(data: dict[str, Any]) -> RespondusItem | None:
    """Only matches the practice new quiz — see match_classic_quiz's note."""
    title = data.get("title") or ""
    if "Test out" not in title:
        return None
    return RespondusItem(
        item_name=ITEM_PRACTICE_NEW_QUIZ,
        item_type="New Quiz",
        item_id=data.get("id"),
        item_pub=bool(data.get("published")),
    )


def apply_module_membership(item: RespondusItem, modules: list[dict[str, Any]]) -> None:
    """
    Check whether `item` appears in any of the course's modules, and if
    so, mark it in_mod=True and record whether that module is published.

    Mutates `item` in place — matches the reference's Module.item_in_mod
    behavior, including its title-based rename-on-match (an item found
    via one search that turns out to also appear as a module item with a
    more specific matching title gets its name corrected).
    """
    if item.item_id is None:
        # str(None) == "None" would otherwise "match" any module item with no
        # content_id (sub-headers, for example).
        return
    for module in modules:
        for module_item in module.get("items") or []:
            content_id = module_item.get("content_id")
            item_ref_id = module_item.get("id")
            if str(content_id) == str(item.item_id) or str(item_ref_id) == str(item.item_id):
                for keyword, name in KEYWORD_TO_NAME.items():
                    if keyword in (module_item.get("title") or ""):
                        item.item_name = name
                item.in_mod = True
                item.mod_pub = bool(module.get("published"))
                return
