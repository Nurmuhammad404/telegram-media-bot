"""Music services. Online APIs are replaced by a mock transport; audio is real."""

import shutil
import subprocess
import wave
from urllib.parse import parse_qs

import httpx
import numpy as np
import pytest
from sqlalchemy import func, select

from bot.models import AudioHash
from bot.services.music_service import audio_recognition, music_matcher
from bot.services.music_service.api_client import ApiClient, Limiter, ProviderUnavailable
from bot.services.music_service.audio_recognition import (
    AcoustIdRecognizer,
    LocalRecognizer,
    UnreadableAudio,
)
from bot.services.music_service.fingerprint import SAMPLE_RATE, fingerprint
from bot.services.music_service.library import DuplicateSong, SongNotFound, SongService
from bot.services.music_service.lyrics_search import LocalLyricsSearch, WikipediaSearch
from bot.services.music_service.music_matcher import MusicService, rank
from bot.services.music_service.music_metadata import (
    MetadataService,
    spotify_link,
    youtube_link,
)
from bot.services.music_service.transcription import Transcriber
from bot.services.music_service.types import Candidate, Source, Strength
from bot.utils import errors

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg is not installed")

GRACE = (
    "Amazing grace, how sweet the sound that saved a wretch like me. "
    "I once was lost, but now am found, was blind, but now I see."
)
STAR = "Twinkle, twinkle, little star, how I wonder what you are. Up above the world so high."


def client(handler, **kwargs) -> ApiClient:
    return ApiClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)), **kwargs)


def offline(request):
    raise httpx.ConnectError("offline")


def wiki_page(title, description, index=1):
    return {"title": title, "description": description, "index": index}


def wiki_body(*pages, suggestion=None):
    query = {"pages": {str(i): p for i, p in enumerate(pages)}}
    if suggestion:
        query["searchinfo"] = {"suggestion": suggestion}
    return {"batchcomplete": "", "query": query}


def make_song(seed: int, seconds: float = 40) -> np.ndarray:
    """Random three-voice "music": distinct per seed, rich in spectral peaks."""
    rng = np.random.default_rng(seed)
    note = int(SAMPLE_RATE * 0.2)
    time = np.arange(note) / SAMPLE_RATE
    envelope = np.exp(-6 * time)
    notes = []
    for _ in range(int(seconds / 0.2)):
        chord = sum(
            np.sin(2 * np.pi * f * h * time) / h
            for f in rng.uniform(150, 1500, size=3)
            for h in (1, 2, 3)
        )
        notes.append(chord * envelope)
    audio = np.concatenate(notes).astype(np.float32)
    return audio / np.abs(audio).max() * 0.8


def noisy(samples: np.ndarray, level: float = 0.05) -> np.ndarray:
    noise = np.random.default_rng(99).normal(0, level, len(samples))
    return (samples + noise).astype(np.float32)


def write_wav(path, samples):
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(SAMPLE_RATE)
        file.writeframes((np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes())
    return path


def voice_message(tmp_path, samples):
    """Encode like a Telegram voice message: Opus at a low bitrate."""
    source = write_wav(tmp_path / "clip.wav", samples)
    target = tmp_path / "voice.ogg"
    command = ["ffmpeg", "-v", "error", "-y", "-i", str(source), "-c:a", "libopus"]
    subprocess.run([*command, "-b:a", "24k", str(target)], check=True)
    return target


# --- lyrics ---


async def add_lyrics_songs(database) -> SongService:
    songs = SongService(database)
    await songs.add(title="Amazing Grace", artist="Traditional", lyrics=GRACE)
    await songs.add(title="Twinkle Twinkle", artist="Jane Taylor", lyrics=STAR)
    return songs


@pytest.mark.parametrize(
    "query",
    [
        "Amazing grace, how sweet the sound",
        "amazing grase how swet the sond that savd a wreth",  # misspelled
        "once was lost but now am found",  # from the middle
        "was blind but now i see",
        GRACE + " and some extra words the singer added",
    ],
)
async def test_approximate_lyrics(database, query):
    await add_lyrics_songs(database)
    results = await LocalLyricsSearch(database).search(query)
    assert results[0].title == "Amazing Grace"
    assert results[0].confidence >= 80


@pytest.mark.parametrize(
    "query", ["the quarterly report is due on friday morning", "i love you", "star", ""]
)
async def test_unrelated_or_tiny_queries_match_nothing(database, query):
    await add_lyrics_songs(database)
    assert await LocalLyricsSearch(database).search(query) == []


async def test_wikipedia_keeps_songs_and_reads_the_artist():
    pages = wiki_body(
        wiki_page("The Sound of Silence", "1964 song recorded by Simon & Garfunkel"),
        wiki_page("Popeye", "Comic and cartoon character", 2),
        wiki_page("Firework (song)", "2010 single by Katy Perry", 3),
    )
    search = WikipediaSearch(client(lambda request: httpx.Response(200, json=pages)))
    results = await search.search("hello darkness my old friend")
    assert [(c.title, c.artist) for c in results] == [
        ("The Sound of Silence", "Simon & Garfunkel"),
        ("Firework", "Katy Perry"),
    ]
    assert results[0].strength is Strength.LIKELY
    assert results[0].article_url.endswith("/The_Sound_of_Silence")


async def test_wikipedia_falls_back_to_fuzzy_words_for_misspellings():
    asked = []

    def handler(request):
        text = request.url.params["gsrsearch"]
        asked.append(text)
        if "frend~" not in text:
            return httpx.Response(200, json={"batchcomplete": ""})
        page = wiki_page("The Sound of Silence", "1964 song by simon & Garfunkel")
        return httpx.Response(200, json=wiki_body(page))

    (found,) = await WikipediaSearch(client(handler)).search("helo darknes my old frend")
    assert (found.title, found.artist) == ("The Sound of Silence", "Simon & Garfunkel")
    assert found.strength is Strength.WEAK  # a tolerant match is only a guess
    assert len(asked) == 3


async def test_server_asking_to_slow_down_is_respected():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(429, headers={"retry-after": "30"})

    search = WikipediaSearch(client(handler))
    for query in ("one two three", "four five six"):
        with pytest.raises(ProviderUnavailable):
            await search.search(query)
    assert len(calls) == 1


async def test_limiter_refuses_rather_than_exceed():
    limiter = Limiter(2, 60)
    await limiter.acquire()
    await limiter.acquire()
    with pytest.raises(ProviderUnavailable):
        await limiter.acquire()


# --- metadata and ranking ---


def candidate(title="Imagine", artist="John Lennon", **extra):
    values = {"source": Source.WIKIPEDIA, "strength": Strength.LIKELY, "reason": "r"}
    return Candidate(title=title, artist=artist, **(values | extra))


async def test_apple_adds_album_only_for_the_same_artist():
    tracks = [
        {"trackName": "Imagine", "artistName": "Some Cover Band", "trackViewUrl": "cover"},
        {
            "trackName": "Imagine (Remastered)",
            "artistName": "John Lennon",
            "collectionName": "Imagine",
            "trackViewUrl": "https://music.apple.com/x",
        },
    ]
    service = MetadataService(client(lambda r: httpx.Response(200, json={"results": tracks})))
    found = await service.enrich(candidate())
    assert (found.album, found.store_url) == ("Imagine", "https://music.apple.com/x")
    assert (await service.enrich(candidate(artist="Nobody Else"))).store_url is None
    assert (await service.enrich(candidate(artist=None))).store_url is None


async def test_musicbrainz_is_used_only_with_contact_details():
    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        if request.url.host == "itunes.apple.com":
            return httpx.Response(200, json={"results": []})
        release = {"title": "Imagine", "release-group": {"primary-type": "Album"}}
        return httpx.Response(200, json={"recordings": [{"releases": [release]}]})

    assert (await MetadataService(client(handler)).enrich(candidate())).album is None
    assert "musicbrainz.org" not in hosts
    identified = MetadataService(client(handler, contact="https://example.org"))
    assert (await identified.enrich(candidate())).album == "Imagine"


async def test_metadata_failure_keeps_the_result():
    assert await MetadataService(client(offline)).enrich(candidate()) == candidate()


def test_traditional_credit_is_left_out_of_links():
    link = youtube_link("Amazing Grace", "Traditional (words: John Newton, 1779)")
    assert link.endswith("search_query=Amazing+Grace")


async def test_library_album_is_not_guessed_from_apple():
    track = {"trackName": "Imagine", "artistName": "John Lennon", "collectionName": "Hits"}
    service = MetadataService(client(lambda r: httpx.Response(200, json={"results": [track]})))
    found = await service.enrich(candidate(source=Source.FINGERPRINT))
    assert found.album is None


def test_links_are_encoded():
    assert youtube_link("A&B", "C D") == "https://www.youtube.com/results?search_query=C+D+A%26B"
    assert spotify_link("A/B", None) == "https://open.spotify.com/search/A%2FB"


def test_rank_removes_duplicates_and_weak_guesses():
    library = candidate(source=Source.LIBRARY_LYRICS, strength=Strength.STRONG, confidence=95)
    weak = candidate(title="Other", strength=Strength.WEAK)
    assert rank([weak, candidate(), library]) == [library]
    assert rank([weak]) == [weak]


# --- reference library and fingerprinting ---


@needs_ffmpeg
async def test_library_identifies_a_noisy_voice_clip(database, tmp_path):
    songs, recognizer = SongService(database), LocalRecognizer(database)
    for seed in (1, 2, 3):
        track = await songs.fingerprint_file(write_wav(tmp_path / f"{seed}.wav", make_song(seed)))
        await songs.add(title=f"Song {seed}", artist="Band", track=track)

    clip = noisy(make_song(2)[SAMPLE_RATE * 13 : SAMPLE_RATE * 21])
    path = voice_message(tmp_path, clip)
    found = await recognizer.identify(await audio_recognition.decode(path, SAMPLE_RATE))
    assert (found.title, found.strength) == ("Song 2", Strength.STRONG)

    stranger = noisy(make_song(50)[: SAMPLE_RATE * 8])
    assert await recognizer.identify(stranger) is None


def test_silence_has_no_fingerprint():
    assert fingerprint(np.zeros(SAMPLE_RATE * 5, dtype=np.float32)) == []


@needs_ffmpeg
async def test_duplicate_and_delete(database, tmp_path):
    songs = SongService(database)
    track = await songs.fingerprint_file(write_wav(tmp_path / "a.wav", make_song(1)))
    song = await songs.add(title="One", artist="Band", track=track)
    with pytest.raises(DuplicateSong):
        await songs.add(title=" one ", artist="BAND", lyrics=GRACE)
    await songs.delete(song.id)
    async with database.transaction() as session:
        assert await session.scalar(select(func.count()).select_from(AudioHash)) == 0
    with pytest.raises(SongNotFound):
        await songs.get(song.id)
    with pytest.raises(errors.ValidationError):
        await songs.add(title="Empty", artist="Band")


@needs_ffmpeg
@pytest.mark.parametrize(
    "content",
    [
        b"this is not audio",
        # A playlist must not make FFmpeg open other files.
        b"#EXTM3U\n#EXT-X-TARGETDURATION:10\n#EXTINF:10,\n{secret}\n#EXT-X-ENDLIST\n",
        b"ffconcat version 1.0\nfile '{secret}'\n",
    ],
)
async def test_hostile_uploads_are_refused(tmp_path, content):
    secret = write_wav(tmp_path / "secret.wav", make_song(1, 5))
    upload = tmp_path / "upload"
    upload.write_bytes(content.replace(b"{secret}", str(secret).encode()))
    with pytest.raises(UnreadableAudio):
        await audio_recognition.decode(upload, SAMPLE_RATE)


# --- AcoustID ---

ACOUSTID_REPLY = {
    "status": "ok",
    "results": [
        {"score": 0.3, "recordings": [{"title": "Low", "artists": [{"name": "x"}]}]},
        {
            "score": 0.97,
            "recordings": [
                {
                    "title": "Imagine",
                    "artists": [{"name": "John Lennon"}],
                    "releasegroups": [
                        {"title": "Hits", "type": "Album", "secondarytypes": ["Compilation"]},
                        {"title": "Imagine", "type": "Album"},
                    ],
                }
            ],
        },
    ],
}


@pytest.mark.skipif(not shutil.which("fpcalc"), reason="Chromaprint is not installed")
async def test_acoustid_request_and_reply(tmp_path):
    sent = {}

    def handler(request):
        sent.update({k: v[0] for k, v in parse_qs(request.content.decode()).items()})
        return httpx.Response(200, json=ACOUSTID_REPLY)

    recognizer = AcoustIdRecognizer(client(handler), app_key="app", user_key="me")
    (found,) = await recognizer.identify(write_wav(tmp_path / "a.wav", make_song(1)), tmp_path)
    assert (found.title, found.artist, found.album, found.confidence) == (
        "Imagine",
        "John Lennon",
        "Imagine",
        97,
    )
    assert (sent["client"], sent["user"], sent["duration"]) == ("app", "me", "40")
    assert len(sent["fingerprint"]) > 100


@pytest.mark.skipif(not shutil.which("fpcalc"), reason="Chromaprint is not installed")
async def test_acoustid_error_is_not_a_result(tmp_path):
    reply = {"status": "error", "error": {"code": 4, "message": "invalid API key"}}
    api = client(lambda r: httpx.Response(400, json=reply))
    recognizer = AcoustIdRecognizer(api, app_key="bad", user_key="")
    with pytest.raises(ProviderUnavailable, match="invalid API key"):
        await recognizer.identify(write_wav(tmp_path / "a.wav", make_song(1)), tmp_path)


def test_acoustid_is_off_without_a_key():
    assert not AcoustIdRecognizer(client(offline), app_key="", user_key="").enabled


# --- the whole search ---


class FakeTranscriber(Transcriber):
    def __init__(self, text: str) -> None:
        super().__init__("base")
        self.text = text

    async def transcribe(self, samples):
        return self.text


def service(database, *, handler=offline, heard=None) -> MusicService:
    api = client(handler)
    return MusicService(
        lyrics=LocalLyricsSearch(database),
        wikipedia=WikipediaSearch(api),
        recognizer=LocalRecognizer(database),
        acoustid=AcoustIdRecognizer(api, app_key="", user_key=""),
        transcriber=FakeTranscriber(heard) if heard is not None else Transcriber("off"),
        metadata=MetadataService(api),
    )


async def test_offline_search_still_uses_the_library_and_says_so(database):
    await add_lyrics_songs(database)
    outcome = await service(database).search_lyrics("how sweet the sound that")
    assert outcome.candidates[0].title == "Amazing Grace"
    nothing = await service(database).search_lyrics("completely unrelated business text here")
    assert nothing.candidates == []
    assert nothing.notes == [music_matcher.ONLINE_UNAVAILABLE]


async def test_clear_library_hit_skips_online_search(database):
    await add_lyrics_songs(database)
    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        return httpx.Response(200, json={"results": []})

    await service(database, handler=handler).search_lyrics(GRACE)
    assert "en.wikipedia.org" not in hosts


async def test_too_few_words(database):
    with pytest.raises(errors.ValidationError):
        await service(database).search_lyrics("hello there")


@needs_ffmpeg
async def test_unknown_recording_falls_back_to_its_words(database, tmp_path):
    await add_lyrics_songs(database)
    path = voice_message(tmp_path, make_song(7, 6))
    heard = "amazing grace how sweet the sound"
    outcome = await service(database, heard=heard).identify(1, path, tmp_path)
    assert outcome.heard == heard
    assert outcome.candidates[0].title == "Amazing Grace"
    silent = await service(database, heard="").identify(1, path, tmp_path)
    assert silent.candidates == [] and silent.heard is None


@needs_ffmpeg
async def test_misheard_words_do_not_produce_weak_guesses(database, tmp_path):
    def handler(request):
        if "~" not in request.url.params.get("gsrsearch", ""):
            return httpx.Response(200, json={"batchcomplete": ""})
        return httpx.Response(200, json=wiki_body(wiki_page("Noise (song)", "2001 song by X")))

    path = voice_message(tmp_path, make_song(7, 6))
    music = service(database, handler=handler, heard="mumbled words nobody said")
    outcome = await music.identify(1, path, tmp_path)
    assert outcome.candidates == [] and outcome.heard
