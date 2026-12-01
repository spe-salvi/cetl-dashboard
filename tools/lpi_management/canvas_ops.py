"""
canvas_ops.py

Ported from the reference's app/clients/canvas.py. Kept as a top-level
module (rather than a clients/ subpackage) since this tool has exactly
one Canvas touchpoint -- a single bulk instructor-name lookup, not a
family of endpoints that would benefit from its own subpackage the way
ingestion/ and core/ do.

A small ETL that turns Canvas SIS user IDs (LEAD_INSTRUCTR_ID on the
Section Master) into instructor names.

  EXTRACT   - call Canvas's "get a single user" endpoint once per distinct
              instructor ID: GET /api/v1/users/sis_user_id:{id}
  TRANSFORM - pull the display name out of each response (or record None
              if Canvas doesn't recognize the ID -- that's a real data
              fact worth knowing, not a reason to crash the run)
  LOAD      - return a lookup table: sis_id -> name

ADAPTATION ONTO THE SHARED CanvasClient
------------------------------------------
The reference built its own httpx.AsyncClient with its own bearer-token
header and its own asyncio.Semaphore(canvas_max_concurrency). Here that
becomes calls to the shared, DI-injected ``CanvasClient`` (same
base_url/token/auth handling as every other tool, no local .env values)
via its generic ``get_json`` -- there's no CanvasClient.get_user_by_sis_id
domain method (only get_user(numeric id) exists), and one bulk lookup
by SIS ID doesn't warrant adding one; a straightforward swap of client
instance, not a rewrite. The concurrency cap becomes a plain
asyncio.Semaphore here too (CanvasClient has no built-in concurrency
limiter of its own), sized by ``max_concurrency`` below -- still bounded
to keep this tool from flooding Canvas with every distinct instructor's
request at once.

A term's Section Master has at most a few hundred distinct instructors
-- with this concurrency cap, the whole lookup reliably finishes in a
few seconds, which is why this tool stays fully synchronous end-to-end
rather than using the job/SSE pattern (see routes.py's module docstring
for the full reasoning).
"""
import asyncio
import logging

import pandas as pd

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError

logger = logging.getLogger(__name__)

DEFAULT_MAX_CONCURRENCY = 20


def normalize_sis_id(raw_id) -> str:
    """
    LEAD_INSTRUCTR_ID comes out of the Section Master as a float
    (e.g. 300001.0) because pandas reads a numeric column that way.
    Canvas expects a plain string ID with no decimal, so: 300001.0 -> "300001".
    """
    return str(int(float(raw_id)))


async def _fetch_one_instructor(
    canvas: CanvasClient, sis_id: str, semaphore: asyncio.Semaphore
) -> dict:
    """
    Looks up a single instructor by SIS user ID.
    Returns {"sis_id": ..., "name": ..., "last_name": ..., "first_name": ...},
    with everything set to None if Canvas doesn't recognize the ID (a 404).

    Canvas's "sortable_name" field is formatted as "Last, First" -- that's
    a much more reliable way to split into LastName/FirstName than trying
    to guess from "name" (which is just "First Last", and breaks on
    multi-word last names, suffixes, etc).
    """
    async with semaphore:
        try:
            user = await canvas.get_json(f"/api/v1/users/sis_user_id:{sis_id}")
        except CanvasApiError as exc:
            if exc.status_code == 404:
                logger.warning("Canvas has no user for SIS ID %s", sis_id)
                return {"sis_id": sis_id, "name": None, "last_name": None, "first_name": None}
            raise

    last_name, first_name = None, None
    sortable_name = user.get("sortable_name")
    if sortable_name and "," in sortable_name:
        last_name, first_name = (part.strip() for part in sortable_name.split(",", 1))

    return {
        "sis_id": sis_id,
        "name": user.get("name"),
        "last_name": last_name,
        "first_name": first_name,
    }


async def fetch_instructor_names(
    sis_ids: list, canvas: CanvasClient, max_concurrency: int = DEFAULT_MAX_CONCURRENCY
) -> pd.DataFrame:
    """
    Looks up every SIS ID in `sis_ids` -- each one only ONCE even if it
    shows up on many sections -- and returns a DataFrame with columns
    sis_id, name, last_name, first_name.
    """
    distinct_ids = sorted({normalize_sis_id(i) for i in sis_ids if pd.notna(i)})
    logger.info("Looking up %d distinct instructor(s) in Canvas", len(distinct_ids))

    semaphore = asyncio.Semaphore(max_concurrency)
    tasks = [_fetch_one_instructor(canvas, sis_id, semaphore) for sis_id in distinct_ids]
    results = await asyncio.gather(*tasks)

    df = pd.DataFrame(results, columns=["sis_id", "name", "last_name", "first_name"])
    missing = df["name"].isna().sum()
    if missing:
        logger.warning("%d instructor ID(s) had no matching Canvas user", missing)
    return df
