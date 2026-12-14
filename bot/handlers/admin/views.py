"""Screens shared by the panel and the conversations."""

from telegram import Update
from telegram.ext import ContextTypes

from bot.context import services_of
from bot.handlers.replies import show
from bot.keyboards.admin import (
    BACK_TO_PANEL,
    categories_admin_keyboard,
    movie_keyboard,
    panel_keyboard,
)
from bot.keyboards.catalog import movie_list_keyboard
from bot.models import AdminRole, Movie

ADMIN_QUERY = "admin_query"


def movie_details(movie: Movie) -> str:
    size = f"{movie.file_size / 1_000_000:.1f} MB" if movie.file_size else "unknown"
    return "\n".join(
        [
            f"{movie.code} · {movie.title}",
            f"Category: {movie.category.name if movie.category else '-'}",
            f"Type: {movie.file_type} ({size})",
            f"Requests: {movie.views_count}",
            f"Uploaded: {movie.created_at:%Y-%m-%d %H:%M} UTC",
            "",
            movie.description or "No description.",
        ]
    )


async def show_panel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    admin = await services_of(context).admins.get_active(update.effective_user.id)
    is_owner = admin is not None and admin.role is AdminRole.OWNER
    await show(update, "Admin panel", panel_keyboard(is_owner=is_owner))


async def show_movie(update: Update, context: ContextTypes.DEFAULT_TYPE, code: int) -> None:
    movie = await services_of(context).movies.get(code)
    await show(update, movie_details(movie), movie_keyboard(movie.code))


async def show_movies(
    update: Update, context: ContextTypes.DEFAULT_TYPE, number: int, *, searching: bool = False
) -> None:
    movies = services_of(context).movies
    if searching:
        page = await movies.search(context.user_data.get(ADMIN_QUERY, ""), number)
    else:
        page = await movies.browse(number)
    markup = movie_list_keyboard(
        page,
        item_prefix="adm:view",
        page_prefix="adm:found" if searching else "adm:list",
        back=BACK_TO_PANEL,
    )
    heading = f"{page.total_items} movie(s)" if page.total_items else "No movies found."
    await show(update, heading, markup)


async def show_categories(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    categories = await services_of(context).categories.list_with_counts()
    heading = "Categories" if categories else "No categories yet."
    await show(update, heading, categories_admin_keyboard(categories))
