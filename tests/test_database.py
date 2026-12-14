import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from bot.models import Category, DownloadHistory, FileType, Movie, Platform, User

ROOT = Path(__file__).resolve().parent.parent


def movie(code: int, unique: str, **extra) -> Movie:
    return Movie(
        code=code,
        title="T",
        title_normalized="t",
        file_id="file",
        file_unique_id=unique,
        file_type=FileType.VIDEO,
        **extra,
    )


async def test_movie_code_is_unique(database):
    async with database.transaction() as session:
        session.add(movie(101, "a"))
    with pytest.raises(IntegrityError):
        async with database.transaction() as session:
            session.add(movie(101, "b"))


@pytest.mark.parametrize("code", [0, -5, 1_000_000_000])
async def test_code_outside_range_is_rejected(database, code):
    with pytest.raises(IntegrityError):
        async with database.transaction() as session:
            session.add(movie(code, "a"))


async def test_deleting_category_keeps_movie(database):
    async with database.transaction() as session:
        category = Category(name="Drama", name_normalized="drama")
        session.add(category)
        await session.flush()
        session.add(movie(1, "a", category_id=category.id))
    async with database.transaction() as session:
        await session.delete(await session.get(Category, category.id))
    async with database.transaction() as session:
        stored = await session.scalar(select(Movie))
    assert stored.category_id is None
    assert stored.created_at.tzinfo is not None


async def test_deleting_user_removes_history(database):
    async with database.transaction() as session:
        user = User(telegram_id=2**40, first_name="A")
        session.add(user)
        await session.flush()
        session.add(
            DownloadHistory(user_id=user.id, platform=Platform.TIKTOK, url="u", url_hash="h")
        )
    async with database.transaction() as session:
        await session.delete(await session.get(User, user.id))
    async with database.transaction() as session:
        assert await session.scalar(select(DownloadHistory)) is None


def test_migrations_match_models(tmp_path):
    url = f"sqlite+aiosqlite:///{tmp_path}/migrated.db"
    env = {**os.environ, "DATABASE_URL": os.getenv("TEST_MIGRATION_DATABASE_URL") or url}
    for command in (["upgrade", "head"], ["check"], ["downgrade", "base"], ["upgrade", "head"]):
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *command],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
