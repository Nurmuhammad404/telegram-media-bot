from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from bot.models import Movie


class MovieRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_code(self, code: int) -> Movie | None:
        return await self.session.scalar(select(Movie).where(Movie.code == code))

    async def get_by_file_unique_id(self, file_unique_id: str) -> Movie | None:
        return await self.session.scalar(
            select(Movie).where(Movie.file_unique_id == file_unique_id)
        )

    async def page(
        self,
        *,
        offset: int,
        limit: int,
        category_id: int | None = None,
        title_contains: str | None = None,
    ) -> tuple[list[Movie], int]:
        conditions = []
        if category_id is not None:
            conditions.append(Movie.category_id == category_id)
        if title_contains is not None:
            conditions.append(Movie.title_normalized.contains(title_contains, autoescape=True))
        total = await self.session.scalar(
            select(func.count()).select_from(Movie).where(*conditions)
        )
        movies = await self.session.scalars(
            select(Movie).where(*conditions).order_by(Movie.code).offset(offset).limit(limit)
        )
        return list(movies), total or 0

    async def increment_views(self, movie_id: int) -> None:
        # updated_at is kept as is: a view is not an edit.
        await self.session.execute(
            update(Movie)
            .where(Movie.id == movie_id)
            .values(views_count=Movie.views_count + 1, updated_at=Movie.updated_at)
        )

    async def max_code(self) -> int | None:
        return await self.session.scalar(select(func.max(Movie.code)))

    async def top_viewed(self, limit: int) -> list[Movie]:
        return list(
            await self.session.scalars(
                select(Movie)
                .where(Movie.views_count > 0)
                .order_by(Movie.views_count.desc(), Movie.code)
                .limit(limit)
            )
        )

    async def total_views(self) -> int:
        return await self.session.scalar(select(func.sum(Movie.views_count))) or 0

    async def count(self) -> int:
        return await self.session.scalar(select(func.count()).select_from(Movie)) or 0
