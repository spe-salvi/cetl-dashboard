"""Fixtures for the live-Canvas integration tests (opt-in, marked integration)."""

import pytest
import httpx

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.config import settings
from tools.accommodations_audit.repos.canvas_repo import CanvasRepo

@pytest.fixture
async def canvas_repo():
    """A CanvasRepo pointed at real Canvas using the configured credentials."""
    async with httpx.AsyncClient() as http:
        client = CanvasClient(
            base_url=settings.canvas_base_url,
            token=settings.canvas_token,
            http_client=http,
        )
        yield CanvasRepo(client, account_id=int(settings.canvas_account_id))
