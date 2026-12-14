from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from bot.models import Category, Movie


class CategoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, category_id: int) -> Category | None:
        return await self.session.get(Category, category_id)

    async def get_by_normalized_name(self, name: str) -> Category | None:
        return await self.session.scalar(select(Category).where(Category.name_normalized == name))

    async def list_with_counts(self) -> list[tuple[Category, int]]:
        rows = await self.session.execute(
            select(Category, func.count(Movie.id))
            .outerjoin(Movie, Movie.category_id == Category.id)
            .group_by(Category.id)
            .order_by(Category.name_normalized)
        )
        return [(category, total) for category, total in rows]

    async def detach_movies(self, category_id: int) -> None:
        await self.session.execute(
            update(Movie).where(Movie.category_id == category_id).values(category_id=None)
        )

    async def count(self) -> int:
        return await self.session.scalar(select(func.count()).select_from(Category)) or 0
