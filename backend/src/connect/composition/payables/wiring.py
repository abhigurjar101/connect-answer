"""Payables, and the wiring from its ports to the modules around it.

`payables` imports no other module. Here, on the tenant's session: an item is read from
`inventory` and stock received through inventory's own service (a movement per receipt
line, or per serial unit); a person's role is asked of `tenants`; a mismatch is raised
as a "Needs you" item in `workqueue`; a receipt's cost becomes the item's cost in
inventory. No bank or payment provider is reached; an order is sent to its vendor through
the `VendorOrdering` port (`composition/payables/purchasing.py`: a local fake only). Where an
inbound parcel is, is asked of the carrier through the `Shipper` port as
`composition/orders/shipping.py` wires it. No other module imports payables.

Invoice files are read with intake's document tools (`build_outside`): the document
reader for the words, the field reader for the values, page pictures to count pages. A bill
line is linked to an order of `orders`, looked up here by id or number; a linked order's
contact name (`contacts`) and claim numbers (`billing`) are read here when asked.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.intake.wiring import build_outside
from connect.composition.inventory.wiring import inventory_service
from connect.composition.orders.shipping import build_shipping
from connect.composition.orders.wiring import FormPeople
from connect.composition.payables.purchasing import build_vendor_ordering
from connect.composition.workqueue.wiring import TenantMembers, workqueue_service
from connect.integrations.documents.pages import DocumentPages
from connect.integrations.ports import Shipper, VendorOrdering
from connect.modules.billing.infrastructure.models import ClaimRow
from connect.modules.inventory.domain.stock import Actor as StockActor
from connect.modules.orders.application.ports import OrderFilter
from connect.modules.orders.domain.orders import Order
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.modules.payables.api.dependencies import PayablesRuntime
from connect.modules.payables.application.details import DetailService
from connect.modules.payables.application.invoices import (
    InvoiceChecks,
    InvoiceReader,
    InvoiceService,
    OrderFacts,
)
from connect.modules.payables.application.ports import ItemFacts
from connect.modules.payables.application.service import PayablesService
from connect.modules.payables.domain.records import Bill
from connect.modules.payables.infrastructure.details import SqlDetailStore
from connect.modules.payables.infrastructure.invoice_reader import PortInvoiceReader
from connect.modules.payables.infrastructure.invoice_repository import SqlInvoiceStore
from connect.modules.payables.infrastructure.repository import SqlPayablesStore
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.common.errors import NotFoundError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings

OWNER = "payables"
BILL_RECORD = "payables_bill"
"""How a bill is named as the record of a "Needs you" item."""


class PayablesInventory:
    def __init__(self, session: AsyncSession) -> None:
        self._inventory = inventory_service(session)

    async def item(self, tenant_id: UUID, item_id: UUID) -> ItemFacts | None:
        try:
            found = await self._inventory.item(tenant_id, item_id)
        except NotFoundError:
            return None
        return ItemFacts(
            id=found.id,
            code=found.code,
            name=found.name,
            active=found.active,
            serialized=found.serialized,
            lot_tracked=found.lot_tracked,
            unit=found.unit,
            purchase_unit=found.purchase_unit,
            units_per_purchase=found.units_per_purchase,
        )

    async def receive(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        item_id: UUID,
        location_id: UUID,
        quantity: int,
        lot: str,
        expires_on: date | None,
        serials: Sequence[str],
        reason: str,
    ) -> list[UUID]:
        moved = await self._inventory.receive(
            tenant_id,
            StockActor(user_id=by, module=OWNER),
            item_id=item_id,
            location_id=location_id,
            quantity=quantity,
            lot=lot,
            expires_on=expires_on,
            serials=serials,
            reason=reason,
        )
        return [m.id for m in moved]

    async def record_cost(
        self, tenant_id: UUID, by: UUID, *, item_id: UUID, unit_cost: int, currency: str
    ) -> None:
        await self._inventory.set_cost(
            tenant_id, StockActor(user_id=by, module=OWNER), item_id, unit_cost, currency
        )


class PayablesNeedsYou:
    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def raise_item(self, bill: Bill, kind: str, summary: str) -> None:
        await self._work.raise_item(
            WorkItem(
                id=uuid4(),
                tenant_id=bill.tenant_id,
                kind=kind,
                record_type=BILL_RECORD,
                record_id=bill.id,
                summary=summary,
                raised_by="three_way_match",
                raised_by_module=OWNER,
                opened_at=utcnow(),
                details={"bill_id": str(bill.id), "issues": list(bill.issues)},
                source="payables",
            )
        )


def _order_facts(
    order: Order, *, patient_name: str = "", claim_numbers: tuple[str, ...] = ()
) -> OrderFacts:
    return OrderFacts(
        id=order.id,
        number=order.number,
        items=tuple((item.id, item.code, item.quantity) for item in order.items),
        order_type=order.order_type,
        patient_name=patient_name,
        claim_numbers=claim_numbers,
    )


class PayablesOrders:
    """`OrderLookup`: an order of `orders`, by id or by number. By id it also says whom
    the order is for (`contacts`) and its claims that still bill (`billing`)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._orders = SqlOrderStore(session)
        self._people = FormPeople(session)

    async def order(self, tenant_id: UUID, order_id: UUID) -> OrderFacts | None:
        found = await self._orders.get(tenant_id, order_id)
        if found is None or found.tenant_id != tenant_id:
            return None
        person = await self._people.person(tenant_id, found.contact_id)
        claims = await self._session.scalars(
            select(ClaimRow.number)
            .where(
                ClaimRow.tenant_id == tenant_id,
                ClaimRow.order_id == order_id,
                ClaimRow.status.not_in(("void", "corrected")),
            )
            .order_by(ClaimRow.created_at.desc())
            .limit(5)
        )
        return _order_facts(
            found,
            patient_name=person.name if person is not None else "",
            claim_numbers=tuple(claims.all()),
        )

    async def by_number(self, tenant_id: UUID, number: str) -> list[OrderFacts]:
        found, _total = await self._orders.page(
            tenant_id, OrderFilter(number=number[:40]), limit=10, offset=0
        )
        return [_order_facts(order) for order in found]


def payables_with(
    session: AsyncSession,
    *,
    now: Callable[[], datetime] = utcnow,
    ordering: VendorOrdering | None = None,
    shipper: Shipper | None = None,
) -> PayablesService:
    return PayablesService(
        SqlPayablesStore(session),
        inventory=PayablesInventory(session),
        members=TenantMembers(session),
        queue=PayablesNeedsYou(session),
        ordering=ordering,
        checks=InvoiceChecks(SqlInvoiceStore(session)),
        shipper=shipper,
        now=now,
    )


def invoices_with(
    session: AsyncSession,
    payables: PayablesService,
    *,
    reader: InvoiceReader | None = None,
) -> InvoiceService:
    return InvoiceService(
        SqlInvoiceStore(session), payables, reader=reader, orders=PayablesOrders(session)
    )


def build_invoice_reader(settings: Settings) -> InvoiceReader:
    """Page counts always; reading the values only where intake's document reading is set
    up (the model in our own Azure subscription, or fixed rules on a developer's machine)."""
    outside = build_outside(settings)
    return PortInvoiceReader(
        pages=outside.pages or DocumentPages(), fields=outside.first, words=outside.words
    )


def payables_service(session: AsyncSession) -> PayablesService:
    """Payables with no way to send an order to a vendor: for the loader and reports."""
    return payables_with(session)


def build_payables_runtime(settings: Settings | None = None) -> PayablesRuntime:
    ordering = build_vendor_ordering(settings) if settings is not None else None
    reader = build_invoice_reader(settings) if settings is not None else None
    shipper = build_shipping(settings)[0] if settings is not None else None
    return PayablesRuntime(
        service=lambda session: payables_with(session, ordering=ordering, shipper=shipper),
        invoices=lambda session, payables: invoices_with(session, payables, reader=reader),
        details=details_with,
    )


def details_with(session: AsyncSession, payables: PayablesService) -> DetailService:
    """A vendor's and a purchase order's details, kept with payables' own notes store."""
    return DetailService(
        SqlDetailStore(session), payables, SqlInvoiceStore(session), SqlPayablesStore(session)
    )
