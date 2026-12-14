"""Admin management of the reference songs."""

import asyncio
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.exc import IntegrityError

from bot.database.repositories.songs import SongRepository
from bot.database.session import Database
from bot.models import Song
from bot.services.music_service import audio_recognition
from bot.services.music_service.fingerprint import Hashes, fingerprint
from bot.services.pagination import PAGE_SIZE, Page
from bot.utils.errors import BotError, ValidationError
from bot.utils.text import normalize

MAX_NAME = 200
MAX_LYRICS = 20_000
MIN_TRACK_HASHES = 200


class DuplicateSong(BotError):
    code = "duplicate_song"
    default_message = "This song is already in the music library."


class SongNotFound(BotError):
    code = "song_not_found"
    default_message = "Song not found."


@dataclass(frozen=True)
class TrackFingerprint:
    hashes: Hashes


def clean_name(text: str, what: str) -> str:
    value = " ".join(text.split())
    if not value or len(value) > MAX_NAME:
        raise ValidationError(f"The {what} must be 1 to {MAX_NAME} characters.")
    return value


def clean_lyrics(text: str) -> str:
    value = text.strip()
    if len(value.split()) < 3 or len(value) > MAX_LYRICS:
        raise ValidationError("Send at least three words of lyrics.")
    return value


def song_key(title: str, artist: str) -> str:
    return f"{normalize(artist)}\n{normalize(title)}"


class SongService:
    def __init__(self, database: Database) -> None:
        self._db = database

    async def fingerprint_file(self, path: Path) -> TrackFingerprint:
        samples = await audio_recognition.decode(path, audio_recognition.SAMPLE_RATE)
        hashes = await asyncio.to_thread(fingerprint, samples)
        if len(hashes) < MIN_TRACK_HASHES:
            raise ValidationError("That track is too short or too quiet to fingerprint.")
        return TrackFingerprint(hashes)

    async def ensure_new(self, title: str, artist: str) -> None:
        async with self._db.transaction() as session:
            if await SongRepository(session).get_by_key(song_key(title, artist)):
                raise DuplicateSong

    async def add(
        self,
        *,
        title: str,
        artist: str,
        album: str | None = None,
        lyrics: str | None = None,
        track: TrackFingerprint | None = None,
        added_by_id: int | None = None,
    ) -> Song:
        title, artist = clean_name(title, "title"), clean_name(artist, "artist")
        album = clean_name(album, "album") if album else None
        lyrics = clean_lyrics(lyrics) if lyrics else None
        if not lyrics and not track:
            raise ValidationError("A song needs lyrics, an audio file, or both.")
        await self.ensure_new(title, artist)
        try:
            async with self._db.transaction() as session:
                song = Song(
                    title=title,
                    artist=artist,
                    album=album,
                    song_key=song_key(title, artist),
                    lyrics=lyrics,
                    hash_count=len(track.hashes) if track else 0,
                    added_by_id=added_by_id,
                )
                session.add(song)
                await session.flush()
                if track:
                    await SongRepository(session).add_hashes(song.id, track.hashes)
        except IntegrityError:
            await self.ensure_new(title, artist)
            raise
        return song

    async def get(self, song_id: int) -> Song:
        async with self._db.transaction() as session:
            song = await SongRepository(session).get(song_id)
        if song is None:
            raise SongNotFound
        return song

    async def browse(self, page: int) -> Page[Song]:
        page = max(1, page)
        async with self._db.transaction() as session:
            songs = SongRepository(session)
            items, total = await songs.page(offset=(page - 1) * PAGE_SIZE, limit=PAGE_SIZE)
            if not items and total:
                page = Page[Song]([], 1, total).total_pages
                items, total = await songs.page(offset=(page - 1) * PAGE_SIZE, limit=PAGE_SIZE)
        return Page(items, page, total)

    async def delete(self, song_id: int) -> None:
        async with self._db.transaction() as session:
            songs = SongRepository(session)
            song = await songs.get(song_id)
            if song is None:
                raise SongNotFound
            await songs.delete(song)
