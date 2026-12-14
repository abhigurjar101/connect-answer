"""Order type setup, CMN question sets, shared papers and prescription drafts, and the
wiring from their ports to the modules around orders.

- Template PDFs and prints are documents (`documents`), owned by the template
  (`order_type_template`), the order or the contact.
- The type list is the client's `order_type` list (`reference`); cloning adds to it.
- A type's message goes through `messaging` with the orders templates
  (`composition/orders/templates.py`, `composition/orders/type_templates.py`); messaging asks the
  contact's consent and keeps the quiet hours. A message set to go on its own is sent by
  the outbox worker from the order's event, so a failed text never undoes the change.
- Prescription drafts open the e-prescribing vendor's screen through the `EPrescribing`
  port: the local fake on a developer's machine, else the not-connected adapter
  (not connected until the vendor agreement is signed: needs the owner's account).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from uuid import UUID, uuid4

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.documents.wiring import document_service, object_store
from connect.composition.messaging.wiring import ContactReach, messaging_services
from connect.composition.orders.templates import OWNER as TEMPLATE_OWNER
from connect.composition.orders.type_templates import TYPE_MESSAGE_KINDS, type_message_template
from connect.composition.orders.wiring import (
    ContactFacts,
    FormPeople,
    SessionSavepoints,
    TenantBranches,
    order_lists,
    order_service,
    paperwork_service,
)
from connect.integrations.eprescribing.fake import FakeEPrescribing
from connect.integrations.eprescribing.not_set_up import NotSetUpEPrescribing
from connect.integrations.ports import (
    EPrescribing,
    OutsideSystemError,
    Prescriber,
    PrescribingPatient,
)
from connect.modules.contacts.infrastructure.repository import SqlContactStore
from connect.modules.documents.application.service import DocumentService
from connect.modules.inventory.infrastructure.repository import SqlInventoryStore
from connect.modules.messaging.application.service import MessagingService
from connect.modules.messaging.domain.messages import Channel, Outgoing
from connect.modules.messaging.domain.templates import render
from connect.modules.orders.api.type_dependencies import OrderTypesRuntime
from connect.modules.orders.application.cmn import CmnService
from connect.modules.orders.application.order_types import TYPE_LIST, OrderTypeService
from connect.modules.orders.application.type_ports import PrescribingScreen, PrintHeader
from connect.modules.orders.application.type_profiles import TypeImportService, TypeProfileService
from connect.modules.orders.domain.desk import ORDER_RECORD
from connect.modules.orders.domain.events import ORDER_CREATED, ORDER_STATUS_CHANGED
from connect.modules.orders.domain.order_types import MessageEvent, event_of
from connect.modules.orders.domain.orders import Order
from connect.modules.orders.infrastructure.cmn import SqlCmnStore
from connect.modules.orders.infrastructure.forms import SqlTypeSettings
from connect.modules.orders.infrastructure.order_types import SqlOrderTypeStore
from connect.modules.orders.infrastructure.paper_pdf import PillowPaperPrinter
from connect.modules.orders.infrastructure.paperwork import SqlPaperworkStore
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.modules.orders.infrastructure.type_profiles import (
    SqlTypeImportStore,
    SqlTypeProfileStore,
)
from connect.modules.orders.infrastructure.type_versions import SqlTypeVersionStore
from connect.modules.reference.domain.lists import Option
from connect.platform.common.errors import ServiceUnavailableError, ValidationError
from connect.platform.config.settings import Settings
from connect.platform.messaging.relay import OutboxHandler, OutboxMessage

log = structlog.get_logger()


class InventoryProducts:
    """Orders' `ProductCatalog` port: which items are the organization's, read through
    inventory's own store on the same session."""

    def __init__(self, session: AsyncSession) -> None:
        self._items = SqlInventoryStore(session)

    async def known(self, tenant_id: UUID, item_ids: Sequence[UUID]) -> set[UUID]:
        found: set[UUID] = set()
        for item_id in item_ids:
            item = await self._items.get_item(tenant_id, item_id)
            if item is not None and item.tenant_id == tenant_id:
                found.add(item_id)
        return found


class OrderTypeList:
    """Adds a code to the client's `order_type` list, kept by `reference`."""

    def __init__(self, session: AsyncSession) -> None:
        self._lists = order_lists(session)

    async def add_option(self, tenant_id: UUID, code: str, label: str) -> None:
        found = next((d for d in await self._lists.current(tenant_id) if d.key == TYPE_LIST), None)
        options = list(found.options) if found is not None else []
        await self._lists.save(tenant_id, TYPE_LIST, [*options, Option(code, label)])


class TypeDocuments:
    """A type's template PDFs and the prints made from them, kept by `documents`."""

    def __init__(self, documents: DocumentService) -> None:
        self._documents = documents

    async def keep(
        self,
        tenant_id: UUID,
        *,
        owner_type: str,
        owner_id: UUID,
        kind: str,
        title: str,
        data: bytes,
        by: UUID,
    ) -> UUID:
        try:
            document = await self._documents.upload(
                tenant_id,
                by,
                owner_type=owner_type,
                owner_id=owner_id,
                kind=kind,
                title=title,
                data=data,
                content_type="application/pdf",
            )
        except ValidationError as error:
            raise ValidationError(
                f"the file could not be kept as document kind {kind}: add it to your document"
                f" types or choose another kind ({error})"
            ) from error
        return document.id

    async def read(self, tenant_id: UUID, document_id: UUID) -> bytes:
        return (await self._documents.download(tenant_id, document_id)).data


class PrintPeople:
    """The top of a printed page: the organization (`tenants`) and the contact
    (`contacts`)."""

    def __init__(self, session: AsyncSession) -> None:
        self._people = FormPeople(session)

    async def header(
        self, tenant_id: UUID, contact_id: UUID, branch_id: UUID | None
    ) -> PrintHeader:
        organization = await self._people.organization(tenant_id, branch_id)
        person = await self._people.person(tenant_id, contact_id)
        return PrintHeader(
            organization=organization.name,
            contact_name=person.name if person is not None else "",
            contact_birth_date=person.birth_date if person is not None else "",
            organization_phone=organization.phone,
        )


class TypeMessenger:
    """A type's message to the order's contact through `messaging`: by text where the
    contact agreed to texts, else by email. Messaging asks the consent and keeps the quiet
    hours; a refusal is kept as blocked with its reason."""

    def __init__(self, session: AsyncSession, messaging: MessagingService) -> None:
        self._reach = ContactReach(SqlContactStore(session))
        self._messaging = messaging

    def template_keys(self) -> Mapping[str, str]:
        return TYPE_MESSAGE_KINDS

    async def send(
        self,
        order: Order,
        template_key: str,
        *,
        event: MessageEvent,
        by: UUID | None,
        key: str = "",
    ) -> str:
        if template_key not in TYPE_MESSAGE_KINDS:
            raise ValidationError(f"{template_key} is not one of the order message templates")
        reach = await self._reach.reach(order.tenant_id, order.contact_id)
        channel: Channel = "text"
        address = reach.phone or reach.phone_on_file
        if not (reach.text and reach.phone) and reach.email:
            channel, address = "email", reach.email_address or reach.email_on_file
        definition = type_message_template(template_key, channel)
        saved = await self._messaging.saved_template(
            order.tenant_id, TEMPLATE_OWNER, template_key, channel
        )
        values = {
            "order_number": order.number,
            "order_date": order.order_date,
            "needed_date": order.needed_date,
        }
        body = render(
            definition, saved.body if saved else "", {k: v for k, v in values.items() if v}
        )
        stamp = key or str(uuid4())
        try:
            message = await self._messaging.send(
                Outgoing(
                    tenant_id=order.tenant_id,
                    channel=channel,
                    contact_id=order.contact_id,
                    address=address,
                    body=body,
                    purpose=definition.purpose,
                    module=TEMPLATE_OWNER,
                    idempotency_key=f"orders:type:{event}:{order.id}:{stamp}",
                    record_type=ORDER_RECORD,
                    record_id=order.id,
                    template_key=template_key,
                    template_version=saved.version if saved else 0,
                    audience="contact",
                    sent_by=by,
                    key=f"type:{event}:{order.id}:{stamp}",
                )
            )
        except OutsideSystemError:
            return "failed"
        return message.status


class OrderPrescribing:
    """The e-prescribing vendor's screen for the contact, through the `EPrescribing` port.
    Only the contact's name and date of birth go with it."""

    def __init__(self, session: AsyncSession, vendor: EPrescribing) -> None:
        self._people = FormPeople(session)
        self._vendor = vendor

    @property
    def configured(self) -> bool:
        return self._vendor.configured

    async def screen(
        self, tenant_id: UUID, user_id: UUID, contact_id: UUID, medications: Sequence[str]
    ) -> PrescribingScreen:
        person = await self._people.person(tenant_id, contact_id)
        if person is None:
            raise ValidationError("that contact is not in your records")
        try:
            found = await asyncio.to_thread(
                self._vendor.prescriber_screen,
                prescriber=Prescriber(ref=str(user_id), tenant_ref=str(tenant_id)),
                patient=PrescribingPatient(
                    ref=str(contact_id), name=person.name, medications=tuple(medications)
                ),
            )
        except OutsideSystemError as error:
            raise ServiceUnavailableError(
                f"{self._vendor.vendor} did not open its screen: {error}"
            ) from error
        return PrescribingScreen(self._vendor.vendor, found.url, found.expires_at)


def build_prescribing(settings: Settings) -> EPrescribing:
    """The local fake on a developer's machine; elsewhere the vendor adapter, which says it
    is not connected until the agreement is signed."""
    return FakeEPrescribing() if settings.env == "local" else NotSetUpEPrescribing()


def order_type_services(
    settings: Settings, messaging: Callable[[AsyncSession], MessagingService] | None = None
) -> Callable[[AsyncSession], OrderTypeService]:
    files = object_store(settings)
    send = messaging or messaging_services(settings)
    printer = PillowPaperPrinter()

    def build(session: AsyncSession) -> OrderTypeService:
        return OrderTypeService(
            SqlOrderTypeStore(session),
            SqlOrderStore(session),
            order_lists(session),
            approvals=SqlTypeSettings(session),
            branches=TenantBranches(session),
            type_list=OrderTypeList(session),
            files=TypeDocuments(document_service(session, files)),
            printer=printer,
            people=PrintPeople(session),
            messenger=TypeMessenger(session, send(session)),
            moves=order_service(session),
            savepoints=SessionSavepoints(session),
            versions=SqlTypeVersionStore(session),
            products=InventoryProducts(session),
        )

    return build


def cmn_services(settings: Settings) -> Callable[[AsyncSession], CmnService]:
    files = object_store(settings)
    vendor = build_prescribing(settings)
    printer = PillowPaperPrinter()

    def build(session: AsyncSession) -> CmnService:
        return CmnService(
            SqlCmnStore(session),
            SqlPaperworkStore(session),
            SqlOrderStore(session),
            paperwork_service(session),
            contacts=ContactFacts(session),
            people=PrintPeople(session),
            printer=printer,
            files=TypeDocuments(document_service(session, files)),
            prescribing=OrderPrescribing(session, vendor),
        )

    return build


def type_profile_services(settings: Settings) -> Callable[[AsyncSession], TypeProfileService]:
    """A type's profile and the legacy status list, beside the type setup (t_0095)."""
    types = order_type_services(settings)

    def build(session: AsyncSession) -> TypeProfileService:
        return TypeProfileService(SqlTypeProfileStore(session), types(session))

    return build


def type_import_services(settings: Settings) -> Callable[[AsyncSession], TypeImportService]:
    """Order types and AI configs loaded from the existing product, kept as drafts."""
    types = order_type_services(settings)

    def build(session: AsyncSession) -> TypeImportService:
        service = types(session)
        return TypeImportService(
            SqlTypeImportStore(session),
            service,
            OrderTypeList(session),
            order_lists(session),
            TypeProfileService(SqlTypeProfileStore(session), service),
        )

    return build


def build_order_types_runtime(settings: Settings) -> OrderTypesRuntime:
    return OrderTypesRuntime(
        types=order_type_services(settings),
        cmn=cmn_services(settings),
        profiles=type_profile_services(settings),
        imports=type_import_services(settings),
    )


def order_event_handlers(settings: Settings) -> dict[str, OutboxHandler]:
    """The worker's handlers for orders' events: the type's message set to go on its own
    when an order is made or its status moves. A repeat of the same event sends nothing new
    (the message is keyed by the event's id)."""
    types = order_type_services(settings)

    async def handle(session: AsyncSession, message: OutboxMessage) -> None:
        raw = message.payload.get("order_id")
        if message.tenant_id is None or not isinstance(raw, str):
            return
        if message.event_type == ORDER_CREATED:
            event: MessageEvent = "created"
        else:
            status = message.payload.get("to_status")
            try:
                event = event_of(status)
            except ValidationError:
                return
        order = await SqlOrderStore(session).get(message.tenant_id, UUID(raw))
        if order is None or order.tenant_id != message.tenant_id:
            return
        sent = await types(session).send_automatic(order, event, key=str(message.id))
        if sent:
            log.info("orders.type_message_sent", order_id=str(order.id), event=event)

    return {ORDER_CREATED: handle, ORDER_STATUS_CHANGED: handle}
