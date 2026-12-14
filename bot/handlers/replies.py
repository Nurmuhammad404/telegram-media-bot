"""Small helpers for answering messages and button presses alike."""

import contextlib

from telegram import InlineKeyboardMarkup, Update
from telegram.error import BadRequest, TelegramError
from telegram.ext import ContextTypes


async def show(
    update: Update, text: str, markup: InlineKeyboardMarkup | None = None
) -> None:
    """Edit the pressed message for a button, otherwise send a new one."""
    query = update.callback_query
    if query:
        await query.answer()
        try:
            await query.edit_message_text(text, reply_markup=markup)
            return
        except BadRequest as error:
            if "not modified" in str(error).lower():
                return
            # Too old to edit, or not a text message: fall through and send.
    await update.effective_chat.send_message(text, reply_markup=markup)


async def notify(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str) -> None:
    """Best-effort message used by error handling."""
    if update.callback_query:
        with contextlib.suppress(TelegramError):
            await update.callback_query.answer()
    if update.effective_chat:
        with contextlib.suppress(TelegramError):
            await context.bot.send_message(update.effective_chat.id, text)
