"""Registers every handler. Order within group 0 is the routing priority."""

from telegram import Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    TypeHandler,
    filters,
)

from bot.handlers import catalog, common, downloads, movies, text
from bot.handlers.admin.flows import admin_conversation
from bot.handlers.admin.panel import panel_handlers
from bot.handlers.errors import on_error
from bot.handlers.music import admin as music_admin
from bot.handlers.music import user as music
from bot.middlewares.rate_limit import guard
from bot.middlewares.user_tracking import track_user
from bot.services.downloader.url_validator import find_url

MOVIE_CODE = r"^\s*[0-9]+\s*$"


class _LinkFilter(filters.MessageFilter):
    def filter(self, message) -> bool:
        return bool(message.text and find_url(message.text))


def register_handlers(application: Application) -> None:
    application.add_handler(TypeHandler(Update, guard), group=-2)
    application.add_handler(TypeHandler(Update, track_user), group=-1)

    application.add_handler(admin_conversation())
    application.add_handlers(panel_handlers())
    application.add_handlers(music_admin.panel_handlers())

    commands = {
        "start": common.start,
        "help": common.help_command,
        "about": common.about,
        "id": common.my_id,
        "cancel": common.cancel,
        "catalog": catalog.catalog_command,
        "search": catalog.search_command,
        "music": music.music_command,
    }
    for name, handler in commands.items():
        application.add_handler(CommandHandler(name, handler))

    buttons = {
        r"^mv:(\d+)$": movies.movie_button,
        r"^cats$": catalog.catalog_command,
        r"^cat:(\d+):(\d+)$": catalog.page_button,
        r"^s:(\d+)$": catalog.search_page_button,
        r"^noop$": common.noop_button,
    }
    for pattern, handler in buttons.items():
        application.add_handler(CallbackQueryHandler(handler, pattern=pattern))
    application.add_handler(CallbackQueryHandler(common.expired_button))

    audio = filters.VOICE | filters.AUDIO | filters.Document.AUDIO
    application.add_handler(MessageHandler(audio, music.audio_message, block=False))

    plain = filters.TEXT & ~filters.COMMAND
    application.add_handler(MessageHandler(plain & filters.Regex(MOVIE_CODE), movies.code_message))
    # block=False: a slow download must not hold up other users.
    application.add_handler(
        MessageHandler(plain & _LinkFilter(), downloads.link_message, block=False)
    )
    application.add_handler(MessageHandler(plain, text.free_text))
    application.add_handler(MessageHandler(filters.COMMAND, common.unknown_command))
    application.add_error_handler(on_error)
