"""Drives the real application; only Telegram's HTTP transport and yt-dlp are faked."""

import asyncio
import itertools
import json
import shutil
import time

import httpx
import pytest
from telegram import Update
from telegram.request import BaseRequest

from bot.app import build_application
from bot.context import SERVICES_KEY
from bot.handlers import common
from bot.models import FileType
from bot.services.downloader.extractor import MediaFile, MediaKind
from bot.services.movies import MovieFile
from bot.utils import errors

from .conftest import OWNER_ID, USER_ID
from .test_music import GRACE, make_song, noisy, voice_message


class FakeTelegram(BaseRequest):
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.files: dict[str, bytes] = {}  # what users "uploaded", by file_id
        self._ids = itertools.count(100)

    @property
    def read_timeout(self):
        return 5

    async def initialize(self) -> None:
        pass

    async def shutdown(self) -> None:
        pass

    async def do_request(self, url, method, request_data=None, **timeouts):
        name = url.rsplit("/", 1)[1]
        if "/file/bot" in url:
            return 200, self.files[name]
        params = request_data.parameters if request_data else {}
        self.calls.append((name, params))
        return 200, json.dumps({"ok": True, "result": self._result(name, params)}).encode()

    def _result(self, name, params):
        if name == "getMe":
            return {"id": 1, "is_bot": True, "first_name": "Bot", "username": "test_bot"}
        if name == "getFile":
            file_id = params["file_id"]
            return {"file_id": file_id, "file_unique_id": file_id, "file_path": file_id}
        if not name.startswith(("send", "edit")) or name == "sendChatAction":
            return True
        message = {
            "message_id": next(self._ids),
            "date": int(time.time()),
            "chat": {"id": int(params.get("chat_id", 0)), "type": "private"},
        }
        file = {"file_id": "uploaded", "file_unique_id": "u", "file_size": 4}
        if name == "sendVideo":
            message["video"] = file | {"width": 1, "height": 1, "duration": 1}
        if name == "sendDocument":
            message["document"] = file
        return message

    def sent(self, name="sendMessage"):
        return [params for method, params in self.calls if method == name]

    def texts(self):
        return [p["text"] for m, p in self.calls if m in ("sendMessage", "editMessageText")]

    def buttons(self):
        for _, params in reversed(self.calls):
            markup = params.get("reply_markup")
            if markup:
                return [b["callback_data"] for row in markup["inline_keyboard"] for b in row]
        return []


class FakeExtractor:
    error: Exception | None = None

    async def extract(self, media, workdir):
        if self.error:
            raise self.error
        path = workdir / "01.mp4"
        path.write_bytes(b"data")
        return [MediaFile(path, MediaKind.VIDEO, 4)]


class Chat:
    """Sends updates into the application as a given user."""

    def __init__(self, application, telegram, extractor):
        self.application = application
        self.telegram = telegram
        self.extractor = extractor
        self.services = application.bot_data[SERVICES_KEY]
        self._ids = itertools.count(1)

    async def say(self, user, text=None, *, chat_type="private", **message):
        if text is not None:
            message["text"] = text
            if text.startswith("/"):
                length = len(text.split()[0])
                message["entities"] = [{"type": "bot_command", "offset": 0, "length": length}]
        await self._process({"message": self._message(user, chat_type) | message})

    async def press(self, user, data):
        await self._process(
            {
                "callback_query": {
                    "id": str(next(self._ids)),
                    "from": self._user(user),
                    "chat_instance": "c",
                    "data": data,
                    "message": self._message(user, "private") | {"text": "menu"},
                }
            }
        )

    def _user(self, user):
        return {"id": user, "is_bot": False, "first_name": "Person"}

    def _message(self, user, chat_type):
        return {
            "message_id": next(self._ids),
            "date": int(time.time()),
            "chat": {"id": user, "type": chat_type},
            "from": self._user(user),
        }

    async def _process(self, data):
        self.telegram.calls.clear()
        update = Update.de_json({"update_id": next(self._ids)} | data, self.application.bot)
        before = asyncio.all_tasks()
        await self.application.process_update(update)
        # Downloads run as background tasks (block=False).
        await asyncio.gather(*(asyncio.all_tasks() - before), return_exceptions=True)


def online_services(request):
    """Stands in for Wikipedia and Apple."""
    if request.url.host == "en.wikipedia.org":
        page = {"title": "Imagine (song)", "description": "1971 single by John Lennon"}
        return httpx.Response(200, json={"query": {"pages": {"1": page}}})
    return httpx.Response(200, json={"results": []})


@pytest.fixture
async def chat(settings, database):
    telegram, extractor = FakeTelegram(), FakeExtractor()
    http = httpx.AsyncClient(transport=httpx.MockTransport(online_services))
    application = build_application(settings, request=telegram, extractor=extractor, http=http)
    await application.initialize()
    await application.post_init(application)
    yield Chat(application, telegram, extractor)
    await application.shutdown()
    await application.post_shutdown(application)


def video(unique="v1"):
    return {
        "video": {
            "file_id": f"file-{unique}",
            "file_unique_id": unique,
            "width": 1,
            "height": 1,
            "duration": 1,
        }
    }


async def add_movie(chat, code="101", title="Interstellar", unique="v1"):
    await chat.say(OWNER_ID, **video(unique))
    await chat.say(OWNER_ID, code)
    await chat.say(OWNER_ID, title)
    await chat.press(OWNER_ID, "flow:skip")
    await chat.press(OWNER_ID, "flow:cat:0")
    await chat.press(OWNER_ID, "flow:save")


async def test_start_shows_welcome(chat):
    await chat.say(USER_ID, "/start")
    assert chat.telegram.texts() == [common.WELCOME]


async def test_group_chats_are_ignored(chat):
    await chat.say(USER_ID, "/start", chat_type="group")
    assert chat.telegram.calls == []


async def test_admin_adds_movie_and_user_receives_it(chat):
    await add_movie(chat)
    await chat.say(USER_ID, "101")
    (sent,) = chat.telegram.sent("sendVideo")
    assert sent["video"] == "file-v1"
    assert "Interstellar" in sent["caption"]


async def test_missing_code(chat):
    await chat.say(USER_ID, "999")
    assert chat.telegram.texts() == ["Movie not found."]


async def test_document_is_sent_as_document(chat):
    document = {"file_id": "doc", "file_unique_id": "d1", "file_name": "a.mkv"}
    await chat.say(OWNER_ID, "/add")
    await chat.say(OWNER_ID, document=document)
    await chat.say(OWNER_ID, "5")
    await chat.say(OWNER_ID, "Title")
    await chat.say(OWNER_ID, "A description")
    await chat.press(OWNER_ID, "flow:cat:0")
    await chat.press(OWNER_ID, "flow:save")
    await chat.say(USER_ID, "5")
    assert chat.telegram.sent("sendDocument")[0]["document"] == "doc"


async def test_invalid_code_keeps_the_step(chat):
    await chat.say(OWNER_ID, **video())
    await chat.say(OWNER_ID, "not a number")
    assert "must be a number" in chat.telegram.texts()[0]
    await chat.say(OWNER_ID, "55")
    assert "send the title" in chat.telegram.texts()[0]


@pytest.mark.parametrize("command", ["/admin", "/add", "/stats", "/delete 101", "/addadmin 5"])
async def test_users_cannot_run_admin_commands(chat, command):
    await add_movie(chat)
    await chat.say(USER_ID, command)
    assert chat.telegram.texts() == [common.UNKNOWN]
    assert await chat.services.movies.get(101)


@pytest.mark.parametrize(
    "data", ["adm:delok:101", "adm:add", "adm:list:1", "adm:ef:title:101", "adm:stats"]
)
async def test_forged_admin_buttons_are_refused(chat, data):
    await add_movie(chat)
    await chat.press(USER_ID, data)
    assert chat.telegram.texts() == [common.UNKNOWN]
    assert await chat.services.movies.get(101)


async def test_user_cannot_add_a_movie_by_sending_video(chat):
    await chat.say(USER_ID, **video("x"))
    assert chat.telegram.texts() == [common.FALLBACK]
    assert (await chat.services.movies.browse(1)).total_items == 0


async def test_code_taken_while_adding_can_be_changed(chat):
    await chat.say(OWNER_ID, **video())
    await chat.say(OWNER_ID, "7")
    await chat.say(OWNER_ID, "Mine")
    await chat.press(OWNER_ID, "flow:skip")
    await chat.press(OWNER_ID, "flow:cat:0")
    other = MovieFile("f", "other", FileType.VIDEO)
    await chat.services.movies.create(code=7, title="Theirs", file=other)
    await chat.press(OWNER_ID, "flow:save")
    assert "Send another code" in chat.telegram.texts()[0]
    await chat.say(OWNER_ID, "8")
    await chat.press(OWNER_ID, "flow:save")
    assert (await chat.services.movies.get(8)).title == "Mine"


async def test_edit_and_delete(chat):
    await add_movie(chat)
    await chat.press(OWNER_ID, "adm:ef:title:101")
    await chat.say(OWNER_ID, "Renamed")
    assert (await chat.services.movies.get(101)).title == "Renamed"
    await chat.press(OWNER_ID, "adm:ef:code:101")
    await chat.say(OWNER_ID, "202")
    await chat.press(OWNER_ID, "adm:del:202")
    await chat.press(OWNER_ID, "adm:delok:202")
    await chat.say(USER_ID, "202")
    assert chat.telegram.texts() == ["Movie not found."]


async def test_category_management(chat):
    await chat.press(OWNER_ID, "adm:catnew")
    await chat.say(OWNER_ID, "Drama")
    ((category, _),) = await chat.services.categories.list_with_counts()
    await chat.press(OWNER_ID, f"adm:catren:{category.id}")
    await chat.say(OWNER_ID, "Comedy")
    assert (await chat.services.categories.get(category.id)).name == "Comedy"
    await chat.press(OWNER_ID, f"adm:catdelok:{category.id}")
    assert await chat.services.categories.list_with_counts() == []


async def test_choosing_another_action_restarts_the_flow(chat):
    await chat.say(OWNER_ID, "/add")
    await chat.press(OWNER_ID, "adm:catnew")
    await chat.say(OWNER_ID, "Action")
    assert [c.name for c, _ in await chat.services.categories.list_with_counts()] == ["Action"]


async def test_catalog_search_and_pagination(chat):
    for number in range(1, 11):
        await chat.services.movies.create(
            code=number,
            title=f"Film {number}",
            file=MovieFile(f"f{number}", f"u{number}", FileType.VIDEO),
        )
    await chat.say(USER_ID, "/catalog")
    assert "cat:0:2" in chat.telegram.buttons()
    await chat.press(USER_ID, "cat:0:2")
    assert chat.telegram.buttons()[:2] == ["mv:9", "mv:10"]
    await chat.press(USER_ID, "mv:9")
    assert chat.telegram.sent("sendVideo")[0]["video"] == "f9"
    await chat.say(USER_ID, "/search")
    await chat.say(USER_ID, "film 1")
    assert chat.telegram.buttons() == ["mv:1", "mv:10"]


async def test_supported_link_is_downloaded_and_sent(chat):
    await chat.say(USER_ID, "https://youtu.be/jNQXAC9IVRw")
    assert len(chat.telegram.sent("sendVideo")) == 1
    assert chat.telegram.sent("deleteMessage")
    await chat.say(USER_ID, "https://youtu.be/jNQXAC9IVRw")
    assert chat.telegram.sent("sendVideo")[0]["video"] == "uploaded"  # from cache


async def test_unsupported_link(chat):
    await chat.say(USER_ID, "https://example.com/video.mp4")
    assert chat.telegram.texts() == [errors.UnsupportedURL.default_message]


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (errors.PrivateContent(), errors.PrivateContent.default_message),
        (RuntimeError("secret /path"), errors.BotError.default_message),
    ],
)
async def test_download_errors_are_friendly(chat, error, expected):
    chat.extractor.error = error
    await chat.say(USER_ID, "https://youtu.be/jNQXAC9IVRw")
    assert chat.telegram.sent("editMessageText")[0]["text"] == expected


async def test_unexpected_errors_are_hidden(chat, monkeypatch):
    async def boom(*args, **kwargs):
        raise RuntimeError("database password is hunter2")

    monkeypatch.setattr(chat.services.movies, "request", boom)
    await chat.say(USER_ID, "101")
    assert chat.telegram.texts() == [errors.BotError.default_message]


async def test_rate_limit(chat):
    chat.application.bot_data["rate_limiter"].limit = 2
    for _ in range(2):
        await chat.say(USER_ID, "/start")
    await chat.say(USER_ID, "/start")
    assert "Too many requests" in chat.telegram.texts()[0]
    await chat.say(USER_ID, "/start")
    assert chat.telegram.calls == []


# --- music search ---


async def add_song_by_chat(chat, *, lyrics=None, audio=None):
    await chat.say(OWNER_ID, "/addsong")
    await chat.say(OWNER_ID, "Amazing Grace")
    await chat.say(OWNER_ID, "Traditional")
    await chat.press(OWNER_ID, "flow:skip")  # album
    if lyrics:
        await chat.say(OWNER_ID, lyrics)
    else:
        await chat.press(OWNER_ID, "flow:skip")
    if audio:
        await chat.say(OWNER_ID, audio=audio)
    else:
        await chat.press(OWNER_ID, "flow:skip")


def urls(chat):
    markup = chat.telegram.sent("editMessageText")[-1]["reply_markup"]
    return [button["url"] for row in markup["inline_keyboard"] for button in row]


async def test_music_command_and_lyrics_search(chat):
    await add_song_by_chat(chat, lyrics=GRACE)
    await chat.say(USER_ID, "/music")
    assert chat.telegram.texts() == [
        "Send song lyrics or an audio recording to identify the music."
    ]
    await chat.say(USER_ID, "amazing grace how swet the sound")
    result = chat.telegram.sent("editMessageText")[0]["text"]
    assert "1. Amazing Grace — Traditional" in result
    assert urls(chat)[0].startswith("https://www.youtube.com/results?search_query=")


async def test_wikipedia_result_is_labelled(chat):
    await chat.say(USER_ID, "/music")
    await chat.say(USER_ID, "imagine all the people living life in peace")
    result = chat.telegram.sent("editMessageText")[0]["text"]
    assert "Imagine — John Lennon" in result and "guesses" in result
    assert "https://en.wikipedia.org/wiki/Imagine_(song)" in urls(chat)


async def test_text_is_not_a_lyrics_search_outside_music_mode(chat):
    await chat.say(USER_ID, "amazing grace how sweet the sound")
    assert chat.telegram.texts() == [common.FALLBACK]
    await chat.say(USER_ID, "/music")
    await chat.say(USER_ID, "999")  # codes keep working, and end music mode
    assert chat.telegram.texts() == ["Movie not found."]
    await chat.say(USER_ID, "amazing grace how sweet the sound")
    assert chat.telegram.texts() == [common.FALLBACK]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg is not installed")
async def test_track_added_by_admin_is_recognized_from_a_voice_message(chat, tmp_path):
    song = make_song(1)
    path = voice_message(tmp_path, song)
    chat.telegram.files["track"] = path.read_bytes()
    await add_song_by_chat(chat, audio={"file_id": "track", "file_unique_id": "t", "duration": 40})
    assert "Audio recognition: yes" in chat.telegram.texts()[-1]

    clip = voice_message(tmp_path, noisy(song[11025 * 10 : 11025 * 18]))
    chat.telegram.files["clip"] = clip.read_bytes()
    await chat.say(USER_ID, voice={"file_id": "clip", "file_unique_id": "c", "duration": 8})
    result = chat.telegram.sent("editMessageText")[0]["text"]
    assert "Amazing Grace — Traditional" in result and "audio fingerprint" in result


async def test_audio_sent_as_a_file_goes_to_music_search(chat):
    chat.telegram.files["doc"] = b"not really audio"
    document = {"file_id": "doc", "file_unique_id": "d", "mime_type": "audio/mpeg"}
    for user in (USER_ID, OWNER_ID):  # for an admin it must not start a movie upload
        await chat.say(user, document=document)
        assert "couldn't read that audio" in chat.telegram.texts()[-1]


async def test_oversized_audio_is_refused_without_downloading(chat):
    voice = {"file_id": "big", "file_unique_id": "b", "duration": 1, "file_size": 30_000_000}
    await chat.say(USER_ID, voice=voice)
    assert "20 MB" in chat.telegram.texts()[0]
    assert not chat.telegram.sent("getFile")


@pytest.mark.parametrize("command", ["/addsong", "/songs"])
async def test_users_cannot_manage_songs(chat, command):
    await chat.say(USER_ID, command)
    assert chat.telegram.texts() == [common.UNKNOWN]


async def test_forged_song_delete_is_refused(chat):
    await add_song_by_chat(chat, lyrics=GRACE)
    await chat.press(USER_ID, "adm:songdelok:1")
    assert chat.telegram.texts() == [common.UNKNOWN]
    assert (await chat.services.songs.browse(1)).total_items == 1
    await chat.press(OWNER_ID, "adm:songdelok:1")
    assert (await chat.services.songs.browse(1)).total_items == 0


async def test_song_needs_lyrics_or_audio(chat):
    await add_song_by_chat(chat)
    assert "needs lyrics, an audio file, or both" in chat.telegram.texts()[0]
    assert (await chat.services.songs.browse(1)).total_items == 0
