from dataclasses import dataclass

from bot.database.repositories.categories import CategoryRepository
from bot.database.repositories.downloads import DownloadRepository
from bot.database.repositories.movies import MovieRepository
from bot.database.repositories.users import UserRepository
from bot.database.session import Database
from bot.models import DownloadStatus, Movie, Platform


@dataclass(frozen=True)
class Statistics:
    users: int
    movies: int
    categories: int
    movie_views: int
    downloads: list[tuple[Platform, DownloadStatus, int]]
    top_movies: list[Movie]


class StatsService:
    def __init__(self, database: Database) -> None:
        self._db = database

    async def collect(self) -> Statistics:
        async with self._db.transaction() as session:
            movies = MovieRepository(session)
            return Statistics(
                users=await UserRepository(session).count(),
                movies=await movies.count(),
                categories=await CategoryRepository(session).count(),
                movie_views=await movies.total_views(),
                downloads=await DownloadRepository(session).counts(),
                top_movies=await movies.top_viewed(5),
            )
