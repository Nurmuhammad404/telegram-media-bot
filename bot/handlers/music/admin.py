"""Admin management of the music reference library.

The add-song steps plug into the admin conversation (handlers/admin/flows.py), so
that only one admin input flow can be active at a time.
"""

import tempfile
from pathlib import Path

from telegram import Update
from telegram.ext import (
    BaseHandler,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from bot.context import services_of
from bot.handlers.admin.auth import admin_only, step
from bot.handlers.replies import show
from bot.keyboards.admin import BACK_TO_PANEL, confirm_keyboard
from bot.keyboards.common import button, keyboard, pager
from bot.services.music_service.library import (
    TrackFingerprint,
    clean_lyrics,
    clean_name,
)
from bot.utils.errors import ValidationError
from bot.utils.text import truncate_utf16

SONG_TITLE, SONG_ARTIST, SONG_ALBUM, SONG_LYRICS, SONG_AUDIO = range(100, 105)
SONG_DRAFT = "song_draft"

_TEXT = filters.TEXT & ~filters.COMMAND
_AUDIO = filters.VOICE | filters.AUDIO | filters.Document.AUDIO
_MAX_DOWNLOAD = 20_000_000
_CANCEL = [button("Cancel", "flow:cancel")]
_SKIP = keyboard([button("Skip", "flow:skip")], _CANCEL)


# --- add a song ---


@step
async def add_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data[SONG_DRAFT] = {}
    await show(update, "Adding a song. Send its title.", keyboard(_CANCEL))
    return SONG_TITLE


@step
async def add_title(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data[SONG_DRAFT]["title"] = clean_name(update.effective_message.text, "title")
    await update.effective_message.reply_text("Artist?", reply_markup=keyboard(_CANCEL))
    return SONG_ARTIST


@step
async def add_artist(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    draft = context.user_data[SONG_DRAFT]
    artist = clean_name(update.effective_message.text, "artist")
    await services_of(context).songs.ensure_new(draft["title"], artist)
    draft["artist"] = artist
    await update.effective_message.reply_text("Album?", reply_markup=_SKIP)
    return SONG_ALBUM


@step
async def add_album(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.callback_query:
        await update.callback_query.answer()
    else:
        context.user_data[SONG_DRAFT]["album"] = clean_name(update.effective_message.text, "album")
    await update.effective_chat.send_message(
        "Send the lyrics in one message, so users can find the song by its words. "
        "Only add text you are allowed to store; it is never shown to users.",
        reply_markup=_SKIP,
    )
    return SONG_LYRICS


@step
async def add_lyrics(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.callback_query:
        await update.callback_query.answer()
    else:
        context.user_data[SONG_DRAFT]["lyrics"] = clean_lyrics(update.effective_message.text)
    await update.effective_chat.send_message(
        "Send the full audio track, so users can identify it from a recording "
        "(under 20 MB).",
        reply_markup=_SKIP,
    )
    return SONG_AUDIO


@step
async def add_audio(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    songs = services_of(context).songs
    draft = context.user_data[SONG_DRAFT]
    track: TrackFingerprint | None = None
    if update.callback_query:
        await update.callback_query.answer()
    else:
        message = update.effective_message
        attachment = message.audio or message.voice or message.document
        if not attachment:
            raise ValidationError("Send an audio file, or press Skip.")
        if (attachment.file_size or 0) > _MAX_DOWNLOAD:
            raise ValidationError("The track must be under 20 MB.")
        await message.reply_text("Fingerprinting…")
        with tempfile.TemporaryDirectory(prefix="mediabot-song-") as directory:
            file = await context.bot.get_file(attachment.file_id)
            path = await file.download_to_drive(Path(directory) / "upload")
            track = await songs.fingerprint_file(path)

    admin = await services_of(context).admins.get_active(update.effective_user.id)
    song = await songs.add(**draft, track=track, added_by_id=admin.id)
    context.user_data.pop(SONG_DRAFT, None)
    saved = [
        f"Saved: {song.title} — {song.artist}",
        f"Lyrics: {'yes' if song.lyrics else 'no'}",
        f"Audio recognition: {'yes' if song.hash_count else 'no'}",
    ]
    await update.effective_chat.send_message(
        "\n".join(saved),
        reply_markup=keyboard(
            [button("➕ Add another", "adm:songadd"), button("🎵 Library", "adm:songs:1")]
        ),
    )
    return ConversationHandler.END


def entry_points() -> list[BaseHandler]:
    return [
        CommandHandler("addsong", add_start),
        CallbackQueryHandler(add_start, pattern="^adm:songadd$"),
    ]


def states() -> dict[int, list[BaseHandler]]:
    def skip(handler):
        return CallbackQueryHandler(handler, pattern="^flow:skip$")

    return {
        SONG_TITLE: [MessageHandler(_TEXT, add_title)],
        SONG_ARTIST: [MessageHandler(_TEXT, add_artist)],
        SONG_ALBUM: [MessageHandler(_TEXT, add_album), skip(add_album)],
        SONG_LYRICS: [MessageHandler(_TEXT, add_lyrics), skip(add_lyrics)],
        SONG_AUDIO: [MessageHandler(_AUDIO, add_audio), skip(add_audio)],
    }


# --- list and delete ---


@admin_only
async def list_songs(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    number = int(context.match.group(1)) if context.match else 1
    page = await services_of(context).songs.browse(number)
    rows = [
        [
            button(
                truncate_utf16(
                    f"🗑 {'🔊' if s.hash_count else ''}{'📝' if s.lyrics else ''} "
                    f"{s.title} — {s.artist}",
                    60,
                ),
                f"adm:songdel:{s.id}",
            )
        ]
        for s in page.items
    ]
    rows.append(pager("adm:songs", page.number, page.total_pages))
    rows += [[button("➕ Add song", "adm:songadd")], [button(*BACK_TO_PANEL)]]
    heading = (
        f"Music library: {page.total_items} song(s)\n"
        "🔊 recognized by audio, 📝 found by lyrics. Press a song to delete it."
    )
    await show(update, heading, keyboard(*rows))


@admin_only
async def ask_delete(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    song = await services_of(context).songs.get(int(context.match.group(1)))
    await show(
        update,
        f"Delete {song.title} — {song.artist}?",
        confirm_keyboard(f"adm:songdelok:{song.id}", "adm:songs:1"),
    )


@admin_only
async def delete_song(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await services_of(context).songs.delete(int(context.match.group(1)))
    await show(update, "Song deleted.", keyboard([button("🎵 Library", "adm:songs:1")]))


def panel_handlers() -> list[BaseHandler]:
    return [
        CommandHandler("songs", list_songs),
        CallbackQueryHandler(list_songs, pattern=r"^adm:songs:(\d+)$"),
        CallbackQueryHandler(ask_delete, pattern=r"^adm:songdel:(\d+)$"),
        CallbackQueryHandler(delete_song, pattern=r"^adm:songdelok:(\d+)$"),
    ]
