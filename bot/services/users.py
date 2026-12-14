from bot.database.repositories.users import UserRepository
from bot.database.session import Database
from bot.models import User
from bot.models.base import utcnow


class UserService:
    def __init__(self, database: Database) -> None:
        self._db = database

    async def touch(
        self,
        telegram_id: int,
        *,
        first_name: str,
        username: str | None = None,
        language_code: str | None = None,
    ) -> None:
        """Create the user on first contact, otherwise refresh their profile."""
        async with self._db.transaction() as session:
            user = await UserRepository(session).get(telegram_id)
            if user is None:
                user = User(telegram_id=telegram_id)
                session.add(user)
            user.first_name = first_name[:128]
            user.username = username
            user.language_code = language_code
            user.last_seen_at = utcnow()
