from collections.abc import Awaitable, Callable
from functools import wraps
from typing import Any

from telegram import Update
from telegram.ext import ContextTypes, ConversationHandler

from bot.context import services_of
from bot.handlers import common
from bot.handlers.replies import notify
from bot.utils.errors import BotError

Handler = Callable[[Update, ContextTypes.DEFAULT_TYPE], Awaitable[Any]]


def admin_only(handler: Handler) -> Handler:
    """Authorize on every update; callback data can be forged by any client."""

    @wraps(handler)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Any:
        if not await services_of(context).admins.is_admin(update.effective_user.id):
            # Outsiders get the same answer as for any unknown command.
            if update.callback_query:
                await update.callback_query.answer()
            message = update.effective_message
            is_file = not update.callback_query and message and message.text is None
            await update.effective_chat.send_message(common.FALLBACK if is_file else common.UNKNOWN)
            return ConversationHandler.END
        return await handler(update, context)

    return wrapper


def step(handler: Handler) -> Handler:
    """A conversation step: authorize, and on invalid input explain and stay."""

    @wraps(handler)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Any:
        try:
            return await handler(update, context)
        except BotError as error:
            await notify(update, context, f"{error.user_message}\n/cancel to stop.")
            return None

    return admin_only(wrapper)
