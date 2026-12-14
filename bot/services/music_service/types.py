from dataclasses import dataclass, field
from enum import IntEnum, StrEnum


class Source(StrEnum):
    LIBRARY_LYRICS = "library_lyrics"
    WIKIPEDIA = "wikipedia"
    FINGERPRINT = "fingerprint"
    ACOUSTID = "acoustid"


class Strength(IntEnum):
    WEAK = 1
    LIKELY = 2
    STRONG = 3


@dataclass(frozen=True)
class Candidate:
    title: str
    artist: str | None
    source: Source
    strength: Strength
    reason: str  # shown to the user
    confidence: int | None = None  # percent, only where a method produces one
    album: str | None = None
    store_url: str | None = None  # direct Apple Music link
    article_url: str | None = None


@dataclass(frozen=True)
class SearchOutcome:
    candidates: list[Candidate] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    heard: str | None = None  # words transcribed from a recording
