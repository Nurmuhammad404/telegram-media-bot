"""Admin commands and buttons that need no conversation."""

from telegram import Update
from telegram.ext import BaseHandler, CallbackQueryHandler, CommandHandler, ContextTypes

from bot.context import services_of
from bot.handlers.admin import views
from bot.handlers.admin.auth import admin_only
from bot.handlers.replies import show
from bot.keyboards.admin import BACK_TO_PANEL, category_keyboard, confirm_keyboard
from bot.keyboards.common import button, keyboard
from bot.models import AdminRole
from bot.services.movies import parse_code
from bot.utils.errors import ValidationError


def _argument(context: ContextTypes.DEFAULT_TYPE, usage: str) -> str:
    if not context.args or len(context.args) != 1:
        raise ValidationError(f"Usage: {usage}")
    return context.args[0]


@admin_only
async def panel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await views.show_panel(update, context)


@admin_only
async def list_movies(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    number = int(context.match.group(1)) if context.match else 1
    await views.show_movies(update, context, number)


@admin_only
async def found_movies(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await views.show_movies(update, context, int(context.match.group(1)), searching=True)


@admin_only
async def view_movie(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await views.show_movie(update, context, int(context.match.group(1)))


@admin_only
async def edit_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await views.show_movie(update, context, parse_code(_argument(context, "/edit code")))


@admin_only
async def delete_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _ask_delete(update, context, parse_code(_argument(context, "/delete code")))


@admin_only
async def delete_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _ask_delete(update, context, int(context.match.group(1)))


async def _ask_delete(update: Update, context: ContextTypes.DEFAULT_TYPE, code: int) -> None:
    movie = await services_of(context).movies.get(code)
    await show(
        update,
        f"Delete {movie.code} · {movie.title}?",
        confirm_keyboard(f"adm:delok:{code}", f"adm:view:{code}"),
    )


@admin_only
async def delete_confirmed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    code = int(context.match.group(1))
    await services_of(context).movies.delete(code)
    await show(update, f"Movie {code} deleted.", keyboard([button(*BACK_TO_PANEL)]))


@admin_only
async def categories(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await views.show_categories(update, context)


@admin_only
async def category(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    item = await services_of(context).categories.get(int(context.match.group(1)))
    await show(update, f"Category: {item.name}", category_keyboard(item.id))


@admin_only
async def category_delete(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    item = await services_of(context).categories.get(int(context.match.group(1)))
    await show(
        update,
        f"Delete category {item.name}? Its movies are kept without a category.",
        confirm_keyboard(f"adm:catdelok:{item.id}", "adm:cats"),
    )


@admin_only
async def category_delete_confirmed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await services_of(context).categories.delete(int(context.match.group(1)))
    await views.show_categories(update, context)


@admin_only
async def statistics(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    stats = await services_of(context).stats.collect()
    lines = [
        "📊 Statistics",
        f"Users: {stats.users}",
        f"Movies: {stats.movies}",
        f"Categories: {stats.categories}",
        f"Movie requests: {stats.movie_views}",
    ]
    if stats.downloads:
        lines += ["", "Downloads:"]
        lines += [f"  {platform} {status}: {n}" for platform, status, n in stats.downloads]
    if stats.top_movies:
        lines += ["", "Most requested:"]
        lines += [f"  {m.code} · {m.title} ({m.views_count})" for m in stats.top_movies]
    await show(update, "\n".join(lines), keyboard([button(*BACK_TO_PANEL)]))


@admin_only
async def admins(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    service = services_of(context).admins
    me = await service.get_active(update.effective_user.id)
    if me is None or me.role is not AdminRole.OWNER:
        raise ValidationError("Only an owner can manage admins.")
    lines = [f"{a.telegram_id} ({a.role})" for a in await service.list_active()]
    lines += ["", "/addadmin user_id", "/removeadmin user_id", "A user gets their ID with /id."]
    await show(update, "\n".join(lines), keyboard([button(*BACK_TO_PANEL)]))


async def _change_admin(
    update: Update, context: ContextTypes.DEFAULT_TYPE, *, add: bool
) -> None:
    command = "/addadmin" if add else "/removeadmin"
    raw = _argument(context, f"{command} user_id")
    if not (raw.isascii() and raw.isdigit() and len(raw) <= 18):
        raise ValidationError("A user ID is a positive number.")
    service = services_of(context).admins
    action = service.add if add else service.remove
    await action(int(raw), by_telegram_id=update.effective_user.id)
    await update.effective_message.reply_text(f"Admin {'added' if add else 'removed'}: {raw}")


@admin_only
async def add_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _change_admin(update, context, add=True)


@admin_only
async def remove_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _change_admin(update, context, add=False)


def panel_handlers() -> list[BaseHandler]:
    commands = {
        "admin": panel,
        "list": list_movies,
        "edit": edit_command,
        "delete": delete_command,
        "stats": statistics,
        "addadmin": add_admin,
        "removeadmin": remove_admin,
    }
    buttons = {
        r"adm:panel": panel,
        r"adm:list:(\d+)": list_movies,
        r"adm:found:(\d+)": found_movies,
        r"adm:view:(\d+)": view_movie,
        r"adm:del:(\d+)": delete_button,
        r"adm:delok:(\d+)": delete_confirmed,
        r"adm:cats": categories,
        r"adm:cat:(\d+)": category,
        r"adm:catdel:(\d+)": category_delete,
        r"adm:catdelok:(\d+)": category_delete_confirmed,
        r"adm:stats": statistics,
        r"adm:admins": admins,
    }
    return [
        *(CommandHandler(name, handler) for name, handler in commands.items()),
        *(
            CallbackQueryHandler(handler, pattern=f"^{pattern}$")
            for pattern, handler in buttons.items()
        ),
    ]
