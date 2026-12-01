"""
Orchestrates the teacher activity report.

Ported from the reference tool's `app/service.py` with no logic changes
to the pipeline shape (courses -> teacher pairs -> per-course comment
data, fetched once per unique course -> scrape + merge per (course,
teacher) pair -> concatenate + format), the abort-on-expired-session
behavior, or the comment-matching logic. Differences:

  1. `_format` returns a list of plain dicts (report rows) instead of a
     pandas DataFrame the caller writes straight to CSV — the dashboard's
     convention is to hand `job.result["rows"]` back as JSON-friendly
     rows and build the xlsx download separately in routes.py.
  2. An optional `progress` callback is threaded through the pipeline so
     the FastAPI job wrapping this (which runs the whole thing via
     `asyncio.to_thread`) can surface phase-level progress over SSE. The
     callback is called from worker threads, so the caller is
     responsible for making it thread-safe (see orchestration.py, which
     bridges it back to the event loop with `call_soon_threadsafe`).
  3. An optional `warn` callback reports each course / (course, teacher)
     pair that failed and was skipped, so a partial report is visibly
     partial instead of only leaving a line in the log.
  4. An optional `stop` event lets the job's Cancel request stop the
     worker thread between phases and skip any not-yet-started scrapes.

The activity table is scraped from the Canvas frontend because no API
endpoint exists for it — see `_scrape_activity_table`.
"""

from __future__ import annotations

import logging
import math
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Callable

import pandas as pd
import requests
from bs4 import BeautifulSoup

from tools.teacher_activity_report.canvas_client import CanvasClient
from tools.teacher_activity_report.exceptions import ScrapingError

logger = logging.getLogger(__name__)

ProgressFn = Callable[[str], None]

_RENAME = {
    "teacher name": "Teacher Name",
    "course_name": "Course Name",
    "sis_course_id": "SIS Course ID",
    "Student": "Student Name",
    "Current Score": "Current Score",
    "Last Student Interaction": "Last Student Interaction",
    "Ungraded Assignments": "Ungraded Assignments",
}
_FINAL_COLUMNS = [
    "SIS Course ID", "Course Name", "Teacher Name",
    "Student Name", "Current Score",
    "Last Student Interaction", "Ungraded Assignments",
    "Professor Comment Count", "Last Professor Comment", "Last Commented Assignment",
]


def _noop(_message: str) -> None:
    """Default progress/warn callback that throws the message away."""


# ── Public entry point ─────────────────────────────────────────────────────

def run_report(
    client: CanvasClient,
    base_url: str,
    cookies: dict,
    term_id: int,
    search_term: str,
    max_workers: int = 20,
    comment_workers: int = 5,
    progress: ProgressFn = _noop,
    user_agent: str | None = None,
    warn: ProgressFn = _noop,
    stop: threading.Event | None = None,
) -> list[dict]:
    """Run the whole report (find courses, find teachers, load comments, scrape, format) and return the final rows.

    Called on a worker thread by orchestration.py. `warn` is told about each
    item that was skipped; setting `stop` (the job was cancelled) ends the run early with no rows.
    """
    stop = stop or threading.Event()

    progress(f"Fetching courses matching {search_term!r}...")
    course_ids = client.get_course_ids(term_id, search_term)
    logger.info("Found %d courses for term %d.", len(course_ids), term_id)
    if stop.is_set():
        return []

    progress(f"Found {len(course_ids)} course(s). Fetching teacher rosters...")
    pairs = _fetch_teacher_pairs(client, course_ids, max_workers, warn)
    logger.info("Found %d course-teacher pairs.", len(pairs))
    if stop.is_set():
        return []

    unique_course_ids = list({cid for cid, _ in pairs})
    progress(f"Fetching submission/comment data for {len(unique_course_ids)} course(s)...")
    course_comment_data = _fetch_course_comment_data(client, unique_course_ids, comment_workers, warn)
    logger.info("Fetched comment data for %d courses.", len(course_comment_data))
    if stop.is_set():
        return []

    scrape_session = requests.Session()
    if user_agent:
        # Must match the browser that logged in, or Canvas treats the session
        # as not having completed MFA.
        scrape_session.headers["User-Agent"] = user_agent
    adapter = requests.adapters.HTTPAdapter(pool_connections=1, pool_maxsize=max_workers)
    scrape_session.mount("https://", adapter)
    scrape_session.mount("http://", adapter)

    progress(f"Scraping activity tables for {len(pairs)} course-teacher pair(s)...")
    frames = _fetch_activity_frames(
        client, base_url, cookies, pairs, max_workers, scrape_session, course_comment_data,
        warn=warn, abort=stop,
    )
    if not frames or stop.is_set():
        logger.warning("No activity data returned.")
        return []

    master = pd.concat(frames, ignore_index=True)
    return _format(master)


# ── Pipeline steps ─────────────────────────────────────────────────────────

def _fetch_teacher_pairs(
    client: CanvasClient, course_ids: list[str], max_workers: int, warn: ProgressFn = _noop,
) -> list[tuple[str, str]]:
    """Look up the teachers of every course in parallel and return (course_id, teacher_user_id) pairs.

    A course whose roster can't be loaded is skipped and reported through `warn`.
    """
    pairs: list[tuple[str, str]] = []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(client.get_teacher_ids, cid): cid for cid in course_ids}
        for future in as_completed(futures):
            cid = futures[future]
            try:
                pairs.extend(future.result())
            except Exception as exc:
                logger.error("Failed to fetch teachers for course %s: %s", cid, exc)
                warn(f"Skipped course {cid}: could not load its teachers ({exc}).")
    return pairs


def _fetch_course_comment_data(
    client: CanvasClient, course_ids: list[str], max_workers: int, warn: ProgressFn = _noop,
) -> dict[str, dict]:
    """
    For each course, fetch all student submissions (with comments) and the
    student enrollment map (user_id -> sortable_name).

    Returns {course_id: {"submissions": [...], "enrollment_map": {...}, "name_to_uid": {...}}}.
    A course that fails gets empty data (its comment columns show 0) and a `warn` message.
    """
    result: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(_fetch_one_course_comment_data, client, cid): cid for cid in course_ids}
        for future in as_completed(futures):
            cid = futures[future]
            try:
                result[cid] = future.result()
            except Exception as exc:
                logger.error("Failed to fetch comment data for course %s: %s", cid, exc)
                warn(f"Could not load comments for course {cid}; its comment columns will show 0 ({exc}).")
                result[cid] = {"submissions": [], "enrollment_map": {}, "name_to_uid": {}}
    return result


def _fetch_one_course_comment_data(client: CanvasClient, course_id: str) -> dict:
    """Fetch one course's submissions and student roster, and build the name -> user id lookup used to match scraped rows."""
    submissions = client.get_submissions_with_comments(course_id)
    enrollments = client.get_student_enrollments(course_id)

    enrollment_map: dict[str, str] = {}
    name_to_uid: dict[str, str] = {}

    for e in enrollments:
        uid = str(e.get("user_id", ""))
        user = e.get("user") or {}
        if not uid or not user:
            continue
        sortable = user.get("sortable_name", "")
        display = user.get("name", "")
        enrollment_map[uid] = sortable
        if sortable:
            name_to_uid[sortable] = uid
        if display and display != sortable:
            name_to_uid[display] = uid

    return {"submissions": submissions, "enrollment_map": enrollment_map, "name_to_uid": name_to_uid}


def _fetch_activity_frames(
    client: CanvasClient,
    base_url: str,
    cookies: dict,
    pairs: list[tuple[str, str]],
    max_workers: int,
    scrape_session: requests.Session | None = None,
    course_comment_data: dict[str, dict] | None = None,
    warn: ProgressFn = _noop,
    abort: threading.Event | None = None,
) -> list[pd.DataFrame]:
    """
    Fetch and assemble a DataFrame fragment for each (course, teacher) pair.

    Uses a shared abort event: on the first login redirect (expired
    cookie), all pending work is cancelled immediately rather than
    letting the thread pool keep pulling doomed requests off the queue.
    The caller may pass its own `abort` event (job cancellation) to stop
    the same way. Any other per-pair failure skips that pair with a `warn`.
    """
    frames: list[pd.DataFrame] = []
    abort = abort if abort is not None else threading.Event()

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {
            pool.submit(
                _build_frame, client, base_url, cookies, course_id, user_id,
                abort, scrape_session, (course_comment_data or {}).get(course_id, {}),
            ): (course_id, user_id)
            for course_id, user_id in pairs
        }
        for future in as_completed(futures):
            if abort.is_set():
                future.cancel()
                continue
            course_id, user_id = futures[future]
            try:
                df = future.result()
                if not df.empty:
                    frames.append(df)
            except ScrapingError as exc:
                if "login" in str(exc).lower():
                    if not abort.is_set():
                        abort.set()
                        pool.shutdown(wait=False, cancel_futures=True)
                        raise
                else:
                    logger.error("Scraping error: %s", exc)
                    warn(f"Skipped course {course_id} / teacher {user_id}: {exc}")
            except Exception as exc:
                logger.error("Failed to build frame: %s", exc)
                warn(f"Skipped course {course_id} / teacher {user_id}: {exc}")

    return frames


def _build_frame(
    client: CanvasClient,
    base_url: str,
    cookies: dict,
    course_id: str,
    teacher_id: str,
    abort: threading.Event,
    scrape_session: requests.Session | None = None,
    course_comment_data: dict | None = None,
) -> pd.DataFrame:
    """Build the rows for one (course, teacher) pair: scrape the activity table, then add teacher/course names and comment stats."""
    if abort.is_set():
        return pd.DataFrame()

    user_data = client.get_user_info(teacher_id)
    course_data = client.get_course_info(course_id)
    df = _scrape_activity_table(base_url, teacher_id, course_id, cookies, scrape_session)

    if df.empty:
        return df

    for key, value in {**user_data, **course_data}.items():
        df[key] = value

    comment_data = course_comment_data or {}
    submissions = comment_data.get("submissions", [])
    enrollment_map = comment_data.get("enrollment_map", {})
    name_to_uid = comment_data.get("name_to_uid", {})
    stats = _build_comment_stats(submissions, teacher_id, enrollment_map)

    student_col = "Student"
    unmatched = sum(1 for name in df[student_col].unique() if name and name not in name_to_uid)
    if unmatched:
        logger.debug(
            "Course %s: %d scraped student name(s) not found in enrollment map "
            "(name format mismatch). Comment columns will be 0 for those rows.",
            course_id, unmatched,
        )

    def _lookup(scraped_name: str, field: str, default):
        """Find one comment-stat field for a scraped student name, or `default` if the name or stats are missing."""
        uid = name_to_uid.get(scraped_name, "")
        return stats.get(uid, {}).get(field, default)

    df["Professor Comment Count"] = df[student_col].map(lambda n: _lookup(n, "count", 0))
    df["Last Professor Comment"] = df[student_col].map(lambda n: _lookup(n, "last_date", ""))
    df["Last Commented Assignment"] = df[student_col].map(lambda n: _lookup(n, "last_assignment", ""))

    return df


# ── Comment stats ──────────────────────────────────────────────────────────

def _build_comment_stats(submissions: list, teacher_id: str, enrollment_map: dict[str, str]) -> dict[str, dict]:
    """
    Scan all submissions for a course and compute, per student, the total
    number of comments left by this specific teacher and the timestamp +
    assignment name of the teacher's most recent comment.

    Returns {user_id: {"count": int, "last_date": str, "last_assignment": str}}
    """
    stats: dict[str, dict] = {}
    tid = str(teacher_id)

    for sub in submissions:
        user_id = str(sub.get("user_id", ""))
        assignment_name = (sub.get("assignment") or {}).get("name", "")
        comments = sub.get("submission_comments") or []

        teacher_comments = [c for c in comments if str(c.get("author_id", "")) == tid]
        if not teacher_comments:
            continue

        if user_id not in stats:
            stats[user_id] = {"count": 0, "last_date": "", "last_assignment": ""}

        stats[user_id]["count"] += len(teacher_comments)

        # ISO 8601 strings sort lexicographically — no parsing needed for comparison.
        for comment in teacher_comments:
            ts = comment.get("created_at") or ""
            if ts > stats[user_id]["last_date"]:
                stats[user_id]["last_date"] = ts
                stats[user_id]["last_assignment"] = assignment_name

    for uid, data in stats.items():
        if data["last_date"]:
            try:
                dt = datetime.fromisoformat(data["last_date"].replace("Z", "+00:00"))
                data["last_date"] = dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            except ValueError:
                pass

    return stats


# ── Scraping ───────────────────────────────────────────────────────────────

def _scrape_activity_table(
    base_url: str,
    user_id: str,
    course_id: str,
    cookies: dict,
    session: requests.Session | None = None,
) -> pd.DataFrame:
    """
    Scrape the Canvas teacher activity table for a given user and course.

    Canvas has no API endpoint for this data — it is only available as an
    HTML table at /users/:user_id/teacher_activity/course/:course_id. A
    valid session cookie is required; if it's expired, Canvas redirects
    to its login page instead of serving the table, and this raises
    ScrapingError with "login" in the message — the caller uses that to
    abort the whole run immediately (see _fetch_activity_frames).
    """
    url = f"{base_url}/users/{user_id}/teacher_activity/course/{course_id}"
    logger.debug("Scraping: %s", url)

    requester = session or requests
    try:
        resp = requester.get(url, cookies=cookies, timeout=30)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise ScrapingError(f"Request failed for {url}: {exc}") from exc

    soup = BeautifulSoup(resp.text, "html.parser")
    table = soup.find("table")

    if not table:
        if "login" in resp.url.lower() or "log_in" in resp.text.lower():
            raise ScrapingError(
                "Canvas returned a login page — the automatic login's session was "
                "not accepted. Try running the report again."
            )
        logger.debug("No table found for user %s / course %s.", user_id, course_id)
        return pd.DataFrame()

    headers = [th.get_text(strip=True) for th in table.find_all("th")]
    rows = [
        [td.get_text(strip=True) for td in tr.find_all("td")]
        for tr in table.find_all("tr")[1:]
        if tr.find_all("td")
    ]

    return pd.DataFrame(rows, columns=headers)


# ── Formatting ─────────────────────────────────────────────────────────────

def _format(df: pd.DataFrame) -> list[dict]:
    """Drop unwanted columns, filter test rows / the UNV-800 placeholder course, rename, reorder, and return as a list of plain dict rows."""
    df = df.drop(columns=["user_id", "course_id", "email", "Final Score"], errors="ignore")

    name_col = "Student Name" if "Student Name" in df.columns else "Student"
    if name_col in df.columns:
        df = df[df[name_col] != "Test Student"]
    if "sis_course_id" in df.columns:
        # Canvas sends a null SIS ID for courses without one; an all-null column
        # isn't a string column, so `.str` would raise without the astype.
        sis = df["sis_course_id"].astype(object).where(df["sis_course_id"].notna(), "")
        df = df[~sis.astype(str).str.contains("UNV-800", na=False)]

    df = df.rename(columns=_RENAME)
    df = df[[col for col in _FINAL_COLUMNS if col in df.columns]]

    return [{key: _clean(value) for key, value in row.items()} for row in df.to_dict(orient="records")]


def _clean(value):
    """Turn pandas' NaN (left where frames had different columns) into None, since NaN is not valid JSON."""
    if isinstance(value, float) and math.isnan(value):
        return None
    return value
