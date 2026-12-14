"""Decoding uploaded audio and identifying it."""

import asyncio
import json
import logging
import shutil
from pathlib import Path

import numpy as np

from bot.database.repositories.songs import SongRepository
from bot.database.session import Database
from bot.services.music_service.api_client import ApiClient, Limiter, ProviderUnavailable
from bot.services.music_service.fingerprint import SAMPLE_RATE, best_match, fingerprint
from bot.services.music_service.types import Candidate, Source, Strength
from bot.utils.errors import BotError

log = logging.getLogger(__name__)

ACOUSTID_LOOKUP = "https://api.acoustid.org/v2/lookup"
MAX_SECONDS = 600
_DECODE_TIMEOUT = 90
# Container formats only: playlists and "concat" scripts can point at other files.
_FORMATS = "ogg,mp3,wav,flac,aac,mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,aiff,amr"
_STRONG_ALIGNED = 40
_QUERY_SECONDS = 60  # enough to identify, and bounds the database lookup
_ACOUSTID_MIN_SCORE = 0.5


class UnreadableAudio(BotError):
    code = "unreadable_audio"
    default_message = "I couldn't read that audio. Send a voice message or a common audio file."


async def _run(command: list[str]) -> tuple[int, bytes, bytes]:
    process = await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(_DECODE_TIMEOUT):
            output, errors = await process.communicate()
    except TimeoutError:
        raise UnreadableAudio("That audio took too long to process.") from None
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    return process.returncode or 0, output, errors


async def _ffmpeg(path: Path, output: list[str], seconds: int) -> bytes:
    """Run FFmpeg on an untrusted file with input restrictions."""
    returncode, data, errors = await _run(
        [
            "ffmpeg", "-nostdin", "-v", "error",
            "-protocol_whitelist", "file,pipe",
            "-format_whitelist", _FORMATS,
            "-i", str(path),
            "-t", str(seconds), "-vn", "-ac", "1",
            *output,
        ]  # fmt: skip
    )
    if returncode != 0:
        log.info("FFmpeg rejected an upload: %s", errors.decode(errors="replace")[-300:])
        raise UnreadableAudio
    return data


async def decode(path: Path, rate: int, seconds: int = MAX_SECONDS) -> np.ndarray:
    """Mono float samples at the given rate."""
    data = await _ffmpeg(path, ["-ar", str(rate), "-f", "f32le", "pipe:1"], seconds)
    samples = np.frombuffer(data, dtype=np.float32)
    if len(samples) < rate:
        raise UnreadableAudio("That recording is too short. Send at least a few seconds.")
    return samples


class LocalRecognizer:
    """Matches against fingerprints of the songs admins added."""

    def __init__(self, database: Database) -> None:
        self._db = database

    async def identify(self, samples: np.ndarray) -> Candidate | None:
        """`samples` must be sampled at SAMPLE_RATE."""
        hashes = await asyncio.to_thread(fingerprint, samples[: SAMPLE_RATE * _QUERY_SECONDS])
        if not hashes:
            return None
        async with self._db.transaction() as session:
            songs = SongRepository(session)
            rows = await songs.find_hashes(list({value for value, _ in hashes}))
            match = await asyncio.to_thread(best_match, hashes, rows)
            song = await songs.get(match.song_id) if match else None
        if song is None:
            return None
        strong = match.aligned >= _STRONG_ALIGNED
        return Candidate(
            title=song.title,
            artist=song.artist,
            album=song.album,
            source=Source.FINGERPRINT,
            strength=Strength.STRONG if strong else Strength.LIKELY,
            reason=f"audio fingerprint, {match.aligned} matching points",
        )


class AcoustIdRecognizer:
    """Chromaprint + AcoustID. Identifies whole tracks, not snippets."""

    def __init__(self, client: ApiClient, *, app_key: str, user_key: str) -> None:
        self._client = client
        self._app_key = app_key
        self._user_key = user_key
        self._limiter = Limiter(3, 1, max_wait=5)

    @property
    def enabled(self) -> bool:
        return bool(self._app_key) and shutil.which("fpcalc") is not None

    async def identify(self, path: Path, workdir: Path) -> list[Candidate]:
        wav = workdir / "chromaprint.wav"
        # fpcalc only ever sees our own re-encoded copy, not the upload.
        await _ffmpeg(path, ["-ar", "11025", "-f", "wav", str(wav)], MAX_SECONDS)
        returncode, output, _ = await _run(["fpcalc", "-json", "-length", "120", str(wav)])
        if returncode != 0:
            raise ProviderUnavailable("fpcalc failed")
        info = json.loads(output)
        data = {
            "client": self._app_key,
            "duration": int(info["duration"]),
            "fingerprint": info["fingerprint"],
            "meta": "recordings releasegroups",
        }
        if self._user_key:
            data["user"] = self._user_key  # required from 2027
        body = await self._client.json(ACOUSTID_LOOKUP, self._limiter, data=data)
        if body.get("status") != "ok":
            message = body.get("error", {}).get("message", "unknown error")
            log.warning("AcoustID refused the lookup: %s", message)
            raise ProviderUnavailable(message)
        return self._parse(body)

    @staticmethod
    def _parse(body: dict) -> list[Candidate]:
        found: dict[tuple[str, str], Candidate] = {}
        for result in sorted(body.get("results", []), key=lambda r: -r.get("score", 0)):
            score = result.get("score", 0)
            if score < _ACOUSTID_MIN_SCORE:
                continue
            for recording in result.get("recordings", []):
                title = recording.get("title")
                artists = ", ".join(a["name"] for a in recording.get("artists", []))
                if not title or not artists:
                    continue
                album = next(
                    (
                        group.get("title")
                        for group in recording.get("releasegroups", [])
                        if group.get("type") == "Album" and not group.get("secondarytypes")
                    ),
                    None,
                )
                found.setdefault(
                    (title.casefold(), artists.casefold()),
                    Candidate(
                        title=title,
                        artist=artists,
                        album=album,
                        source=Source.ACOUSTID,
                        strength=Strength.STRONG if score >= 0.9 else Strength.LIKELY,
                        reason="AcoustID fingerprint",
                        confidence=round(score * 100),
                    ),
                )
        return list(found.values())[:3]


__all__ = [
    "MAX_SECONDS",
    "SAMPLE_RATE",
    "AcoustIdRecognizer",
    "LocalRecognizer",
    "UnreadableAudio",
    "decode",
]
