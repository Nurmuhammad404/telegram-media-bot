"""Runs yt-dlp as a killable subprocess inside a given working directory."""

import asyncio
import contextlib
import logging
import os
import signal
import sys
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from bot.models.enums import Platform
from bot.services.downloader.url_validator import MediaURL
from bot.utils.errors import (
    ContentUnavailable,
    DownloadError,
    DownloadTimeout,
    LoginRequired,
    MediaRejected,
    MediaTooLarge,
    NoMediaFound,
    PrivateContent,
)

log = logging.getLogger(__name__)

MAX_ITEMS = 10
MAX_PHOTO_SIZE = 10_000_000
_MAX_OUTPUT = 64_000

_EXTRACTORS = {
    Platform.YOUTUBE: "youtube",
    Platform.TIKTOK: "TikTok,vm.tiktok",
    Platform.INSTAGRAM: "Instagram",
}
_VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v"}
_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
_OTHER_VIDEO_SUFFIXES = {".webm", ".mkv"}
_PASSED_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "SSL_CERT_FILE", "SYSTEMROOT")


class MediaKind(StrEnum):
    VIDEO = "video"
    PHOTO = "photo"
    DOCUMENT = "document"


@dataclass(frozen=True)
class MediaFile:
    path: Path
    kind: MediaKind
    size: int


class YtDlpExtractor:
    def __init__(self, *, max_file_size: int, max_duration: int, timeout: float) -> None:
        self.max_file_size = max_file_size
        self.max_duration = max_duration
        self.timeout = timeout

    async def extract(self, media: MediaURL, workdir: Path) -> list[MediaFile]:
        command = self.build_command(media.platform, workdir) + ["--", media.url]
        returncode, output = await self._run(command, workdir)
        return self.interpret(media.platform, workdir, returncode, output)

    def build_command(self, platform: Platform, workdir: Path) -> list[str]:
        limit = self.max_file_size
        command = [
            sys.executable, "-I", "-m", "yt_dlp",
            "--ignore-config",
            "--no-plugin-dirs",
            "--no-remote-components",
            "--use-extractors", _EXTRACTORS[platform],
            "--no-playlist",
            "--playlist-items", f"1:{MAX_ITEMS}",
            "--match-filters", f"!is_live & duration <=? {self.max_duration}",
            "--max-filesize", str(limit),
            "--socket-timeout", "20",
            "--retries", "2",
            "--no-progress",
            "--format", self._format_selector(),
            "--format-sort", "res:720,proto,vcodec:h264,acodec:aac",
            "--merge-output-format", "mp4",
            "--output", str(workdir / "%(playlist_index|1)02d.%(ext)s"),
        ]  # fmt: skip
        if platform is Platform.INSTAGRAM:
            # A photo has no video formats; its full-size image is the "thumbnail".
            command += ["--ignore-no-formats-error", "--write-thumbnail"]
        return command

    def _format_selector(self) -> str:
        """Prefer streams whose exact size is known to fit the upload limit."""
        video = self.max_file_size * 7 // 10  # leaves room for the audio track
        audio = "ba[abr<=?160]"  # skip large surround tracks
        return "/".join(
            [
                f"bv*[filesize<{video}]+{audio}",
                f"b[filesize<{self.max_file_size}]",
                # Sizes unknown (common outside YouTube): checked after download.
                f"bv*[filesize<?{video}][filesize_approx<?{video}]+{audio}",
                "bv*+ba",
                "b",
            ]
        )

    def interpret(
        self, platform: Platform, workdir: Path, returncode: int, output: str
    ) -> list[MediaFile]:
        lowered = output.lower()
        if "larger than max-filesize" in lowered:
            # Checked before looking at files: a thumbnail may already be on disk.
            raise MediaTooLarge
        files = self._collect(platform, workdir)
        photo_only = platform is Platform.INSTAGRAM and files and _only_missing_video(output)
        if returncode != 0 and not photo_only:
            log.warning("yt-dlp failed (%s): %s", returncode, _error_lines(output))
            raise classify_error(output)
        if not files:
            if "does not pass filter" in lowered:
                raise MediaRejected
            log.info("yt-dlp produced no media: %s", _error_lines(output))
            raise NoMediaFound
        if any(f.size > self.max_file_size for f in files):
            raise MediaTooLarge
        return files

    def _collect(self, platform: Platform, workdir: Path) -> list[MediaFile]:
        by_item: dict[str, list[Path]] = {}
        for path in sorted(workdir.iterdir()):
            if path.is_file() and not path.is_symlink():
                by_item.setdefault(path.name.split(".")[0], []).append(path)

        files: list[MediaFile] = []
        for paths in by_item.values():
            # A leftover per-stream file has two suffixes (01.f137.mp4).
            finished = [p for p in paths if len(p.suffixes) == 1]
            videos = [
                p for p in finished
                if p.suffix.lower() in _VIDEO_SUFFIXES | _OTHER_VIDEO_SUFFIXES
            ]  # fmt: skip
            if videos:
                path = videos[0]
                is_inline = path.suffix.lower() in _VIDEO_SUFFIXES
                kind = MediaKind.VIDEO if is_inline else MediaKind.DOCUMENT
            else:
                images = [p for p in finished if p.suffix.lower() in _IMAGE_SUFFIXES]
                if not images or platform is not Platform.INSTAGRAM:
                    continue
                path = images[0]
                small = path.stat().st_size <= MAX_PHOTO_SIZE
                kind = MediaKind.PHOTO if small else MediaKind.DOCUMENT
            size = path.stat().st_size
            if size:
                files.append(MediaFile(path, kind, size))
        return files[:MAX_ITEMS]

    async def _run(self, command: list[str], workdir: Path) -> tuple[int, str]:
        # A minimal environment: no bot token or database URL for the child.
        env = {name: os.environ[name] for name in _PASSED_ENV if name in os.environ}
        env["TMPDIR"] = str(workdir)
        process = await asyncio.create_subprocess_exec(
            *command,
            cwd=workdir,
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
        reader = asyncio.create_task(_read_tail(process.stdout))
        watcher = asyncio.create_task(self._watch_size(process, workdir))
        try:
            async with asyncio.timeout(self.timeout):
                returncode = await process.wait()
                output = await reader
        except TimeoutError:
            raise DownloadTimeout from None
        finally:
            # Also reached on cancellation; takes FFmpeg and Deno down too.
            _kill_group(process)
            watcher.cancel()
            reader.cancel()
            await process.wait()
        if watcher.done() and not watcher.cancelled() and watcher.result():
            raise MediaTooLarge
        return returncode, output

    async def _watch_size(self, process: asyncio.subprocess.Process, workdir: Path) -> bool:
        """Stop downloads whose size was not known in advance."""
        budget = self.max_file_size * 4
        while process.returncode is None:
            if _directory_size(workdir) > budget:
                _kill_group(process)
                return True
            await asyncio.sleep(0.5)
        return False


def _only_missing_video(output: str) -> bool:
    """yt-dlp ends a photo post with this error, after saving the image."""
    errors = [line for line in output.splitlines() if line.startswith("ERROR")]
    return all("no video formats found" in line.lower() for line in errors)


async def _read_tail(stream: asyncio.StreamReader | None) -> str:
    tail = b""
    while stream and (chunk := await stream.read(4096)):
        tail = (tail + chunk)[-_MAX_OUTPUT:]
    return tail.decode(errors="replace")


def _kill_group(process: asyncio.subprocess.Process) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)


def _directory_size(path: Path) -> int:
    total = 0
    for entry in path.iterdir():
        with contextlib.suppress(FileNotFoundError):
            total += entry.lstat().st_size
    return total


def _error_lines(output: str) -> str:
    lines = [line for line in output.splitlines() if line.startswith(("ERROR", "WARNING"))]
    return " | ".join(lines)[-1500:] or output[-500:]


def classify_error(output: str) -> DownloadError:
    """Turn yt-dlp's error text into a user-facing error."""
    errors = " ".join(
        line for line in output.splitlines() if line.startswith("ERROR")
    ).lower()
    rules: list[tuple[type[DownloadError], tuple[str, ...]]] = [
        (PrivateContent, ("private", "registered users who follow")),
        (ContentUnavailable, ("confirm your age", "age-restricted", "in your country", "geo")),
        (
            LoginRequired,
            (
                "login required", "log in", "sign in",
                "rate-limit", "cookies", "empty media response",
            ),
        ),
        (NoMediaFound, ("there is no video", "no video formats")),
        (
            ContentUnavailable,
            ("unavailable", "not available", "removed", "does not exist", "404", "deleted"),
        ),
    ]  # fmt: skip
    for error, needles in rules:
        if any(needle in errors for needle in needles):
            return error()
    return DownloadError()
