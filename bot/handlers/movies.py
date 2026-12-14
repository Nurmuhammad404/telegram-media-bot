"""Delivering movies by code."""

import logging

from telegram import Bot, Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from bot.context import services_of
from bot.models import FileType, Movie
from bot.utils.errors import BotError
from bot.utils.text import truncate_utf16

log = logging.getLogger(__name__)

CAPTION_LIMIT = 1024


def movie_caption(movie: Movie) -> str:
    lines = [movie.title, f"Code: {movie.code}"]
    if movie.category:
        lines.append(f"Category: {movie.category.name}")
    if movie.description:
        lines += ["", movie.description]
    return truncate_utf16("\n".join(lines), CAPTION_LIMIT)


async def send_movie(bot: Bot, chat_id: int, movie: Movie) -> None:
    send = bot.send_video if movie.file_type is FileType.VIDEO else bot.send_document
    try:
        await send(chat_id, movie.file_id, caption=movie_caption(movie))
    except BadRequest:
        # Typically a file_id saved by a different bot token.
        log.exception("Stored file_id for movie %s was rejected", movie.code)
        raise BotError("This movie can't be sent right now. Please try again later.") from None


async def _deliver(update: Update, context: ContextTypes.DEFAULT_TYPE, code: int) -> None:
    movie = await services_of(context).movies.request(code, update.effective_user.id)
    await send_movie(context.bot, update.effective_chat.id, movie)


async def code_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.pop("awaiting_search", None)
    context.user_data.pop("music_mode", None)
    await _deliver(update, context, int(update.effective_message.text.strip()))


async def movie_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.callback_query.answer()
    await _deliver(update, context, int(context.match.group(1)))
