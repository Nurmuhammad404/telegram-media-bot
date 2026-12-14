"""Plain text that is neither a movie code nor a link."""

from telegram import Update
from telegram.ext import ContextTypes

from bot.handlers import catalog, common
from bot.handlers.music import user as music


async def free_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if context.user_data.get(catalog.AWAITING_SEARCH):
        await catalog.run_search(update, context, update.effective_message.text)
    elif context.user_data.get(music.MUSIC_MODE):
        await music.lyrics_message(update, context)
    else:
        await common.fallback(update, context)
