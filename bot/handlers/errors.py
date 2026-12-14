"""Global error handler. Internal details are logged, never sent to users."""

import logging

from sqlalchemy.exc import SQLAlchemyError
from telegram import Update
from telegram.error import BadRequest, Conflict, Forbidden, NetworkError
from telegram.ext import ContextTypes

from bot.handlers.replies import notify
from bot.utils.errors import BotError

log = logging.getLogger(__name__)

DATABASE_DOWN = "The service is temporarily unavailable. Please try again in a few minutes."


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    error = context.error
    text: str | None = BotError.default_message
    if isinstance(error, BotError):
        text = error.user_message
    elif isinstance(error, SQLAlchemyError | OSError):
        log.error("Database error", exc_info=error)
        text = DATABASE_DOWN
    elif isinstance(error, Forbidden):
        log.info("The user blocked the bot")
        return
    elif isinstance(error, Conflict):
        log.error("Another instance is polling with this bot token")
        return
    elif isinstance(error, NetworkError) and not isinstance(error, BadRequest):
        log.warning("Telegram network error: %s", error)
        return
    else:
        log.error("Unhandled error", exc_info=error)
    if isinstance(update, Update) and text:
        await notify(update, context, text)
