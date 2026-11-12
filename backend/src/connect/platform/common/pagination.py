"""Cursor pagination shared by module queries."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Page[T]:
    items: list[T]
    next_cursor: str | None


def page_from[T](window: Sequence[T], *, limit: int, cursor_of: Callable[[T], str]) -> Page[T]:
    """Build a page from a window that may contain one extra row."""
    if len(window) > limit:
        visible = list(window[:limit])
        return Page(items=visible, next_cursor=cursor_of(visible[-1]))
    return Page(items=list(window), next_cursor=None)
