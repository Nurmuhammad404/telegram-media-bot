"""Movie library rules."""

from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from bot.database.repositories.categories import CategoryRepository
from bot.database.repositories.movies import MovieRepository
from bot.database.repositories.users import UserRepository
from bot.database.session import Database
from bot.models import MAX_CODE, FileType, Movie
from bot.services.pagination import PAGE_SIZE, Page
from bot.utils.errors import (
    CategoryNotFound,
    DuplicateCode,
    DuplicateFile,
    MovieNotFound,
    ValidationError,
)
from bot.utils.text import normalize

MAX_TITLE = 200
MAX_DESCRIPTION = 700
FIRST_SUGGESTED_CODE = 101


@dataclass(frozen=True)
class MovieFile:
    file_id: str
    file_unique_id: str
    file_type: FileType
    file_size: int | None = None


def parse_code(text: str) -> int:
    value = text.strip()
    if not (value.isascii() and value.isdigit() and 1 <= int(value) <= MAX_CODE):
        raise ValidationError(f"The code must be a number from 1 to {MAX_CODE}.")
    return int(value)


def clean_title(text: str) -> str:
    value = " ".join(text.split())
    if not value or len(value) > MAX_TITLE:
        raise ValidationError(f"The title must be 1 to {MAX_TITLE} characters.")
    return value


def clean_description(text: str | None) -> str | None:
    value = (text or "").strip()
    if len(value) > MAX_DESCRIPTION:
        raise ValidationError(f"The description can be at most {MAX_DESCRIPTION} characters.")
    return value or None


class MovieService:
    def __init__(self, database: Database) -> None:
        self._db = database

    async def request(self, code: int, telegram_id: int) -> Movie:
        """Look a movie up for a user and count the request."""
        async with self._db.transaction() as session:
            movies = MovieRepository(session)
            movie = await self._require(movies, code)
            await movies.increment_views(movie.id)
            await UserRepository(session).increment_movie_requests(telegram_id)
        return movie

    async def get(self, code: int) -> Movie:
        async with self._db.transaction() as session:
            return await self._require(MovieRepository(session), code)

    async def browse(self, page: int, category_id: int | None = None) -> Page[Movie]:
        return await self._page(page, category_id=category_id)

    async def search(self, query: str, page: int = 1) -> Page[Movie]:
        needle = normalize(query)
        if not needle or len(needle) > MAX_TITLE:
            raise ValidationError(f"Search text must be 1 to {MAX_TITLE} characters.")
        return await self._page(page, title_contains=needle)

    async def next_free_code(self) -> int | None:
        async with self._db.transaction() as session:
            highest = await MovieRepository(session).max_code()
        suggestion = FIRST_SUGGESTED_CODE if highest is None else highest + 1
        return suggestion if suggestion <= MAX_CODE else None

    async def ensure_code_free(self, code: int) -> None:
        async with self._db.transaction() as session:
            if await MovieRepository(session).get_by_code(code):
                raise DuplicateCode

    async def ensure_file_new(self, file_unique_id: str) -> None:
        async with self._db.transaction() as session:
            existing = await MovieRepository(session).get_by_file_unique_id(file_unique_id)
        if existing:
            raise DuplicateFile(f"This file is already in the library as code {existing.code}.")

    async def create(
        self,
        *,
        code: int,
        title: str,
        file: MovieFile,
        description: str | None = None,
        category_id: int | None = None,
        added_by_id: int | None = None,
    ) -> Movie:
        title = clean_title(title)
        description = clean_description(description)
        parse_code(str(code))
        await self.ensure_code_free(code)
        await self.ensure_file_new(file.file_unique_id)
        try:
            async with self._db.transaction() as session:
                await self._require_category(session, category_id)
                movie = Movie(
                    code=code,
                    title=title,
                    title_normalized=normalize(title),
                    description=description,
                    category_id=category_id,
                    file_id=file.file_id,
                    file_unique_id=file.file_unique_id,
                    file_type=file.file_type,
                    file_size=file.file_size,
                    added_by_id=added_by_id,
                )
                session.add(movie)
        except IntegrityError:
            # Another admin saved the same code or file between the check and the insert.
            await self.ensure_code_free(code)
            await self.ensure_file_new(file.file_unique_id)
            raise
        return await self.get(code)

    async def set_title(self, code: int, title: str) -> Movie:
        title = clean_title(title)
        async with self._db.transaction() as session:
            movie = await self._require(MovieRepository(session), code)
            movie.title = title
            movie.title_normalized = normalize(title)
        return await self.get(code)

    async def set_description(self, code: int, description: str | None) -> Movie:
        description = clean_description(description)
        async with self._db.transaction() as session:
            movie = await self._require(MovieRepository(session), code)
            movie.description = description
        return await self.get(code)

    async def set_category(self, code: int, category_id: int | None) -> Movie:
        async with self._db.transaction() as session:
            movie = await self._require(MovieRepository(session), code)
            await self._require_category(session, category_id)
            movie.category_id = category_id
        return await self.get(code)

    async def set_code(self, code: int, new_code: int) -> Movie:
        parse_code(str(new_code))
        if new_code != code:
            await self.ensure_code_free(new_code)
            try:
                async with self._db.transaction() as session:
                    movie = await self._require(MovieRepository(session), code)
                    movie.code = new_code
            except IntegrityError:
                raise DuplicateCode from None
        return await self.get(new_code)

    async def set_file(self, code: int, file: MovieFile) -> Movie:
        async with self._db.transaction() as session:
            movies = MovieRepository(session)
            movie = await self._require(movies, code)
            other = await movies.get_by_file_unique_id(file.file_unique_id)
            if other and other.id != movie.id:
                raise DuplicateFile(f"This file is already in the library as code {other.code}.")
            movie.file_id = file.file_id
            movie.file_unique_id = file.file_unique_id
            movie.file_type = file.file_type
            movie.file_size = file.file_size
        return await self.get(code)

    async def delete(self, code: int) -> None:
        async with self._db.transaction() as session:
            movie = await self._require(MovieRepository(session), code)
            await session.delete(movie)

    async def _page(
        self, page: int, *, category_id: int | None = None, title_contains: str | None = None
    ) -> Page[Movie]:
        page = max(1, page)
        async with self._db.transaction() as session:
            movies = MovieRepository(session)
            items, total = await movies.page(
                offset=(page - 1) * PAGE_SIZE,
                limit=PAGE_SIZE,
                category_id=category_id,
                title_contains=title_contains,
            )
            if not items and total:
                # The page emptied since the keyboard was drawn: show the last one.
                page = Page[Movie]([], 1, total).total_pages
                items, total = await movies.page(
                    offset=(page - 1) * PAGE_SIZE,
                    limit=PAGE_SIZE,
                    category_id=category_id,
                    title_contains=title_contains,
                )
        return Page(items, page, total)

    @staticmethod
    async def _require(movies: MovieRepository, code: int) -> Movie:
        movie = await movies.get_by_code(code) if 1 <= code <= MAX_CODE else None
        if movie is None:
            raise MovieNotFound
        return movie

    @staticmethod
    async def _require_category(session: AsyncSession, category_id: int | None) -> None:
        if category_id is not None and not await CategoryRepository(session).get(category_id):
            raise CategoryNotFound
