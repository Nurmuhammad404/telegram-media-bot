"""Runs the real yt-dlp with the production options against a local web server.

Extraction from the social networks is replaced by a prepared info file, so
these tests check our flags and file handling without touching the internet.
"""

import functools
import json
import shutil
import subprocess
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest

from bot.models import Platform
from bot.services.downloader.extractor import MediaKind, YtDlpExtractor
from bot.utils import errors

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg is not installed")


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    root = tmp_path_factory.mktemp("site")
    ffmpeg = ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i"]
    subprocess.run(
        [*ffmpeg, "testsrc=size=320x240:rate=10:duration=2", "-pix_fmt", "yuv420p",
         str(root / "clip.mp4")],
        check=True,
    )  # fmt: skip
    subprocess.run(
        [*ffmpeg, "testsrc=size=320x240", "-frames:v", "1", str(root / "photo.jpg")], check=True
    )
    handler = functools.partial(SimpleHTTPRequestHandler, directory=str(root))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def video_info(server, **extra):
    return {
        "id": "v",
        "title": "v",
        "extractor": "youtube",
        "extractor_key": "Youtube",
        "webpage_url": server,
        "duration": 2,
        "formats": [{"format_id": "1", "url": f"{server}/clip.mp4", "ext": "mp4"}],
    } | extra


def photo_info(server, name="p"):
    return {
        "id": name,
        "title": name,
        "extractor": "Instagram",
        "extractor_key": "Instagram",
        "webpage_url": server,
        "formats": [],
        "thumbnails": [{"url": f"{server}/photo.jpg"}],
    }


async def extract(tmp_path, platform, info, *, max_file_size=5_000_000, max_duration=60):
    extractor = YtDlpExtractor(
        max_file_size=max_file_size, max_duration=max_duration, timeout=60
    )
    info_file = tmp_path / "info.json"
    info_file.write_text(json.dumps(info))
    workdir = tmp_path / "work"
    workdir.mkdir()
    command = extractor.build_command(platform, workdir) + [
        "--no-clean-info-json", "--load-info-json", str(info_file)
    ]  # fmt: skip
    returncode, output = await extractor._run(command, workdir)
    return extractor.interpret(platform, workdir, returncode, output)


async def test_video(server, tmp_path):
    (item,) = await extract(tmp_path, Platform.YOUTUBE, video_info(server))
    assert item.kind is MediaKind.VIDEO and item.size > 0


async def test_instagram_video_sends_no_thumbnail(server, tmp_path):
    info = video_info(server, thumbnails=[{"url": f"{server}/photo.jpg"}])
    (item,) = await extract(tmp_path, Platform.INSTAGRAM, info)
    assert item.kind is MediaKind.VIDEO


async def test_instagram_photo(server, tmp_path):
    (item,) = await extract(tmp_path, Platform.INSTAGRAM, photo_info(server))
    assert item.kind is MediaKind.PHOTO


async def test_instagram_carousel(server, tmp_path):
    info = {
        "_type": "playlist",
        "id": "c",
        "title": "c",
        "extractor": "Instagram",
        "extractor_key": "Instagram",
        "webpage_url": server,
        "entries": [photo_info(server, "a"), video_info(server, id="b")],
    }
    items = await extract(tmp_path, Platform.INSTAGRAM, info)
    assert [i.kind for i in items] == [MediaKind.PHOTO, MediaKind.VIDEO]


async def test_instagram_failed_video_is_not_replaced_by_its_thumbnail(server, tmp_path):
    info = video_info(server, thumbnails=[{"url": f"{server}/photo.jpg"}])
    info["formats"][0]["url"] = f"{server}/missing.mp4"
    with pytest.raises(errors.DownloadError):
        await extract(tmp_path, Platform.INSTAGRAM, info)


async def test_too_large(server, tmp_path):
    with pytest.raises(errors.MediaTooLarge):
        await extract(tmp_path, Platform.YOUTUBE, video_info(server), max_file_size=1000)


async def test_too_large_instagram_video_is_not_replaced_by_its_thumbnail(server, tmp_path):
    info = video_info(server, thumbnails=[{"url": f"{server}/photo.jpg"}])
    with pytest.raises(errors.MediaTooLarge):
        await extract(tmp_path, Platform.INSTAGRAM, info, max_file_size=3000)


@pytest.mark.parametrize("extra", [{"duration": 500}, {"is_live": True}])
async def test_long_and_live_videos_are_rejected(server, tmp_path, extra):
    with pytest.raises(errors.MediaRejected):
        await extract(tmp_path, Platform.YOUTUBE, video_info(server, **extra))


async def test_timeout_kills_the_process(tmp_path):
    extractor = YtDlpExtractor(max_file_size=1000, max_duration=60, timeout=0.5)
    with pytest.raises(errors.DownloadTimeout):
        await extractor._run(["sleep", "30"], tmp_path)


async def test_oversized_download_is_stopped_while_running(tmp_path):
    extractor = YtDlpExtractor(max_file_size=1000, max_duration=60, timeout=10)
    script = "head -c 100000 /dev/zero > big.part; sleep 30"
    with pytest.raises(errors.MediaTooLarge):
        await extractor._run(["sh", "-c", script], tmp_path)


async def test_child_process_gets_no_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "secret")
    monkeypatch.setenv("DATABASE_URL", "secret")
    extractor = YtDlpExtractor(max_file_size=1000, max_duration=60, timeout=5)
    _, output = await extractor._run(["env"], tmp_path)
    assert "secret" not in output and "PATH=" in output
