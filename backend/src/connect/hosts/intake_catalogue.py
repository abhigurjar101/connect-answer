"""Intake's `Catalogue` port, wired to the inventory items on a tenant's session.

Intake matches each order line to an item the client stocks by its billing (HCPCS) code.
It never imports `inventory`; this host reads the items and hands Intake only what matching
needs (`CatalogueItem`).
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.intake.domain.catalogue import CatalogueItem
from connect.modules.intake.domain.fields import normalise
from connect.modules.inventory.domain.stock import Item
from connect.modules.inventory.infrastructure.repository import SqlInventoryStore

MOST = 200


def _entry(item: Item) -> CatalogueItem:
    return CatalogueItem(
        id=item.id,
        code=item.code,
        name=item.name,
        billing_code=item.billing_code,
        active=item.active,
    )


class InventoryCatalogue:
    def __init__(self, session: AsyncSession) -> None:
        self._items = SqlInventoryStore(session)

    async def items_for(self, tenant_id: UUID, codes: Sequence[str]) -> list[CatalogueItem]:
        wanted = {normalise("code", code) for code in codes if code.strip()}
        found: dict[UUID, CatalogueItem] = {}
        for code in sorted(wanted):
            items, _total = await self._items.items(
                tenant_id, search=code, active_only=False, limit=MOST, offset=0
            )
            for item in items:
                if normalise("code", item.billing_code) == code:
                    found[item.id] = _entry(item)
        return list(found.values())

    async def search(self, tenant_id: UUID, text: str, *, limit: int) -> list[CatalogueItem]:
        items, _total = await self._items.items(
            tenant_id, search=text, active_only=True, limit=max(1, min(limit, MOST)), offset=0
        )
        return [_entry(item) for item in items]
