from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from bot.services.music_service.music_metadata import (
    apple_search_link,
    spotify_link,
    youtube_link,
)
from bot.services.music_service.types import Candidate


def results_keyboard(candidates: list[Candidate]) -> InlineKeyboardMarkup:
    """One row of listening links per result; no state to expire."""
    rows = []
    for number, c in enumerate(candidates, start=1):
        apple = c.store_url or apple_search_link(c.title, c.artist)
        row = [
            InlineKeyboardButton(f"{number} ▶️ YouTube", url=youtube_link(c.title, c.artist)),
            InlineKeyboardButton("Spotify", url=spotify_link(c.title, c.artist)),
            InlineKeyboardButton("Apple Music", url=apple),
        ]
        if c.article_url:
            row.append(InlineKeyboardButton("Info", url=c.article_url))
        rows.append(row)
    return InlineKeyboardMarkup(rows)
