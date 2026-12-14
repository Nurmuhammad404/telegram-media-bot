"""Settings loaded and validated from environment variables."""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta

from bot.models.enums import Platform
from bot.utils.errors import ConfigError

DEFAULT_DATABASE_URL = "sqlite+aiosqlite:///./data/bot.db"


def database_url_from_env(env: Mapping[str, str] = os.environ) -> str:
    url = env.get("DATABASE_URL", "").strip() or DEFAULT_DATABASE_URL
    for plain, asynchronous in (
        ("postgresql://", "postgresql+asyncpg://"),
        ("sqlite://", "sqlite+aiosqlite://"),
    ):
        if url.startswith(plain):
            return asynchronous + url.removeprefix(plain)
    return url


def _positive_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a whole number") from None
    if value <= 0:
        raise ConfigError(f"{name} must be greater than zero")
    return value


@dataclass(frozen=True)
class Settings:
    bot_token: str = field(repr=False)
    database_url: str = field(repr=False)
    owner_ids: frozenset[int] = frozenset()
    enabled_platforms: frozenset[Platform] = frozenset(Platform)
    max_file_size: int = 50_000_000
    max_duration: int = 900
    download_timeout: int = 120
    max_concurrent_downloads: int = 3
    cache_ttl: timedelta = timedelta(hours=24)
    rate_limit: int = 20
    rate_window: int = 60
    log_level: str = "INFO"
    # Music search
    online_music_search: bool = True
    music_contact: str = ""
    acoustid_app_key: str = field(default="", repr=False)
    acoustid_user_key: str = field(default="", repr=False)
    whisper_model: str = "off"

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "Settings":
        token = env.get("BOT_TOKEN", "").strip()
        if not token:
            raise ConfigError("BOT_TOKEN is not set")

        try:
            owners = frozenset(
                int(part) for part in env.get("ADMIN_IDS", "").split(",") if part.strip()
            )
        except ValueError:
            raise ConfigError("ADMIN_IDS must be comma-separated numbers") from None

        names = env.get("ENABLED_PLATFORMS", ",".join(Platform)).split(",")
        try:
            platforms = frozenset(Platform(n.strip().lower()) for n in names if n.strip())
        except ValueError:
            raise ConfigError(
                f"ENABLED_PLATFORMS accepts only: {', '.join(Platform)}"
            ) from None

        # The cloud Bot API rejects uploads above 50 MB.
        max_mb = min(_positive_int(env, "MAX_FILE_SIZE_MB", 50), 50)

        log_level = env.get("LOG_LEVEL", "").strip().upper() or "INFO"
        if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ConfigError("LOG_LEVEL is not a valid logging level")

        online = env.get("MUSIC_ONLINE_SEARCH", "").strip().lower() or "true"
        if online not in {"true", "false"}:
            raise ConfigError("MUSIC_ONLINE_SEARCH must be true or false")
        whisper = env.get("WHISPER_MODEL", "").strip().lower() or "base"
        if whisper not in {"off", "tiny", "base", "small"}:
            raise ConfigError("WHISPER_MODEL must be off, tiny, base or small")

        return cls(
            online_music_search=online == "true",
            music_contact=env.get("MUSIC_CONTACT", "").strip(),
            acoustid_app_key=env.get("ACOUSTID_APP_KEY", "").strip(),
            acoustid_user_key=env.get("ACOUSTID_USER_KEY", "").strip(),
            whisper_model=whisper,
            bot_token=token,
            database_url=database_url_from_env(env),
            owner_ids=owners,
            enabled_platforms=platforms,
            max_file_size=max_mb * 1_000_000,
            max_duration=_positive_int(env, "MAX_VIDEO_DURATION_SECONDS", 900),
            download_timeout=_positive_int(env, "DOWNLOAD_TIMEOUT_SECONDS", 120),
            max_concurrent_downloads=_positive_int(env, "MAX_CONCURRENT_DOWNLOADS", 3),
            cache_ttl=timedelta(hours=_positive_int(env, "DOWNLOAD_CACHE_TTL_HOURS", 24)),
            rate_limit=_positive_int(env, "RATE_LIMIT_MESSAGES", 20),
            rate_window=_positive_int(env, "RATE_LIMIT_WINDOW_SECONDS", 60),
            log_level=log_level,
        )
