"""Composition root: builds the services and the Telegram application."""

import asyncio
import logging

import httpx
from sqlalchemy.exc import SQLAlchemyError
from telegram import BotCommand
from telegram.ext import AIORateLimiter, Application
from telegram.request import BaseRequest

from bot.config import Settings
from bot.context import SERVICES_KEY, Services
from bot.database.session import Database
from bot.handlers.registry import register_handlers
from bot.middlewares.rate_limit import LIMITER_KEY, RateLimiter
from bot.services.admins import AdminService
from bot.services.categories import CategoryService
from bot.services.downloader.extractor import YtDlpExtractor
from bot.services.downloader.history import HistoryService
from bot.services.downloader.manager import DownloadManager
from bot.services.movies import MovieService
from bot.services.music_service.api_client import ApiClient
from bot.services.music_service.audio_recognition import AcoustIdRecognizer, LocalRecognizer
from bot.services.music_service.library import SongService
from bot.services.music_service.lyrics_search import LocalLyricsSearch, WikipediaSearch
from bot.services.music_service.music_matcher import MusicService
from bot.services.music_service.music_metadata import MetadataService
from bot.services.music_service.transcription import Transcriber
from bot.services.stats import StatsService
from bot.services.users import UserService

log = logging.getLogger(__name__)

COMMANDS = [
    BotCommand("start", "Start the bot"),
    BotCommand("help", "How to use the bot"),
    BotCommand("catalog", "Browse movies"),
    BotCommand("search", "Search movies by title"),
    BotCommand("music", "Identify a song"),
    BotCommand("about", "About this bot"),
]


def build_music(settings: Settings, database: Database, http: httpx.AsyncClient) -> MusicService:
    client = ApiClient(http, contact=settings.music_contact)
    return MusicService(
        lyrics=LocalLyricsSearch(database),
        wikipedia=WikipediaSearch(client) if settings.online_music_search else None,
        recognizer=LocalRecognizer(database),
        acoustid=AcoustIdRecognizer(
            client,
            app_key=settings.acoustid_app_key,
            user_key=settings.acoustid_user_key,
        ),
        transcriber=Transcriber(settings.whisper_model),
        metadata=MetadataService(client),
    )


def build_services(
    settings: Settings,
    database: Database,
    http: httpx.AsyncClient,
    extractor: YtDlpExtractor | None = None,
) -> Services:
    history = HistoryService(database, cache_ttl=settings.cache_ttl)
    extractor = extractor or YtDlpExtractor(
        max_file_size=settings.max_file_size,
        max_duration=settings.max_duration,
        timeout=settings.download_timeout,
    )
    return Services(
        settings=settings,
        users=UserService(database),
        movies=MovieService(database),
        categories=CategoryService(database),
        admins=AdminService(database),
        stats=StatsService(database),
        history=history,
        music=build_music(settings, database, http),
        songs=SongService(database),
        downloads=DownloadManager(
            extractor, history, max_concurrent=settings.max_concurrent_downloads
        ),
    )


async def wait_for_schema(database: Database, attempts: int = 10, delay: float = 3) -> None:
    for attempt in range(1, attempts + 1):
        try:
            await database.check_schema()
            return
        except (SQLAlchemyError, OSError) as error:
            if attempt == attempts:
                log.error("Database not ready. Did you run `alembic upgrade head`?")
                raise
            log.warning("Database not ready (%s), retrying", type(error).__name__)
            await asyncio.sleep(delay)


def build_application(
    settings: Settings,
    *,
    request: BaseRequest | None = None,
    extractor: YtDlpExtractor | None = None,
    http: httpx.AsyncClient | None = None,
) -> Application:
    """`request`, `extractor` and `http` let tests replace the network boundaries."""
    database = Database(settings.database_url)
    http = http or httpx.AsyncClient()
    services = build_services(settings, database, http, extractor)

    async def post_init(application: Application) -> None:
        await wait_for_schema(database)
        await services.admins.sync_owners(settings.owner_ids)
        await services.history.fail_interrupted()
        await application.bot.set_my_commands(COMMANDS)
        if not settings.owner_ids:
            log.warning("ADMIN_IDS is empty: send /id to the bot, add the number, restart")
        log.info("Bot @%s is ready", application.bot.username)

    async def post_shutdown(_application: Application) -> None:
        await http.aclose()
        await database.dispose()

    builder = (
        Application.builder()
        .token(settings.bot_token)
        .rate_limiter(AIORateLimiter(max_retries=2))
        .post_init(post_init)
        .post_shutdown(post_shutdown)
    )
    if request is None:
        builder.media_write_timeout(300).read_timeout(30)
    else:
        builder.request(request)
    application = builder.build()
    application.bot_data[SERVICES_KEY] = services
    application.bot_data[LIMITER_KEY] = RateLimiter(settings.rate_limit, settings.rate_window)
    register_handlers(application)
    return application
