from telegram import InlineKeyboardButton, InlineKeyboardMarkup

NOOP = "noop"


def button(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text, callback_data=data)


def keyboard(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([row for row in rows if row])


def pager(prefix: str, number: int, total_pages: int) -> list[InlineKeyboardButton]:
    """Navigation row; the page number is appended to `prefix`."""
    if total_pages <= 1:
        return []
    row = []
    if number > 1:
        row.append(button("◀️", f"{prefix}:{number - 1}"))
    row.append(button(f"{number}/{total_pages}", NOOP))
    if number < total_pages:
        row.append(button("▶️", f"{prefix}:{number + 1}"))
    return row
