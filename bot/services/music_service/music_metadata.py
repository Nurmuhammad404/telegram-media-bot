"""Album names and listening links."""

import logging
import re
from dataclasses import replace
from urllib.parse import quote, quote_plus

from rapidfuzz import fuzz

from bot.services.music_service.api_client import ApiClient, Limiter, ProviderUnavailable
from bot.services.music_service.types import Candidate, Source

log = logging.getLogger(__name__)

APPLE_SEARCH = "https://itunes.apple.com/search"
MUSICBRAINZ_RECORDING = "https://musicbrainz.org/ws/2/recording"
_MATCH = 80
_VERSION_NOTE = re.compile(r"\s*[(\[].*?[)\]]|\s+-\s+.*$")


def youtube_link(title: str, artist: str | None) -> str:
    return f"https://www.youtube.com/results?search_query={quote_plus(_terms(title, artist))}"


def spotify_link(title: str, artist: str | None) -> str:
    return f"https://open.spotify.com/search/{quote(_terms(title, artist), safe='')}"


def apple_search_link(title: str, artist: str | None) -> str:
    return f"https://music.apple.com/us/search?term={quote_plus(_terms(title, artist))}"


def performer(artist: str | None) -> str | None:
    """The searchable part of a credit: "Traditional (words: ...)" names nobody."""
    name = re.sub(r"\s*\(.*?\)", "", artist or "").strip()
    return None if name.casefold() in ("", "traditional", "unknown") else name


def _terms(title: str, artist: str | None) -> str:
    name = performer(artist)
    return f"{name} {title}" if name else title


def _same(wanted: str, found: str) -> bool:
    plain = _VERSION_NOTE.sub("", found)
    return fuzz.token_set_ratio(wanted.casefold(), plain.casefold()) >= _MATCH


class MetadataService:
    def __init__(self, client: ApiClient) -> None:
        self._client = client
        self._apple = Limiter(18, 60)  # Apple allows about 20 a minute
        self._musicbrainz = Limiter(1, 1.1, max_wait=3)

    async def enrich(self, candidate: Candidate) -> Candidate:
        """Add album and store link where a confident match exists. Never fails."""
        artist = performer(candidate.artist)
        if not artist:
            return candidate  # a title alone would often pick someone's cover
        # For library songs the admin's album is authoritative, even when empty.
        from_library = candidate.source in (Source.LIBRARY_LYRICS, Source.FINGERPRINT)
        try:
            if track := await self._apple_track(candidate.title, artist):
                album = None if from_library else track.get("collectionName")
                return replace(
                    candidate,
                    album=candidate.album or album,
                    store_url=track.get("trackViewUrl"),
                )
        except ProviderUnavailable as error:
            log.info("Apple search skipped: %s", error)
        if from_library or candidate.album or not self._client.contact:
            return candidate  # MusicBrainz requires contact details
        try:
            album = await self._musicbrainz_album(candidate.title, artist)
        except ProviderUnavailable as error:
            log.info("MusicBrainz skipped: %s", error)
            return candidate
        return replace(candidate, album=album)

    async def _apple_track(self, title: str, artist: str) -> dict | None:
        body = await self._client.json(
            APPLE_SEARCH,
            self._apple,
            params={"term": f"{artist} {title}", "entity": "song", "limit": 8},
        )
        for track in body.get("results", []):
            if _same(title, track.get("trackName", "")) and _same(
                artist, track.get("artistName", "")
            ):
                return track
        return None

    async def _musicbrainz_album(self, title: str, artist: str) -> str | None:
        def phrase(value: str) -> str:
            return '"' + value.replace("\\", " ").replace('"', " ") + '"'

        body = await self._client.json(
            MUSICBRAINZ_RECORDING,
            self._musicbrainz,
            params={
                "query": f"recording:{phrase(title)} AND artist:{phrase(artist)}",
                "fmt": "json",
                "limit": 5,
            },
        )
        for recording in body.get("recordings", []):
            for release in recording.get("releases", []):
                group = release.get("release-group", {})
                if group.get("primary-type") == "Album" and not group.get("secondary-types"):
                    return release.get("title")
        return None
