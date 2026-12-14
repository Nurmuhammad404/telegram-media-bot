"""Strict allowlist validation of social media links.

Only URLs rebuilt here from validated parts are ever passed to yt-dlp, so
nothing else from the user's text (query strings, ports, credentials) reaches it.
"""

import hashlib
import re
from dataclasses import dataclass
from urllib.parse import SplitResult, parse_qs, urlsplit

from bot.models.enums import Platform
from bot.utils.errors import PlatformDisabled, UnsupportedURL

MAX_URL_LENGTH = 2048

_LINK = re.compile(
    r"(?i)(?:https?://|(?<![\w.@/-])(?:(?:www|m|vm|vt)\.)?"
    r"(?:youtube\.com|youtu\.be|tiktok\.com|instagram\.com)/)\S+"
)

_HOSTS = {
    "youtube.com": Platform.YOUTUBE,
    "www.youtube.com": Platform.YOUTUBE,
    "m.youtube.com": Platform.YOUTUBE,
    "youtu.be": Platform.YOUTUBE,
    "tiktok.com": Platform.TIKTOK,
    "www.tiktok.com": Platform.TIKTOK,
    "m.tiktok.com": Platform.TIKTOK,
    "vm.tiktok.com": Platform.TIKTOK,
    "vt.tiktok.com": Platform.TIKTOK,
    "instagram.com": Platform.INSTAGRAM,
    "www.instagram.com": Platform.INSTAGRAM,
}

_YOUTUBE_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_YOUTUBE_PATH = re.compile(r"/(?:shorts|live|embed)/([A-Za-z0-9_-]{11})/?")
_TIKTOK_VIDEO = re.compile(r"/@([\w.-]*)/video/(\d{5,25})/?", re.ASCII)
_TIKTOK_PHOTO = re.compile(r"/@[\w.-]*/photo/\d+/?", re.ASCII)
_TIKTOK_SHORT = re.compile(r"(/t)?/([A-Za-z0-9]{5,20})/?")
_INSTAGRAM_POST = re.compile(r"(?:/[A-Za-z0-9_.]+)?/(p|tv|reel|reels)/([A-Za-z0-9_-]{5,64})/?")


@dataclass(frozen=True)
class MediaURL:
    platform: Platform
    url: str

    @property
    def url_hash(self) -> str:
        return hashlib.sha256(self.url.encode()).hexdigest()


def find_url(text: str) -> str | None:
    """Return the first link-looking token in a message."""
    match = _LINK.search(text)
    return match.group(0).rstrip(".,;:!?)]}>\"'") if match else None


def parse_media_url(raw: str, enabled: frozenset[Platform] = frozenset(Platform)) -> MediaURL:
    """Validate a link and return its canonical form, or raise."""
    raw = raw.strip()
    if len(raw) > MAX_URL_LENGTH or "\\" in raw or any(c <= " " or c == "\x7f" for c in raw):
        raise UnsupportedURL
    if "://" not in raw:
        raw = f"https://{raw}"
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        raise UnsupportedURL from None

    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or "@" in parts.netloc:
        raise UnsupportedURL
    if port not in (None, {"http": 80, "https": 443}[scheme]):
        raise UnsupportedURL

    host = (parts.hostname or "").lower()
    platform = _HOSTS.get(host)
    if platform is None:
        raise UnsupportedURL
    if platform not in enabled:
        raise PlatformDisabled

    builder = {
        Platform.YOUTUBE: _youtube,
        Platform.TIKTOK: _tiktok,
        Platform.INSTAGRAM: _instagram,
    }[platform]
    return MediaURL(platform, builder(host, parts))


def _youtube(host: str, parts: SplitResult) -> str:
    video_id = None
    if host == "youtu.be":
        video_id = parts.path.strip("/")
    elif parts.path == "/watch":
        video_id = parse_qs(parts.query).get("v", [""])[0]
    elif match := _YOUTUBE_PATH.fullmatch(parts.path):
        video_id = match.group(1)
    if not video_id or not _YOUTUBE_ID.fullmatch(video_id):
        raise UnsupportedURL
    return f"https://www.youtube.com/watch?v={video_id}"


def _tiktok(host: str, parts: SplitResult) -> str:
    if host in ("vm.tiktok.com", "vt.tiktok.com"):
        match = _TIKTOK_SHORT.fullmatch(parts.path)
        if match and not match.group(1):
            return f"https://{host}/{match.group(2)}/"
    elif match := _TIKTOK_VIDEO.fullmatch(parts.path):
        return f"https://www.tiktok.com/@{match.group(1)}/video/{match.group(2)}"
    elif _TIKTOK_PHOTO.fullmatch(parts.path):
        raise UnsupportedURL("TikTok photo slideshows aren't supported yet, only videos.")
    elif (match := _TIKTOK_SHORT.fullmatch(parts.path)) and match.group(1):
        return f"https://www.tiktok.com/t/{match.group(2)}/"
    raise UnsupportedURL


def _instagram(_host: str, parts: SplitResult) -> str:
    match = _INSTAGRAM_POST.fullmatch(parts.path)
    if not match:
        raise UnsupportedURL
    kind, shortcode = match.groups()
    kind = "reel" if kind == "reels" else kind
    return f"https://www.instagram.com/{kind}/{shortcode}/"
