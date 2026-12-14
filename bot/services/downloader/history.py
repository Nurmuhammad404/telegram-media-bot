"""Download history, which doubles as the file_id cache."""

from datetime import timedelta
from typing import Any

from bot.database.repositories.downloads import DownloadRepository
from bot.database.repositories.users import UserRepository
from bot.database.session import Database
from bot.models import DownloadHistory, DownloadStatus
from bot.models.base import utcnow
from bot.services.downloader.url_validator import MediaURL


class HistoryService:
    def __init__(self, database: Database, *, cache_ttl: timedelta) -> None:
        self._db = database
        self._cache_ttl = cache_ttl

    async def start(self, telegram_id: int, media: MediaURL) -> int:
        async with self._db.transaction() as session:
            user = await UserRepository(session).get(telegram_id)
            if user is None:
                raise LookupError("user must be registered before downloading")
            row = DownloadHistory(
                user_id=user.id,
                platform=media.platform,
                url=media.url,
                url_hash=media.url_hash,
            )
            session.add(row)
            await session.flush()
            return row.id

    async def succeed(
        self, download_id: int, items: list[dict[str, Any]], *, from_cache: bool
    ) -> None:
        async with self._db.transaction() as session:
            row = await DownloadRepository(session).get(download_id)
            if row is None:
                return
            row.status = DownloadStatus.SUCCESS
            row.media = items
            row.from_cache = from_cache
            row.total_size = sum(item.get("size") or 0 for item in items)
            row.finished_at = utcnow()
            await UserRepository(session).increment_downloads(row.user_id)

    async def fail(self, download_id: int, error_code: str) -> None:
        async with self._db.transaction() as session:
            row = await DownloadRepository(session).get(download_id)
            if row is None:
                return
            row.status = DownloadStatus.FAILED
            row.error_code = error_code[:32]
            row.finished_at = utcnow()

    async def find_cached(self, url_hash: str) -> list[dict[str, Any]] | None:
        async with self._db.transaction() as session:
            row = await DownloadRepository(session).latest_original_success(
                url_hash, utcnow() - self._cache_ttl
            )
        return row.media if row else None

    async def fail_interrupted(self) -> None:
        """Close rows left open by a previous crash or restart."""
        async with self._db.transaction() as session:
            await DownloadRepository(session).fail_pending("interrupted")
