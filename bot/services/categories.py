from sqlalchemy.exc import IntegrityError

from bot.database.repositories.categories import CategoryRepository
from bot.database.session import Database
from bot.models import Category
from bot.utils.errors import CategoryNotFound, DuplicateCategory, ValidationError
from bot.utils.text import normalize

MAX_NAME = 64


def clean_name(text: str) -> str:
    value = " ".join(text.split())
    if not value or len(value) > MAX_NAME:
        raise ValidationError(f"The category name must be 1 to {MAX_NAME} characters.")
    return value


class CategoryService:
    def __init__(self, database: Database) -> None:
        self._db = database

    async def list_with_counts(self) -> list[tuple[Category, int]]:
        async with self._db.transaction() as session:
            return await CategoryRepository(session).list_with_counts()

    async def get(self, category_id: int) -> Category:
        async with self._db.transaction() as session:
            category = await CategoryRepository(session).get(category_id)
        if category is None:
            raise CategoryNotFound
        return category

    async def create(self, name: str) -> Category:
        name = clean_name(name)
        try:
            async with self._db.transaction() as session:
                if await CategoryRepository(session).get_by_normalized_name(normalize(name)):
                    raise DuplicateCategory
                category = Category(name=name, name_normalized=normalize(name))
                session.add(category)
        except IntegrityError:
            raise DuplicateCategory from None
        return category

    async def rename(self, category_id: int, name: str) -> Category:
        name = clean_name(name)
        try:
            async with self._db.transaction() as session:
                categories = CategoryRepository(session)
                category = await categories.get(category_id)
                if category is None:
                    raise CategoryNotFound
                other = await categories.get_by_normalized_name(normalize(name))
                if other and other.id != category_id:
                    raise DuplicateCategory
                category.name = name
                category.name_normalized = normalize(name)
        except IntegrityError:
            raise DuplicateCategory from None
        return category

    async def delete(self, category_id: int) -> None:
        """Delete a category; its movies stay, without a category."""
        async with self._db.transaction() as session:
            categories = CategoryRepository(session)
            category = await categories.get(category_id)
            if category is None:
                raise CategoryNotFound
            await categories.detach_movies(category_id)
            await session.delete(category)
