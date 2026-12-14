"""Social media links."""

import logging
from typing import Any

from telegram import Bot, Message, Update
from telegram.constants import ChatAction
from telegram.error import BadRequest, TelegramError
from telegram.ext import ContextTypes

from bot.context import services_of
from bot.services.downloader.extractor import MediaKind
from bot.services.downloader.url_validator import find_url, parse_media_url
from bot.utils.errors import BotError

log = logging.getLogger(__name__)

_UPLOAD_TIMEOUT = 300


async def link_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    services = services_of(context)
    media = parse_media_url(
        find_url(message.text) or "", services.settings.enabled_platforms
    )
    status = await message.reply_text("⏳ Processing your link…")
    chat_id = message.chat_id
    try:
        async with services.downloads.fetch(update.effective_user.id, media) as download:
            await context.bot.send_chat_action(chat_id, ChatAction.UPLOAD_VIDEO)
            if download.cached:
                sent = [
                    await send_item(context.bot, chat_id, i["type"], i["file_id"])
                    for i in download.cached
                ]
            else:
                sent = [
                    await send_item(context.bot, chat_id, f.kind, f.path) for f in download.files
                ]
            download.mark_sent(sent)
    except BotError as error:
        await _replace_status(status, error.user_message)
    except TelegramError:
        log.exception("Could not send downloaded media")
        await _replace_status(status, "I couldn't send the file. Please try again later.")
    except Exception:
        log.exception("Download failed unexpectedly")
        await _replace_status(status, BotError.default_message)
    else:
        try:
            await status.delete()
        except TelegramError:
            log.debug("Status message was already gone")


async def send_item(bot: Bot, chat_id: int, kind: str, media: Any) -> dict[str, Any]:
    """Send one file or file_id; return what is needed to send it again."""
    timeouts = {"write_timeout": _UPLOAD_TIMEOUT, "read_timeout": _UPLOAD_TIMEOUT}
    if kind == MediaKind.VIDEO:
        message = await bot.send_video(chat_id, media, supports_streaming=True, **timeouts)
    elif kind == MediaKind.PHOTO:
        try:
            message = await bot.send_photo(chat_id, media, **timeouts)
        except BadRequest:
            # Unusual dimensions or format: deliver the original as a file.
            message = await bot.send_document(chat_id, media, **timeouts)
    elif kind == "animation":
        message = await bot.send_animation(chat_id, media, **timeouts)
    else:
        message = await bot.send_document(chat_id, media, **timeouts)
    return _describe(message)


def _describe(message: Message) -> dict[str, Any]:
    """Telegram may convert uploads (a silent MP4 becomes an animation)."""
    if message.video:
        kind, file = MediaKind.VIDEO, message.video
    elif message.animation:
        kind, file = "animation", message.animation
    elif message.photo:
        kind, file = MediaKind.PHOTO, message.photo[-1]
    else:
        kind, file = MediaKind.DOCUMENT, message.effective_attachment
    return {"type": str(kind), "file_id": file.file_id, "size": file.file_size}


async def _replace_status(status: Message, text: str) -> None:
    try:
        await status.edit_text(text)
    except TelegramError:
        log.warning("Could not update the status message")
