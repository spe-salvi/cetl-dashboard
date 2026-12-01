"""
Core service for the users-without-SIS-ID report.

Lists every user under an account, flags those with no `sis_user_id`,
and optionally cross-checks each candidate against the Logins API —
the account-level user list can miss an SIS ID that's attached to a
secondary pseudonym rather than the primary one, so a candidate that
looks SIS-less at the account level isn't always actually SIS-less.

Ported from the reference script. Its rate-limit detection (a genuine 403
vs. Canvas's older 403-flavored rate limit) has been folded into the
shared ``CanvasClient`` itself, since it's a real gap that benefits every
tool, not just this one.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

import httpx

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.exceptions import CanvasApiError

from tools.users_without_sis_id.models import UserRecord

logger = logging.getLogger(__name__)

DEFAULT_CONCURRENCY = 20


class UsersWithoutSisService:
    """Canvas lookups for the report: the account-wide user scan and the per-user Logins check."""

    def __init__(self, canvas: CanvasClient, *, account_id: int) -> None:
        """Bind the service to one Canvas client and the account whose users it scans."""
        self._canvas = canvas
        self._account_id = account_id

    async def list_users_without_sis(self) -> tuple[list[UserRecord], int, bool]:
        """
        Fetch every user in the account and return those with no SIS ID.

        Returns
        -------
        (candidates, total_scanned, permission_warning)
            `permission_warning` is True if literally no scanned user has
            an SIS ID at all — usually means the token lacks permission
            to read SIS IDs, which would make every result below bogus.
        """
        raw_users = await self._canvas.get_paginated_json(
            f"/api/v1/accounts/{self._account_id}/users",
            params={"per_page": 100, "include[]": ["last_login", "email"]},
        )

        permission_warning = bool(raw_users) and not any(u.get("sis_user_id") for u in raw_users)
        if permission_warning:
            logger.warning(
                "list_users_without_sis: none of %d scanned users have an sis_user_id — "
                "the token likely lacks permission to read SIS IDs; results are unreliable",
                len(raw_users),
            )

        candidates = [UserRecord.from_api(u) for u in raw_users if not u.get("sis_user_id")]
        logger.info(
            "list_users_without_sis: %d of %d users have no SIS ID",
            len(candidates), len(raw_users),
        )
        return candidates, len(raw_users), permission_warning

    async def verify_via_logins(
        self,
        candidates: list[UserRecord],
        concurrency: int = DEFAULT_CONCURRENCY,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> tuple[list[UserRecord], list[UserRecord]]:
        """
        Check every login of each candidate for an SIS ID the account-level
        list didn't surface, and drop the candidates that turn out to have one.

        Returns ``(still_without_sis, unverified)``. A candidate whose Logins
        lookup failed (403, 5xx, network error) can't be ruled out, so it stays
        in ``still_without_sis`` and is also listed in ``unverified`` for the
        caller to warn about. ``on_progress(completed, total)`` fires once per
        finished candidate.
        """
        semaphore = asyncio.Semaphore(concurrency)
        total = len(candidates)
        completed = 0
        unverified: list[UserRecord] = []

        async def check(user: UserRecord) -> tuple[UserRecord, bool]:
            """Look up one user's logins; True means an SIS ID was found on one of them."""
            nonlocal completed
            has_sis = False
            try:
                async with semaphore:
                    logins = await self._canvas.get_paginated_json(
                        f"/api/v1/users/{user.id}/logins", params={"per_page": 100},
                    )
                has_sis = any(login.get("sis_user_id") for login in logins)
            except (CanvasApiError, httpx.TransportError) as exc:
                logger.warning(
                    "verify_via_logins: could not read logins for user %s (%s); "
                    "keeping them in the report as unverified", user.id, exc,
                )
                unverified.append(user)
            completed += 1
            if on_progress is not None:
                on_progress(completed, total)
            return user, has_sis

        results = await asyncio.gather(*[check(u) for u in candidates])
        still_without_sis = [user for user, has_sis in results if not has_sis]
        logger.info(
            "verify_via_logins: %d of %d candidates confirmed (rest had an SIS ID on a "
            "secondary login); %d could not be checked",
            len(still_without_sis), total, len(unverified),
        )
        return still_without_sis, unverified
