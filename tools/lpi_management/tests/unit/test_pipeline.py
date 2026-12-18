"""
Ported from the reference's tests/test_pipeline.py -- an INTEGRATION
test that runs pipeline.run_pipeline() end to end against fake input
files, with only Canvas swapped out for a fake httpx.MockTransport
(see tests/unit/clients/test_canvas_ops.py for the same technique
used at the canvas_ops unit level).

Adapted for this tool's signature change: run_pipeline() is now async
and takes an already-loaded SectionMasterResult, a nat_sci_core_codes
set, a list of (name, file_obj) history tuples, and an injected
CanvasClient -- there's no local input_dir/monkeypatch needed since
every input arrives as an in-memory upload (see pipeline.py/routes.py).
"""
import httpx
import pandas as pd
import pytest

from elearning_shared.clients.canvas_client import CanvasClient

from tools.lpi_management.core.request_list import load_nat_sci_core_codes
from tools.lpi_management.ingestion.section_master import load_section_master
from tools.lpi_management.pipeline import run_pipeline

SECTION_MASTER_COLUMNS = [
    "YR_CDE", "TRM_CDE", "SUBTERM_CDE", "SIS_ID", "Abbreviation", "Number",
    "Section", "LEAD_INSTRUCTR_ID", "FIRST_BEGIN_DTE", "LAST_END_DTE",
]
EVAL_COLUMNS = ["Term", "Year", "InstructorID", "CourseAbbrev", "CourseNumber", "Section", "Form"]


def _fake_canvas(handler) -> CanvasClient:
    """Build a real CanvasClient whose HTTP calls go to `handler` instead of the network."""
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return CanvasClient(base_url="https://fake.instructure.com", token="fake-token", http_client=http_client)


def _dana_sample_handler(request: httpx.Request) -> httpx.Response:
    """Fake Canvas that answers every user lookup with Dana Sample."""
    return httpx.Response(200, json={"name": "Dana Sample", "sortable_name": "Sample, Dana"})


def _nobody_handler(request: httpx.Request) -> httpx.Response:
    """Fake Canvas that 404s every user lookup."""
    return httpx.Response(404)


@pytest.fixture
def fake_pipeline_inputs(tmp_path):
    """
    Two sections that exercise both major paths through the pipeline:
      1. BIO 122, "OL A" -- online, in the Nat Sci Core list -> L15
      2. PSY 307, "A"    -- on-ground, same professor (id 111) taught it
                             before -> Pass 1 history match -> "HISTORY_FORM"

    Both run 2026-08-24 to 2026-12-11 (a real 109-day Fall term from the
    actual data), so the assembled OpenDate/CloseDate/ReportsAvailable
    can be checked against the same known-good values as test_dates.py.
    """
    section_master_rows = [
        [2026, 10, None, "202610-BIO-122-OL-A", "BIO", 122, "OL A", 111, "2026-08-24", "2026-12-11"],
        [2026, 10, None, "202610-PSY-307-A", "PSY", 307, "A", 111, "2026-08-24", "2026-12-11"],
    ]
    section_master_path = tmp_path / "section_master.xlsx"
    pd.DataFrame(section_master_rows, columns=SECTION_MASTER_COLUMNS).to_excel(
        section_master_path, index=False, sheet_name="Sheet1"
    )

    nat_sci_core_path = tmp_path / "nat_sci_core.xlsx"
    pd.DataFrame([{"crs_comp1": "BIO", "crs_comp2": "122"}]).to_excel(nat_sci_core_path, index=False)

    history_rows = [["Fall On-Ground", 2025, 111, "PSY", 307, "A", "HISTORY_FORM"]]
    history_path = tmp_path / "evaluation_list_Fa25.csv"
    pd.DataFrame(history_rows, columns=EVAL_COLUMNS).to_csv(history_path, index=False)

    return section_master_path, nat_sci_core_path, history_path


@pytest.mark.asyncio
async def test_full_pipeline_produces_the_expected_request_list(fake_pipeline_inputs):
    """An online Nat Sci Core section gets L15 and an on-ground section gets its history Form, with names and dates filled in."""
    section_master_path, nat_sci_core_path, history_path = fake_pipeline_inputs

    section_master_result = load_section_master(section_master_path)
    nat_sci_core_codes = load_nat_sci_core_codes(nat_sci_core_path)
    canvas = _fake_canvas(_dana_sample_handler)

    result = await run_pipeline(
        section_master_result,
        nat_sci_core_codes,
        [(history_path.name, history_path)],
        canvas=canvas,
        canvas_max_concurrency=10,
    )

    assert len(result.request_list) == 2
    by_course = result.request_list.set_index("CourseAbbrev")

    bio = by_course.loc["BIO"]
    assert bio["Form"] == "L15"
    assert bio["CourseType"] == 2
    assert bio["LastName"] == "Sample"

    psy = by_course.loc["PSY"]
    assert psy["Form"] == "HISTORY_FORM"
    assert psy["CourseType"] == 1
    assert psy["LastName"] == "Sample"

    assert bio["CloseDate"] == pd.Timestamp("2026-12-09")
    assert bio["OpenDate"] == pd.Timestamp("2026-11-27")
    assert bio["ReportsAvailable"] == pd.Timestamp("2026-12-21")

    assert psy["CloseDate"] == pd.Timestamp("2026-12-04")
    assert psy["OpenDate"] == pd.Timestamp("2026-11-22")
    assert psy["ReportsAvailable"] == pd.Timestamp("2026-12-21")

    assert len(result.multi_instructor_review) == 0


@pytest.mark.asyncio
async def test_multi_instructor_section_never_reaches_the_request_list(tmp_path):
    """
    A full pipeline run where one section has two instructors: it
    should be completely absent from the final Request List (no form,
    no dates, nothing computed for it) and present in the review output
    instead, with both instructors visible.
    """
    section_master_columns = [
        "YR_CDE", "TRM_CDE", "SUBTERM_CDE", "SIS_ID", "Abbreviation", "Number",
        "Section", "LEAD_INSTRUCTR_ID", "INSTRCTR_ID_NUM", "LAST_NAME",
        "FIRST_NAME", "LOAD_PERCENTAGE", "LEAD_INSTRCTR_FLG",
        "FIRST_BEGIN_DTE", "LAST_END_DTE",
    ]
    rows = [
        [2026, 10, None, "202610-BIO-404-C", "BIO", 404, "C", 61288, 61288, "Kuebler", "Daniel", 20, "Y", "2026-08-24", "2026-12-11"],
        [2026, 10, None, "202610-BIO-404-C", "BIO", 404, "C", 61288, 46354, "Perozich", "John", 15, "N", "2026-08-24", "2026-12-11"],
    ]
    section_master_path = tmp_path / "section_master.xlsx"
    pd.DataFrame(rows, columns=section_master_columns).to_excel(
        section_master_path, index=False, sheet_name="Sheet1"
    )
    nat_sci_core_path = tmp_path / "nat_sci_core.xlsx"
    pd.DataFrame([{"crs_comp1": "BIO", "crs_comp2": "122"}]).to_excel(nat_sci_core_path, index=False)

    section_master_result = load_section_master(section_master_path)
    nat_sci_core_codes = load_nat_sci_core_codes(nat_sci_core_path)
    canvas = _fake_canvas(_nobody_handler)

    result = await run_pipeline(
        section_master_result,
        nat_sci_core_codes,
        [],
        canvas=canvas,
        canvas_max_concurrency=10,
    )

    assert len(result.request_list) == 0
    assert set(result.multi_instructor_review["LAST_NAME"]) == {"Kuebler", "Perozich"}

    review = result.multi_instructor_review.set_index("LAST_NAME")
    assert review.loc["Kuebler", "Form"] == "X"
    assert review.loc["Kuebler", "CloseDate"] == pd.Timestamp("2026-12-04")
    assert review.loc["Kuebler", "OpenDate"] == pd.Timestamp("2026-11-22")
    assert review.loc["Kuebler", "ReportsAvailable"] == pd.Timestamp("2026-12-21")
