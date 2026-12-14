from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from bot.models import DownloadHistory, DownloadStatus, Platform
from bot.models.base import utcnow


class DownloadRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, download_id: int) -> DownloadHistory | None:
        return await self.session.get(DownloadHistory, download_id)

    async def latest_original_success(
        self, url_hash: str, since: datetime
    ) -> DownloadHistory | None:
        return await self.session.scalar(
            select(DownloadHistory)
            .where(
                DownloadHistory.url_hash == url_hash,
                DownloadHistory.status == DownloadStatus.SUCCESS,
                DownloadHistory.from_cache.is_(False),
                DownloadHistory.created_at >= since,
            )
            .order_by(DownloadHistory.created_at.desc())
            .limit(1)
        )

    async def fail_pending(self, error_code: str) -> None:
        await self.session.execute(
            update(DownloadHistory)
            .where(DownloadHistory.status == DownloadStatus.PENDING)
            .values(status=DownloadStatus.FAILED, error_code=error_code, finished_at=utcnow())
        )

    async def counts(self) -> list[tuple[Platform, DownloadStatus, int]]:
        rows = await self.session.execute(
            select(DownloadHistory.platform, DownloadHistory.status, func.count())
            .group_by(DownloadHistory.platform, DownloadHistory.status)
            .order_by(DownloadHistory.platform, DownloadHistory.status)
        )
        return [(platform, status, total) for platform, status, total in rows]
