"""
Ported near-verbatim from the reference's tests/test_service.py, plus new
tests for filter_by_code's bugfix (raising ValueError instead of silently
ignoring `required`) and the new segment_rows() adapter.
"""

import pytest

from tools.readygo_feed.service import (
    Course,
    READYGO_COLUMNS,
    Segment,
    build_segments,
    filter_by_code,
    segment_rows,
    split_by_level,
    split_by_people,
)


def _course(code: str, sis_id: str = "") -> Course:
    """Build a Course whose SIS id defaults to its code."""
    return Course(course_id=1, course_code=code, sis_course_id=sis_id or code)


def _sample_courses():
    """One course for each segment rule, plus a UNV-800 course that ol_long excludes."""
    return [
        _course("THE-501-OL-1A"),   # grad OL-1
        _course("BUS-601-OL-2B"),   # grad OL-2
        _course("PHI-201-OL-1C"),   # undergrad OL-1
        _course("HIS-301-OL-2D"),   # undergrad OL-2
        _course("THE-700-OL-3E"),   # grad long
        _course("ENG-101-OL-3F"),   # undergrad long
        _course("UNV-800-OL-1G"),   # excluded from ol_long
    ]


# ── Course.from_api / level ───────────────────────────────────────────────

def test_from_api_reads_fields():
    """from_api copies id, course code and SIS id from the Canvas payload."""
    c = Course.from_api({"id": 7, "course_code": "THE-501-OL-1A", "sis_course_id": "SIS1"})
    assert (c.course_id, c.course_code, c.sis_course_id) == (7, "THE-501-OL-1A", "SIS1")


def test_from_api_null_course_code_becomes_empty_string():
    """A null course_code from Canvas becomes "" so string filtering still works."""
    c = Course.from_api({"id": 7, "course_code": None})
    assert c.course_code == ""
    assert c.sis_course_id is None


def test_level_boundary_500_is_grad():
    """Course number 500 is the first graduate number."""
    assert _course("THE-500-OL-1A").level == "grad"


def test_level_boundary_499_is_undergrad():
    """Course number 499 is still undergraduate."""
    assert _course("THE-499-OL-1A").level == "undergrad"


def test_level_falls_back_to_third_segment():
    """If the second segment isn't a number, the third is tried."""
    assert _course("THE-X-601-OL-1").level == "grad"


def test_level_ignores_number_beyond_third_segment():
    """Only segments two and three are checked for the course number."""
    assert _course("THE-X-Y-601").level is None


def test_level_none_for_empty_code():
    """An empty course code has no level."""
    assert _course("").level is None


def test_level_with_unicode_department():
    """Non-ASCII department prefixes don't affect level detection."""
    assert _course("ÉTU-210-OL-1A").level == "undergrad"


def test_from_api_reads_people_counts():
    """from_api counts the teachers list and reads total_students."""
    c = Course.from_api({
        "id": 7, "course_code": "X", "teachers": [{"id": 1}, {"id": 2}], "total_students": 12,
    })
    assert (c.teacher_count, c.student_count) == (2, 12)


def test_from_api_null_people_fields_are_zero():
    """Null or missing teachers/total_students become zero."""
    c = Course.from_api({"id": 7, "course_code": "X", "teachers": None, "total_students": None})
    assert (c.teacher_count, c.student_count) == (0, 0)
    assert not c.has_people


# ── split_by_people ────────────────────────────────────────────────────────

def test_split_by_people():
    """Teacher-only and student-only courses are kept; courses with no one are not."""
    teacher_only = Course(1, "A", "A", teacher_count=1, student_count=0)
    students_only = Course(2, "B", "B", teacher_count=0, student_count=3)
    nobody = Course(3, "C", "C", teacher_count=0, student_count=0)
    populated, empty = split_by_people([teacher_only, students_only, nobody])
    assert populated == [teacher_only, students_only]
    assert empty == [nobody]


# ── split_by_level ─────────────────────────────────────────────────────────

def test_split_identifies_grad():
    """A 500-level code lands in the grad list."""
    grad, _ = split_by_level([_course("THE-501-OL-1A")])
    assert len(grad) == 1


def test_split_identifies_undergrad():
    """A 200-level code lands in the undergrad list."""
    _, undergrad = split_by_level([_course("BUS-201-OL-1A")])
    assert len(undergrad) == 1


def test_split_skips_unrecognised_codes():
    """A code with no course number goes in neither list."""
    grad, undergrad = split_by_level([_course("NOLEVEL")])
    assert len(grad) == 0 and len(undergrad) == 0


# ── filter_by_code ─────────────────────────────────────────────────────────

def test_filter_required():
    """required keeps only codes containing one of the strings."""
    courses = [_course("THE-501-OL-1A"), _course("BUS-601-OL-2B")]
    assert len(filter_by_code(courses, required=["-OL-1"])) == 1


def test_filter_blocked():
    """blocked drops codes containing any of the strings."""
    courses = [_course("THE-501-OL-1A"), _course("BUS-601-OL-2B"), _course("THE-700-OL-3E")]
    result = filter_by_code(courses, blocked=["-OL-1", "-OL-2"])
    assert len(result) == 1 and result[0].course_code == "THE-700-OL-3E"


def test_filter_blocked_unv800():
    """UNV-800 is dropped by the ol_long block list."""
    courses = [_course("UNV-800-OL-1"), _course("THE-501-OL-3A")]
    result = filter_by_code(courses, blocked=["-OL-1", "-OL-2", "UNV-800"])
    assert len(result) == 1 and result[0].course_code == "THE-501-OL-3A"


def test_filter_raises_if_neither_passed():
    """Calling with neither list is a programming error."""
    with pytest.raises(ValueError):
        filter_by_code([_course("THE-501-OL-1A")])


def test_filter_raises_if_both_passed():
    """
    Reference bugfix: the original if/elif silently ignored `required` when
    both were passed. This carried-forward fix raises instead.
    """
    with pytest.raises(ValueError):
        filter_by_code([_course("THE-501-OL-1A")], blocked=["x"], required=["y"])


def test_filter_is_case_sensitive():
    """Matching is a plain case-sensitive substring test."""
    assert filter_by_code([_course("the-501-ol-1a")], required=["-OL-1"]) == []


def test_filter_empty_input_returns_empty():
    """No courses in, no courses out."""
    assert filter_by_code([], required=["-OL-1"]) == []


# ── fa-sp segments ─────────────────────────────────────────────────────────

def test_fasp_produces_three_segments():
    """fa-sp yields grad_ol_one, grad_ol_two and ol_long in that order."""
    segments = build_segments(_sample_courses(), semester_type="fa-sp")
    labels = [s.label for s in segments]
    assert labels == ["grad_ol_one", "grad_ol_two", "ol_long"]


def test_fasp_ol_long_includes_both_levels():
    """fa-sp ol_long combines grad and undergrad long-semester courses."""
    segments = build_segments(_sample_courses(), semester_type="fa-sp")
    ol_long = next(s for s in segments if s.label == "ol_long")
    codes = [c.course_code for c in ol_long.courses]
    assert "THE-700-OL-3E" in codes    # grad long
    assert "ENG-101-OL-3F" in codes    # undergrad long — included in fa-sp combined long


def test_fasp_ol_long_excludes_ol1_ol2_unv800():
    """ol_long leaves out 8-week (-OL-1/-OL-2) and UNV-800 courses."""
    segments = build_segments(_sample_courses(), semester_type="fa-sp")
    ol_long = next(s for s in segments if s.label == "ol_long")
    codes = [c.course_code for c in ol_long.courses]
    assert "THE-501-OL-1A" not in codes
    assert "BUS-601-OL-2B" not in codes
    assert "UNV-800-OL-1G" not in codes


def test_fasp_no_undergrad_segments():
    """fa-sp has no separate undergrad 8-week segments."""
    segments = build_segments(_sample_courses(), semester_type="fa-sp")
    labels = [s.label for s in segments]
    assert "undergrad_ol_one" not in labels
    assert "undergrad_ol_two" not in labels


def test_ol_long_keeps_courses_with_unknown_level():
    """ol_long filters only by code, so a course with no detectable level still appears."""
    segments = build_segments([_course("SPECIAL-OL-3")], semester_type="fa-sp")
    ol_long = next(s for s in segments if s.label == "ol_long")
    assert [c.course_code for c in ol_long.courses] == ["SPECIAL-OL-3"]


def test_empty_course_list_gives_empty_segments():
    """With no courses every segment is still produced, just empty."""
    segments = build_segments([], semester_type="summer")
    assert len(segments) == 5
    assert all(s.courses == [] for s in segments)


# ── summer segments ────────────────────────────────────────────────────────

def test_summer_produces_five_segments():
    """summer yields all four 8-week segments plus ol_long."""
    segments = build_segments(_sample_courses(), semester_type="summer")
    labels = [s.label for s in segments]
    assert labels == [
        "grad_ol_one", "grad_ol_two",
        "undergrad_ol_one", "undergrad_ol_two",
        "ol_long",
    ]


def test_summer_undergrad_ol_one():
    """summer undergrad_ol_one holds only the undergrad -OL-1 course."""
    segments = build_segments(_sample_courses(), semester_type="summer")
    ug_ol_one = next(s for s in segments if s.label == "undergrad_ol_one")
    assert len(ug_ol_one.courses) == 1
    assert ug_ol_one.courses[0].course_code == "PHI-201-OL-1C"


def test_summer_grad_ol_one_includes_unv800():
    """UNV-800 is only excluded from ol_long; as a grad -OL-1 course it stays in grad_ol_one."""
    segments = build_segments(_sample_courses(), semester_type="summer")
    grad_ol_one = next(s for s in segments if s.label == "grad_ol_one")
    assert "UNV-800-OL-1G" in [c.course_code for c in grad_ol_one.courses]


def test_summer_ol_long_same_filter():
    """ol_long uses the same blocked filter regardless of semester type."""
    fa_segs = build_segments(_sample_courses(), semester_type="fa-sp")
    su_segs = build_segments(_sample_courses(), semester_type="summer")
    fa_long = {c.course_code for c in next(s for s in fa_segs if s.label == "ol_long").courses}
    su_long = {c.course_code for c in next(s for s in su_segs if s.label == "ol_long").courses}
    assert fa_long == su_long


# ── segment_rows ───────────────────────────────────────────────────────────

def test_segment_rows_populates_only_sis_course_id():
    """Rows carry every ReadyGo column, with only sisCourseIds filled in."""
    segments = build_segments(_sample_courses(), semester_type="fa-sp")
    grad_ol_one = next(s for s in segments if s.label == "grad_ol_one")
    rows = segment_rows(grad_ol_one)
    row = next(r for r in rows if r["sisCourseIds"] == "THE-501-OL-1A")
    assert set(row.keys()) == set(READYGO_COLUMNS)
    for col in READYGO_COLUMNS:
        if col != "sisCourseIds":
            assert row[col] == ""


def test_segment_rows_empty_segment():
    """An empty segment produces no rows."""
    assert segment_rows(Segment("empty", [])) == []


def test_segment_rows_missing_sis_id_becomes_empty_string():
    """A course without an SIS id gets an empty sisCourseIds cell."""
    course = Course(course_id=1, course_code="THE-501-OL-1A", sis_course_id=None)
    rows = segment_rows(Segment("s", [course]))
    assert rows[0]["sisCourseIds"] == ""


def test_segment_rows_preserve_course_order():
    """Rows come out in the same order as the segment's courses."""
    seg = Segment("s", [_course("B-501", "SIS-B"), _course("A-501", "SIS-A")])
    assert [r["sisCourseIds"] for r in segment_rows(seg)] == ["SIS-B", "SIS-A"]
