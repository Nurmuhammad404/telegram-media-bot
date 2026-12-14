"""Admin authorization and management."""

from bot.database.repositories.admins import AdminRepository
from bot.database.session import Database
from bot.models import Admin, AdminRole
from bot.utils.errors import ValidationError


class AdminService:
    def __init__(self, database: Database) -> None:
        self._db = database

    async def sync_owners(self, owner_ids: frozenset[int]) -> None:
        """Make the admins table match ADMIN_IDS for the owner role."""
        async with self._db.transaction() as session:
            admins = AdminRepository(session)
            existing = {admin.telegram_id: admin for admin in await admins.list_all()}
            for admin in existing.values():
                if admin.role is AdminRole.OWNER and admin.telegram_id not in owner_ids:
                    admin.is_active = False
                    admin.role = AdminRole.ADMIN
            for telegram_id in owner_ids:
                admin = existing.get(telegram_id)
                if admin is None:
                    session.add(Admin(telegram_id=telegram_id, role=AdminRole.OWNER))
                else:
                    admin.role = AdminRole.OWNER
                    admin.is_active = True

    async def get_active(self, telegram_id: int) -> Admin | None:
        async with self._db.transaction() as session:
            admin = await AdminRepository(session).get(telegram_id)
        return admin if admin and admin.is_active else None

    async def is_admin(self, telegram_id: int) -> bool:
        return await self.get_active(telegram_id) is not None

    async def list_active(self) -> list[Admin]:
        async with self._db.transaction() as session:
            return [a for a in await AdminRepository(session).list_all() if a.is_active]

    async def add(self, telegram_id: int, *, by_telegram_id: int) -> None:
        if telegram_id <= 0:
            raise ValidationError("A user ID is a positive number.")
        async with self._db.transaction() as session:
            admins = AdminRepository(session)
            owner = await self._require_owner(admins, by_telegram_id)
            admin = await admins.get(telegram_id)
            if admin and admin.is_active:
                raise ValidationError("This user is already an admin.")
            if admin is None:
                admin = Admin(telegram_id=telegram_id, role=AdminRole.ADMIN)
                session.add(admin)
            admin.role = AdminRole.ADMIN
            admin.is_active = True
            admin.added_by_id = owner.id

    async def remove(self, telegram_id: int, *, by_telegram_id: int) -> None:
        async with self._db.transaction() as session:
            admins = AdminRepository(session)
            await self._require_owner(admins, by_telegram_id)
            admin = await admins.get(telegram_id)
            if admin is None or not admin.is_active:
                raise ValidationError("This user is not an admin.")
            if admin.role is AdminRole.OWNER:
                raise ValidationError("Owners can only be removed through ADMIN_IDS.")
            admin.is_active = False

    @staticmethod
    async def _require_owner(admins: AdminRepository, telegram_id: int) -> Admin:
        actor = await admins.get(telegram_id)
        if actor is None or not actor.is_active or actor.role is not AdminRole.OWNER:
            raise ValidationError("Only an owner can manage admins.")
        return actor
