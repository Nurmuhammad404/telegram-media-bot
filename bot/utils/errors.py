"""Typed errors. `user_message` is safe to show; `code` is stored in history."""


class ConfigError(Exception):
    """The environment is misconfigured."""


class BotError(Exception):
    code = "error"
    default_message = "Something went wrong. Please try again later."

    def __init__(self, user_message: str | None = None) -> None:
        self.user_message = user_message or self.default_message
        super().__init__(self.user_message)


class ValidationError(BotError):
    code = "invalid_input"
    default_message = "That input is not valid."


class MovieNotFound(BotError):
    code = "movie_not_found"
    default_message = "Movie not found."


class CategoryNotFound(BotError):
    code = "category_not_found"
    default_message = "Category not found."


class DuplicateCode(BotError):
    code = "duplicate_code"
    default_message = "That code is already used. Choose another one."


class DuplicateFile(BotError):
    code = "duplicate_file"
    default_message = "This file is already in the library."


class DuplicateCategory(BotError):
    code = "duplicate_category"
    default_message = "A category with this name already exists."


class DownloadError(BotError):
    code = "download_failed"
    default_message = "I couldn't download this link. Please try again later."


class UnsupportedURL(DownloadError):
    code = "unsupported_url"
    default_message = (
        "This link isn't supported. Send a link to a single public video or post "
        "from Instagram, TikTok or YouTube."
    )


class PlatformDisabled(DownloadError):
    code = "platform_disabled"
    default_message = "Downloads from this platform are currently turned off."


class PrivateContent(DownloadError):
    code = "private"
    default_message = "This content is private, so I can't download it."


class LoginRequired(DownloadError):
    code = "login_required"
    default_message = (
        "The platform requires a login to view this, so I can't download it. "
        "Only publicly accessible media is supported."
    )


class ContentUnavailable(DownloadError):
    code = "unavailable"
    default_message = "This content is unavailable. It may be deleted or restricted."


class NoMediaFound(DownloadError):
    code = "no_media"
    default_message = "I found no downloadable video or image in this post."


class MediaTooLarge(DownloadError):
    code = "too_large"
    default_message = "This file is too large to send through Telegram."


class MediaRejected(DownloadError):
    code = "rejected"
    default_message = "This video is too long, or it is a live stream."


class DownloadTimeout(DownloadError):
    code = "timeout"
    default_message = "The download took too long. Please try again later."


class DownloaderBusy(DownloadError):
    code = "busy"
    default_message = "The downloader is busy right now. Please try again in a minute."


class AlreadyDownloading(DownloadError):
    code = "already_downloading"
    default_message = "Please wait until your current download finishes."
