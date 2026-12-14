from telegram import InlineKeyboardMarkup

from bot.keyboards.common import button, keyboard
from bot.models import Category

BACK_TO_PANEL = ("« Admin panel", "adm:panel")


def panel_keyboard(*, is_owner: bool) -> InlineKeyboardMarkup:
    return keyboard(
        [button("➕ Add movie", "adm:add")],
        [button("📚 All movies", "adm:list:1"), button("🔎 Find", "adm:find")],
        [button("🗂 Categories", "adm:cats"), button("📊 Statistics", "adm:stats")],
        [button("🎵 Music library", "adm:songs:1")],
        [button("👤 Admins", "adm:admins")] if is_owner else [],
    )


def movie_keyboard(code: int) -> InlineKeyboardMarkup:
    return keyboard(
        [button("▶️ Send me this file", f"mv:{code}")],
        [button("Title", f"adm:ef:title:{code}"), button("Description", f"adm:ef:desc:{code}")],
        [button("Category", f"adm:ef:category:{code}"), button("Code", f"adm:ef:code:{code}")],
        [button("Replace file", f"adm:ef:file:{code}"), button("🗑 Delete", f"adm:del:{code}")],
        [button(*BACK_TO_PANEL)],
    )


def confirm_keyboard(yes: str, no: str) -> InlineKeyboardMarkup:
    return keyboard([button("Yes, delete", yes), button("Keep", no)])


def categories_admin_keyboard(categories: list[tuple[Category, int]]) -> InlineKeyboardMarkup:
    return keyboard(
        *[[button(f"{c.name} ({total})", f"adm:cat:{c.id}")] for c, total in categories],
        [button("➕ New category", "adm:catnew")],
        [button(*BACK_TO_PANEL)],
    )


def category_keyboard(category_id: int) -> InlineKeyboardMarkup:
    return keyboard(
        [
            button("Rename", f"adm:catren:{category_id}"),
            button("🗑 Delete", f"adm:catdel:{category_id}"),
        ],
        [button("« Categories", "adm:cats")],
    )


def category_picker(categories: list[tuple[Category, int]]) -> InlineKeyboardMarkup:
    return keyboard(
        *[[button(category.name, f"flow:cat:{category.id}")] for category, _ in categories],
        [button("No category", "flow:cat:0")],
        [button("Cancel", "flow:cancel")],
    )
