"""A small in-memory copy of finished clips, so the API can answer byte ranges.

OpenRouter's content URL ignores ``Range`` and sends no length, but Safari/iOS
only play a video served with ``206 Partial Content``. So the API fetches the
clip from the provider once, keeps it in this process's memory for a while, and
slices ranges from it. Nothing is written to storage; a restart simply refetches.

Bounded by total bytes (LRU) and by a TTL, and never past the provider's expiry.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable

MAX_CLIP_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 512 * 1024 * 1024
TTL_SECONDS = 30 * 60

_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


class ClipTooLarge(Exception):
    pass


class ClipCache:
    def __init__(self) -> None:
        self._items: OrderedDict[str, tuple[float, bytes]] = OrderedDict()
        self._locks: dict[str, asyncio.Lock] = {}
        self._total = 0

    def _get(self, key: str) -> bytes | None:
        item = self._items.get(key)
        if item is None:
            return None
        expires, data = item
        if expires < time.monotonic():
            self._drop(key)
            return None
        self._items.move_to_end(key)
        return data

    def _drop(self, key: str) -> None:
        item = self._items.pop(key, None)
        if item is not None:
            self._total -= len(item[1])

    def _put(self, key: str, data: bytes, ttl: float) -> None:
        self._drop(key)
        self._items[key] = (time.monotonic() + ttl, data)
        self._total += len(data)
        while self._total > MAX_TOTAL_BYTES and len(self._items) > 1:
            oldest = next(iter(self._items))
            self._drop(oldest)

    async def get_or_fetch(
        self, key: str, fetch: Callable[[], Awaitable[bytes]], *, ttl: float = TTL_SECONDS
    ) -> bytes:
        """One fetch per clip even when the player fires parallel range requests."""

        data = self._get(key)
        if data is not None:
            return data
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            data = self._get(key)
            if data is None:
                data = await fetch()
                if ttl > 0:
                    self._put(key, data, ttl)
        self._locks.pop(key, None)
        return data


def parse_range(header: str | None, size: int) -> tuple[int, int] | None | bool:
    """``(start, end)`` inclusive for a satisfiable single range, ``None`` for no
    (or an ignorable) Range header, ``False`` when it cannot be satisfied."""

    if not header:
        return None
    match = _RANGE.match(header.strip())
    if not match or size == 0:
        return None  # multi-range or junk: serve the whole file
    first, last = match.groups()
    if first == "" and last == "":
        return None
    if first == "":  # suffix: the last N bytes
        length = int(last)
        if length == 0:
            return False
        return max(size - length, 0), size - 1
    start = int(first)
    end = int(last) if last else size - 1
    if start >= size or end < start:
        return False
    return start, min(end, size - 1)


clip_cache = ClipCache()
