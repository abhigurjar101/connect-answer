"""The events orders announces through the tenant's outbox, in the same transaction as the
change: an order was made, its type changed, its status moved. A payload names the order
by id and number, its type and statuses, and who made the change (a person's id or a
module's name); never the contact, an item's diagnosis or any medical detail. The outbox
worker hands each event to a handler registered for its type; one with no handler is
marked published.
"""

from __future__ import annotations

from uuid import UUID

from connect.modules.orders.domain.orders import Order, OrderStatus

ORDER_CREATED = "orders.order_created"
ORDER_TYPE_CHANGED = "orders.order_type_changed"
ORDER_STATUS_CHANGED = "orders.order_status_changed"
EVENT_TYPES = (ORDER_CREATED, ORDER_TYPE_CHANGED, ORDER_STATUS_CHANGED)


def _by(by: UUID | None, by_module: str) -> dict[str, object]:
    return {"by_user": str(by) if by else None, "by_module": by_module}


def created_payload(order: Order, *, by: UUID | None, by_module: str) -> dict[str, object]:
    return {
        "order_id": str(order.id),
        "number": order.number,
        "order_type": order.order_type,
        "status": order.status,
        "source": order.source,
        "made_from": order.made_from,
        **_by(by, by_module),
    }


def type_changed_payload(order: Order, before: str, *, by: UUID | None) -> dict[str, object]:
    return {
        "order_id": str(order.id),
        "number": order.number,
        "from_type": before,
        "to_type": order.order_type,
        **_by(by, ""),
    }


def status_changed_payload(
    order: Order,
    from_status: OrderStatus,
    to_status: OrderStatus,
    *,
    by: UUID | None,
    by_module: str,
) -> dict[str, object]:
    return {
        "order_id": str(order.id),
        "number": order.number,
        "order_type": order.order_type,
        "from_status": from_status,
        "to_status": to_status,
        **_by(by, by_module),
    }
