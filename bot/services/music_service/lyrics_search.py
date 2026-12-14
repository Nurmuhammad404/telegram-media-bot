"""Find songs from remembered words: the local library first, then Wikipedia."""

import asyncio
import re
from urllib.parse import quote

from rapidfuzz import fuzz

from bot.database.repositories.songs import SongRepository
from bot.database.session import Database
from bot.services.music_service.api_client import ApiClient, Limiter
from bot.services.music_service.types import Candidate, Source, Strength

MIN_WORDS = 3
MIN_SCORE = 80
STRONG_SCORE = 90
_SHORT_QUERY_WORDS = 5

WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"
_PHRASE_WORDS = 8
_LOOSE_WORDS = 14
_SONG_WORDS = re.compile(r"\b(song|single|hymn|carol|anthem|ballad|standard|recording)\b", re.I)
_ARTIST = re.compile(r"\b(?:by|recorded by)\s+(.+?)(?:,| from | for the |$)")
_TITLE_SUFFIX = re.compile(r"\s*\([^()]*(?:song|recording|single|hymn|carol)\)$", re.I)


def normalize_lyrics(text: str) -> str:
    text = text.casefold().replace("'", "").replace("’", "")
    return " ".join(re.sub(r"[^\w\s]|_", " ", text).split())


def _capitalized(name: str) -> str:
    return name[:1].upper() + name[1:]


class LocalLyricsSearch:
    """Approximate matching over the lyrics stored in the database."""

    def __init__(self, database: Database) -> None:
        self._db = database

    async def search(self, query: str) -> list[Candidate]:
        needle = normalize_lyrics(query)
        if len(needle.split()) < MIN_WORDS:
            return []
        async with self._db.transaction() as session:
            songs = await SongRepository(session).with_lyrics()
        return await asyncio.to_thread(self._rank, needle, songs)

    @staticmethod
    def _rank(needle: str, songs: list) -> list[Candidate]:
        short = len(needle.split()) < _SHORT_QUERY_WORDS
        found = []
        for song in songs:
            lyrics = normalize_lyrics(song.lyrics)
            # partial_ratio aligns the shorter text anywhere inside the longer one.
            score = fuzz.partial_ratio(needle, lyrics, score_cutoff=MIN_SCORE)
            if not score:
                continue
            strong = score >= STRONG_SCORE and not short
            found.append(
                Candidate(
                    title=song.title,
                    artist=song.artist,
                    album=song.album,
                    source=Source.LIBRARY_LYRICS,
                    strength=Strength.STRONG if strong else Strength.LIKELY,
                    reason="matches lyrics in the library",
                    confidence=round(score),
                )
            )
        return sorted(found, key=lambda c: -(c.confidence or 0))[:5]


class WikipediaSearch:
    """Full-text search of song articles, many of which quote famous lines.

    Only page titles and short descriptions are used, never article text.
    """

    def __init__(self, client: ApiClient) -> None:
        self._client = client
        # Wikimedia allows far more requests to clients that give contact details.
        self._limiter = Limiter(100 if client.contact else 9, 60, max_wait=3)

    async def search(self, query: str) -> list[Candidate]:
        words = normalize_lyrics(query).split()
        if len(words) < MIN_WORDS:
            return []
        # Strictest first; each further attempt tolerates more.
        phrase = f'"{" ".join(words[:_PHRASE_WORDS])}"'
        if found := self._candidates(await self._query(phrase), words, quoted=True):
            return found
        loose = " ".join(words[:_LOOSE_WORDS])
        if found := self._candidates(await self._query(loose), words, quoted=False):
            return found
        # "~" lets the search engine match misspelled words.
        fuzzy = " ".join(f"{word}~" for word in words[:_PHRASE_WORDS])
        return self._candidates(await self._query(fuzzy), words, quoted=False)

    async def _query(self, text: str) -> list[dict]:
        body = await self._client.json(
            WIKIPEDIA_API,
            self._limiter,
            params={
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrsearch": f'hastemplate:"Infobox song" {text}',
                "gsrlimit": 5,
                "prop": "description",
            },
        )
        pages = body.get("query", {}).get("pages", {}).values()
        return sorted(pages, key=lambda page: page.get("index", 0))

    @staticmethod
    def _candidates(pages: list[dict], words: list[str], *, quoted: bool) -> list[Candidate]:
        query = " ".join(words)
        found = []
        for page in pages:
            name, description = page.get("title", ""), page.get("description", "")
            if not (_SONG_WORDS.search(description) or _TITLE_SUFFIX.search(name)):
                continue
            title = _TITLE_SUFFIX.sub("", name)
            artist = _ARTIST.search(description)
            in_query = normalize_lyrics(title)
            titled = len(in_query) >= 5 and fuzz.partial_ratio(in_query, query) >= 90
            if titled and len(in_query) <= len(query) + 2:
                strength, reason = Strength.LIKELY, "your words contain the song title"
            elif quoted:
                strength, reason = Strength.LIKELY, "its Wikipedia article quotes your words"
            else:
                strength, reason = Strength.WEAK, "weak guess from Wikipedia"
            url = f"https://en.wikipedia.org/wiki/{quote(name.replace(' ', '_'), safe='()_')}"
            found.append(
                Candidate(
                    title=title,
                    artist=_capitalized(artist.group(1).strip()) if artist else None,
                    source=Source.WIKIPEDIA,
                    strength=strength,
                    reason=reason,
                    article_url=url,
                )
            )
        return sorted(found, key=lambda c: -c.strength)
