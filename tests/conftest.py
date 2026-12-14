import os

import pytest

from bot.config import Settings
from bot.database.session import Database
from bot.models import Base

OWNER_ID = 1000
USER_ID = 2000


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        bot_token="123456:TEST-TOKEN",
        # Set TEST_DATABASE_URL to run against PostgreSQL. Its tables are wiped.
        database_url=os.getenv("TEST_DATABASE_URL")
        or f"sqlite+aiosqlite:///{tmp_path}/test.db",
        owner_ids=frozenset({OWNER_ID}),
        rate_limit=1000,
    )


@pytest.fixture
async def database(settings):
    db = Database(settings.database_url)
    async with db.engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)
    yield db
    await db.dispose()
