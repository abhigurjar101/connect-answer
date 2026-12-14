"""The patient portal and the shared secure links, and the wiring from their ports to the
modules around them.

`portal` imports no other module. Here, on the tenant's session: who a phone or email
with a date of birth may act for is asked of `contacts` (the patient whose phone or email
it is, and every patient linked to a responsible party or guardian whose phone or email it
is); the code and the invitation leave through `messaging`; orders, their delivery and
tracking and the forms waiting for a signature are `orders`'; files are `documents`'; the
balance, invoices and payment links are `billing`'s; policies are `coverage`'s; the
organization's name and phone are `tenants`'; a patient's request raises a "Needs you"
item in `workqueue`, and an approved change of details is saved through `contacts`' own
service. The CAPTCHA is the `Captcha` port: on a developer's machine the local fake,
elsewhere none until a vendor account exists (the rate limits then stand alone).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import date
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.billing.wiring import payment_services
from connect.composition.contacts.wiring import contact_service
from connect.composition.documents.wiring import document_lists, document_service, object_store
from connect.composition.messaging.wiring import messaging_services
from connect.composition.orders.wiring import ORDER_OWNER, FormPeople, form_services, order_service
from connect.composition.portal.product_names import product_names
from connect.composition.portal.templates import CODE, INVITE, code_template, invite_template
from connect.composition.scheduling.routes import build_maps
from connect.composition.workqueue.wiring import workqueue_service
from connect.integrations.captcha.fake import FakeCaptcha
from connect.integrations.captcha.turnstile import TurnstileCaptcha
from connect.integrations.ports import Captcha, Geocoder, OutsideSystemError
from connect.modules.contacts.domain.people import Person
from connect.modules.coverage.infrastructure.records import SqlPolicyStore
from connect.modules.coverage.infrastructure.repository import SqlPayerStore
from connect.modules.messaging.application.service import MessagingService
from connect.modules.messaging.domain.messages import Outgoing
from connect.modules.messaging.domain.templates import render
from connect.modules.orders.domain.forms import template_for
from connect.modules.orders.domain.orders import STATUS_LABEL
from connect.modules.orders.infrastructure.delivery import SqlDeliveryStore
from connect.modules.orders.infrastructure.shipments import SqlShipmentStore
from connect.modules.portal.api.dependencies import PortalRuntime
from connect.modules.portal.application.links import SecureLinkService
from connect.modules.portal.application.ports import (
    BillsView,
    DetailsView,
    DocumentView,
    FileView,
    FormView,
    InvoiceView,
    Match,
    OnFile,
    OrderLine,
    OrderView,
    Organization,
    PatientName,
    PayLinkView,
    PolicyView,
)
from connect.modules.portal.application.service import PatientPortal, PortalStaff
from connect.modules.portal.application.sign_in import PortalSignIn
from connect.modules.portal.domain.branches import Office
from connect.modules.portal.domain.requests import (
    NEEDS_YOU_KIND,
    OWNER,
    RECORD_TYPE,
    ChangeRequest,
    summary,
)
from connect.modules.portal.domain.sign_in import (
    CAREGIVER_LINK_KINDS,
    AddressKind,
    same_address,
)
from connect.modules.portal.infrastructure.repository import SqlLinkStore, SqlPortalStore
from connect.modules.tenants.domain.branding import contrast_ink
from connect.modules.tenants.infrastructure.branding_repository import SqlBrandingStore
from connect.modules.tenants.infrastructure.setup_repository import SqlBranchStore
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.common.errors import NotFoundError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import build_secret_store

log = structlog.get_logger(__name__)

PORTAL_ACTOR = uuid5(NAMESPACE_URL, "connect:portal:patient")
"""Who `orders` records as at the screen when a patient signs a form on the portal: nobody
of the organization. The signature page says the patient signed online."""
CONTACT_OWNER = "contact"
SENT_STATES = frozenset({"sent", "delivered", "queued", "scheduled"})
MAX_CANDIDATES = 50


def _usable(person: Person | None, tenant_id: UUID) -> bool:
    return (
        person is not None
        and person.tenant_id == tenant_id
        and person.active
        and person.merged_into is None
    )


class PortalPatients:
    """Who may sign in, asked of `contacts`. Phones and emails are compared in memory on the
    few contacts with the date of birth given; nothing is searched by phone or email."""

    def __init__(self, session: AsyncSession) -> None:
        self._contacts = contact_service(session)

    async def _has(self, tenant_id: UUID, person: Person, kind: AddressKind, address: str) -> bool:
        values = [person.mobile, person.phone] if kind == "text" else [person.email]
        consent = await self._contacts.consent(tenant_id, person.id)
        values.append(consent.phone if kind == "text" else consent.email_address)
        return any(same_address(kind, address, v) for v in values)

    async def _cared_for(self, tenant_id: UUID, caregiver_id: UUID) -> list[UUID]:
        found: list[UUID] = []
        for link in await self._contacts.links(tenant_id, caregiver_id):
            if link.linked_contact_id != caregiver_id or link.kind not in CAREGIVER_LINK_KINDS:
                continue
            patient = await self._contacts.get(tenant_id, link.contact_id)
            if _usable(patient, tenant_id) and link.contact_id not in found:
                found.append(link.contact_id)
        return found

    async def match(self, tenant_id: UUID, dob: str, kind: AddressKind, address: str) -> Match:
        candidates, _ = await self._contacts.search(tenant_id, query=dob, limit=MAX_CANDIDATES)
        patients: list[UUID] = []
        send_to: UUID | None = None
        for person in candidates:
            if not _usable(person, tenant_id) or person.dob != dob:
                continue
            if await self._has(tenant_id, person, kind, address):
                patients.append(person.id)
                send_to = send_to or person.id
                continue
            for link in await self._contacts.links(tenant_id, person.id):
                if link.contact_id != person.id or link.kind not in CAREGIVER_LINK_KINDS:
                    continue
                caregiver = await self._contacts.get(tenant_id, link.linked_contact_id)
                if caregiver is None or not _usable(caregiver, tenant_id):
                    continue
                if await self._has(tenant_id, caregiver, kind, address):
                    send_to = send_to or caregiver.id
                    for cared in await self._cared_for(tenant_id, caregiver.id):
                        if cared not in patients:
                            patients.append(cared)
        return Match(contact_ids=tuple(patients), send_to=send_to if patients else None)

    async def on_file(self, tenant_id: UUID, contact_id: UUID) -> OnFile:
        person = await self._contacts.get(tenant_id, contact_id)
        if person is None or not _usable(person, tenant_id):
            return OnFile(found=False)
        consent = await self._contacts.consent(tenant_id, person.id)
        return OnFile(
            found=True,
            dob=person.dob,
            text=person.mobile or consent.phone or "",
            email=person.email or consent.email_address or "",
        )

    async def names(self, tenant_id: UUID, contact_ids: Sequence[UUID]) -> dict[UUID, PatientName]:
        found: dict[UUID, PatientName] = {}
        for contact_id in contact_ids:
            person = await self._contacts.get(tenant_id, contact_id)
            if person is not None and person.tenant_id == tenant_id:
                found[contact_id] = PatientName(
                    contact_id, person.first_name, person.last_name[:1].upper()
                )
        return found


class PortalSender:
    """The code and the invitation through `messaging`, which keeps the record of each.
    The code's words are never kept."""

    def __init__(self, session: AsyncSession, messaging: MessagingService) -> None:
        self._messaging = messaging
        self._people = FormPeople(session)

    async def _organization(self, tenant_id: UUID) -> str:
        return (await self._people.organization(tenant_id, None)).name or "Your provider"

    async def send_code(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        kind: AddressKind,
        address: str,
        code: str,
        challenge_id: UUID,
        attempt: int,
    ) -> bool:
        definition = code_template(kind)
        saved = await self._messaging.saved_template(tenant_id, OWNER, CODE, kind)
        body = render(
            definition,
            saved.body if saved else "",
            {"code": code, "organization": await self._organization(tenant_id)},
        )
        try:
            message = await self._messaging.send(
                Outgoing(
                    tenant_id=tenant_id,
                    channel=kind,
                    contact_id=contact_id,
                    address=address,
                    body=body,
                    purpose="transactional",
                    module=OWNER,
                    idempotency_key=f"portal:code:{challenge_id}:{attempt}",
                    record_type="portal_sign_in",
                    record_id=challenge_id,
                    template_key=CODE,
                    template_version=saved.version if saved else 0,
                    audience="contact",
                    key=f"code:{challenge_id}:{attempt}",
                    attempt=attempt,
                    keep_words=False,
                )
            )
        except OutsideSystemError:
            log.info("portal.code_not_sent", challenge_id=str(challenge_id))
            return False
        return message.status in SENT_STATES

    async def send_invite(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        kind: AddressKind,
        address: str,
        url: str,
        link_id: UUID,
        by: UUID,
        days: int,
    ) -> bool:
        definition = invite_template(kind)
        saved = await self._messaging.saved_template(tenant_id, OWNER, INVITE, kind)
        body = render(
            definition,
            saved.body if saved else "",
            {"organization": await self._organization(tenant_id), "link": url, "days": str(days)},
        )
        try:
            message = await self._messaging.send(
                Outgoing(
                    tenant_id=tenant_id,
                    channel=kind,
                    contact_id=contact_id,
                    address=address,
                    body=body,
                    purpose="care",
                    module=OWNER,
                    idempotency_key=f"portal:invite:{link_id}",
                    record_type="contact",
                    record_id=contact_id,
                    template_key=INVITE,
                    template_version=saved.version if saved else 0,
                    audience="contact",
                    sent_by=by,
                    key=f"invite:{link_id}",
                    keep_words=False,
                )
            )
        except OutsideSystemError:
            log.info("portal.invite_not_sent", link_id=str(link_id))
            return False
        return message.status in SENT_STATES


_LOCATED: dict[str, tuple[float, float] | None] = {}
"""ZIP codes and office addresses already located, kept for the process. Never a
patient's street address."""


async def _locate(geocoder: Geocoder, place: str) -> tuple[float, float] | None:
    if place in _LOCATED:
        return _LOCATED[place]
    try:
        point = await asyncio.to_thread(geocoder.locate, place)
    except OutsideSystemError:
        log.info("portal.office_not_located")
        return None
    found = (point.latitude, point.longitude) if point is not None else None
    if len(_LOCATED) < 5_000:
        _LOCATED[place] = found
    return found


class PortalRecords:
    """The patient's own records, each asked of its owner module on the tenant's session."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._contacts = contact_service(session)
        self._orders = order_service(session)
        self._deliveries = SqlDeliveryStore(session)
        self._shipments = SqlShipmentStore(session)
        self._forms = form_services(settings)(session)
        self._documents = document_service(session, object_store(settings))
        self._lists = document_lists(session)
        self._billing = payment_services(settings)(session)
        self._policies = SqlPolicyStore(session)
        self._payers = SqlPayerStore(session)
        self._people = FormPeople(session)
        self._branding = SqlBrandingStore(session)
        self._geocoder = build_maps(settings)[0]

    async def organization(self, tenant_id: UUID) -> Organization:
        found = await self._people.organization(tenant_id, None)
        look = await self._branding.branding(tenant_id)
        if look is None:
            return Organization(name=found.name, phone=found.phone)
        return Organization(
            name=look.display_name or found.name,
            phone=look.support_phone or found.phone,
            accent_color=look.accent_color,
            accent_ink=contrast_ink(look.accent_color) if look.accent_color else "",
            welcome=look.portal_welcome,
        )

    async def document_kinds(self, tenant_id: UUID) -> list[tuple[str, str]]:
        for item in await self._lists.current(tenant_id):
            if item.key == "document_type":
                return [(o.code, o.label) for o in item.options if o.active]
        return []

    async def _own_orders(self, tenant_id: UUID, contact_id: UUID) -> list[OrderView]:
        found: list[OrderView] = []
        orders = [
            o
            for o in await self._orders.of_contact(tenant_id, contact_id)
            if o.tenant_id == tenant_id and o.contact_id == contact_id
        ]
        names = await product_names(
            self._session, tenant_id, [i.code for o in orders for i in o.items]
        )
        for order in orders:
            delivery = await self._deliveries.get(tenant_id, order.id)
            shipment = await self._shipments.live_for_order(tenant_id, order.id)
            found.append(
                OrderView(
                    id=order.id,
                    number=order.number,
                    status=order.status,
                    status_label=STATUS_LABEL[order.status],
                    created_on=order.created_at.date(),
                    items=tuple(
                        OrderLine(i.code, i.quantity, names.get(i.code, "")) for i in order.items
                    ),
                    delivery=delivery.method if delivery is not None else "",
                    delivery_status=delivery.status if delivery is not None else "",
                    delivery_on=(
                        (delivery.delivered_at or delivery.planned_at)
                        if delivery is not None
                        else None
                    ),
                    tracking=shipment.tracking_number if shipment is not None else "",
                )
            )
        return sorted(found, key=lambda o: (o.created_on, o.number), reverse=True)

    async def orders(self, tenant_id: UUID, contact_id: UUID) -> list[OrderView]:
        return await self._own_orders(tenant_id, contact_id)

    async def _visible(
        self, tenant_id: UUID, contact_id: UUID, kinds: Sequence[str]
    ) -> list[DocumentView]:
        wanted = set(kinds)
        found: list[DocumentView] = []
        owners: list[tuple[str, UUID, str]] = [(CONTACT_OWNER, contact_id, "")]
        signed: set[UUID] = set()
        for order in await self._orders.of_contact(tenant_id, contact_id):
            if order.contact_id != contact_id:
                continue
            owners.append((ORDER_OWNER, order.id, order.number))
            for form in await self._forms.of_order(tenant_id, order.id):
                if form.status == "signed" and form.signed_document_id is not None:
                    signed.add(form.signed_document_id)
        for owner_type, owner_id, number in owners:
            documents, _ = await self._documents.of_owner(
                tenant_id, owner_type, owner_id, limit=200
            )
            for document in documents:
                if document.active and (document.kind in wanted or document.id in signed):
                    found.append(
                        DocumentView(
                            id=document.id,
                            title=document.title,
                            kind=document.kind,
                            received_at=document.received_at,
                            content_type=document.content_type,
                            order_number=number,
                        )
                    )
        return sorted(found, key=lambda d: d.received_at, reverse=True)

    async def documents(
        self, tenant_id: UUID, contact_id: UUID, kinds: Sequence[str]
    ) -> list[DocumentView]:
        return await self._visible(tenant_id, contact_id, kinds)

    async def open_document(
        self, tenant_id: UUID, contact_id: UUID, document_id: UUID, kinds: Sequence[str]
    ) -> FileView | None:
        allowed = {d.id for d in await self._visible(tenant_id, contact_id, kinds)}
        allowed |= {f.document_id for f in await self.forms(tenant_id, contact_id)}
        if document_id not in allowed:
            return None
        try:
            got = await self._documents.download(tenant_id, document_id)
        except NotFoundError:
            return None
        return FileView(got.document.title, got.version.content_type, got.data)

    async def forms(self, tenant_id: UUID, contact_id: UUID) -> list[FormView]:
        found: list[FormView] = []
        for order in await self._orders.of_contact(tenant_id, contact_id):
            if order.contact_id != contact_id or order.status == "cancelled":
                continue
            templates = await self._forms.templates(tenant_id)
            for form in await self._forms.of_order(tenant_id, order.id):
                if form.status != "printed":
                    continue
                if not template_for(templates, tenant_id, order.order_type, form.kind).signature:
                    continue
                found.append(
                    FormView(
                        id=form.id,
                        order_id=order.id,
                        order_number=order.number,
                        title=form.title,
                        document_id=form.document_id,
                        printed_at=form.printed_at,
                    )
                )
        return found

    async def sign_form(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        order_id: UUID,
        form_id: UUID,
        *,
        name: str,
        relation: str,
        drawing: bytes,
    ) -> None:
        order = await self._orders.get(tenant_id, order_id)
        if order is None or order.contact_id != contact_id:
            raise NotFoundError("that form is not waiting for your signature")
        await self._forms.sign(
            tenant_id,
            PORTAL_ACTOR,
            order_id,
            form_id,
            name=name,
            relation=relation,
            drawing=drawing,
            witness="Signed online by the patient on the patient portal",
        )

    async def bills(self, tenant_id: UUID, contact_id: UUID) -> BillsView:
        account = await self._billing.account(tenant_id, contact_id)
        invoices, _ = await self._billing.invoices(tenant_id, contact_id=contact_id, limit=50)
        requests, _ = await self._billing.requests(tenant_id, contact_id=contact_id, limit=50)
        return BillsView(
            balance_cents=account.balance_cents,
            currency="USD",
            invoices=tuple(
                InvoiceView(
                    id=i.id,
                    number=i.number,
                    issued_on=i.issued_on,
                    due_on=i.due_on,
                    amount_cents=i.total_cents,
                    open_cents=i.total_cents if i.status == "open" else 0,
                    status=i.status,
                )
                for i in invoices
                if i.status != "void"
            ),
            pay_links=tuple(
                PayLinkView(
                    id=r.id,
                    amount_cents=r.amount_cents,
                    description=r.description,
                    url=r.url,
                    created_at=r.created_at,
                )
                for r in requests
                if r.status == "pending" and r.url
            ),
            can_pay=self._billing.connected,
        )

    async def pay(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        return_url: str,
        *,
        amount_cents: int,
        fee_cents: int,
    ) -> str:
        requests, _ = await self._billing.requests(tenant_id, contact_id=contact_id, limit=50)
        for waiting in requests:
            if (
                waiting.status == "pending"
                and waiting.url
                and waiting.amount_cents == amount_cents
                and waiting.fee_cents == fee_cents
            ):
                return waiting.url
        account = await self._billing.account(tenant_id, contact_id)
        made = await self._billing.request(
            tenant_id,
            None,
            contact_id=contact_id,
            amount_cents=amount_cents,
            description=(
                "Your balance" if amount_cents == account.balance_cents else "Part of your balance"
            )
            + (f" plus an online payment fee of ${fee_cents / 100:.2f}" if fee_cents else ""),
            return_url=return_url,
            fee_cents=fee_cents,
        )
        return made.url

    async def offices(
        self, tenant_id: UUID, zip_code: str
    ) -> tuple[list[Office], tuple[float, float] | None]:
        geocoder = self._geocoder
        found: list[Office] = []
        for branch in await SqlBranchStore(self._session).list(tenant_id):
            if not branch.active or branch.tenant_id != tenant_id:
                continue
            a = branch.address
            point = None
            if geocoder is not None and a.is_complete:
                point = await _locate(geocoder, f"{a.line1}, {a.city}, {a.state} {a.postal_code}")
            found.append(
                Office(
                    name=branch.name,
                    line1=a.line1,
                    line2=a.line2,
                    city=a.city,
                    state=a.state,
                    zip=a.postal_code,
                    phone=branch.phone,
                    latitude=point[0] if point else None,
                    longitude=point[1] if point else None,
                )
            )
        here = await _locate(geocoder, zip_code) if geocoder is not None and zip_code else None
        return found, here

    async def add_card(
        self, tenant_id: UUID, contact_id: UUID, *, side: str, data: bytes, content_type: str
    ) -> UUID:
        kinds = {code for code, _ in await self.document_kinds(tenant_id)}
        made = await self._documents.upload(
            tenant_id,
            contact_id,
            owner_type=CONTACT_OWNER,
            owner_id=contact_id,
            kind="IC" if "IC" in kinds else "OT",
            title=f"Insurance card ({side}) from the patient portal",
            data=data,
            content_type=content_type,
        )
        return made.id

    async def details(self, tenant_id: UUID, contact_id: UUID) -> DetailsView:
        person = await self._contacts.get(tenant_id, contact_id)
        if person is None or person.tenant_id != tenant_id:
            raise NotFoundError("that patient is not on file")
        return DetailsView(
            first_name=person.first_name,
            last_name=person.last_name,
            mobile=person.mobile,
            phone=person.phone,
            email=person.email,
            address=person.address,
            address2=person.address2,
            city=person.city,
            state=person.state,
            zip=person.zip,
        )

    async def insurance(self, tenant_id: UUID, contact_id: UUID) -> list[PolicyView]:
        found: list[PolicyView] = []
        for policy in await self._policies.of_contact(tenant_id, contact_id):
            if not policy.active:
                continue
            payer = await self._payers.get(tenant_id, policy.payer_id) if policy.payer_id else None
            found.append(
                PolicyView(
                    payer_name=(payer.name if payer is not None else "") or policy.payer_name,
                    rank=policy.level,
                    member_id_end=policy.member_id[-4:] if policy.member_id else "",
                    active=policy.active,
                    starts_on=_day(policy.starts),
                    ends_on=_day(policy.ends),
                )
            )
        return found

    async def apply_details(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, values: Mapping[str, str]
    ) -> None:
        person = await self._contacts.existing(tenant_id, contact_id)
        changed = replace(
            person,
            mobile=values.get("mobile", person.mobile),
            phone=values.get("phone", person.phone),
            email=values.get("email", person.email),
            address=values.get("address", person.address),
            address2=values.get("address2", person.address2),
            city=values.get("city", person.city),
            state=values.get("state", person.state),
            zip=values.get("zip", person.zip),
        )
        await self._contacts.change(tenant_id, by, contact_id, changed)


def _day(text: str) -> date | None:
    try:
        return date.fromisoformat(text) if text else None
    except ValueError:
        return None


class PortalNeedsYou:
    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def raise_item(self, request: ChangeRequest) -> UUID:
        item_id = uuid4()
        await self._work.raise_item(
            WorkItem(
                id=item_id,
                tenant_id=request.tenant_id,
                kind=NEEDS_YOU_KIND,
                record_type=RECORD_TYPE,
                record_id=request.id,
                summary=summary(request.kind),
                raised_by="portal",
                raised_by_module=OWNER,
                opened_at=utcnow(),
                details={"request_id": str(request.id), "contact_id": str(request.contact_id)},
                source="portal",
            )
        )
        return item_id

    async def settle(self, tenant_id: UUID, item_id: UUID, by: UUID, resolution: str) -> None:
        found = await self._work.get_item(tenant_id, item_id)
        if found is None or found.state != "open":
            return
        await self._work.update_item(
            replace(
                found,
                state="resolved",
                closed_at=utcnow(),
                closed_by=by,
                resolution=resolution[:500],
            )
        )


def build_captcha(settings: Settings) -> Captcha | None:
    """The CAPTCHA of this environment: Cloudflare Turnstile when its site key and secret
    name are set, else the local fake on a developer's machine, else none (the rate limits
    then stand alone)."""
    if settings.turnstile_site_key.strip() and settings.turnstile_secret_name.strip():
        name = settings.turnstile_secret_name.strip()

        def secret() -> str:
            try:
                return build_secret_store(settings).get(name) or ""
            except Exception as error:
                log.warning("portal.captcha_secret_unreadable", error=type(error).__name__)
                return ""

        return TurnstileCaptcha(settings.turnstile_site_key, secret)
    return FakeCaptcha() if settings.env == "local" else None


def portal_url(settings: Settings) -> Callable[[UUID], str]:
    base = settings.web_base_url.rstrip("/")
    return lambda tenant_id: f"{base}/p/portal/{tenant_id}"


def build_portal_runtime(settings: Settings) -> PortalRuntime:
    messaging = messaging_services(settings)
    captcha = build_captcha(settings)
    # On a developer's machine nothing is really sent, so the page shows the code.
    show_codes = settings.env == "local" and settings.sends_held
    url = portal_url(settings)

    def links(session: AsyncSession) -> SecureLinkService:
        return SecureLinkService(SqlLinkStore(session))

    def sign_in(session: AsyncSession) -> PortalSignIn:
        return PortalSignIn(
            SqlPortalStore(session),
            PortalPatients(session),
            PortalSender(session, messaging(session)),
            links(session),
            captcha=captcha,
            show_codes=show_codes,
        )

    def patient(session: AsyncSession) -> PatientPortal:
        return PatientPortal(
            SqlPortalStore(session), PortalRecords(session, settings), PortalNeedsYou(session)
        )

    def staff(session: AsyncSession) -> PortalStaff:
        return PortalStaff(
            SqlPortalStore(session),
            links(session),
            PortalPatients(session),
            PortalRecords(session, settings),
            PortalSender(session, messaging(session)),
            PortalNeedsYou(session),
            portal_url=url,
        )

    return PortalRuntime(staff=staff, sign_in=sign_in, patient=patient, links=links)
