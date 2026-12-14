import logging

from sqlalchemy.exc import SQLAlchemyError
from telegram import Update
from telegram.ext import ContextTypes

from bot.context import services_of

log = logging.getLogger(__name__)


async def track_user(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user is None:
        return
    try:
        await services_of(context).users.touch(
            user.id,
            first_name=user.first_name,
            username=user.username,
            language_code=user.language_code,
        )
    except (SQLAlchemyError, OSError):
        # The handler that follows reports the outage to the user.
        log.exception("Could not record user activity")
