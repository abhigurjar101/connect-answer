"""Compliance, and the wiring from its ports to the modules around it.

`compliance` imports no other module. Here, on the tenant's session: the contact is read
from `contacts`; the order, its items and its delivery from `orders`; the serial delivered
for the order's item from `inventory`; the payer of the contact's primary policy from
`coverage` and the usage pattern for that payer and item code from `rules` (the kind
`usage_pattern`, approved by a person); the branch's time zone from `tenants`; a coaching
message leaves through `messaging`, which asks the contact's consent and keeps the quiet
hours; and a "Needs you" item is raised in `workqueue`. The device makers' systems are
the `UsageData` port, one per maker and client: ResMed AirView and React Health, each set
up by the client's account in the secret store (`tenants/{id}/compliance/usage/{maker}`;
"not set up" without it), and on a developer's machine (`CONNECT_ENV=local`) also the
local fake in `connect.integrations.usage.fake`. A maker's report is filed by `documents`
with the contact and linked to the order; a report is read through the document reading
ports Intake uses (`composition/compliance/reading.py`); an order made from compliance goes
through orders' own service; an email to the patient leaves through `messaging`. No other
module imports compliance. Billing and paperwork read whether an order's devices met
their pattern from the route `GET /compliance/orders/{order_id}`. When contacts merges two
people, their devices follow (see `composition/contacts/wiring.py`).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime
from functools import cache
from uuid import UUID, uuid4

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.ai.wiring import azure_model
from connect.composition.compliance.reading import ModelReportReader, WordsReportReader
from connect.composition.compliance.templates import COACHING, coaching_template
from connect.composition.documents.wiring import document_service, object_store
from connect.composition.inventory.wiring import inventory_service
from connect.composition.messaging.wiring import ContactReach, messaging_services
from connect.composition.orders.grid import OrderDetailFacts, OrderGridAdapter
from connect.composition.orders.wiring import order_lists, order_service
from connect.composition.resupply.wiring import ResupplyBranches
from connect.composition.rules.wiring import rule_service
from connect.composition.workqueue.wiring import workqueue_service
from connect.integrations.documents.azure import AzureDocumentReader
from connect.integrations.ports import DocumentReader, OutsideSystemError, UsageData
from connect.integrations.usage import airview, react_health
from connect.integrations.usage.fake import FakeUsageData
from connect.integrations.usage.partner import MakerAccount, read_account
from connect.modules.compliance.api.dependencies import ComplianceRuntime
from connect.modules.compliance.application.ports import (
    ComplianceOrderDraft,
    ContactState,
    DeliveredOrder,
    Files,
    Maker,
    OrderFacts,
    PatientFacts,
    ReportReader,
    StoredFile,
)
from connect.modules.compliance.application.service import ComplianceService
from connect.modules.compliance.domain.devices import Device
from connect.modules.compliance.domain.rules import OWNER, USAGE_RULES, UsageRule, usage_rule
from connect.modules.compliance.infrastructure.repository import SqlComplianceStore
from connect.modules.contacts.infrastructure.repository import SqlContactStore
from connect.modules.coverage.domain.policies import coverage_on
from connect.modules.coverage.infrastructure.records import SqlPolicyStore
from connect.modules.coverage.infrastructure.repository import SqlPayerStore
from connect.modules.intake.infrastructure.model_reader import ModelFieldReader
from connect.modules.intake.infrastructure.simulators import TextWords
from connect.modules.inventory.infrastructure.models import SerialRow
from connect.modules.messaging.application.service import MessagingService
from connect.modules.messaging.domain.messages import Channel, Outgoing
from connect.modules.messaging.domain.templates import render
from connect.modules.orders.domain.orders import Order, check_items, clean_item
from connect.modules.orders.infrastructure.delivery import SqlDeliveryStore
from connect.modules.orders.infrastructure.models import OrderRow
from connect.modules.reference.domain.lists import allows
from connect.modules.scheduling.infrastructure.models import (
    AppointmentRow,
    ResourceRow,
    RouteRow,
    RouteStopRow,
)
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.modules.workqueue.infrastructure.repository import SqlWorkStore
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import build_secret_store

log = structlog.get_logger(__name__)

DEVICE_RECORD = "compliance_device"
"""How a monitored device is named as the record of a message or a "Needs you" item."""


@cache
def _fake() -> FakeUsageData:
    return FakeUsageData()


def build_usage(settings: Settings) -> UsageData | None:
    """The local fake on a developer's machine, none elsewhere (Intake's patient steps)."""
    return _fake() if settings.env == "local" else None


_MAKERS: tuple[tuple[str, str, Callable[[MakerAccount], UsageData]], ...] = (
    (airview.NAME, airview.LABEL, airview.AirViewUsage),
    (react_health.NAME, react_health.LABEL, react_health.ReactHealthUsage),
)


class SecretStoreMakers:
    """Each maker's system a client can use, set up by the client's account in the secret
    store. One adapter per client, maker and account, so its sign-in is reused. The
    secret store is read when asked, never at start."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._lock = threading.Lock()
        self._built: dict[tuple[UUID, str], tuple[MakerAccount, UsageData]] = {}

    def _account(self, tenant_id: UUID, name: str) -> MakerAccount | None:
        try:
            return read_account(build_secret_store(self._settings), tenant_id, name)
        except Exception as error:
            log.info("compliance.maker_account_unread", maker=name, error=type(error).__name__)
            return None

    def makers(self, tenant_id: UUID) -> Sequence[Maker]:
        found: list[Maker] = []
        for name, label, kind in _MAKERS:
            account = self._account(tenant_id, name)
            system: UsageData | None = None
            if account is not None:
                with self._lock:
                    kept = self._built.get((tenant_id, name))
                    if kept is None or kept[0] != account:
                        kept = (account, kind(account))
                        self._built[(tenant_id, name)] = kept
                system = kept[1]
            found.append(Maker(name, label, system))
        if self._settings.env == "local":
            found.append(Maker("fake", "Local stand-in (this machine only)", _fake()))
        return found


class CompliancePatients:
    """The contact's name and birth date (for adding the patient at the maker) and email
    address, read from `contacts` when asked. Never kept by compliance."""

    def __init__(self, session: AsyncSession) -> None:
        self._contacts = SqlContactStore(session)

    async def patient(self, tenant_id: UUID, contact_id: UUID) -> PatientFacts | None:
        person = await self._contacts.get(tenant_id, contact_id)
        if person is None:
            return None
        try:
            born = date.fromisoformat(person.dob) if person.dob else None
        except ValueError:
            born = None
        return PatientFacts(
            first_name=person.first_name,
            last_name=person.last_name,
            birth_date=born,
            email=person.email,
        )


REPORT_KIND = "OT"
"""The document type a compliance report is filed as ("Other": the client's document list
has no compliance report kind)."""
NOBODY = UUID(int=0)


class ComplianceFiles:
    """A report kept by `documents` as a document of the contact, linked to the order."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._documents = document_service(session, object_store(settings))

    async def keep(
        self,
        tenant_id: UUID,
        by: UUID | None,
        *,
        contact_id: UUID,
        order_id: UUID,
        title: str,
        data: bytes,
        content_type: str,
    ) -> UUID:
        document = await self._documents.upload(
            tenant_id,
            by or NOBODY,
            owner_type="contact",
            owner_id=contact_id,
            kind=REPORT_KIND,
            title=title,
            data=data,
            content_type=content_type,
        )
        await self._documents.link(tenant_id, by or NOBODY, document.id, "order", order_id)
        return document.id

    async def read(self, tenant_id: UUID, document_id: UUID) -> StoredFile | None:
        found = await self._documents.get(tenant_id, document_id)
        if found is None or found.tenant_id != tenant_id or not found.active:
            return None
        download = await self._documents.download(tenant_id, document_id)
        owners = {(found.owner_type, found.owner_id)} | {
            (link.owner_type, link.owner_id)
            for link in await self._documents.links(tenant_id, document_id)
        }
        return StoredFile(
            content_type=found.content_type, data=download.data, owners=frozenset(owners)
        )


def build_report_reader(settings: Settings) -> ReportReader | None:
    """The document reader for the words and, where it is connected, the model in our own
    Azure subscription for the days; on a developer's machine without the document reader,
    the plain reading of a text file. None elsewhere: a person types the days."""
    words: DocumentReader | None = None
    azure = AzureDocumentReader(
        endpoint=settings.intake_document_reader_endpoint,
        headers=lambda: {"Ocp-Apim-Subscription-Key": settings.intake_document_reader_key},
        barcodes=False,
    )
    if azure.configured and settings.intake_document_reader_key:
        words = azure
    elif settings.env == "local":
        words = TextWords()
    if words is None:
        return None
    model = azure_model(settings, employee="compliance", feature="report_reading")
    if model is None or words is not azure:
        return WordsReportReader(words)
    return ModelReportReader(words, ModelFieldReader(model))


class ComplianceOrderMaker:
    """An order made from compliance through orders' own service, with an id fixed by the
    device and the reason, so it is never made twice."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._orders = order_service(session)

    async def create(self, tenant_id: UUID, draft: ComplianceOrderDraft) -> UUID:
        existing = await self._orders.get(tenant_id, draft.order_id)
        if existing is not None:
            return existing.id
        order_type = draft.order_type
        if order_type and not allows(
            await order_lists(self._session).current(tenant_id), "order_type", order_type
        ):
            order_type = ""
        now = utcnow()
        await self._orders.record(
            Order(
                id=draft.order_id,
                tenant_id=tenant_id,
                contact_id=draft.contact_id,
                number=await self._orders.next_number(tenant_id),
                status="open",
                created_at=now,
                updated_at=now,
                items=check_items(
                    [clean_item(uuid4(), code=code, quantity=1) for code in draft.codes]
                ),
                order_type=order_type,
                branch_id=draft.branch_id,
                order_date=now.date().isoformat(),
                created_by=draft.by_user,
                updated_by=draft.by_user,
                source="compliance",
            ),
            by_module=OWNER,
        )
        return draft.order_id


class ComplianceEmail:
    """An email a person wrote to the contact, through `messaging` (consent first)."""

    def __init__(self, session: AsyncSession, messaging: MessagingService) -> None:
        self._contacts = SqlContactStore(session)
        self._messaging = messaging

    async def email(self, device: Device, by: UUID, subject: str, body: str) -> str:
        person = await self._contacts.get(device.tenant_id, device.contact_id)
        if person is None or not person.email:
            return "no_address"
        message = await self._messaging.send(
            Outgoing(
                tenant_id=device.tenant_id,
                channel="email",
                contact_id=device.contact_id,
                address=person.email,
                body=f"{subject}\n\n{body}",
                purpose="care",
                module=OWNER,
                idempotency_key=f"compliance:email:{device.id}:{uuid4()}",
                record_type=DEVICE_RECORD,
                record_id=device.id,
                audience="contact",
                sent_by=by,
            )
        )
        return message.status


class ComplianceContacts:
    def __init__(self, session: AsyncSession) -> None:
        self._reach = ContactReach(SqlContactStore(session))

    async def state(self, tenant_id: UUID, contact_id: UUID) -> ContactState:
        reach = await self._reach.reach(tenant_id, contact_id)
        return ContactState(found=reach.found, active=reach.active, merged=reach.merged)


class ComplianceOrders:
    def __init__(self, session: AsyncSession) -> None:
        self._orders = order_service(session)
        self._deliveries = SqlDeliveryStore(session)

    async def order(self, tenant_id: UUID, order_id: UUID) -> DeliveredOrder | None:
        order = await self._orders.get(tenant_id, order_id)
        if order is None or order.tenant_id != tenant_id:
            return None
        delivery = await self._deliveries.get(tenant_id, order_id)
        delivered = (
            delivery.delivered_at.date()
            if delivery is not None
            and delivery.status == "delivered"
            and delivery.delivered_at is not None
            else None
        )
        return DeliveredOrder(
            id=order.id,
            contact_id=order.contact_id,
            codes=order.codes,
            branch_id=order.branch_id,
            delivered_on=delivered,
        )


class InventorySerials:
    """The serial held or delivered for the order's item, asked of `inventory`."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._orders = order_service(session)
        self._inventory = inventory_service(session)

    async def serial(self, tenant_id: UUID, order_id: UUID, code: str) -> str:
        order = await self._orders.get(tenant_id, order_id)
        if order is None:
            return ""
        items = {i.id for i in order.items if i.code == code}
        found = [
            a.serial_id
            for a in await self._inventory.allocations(tenant_id, order_id)
            if a.order_item_id in items and a.serial_id is not None and a.status != "released"
        ]
        if len(found) != 1:
            return ""
        serial = await self._session.scalar(
            select(SerialRow.serial).where(
                SerialRow.tenant_id == tenant_id, SerialRow.id == found[0]
            )
        )
        return serial or ""


_NOT_KEPT = ("cancelled", "rescheduled", "no_show")
"""Appointments that are not the order's delivery window."""
NOTE_RECORD = "contact"
"""The work queue's notes on a patient are kept on the contact."""


class ComplianceFacts:
    """What the old compliance grids showed beside a device, read when asked: the order's
    doctor and warehouse from `orders`; the primary and secondary payers and the primary
    plan type in force from `coverage`; the delivery appointment's window and the resource
    that delivered it (the route's, else the appointment's) from `scheduling`; and the
    newest note on the patient from `workqueue`; when asked, the order's referral
    source, facility, marketing rep and STAT from its details (`hosts.order_grid`). Nothing
    is kept by compliance."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._policies = SqlPolicyStore(session)
        self._payers = SqlPayerStore(session)
        self._notes = SqlWorkStore(session)

    async def facts(
        self, tenant_id: UUID, devices: Sequence[Device], today: date, *, details: bool = False
    ) -> dict[UUID, OrderFacts]:
        if not devices:
            return {}
        order_ids = list({d.order_id for d in devices})
        extra = (
            await OrderGridAdapter(self._session).details(tenant_id, order_ids) if details else {}
        )
        orders = {
            row.id: row
            for row in await self._session.scalars(
                select(OrderRow).where(OrderRow.tenant_id == tenant_id, OrderRow.id.in_(order_ids))
            )
        }
        visits: dict[UUID, AppointmentRow] = {}
        for row in await self._session.scalars(
            select(AppointmentRow)
            .where(
                AppointmentRow.tenant_id == tenant_id,
                AppointmentRow.order_id.in_(order_ids),
                AppointmentRow.status.not_in(_NOT_KEPT),
            )
            .order_by(AppointmentRow.starts_at.desc())
        ):
            if row.order_id is not None:
                visits.setdefault(row.order_id, row)
        routed: dict[UUID, UUID] = {}
        if visits:
            for appointment_id, resource_id in await self._session.execute(
                select(RouteStopRow.appointment_id, RouteRow.resource_id)
                .join(RouteRow, RouteRow.id == RouteStopRow.route_id)
                .where(
                    RouteStopRow.tenant_id == tenant_id,
                    RouteStopRow.appointment_id.in_([v.id for v in visits.values()]),
                    RouteStopRow.status != "removed",
                )
            ):
                if appointment_id is not None:
                    routed[appointment_id] = resource_id
        resource_ids = {routed.get(v.id) or v.resource_id for v in visits.values()} - {None}
        names: dict[UUID, str] = {}
        if resource_ids:
            names = {
                row.id: row.name
                for row in await self._session.scalars(
                    select(ResourceRow).where(
                        ResourceRow.tenant_id == tenant_id, ResourceRow.id.in_(list(resource_ids))
                    )
                )
            }
        payer_names = {p.payer_id: p.name for p in await self._payers.all(tenant_id)}
        coverage: dict[UUID, tuple[str, str, str, str]] = {}
        notes: dict[UUID, tuple[str, datetime | None]] = {}
        for contact_id in {d.contact_id for d in devices}:
            policies = coverage_on(await self._policies.of_contact(tenant_id, contact_id), today)
            primary = policies.primary
            secondary = next((p for p in policies.policies if p.level == "S"), None)
            coverage[contact_id] = (
                primary.payer_id if primary else "",
                (payer_names.get(primary.payer_id) or primary.payer_name) if primary else "",
                (payer_names.get(secondary.payer_id) or secondary.payer_name) if secondary else "",
                primary.plan_type if primary else "",
            )
            found, _total = await self._notes.notes(
                tenant_id,
                record_type=NOTE_RECORD,
                record_id=contact_id,
                open_only=False,
                limit=1,
                offset=0,
            )
            notes[contact_id] = (found[0].text, found[0].created_at) if found else ("", None)
        result: dict[UUID, OrderFacts] = {}
        for device in devices:
            order = orders.get(device.order_id)
            visit = visits.get(device.order_id)
            resource = (routed.get(visit.id) or visit.resource_id) if visit else None
            payer_id, payer, second, plan = coverage.get(device.contact_id, ("", "", "", ""))
            note, noted_at = notes.get(device.contact_id, ("", None))
            more = extra.get(device.order_id, OrderDetailFacts())
            result[device.id] = OrderFacts(
                prescriber_name=order.prescriber_name if order else "",
                prescriber_npi=order.prescriber_npi if order else "",
                primary_payer_id=payer_id,
                primary_payer=payer,
                secondary_payer=second,
                plan_type=plan,
                technician_id=resource,
                technician=names.get(resource, "") if resource else "",
                schedule_start=visit.starts_at if visit else None,
                schedule_end=visit.ends_at if visit else None,
                warehouse_id=order.warehouse_id if order else None,
                last_note=note,
                last_note_at=noted_at,
                referral_source=more.referral_source,
                facility=more.facility,
                marketing_rep_id=more.marketing_rep_id,
                stat=more.stat,
            )
        return result


class ComplianceRules:
    """The most specific current usage pattern for the payer of the contact's primary
    policy in force and the item code; one for the whole organization fits every device."""

    def __init__(self, session: AsyncSession) -> None:
        self._policies = SqlPolicyStore(session)
        self._rules = rule_service(session)

    async def rule(
        self, tenant_id: UUID, contact_id: UUID, code: str, day: date
    ) -> UsageRule | None:
        primary = coverage_on(await self._policies.of_contact(tenant_id, contact_id), day).primary
        payer = primary.payer_id if primary is not None else ""
        found = await self._rules.resolve(
            tenant_id, OWNER, USAGE_RULES, {"payer_id": payer, "code": code}, day
        )
        if found is None:
            return None
        return usage_rule(found.body, rule_set_id=found.id, version=found.version)


class ComplianceCoaching:
    """A coaching message through `messaging`: by text where the contact agreed to texts,
    else by email; with neither, messaging keeps it as blocked with its reason."""

    def __init__(self, session: AsyncSession, messaging: MessagingService) -> None:
        self._reach = ContactReach(SqlContactStore(session))
        self._messaging = messaging

    async def coach(self, device: Device, summary: Mapping[str, object]) -> bool:
        reach = await self._reach.reach(device.tenant_id, device.contact_id)
        channel: Channel = "text"
        address = reach.phone
        if not (reach.text and reach.phone) and reach.email and reach.email_address:
            channel, address = "email", reach.email_address
        definition = coaching_template(channel)
        saved = await self._messaging.saved_template(device.tenant_id, OWNER, COACHING, channel)
        body = render(definition, saved.body if saved else "", {})
        day = utcnow().date().isoformat()
        try:
            await self._messaging.send(
                Outgoing(
                    tenant_id=device.tenant_id,
                    channel=channel,
                    contact_id=device.contact_id,
                    address=address,
                    body=body,
                    purpose=definition.purpose,
                    module=OWNER,
                    idempotency_key=f"compliance:coaching:{device.id}:{day}",
                    record_type=DEVICE_RECORD,
                    record_id=device.id,
                    template_key=COACHING,
                    template_version=saved.version if saved else 0,
                    audience="contact",
                    key=f"coaching:{device.id}:{day}",
                )
            )
        except OutsideSystemError:
            log.info("compliance.coaching_not_sent", device_id=str(device.id))
        return True


class ComplianceNeedsYou:
    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def raise_item(self, device: Device, kind: str, summary: str) -> None:
        await self._work.raise_item(
            WorkItem(
                id=uuid4(),
                tenant_id=device.tenant_id,
                kind=kind,
                record_type=DEVICE_RECORD,
                record_id=device.id,
                summary=summary,
                raised_by="compliance",
                raised_by_module=OWNER,
                opened_at=utcnow(),
                details={"device_id": str(device.id), "order_id": str(device.order_id)},
                source="compliance",
            )
        )


def compliance_with(
    session: AsyncSession,
    messaging: MessagingService | None,
    usage: UsageData | None,
    *,
    now: Callable[[], datetime] = utcnow,
    makers: SecretStoreMakers | None = None,
    files: Files | None = None,
    reader: ReportReader | None = None,
) -> ComplianceService:
    return ComplianceService(
        SqlComplianceStore(session),
        contacts=ComplianceContacts(session),
        orders=ComplianceOrders(session),
        rules=ComplianceRules(session),
        serials=InventorySerials(session),
        branches=ResupplyBranches(session),
        usage=usage,
        makers=makers,
        coaching=ComplianceCoaching(session, messaging) if messaging is not None else None,
        queue=ComplianceNeedsYou(session),
        patients=CompliancePatients(session),
        files=files,
        reader=reader,
        order_maker=ComplianceOrderMaker(session),
        email=ComplianceEmail(session, messaging) if messaging is not None else None,
        facts=ComplianceFacts(session),
        now=now,
    )


def compliance_services(settings: Settings) -> Callable[[AsyncSession], ComplianceService]:
    messaging = messaging_services(settings)
    makers = SecretStoreMakers(settings)
    reader = build_report_reader(settings)

    def build(session: AsyncSession) -> ComplianceService:
        return compliance_with(
            session,
            messaging(session),
            None,
            makers=makers,
            files=ComplianceFiles(session, settings),
            reader=reader,
        )

    return build


def build_compliance_runtime(settings: Settings) -> ComplianceRuntime:
    return ComplianceRuntime(service=compliance_services(settings))
