"""Looking things up in a source's published release, for the checks of other modules
(wave 3): the codes on a CMS list (WOPD, prior authorization), the competitive bidding
category of a code and area of a ZIP code, and the policy articles that name a code.

Only the published release is read; a release waiting for approval never is. None means no
release is published, so the caller says "not checked", never "passed".
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from connect.modules.knowledge.application.ports import LibraryStore
from connect.modules.knowledge.domain.library import Item, Release

MAX_CODES = 50
MAX_ROWS = 200


def in_force(item: Item, on: date) -> bool:
    if item.effective_from is not None and item.effective_from > on:
        return False
    return not (item.effective_to is not None and item.effective_to < on)


def _codes(codes: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(c.strip().upper() for c in codes if c.strip()))[:MAX_CODES]


async def published(store: LibraryStore, source: str) -> Release | None:
    return await store.published(source)


async def listed_codes(
    store: LibraryStore, source: str, codes: Sequence[str], on: date
) -> dict[str, str] | None:
    """The codes on a published list keyed by HCPCS code (the WOPD and prior authorization
    lists), in force on the day, with each row's title. None: no release is published."""
    release = await store.published(source)
    if release is None:
        return None
    wanted = _codes(codes)
    found = await store.items_by_key(release.id, wanted) if wanted else []
    return {i.key: i.title for i in found if in_force(i, on)}


async def bidding_categories(
    store: LibraryStore, source: str, codes: Sequence[str], on: date
) -> dict[str, str] | None:
    """Each code's competitive bidding product category, in force on the day."""
    release = await store.published(source)
    if release is None:
        return None
    found: dict[str, str] = {}
    for code in _codes(codes):
        rows, _ = await store.items(release.id, query=code, limit=MAX_ROWS, offset=0)
        for item in rows:
            if code in item.hcpcs and in_force(item, on) and item.key.startswith("hcpcs:"):
                found[code] = str(item.body.get("product_category") or "a product category")
                break
    return found


async def bidding_area(store: LibraryStore, source: str, zip_code: str, on: date) -> str | None:
    """The competitive bidding area of a ZIP code ("" for none). None: nothing published."""
    release = await store.published(source)
    if release is None:
        return None
    text = zip_code.strip()[:5]
    if len(text) != 5 or not text.isdigit():
        return ""
    rows, _ = await store.items(release.id, query=f"zip:{text}", limit=MAX_ROWS, offset=0)
    for item in rows:
        if item.key.startswith(f"zip:{text}") and in_force(item, on):
            return str(item.body.get("area") or item.jurisdiction or "a competitive bidding area")
    return ""


async def articles_naming(
    store: LibraryStore, source: str, codes: Sequence[str]
) -> tuple[Release, list[Item]] | None:
    """The published articles that name any of the codes, each once."""
    release = await store.published(source)
    if release is None:
        return None
    found: dict[str, Item] = {}
    for code in _codes(codes):
        rows, _ = await store.items(release.id, query=code, limit=MAX_ROWS, offset=0)
        for item in rows:
            if code in item.hcpcs:
                found.setdefault(item.key, item)
    return release, list(found.values())
