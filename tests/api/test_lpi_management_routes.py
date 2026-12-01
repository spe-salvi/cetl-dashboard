"""Tests for the lpi_management router — endpoint contract, not pipeline business logic (covered in tools/lpi_management/tests)."""

from __future__ import annotations

import csv
import io
import json
import zipfile
from unittest.mock import AsyncMock, patch

import openpyxl
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from api.dependencies import get_canvas
from api.main import app
from elearning_shared.exceptions import CanvasApiError
from tools.lpi_management import storage
from tools.lpi_management.core.request_assembly import REQUEST_LIST_COLUMNS

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FETCH_NAMES = "tools.lpi_management.pipeline.fetch_instructor_names"

SECTION_MASTER_COLUMNS = [
    "YR_CDE", "TRM_CDE", "SUBTERM_CDE", "SIS_ID", "Abbreviation", "Number",
    "Section", "LEAD_INSTRUCTR_ID", "FIRST_BEGIN_DTE", "LAST_END_DTE",
]
ONLINE_BIO_ROW = [2026, 10, None, "202610-BIO-122-OL-A", "BIO", 122, "OL A", 111, "2026-08-24", "2026-12-11"]
ON_GROUND_PSY_ROW = [2026, 10, None, "202610-PSY-307-A", "PSY", 307, "A", 111, "2026-08-24", "2026-12-11"]


@pytest.fixture(autouse=True)
def isolated_storage(tmp_path, monkeypatch):
    """Point stored-file storage at tmp_path so tests never read or write the real data/ folder."""
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path / "lpi_management")


@pytest.fixture
def client():
    """A TestClient with Canvas replaced by a dummy (tests patch the name lookup itself)."""
    app.dependency_overrides[get_canvas] = lambda: object()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _section_master_bytes(rows=None, extra_columns=None):
    """Build a Section Master workbook; defaults to a single online BIO 122 section."""
    columns = SECTION_MASTER_COLUMNS + list(extra_columns or [])
    rows = rows if rows is not None else [ONLINE_BIO_ROW]
    buf = io.BytesIO()
    pd.DataFrame(rows, columns=columns).to_excel(buf, index=False, sheet_name="Sheet1")
    return buf.getvalue()


def _nat_sci_core_bytes():
    """Build a Nat Sci Core workbook listing BIO 122."""
    buf = io.BytesIO()
    pd.DataFrame([{"crs_comp1": "BIO", "crs_comp2": "122"}]).to_excel(buf, index=False)
    return buf.getvalue()


def _history_csv(form: str, instructor: int = 111) -> bytes:
    """One term's history CSV giving PSY 307 section A the given Form."""
    return (
        "Term,Year,InstructorID,CourseAbbrev,CourseNumber,Section,Form\n"
        f"Fall On-Ground,2025,{instructor},PSY,307,A,{form}\n"
    ).encode()


def _fake_names():
    """Canvas lookup result for instructor 111."""
    return pd.DataFrame([{"sis_id": "111", "name": "Dana Sample", "last_name": "Sample", "first_name": "Dana"}])


def _run(client, files=None):
    """POST /run with Canvas name lookups stubbed out."""
    with patch(FETCH_NAMES, new=AsyncMock(return_value=_fake_names())):
        return client.post("/api/lpi_management/run", files=files or {})


def _read_csv(zf: zipfile.ZipFile, name: str) -> list[dict]:
    """Parse one CSV from the result zip into a list of row dicts."""
    return list(csv.DictReader(io.StringIO(zf.read(name).decode())))


class TestStoredFiles:
    """The /files endpoints that save inputs between runs."""

    def test_list_is_empty_when_nothing_stored(self, client):
        """With nothing saved, both single files are null and history is an empty list."""
        response = client.get("/api/lpi_management/files")
        assert response.status_code == 200
        assert response.json() == {"nat_sci_core": None, "section_master": None, "history": []}

    def test_upload_nat_sci_core_saves_and_lists_it(self, client):
        """A valid Nat Sci Core upload is stored and then appears in the listing."""
        data = _nat_sci_core_bytes()
        response = client.post("/api/lpi_management/files/nat_sci_core", files={"file": ("nsc.xlsx", data, XLSX)})
        assert response.status_code == 200
        body = response.json()
        assert body["name"] == storage.NAT_SCI_CORE_FILENAME
        assert body["size_bytes"] == len(data)
        listed = client.get("/api/lpi_management/files").json()
        assert listed["nat_sci_core"]["size_bytes"] == len(data)

    def test_garbage_nat_sci_core_upload_is_rejected_and_not_saved(self, client):
        """An unreadable Nat Sci Core file gets a 422 and nothing is written."""
        response = client.post(
            "/api/lpi_management/files/nat_sci_core", files={"file": ("nsc.xlsx", b"nope", XLSX)}
        )
        assert response.status_code == 422
        assert "Nat Sci Core" in response.json()["detail"]
        assert storage.get_nat_sci_core_path() is None

    def test_upload_section_master_saves_it(self, client):
        """A valid Section Master upload is stored under its fixed filename."""
        response = client.post(
            "/api/lpi_management/files/section_master",
            files={"file": ("sm.xlsx", _section_master_bytes(), XLSX)},
        )
        assert response.status_code == 200
        assert response.json()["name"] == storage.SECTION_MASTER_FILENAME
        assert storage.get_section_master_path() is not None

    def test_garbage_section_master_upload_is_rejected_and_not_saved(self, client):
        """An unreadable Section Master gets a 422 and nothing is written."""
        response = client.post(
            "/api/lpi_management/files/section_master", files={"file": ("sm.xlsx", b"nope", XLSX)}
        )
        assert response.status_code == 422
        assert storage.get_section_master_path() is None

    def test_delete_single_files(self, client):
        """DELETE removes a stored Section Master / Nat Sci Core and reports success."""
        storage.save_section_master(_section_master_bytes())
        storage.save_nat_sci_core(_nat_sci_core_bytes())
        assert client.delete("/api/lpi_management/files/section_master").json() == {"deleted": True}
        assert client.delete("/api/lpi_management/files/nat_sci_core").json() == {"deleted": True}
        assert storage.get_section_master_path() is None
        assert storage.get_nat_sci_core_path() is None

    def test_upload_history_files_saves_each_by_name(self, client):
        """Several history CSVs in one upload are each saved under their own filename."""
        response = client.post(
            "/api/lpi_management/files/history",
            files=[
                ("files", ("evaluation_list_Fa25.csv", _history_csv("F1"), "text/csv")),
                ("files", ("evaluation_list_Sp26.csv", _history_csv("F2"), "text/csv")),
            ],
        )
        assert response.status_code == 200
        assert [f["name"] for f in response.json()] == ["evaluation_list_Fa25.csv", "evaluation_list_Sp26.csv"]
        assert [f.name for f in storage.list_history_files()] == ["evaluation_list_Fa25.csv", "evaluation_list_Sp26.csv"]

    def test_bad_history_csv_rejects_the_whole_upload(self, client):
        """One unparseable history CSV gets a 422 and none of the batch is saved."""
        response = client.post(
            "/api/lpi_management/files/history",
            files=[
                ("files", ("evaluation_list_Fa25.csv", _history_csv("F1"), "text/csv")),
                ("files", ("broken.csv", b"just,some,columns\n1,2,3\n", "text/csv")),
            ],
        )
        assert response.status_code == 422
        assert "broken.csv" in response.json()["detail"]
        assert storage.list_history_files() == []

    def test_delete_history_file(self, client):
        """Deleting a stored history CSV removes it."""
        storage.save_history_file("evaluation_list_Fa25.csv", _history_csv("F1"))
        response = client.delete("/api/lpi_management/files/history/evaluation_list_Fa25.csv")
        assert response.status_code == 200
        assert storage.list_history_files() == []

    def test_delete_unknown_history_file_is_404(self, client):
        """Deleting a history file that isn't stored returns 404."""
        response = client.delete("/api/lpi_management/files/history/nope.csv")
        assert response.status_code == 404


class TestRunValidation:
    """POST /run's input checks, which happen before any Canvas call."""

    def test_missing_section_master_is_rejected(self, client):
        """No uploaded and no stored Section Master gives a 422 naming the missing file."""
        response = client.post(
            "/api/lpi_management/run",
            files={"nat_sci_core": ("nsc.xlsx", _nat_sci_core_bytes(), XLSX)},
        )
        assert response.status_code == 422
        assert "Section Master" in response.json()["detail"]

    def test_missing_nat_sci_core_is_rejected(self, client):
        """No uploaded and no stored Nat Sci Core gives a 422 naming the missing file."""
        response = client.post(
            "/api/lpi_management/run",
            files={"section_master": ("sm.xlsx", _section_master_bytes(), XLSX)},
        )
        assert response.status_code == 422
        assert "Nat Sci Core" in response.json()["detail"]

    def test_garbage_section_master_file_returns_422(self, client):
        """An unreadable Section Master upload is a 422, not a 500."""
        response = client.post(
            "/api/lpi_management/run",
            files={
                "section_master": ("sm.xlsx", b"not an excel file", XLSX),
                "nat_sci_core": ("nsc.xlsx", _nat_sci_core_bytes(), XLSX),
            },
        )
        assert response.status_code == 422

    def test_garbage_nat_sci_core_file_returns_422(self, client):
        """An unreadable Nat Sci Core upload is a 422, not a 500."""
        response = client.post(
            "/api/lpi_management/run",
            files={
                "section_master": ("sm.xlsx", _section_master_bytes(), XLSX),
                "nat_sci_core": ("nsc.xlsx", b"not an excel file", XLSX),
            },
        )
        assert response.status_code == 422
        assert "Nat Sci Core" in response.json()["detail"]

    def test_bad_history_csv_attached_to_run_returns_422(self, client):
        """A malformed history CSV attached to one run is a 422 naming it, before any Canvas call."""
        response = _run(client, files=[
            ("section_master", ("sm.xlsx", _section_master_bytes(), XLSX)),
            ("nat_sci_core", ("nsc.xlsx", _nat_sci_core_bytes(), XLSX)),
            ("history_files", ("broken.csv", b"just,some,columns\n1,2,3\n", "text/csv")),
        ])
        assert response.status_code == 422
        assert "broken.csv" in response.json()["detail"]

    def test_section_master_on_a_renamed_sheet_is_read(self, client):
        """Without a Sheet1, the first sheet is used instead of failing."""
        buf = io.BytesIO()
        pd.DataFrame([ONLINE_BIO_ROW], columns=SECTION_MASTER_COLUMNS).to_excel(
            buf, index=False, sheet_name="Section Master Export",
        )
        response = _run(client, files={
            "section_master": ("sm.xlsx", buf.getvalue(), XLSX),
            "nat_sci_core": ("nsc.xlsx", _nat_sci_core_bytes(), XLSX),
        })
        assert response.status_code == 200
        assert json.loads(response.headers["X-Lpi-Summary"])["request_list_rows"] == 1

    def test_workbook_without_sis_id_column_says_so(self, client):
        """The wrong workbook gets a 422 that says it doesn't look like the Section Master."""
        buf = io.BytesIO()
        pd.DataFrame([{"crs_comp1": "BIO"}]).to_excel(buf, index=False)
        response = client.post(
            "/api/lpi_management/run",
            files={
                "section_master": ("sm.xlsx", buf.getvalue(), XLSX),
                "nat_sci_core": ("nsc.xlsx", _nat_sci_core_bytes(), XLSX),
            },
        )
        assert response.status_code == 422
        assert "SIS_ID" in response.json()["detail"]


class TestRunSuccess:
    """A successful POST /run and the zip it returns."""

    def test_returns_zip_with_split_csvs_and_no_history_files(self, client):
        """No history files is fine: the online section still gets its Form from the Nat Sci Core rule."""
        response = _run(
            client,
            {
                "section_master": ("sm.xlsx", _section_master_bytes(), XLSX),
                "nat_sci_core": ("nsc.xlsx", _nat_sci_core_bytes(), XLSX),
            },
        )

        assert response.status_code == 200
        assert response.headers["content-type"] == "application/zip"

        summary = json.loads(response.headers["x-lpi-summary"])
        assert summary["request_list_rows"] == 1
        assert summary["online_rows"] == 1
        assert summary["multi_instructor_sections"] == 0

        zf = zipfile.ZipFile(io.BytesIO(response.content))
        names = zf.namelist()
        assert "request_list_online.csv" in names
        assert "request_list_gaming.csv" in names
        assert "request_list_on_ground.csv" in names
        assert "multi_instructor_review.xlsx" not in names

        online_csv = zf.read("request_list_online.csv").decode()
        assert "L15" in online_csv
        assert "Sample" in online_csv

    def test_download_headers(self, client):
        """The zip is offered as a named attachment and the summary header is exposed to the browser."""
        response = _run(
            client,
            {
                "section_master": ("sm.xlsx", _section_master_bytes(), XLSX),
                "nat_sci_core": ("nsc.xlsx", _nat_sci_core_bytes(), XLSX),
            },
        )
        assert response.headers["content-disposition"] == 'attachment; filename="lpi_management_request_lists.zip"'
        assert "X-Lpi-Summary" in response.headers["access-control-expose-headers"]

    def test_csv_has_request_list_columns_and_mm_dd_yy_dates(self, client):
        """Each CSV has the IASystems column layout, with dates as MM/DD/YY text."""
        response = _run(
            client,
            {
                "section_master": ("sm.xlsx", _section_master_bytes(), XLSX),
                "nat_sci_core": ("nsc.xlsx", _nat_sci_core_bytes(), XLSX),
            },
        )
        zf = zipfile.ZipFile(io.BytesIO(response.content))
        header = zf.read("request_list_gaming.csv").decode().splitlines()[0]
        assert header.split(",") == REQUEST_LIST_COLUMNS

        (row,) = _read_csv(zf, "request_list_online.csv")
        assert row["CourseID"] == "202610-BIO-122-OL-A"
        assert row["CourseType"] == "2"
        assert row["CloseDate"] == "12/09/26"
        assert row["OpenDate"] == "11/27/26"
        assert row["ReportsAvailable"] == "12/21/26"

    def test_falls_back_to_stored_files_when_none_uploaded(self, client):
        """With no uploads, the run uses the stored Section Master and Nat Sci Core."""
        storage.save_section_master(_section_master_bytes())
        storage.save_nat_sci_core(_nat_sci_core_bytes())

        response = _run(client)

        assert response.status_code == 200
        assert json.loads(response.headers["x-lpi-summary"])["online_rows"] == 1

    def test_upload_overrides_stored_section_master_without_replacing_it(self, client):
        """An uploaded Section Master is used for this run only; the stored one is untouched."""
        storage.save_section_master(_section_master_bytes())
        stored_before = storage.get_section_master_path().read_bytes()
        storage.save_nat_sci_core(_nat_sci_core_bytes())

        response = _run(
            client, {"section_master": ("sm.xlsx", _section_master_bytes([ON_GROUND_PSY_ROW]), XLSX)}
        )

        summary = json.loads(response.headers["x-lpi-summary"])
        assert summary["on_ground_rows"] == 1
        assert summary["online_rows"] == 0
        assert storage.get_section_master_path().read_bytes() == stored_before

    def test_stored_history_is_used_for_on_ground_forms(self, client):
        """A stored history CSV supplies the Form for an on-ground section."""
        storage.save_history_file("evaluation_list_Fa25.csv", _history_csv("STORED_FORM"))

        response = _run(
            client,
            {
                "section_master": ("sm.xlsx", _section_master_bytes([ON_GROUND_PSY_ROW]), XLSX),
                "nat_sci_core": ("nsc.xlsx", _nat_sci_core_bytes(), XLSX),
            },
        )

        (row,) = _read_csv(zipfile.ZipFile(io.BytesIO(response.content)), "request_list_on_ground.csv")
        assert row["Form"] == "STORED_FORM"

    def test_uploaded_history_wins_over_stored_file_with_same_name(self, client):
        """An uploaded history CSV with a stored file's name replaces it for this run only."""
        storage.save_history_file("evaluation_list_Fa25.csv", _history_csv("STORED_FORM"))

        response = _run(
            client,
            [
                ("section_master", ("sm.xlsx", _section_master_bytes([ON_GROUND_PSY_ROW]), XLSX)),
                ("nat_sci_core", ("nsc.xlsx", _nat_sci_core_bytes(), XLSX)),
                ("history_files", ("evaluation_list_Fa25.csv", _history_csv("UPLOADED_FORM"), "text/csv")),
            ],
        )

        (row,) = _read_csv(zipfile.ZipFile(io.BytesIO(response.content)), "request_list_on_ground.csv")
        assert row["Form"] == "UPLOADED_FORM"
        assert storage.get_history_paths()[0].read_bytes() == _history_csv("STORED_FORM")

    def test_no_history_means_on_ground_section_gets_x(self, client):
        """Without any history, an on-ground section falls through to Form "X"."""
        response = _run(
            client,
            {
                "section_master": ("sm.xlsx", _section_master_bytes([ON_GROUND_PSY_ROW]), XLSX),
                "nat_sci_core": ("nsc.xlsx", _nat_sci_core_bytes(), XLSX),
            },
        )
        (row,) = _read_csv(zipfile.ZipFile(io.BytesIO(response.content)), "request_list_on_ground.csv")
        assert row["Form"] == "X"

    def test_multi_instructor_sections_produce_a_review_workbook(self, client):
        """A co-taught section is left out of the CSVs and listed in multi_instructor_review.xlsx."""
        extra = ["INSTRCTR_ID_NUM", "LAST_NAME", "FIRST_NAME", "LOAD_PERCENTAGE", "LEAD_INSTRCTR_FLG"]
        rows = [
            ON_GROUND_PSY_ROW + [111, "Sample", "Dana", 100, "Y"],
            [2026, 10, None, "202610-BIO-404-C", "BIO", 404, "C", 61288, "2026-08-24", "2026-12-11",
             61288, "Kuebler", "Daniel", 60, "Y"],
            [2026, 10, None, "202610-BIO-404-C", "BIO", 404, "C", 61288, "2026-08-24", "2026-12-11",
             46354, "Perozich", "John", 40, "N"],
        ]

        response = _run(
            client,
            {
                "section_master": ("sm.xlsx", _section_master_bytes(rows, extra), XLSX),
                "nat_sci_core": ("nsc.xlsx", _nat_sci_core_bytes(), XLSX),
            },
        )

        summary = json.loads(response.headers["x-lpi-summary"])
        assert summary["request_list_rows"] == 1
        assert summary["multi_instructor_sections"] == 1
        assert summary["multi_instructor_rows"] == 2

        zf = zipfile.ZipFile(io.BytesIO(response.content))
        assert "202610-BIO-404-C" not in zf.read("request_list_on_ground.csv").decode()

        wb = openpyxl.load_workbook(io.BytesIO(zf.read("multi_instructor_review.xlsx")))
        assert wb.sheetnames == ["Needs Review"]
        sheet_rows = list(wb["Needs Review"].iter_rows(values_only=True))
        assert sheet_rows[0][:5] == ("SIS_ID", "Abbreviation", "Number", "Section", "INSTRCTR_ID_NUM")
        assert [r[5] for r in sheet_rows[1:]] == ["Kuebler", "Perozich"]

    def test_section_master_with_no_rows_returns_empty_csvs(self, client):
        """An empty Section Master still returns a zip of three header-only CSVs."""
        response = _run(
            client,
            {
                "section_master": ("sm.xlsx", _section_master_bytes([]), XLSX),
                "nat_sci_core": ("nsc.xlsx", _nat_sci_core_bytes(), XLSX),
            },
        )
        assert response.status_code == 200
        summary = json.loads(response.headers["x-lpi-summary"])
        assert summary["request_list_rows"] == 0
        zf = zipfile.ZipFile(io.BytesIO(response.content))
        assert _read_csv(zf, "request_list_online.csv") == []


class TestRunFailures:
    """POST /run errors raised after the inputs have been accepted."""

    def test_canvas_error_returns_502(self, client):
        """A Canvas API failure during the name lookup becomes a 502."""
        with patch(
            FETCH_NAMES,
            new=AsyncMock(side_effect=CanvasApiError("boom", status_code=500, is_transient=True)),
        ):
            response = client.post(
                "/api/lpi_management/run",
                files={
                    "section_master": ("sm.xlsx", _section_master_bytes(), XLSX),
                    "nat_sci_core": ("nsc.xlsx", _nat_sci_core_bytes(), XLSX),
                },
            )
        assert response.status_code == 502
        assert "Canvas API error" in response.json()["detail"]

    def test_unexpected_pipeline_error_returns_500_with_detail(self, client):
        """Any other pipeline exception becomes a 500 whose detail says what went wrong."""
        with patch(FETCH_NAMES, new=AsyncMock(side_effect=RuntimeError("kaboom"))):
            response = client.post(
                "/api/lpi_management/run",
                files={
                    "section_master": ("sm.xlsx", _section_master_bytes(), XLSX),
                    "nat_sci_core": ("nsc.xlsx", _nat_sci_core_bytes(), XLSX),
                },
            )
        assert response.status_code == 500
        assert "kaboom" in response.json()["detail"]
