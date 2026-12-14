"""/music: identify songs from lyrics or recordings."""

import logging
import tempfile
from pathlib import Path

from telegram import LinkPreviewOptions, Message, Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from bot.context import services_of
from bot.keyboards.music import results_keyboard
from bot.services.music_service.types import Candidate, SearchOutcome, Source, Strength
from bot.utils.errors import BotError, ValidationError
from bot.utils.text import truncate_utf16

log = logging.getLogger(__name__)

MUSIC_MODE = "music_mode"
PROMPT = "Send song lyrics or an audio recording to identify the music."
MAX_DOWNLOAD = 20_000_000  # Telegram's limit for files a bot downloads

NO_LYRICS_MATCH = (
    "I couldn't identify that song.\n\n"
    "Free lyrics search is limited: I know the songs in this bot's library and "
    "famous lines quoted on Wikipedia. Try a different or longer line, ideally "
    "the start of the chorus."
)
NO_AUDIO_MATCH = (
    "I couldn't identify that recording.\n\n"
    "I can recognize songs in this bot's library, even from a short clip. Other "
    "songs only if the words are clear enough to search. Humming can't be identified."
)
_STRENGTH = {Strength.STRONG: "Strong", Strength.LIKELY: "Likely", Strength.WEAK: "Weak"}


def describe(number: int, c: Candidate) -> str:
    title = f"{number}. {c.title}" + (f" — {c.artist}" if c.artist else "")
    lines = [title]
    if c.album:
        lines.append(f"   Album: {c.album}")
    score = f" {c.confidence}%" if c.confidence is not None else ""
    lines.append(f"   {_STRENGTH[c.strength]} match{score}: {c.reason}")
    return "\n".join(lines)


def render(outcome: SearchOutcome, *, from_audio: bool) -> str:
    parts = []
    if outcome.heard:
        parts.append(f"I heard: “{truncate_utf16(outcome.heard, 200)}”")
    if outcome.candidates:
        parts.append("🎵 Possible matches")
        parts += [describe(i, c) for i, c in enumerate(outcome.candidates, start=1)]
        if any(c.source is Source.WIKIPEDIA for c in outcome.candidates):
            parts.append("Wikipedia results are guesses: listen to confirm.")
    else:
        parts.append(NO_AUDIO_MATCH if from_audio else NO_LYRICS_MATCH)
    parts += outcome.notes
    return truncate_utf16("\n\n".join(parts), 4096)


async def _finish(status: Message, outcome: SearchOutcome, *, from_audio: bool) -> None:
    markup = results_keyboard(outcome.candidates) if outcome.candidates else None
    await status.edit_text(
        render(outcome, from_audio=from_audio),
        reply_markup=markup,
        link_preview_options=LinkPreviewOptions(is_disabled=True),
    )


async def _fail(status: Message, text: str) -> None:
    try:
        await status.edit_text(text)
    except TelegramError:
        log.warning("Could not update the status message")


async def music_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.clear()
    context.user_data[MUSIC_MODE] = True
    await update.effective_message.reply_text(PROMPT)


async def lyrics_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    # Runs as a task so that slow lookups don't delay other users' messages.
    context.application.create_task(_search_lyrics(update, context), update=update)


async def _search_lyrics(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    status = await message.reply_text("🔎 Searching…")
    try:
        outcome = await services_of(context).music.search_lyrics(message.text)
        await _finish(status, outcome, from_audio=False)
    except BotError as error:
        await _fail(status, error.user_message)
    except Exception:
        log.exception("Lyrics search failed")
        await _fail(status, BotError.default_message)


async def audio_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    attachment = message.voice or message.audio or message.document
    if (attachment.file_size or 0) > MAX_DOWNLOAD:
        raise ValidationError("Send audio under 20 MB; a short clip is enough.")
    status = await message.reply_text("🎧 Listening…")
    music = services_of(context).music
    try:
        with tempfile.TemporaryDirectory(prefix="mediabot-music-") as directory:
            workdir = Path(directory)
            file = await context.bot.get_file(attachment.file_id)
            path = await file.download_to_drive(workdir / "upload")
            outcome = await music.identify(update.effective_user.id, path, workdir)
        await _finish(status, outcome, from_audio=True)
    except BotError as error:
        await _fail(status, error.user_message)
    except TelegramError:
        log.exception("Could not fetch an audio upload")
        await _fail(status, "I couldn't download your audio. Please try again.")
    except Exception:
        log.exception("Audio recognition failed")
        await _fail(status, BotError.default_message)
