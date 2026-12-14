"""Chooses which sources to ask, then merges and ranks their answers."""

import asyncio
import logging
from dataclasses import replace
from pathlib import Path

from bot.services.music_service import audio_recognition, transcription
from bot.services.music_service.api_client import ProviderUnavailable
from bot.services.music_service.audio_recognition import AcoustIdRecognizer, LocalRecognizer
from bot.services.music_service.lyrics_search import (
    MIN_WORDS,
    LocalLyricsSearch,
    WikipediaSearch,
    normalize_lyrics,
)
from bot.services.music_service.music_metadata import MetadataService
from bot.services.music_service.transcription import Transcriber
from bot.services.music_service.types import Candidate, SearchOutcome, Source, Strength
from bot.utils.errors import BotError, ValidationError

log = logging.getLogger(__name__)

MAX_RESULTS = 5
_ENRICHED = 3  # Apple allows few requests, so only the top results get details
_FULL_TRACK_SECONDS = 30
ONLINE_UNAVAILABLE = "Online search is unavailable right now, so this may be incomplete."


class AlreadySearching(BotError):
    code = "already_searching"
    default_message = "Please wait until your current search finishes."


class MusicService:
    def __init__(
        self,
        *,
        lyrics: LocalLyricsSearch,
        wikipedia: WikipediaSearch | None,
        recognizer: LocalRecognizer,
        acoustid: AcoustIdRecognizer,
        transcriber: Transcriber,
        metadata: MetadataService,
    ) -> None:
        self._lyrics = lyrics
        self._wikipedia = wikipedia
        self._recognizer = recognizer
        self._acoustid = acoustid
        self._transcriber = transcriber
        self._metadata = metadata
        self._busy: set[int] = set()
        self._audio_slots = asyncio.Semaphore(2)  # CPU heavy

    async def search_lyrics(self, text: str) -> SearchOutcome:
        if len(normalize_lyrics(text).split()) < MIN_WORDS:
            raise ValidationError(f"Send at least {MIN_WORDS} words of the lyrics.")
        outcome = await self._by_words(text)
        return await self._finish(outcome)

    async def identify(self, user_id: int, path: Path, workdir: Path) -> SearchOutcome:
        """Identify a recording: our fingerprints, then AcoustID, then its words."""
        if user_id in self._busy:
            raise AlreadySearching
        self._busy.add(user_id)
        try:
            async with self._audio_slots:
                outcome = await self._identify(path, workdir)
        finally:
            self._busy.discard(user_id)
        return await self._finish(outcome)

    async def _identify(self, path: Path, workdir: Path) -> SearchOutcome:
        samples = await audio_recognition.decode(path, audio_recognition.SAMPLE_RATE)
        if match := await self._recognizer.identify(samples):
            return SearchOutcome([match])

        notes: list[str] = []
        seconds = len(samples) / audio_recognition.SAMPLE_RATE
        if self._acoustid.enabled and seconds >= _FULL_TRACK_SECONDS:
            try:
                if found := await self._acoustid.identify(path, workdir):
                    return SearchOutcome(found)
            except ProviderUnavailable as error:
                log.info("AcoustID skipped: %s", error)
                notes.append(ONLINE_UNAVAILABLE)

        if self._transcriber.enabled:
            speech = await audio_recognition.decode(
                path, transcription.SAMPLE_RATE, transcription.MAX_SECONDS
            )
            heard = await self._transcriber.transcribe(speech)
            if len(normalize_lyrics(heard).split()) >= MIN_WORDS:
                by_words = await self._by_words(heard)
                # Transcripts of singing can be nonsense: no weak guesses from them.
                solid = [c for c in by_words.candidates if c.strength > Strength.WEAK]
                return SearchOutcome(solid, notes + by_words.notes, heard)
        return SearchOutcome(notes=notes)

    async def _by_words(self, text: str) -> SearchOutcome:
        found = await self._lyrics.search(text)
        notes = []
        # A clear library hit needs no online request.
        if self._wikipedia and not any(c.strength is Strength.STRONG for c in found):
            try:
                found += await self._wikipedia.search(text)
            except ProviderUnavailable as error:
                log.info("Wikipedia skipped: %s", error)
                notes.append(ONLINE_UNAVAILABLE)
        return SearchOutcome(found, notes)

    async def _finish(self, outcome: SearchOutcome) -> SearchOutcome:
        ranked = rank(outcome.candidates)
        enriched = await asyncio.gather(*(self._metadata.enrich(c) for c in ranked[:_ENRICHED]))
        return replace(outcome, candidates=list(enriched) + ranked[_ENRICHED:])


def rank(candidates: list[Candidate]) -> list[Candidate]:
    """Best first, without duplicates; weak guesses only when nothing is better."""
    order = sorted(
        candidates,
        key=lambda c: (c.strength, c.source is not Source.WIKIPEDIA, c.confidence or 0),
        reverse=True,
    )
    unique: list[Candidate] = []
    seen: list[tuple[str, str | None]] = []
    for candidate in order:
        title = normalize_lyrics(candidate.title)
        artist = normalize_lyrics(candidate.artist) if candidate.artist else None
        if any(t == title and (a is None or artist is None or a == artist) for t, a in seen):
            continue
        seen.append((title, artist))
        unique.append(candidate)
    solid = [c for c in unique if c.strength > Strength.WEAK]
    return (solid or unique)[:MAX_RESULTS]
