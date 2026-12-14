from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.models import AudioHash, Song

# SQLite limits the number of bound parameters in one statement.
_CHUNK = 900


class SongRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, song_id: int) -> Song | None:
        return await self.session.get(Song, song_id)

    async def get_by_key(self, song_key: str) -> Song | None:
        return await self.session.scalar(select(Song).where(Song.song_key == song_key))

    async def page(self, *, offset: int, limit: int) -> tuple[list[Song], int]:
        total = await self.session.scalar(select(func.count()).select_from(Song))
        songs = await self.session.scalars(
            select(Song).order_by(Song.song_key).offset(offset).limit(limit)
        )
        return list(songs), total or 0

    async def with_lyrics(self) -> list[Song]:
        return list(await self.session.scalars(select(Song).where(Song.lyrics.is_not(None))))

    async def add_hashes(self, song_id: int, hashes: list[tuple[int, int]]) -> None:
        if hashes:
            await self.session.execute(
                insert(AudioHash),
                [{"song_id": song_id, "hash": value, "offset": at} for value, at in hashes],
            )

    async def find_hashes(self, values: list[int]) -> list[tuple[int, int, int]]:
        """Return (hash, song_id, offset) rows for any of the given hashes."""
        rows: list[tuple[int, int, int]] = []
        for start in range(0, len(values), _CHUNK):
            result = await self.session.execute(
                select(AudioHash.hash, AudioHash.song_id, AudioHash.offset).where(
                    AudioHash.hash.in_(values[start : start + _CHUNK])
                )
            )
            rows.extend((value, song_id, offset) for value, song_id, offset in result)
        return rows

    async def delete(self, song: Song) -> None:
        await self.session.execute(delete(AudioHash).where(AudioHash.song_id == song.id))
        await self.session.delete(song)
