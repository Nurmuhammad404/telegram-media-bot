"""Entry point: `python main.py`."""

import sys

from dotenv import load_dotenv
from telegram import Update

from bot.app import build_application
from bot.config import Settings
from bot.utils.errors import ConfigError
from bot.utils.logging import setup_logging


def main() -> None:
    load_dotenv()
    try:
        settings = Settings.from_env()
    except ConfigError as error:
        sys.exit(f"Configuration error: {error}")
    setup_logging(
        settings.log_level,
        settings.bot_token,
        settings.acoustid_app_key,
        settings.acoustid_user_key,
    )
    build_application(settings).run_polling(
        allowed_updates=[Update.MESSAGE, Update.CALLBACK_QUERY], bootstrap_retries=5
    )


if __name__ == "__main__":
    main()
