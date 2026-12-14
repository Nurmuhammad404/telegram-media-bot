"""Catalog browsing and title search."""

from telegram import Update
from telegram.ext import ContextTypes

from bot.context import services_of
from bot.handlers.music.user import MUSIC_MODE
from bot.handlers.replies import show
from bot.keyboards.catalog import categories_keyboard, movie_list_keyboard

SEARCH_QUERY = "search_query"
AWAITING_SEARCH = "awaiting_search"


async def catalog_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.pop(MUSIC_MODE, None)
    categories = await services_of(context).categories.list_with_counts()
    if any(total for _, total in categories):
        await show(update, "Choose a category:", categories_keyboard(categories))
    else:
        await _show_page(update, context, category_id=0, number=1)


async def page_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    category_id, number = map(int, context.match.groups())
    await _show_page(update, context, category_id=category_id, number=number)


async def _show_page(
    update: Update, context: ContextTypes.DEFAULT_TYPE, *, category_id: int, number: int
) -> None:
    services = services_of(context)
    title = "All movies"
    if category_id:
        title = (await services.categories.get(category_id)).name
    page = await services.movies.browse(number, category_id or None)
    if not page.items:
        await show(update, "There are no movies here yet.")
        return
    has_categories = any(t for _, t in await services.categories.list_with_counts())
    markup = movie_list_keyboard(
        page,
        item_prefix="mv",
        page_prefix=f"cat:{category_id}",
        back=("« Categories", "cats") if has_categories else None,
    )
    await show(update, f"{title} ({page.total_items})", markup)


async def search_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.pop(MUSIC_MODE, None)
    query = " ".join(context.args or [])
    if not query:
        context.user_data[AWAITING_SEARCH] = True
        await update.effective_message.reply_text("Send me the title (or part of it).")
        return
    await run_search(update, context, query)


async def run_search(update: Update, context: ContextTypes.DEFAULT_TYPE, query: str) -> None:
    context.user_data.pop(AWAITING_SEARCH, None)
    context.user_data[SEARCH_QUERY] = query
    await _show_results(update, context, 1)


async def search_page_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if SEARCH_QUERY not in context.user_data:
        await update.callback_query.answer("Please search again.")
        return
    await _show_results(update, context, int(context.match.group(1)))


async def _show_results(update: Update, context: ContextTypes.DEFAULT_TYPE, number: int) -> None:
    page = await services_of(context).movies.search(context.user_data[SEARCH_QUERY], number)
    if not page.items:
        await show(update, "Movie not found.")
        return
    markup = movie_list_keyboard(page, item_prefix="mv", page_prefix="s")
    await show(update, f"Found {page.total_items}:", markup)
