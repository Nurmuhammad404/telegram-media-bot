"""Multi-step admin input: add a movie, edit fields, name categories, find."""

from typing import Any
from warnings import filterwarnings

from telegram import Message, Update
from telegram.ext import (
    BaseHandler,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)
from telegram.warnings import PTBUserWarning

from bot.context import services_of
from bot.handlers.admin import views
from bot.handlers.admin.auth import Handler, admin_only, step
from bot.handlers.music import admin as music_admin
from bot.handlers.replies import notify, show
from bot.keyboards.admin import category_picker
from bot.keyboards.common import button, keyboard
from bot.models import FileType
from bot.services.movies import MovieFile, clean_description, clean_title, parse_code
from bot.utils.errors import DuplicateCode, ValidationError

# Mixing message and button states is intended here.
filterwarnings("ignore", message=r".*per_message=False.*", category=PTBUserWarning)

FILE, CODE, TITLE, DESCRIPTION, CATEGORY, CONFIRM, EDIT, CATEGORY_NAME, FIND, NEW_CODE = range(10)

DRAFT = "draft"
EDITING = "editing"
RENAMING = "renaming_category"

FILES = filters.VIDEO | filters.Document.ALL
# Audio files go to music search unless a movie step is waiting for a file.
MOVIE_FILES = filters.VIDEO | (filters.Document.ALL & ~filters.Document.AUDIO)
TEXT = filters.TEXT & ~filters.COMMAND
_CANCEL = [button("Cancel", "flow:cancel")]


def read_file(message: Message) -> MovieFile:
    if video := message.video:
        return MovieFile(video.file_id, video.file_unique_id, FileType.VIDEO, video.file_size)
    if document := message.document:
        return MovieFile(
            document.file_id, document.file_unique_id, FileType.DOCUMENT, document.file_size
        )
    raise ValidationError("Send a video or a file.")


def _clear(context: ContextTypes.DEFAULT_TYPE) -> None:
    for key in (DRAFT, EDITING, RENAMING, music_admin.SONG_DRAFT):
        context.user_data.pop(key, None)


def _draft(context: ContextTypes.DEFAULT_TYPE) -> dict[str, Any]:
    return context.user_data[DRAFT]


# --- add a movie ---


@step
async def add_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    _clear(context)
    context.user_data[DRAFT] = {}
    await show(update, "Send the video or file for the new movie.", keyboard(_CANCEL))
    return FILE


@step
async def add_file(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    file = read_file(update.effective_message)
    movies = services_of(context).movies
    await movies.ensure_file_new(file.file_unique_id)
    _clear(context)
    context.user_data[DRAFT] = {"file": file}
    suggestion = await movies.next_free_code()
    row = [button(f"Use {suggestion}", f"flow:code:{suggestion}")] if suggestion else []
    await update.effective_message.reply_text(
        "File received. Send a numeric code for it.", reply_markup=keyboard(row, _CANCEL)
    )
    return CODE


@step
async def add_code(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.callback_query:
        await update.callback_query.answer()
        code = int(context.match.group(1))
    else:
        code = parse_code(update.effective_message.text)
    await services_of(context).movies.ensure_code_free(code)
    _draft(context)["code"] = code
    await update.effective_chat.send_message(
        f"Code {code}. Now send the title.", reply_markup=keyboard(_CANCEL)
    )
    return TITLE


@step
async def add_title(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    _draft(context)["title"] = clean_title(update.effective_message.text)
    await update.effective_message.reply_text(
        "Send a description.",
        reply_markup=keyboard([button("Skip", "flow:skip")], _CANCEL),
    )
    return DESCRIPTION


@step
async def add_description(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.callback_query:
        await update.callback_query.answer()
        description = None
    else:
        description = clean_description(update.effective_message.text)
    _draft(context)["description"] = description
    categories = await services_of(context).categories.list_with_counts()
    await update.effective_chat.send_message(
        "Choose a category.", reply_markup=category_picker(categories)
    )
    return CATEGORY


@step
async def add_category(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    category_id = int(context.match.group(1)) or None
    name = "-"
    if category_id:
        name = (await services_of(context).categories.get(category_id)).name
    draft = _draft(context)
    draft["category_id"] = category_id
    summary = "\n".join(
        [
            "Save this movie?",
            "",
            f"Code: {draft['code']}",
            f"Title: {draft['title']}",
            f"Category: {name}",
            f"Description: {draft['description'] or '-'}",
        ]
    )
    await show(update, summary, keyboard([button("✅ Save", "flow:save")], _CANCEL))
    return CONFIRM


@step
async def add_save(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    services = services_of(context)
    admin = await services.admins.get_active(update.effective_user.id)
    try:
        movie = await services.movies.create(**_draft(context), added_by_id=admin.id)
    except DuplicateCode as error:
        # Taken since it was chosen: ask for another and keep the rest of the draft.
        await notify(update, context, f"{error.user_message}\nSend another code.")
        return NEW_CODE
    _clear(context)
    await views.show_movie(update, context, movie.code)
    return ConversationHandler.END


@step
async def add_new_code(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    code = parse_code(update.effective_message.text)
    await services_of(context).movies.ensure_code_free(code)
    _draft(context)["code"] = code
    await update.effective_message.reply_text(
        f"Save with code {code}?",
        reply_markup=keyboard([button("✅ Save", "flow:save")], _CANCEL),
    )
    return CONFIRM


# --- edit one field ---


@step
async def edit_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    field, code = context.match.group(1), int(context.match.group(2))
    services = services_of(context)
    movie = await services.movies.get(code)
    _clear(context)
    context.user_data[EDITING] = (field, code)
    await update.callback_query.answer()
    if field == "category":
        markup = category_picker(await services.categories.list_with_counts())
        prompt = f"Choose a category for {movie.title}."
    else:
        rows = [[button("Remove description", "flow:skip")]] if field == "desc" else []
        markup = keyboard(*rows, _CANCEL)
        prompt = {
            "title": "Send the new title.",
            "desc": "Send the new description.",
            "code": "Send the new code.",
            "file": "Send the new video or file.",
        }[field]
    await update.effective_chat.send_message(prompt, reply_markup=markup)
    return EDIT


@step
async def edit_apply(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int | None:
    field, code = context.user_data[EDITING]
    movies = services_of(context).movies
    query = update.callback_query
    message = update.effective_message
    if query:
        data = query.data
        if field == "category" and data.startswith("flow:cat:"):
            movie = await movies.set_category(code, int(data.rsplit(":", 1)[1]) or None)
        elif field == "desc" and data == "flow:skip":
            movie = await movies.set_description(code, None)
        else:
            await query.answer("This button doesn't apply here.")
            return None
    elif field == "file":
        movie = await movies.set_file(code, read_file(message))
    elif field == "category":
        raise ValidationError("Use the buttons to choose a category.")
    elif not message.text:
        raise ValidationError("Send text.")
    elif field == "title":
        movie = await movies.set_title(code, message.text)
    elif field == "desc":
        movie = await movies.set_description(code, message.text)
    else:
        movie = await movies.set_code(code, parse_code(message.text))
    _clear(context)
    await views.show_movie(update, context, movie.code)
    return ConversationHandler.END


# --- categories ---


@step
async def category_new(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    _clear(context)
    await show(update, "Send the name of the new category.", keyboard(_CANCEL))
    return CATEGORY_NAME


@step
async def category_rename(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    category = await services_of(context).categories.get(int(context.match.group(1)))
    _clear(context)
    context.user_data[RENAMING] = category.id
    await show(update, f"Send the new name for {category.name}.", keyboard(_CANCEL))
    return CATEGORY_NAME


@step
async def category_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    categories = services_of(context).categories
    name = update.effective_message.text
    if category_id := context.user_data.get(RENAMING):
        await categories.rename(category_id, name)
    else:
        await categories.create(name)
    _clear(context)
    await views.show_categories(update, context)
    return ConversationHandler.END


# --- find ---


@step
async def find_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    _clear(context)
    await show(update, "Send a code or part of a title.", keyboard(_CANCEL))
    return FIND


@step
async def find_run(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.effective_message.text.strip()
    if text.isascii() and text.isdigit():
        await views.show_movie(update, context, int(text))
    else:
        context.user_data[views.ADMIN_QUERY] = text
        await views.show_movies(update, context, 1, searching=True)
    return ConversationHandler.END


# --- leaving ---


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    _clear(context)
    await show(update, "Cancelled.")
    return ConversationHandler.END


@admin_only
async def back_to_panel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    _clear(context)
    await views.show_panel(update, context)
    return ConversationHandler.END


async def unexpected_file(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text("Finish the current step or send /cancel first.")


def _on(pattern: str, handler: Handler) -> CallbackQueryHandler:
    return CallbackQueryHandler(handler, pattern=f"^{pattern}$")


def admin_conversation() -> ConversationHandler:
    # Also fallbacks, so choosing another action restarts cleanly mid-conversation.
    menu: list[BaseHandler] = [
        CommandHandler("add", add_start),
        _on("adm:add", add_start),
        _on(r"adm:ef:(title|desc|category|code|file):(\d+)", edit_start),
        _on("adm:catnew", category_new),
        _on(r"adm:catren:(\d+)", category_rename),
        _on("adm:find", find_start),
        *music_admin.entry_points(),
    ]
    edit_handlers = [
        MessageHandler(TEXT | FILES, edit_apply),
        _on(r"flow:cat:\d+|flow:skip", edit_apply),
    ]
    return ConversationHandler(
        # A video sent to the bot starts the add flow directly.
        entry_points=[*menu, MessageHandler(MOVIE_FILES, add_file)],
        states={
            FILE: [MessageHandler(FILES, add_file)],
            CODE: [MessageHandler(TEXT, add_code), _on(r"flow:code:(\d+)", add_code)],
            TITLE: [MessageHandler(TEXT, add_title)],
            DESCRIPTION: [MessageHandler(TEXT, add_description), _on("flow:skip", add_description)],
            CATEGORY: [_on(r"flow:cat:(\d+)", add_category)],
            CONFIRM: [_on("flow:save", add_save)],
            NEW_CODE: [MessageHandler(TEXT, add_new_code)],
            EDIT: edit_handlers,
            CATEGORY_NAME: [MessageHandler(TEXT, category_name)],
            FIND: [MessageHandler(TEXT, find_run)],
            **music_admin.states(),
        },
        fallbacks=[
            CommandHandler("cancel", cancel),
            _on("flow:cancel", cancel),
            CommandHandler("admin", back_to_panel),
            _on("adm:panel", back_to_panel),
            *menu,
            MessageHandler(MOVIE_FILES, unexpected_file),
        ],
    )
