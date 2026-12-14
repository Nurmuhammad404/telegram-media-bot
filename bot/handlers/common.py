from telegram import Update
from telegram.ext import ContextTypes

from bot.context import services_of

WELCOME = (
    "Welcome to Media Bot!\n\n"
    "Send a movie code to receive a movie, or send a supported social media link "
    "to process publicly accessible media."
)
HELP = (
    "How to use this bot:\n\n"
    "• Send a movie code, for example 101\n"
    "• Send a link to a public Instagram, TikTok or YouTube video\n"
    "• /catalog - browse movies\n"
    "• /search title - find a movie by title\n"
    "• /music - identify a song from lyrics or a recording\n"
    "• /about - about this bot\n\n"
    "Only download content you have permission to download."
)
ABOUT = (
    "Media Bot keeps a movie library you can open by code, and fetches publicly "
    "accessible media from supported social networks.\n\n"
    "Music search sends lyric lines to Wikipedia, and song titles to Apple to find "
    "links. Recordings are processed on the bot's server and not kept.\n\n"
    "It never asks for your password or cookies. You are responsible for "
    "respecting copyright and each platform's terms."
)
UNKNOWN = "Unknown command. Send /help to see what I can do."
FALLBACK = "Send me a movie code or a supported link. /help shows examples."


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.clear()
    await update.effective_message.reply_text(WELCOME)


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = HELP
    if await services_of(context).admins.is_admin(update.effective_user.id):
        text += "\n\nAdmin: /admin, /add, /edit code, /delete code, /stats, /addsong, /songs"
    await update.effective_message.reply_text(text)


async def about(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(ABOUT)


async def my_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(f"Your Telegram ID: {update.effective_user.id}")


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.clear()
    await update.effective_message.reply_text("Nothing to cancel.")


async def unknown_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(UNKNOWN)


async def noop_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.callback_query.answer()


async def expired_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.callback_query.answer("This button has expired.")


async def fallback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(FALLBACK)
