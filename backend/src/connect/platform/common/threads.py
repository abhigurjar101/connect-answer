"""Running blocking vendor calls from async code without stalling the event loop.

Vendor adapters (mail, payments, language models, page reading) are synchronous. Async use
cases call them through `asyncio.to_thread`, and read their streams through
`iterate_in_thread`.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Iterator


class _End:
    pass


_END = _End()


async def iterate_in_thread[T](items: Iterator[T]) -> AsyncGenerator[T]:
    """Each item of a blocking iterator, fetched in a worker thread. Leaving early closes
    the source (a generator's `close`), so a vendor stream stops when the reader goes."""
    try:
        while True:
            item = await asyncio.to_thread(next, items, _END)
            if isinstance(item, _End):
                return
            yield item
    finally:
        close = getattr(items, "close", None)
        if callable(close):
            await asyncio.to_thread(close)
