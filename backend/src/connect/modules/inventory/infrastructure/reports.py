"""Read-only stock figures, for the reports `reporting` runs. Nothing here changes a
record. An item is low when what is available (on hand less held for orders) is at or
below its reorder point, and it has one."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.inventory.infrastructure.models import ItemRow, StockRow


class SqlInventoryReports:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def stock_on_hand(
        self, tenant_id: UUID, *, low_only: bool = False, location_id: UUID | None = None
    ) -> list[dict[str, Any]]:
        """Each active item's stock, in all locations or one."""
        join: list[Any] = [StockRow.item_id == ItemRow.id, StockRow.tenant_id == tenant_id]
        if location_id is not None:
            join.append(StockRow.location_id == location_id)
        on_hand = func.coalesce(func.sum(StockRow.on_hand), 0)
        allocated = func.coalesce(func.sum(StockRow.allocated), 0)
        rows = await self._session.execute(
            select(ItemRow.code, ItemRow.name, ItemRow.reorder_point, on_hand, allocated)
            .outerjoin(StockRow, and_(*join))
            .where(ItemRow.tenant_id == tenant_id, ItemRow.active.is_(True))
            .group_by(ItemRow.id, ItemRow.code, ItemRow.name, ItemRow.reorder_point)
            .order_by(ItemRow.code)
        )
        found: list[dict[str, Any]] = []
        for code, name, reorder, held, out in rows:
            available = int(held) - int(out)
            low = reorder > 0 and available <= reorder
            if low_only and not low:
                continue
            found.append(
                {
                    "code": code,
                    "name": name,
                    "on_hand": int(held),
                    "allocated": int(out),
                    "available": available,
                    "reorder_point": int(reorder),
                    "low": "yes" if low else "no",
                }
            )
        return found
