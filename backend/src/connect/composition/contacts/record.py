"""The ports around a contact's record, wired to the modules that answer them.

Contacts imports none of these modules. Here, on the tenant's session: open orders and the
first order of a quick add are asked of `orders` (its own service, so an order is checked
and numbered as any other); the equipment on file is read from `orders`' completed orders
and the stock `inventory` consumed for them, with serial numbers; the policies come from
`coverage`; the branches and the organization's name from `tenants`; a face sheet is filed
by `documents` as a Patient Face Sheet; a birthday greeting is sent by `messaging` with
contacts' template, through messaging's one gate.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.contacts.templates import BIRTHDAY
from connect.composition.contacts.templates import OWNER as TEMPLATE_OWNER
from connect.composition.documents.wiring import document_service, object_store
from connect.composition.messaging.wiring import messaging_services
from connect.composition.orders.wiring import FormPeople, order_service
from connect.integrations.ports import OutsideSystemError
from connect.modules.contacts.application.record_ports import (
    FirstOrder,
    MadeOrder,
    RecordPorts,
)
from connect.modules.contacts.domain.people import Person
from connect.modules.contacts.domain.record import EquipmentLine, MessageChannel, PolicyLine
from connect.modules.contacts.infrastructure.face_sheet_pdf import PillowFaceSheetPrinter
from connect.modules.contacts.infrastructure.record_repository import SqlRecordStore
from connect.modules.coverage.infrastructure.records import SqlPolicyStore
from connect.modules.coverage.infrastructure.repository import SqlPayerStore
from connect.modules.documents.application.service import DocumentService
from connect.modules.inventory.infrastructure.models import AllocationRow, ItemRow, SerialRow
from connect.modules.messaging.application.service import MessagingService
from connect.modules.messaging.domain.messages import Outgoing
from connect.modules.messaging.domain.templates import render
from connect.modules.orders.application.ports import OrderFilter
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from connect.modules.orders.infrastructure.models import OrderRow
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.modules.orders.infrastructure.shipments import ShipmentRow
from connect.modules.tenants.infrastructure.setup_repository import SqlBranchStore
from connect.platform.common.errors import ConflictError
from connect.platform.config.settings import Settings

FACE_SHEET_KIND = "PATFACESHT"
CONTACT_OWNER = "contact"


class ContactOrders:
    """Open orders, and the contact of an order's number, asked of `orders`."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._orders = SqlOrderStore(session)

    async def open_orders(self, tenant_id: UUID, contact_id: UUID) -> int:
        found = await self._orders.of_contact(tenant_id, contact_id)
        return sum(1 for order in found if order.status in ("open", "on_hold"))

    async def contact_of(self, tenant_id: UUID, number: str) -> UUID | None:
        found, _total = await self._orders.page(
            tenant_id, OrderFilter(number=number.strip().upper()), limit=1, offset=0
        )
        return found[0].contact_id if found else None

    async def contacts_of_external(self, tenant_id: UUID, external_id: str) -> list[UUID]:
        wanted = external_id.strip()
        if not wanted:
            return []
        found = await self._session.scalars(
            select(OrderRow.contact_id)
            .where(OrderRow.tenant_id == tenant_id, OrderRow.external_id == wanted)
            .distinct()
            .limit(25)
        )
        return list(found)

    async def contacts_of_tracking(self, tenant_id: UUID, tracking: str) -> list[UUID]:
        wanted = "".join(tracking.split()).upper()
        if not wanted:
            return []
        found = await self._session.scalars(
            select(OrderRow.contact_id)
            .join(ShipmentRow, ShipmentRow.order_id == OrderRow.id)
            .where(
                OrderRow.tenant_id == tenant_id,
                ShipmentRow.tenant_id == tenant_id,
                func.upper(ShipmentRow.tracking_number) == wanted,
            )
            .distinct()
            .limit(25)
        )
        return list(found)


class ContactEquipment:
    """What a person has from completed orders: each item of a completed order, and for a
    serialized one each unit `inventory` consumed for it, with where the unit is now."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._orders = SqlOrderStore(session)

    async def on_file(self, tenant_id: UUID, contact_id: UUID) -> list[EquipmentLine]:
        done = [
            order
            for order in await self._orders.of_contact(tenant_id, contact_id)
            if order.status == "done" and order.purpose != "pickup"
        ]
        if not done:
            return []
        rows = await self._session.execute(
            select(AllocationRow.order_item_id, SerialRow.serial, SerialRow.status, ItemRow.name)
            .join(SerialRow, SerialRow.id == AllocationRow.serial_id)
            .join(ItemRow, ItemRow.id == AllocationRow.item_id)
            .where(
                AllocationRow.tenant_id == tenant_id,
                AllocationRow.order_id.in_([order.id for order in done]),
                AllocationRow.status == "consumed",
            )
        )
        units: dict[UUID, list[tuple[str, str, str]]] = {}
        for item_id, serial, status, name in rows:
            units.setdefault(item_id, []).append((serial, status, name))
        lines: list[EquipmentLine] = []
        for order in sorted(done, key=lambda o: o.status_changed_at or o.created_at, reverse=True):
            when = order.status_changed_at or order.updated_at
            for item in order.items:
                base = EquipmentLine(
                    order_id=order.id,
                    order_number=order.number,
                    code=item.code,
                    quantity=item.quantity,
                    delivered_on=when.date().isoformat(),
                    purpose=order.purpose,
                )
                found = units.get(item.id, [])
                if not found:
                    lines.append(base)
                for serial, status, name in found:
                    lines.append(
                        EquipmentLine(
                            order_id=base.order_id,
                            order_number=base.order_number,
                            code=base.code,
                            quantity=1,
                            delivered_on=base.delivered_on,
                            item_name=name,
                            serial=serial,
                            serial_status=status,
                            purpose=base.purpose,
                        )
                    )
        return lines


class ContactPolicies:
    """The contact's policies, and who has one with a member id, asked of `coverage`."""

    def __init__(self, session: AsyncSession) -> None:
        self._policies = SqlPolicyStore(session)
        self._payers = SqlPayerStore(session)

    async def with_member(self, tenant_id: UUID, member_id: str) -> list[UUID]:
        return await self._policies.with_member(tenant_id, member_id)

    async def of_contact(self, tenant_id: UUID, contact_id: UUID) -> list[PolicyLine]:
        lines: list[PolicyLine] = []
        for policy in await self._policies.of_contact(tenant_id, contact_id):
            payer = await self._payers.get(tenant_id, policy.payer_id) if policy.payer_id else None
            lines.append(
                PolicyLine(
                    level=policy.level,
                    payer=payer.name if payer is not None else policy.payer_name,
                    member_id=policy.member_id,
                    group_number=policy.group_number,
                    starts=policy.starts,
                    ends=policy.ends,
                )
            )
        return lines


class ContactBranches:
    """The organization's branches and its printed name, asked of `tenants`."""

    def __init__(self, session: AsyncSession) -> None:
        self._branches = SqlBranchStore(session)
        self._people = FormPeople(session)

    async def names(self, tenant_id: UUID) -> Mapping[UUID, str]:
        return {
            branch.id: branch.name
            for branch in await self._branches.list(tenant_id)
            if branch.tenant_id == tenant_id
        }

    async def organization(self, tenant_id: UUID, branch_id: UUID | None) -> str:
        return (await self._people.organization(tenant_id, branch_id)).name


class ContactFirstOrders:
    """The first order of a quick add, through orders' own service."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, order: FirstOrder
    ) -> MadeOrder:
        made = await order_service(self._session).add(
            tenant_id,
            by,
            OrderDraft(
                contact_id=contact_id,
                order_type=order.order_type,
                branch_id=order.branch_id,
                needed_date=order.needed_date,
            ),
            [ItemDraft(code=line.code, quantity=line.quantity) for line in order.lines],
        )
        return MadeOrder(made.id, made.number)


class ContactFiler:
    def __init__(self, documents: DocumentService) -> None:
        self._documents = documents

    async def file(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, title: str, pdf: bytes
    ) -> UUID:
        document = await self._documents.upload(
            tenant_id,
            by,
            owner_type=CONTACT_OWNER,
            owner_id=contact_id,
            kind=FACE_SHEET_KIND,
            title=title,
            data=pdf,
            content_type="application/pdf",
        )
        return document.id


class ContactGreeter:
    """Sends the birthday greeting with contacts' template, through messaging's gate."""

    def __init__(self, messaging: MessagingService, branches: ContactBranches) -> None:
        self._messaging = messaging
        self._branches = branches

    async def greet(
        self, tenant_id: UUID, person: Person, channel: MessageChannel, address: str, key: str
    ) -> UUID | None:
        view = await self._messaging.template(tenant_id, TEMPLATE_OWNER, BIRTHDAY, channel)
        organization = await self._branches.organization(tenant_id, person.branch_id)
        body = render(
            view.definition,
            view.body,
            {"first_name": person.first_name, "organization": organization},
        )
        try:
            message = await self._messaging.send(
                Outgoing(
                    tenant_id=tenant_id,
                    channel=channel,
                    contact_id=person.id,
                    address=address,
                    body=body,
                    purpose="marketing",
                    module=TEMPLATE_OWNER,
                    idempotency_key=key,
                    record_type="contact",
                    record_id=person.id,
                    template_key=BIRTHDAY,
                    template_version=view.version,
                    audience="contact",
                )
            )
        except OutsideSystemError, ConflictError:
            return None
        return message.id


def record_ports(settings: Settings | None) -> Callable[[AsyncSession], RecordPorts]:
    """Every port around a contact's record on a tenant's session. Without settings (a
    test's host) nothing is filed or sent."""
    files = object_store(settings) if settings is not None else None
    messaging = messaging_services(settings) if settings is not None else None

    def build(session: AsyncSession) -> RecordPorts:
        orders = ContactOrders(session)
        branches = ContactBranches(session)
        return RecordPorts(
            store=SqlRecordStore(session),
            open_orders=orders,
            equipment=ContactEquipment(session),
            order_numbers=orders,
            policies=ContactPolicies(session),
            branches=branches,
            first_orders=ContactFirstOrders(session),
            filer=ContactFiler(document_service(session, files)) if files is not None else None,
            printer=PillowFaceSheetPrinter(),
            greeter=ContactGreeter(messaging(session), branches) if messaging else None,
        )

    return build
