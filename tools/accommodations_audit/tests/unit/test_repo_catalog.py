"""JsonRepo catalog lookups against the sample dumps."""

import pytest

async def test_new_repo_lists_quizzes_for_course(new_repo):
    """The New Quizzes repo lists quizzes for a known course."""
    quizzes = await new_repo.list_quizzes(course_id=12977, engine="new")
    quiz_ids = {q.quiz_id for q in quizzes}

    assert 189437 in quiz_ids

async def test_new_repo_lists_submissions_for_quiz(new_repo):
    """The New Quizzes repo lists submissions for a known quiz."""
    submissions = await new_repo.list_submissions(
        course_id=12977,
        quiz_id=189437,
        engine="new",
    )

    assert len(submissions) > 0

async def test_classic_repo_lists_quizzes_for_course(classic_repo):
    """The classic repo lists quizzes for a known course."""
    quizzes = await classic_repo.list_quizzes(course_id=12977, engine="classic")
    quiz_ids = {q.quiz_id for q in quizzes}

    assert 48379 in quiz_ids or 48372 in quiz_ids

async def test_classic_repo_lists_submissions_for_quiz(classic_repo):
    """The classic repo lists submissions for a known quiz."""
    submissions = await classic_repo.list_submissions(
        course_id=12977,
        quiz_id=48379,
        engine="classic",
    )

    assert len(submissions) > 0

@pytest.mark.parametrize(
    ("engine", "course_id", "quiz_id"),
    [
        ("new", 12977, 189437),
        ("classic", 12977, 48379),
    ],
)
async def test_repo_lists_submissions_by_engine(engine, course_id, quiz_id, new_repo, classic_repo):
    """Each engine's repo finds submissions for its own sample quiz when asked with that engine."""
    repo = new_repo if engine == "new" else classic_repo

    submissions = await repo.list_submissions(
        course_id=course_id,
        quiz_id=quiz_id,
        engine=engine,
    )

    assert len(submissions) > 0