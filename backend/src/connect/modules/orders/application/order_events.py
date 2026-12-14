"""What happens, in the same transaction, when an order is made, its type changes or its
status moves: the event goes to the tenant's outbox and a new order gets its type's default
lines. The type's message for the event, when it is set to go on its own, is sent by the
outbox worker from the event (`composition/orders/order_types.py`), so a text that fails never
undoes the order's change."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from connect.modules.orders.application.order_types import OrderTypeService
from connect.modules.orders.domain.events import (
    ORDER_CREATED,
    ORDER_STATUS_CHANGED,
    ORDER_TYPE_CHANGED,
    created_payload,
    status_changed_payload,
    type_changed_payload,
)
from connect.modules.orders.domain.orders import Order, OrderStatus
from connect.platform.common.time import utcnow
from connect.platform.messaging.ports import OutboxWriter


class OrderEventFanout:
    """Implements `OrderEvents`."""

    def __init__(
        self,
        outbox: OutboxWriter | None,
        types: OrderTypeService | None = None,
        *,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._outbox = outbox
        self._types = types
        self._now = now

    async def created(self, order: Order, *, by: UUID | None, by_module: str) -> None:
        if self._types is not None:
            await self._types.add_default_lines(order, by=by)
        if self._outbox is not None:
            self._outbox.append(
                tenant_id=order.tenant_id,
                event_type=ORDER_CREATED,
                payload=created_payload(order, by=by, by_module=by_module),
                occurred_at=self._now(),
            )

    async def type_changed(self, order: Order, before: str, *, by: UUID | None) -> None:
        if self._outbox is not None:
            self._outbox.append(
                tenant_id=order.tenant_id,
                event_type=ORDER_TYPE_CHANGED,
                payload=type_changed_payload(order, before, by=by),
                occurred_at=self._now(),
            )

    async def status_changed(
        self,
        order: Order,
        from_status: OrderStatus,
        to_status: OrderStatus,
        *,
        by: UUID | None,
        by_module: str,
    ) -> None:
        if self._outbox is not None:
            self._outbox.append(
                tenant_id=order.tenant_id,
                event_type=ORDER_STATUS_CHANGED,
                payload=status_changed_payload(
                    order, from_status, to_status, by=by, by_module=by_module
                ),
                occurred_at=self._now(),
            )
