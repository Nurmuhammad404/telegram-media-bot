"""Coordinates downloads: per-user limit, per-URL lock, global slots, cleanup."""

import asyncio
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from bot.services.downloader.extractor import MediaFile, YtDlpExtractor
from bot.services.downloader.history import HistoryService
from bot.services.downloader.url_validator import MediaURL
from bot.utils.errors import AlreadyDownloading, BotError, DownloaderBusy


class Download:
    """One request. Either `cached` items or freshly downloaded `files`."""

    def __init__(
        self, *, cached: list[dict[str, Any]] | None = None, files: list[MediaFile] | None = None
    ) -> None:
        self.cached = cached
        self.files = files or []
        self.sent: list[dict[str, Any]] | None = None

    def mark_sent(self, items: list[dict[str, Any]]) -> None:
        self.sent = items


class DownloadManager:
    def __init__(
        self,
        extractor: YtDlpExtractor,
        history: HistoryService,
        *,
        max_concurrent: int,
        max_waiting: int = 20,
    ) -> None:
        self._extractor = extractor
        self._history = history
        self._slots = asyncio.Semaphore(max_concurrent)
        self._capacity = max_concurrent + max_waiting
        self._active_users: set[int] = set()
        self._url_locks: dict[str, tuple[asyncio.Lock, int]] = {}

    @asynccontextmanager
    async def fetch(self, telegram_id: int, media: MediaURL) -> AsyncIterator[Download]:
        """Yield the media for a URL; temporary files live until the block exits.

        The caller sends the media and calls `mark_sent`. Leaving the block
        without that records the download as failed.
        """
        if telegram_id in self._active_users:
            raise AlreadyDownloading
        if len(self._active_users) >= self._capacity:
            raise DownloaderBusy
        self._active_users.add(telegram_id)
        try:
            # The outcome is recorded before the URL lock is released, so a
            # request waiting on the same URL finds it in the cache.
            async with self._url_lock(media.url_hash), self._recorded(telegram_id, media) as item:
                yield item
        finally:
            self._active_users.discard(telegram_id)

    @asynccontextmanager
    async def _recorded(self, telegram_id: int, media: MediaURL) -> AsyncIterator[Download]:
        download_id = await self._history.start(telegram_id, media)
        error_code = "interrupted"
        download: Download | None = None
        try:
            cached = await self._history.find_cached(media.url_hash)
            if cached:
                download = Download(cached=cached)
                yield download
            else:
                async with self._slots:
                    with tempfile.TemporaryDirectory(prefix="mediabot-") as directory:
                        files = await self._extractor.extract(media, Path(directory))
                        download = Download(files=files)
                        yield download
            error_code = "not_sent"
        except BotError as error:
            error_code = error.code
            raise
        except Exception:
            error_code = "internal"
            raise
        finally:
            if download and download.sent is not None:
                await self._history.succeed(
                    download_id, download.sent, from_cache=download.cached is not None
                )
            else:
                await self._history.fail(download_id, error_code)

    @asynccontextmanager
    async def _url_lock(self, key: str) -> AsyncIterator[None]:
        lock, users = self._url_locks.get(key, (asyncio.Lock(), 0))
        self._url_locks[key] = (lock, users + 1)
        try:
            async with lock:
                yield
        finally:
            lock, users = self._url_locks[key]
            if users == 1:
                del self._url_locks[key]
            else:
                self._url_locks[key] = (lock, users - 1)
