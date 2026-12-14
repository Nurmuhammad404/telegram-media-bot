"""Per-user sliding window limit, and the private-chat gate."""

import time
from collections import deque
from collections.abc import Callable
from enum import Enum, auto

from telegram import Update
from telegram.constants import ChatType
from telegram.ext import ApplicationHandlerStop, ContextTypes

from bot.context import services_of

LIMITER_KEY = "rate_limiter"


class Verdict(Enum):
    ALLOW = auto()
    WARN = auto()  # first rejected request: tell the user once
    DROP = auto()


class RateLimiter:
    def __init__(
        self, limit: int, window: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.limit = limit
        self.window = window
        self._clock = clock
        self._hits: dict[int, deque[float]] = {}
        self._warned: set[int] = set()
        self._next_prune = clock() + window

    def check(self, user_id: int) -> Verdict:
        now = self._clock()
        if now >= self._next_prune:
            self._prune(now)
        hits = self._hits.setdefault(user_id, deque())
        while hits and now - hits[0] >= self.window:
            hits.popleft()
        if len(hits) < self.limit:
            hits.append(now)
            self._warned.discard(user_id)
            return Verdict.ALLOW
        if user_id in self._warned:
            return Verdict.DROP
        self._warned.add(user_id)
        return Verdict.WARN

    def _prune(self, now: float) -> None:
        for user_id in [u for u, h in self._hits.items() if not h or now - h[-1] >= self.window]:
            del self._hits[user_id]
            self._warned.discard(user_id)
        self._next_prune = now + self.window


async def guard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Stop processing for non-private chats and for users over the limit."""
    user, chat = update.effective_user, update.effective_chat
    if user is None or chat is None or chat.type != ChatType.PRIVATE:
        raise ApplicationHandlerStop
    verdict = context.bot_data[LIMITER_KEY].check(user.id)
    if verdict is Verdict.ALLOW or await services_of(context).admins.is_admin(user.id):
        return
    text = "Too many requests. Please wait a minute and try again."
    if update.callback_query:
        await update.callback_query.answer(text)
    elif verdict is Verdict.WARN and update.effective_message:
        await update.effective_message.reply_text(text)
    raise ApplicationHandlerStop
