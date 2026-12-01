"""
pipeline.py

The actual sequence of steps that turns the uploaded input files into a
finished Request List. Ported from the reference's app/pipeline.py --
kept as a plain synchronous function (not orchestration.py/JobRegistry)
per the sync-vs-job design decision documented in routes.py's module
docstring and docs/HISTORY.md.

THE STEPS, IN ORDER
---------------------
  1. Load the Section Master and build one row per section, with
     modality and (for online sections) their form already assigned.
     Multi-instructor sections are held back here (see
     ingestion/section_master.py) for a separate manual-review output
     rather than going through the rest of these steps.
  2. Load the historical evaluation files and use them to fill in the
     form for every On-Ground/Hybrid section.
  3. Look up every instructor's name in Canvas.
  4. Reshape everything into the exact "Request List" sheet format.
  5. Enrich the multi-instructor review rows with the Form/dates each
     one WOULD have gotten as a single-instructor section, so the
     reviewer isn't starting from nothing (see
     core/multi_instructor_review.py).
"""
import logging
import time
from dataclasses import dataclass

import pandas as pd

from elearning_shared.clients.canvas_client import CanvasClient

from tools.lpi_management.canvas_ops import fetch_instructor_names
from tools.lpi_management.core.form_matching import fill_on_ground_and_hybrid_forms
from tools.lpi_management.core.multi_instructor_review import enrich_multi_instructor_review
from tools.lpi_management.core.request_assembly import assemble_request_list
from tools.lpi_management.core.request_list import build_request_rows
from tools.lpi_management.ingestion.eval_history import load_evaluation_history
from tools.lpi_management.ingestion.section_master import SectionMasterResult

logger = logging.getLogger(__name__)


@dataclass
class PipelineResult:
    """What run_pipeline hands back to routes.py: the finished Request List plus the multi-instructor review table."""

    request_list: pd.DataFrame
    multi_instructor_review: pd.DataFrame


async def run_pipeline(
    section_master_result: SectionMasterResult,
    nat_sci_core_codes: set,
    history_files: list,
    canvas: CanvasClient,
    canvas_max_concurrency: int,
) -> PipelineResult:
    """
    Runs every step and returns a PipelineResult: .request_list is the
    finished Request List, .multi_instructor_review is the sections held
    back for manual review because they have more than one instructor
    (see ingestion/section_master.py) -- these never go through form
    assignment, history matching, or date calculation, since none of
    that has a rule for "which instructor" when there's more than one.
    """
    started_at = time.perf_counter()

    build_result = build_request_rows(section_master_result, nat_sci_core_codes)
    request_rows = build_result.rows

    history = load_evaluation_history(history_files)
    request_rows = fill_on_ground_and_hybrid_forms(request_rows, history)

    instructor_names = await fetch_instructor_names(
        request_rows["LEAD_INSTRUCTR_ID"].tolist(), canvas, canvas_max_concurrency
    )

    request_list = assemble_request_list(request_rows, instructor_names)

    multi_instructor_review = enrich_multi_instructor_review(
        build_result.multi_instructor_rows, nat_sci_core_codes, history
    )

    elapsed = time.perf_counter() - started_at
    logger.info(
        "Pipeline finished in %.1fs -- %d rows in the final Request List, "
        "%d section(s) held back for multi-instructor review",
        elapsed, len(request_list), build_result.multi_instructor_rows["SIS_ID"].nunique(),
    )
    return PipelineResult(
        request_list=request_list,
        multi_instructor_review=multi_instructor_review,
    )
