"""The order grid's extra columns for a page of orders (`POST /orders/grid-facts`).

The insurance is the order's own (the policies it bills); the last comment is the newest
of the order's notes, kept by `workqueue`; the referral source is the order's details.
The host gathers them in one go for the page; a part it cannot read comes back empty.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol
from uuid import UUID

from connect.modules.orders.domain.grid import MAX_GRID_ORDERS, GridFacts
from connect.platform.common.errors import ValidationError


class OrderGridFacts(Protocol):
    async def facts(self, tenant_id: UUID, order_ids: Sequence[UUID]) -> Mapping[UUID, GridFacts]:
        """What the host found for each of the orders; an order missing is shown empty."""
        ...


def grid_ids(order_ids: Sequence[UUID]) -> tuple[UUID, ...]:
    found = tuple(dict.fromkeys(order_ids))
    if len(found) > MAX_GRID_ORDERS:
        raise ValidationError(f"ask for at most {MAX_GRID_ORDERS} orders at a time")
    return found


async def grid_facts(
    source: OrderGridFacts | None, tenant_id: UUID, order_ids: Sequence[UUID]
) -> list[GridFacts]:
    """One row per order asked for, in the order asked. With no source, every row is empty."""
    ids = grid_ids(order_ids)
    found = await source.facts(tenant_id, ids) if source is not None and ids else {}
    return [found.get(order_id) or GridFacts(order_id) for order_id in ids]
