"""What the wave 3 fulfilment and delivery order checks read, wired on a tenant's session
(`orders`' `FulfilmentFacts` port).

Stock is asked of `inventory`, appointments of `scheduling`, documents of `documents`, the
contact's address of `contacts` and the delivery of orders' own store. Nothing here changes
anything: every answer is a fact the check judges.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.inventory.wiring import OrderStock, inventory_service
from connect.composition.scheduling.wiring import OrderSchedule, scheduling_service
from connect.integrations.ports import (
    AddressCheck,
    NotConnected,
    OutsideSystemError,
    PostalAddress,
)
from connect.modules.contacts.application.contacts import ContactService
from connect.modules.contacts.infrastructure.repository import SqlContactStore
from connect.modules.documents.infrastructure.repository import SqlDocumentStore
from connect.modules.orders.domain.delivery_checks import (
    ShipTo,
    address_gaps,
    address_text_gaps,
    mismatched_items,
    postal_gaps,
    unheld_items,
)
from connect.modules.orders.domain.orders import Order
from connect.modules.orders.infrastructure.delivery import DeliveryRow, SqlDeliveryStore
from connect.platform.common.errors import NotFoundError

ORDER_OWNER = "order"
CONFIRMED = frozenset({"confirmed", "en_route", "done"})


class _NoLists:
    async def current(self, tenant_id: UUID) -> tuple[()]:
        return ()


class OrderFulfilmentFacts:
    """`FulfilmentFacts`: what the fulfilment and delivery checks read of an order."""

    def __init__(self, session: AsyncSession, postal: AddressCheck | None = None) -> None:
        self._postal = postal
        self._stock = OrderStock(session)
        self._inventory = inventory_service(session)
        self._scheduling = scheduling_service(session)
        self._schedule = OrderSchedule(session)
        self._documents = SqlDocumentStore(session)
        self._deliveries = SqlDeliveryStore(session)
        self._contacts = ContactService(SqlContactStore(session), _NoLists())  # type: ignore[arg-type]

    async def stock_unheld(self, order: Order) -> tuple[str, ...]:
        return unheld_items(order.items, await self._stock.holds(order.tenant_id, order.id))

    async def equipment_mismatch(self, order: Order) -> tuple[str, ...]:
        holds = await self._stock.holds(order.tenant_id, order.id)
        codes: dict[UUID, tuple[str, ...]] = {}
        for item_id in {h.item_id for h in holds}:
            try:
                item = await self._inventory.item(order.tenant_id, item_id)
            except NotFoundError:
                continue
            codes[item_id] = (item.code, item.billing_code)
        return mismatched_items(order.items, holds, codes)

    async def address_gaps(self, order: Order) -> tuple[str, ...]:
        """A booked delivery appointment's address is a line, checked as a line; otherwise
        the contact's own address is checked in its parts."""
        booked = await self._schedule.delivery_address(order)
        if booked:
            return address_text_gaps(booked)
        person = await self._contacts.get(order.tenant_id, order.contact_id)
        if person is None or person.tenant_id != order.tenant_id:
            return ("the contact is not found",)
        return address_gaps(ShipTo(person.address, person.city, person.state, person.zip))

    async def postal_gaps(self, order: Order) -> tuple[str, ...] | None:
        """The postal service's answer on the contact's address (the live check behind
        `address_deliverable`). None when no postal account is set up; a check never
        changes the address."""
        if self._postal is None:
            return None
        person = await self._contacts.get(order.tenant_id, order.contact_id)
        if person is None or person.tenant_id != order.tenant_id:
            return ("the contact is not found",)
        shipto = ShipTo(person.address, person.city, person.state, person.zip)
        structural = address_gaps(shipto)
        if structural:
            return structural
        port = self._postal
        asked = PostalAddress(
            line1=shipto.line1.strip(),
            city=shipto.city.strip(),
            state=shipto.state.strip().upper(),
            postal_code=shipto.zip.strip(),
        )
        try:
            result = await asyncio.to_thread(port.check, asked)
        except NotConnected:
            return None
        except OutsideSystemError:
            return ("the postal service is not answering now",)
        return postal_gaps(result.verdict, result.changed, result.notes)

    async def appointment_confirmed(self, order: Order) -> bool:
        found = await self._scheduling.kept_for_order(order.tenant_id, order.id)
        return any(a.status in CONFIRMED for a in found)

    async def delivery_proof(self, order: Order) -> bool:
        found = await self._deliveries.get(order.tenant_id, order.id)
        return found is not None and found.proof_document_id is not None

    async def continued_use_received(self, order: Order) -> Mapping[str, date]:
        documents, _total = await self._documents.of_owner(
            order.tenant_id, ORDER_OWNER, order.id, include_inactive=False, limit=500, offset=0
        )
        newest: dict[str, date] = {}
        for document in documents:
            day = document.received_at.date()
            kind = document.kind.upper()
            if kind not in newest or day > newest[kind]:
                newest[kind] = day
        return newest


class IntakeDeliveredOrders:
    """Intake's `DeliveredOrders` port: when orders were delivered, asked of orders'
    deliveries."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def delivered_at(
        self, tenant_id: UUID, order_ids: Sequence[UUID]
    ) -> dict[UUID, datetime]:
        if not order_ids:
            return {}
        rows = await self._session.execute(
            select(DeliveryRow.order_id, DeliveryRow.delivered_at).where(
                DeliveryRow.tenant_id == tenant_id,
                DeliveryRow.status == "delivered",
                DeliveryRow.delivered_at.is_not(None),
                DeliveryRow.order_id.in_(list(order_ids)),
            )
        )
        return {order_id: at for order_id, at in rows if at is not None}
