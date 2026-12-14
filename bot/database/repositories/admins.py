from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.models import Admin


class AdminRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, telegram_id: int) -> Admin | None:
        return await self.session.scalar(select(Admin).where(Admin.telegram_id == telegram_id))

    async def list_all(self) -> list[Admin]:
        return list(await self.session.scalars(select(Admin).order_by(Admin.id)))
