from telegram import InlineKeyboardMarkup

from bot.keyboards.common import button, keyboard, pager
from bot.models import Category, Movie
from bot.services.pagination import Page
from bot.utils.text import truncate_utf16


def categories_keyboard(categories: list[tuple[Category, int]]) -> InlineKeyboardMarkup:
    rows = [[button("🎬 All movies", "cat:0:1")]]
    rows += [
        [button(f"{category.name} ({total})", f"cat:{category.id}:1")]
        for category, total in categories
        if total
    ]
    return keyboard(*rows)


def movie_list_keyboard(
    page: Page[Movie],
    *,
    item_prefix: str,
    page_prefix: str,
    back: tuple[str, str] | None = None,
) -> InlineKeyboardMarkup:
    rows = [
        [button(truncate_utf16(f"{m.code} · {m.title}", 60), f"{item_prefix}:{m.code}")]
        for m in page.items
    ]
    rows.append(pager(page_prefix, page.number, page.total_pages))
    if back:
        rows.append([button(*back)])
    return keyboard(*rows)
