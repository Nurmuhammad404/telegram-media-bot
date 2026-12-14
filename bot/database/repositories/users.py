from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from bot.models import User


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, telegram_id: int) -> User | None:
        return await self.session.scalar(select(User).where(User.telegram_id == telegram_id))

    async def increment_movie_requests(self, telegram_id: int) -> None:
        await self.session.execute(
            update(User)
            .where(User.telegram_id == telegram_id)
            .values(movie_requests_count=User.movie_requests_count + 1)
        )

    async def increment_downloads(self, user_id: int) -> None:
        await self.session.execute(
            update(User)
            .where(User.id == user_id)
            .values(downloads_count=User.downloads_count + 1)
        )

    async def count(self) -> int:
        return await self.session.scalar(select(func.count()).select_from(User)) or 0
