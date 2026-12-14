"""The music reference library."""

from datetime import datetime

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from bot.models.base import Base, UTCDateTime, utcnow


class Song(Base):
    __tablename__ = "songs"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    artist: Mapped[str] = mapped_column(String(200))
    album: Mapped[str | None] = mapped_column(String(200))
    # Normalized "artist\ntitle", so one song is stored once.
    song_key: Mapped[str] = mapped_column(Text, unique=True)
    # Used only for matching; never sent to users.
    lyrics: Mapped[str | None] = mapped_column(Text)
    hash_count: Mapped[int] = mapped_column(default=0)
    added_by_id: Mapped[int | None] = mapped_column(ForeignKey("admins.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class AudioHash(Base):
    """One acoustic landmark of a song: see music_service/fingerprint.py."""

    __tablename__ = "audio_hashes"

    id: Mapped[int] = mapped_column(primary_key=True)
    song_id: Mapped[int] = mapped_column(ForeignKey("songs.id", ondelete="CASCADE"), index=True)
    hash: Mapped[int] = mapped_column(index=True)
    offset: Mapped[int]
