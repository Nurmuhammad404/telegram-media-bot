"""Polite access to free APIs: identified, rate limited and cached."""

import asyncio
import logging
import time
from collections import OrderedDict, deque
from typing import Any

import httpx

log = logging.getLogger(__name__)

_CACHE_SIZE = 500
_CACHE_TTL = 3600


class ProviderUnavailable(Exception):
    """The service is rate limited, unreachable or returned nonsense."""


class Limiter:
    """At most `limit` requests per `period`; waits up to `max_wait` for a turn."""

    def __init__(self, limit: int, period: float, max_wait: float = 0) -> None:
        self.limit, self.period, self.max_wait = limit, period, max_wait
        self._starts: deque[float] = deque()
        self._blocked_until = 0.0

    async def acquire(self) -> None:
        now = time.monotonic()
        while self._starts and self._starts[0] <= now - self.period:
            self._starts.popleft()
        start = max(now, self._blocked_until)
        if len(self._starts) >= self.limit:
            start = max(start, self._starts[-self.limit] + self.period)
        if start - now > self.max_wait:
            raise ProviderUnavailable("rate limit reached")
        self._starts.append(start)
        await asyncio.sleep(start - now)

    def block(self, seconds: float) -> None:
        """Honor a server's request to slow down."""
        self._blocked_until = time.monotonic() + seconds


class ApiClient:
    def __init__(self, http: httpx.AsyncClient, *, contact: str = "") -> None:
        self._http = http
        self.contact = contact
        self._agent = f"MediaBot/1.0 ({contact})" if contact else "MediaBot/1.0"
        self._cache: OrderedDict[tuple, tuple[float, Any]] = OrderedDict()

    async def json(
        self,
        url: str,
        limiter: Limiter,
        *,
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
    ) -> Any:
        """GET `params` (cached), or POST `data` when given."""
        key = (url, tuple(sorted((params or {}).items()))) if data is None else None
        if key and (hit := self._cache.get(key)) and hit[0] > time.monotonic():
            return hit[1]
        await limiter.acquire()
        try:
            response = await self._http.request(
                "GET" if data is None else "POST",
                url,
                params=params,
                data=data,
                headers={"User-Agent": self._agent},
                timeout=10,
            )
            if response.status_code in (429, 503):
                retry = response.headers.get("retry-after", "")
                limiter.block(int(retry) if retry.isdigit() else 60)
                raise ProviderUnavailable(f"HTTP {response.status_code}")
            body = response.json()
            if response.is_error and data is None:
                raise ProviderUnavailable(f"HTTP {response.status_code}")
        except (httpx.HTTPError, ValueError) as error:
            # ValueError: not JSON. The message could contain the request URL.
            raise ProviderUnavailable(type(error).__name__) from None
        if key:
            self._cache[key] = (time.monotonic() + _CACHE_TTL, body)
            if len(self._cache) > _CACHE_SIZE:
                self._cache.popitem(last=False)
        return body
