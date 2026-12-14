"""The dependencies handlers can reach, built once in bot.app."""

from dataclasses import dataclass

from telegram.ext import ContextTypes

from bot.config import Settings
from bot.services.admins import AdminService
from bot.services.categories import CategoryService
from bot.services.downloader.history import HistoryService
from bot.services.downloader.manager import DownloadManager
from bot.services.movies import MovieService
from bot.services.music_service.library import SongService
from bot.services.music_service.music_matcher import MusicService
from bot.services.stats import StatsService
from bot.services.users import UserService

SERVICES_KEY = "services"


@dataclass(frozen=True)
class Services:
    settings: Settings
    users: UserService
    movies: MovieService
    categories: CategoryService
    admins: AdminService
    stats: StatsService
    history: HistoryService
    downloads: DownloadManager
    music: MusicService
    songs: SongService


def services_of(context: ContextTypes.DEFAULT_TYPE) -> Services:
    return context.bot_data[SERVICES_KEY]
