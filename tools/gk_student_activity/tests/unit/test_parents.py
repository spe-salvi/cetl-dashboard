"""Unit tests for the parent email file: parsing, matching, attaching to rows, and storage."""

from __future__ import annotations

import io

import pandas as pd
import pytest

from tools.gk_student_activity import parents

HEADER = "First,Last,Email,FUS Email,Partnership Start Term and Year,Mom Email,Dad Email,Legal Guardian Email\n"


def _csv(*lines: str) -> bytes:
    """A Slate-style export with the given data lines."""
    return (HEADER + "\n".join(lines) + "\n").encode("utf-8")


class TestParse:
    def test_matches_by_fus_email_ignoring_case(self):
        """The FUS email is the main key, compared case-insensitively."""
        lookup = parents.parse(_csv("Jane,Doe,jane@gmail.com,JDoe001@student.example.edu,Fall 2026,mom@x.com,dad@x.com,"), "p.csv")
        found = lookup.find("jdoe001@student.example.edu")
        assert found == {"mom_email": "mom@x.com", "dad_email": "dad@x.com", "guardian_email": ""}
        assert lookup.student_count == 1

    def test_falls_back_to_personal_email(self):
        """A student with no FUS email in Slate is still found by their personal email."""
        lookup = parents.parse(_csv("Jane,Doe,jane@gmail.com,,Spring 2025,mom@x.com,,"), "p.csv")
        assert lookup.find("Jane@Gmail.com")["mom_email"] == "mom@x.com"
        assert lookup.find("other@x.com") is None
        assert lookup.find(None) is None

    def test_fus_match_beats_a_siblings_shared_personal_email(self):
        """Siblings sharing a personal email each get their own row via their FUS email."""
        lookup = parents.parse(_csv(
            "Luke,H,family@aol.com,luke001@student.example.edu,Fall 2025,mom@x.com,,",
            "Matt,H,family@aol.com,matt001@student.example.edu,Fall 2025,,dad@x.com,",
        ), "p.csv")
        assert lookup.find("matt001@student.example.edu")["dad_email"] == "dad@x.com"
        assert lookup.find("luke001@student.example.edu")["mom_email"] == "mom@x.com"

    def test_rows_for_one_student_merge_distinct_emails(self):
        """Several applications for one student give every distinct email once, joined with '; '."""
        lookup = parents.parse(_csv(
            "Jane,Doe,jane@gmail.com,jdoe001@student.example.edu,Fall 2025,mom@x.com,,",
            "Jane,Doe,jane@gmail.com,jdoe001@student.example.edu,Fall 2026,MOM@x.com,,new@x.com",
            "Jane,Doe,jane@gmail.com,jdoe001@student.example.edu,Fall 2026,mom2@x.com,,",
        ), "p.csv")
        found = lookup.find("jdoe001@student.example.edu")
        assert found["mom_email"] == "mom@x.com; mom2@x.com"
        assert found["guardian_email"] == "new@x.com"
        assert lookup.student_count == 1

    def test_drops_cells_without_an_at_sign(self):
        """A bare word like a surname isn't an email; a typo'd address is kept as-is."""
        lookup = parents.parse(_csv("E,H,e@x.com,eh001@student.example.edu,Fall 2026,mom@x.con,heckman,"), "p.csv")
        found = lookup.find("eh001@student.example.edu")
        assert (found["mom_email"], found["dad_email"]) == ("mom@x.con", "")

    def test_reads_xlsx(self):
        """The same columns work from an Excel file, with headers in any case."""
        buf = io.BytesIO()
        pd.DataFrame([{"fus email": "a001@student.example.edu", "MOM EMAIL": "mom@x.com"}]).to_excel(buf, index=False)
        lookup = parents.parse(buf.getvalue(), "parents.xlsx")
        assert lookup.find("a001@student.example.edu")["mom_email"] == "mom@x.com"

    def test_rejects_wrong_type_bad_file_and_missing_columns(self):
        """Anything other than a readable .xlsx/.csv with the expected columns is refused."""
        with pytest.raises(parents.ParentFileError, match=".xlsx or .csv"):
            parents.parse(b"x", "parents.pdf")
        with pytest.raises(parents.ParentFileError, match="read"):
            parents.parse(b"not a workbook", "parents.xlsx")
        with pytest.raises(parents.ParentFileError, match="student email column"):
            parents.parse(b"Name,Phone\nA,1\n", "parents.csv")


class TestAttach:
    def test_adds_columns_and_counts_students_once(self):
        """Matched rows get the emails; a student in two courses counts once."""
        lookup = parents.parse(_csv("Jane,Doe,,jdoe001@student.example.edu,Fall 2026,mom@x.com,,"), "p.csv")
        rows = [
            {"sortable_name": "Doe, Jane", "sis_user_id": "1", "email": "jdoe001@student.example.edu"},
            {"sortable_name": "Doe, Jane", "sis_user_id": "1", "email": "jdoe001@student.example.edu"},
            {"sortable_name": "Roe, Rick", "sis_user_id": "2", "email": "rroe001@student.example.edu"},
        ]
        assert parents.attach(rows, lookup) == (1, 1)
        assert rows[0]["mom_email"] == "mom@x.com"
        assert (rows[2]["mom_email"], rows[2]["dad_email"], rows[2]["guardian_email"]) == ("", "", "")

    def test_no_file_leaves_columns_empty(self):
        """Without a stored file every row still has the (empty) parent columns."""
        rows = [{"sortable_name": "Doe, Jane", "sis_user_id": "1", "email": "j@x.com"}]
        assert parents.attach(rows, None) == (0, 1)
        assert rows[0]["dad_email"] == ""


class TestStorage:
    def test_save_info_load_delete(self):
        """A saved file can be described and loaded, replaced, then removed."""
        assert parents.info() is None and parents.load() is None
        stored = parents.save(_csv("Jane,Doe,,jdoe001@student.example.edu,Fall 2026,mom@x.com,,"), "Slate Export.csv")
        assert (stored.filename, stored.student_count) == ("Slate Export.csv", 1)
        assert parents.load().find("jdoe001@student.example.edu")["mom_email"] == "mom@x.com"

        buf = io.BytesIO()
        pd.DataFrame([{"FUS Email": "b001@student.example.edu", "Dad Email": "d@x.com"}]).to_excel(buf, index=False)
        parents.save(buf.getvalue(), "new.xlsx")
        assert parents.info().filename == "new.xlsx"
        assert parents.load().find("jdoe001@student.example.edu") is None

        assert parents.delete() is True
        assert parents.info() is None
        assert parents.delete() is False

    def test_bad_upload_keeps_the_previous_file(self):
        """A rejected upload doesn't replace or remove what's stored."""
        parents.save(_csv("Jane,Doe,,jdoe001@student.example.edu,Fall 2026,mom@x.com,,"), "good.csv")
        with pytest.raises(parents.ParentFileError):
            parents.save(b"Name\nA\n", "bad.csv")
        assert parents.info().filename == "good.csv"
