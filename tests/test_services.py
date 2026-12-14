import asyncio
import logging
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select, update

from bot.config import Settings
from bot.middlewares.rate_limit import RateLimiter, Verdict
from bot.models import DownloadHistory, DownloadStatus, FileType, Platform
from bot.models.base import utcnow
from bot.services.admins import AdminService
from bot.services.categories import CategoryService
from bot.services.downloader.extractor import (
    MediaFile,
    MediaKind,
    YtDlpExtractor,
    classify_error,
)
from bot.services.downloader.history import HistoryService
from bot.services.downloader.manager import DownloadManager
from bot.services.downloader.url_validator import find_url, parse_media_url
from bot.services.movies import MovieFile, MovieService, parse_code
from bot.services.users import UserService
from bot.utils import errors
from bot.utils.logging import RedactingFormatter

from .conftest import OWNER_ID, USER_ID


def file(unique: str) -> MovieFile:
    return MovieFile(f"id-{unique}", unique, FileType.VIDEO, 10)


# --- movies and categories ---


async def test_lookup_by_code_counts_the_request(database):
    movies = MovieService(database)
    await movies.create(code=101, title="Interstellar", file=file("a"))
    assert (await movies.request(101, USER_ID)).file_id == "id-a"
    assert (await movies.get(101)).views_count == 1


@pytest.mark.parametrize("code", [999, 0, 10**12])
async def test_missing_code(database, code):
    with pytest.raises(errors.MovieNotFound, match="Movie not found"):
        await MovieService(database).request(code, USER_ID)


async def test_duplicate_code_and_file_are_refused(database):
    movies = MovieService(database)
    await movies.create(code=1, title="One", file=file("a"))
    with pytest.raises(errors.DuplicateCode):
        await movies.create(code=1, title="Two", file=file("b"))
    with pytest.raises(errors.DuplicateFile):
        await movies.create(code=2, title="Two", file=file("a"))
    await movies.create(code=2, title="Two", file=file("b"))
    with pytest.raises(errors.DuplicateCode):
        await movies.set_code(2, 1)
    with pytest.raises(errors.DuplicateFile):
        await movies.set_file(2, file("a"))


@pytest.mark.parametrize("text", ["", "abc", "-1", "0", "1.5", "²", "1000000000"])
def test_invalid_codes(text):
    with pytest.raises(errors.ValidationError):
        parse_code(text)


async def test_edit_delete_and_suggested_code(database):
    movies = MovieService(database)
    assert await movies.next_free_code() == 101
    await movies.create(code=101, title="Old", file=file("a"))
    assert await movies.next_free_code() == 102
    assert (await movies.set_title(101, "New name")).title_normalized == "new name"
    assert (await movies.set_description(101, "About")).description == "About"
    assert (await movies.set_code(101, 7)).code == 7
    await movies.delete(7)
    with pytest.raises(errors.MovieNotFound):
        await movies.get(7)


async def test_search_ignores_case_in_any_alphabet_and_wildcards(database):
    movies = MovieService(database)
    await movies.create(code=1, title="Москва слезам не верит", file=file("a"))
    await movies.create(code=2, title="100% Wolf", file=file("b"))
    assert [m.code for m in (await movies.search("МОСКВА")).items] == [1]
    assert [m.code for m in (await movies.search("%")).items] == [2]
    assert (await movies.search("_")).items == []


async def test_pagination(database):
    movies = MovieService(database)
    for number in range(1, 20):
        await movies.create(code=number, title=f"Film {number}", file=file(str(number)))
    second = await movies.browse(2)
    assert [m.code for m in second.items] == list(range(9, 17))
    assert (second.total_pages, second.total_items) == (3, 19)
    assert (await movies.browse(99)).number == 3


async def test_categories(database):
    categories, movies = CategoryService(database), MovieService(database)
    drama = await categories.create("Drama")
    with pytest.raises(errors.DuplicateCategory):
        await categories.create("  DRAMA ")
    await movies.create(code=1, title="A", file=file("a"), category_id=drama.id)
    assert (await movies.browse(1, drama.id)).total_items == 1
    await categories.rename(drama.id, "Tragedy")
    assert (await movies.get(1)).category.name == "Tragedy"
    await categories.delete(drama.id)
    assert (await movies.get(1)).category is None
    with pytest.raises(errors.CategoryNotFound):
        await movies.set_category(1, drama.id)


# --- admin authorization ---


async def test_admin_authorization(database):
    admins = AdminService(database)
    await admins.sync_owners(frozenset({OWNER_ID}))
    assert await admins.is_admin(OWNER_ID)
    assert not await admins.is_admin(USER_ID)
    with pytest.raises(errors.ValidationError):
        await admins.add(USER_ID, by_telegram_id=USER_ID)

    await admins.add(USER_ID, by_telegram_id=OWNER_ID)
    assert await admins.is_admin(USER_ID)
    with pytest.raises(errors.ValidationError):  # admins cannot manage admins
        await admins.add(3000, by_telegram_id=USER_ID)
    with pytest.raises(errors.ValidationError):  # owners cannot be removed in chat
        await admins.remove(OWNER_ID, by_telegram_id=OWNER_ID)
    await admins.remove(USER_ID, by_telegram_id=OWNER_ID)
    assert not await admins.is_admin(USER_ID)


async def test_owner_removed_from_env_loses_access(database):
    admins = AdminService(database)
    await admins.sync_owners(frozenset({OWNER_ID}))
    await admins.sync_owners(frozenset())
    assert not await admins.is_admin(OWNER_ID)


# --- URL validation ---


@pytest.mark.parametrize(
    ("raw", "canonical"),
    [
        ("https://youtu.be/jNQXAC9IVRw?si=track", "https://www.youtube.com/watch?v=jNQXAC9IVRw"),
        (
            "http://m.youtube.com/watch?v=jNQXAC9IVRw&list=PL1",
            "https://www.youtube.com/watch?v=jNQXAC9IVRw",
        ),
        ("youtube.com/shorts/jNQXAC9IVRw", "https://www.youtube.com/watch?v=jNQXAC9IVRw"),
        (
            "https://www.tiktok.com/@a.b/video/7170520270497680683?x=1",
            "https://www.tiktok.com/@a.b/video/7170520270497680683",
        ),
        ("https://vm.tiktok.com/ZTRC5xgJp/", "https://vm.tiktok.com/ZTRC5xgJp/"),
        ("https://tiktok.com/t/ZTRC5xgJp", "https://www.tiktok.com/t/ZTRC5xgJp/"),
        (
            "https://www.instagram.com/reels/Cop84x6u7CP/?igsh=1",
            "https://www.instagram.com/reel/Cop84x6u7CP/",
        ),
        ("https://instagram.com/name/p/aye83DjauH", "https://www.instagram.com/p/aye83DjauH/"),
    ],
)
def test_supported_urls(raw, canonical):
    assert parse_media_url(raw).url == canonical


@pytest.mark.parametrize(
    "raw",
    [
        "https://vimeo.com/1234",  # unsupported platform
        "https://example.com/watch?v=jNQXAC9IVRw",
        "http://localhost/admin",
        "http://127.0.0.1:8000/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "file:///etc/passwd",
        "ftp://youtube.com/watch?v=jNQXAC9IVRw",
        "https://youtube.com.evil.com/watch?v=jNQXAC9IVRw",
        "https://evilyoutube.com/watch?v=jNQXAC9IVRw",
        "https://youtube.com@127.0.0.1/watch?v=jNQXAC9IVRw",
        "https://user:pw@www.youtube.com/watch?v=jNQXAC9IVRw",
        "https://www.youtube.com:8080/watch?v=jNQXAC9IVRw",
        "https://127.0.0.1\\@youtube.com/watch?v=jNQXAC9IVRw",
        "https://www.youtube.com/redirect?q=http://127.0.0.1",
        "https://www.youtube.com/playlist?list=PL1",
        "https://www.youtube.com/@channel",
        "https://www.instagram.com/someuser/",
        "https://www.instagram.com/stories/someuser/1/",
        "https://www.tiktok.com/@someuser",
        "https://www.tiktok.com/@u/photo/7170520270497680683",
        "https://youtu.be/--exec=rm",
        "https://[broken",
    ],
)
def test_unsupported_urls(raw):
    with pytest.raises(errors.UnsupportedURL):
        parse_media_url(raw)


def test_disabled_platform():
    with pytest.raises(errors.PlatformDisabled):
        parse_media_url("https://youtu.be/jNQXAC9IVRw", frozenset({Platform.TIKTOK}))


def test_find_url():
    assert find_url("look: https://youtu.be/jNQXAC9IVRw.") == "https://youtu.be/jNQXAC9IVRw"
    assert find_url("tiktok.com/@a/video/123456") == "tiktok.com/@a/video/123456"
    assert find_url("I like youtube") is None
    assert find_url("101") is None


# --- extractor error handling ---


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("ERROR: [youtube] x: Private video. Sign in if you've been granted access",
         errors.PrivateContent),
        ("ERROR: [youtube] x: Video unavailable", errors.ContentUnavailable),
        ("ERROR: [youtube] x: Sign in to confirm you're not a bot", errors.LoginRequired),
        ("ERROR: [youtube] x: Sign in to confirm your age", errors.ContentUnavailable),
        ("ERROR: [Instagram] x: login required. Use --cookies", errors.LoginRequired),
        ("ERROR: [TikTok] x: HTTP Error 404: Not Found", errors.ContentUnavailable),
        ("ERROR: something new", errors.DownloadError),
    ],
)  # fmt: skip
def test_error_classification(message, expected):
    assert type(classify_error(message)) is expected


def test_command_is_locked_down(tmp_path):
    extractor = YtDlpExtractor(max_file_size=50_000_000, max_duration=900, timeout=5)
    command = extractor.build_command(Platform.YOUTUBE, tmp_path)
    assert command[command.index("--use-extractors") + 1] == "youtube"
    assert "--ignore-config" in command
    assert not any("cookies" in part for part in command)


# --- download manager ---


class FakeExtractor:
    def __init__(self, error: Exception | None = None, delay: float = 0) -> None:
        self.calls = 0
        self.error = error
        self.delay = delay
        self.workdirs: list[Path] = []

    async def extract(self, media, workdir):
        self.calls += 1
        self.workdirs.append(workdir)
        await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        path = workdir / "01.mp4"
        path.write_bytes(b"data")
        return [MediaFile(path, MediaKind.VIDEO, 4)]


URL = parse_media_url("https://youtu.be/jNQXAC9IVRw")
ITEMS = [{"type": "video", "file_id": "sent", "size": 4}]


async def make_manager(database, extractor, ttl=timedelta(hours=1)):
    users = UserService(database)
    for telegram_id in (1, 2, 3):
        await users.touch(telegram_id, first_name="u")
    history = HistoryService(database, cache_ttl=ttl)
    return DownloadManager(extractor, history, max_concurrent=2)


async def run(manager, user, send=True):
    async with manager.fetch(user, URL) as download:
        if send:
            download.mark_sent(ITEMS)
        return download


async def rows(database):
    async with database.transaction() as session:
        return list(await session.scalars(select(DownloadHistory).order_by(DownloadHistory.id)))


async def test_temporary_files_are_removed_and_result_cached(database):
    extractor = FakeExtractor()
    manager = await make_manager(database, extractor)
    await run(manager, 1)
    assert not extractor.workdirs[0].exists()
    assert (await run(manager, 2)).cached == ITEMS
    assert extractor.calls == 1
    assert [r.from_cache for r in await rows(database)] == [False, True]


async def test_cache_hits_do_not_extend_the_cache(database):
    extractor = FakeExtractor()
    manager = await make_manager(database, extractor)
    await run(manager, 1)
    await run(manager, 2)
    async with database.transaction() as session:
        await session.execute(
            update(DownloadHistory)
            .where(DownloadHistory.from_cache.is_(False))
            .values(created_at=utcnow() - timedelta(hours=2))
        )
    await run(manager, 3)
    assert extractor.calls == 2


async def test_same_url_at_once_is_downloaded_once(database):
    extractor = FakeExtractor(delay=0.05)
    manager = await make_manager(database, extractor)
    await asyncio.gather(run(manager, 1), run(manager, 2), run(manager, 3))
    assert extractor.calls == 1


async def test_one_download_per_user(database):
    manager = await make_manager(database, FakeExtractor(delay=0.1))
    first = asyncio.create_task(run(manager, 1))
    await asyncio.sleep(0.02)
    with pytest.raises(errors.AlreadyDownloading):
        await run(manager, 1)
    await first
    await run(manager, 1)  # the slot is released


async def test_failure_is_recorded_and_cleaned_up(database):
    extractor = FakeExtractor(error=errors.PrivateContent())
    manager = await make_manager(database, extractor)
    with pytest.raises(errors.PrivateContent):
        await run(manager, 1)
    (row,) = await rows(database)
    assert (row.status, row.error_code) == (DownloadStatus.FAILED, "private")
    assert not extractor.workdirs[0].exists()


async def test_unsent_download_is_not_a_success(database):
    manager = await make_manager(database, FakeExtractor())
    await run(manager, 1, send=False)
    (row,) = await rows(database)
    assert (row.status, row.error_code) == (DownloadStatus.FAILED, "not_sent")


# --- rate limit, settings, logging ---


def test_rate_limiter():
    now = [0.0]
    limiter = RateLimiter(2, 60, clock=lambda: now[0])
    assert [limiter.check(1) for _ in range(4)] == [
        Verdict.ALLOW,
        Verdict.ALLOW,
        Verdict.WARN,
        Verdict.DROP,
    ]
    assert limiter.check(2) is Verdict.ALLOW
    now[0] = 61
    assert limiter.check(1) is Verdict.ALLOW


def test_settings_validation_and_secrets():
    with pytest.raises(errors.ConfigError):
        Settings.from_env({})
    with pytest.raises(errors.ConfigError):
        Settings.from_env({"BOT_TOKEN": "t", "ADMIN_IDS": "me"})
    settings = Settings.from_env(
        {"BOT_TOKEN": "secret-token", "ADMIN_IDS": "1, 2", "MAX_FILE_SIZE_MB": "500"}
    )
    assert settings.owner_ids == {1, 2}
    assert settings.max_file_size == 50_000_000
    assert "secret-token" not in repr(settings)


def test_log_redaction():
    formatter = RedactingFormatter("%(message)s", ("123:ABC",))
    record = logging.makeLogRecord({"msg": "POST /bot123:ABC/getMe"})
    assert formatter.format(record) == "POST /bot***/getMe"
