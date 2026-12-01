"""Shared fixtures: JsonRepo instances built from the sample Canvas dumps in tools/accommodations_audit/dumps, and services wrapping them."""

from pathlib import Path

import pytest

from tools.accommodations_audit.service import AccommodationService, AccommodationType
from tools.accommodations_audit.repos.json_repo import JsonRepo

DUMPS_DIR = Path(__file__).resolve().parent.parent.parent
PATH = DUMPS_DIR / "dumps"

@pytest.fixture
def new_repo() -> JsonRepo:
    """A JsonRepo loaded with the New Quizzes sample data."""
    return JsonRepo(
        participant_path=PATH / "participants.json",
        submission_path=PATH / "new_submissions.json",
        items_path=PATH / "new_items.json",
        quizzes_path=PATH / "new_quizzes.json",
        courses_path=PATH / "courses.json",
    )

@pytest.fixture
def classic_repo() -> JsonRepo:
    """A JsonRepo loaded with the Classic Quizzes sample data."""
    return JsonRepo(
        participant_path=PATH / "participants.json",
        submission_path=PATH / "classic_submissions.json",
        items_path=PATH / "new_items.json",
        quizzes_path=PATH / "classic_quizzes.json",
        courses_path=PATH / "courses.json",
    )

@pytest.fixture
def new_svc(new_repo: JsonRepo) -> AccommodationService:
    """An AccommodationService over the New Quizzes sample data."""
    return AccommodationService(new_repo)

@pytest.fixture
def classic_svc(classic_repo: JsonRepo) -> AccommodationService:
    """An AccommodationService over the Classic Quizzes sample data."""
    return AccommodationService(classic_repo)