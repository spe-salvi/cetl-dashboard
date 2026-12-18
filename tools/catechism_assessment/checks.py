"""
The rules of the Catechism Assessment review, with no Canvas calls.

Each check here is one step of CETL's "Catechism Assessment Update"
procedure (a Scribe guide) turned into a question about the data:

- On each blueprint (steps 1-18): are Exam 1 and Exam 2 there once each,
  published, locked again after editing, with the open and close dates
  entered for the term (Gaming, Austria has its own)? Is everything
  synced, and are the associations this term's sections only?
- On each section after the sync (steps 19-44): is the Catechism
  Assessment module placed among the weeks, with no empty copies? Is
  there one Catechism Assessment Information page, one copy of each exam
  (the blueprint's, with the lock icon, on the entered dates), and no empty "Assignments" or
  "CCC Assessments" assignment groups? The module goes right after Week 2
  (or Module 2), in the blueprint when it has weeks and in every section.

The service fetches the data; these functions only read it, so they are
tested directly with plain dicts.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

# Canvas stores times in UTC; staff read them in Eastern time.
LOCAL_TZ = ZoneInfo("America/New_York")

EXAM_NUMBERS = (1, 2)
COURSE_NUMBERS = ("101", "110", "115")

MODULE_NAME = "Catechism Assessment"
INFO_PAGE_TITLE = "Catechism Assessment Information"
CCC_GROUP = "CCC Assessments"
DEFAULT_GROUP = "Assignments"

# "THE-101 CCC Assessment Exam 1" -> 1
_EXAM_TITLE = re.compile(r"CCC\s+Assessment\s+Exam\s*(\d)", re.IGNORECASE)
# "BP-THE-110-GA", "THE-110-OL Fall26 BluePrint", "THE-110 CCC Assessment ..." -> "110"
_COURSE_NUMBER = re.compile(r"THE-(101|110|115)(?!\d)", re.IGNORECASE)
# A section's course code starts with its course: "THE-101-B", "THE-115-OL-A", "THE-101-GK".
_SECTION_CODE = re.compile(r"^THE-(101|110|115)(?!\d)", re.IGNORECASE)
_WEEK_MODULE = re.compile(r"^\s*Week\s+\d+", re.IGNORECASE)
# The module the Catechism Assessment module goes right after: "Week 2", "Week 2: Theology
# and Scripture", "Module 2" (not "Week 20").
_WEEK_TWO = re.compile(r"^\s*(?:Week|Module)\s*0?2(?!\d)", re.IGNORECASE)
# Gaming, Austria courses: "BP-THE-101-GA", "THE-110-GA", "THE-115-GA-1" (not section "-G").
_GAMING = re.compile(r"-GA(?![A-Z0-9])", re.IGNORECASE)
# Sandbox copies of blueprints ("SND-THE-110-OL-SUMMER25(OL-2)") are never Catechism blueprints.
_SANDBOX = re.compile(r"(?:^|\s)SND-|sandbox", re.IGNORECASE)
# GK Chesterton dual-enrollment sections ("THE-101-GK", "THE-101-GK-CC") don't take the exams.
_GK = re.compile(r"-GK(?![A-Z0-9])", re.IGNORECASE)

# The two campuses whose exams fall on different dates. Online sections
# follow the main-campus dates.
CAMPUS_MAIN = "main"
CAMPUS_GAMING = "gaming"
CAMPUS_LABELS = {CAMPUS_MAIN: "Main campus & online", CAMPUS_GAMING: "Gaming, Austria"}

# An exam opens at the start of its open day and closes (due and until) at
# the end of its close day, Eastern time, as on every blueprint so far.
OPEN_TIME = time(0, 0)
CLOSE_TIME = time(23, 59)


# ---------------------------------------------------------------------------
# Small readers
# ---------------------------------------------------------------------------

def exam_number(title: str | None) -> int | None:
    """1 or 2 for a CCC Assessment exam's title, None for any other quiz."""
    match = _EXAM_TITLE.search(title or "")
    if not match:
        return None
    number = int(match.group(1))
    return number if number in EXAM_NUMBERS else None


def course_number(text: str | None) -> str | None:
    """The THE course a blueprint is for ("101", "110" or "115"), from its code or name."""
    match = _COURSE_NUMBER.search(text or "")
    return match.group(1) if match else None


def section_number(course_code: str | None) -> str | None:
    """The THE course a section belongs to, or None if it isn't a THE-101/110/115 section."""
    match = _SECTION_CODE.match((course_code or "").strip())
    return match.group(1) if match else None


def campus_of(text: str | None) -> str:
    """CAMPUS_GAMING for a Gaming, Austria course code or name, else CAMPUS_MAIN."""
    return CAMPUS_GAMING if _GAMING.search(text or "") else CAMPUS_MAIN


def is_sandbox(text: str | None) -> bool:
    """True for a sandbox course ("SND-..." or named sandbox)."""
    return bool(_SANDBOX.search(text or ""))


def is_gk(course_code: str | None) -> bool:
    """True for a GK dual-enrollment section, which has no Catechism exams."""
    return bool(_GK.search(course_code or ""))


def expected_exam(open_day: str | date, close_day: str | date) -> dict:
    """
    The dates an exam should have, as an exam-like dict of UTC ISO strings:
    opens at 12:00 AM on ``open_day``, due and until 11:59 PM on ``close_day``.
    """
    def at(day: str | date, clock: time) -> str:
        """``day`` at ``clock`` Eastern time, as a UTC ISO string."""
        if isinstance(day, str):
            day = date.fromisoformat(day)
        local = datetime.combine(day, clock, tzinfo=LOCAL_TZ)
        return local.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

    close = at(close_day, CLOSE_TIME)
    return {"unlock_at": at(open_day, OPEN_TIME), "due_at": close, "lock_at": close}


def expected_dates(dates: dict) -> dict[str, dict[int, dict]]:
    """
    The request's dates (``{"main": {"exam1": {"open", "close"}, ...}, "gaming": ...}``)
    as expected exams by campus and exam number.
    """
    return {
        campus: {n: expected_exam(windows[f"exam{n}"]["open"], windows[f"exam{n}"]["close"])
                 for n in EXAM_NUMBERS}
        for campus, windows in dates.items()
    }


def parse_time(value: str | None) -> datetime | None:
    """A Canvas ISO-8601 timestamp as an aware datetime, or None when blank or unreadable."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def format_local(value: str | None) -> str:
    """A Canvas timestamp as Eastern time, e.g. "Sun Sep 6, 2026 12:00 AM"; "" when unset."""
    moment = parse_time(value)
    if moment is None:
        return ""
    local = moment.astimezone(LOCAL_TZ)
    hour = local.hour % 12 or 12
    return f"{local:%a %b} {local.day}, {local.year} {hour}:{local:%M} {local:%p}"


def format_short(value: str | None) -> str:
    """A Canvas timestamp as short Eastern time, e.g. "Sep 12 11:59 PM"; "" when unset."""
    moment = parse_time(value)
    if moment is None:
        return ""
    local = moment.astimezone(LOCAL_TZ)
    hour = local.hour % 12 or 12
    return f"{local:%b} {local.day} {hour}:{local:%M} {local:%p}"


def _plural(count: int, word: str, plural: str | None = None) -> str:
    """ "1 copy", "3 copies"."""
    return f"{count} {word if count == 1 else (plural or word + 's')}"


# ---------------------------------------------------------------------------
# Exams
# ---------------------------------------------------------------------------

def exam_summary(quiz: dict) -> dict:
    """The settings of one exam quiz that the review shows and compares."""
    return {
        "quiz_id": quiz.get("id"),
        "title": quiz.get("title") or "",
        "unlock_at": quiz.get("unlock_at"),
        "due_at": quiz.get("due_at"),
        "lock_at": quiz.get("lock_at"),
        "time_limit": quiz.get("time_limit"),
        "allowed_attempts": quiz.get("allowed_attempts"),
        "question_count": quiz.get("question_count"),
        "points_possible": quiz.get("points_possible"),
        "published": bool(quiz.get("published")),
        # In a blueprint, true = the lock icon is on. In a section, true =
        # the copy came from the blueprint and is still locked by it.
        "locked": bool(quiz.get("restricted_by_master_course")),
        # Only set in a section: the copy came from a blueprint sync.
        "from_blueprint": bool(quiz.get("is_master_course_child_content")),
        "show_correct_answers": quiz.get("show_correct_answers"),
        "hide_results": quiz.get("hide_results"),
    }


def group_exams(quizzes: list[dict]) -> dict[int, list[dict]]:
    """The CCC exams among a course's quizzes, as summaries keyed by exam number."""
    exams: dict[int, list[dict]] = {n: [] for n in EXAM_NUMBERS}
    for quiz in quizzes:
        number = exam_number(quiz.get("title"))
        if number is not None:
            exams[number].append(exam_summary(quiz))
    return exams


def _to_minute(moment: datetime | None) -> datetime | None:
    """Drop seconds: Canvas shows 11:59:00 PM and 11:59:59 PM both as 11:59 PM."""
    return moment.replace(second=0, microsecond=0) if moment else None


def exam_dates(exam: dict) -> tuple[datetime | None, datetime | None, datetime | None]:
    """
    (available from, due, until) to the minute, for comparing two exams.

    As datetimes, so "…Z" and "+00:00" compare equal; to the minute, so
    a due time of 11:59:00 PM matches one of 11:59:59 PM (both are used).
    """
    return tuple(_to_minute(parse_time(exam.get(k))) for k in ("unlock_at", "due_at", "lock_at"))


def describe_dates(exam: dict) -> str:
    """ "Sep 6 12:00 AM – Sep 12 11:59 PM" for an issue message, with the due date if different."""
    unlock, due, lock = (format_short(exam.get(k)) for k in ("unlock_at", "due_at", "lock_at"))
    span = f"{unlock or 'no start'} – {lock or 'no end'}"
    if due != lock:
        span += f" (due {due or 'not set'})"
    return span


def dates_match(exam: dict, expected: dict) -> bool:
    """True when an exam's from/due/until equal the expected ones, to the minute."""
    return exam_dates(exam) == exam_dates(expected)


def date_issue(number: int, exam: dict, expected: dict | None, fix: str) -> str | None:
    """The issue for an exam whose dates aren't the expected ones (None if they are, or none given)."""
    if expected is None or dates_match(exam, expected):
        return None
    return (f"Exam {number} dates are {describe_dates(exam)}; "
            f"expected {describe_dates(expected)}: {fix}")


# ---------------------------------------------------------------------------
# Blueprint rules (Scribe steps 1-18)
# ---------------------------------------------------------------------------

def blueprint_module_issue(modules: list[dict] | None) -> str | None:
    """
    The issue for a blueprint whose Catechism module isn't right after Week 2.

    Only blueprints built around weekly modules (the THE-110 online ones)
    can be checked; the others hold just the Catechism module, which is
    placed in each section instead.
    """
    ordered = ordered_modules(modules or [])
    module = next((m for m in ordered if is_catechism_module(m)), None)
    if module is None:
        return None
    index = ordered.index(module)
    after = (ordered[index - 1].get("name") or "").strip() if index > 0 else "(first module)"
    return placement_issue(ordered, module, after)


def blueprint_issues(
    exams: dict[int, list[dict]],
    *,
    unsynced_changes: int,
    other_term_associations: int,
    modules: list[dict] | None = None,
) -> list[str]:
    """
    Everything the Scribe's blueprint steps would fix on this blueprint,
    except the dates (``add_date_issues``, which needs every blueprint).
    """
    issues: list[str] = []
    for number in EXAM_NUMBERS:
        copies = exams.get(number) or []
        if not copies:
            issues.append(f"Exam {number} not found")
            continue
        if len(copies) > 1:
            issues.append(f"Exam {number} appears {len(copies)} times")
        exam = copies[0]
        if not exam["published"]:
            issues.append(f"Exam {number} is unpublished")
        if not exam["locked"]:
            issues.append(f"Exam {number} is unlocked: lock it again in the blueprint")

    module_issue = blueprint_module_issue(modules)
    if module_issue:
        issues.append(module_issue)
    if unsynced_changes:
        issues.append(f"{_plural(unsynced_changes, 'unsynced change')}: sync the blueprint")
    if other_term_associations:
        issues.append(
            f"{_plural(other_term_associations, 'associated course')} from other terms: "
            "remove the old associations"
        )
    return issues


def _checked_blueprints(blueprints: list[dict]) -> list[dict]:
    """
    The blueprints whose dates and settings are judged: those used this
    term, or all of them if none is used yet (a term reviewed after the
    dates are set but before its sections are associated). Old blueprints,
    like last spring's online one, would otherwise only add noise.
    """
    rows = [b for b in blueprints if not b.get("error")]
    return [b for b in rows if b.get("sections_this_term")] or rows


def add_date_issues(blueprints: list[dict], expected: dict[str, dict[int, dict]]) -> None:
    """
    Flag each blueprint exam whose dates aren't the ones entered for its
    campus (Gaming, Austria blueprints have their own); adds to ``issues``.
    """
    for row in _checked_blueprints(blueprints):
        campus_dates = expected.get(row.get("campus") or CAMPUS_MAIN) or {}
        for number in EXAM_NUMBERS:
            exam = row.get(f"exam{number}")
            if exam is None:
                continue
            issue = date_issue(number, exam, campus_dates.get(number),
                               "unlock it, change the dates and lock it again")
            if issue:
                row["issues"].append(issue)


def add_peer_issues(blueprints: list[dict]) -> None:
    """
    Flag a blueprint whose exam time limit or attempts differ from most of the others.

    Every Catechism blueprint gives the exams with the same settings, so an
    odd one out is usually a missed edit. Needs a clear majority among at
    least three blueprints; adds to each row's ``issues``.
    """
    rows = _checked_blueprints(blueprints)
    for number in EXAM_NUMBERS:
        key = f"exam{number}"
        with_exam = [b for b in rows if b.get(key)]
        if len(with_exam) < 3:
            continue

        settings = [(b[key]["time_limit"], b[key]["allowed_attempts"]) for b in with_exam]
        counts = Counter(settings).most_common(2)
        common_settings = counts[0][0] if len(counts) == 1 or counts[0][1] > counts[1][1] else None

        for row, row_settings in zip(with_exam, settings):
            if common_settings is not None and row_settings != common_settings:
                row["issues"].append(
                    f"Exam {number} time limit/attempts differ from most blueprints "
                    f"(this: {row_settings[0]} min, {row_settings[1]} attempt(s); "
                    f"most: {common_settings[0]} min, {common_settings[1]} attempt(s))"
                )


# ---------------------------------------------------------------------------
# Section rules (Scribe steps 19-44)
# ---------------------------------------------------------------------------

def _exam_issues_in_section(
    number: int, copies: list[dict], blueprint_exam: dict | None, expected: dict | None,
) -> list[str]:
    """Missing, duplicated, unpublished, or wrongly dated copies of one exam in a section."""
    if not copies:
        return [f"Exam {number} is missing"]
    issues: list[str] = []
    not_from_blueprint = [c for c in copies if not c["from_blueprint"]]
    if len(copies) > 1:
        extra = (
            f" ({len(not_from_blueprint)} without the blueprint lock: delete "
            f"{'it' if len(not_from_blueprint) == 1 else 'them'})"
            if not_from_blueprint and len(not_from_blueprint) < len(copies) else ""
        )
        issues.append(f"Exam {number} appears {len(copies)} times{extra}")
    elif not_from_blueprint:
        issues.append(f"Exam {number} did not come from the blueprint (no lock icon)")

    kept = next((c for c in copies if c["from_blueprint"]), copies[0])
    if not kept["published"]:
        issues.append(f"Exam {number} is unpublished")
    if not kept["from_blueprint"]:
        fix = "change them in the section"
    elif blueprint_exam is not None and dates_match(blueprint_exam, expected or blueprint_exam):
        fix = "sync the blueprint"  # the blueprint is right; the sync hasn't reached this copy
    else:
        fix = "fix the blueprint, then sync"
    issue = date_issue(number, kept, expected, fix)
    if issue:
        issues.append(issue)
    return issues


def is_catechism_module(module: dict) -> bool:
    """True for a module named exactly "Catechism Assessment" (case and spaces ignored)."""
    return (module.get("name") or "").strip().casefold() == MODULE_NAME.casefold()


def ordered_modules(modules: list[dict]) -> list[dict]:
    """Modules in course order (Canvas positions can have gaps, so sort rather than index)."""
    return sorted(modules, key=lambda m: m.get("position") or 0)


def week_two(modules: list[dict]) -> dict | None:
    """The first "Week 2" / "Module 2" module, or None (Gaming courses use dated modules)."""
    return next((m for m in ordered_modules(modules) if _WEEK_TWO.match(m.get("name") or "")), None)


def placement_move(modules: list[dict], module: dict) -> int | None:
    """
    The position to give ``module`` (one of ``modules``) so it sits right
    after Week 2, or None when it already does or there is no Week 2 module.

    Canvas places a moved module at that rank among the others and renumbers
    them all, so the rank is counted without the module itself.
    """
    two = week_two(modules)
    if two is None or two is module:
        return None
    ordered = ordered_modules(modules)
    index = next(i for i, m in enumerate(ordered) if m is module)
    if index > 0 and ordered[index - 1] is two:
        return None
    others = [m for m in ordered if m is not module]
    return next(i for i, m in enumerate(others) if m is two) + 2


def placement_issue(modules: list[dict], module: dict, after: str) -> str | None:
    """The issue for a Catechism module that isn't right after Week 2 (None if it is, or no Week 2)."""
    if placement_move(modules, module) is None:
        return None
    return (f"The '{MODULE_NAME}' module follows {after or 'nothing'}, not "
            f"{week_two(modules).get('name', 'Week 2').strip()}: move it right after Week 2")


def _module_issues(modules: list[dict]) -> tuple[list[str], str]:
    """Placement and duplicate checks for the Catechism Assessment module; also returns what it follows."""
    ordered = ordered_modules(modules)
    named = [m for m in ordered if is_catechism_module(m)]
    if not named:
        return [f"No '{MODULE_NAME}' module"], ""

    issues: list[str] = []
    empty = [m for m in named if not m.get("items_count")]
    filled = [m for m in named if m.get("items_count")]
    if empty:
        issues.append(f"{_plural(len(empty), f'empty {MODULE_NAME!r} module')}: delete")
    if len(filled) > 1:
        issues.append(f"{len(filled)} '{MODULE_NAME}' modules have content")
    if not filled:
        issues.append(f"The '{MODULE_NAME}' module is empty")
        return issues, ""

    module = filled[0]
    index = ordered.index(module)
    after = (ordered[index - 1].get("name") or "") if index > 0 else "(first module)"
    week_positions = [i for i, m in enumerate(ordered) if _WEEK_MODULE.match(m.get("name") or "")]
    if week_two(ordered) is not None:
        issue = placement_issue(ordered, module, after)
        if issue:
            issues.append(issue)
    elif week_positions and not (week_positions[0] < index <= week_positions[-1]):
        issues.append(
            f"The '{MODULE_NAME}' module is not among the weeks (it follows "
            f"{after or 'nothing'}): move it after the week of Exam 1, usually Week 2"
        )
    return issues, after


def _page_issues(pages: list[dict]) -> list[str]:
    """Duplicate or missing Catechism Assessment Information pages."""
    info = [p for p in pages
            if (p.get("title") or "").strip().casefold().startswith(INFO_PAGE_TITLE.casefold())]
    if not info:
        return [f"No '{INFO_PAGE_TITLE}' page"]
    if len(info) > 1:
        return [f"{len(info)} '{INFO_PAGE_TITLE}' pages: keep one, delete {len(info) - 1}"]
    return []


def _group_issues(groups: list[dict]) -> list[str]:
    """Empty "Assignments" and "CCC Assessments" assignment groups left over from syncs."""
    issues: list[str] = []
    if len(groups) <= 1:
        return issues  # Canvas keeps at least one group; an only group is never "left over"

    def empty_named(name: str) -> list[dict]:
        """Groups with this name that hold no assignments."""
        return [g for g in groups
                if (g.get("name") or "").strip().casefold() == name.casefold()
                and not g.get("assignments")]

    for name in (DEFAULT_GROUP, CCC_GROUP):
        empty = empty_named(name)
        if empty:
            issues.append(f"{_plural(len(empty), f'empty {name!r} assignment group')}: delete")
    return issues


def section_issues(
    *,
    number: str,
    campus: str = CAMPUS_MAIN,
    expected: dict[int, dict] | None = None,
    blueprint: dict | None,
    quizzes: list[dict],
    modules: list[dict],
    pages: list[dict],
    groups: list[dict],
) -> tuple[list[str], dict]:
    """
    Everything the Scribe's per-section steps would fix in this section.

    ``blueprint`` is the review row of the blueprint the section is
    associated with (None if none); ``expected`` the exams' dates for the
    section's campus, by exam number. Returns the issues and a few facts for
    the report: the exams found and what the module follows.
    """
    issues: list[str] = []
    exams = group_exams(quizzes)
    has_content = any(exams.values()) or any(is_catechism_module(m) for m in modules)
    if blueprint is None and not has_content:
        # Nothing of the assessment at all (e.g. the GK dual-enrollment
        # sections): one issue says it, not one per missing piece.
        return ["Not associated with a Catechism Assessment blueprint (no Catechism content)"], {
            "module_after": "", "exam1": None, "exam2": None,
        }
    if blueprint is None:
        issues.append("Not associated with a Catechism Assessment blueprint")
    elif blueprint.get("course_number") and blueprint["course_number"] != number:
        issues.append(
            f"Associated with {blueprint.get('course_code') or blueprint.get('name')}, "
            f"a THE-{blueprint['course_number']} blueprint"
        )
    if blueprint is not None and (blueprint.get("campus") or CAMPUS_MAIN) != campus:
        issues.append(
            f"A {CAMPUS_LABELS[campus]} section associated with "
            f"{blueprint.get('course_code') or blueprint.get('name')}, a "
            f"{CAMPUS_LABELS[blueprint.get('campus') or CAMPUS_MAIN]} blueprint"
        )

    for n in EXAM_NUMBERS:
        bp_exam = (blueprint or {}).get(f"exam{n}")
        issues.extend(_exam_issues_in_section(n, exams[n], bp_exam, (expected or {}).get(n)))

    module_issues, module_after = _module_issues(modules)
    issues.extend(module_issues)
    issues.extend(_page_issues(pages))
    issues.extend(_group_issues(groups))

    facts = {
        "module_after": module_after,
        **{f"exam{n}": next((c for c in exams[n] if c["from_blueprint"]),
                            exams[n][0] if exams[n] else None)
           for n in EXAM_NUMBERS},
    }
    return issues, facts
