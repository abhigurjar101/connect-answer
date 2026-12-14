"""The portal for doctors, facilities and labs, and the wiring from its ports to the modules
around it.

`portal` imports no other module. Here, on the tenant's session: doctors and places are
`directory`'s; orders, their papers and the signed copy's signature page are `orders`';
files are `documents`'; patients are `contacts`'; device compliance is `compliance`'s;
product names come from the client's own `inventory` items, else the HCPCS description of
`reference`; the code and the invitation leave through `messaging` (as transactional
messages to a professional, not a contact); a declined paper, a result sent back and a
doctor's asked-for change raise a "Needs you" item in `workqueue`. The platform's index of
organizations is a control-plane table (cp_0010), used only when
`CONNECT_PRO_ORGANIZATIONS` is on.
"""

from __future__ import annotations

import hashlib
import io
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from uuid import UUID, uuid4

import structlog
from PIL import Image
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.compliance.wiring import compliance_services
from connect.composition.contacts.wiring import contact_service
from connect.composition.directory.wiring import directory_service
from connect.composition.documents.wiring import document_lists, document_service, object_store
from connect.composition.messaging.recipients import PortalRecipients
from connect.composition.messaging.wiring import messaging_services
from connect.composition.orders.wiring import (
    ORDER_OWNER,
    FormPeople,
    order_lists,
    paperwork_service,
)
from connect.composition.portal.product_names import product_names
from connect.composition.portal.templates import (
    PRO_CODE,
    PRO_INVITE,
    pro_code_template,
    pro_invite_template,
)
from connect.composition.portal.wiring import build_captcha
from connect.composition.workqueue.wiring import workqueue_service
from connect.integrations.ports import OutsideSystemError
from connect.modules.messaging.application.service import MessagingService
from connect.modules.messaging.domain.messages import Outgoing
from connect.modules.messaging.domain.templates import render
from connect.modules.orders.domain.forms import SignaturePage
from connect.modules.orders.domain.orders import STATUS_LABEL, Order
from connect.modules.orders.domain.paperwork import PAPER_STATE_LABEL, Paper
from connect.modules.orders.infrastructure.form_pdf import PillowFormPrinter
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.modules.portal.api.pro_dependencies import ProRuntime
from connect.modules.portal.application.links import SecureLinkService
from connect.modules.portal.application.ports import DocumentView, FileView
from connect.modules.portal.application.pro_ports import (
    ComplianceView,
    DoctorView,
    OtherOrganization,
    PlaceView,
    ProItem,
    ProOrder,
    ProPaper,
    ProPatient,
    Raised,
    Signed,
)
from connect.modules.portal.application.pros import ProPortal, ProSignIn, ProStaff
from connect.modules.portal.domain.pros import SignRequest
from connect.modules.portal.domain.requests import OWNER
from connect.modules.portal.infrastructure.pro_repository import SqlProStore
from connect.modules.portal.infrastructure.repository import SqlLinkStore
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.common.errors import NotFoundError, ValidationError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.tenancy.context import apply_session_context

log = structlog.get_logger(__name__)

SENT_STATES = frozenset({"sent", "delivered", "queued", "scheduled"})
SIGNED_FALLBACK_KIND = "OT"
"""A signed copy is filed as its draft's kind; a draft with no kind (a fax) as Other."""
DEVICE_LABEL = {
    "monitoring": "Being monitored",
    "at_risk": "At risk",
    "met": "Met",
    "not_met": "Not met",
    "ended": "Ended",
}


def _signed_on_label(at: datetime) -> str:
    return at.strftime("%m/%d/%Y %H:%M UTC")


class ProPortalRecords:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._directory = directory_service(session)
        self._orders = SqlOrderStore(session)
        self._lists = order_lists(session)
        self._paperwork = paperwork_service(session)
        self._documents = document_service(session, object_store(settings))
        self._document_lists = document_lists(session)
        self._contacts = contact_service(session)
        self._compliance = compliance_services(settings)(session)
        self._people = FormPeople(session)
        self._printer = PillowFormPrinter()

    async def _labels(self, tenant_id: UUID, key: str) -> dict[str, str]:
        for item in await self._lists.current(tenant_id):
            if item.key == key:
                return {o.code: o.label for o in item.options}
        return {}

    async def doctor(self, tenant_id: UUID, person_id: UUID) -> DoctorView | None:
        found = await self._directory.person(tenant_id, person_id)
        if found is None or found.tenant_id != tenant_id:
            return None
        return DoctorView(
            id=found.id,
            first_name=found.first_name,
            last_name=found.last_name,
            credential=found.credential,
            npi=found.npi,
            specialty=found.specialty,
            phone=found.phone,
            fax=found.fax,
            email=found.email,
            line1=found.line1,
            line2=found.line2,
            city=found.city,
            state=found.state,
            zip=found.zip,
            practice_name=found.practice_name,
            active=found.active,
        )

    async def place(self, tenant_id: UUID, place_id: UUID) -> PlaceView | None:
        found = await self._directory.place(tenant_id, place_id)
        if found is None or found.tenant_id != tenant_id:
            return None
        return PlaceView(id=found.id, name=found.name, kind=found.kind, active=found.active)

    async def organization_name(self, tenant_id: UUID) -> tuple[str, str]:
        found = await self._people.organization(tenant_id, None)
        return found.name, found.phone

    async def _patient_of(self, tenant_id: UUID, contact_id: UUID) -> tuple[str, str]:
        person = await self._contacts.get(tenant_id, contact_id)
        if person is None or person.tenant_id != tenant_id:
            return "", ""
        return f"{person.first_name} {person.last_name}".strip(), person.dob

    async def _pro_orders(self, tenant_id: UUID, orders: Sequence[Order]) -> list[ProOrder]:
        names = await product_names(
            self._session, tenant_id, [i.code for o in orders for i in o.items]
        )
        types = await self._labels(tenant_id, "order_type")
        patients: dict[UUID, tuple[str, str]] = {}
        found: list[ProOrder] = []
        for order in orders:
            if order.tenant_id != tenant_id:
                continue
            if order.contact_id not in patients:
                patients[order.contact_id] = await self._patient_of(tenant_id, order.contact_id)
            name, dob = patients[order.contact_id]
            found.append(
                ProOrder(
                    id=order.id,
                    number=order.number,
                    status=order.status,
                    status_label=STATUS_LABEL[order.status],
                    created_on=order.created_at.date(),
                    contact_id=order.contact_id,
                    patient_name=name,
                    patient_dob=dob,
                    order_type=types.get(order.order_type, order.order_type),
                    prescriber_npi=order.prescriber_npi,
                    items=tuple(
                        ProItem(i.code, names.get(i.code, ""), i.quantity) for i in order.items
                    ),
                )
            )
        return found

    async def order(self, tenant_id: UUID, order_id: UUID) -> ProOrder | None:
        found = await self._orders.get(tenant_id, order_id)
        if found is None:
            return None
        orders = await self._pro_orders(tenant_id, [found])
        return orders[0] if orders else None

    async def order_number(self, tenant_id: UUID, number: str) -> ProOrder | None:
        found = await self._orders.by_number(tenant_id, number)
        if found is None:
            return None
        orders = await self._pro_orders(tenant_id, [found])
        return orders[0] if orders else None

    async def orders_by_npi(self, tenant_id: UUID, npi: str) -> list[ProOrder]:
        return await self._pro_orders(tenant_id, await self._orders.of_prescriber(tenant_id, npi))

    async def _paper(
        self, tenant_id: UUID, order: Order, paper: Paper, kinds: Mapping[str, str]
    ) -> ProPaper:
        name, dob = await self._patient_of(tenant_id, order.contact_id)
        return ProPaper(
            id=paper.id,
            order_id=order.id,
            order_number=order.number,
            kind=paper.kind,
            kind_label=kinds.get(paper.kind, paper.kind),
            state=paper.state,
            state_label=PAPER_STATE_LABEL[paper.state],
            contact_id=order.contact_id,
            patient_name=name,
            patient_dob=dob,
            requested_from=paper.requested_from,
            signed_on=paper.signed_on,
            valid_until=paper.valid_until,
            document_id=paper.document_id,
        )

    async def paper(self, tenant_id: UUID, order_id: UUID, paper_id: UUID) -> ProPaper | None:
        order = await self._orders.get(tenant_id, order_id)
        if order is None:
            return None
        try:
            found = await self._paperwork.existing(tenant_id, order_id, paper_id)
        except NotFoundError:
            return None
        return await self._paper(
            tenant_id, order, found, await self._labels(tenant_id, "paperwork_kind")
        )

    async def papers(self, tenant_id: UUID, order_id: UUID) -> list[ProPaper]:
        order = await self._orders.get(tenant_id, order_id)
        if order is None:
            return []
        kinds = await self._labels(tenant_id, "paperwork_kind")
        return [
            await self._paper(tenant_id, order, p, kinds)
            for p in await self._paperwork.of_order(tenant_id, order_id)
            if not p.replaced
        ]

    async def ask_paper(
        self, tenant_id: UUID, by: UUID, order_id: UUID, paper_id: UUID, doctor_id: UUID
    ) -> None:
        await self._paperwork.request(
            tenant_id,
            order_id,
            paper_id,
            how="portal",
            requested_from=doctor_id,
            by=by,
            by_module="portal",
        )

    async def _as_pdf(self, data: bytes, content_type: str) -> bytes:
        if content_type == "application/pdf":
            return data
        if content_type.startswith("image/"):
            try:
                picture = Image.open(io.BytesIO(data))
                frames: list[Image.Image] = []
                for index in range(getattr(picture, "n_frames", 1)):
                    picture.seek(index)
                    frames.append(picture.convert("RGB"))
            except (OSError, ValueError, Image.DecompressionBombError) as error:
                raise ValidationError("the paper's picture could not be read") from error
            buffer = io.BytesIO()
            frames[0].save(buffer, format="PDF", save_all=True, append_images=frames[1:])
            return buffer.getvalue()
        raise ValidationError("only a PDF or a picture can be signed here")

    async def sign_paper(
        self,
        tenant_id: UUID,
        request: SignRequest,
        *,
        signer: str,
        npi: str,
        signed_at: datetime,
        by: UUID,
    ) -> Signed:
        order = await self._orders.get(tenant_id, request.order_id)
        if order is None:
            raise NotFoundError("that order is not in the office's records")
        got = await self._documents.download(tenant_id, request.document_id)
        draft = await self._as_pdf(got.data, got.version.content_type)
        paper = await self._paperwork.existing(tenant_id, request.order_id, request.paper_id)
        kinds = await self._labels(tenant_id, "paperwork_kind")
        title = kinds.get(paper.kind, paper.kind)
        data = self._printer.signed(
            draft,
            SignaturePage(
                form_title=title,
                order_number=order.number,
                printed_sha256=hashlib.sha256(got.data).hexdigest(),
                signer_name=f"{signer} (NPI {npi})" if npi else signer,
                signer_relation="Ordering doctor",
                signed_at=signed_at,
                witness="Signed online on the doctor portal, with the doctor's signing PIN",
                statement=(
                    "I signed the paper named above, as it was shown to me, with my signing"
                    f" PIN on {_signed_on_label(signed_at)}."
                ),
            ),
        )
        document = await self._documents.upload(
            tenant_id,
            by,
            owner_type=ORDER_OWNER,
            owner_id=order.id,
            kind=got.document.kind or SIGNED_FALLBACK_KIND,
            title=f"{title} - {order.number} (signed by the doctor)",
            data=data,
            content_type="application/pdf",
        )
        if paper.state in ("needed", "requested"):
            await self._paperwork.receive(
                tenant_id, order.id, paper.id, document.id, by=by, by_module="portal"
            )
            await self._paperwork.sign(
                tenant_id,
                order.id,
                paper.id,
                signed_on=self._paperwork.today(),
                by=by,
                by_module="portal",
            )
        return Signed(document.id)

    async def _documents_of(self, tenant_id: UUID, order_id: UUID) -> list[DocumentView]:
        order = await self._orders.get(tenant_id, order_id)
        if order is None:
            return []
        documents, _ = await self._documents.of_owner(tenant_id, ORDER_OWNER, order_id, limit=200)
        return [
            DocumentView(
                id=d.id,
                title=d.title,
                kind=d.kind,
                received_at=d.received_at,
                content_type=d.content_type,
                order_number=order.number,
            )
            for d in documents
            if d.active
        ]

    async def documents(
        self, tenant_id: UUID, order_ids: Sequence[UUID], kinds: Sequence[str]
    ) -> list[DocumentView]:
        wanted = set(kinds)
        found: list[DocumentView] = []
        for order_id in dict.fromkeys(order_ids):
            found.extend(
                d
                for d in await self._documents_of(tenant_id, order_id)
                if not wanted or d.kind in wanted
            )
        return found

    async def order_documents_all(self, tenant_id: UUID, order_id: UUID) -> list[DocumentView]:
        return await self._documents_of(tenant_id, order_id)

    async def open_document(self, tenant_id: UUID, document_id: UUID) -> FileView | None:
        try:
            got = await self._documents.download(tenant_id, document_id)
        except NotFoundError:
            return None
        return FileView(got.document.title, got.version.content_type, got.data)

    async def patient(self, tenant_id: UUID, contact_id: UUID) -> ProPatient | None:
        person = await self._contacts.get(tenant_id, contact_id)
        if person is None or person.tenant_id != tenant_id:
            return None
        return ProPatient(
            contact_id=person.id,
            name=f"{person.first_name} {person.last_name}".strip(),
            dob=person.dob,
            phone=person.mobile or person.phone,
            city=person.city,
            state=person.state,
        )

    async def compliance(self, tenant_id: UUID, order_ids: Sequence[UUID]) -> list[ComplianceView]:
        found: list[ComplianceView] = []
        devices = []
        for order_id in dict.fromkeys(order_ids):
            page, _ = await self._compliance.devices(tenant_id, order_id=order_id, limit=50)
            devices.extend(page)
        names = await product_names(self._session, tenant_id, [d.item_code for d in devices])
        for device in devices:
            windows = await self._compliance.windows(tenant_id, device.id, limit=1)
            last = windows[0] if windows else None
            found.append(
                ComplianceView(
                    device_id=device.id,
                    contact_id=device.contact_id,
                    order_id=device.order_id,
                    item_code=device.item_code,
                    item_name=names.get(device.item_code, ""),
                    setup_on=device.setup_on,
                    status=device.status,
                    status_label=DEVICE_LABEL.get(device.status) or device.status,
                    days_met=last.days_met if last else 0,
                    days_required=last.days_required if last else 0,
                    window_end=last.window_end if last else None,
                )
            )
        return found

    async def add_result(
        self,
        tenant_id: UUID,
        order_id: UUID,
        *,
        kind: str,
        title: str,
        data: bytes,
        content_type: str,
        by: UUID,
    ) -> UUID:
        document = await self._documents.upload(
            tenant_id,
            by,
            owner_type=ORDER_OWNER,
            owner_id=order_id,
            kind=kind,
            title=f"{title} (sent on the portal)",
            data=data,
            content_type=content_type,
        )
        return document.id

    async def apply_profile(
        self, tenant_id: UUID, by: UUID, doctor_id: UUID, values: Mapping[str, str]
    ) -> None:
        found = await self._directory.person(tenant_id, doctor_id)
        if found is None:
            raise NotFoundError("that doctor is not in your directory")
        changed = replace(
            found,
            **{
                name: value
                for name, value in values.items()
                if name
                in (
                    "phone",
                    "fax",
                    "email",
                    "line1",
                    "line2",
                    "city",
                    "state",
                    "zip",
                    "practice_name",
                )
            },
        )
        await self._directory.change_person(tenant_id, by, doctor_id, changed)

    async def document_kinds(self, tenant_id: UUID) -> list[tuple[str, str]]:
        for item in await self._document_lists.current(tenant_id):
            if item.key == "document_type":
                return [(o.code, o.label) for o in item.options if o.active]
        return []


class ProPortalSender:
    """The code and the invitation through `messaging`, to a professional who is not a
    contact. The code's words are never kept."""

    def __init__(self, session: AsyncSession, messaging: MessagingService) -> None:
        self._messaging = messaging
        self._people = FormPeople(session)

    async def _send(
        self,
        tenant_id: UUID,
        member_id: UUID,
        kind: str,
        address: str,
        *,
        key: str,
        body: str,
        version: int,
        idempotency: str,
        by: UUID | None,
        attempt: int = 0,
    ) -> bool:
        try:
            message = await self._messaging.send_to_professional(
                Outgoing(
                    tenant_id=tenant_id,
                    channel=kind,  # type: ignore[arg-type]
                    contact_id=None,
                    address=address,
                    body=body,
                    purpose="transactional",
                    module=OWNER,
                    idempotency_key=idempotency,
                    record_type="pro_member",
                    record_id=member_id,
                    template_key=key,
                    template_version=version,
                    audience="professional",
                    sent_by=by,
                    key=idempotency,
                    attempt=attempt,
                    keep_words=False,
                )
            )
        except OutsideSystemError:
            log.info("pro_portal.message_not_sent", member_id=str(member_id))
            return False
        return message.status in SENT_STATES

    async def _organization(self, tenant_id: UUID) -> str:
        return (await self._people.organization(tenant_id, None)).name or "Your provider"

    async def send_code(
        self,
        tenant_id: UUID,
        member_id: UUID,
        kind: str,
        address: str,
        code: str,
        challenge_id: UUID,
        attempt: int,
    ) -> bool:
        saved = await self._messaging.saved_template(tenant_id, OWNER, PRO_CODE, kind)
        body = render(
            pro_code_template(kind),
            saved.body if saved else "",
            {"code": code, "organization": await self._organization(tenant_id)},
        )
        return await self._send(
            tenant_id,
            member_id,
            kind,
            address,
            key=PRO_CODE,
            body=body,
            version=saved.version if saved else 0,
            idempotency=f"pro:code:{challenge_id}:{attempt}",
            by=None,
            attempt=attempt,
        )

    async def send_invite(
        self,
        tenant_id: UUID,
        member_id: UUID,
        kind: str,
        address: str,
        url: str,
        link_id: UUID,
        by: UUID,
        days: int,
    ) -> bool:
        saved = await self._messaging.saved_template(tenant_id, OWNER, PRO_INVITE, kind)
        body = render(
            pro_invite_template(kind),
            saved.body if saved else "",
            {"organization": await self._organization(tenant_id), "link": url, "days": str(days)},
        )
        return await self._send(
            tenant_id,
            member_id,
            kind,
            address,
            key=PRO_INVITE,
            body=body,
            version=saved.version if saved else 0,
            idempotency=f"pro:invite:{link_id}",
            by=by,
        )


class ProPortalNeedsYou:
    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def raise_item(self, tenant_id: UUID, raised: Raised) -> UUID:
        item_id = uuid4()
        await self._work.raise_item(
            WorkItem(
                id=item_id,
                tenant_id=tenant_id,
                kind=raised.kind,
                record_type=raised.record_type,
                record_id=raised.record_id,
                summary=raised.summary,
                raised_by="portal",
                raised_by_module=OWNER,
                opened_at=utcnow(),
                details=dict(raised.details),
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


class ControlPlaneIndex:
    """The platform's index of the organizations a doctor works with (cp_0010): keys and
    tenant ids only. `enabled` is the platform setting."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @property
    def enabled(self) -> bool:
        return self._settings.pro_organizations

    async def _context(self, session: AsyncSession) -> None:
        await apply_session_context(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )

    async def note(self, tenant_id: UUID, key: str) -> None:
        if not self.enabled:
            return
        try:
            async with get_databases(self._settings).control_plane() as session:
                await self._context(session)
                await session.execute(
                    text(
                        "INSERT INTO professional_directory (key_hash, tenant_id)"
                        " VALUES (:key, :tenant) ON CONFLICT DO NOTHING"
                    ),
                    {"key": key, "tenant": tenant_id},
                )
                await session.commit()
        except Exception as error:  # the index is a convenience; signing in goes on
            log.warning("pro_portal.index_not_noted", error=type(error).__name__)

    async def find(self, key: str) -> list[OtherOrganization]:
        if not self.enabled:
            return []
        async with get_databases(self._settings).control_plane() as session:
            await self._context(session)
            rows = await session.execute(
                text(
                    "SELECT d.tenant_id, t.name FROM professional_directory d"
                    " JOIN tenants t ON t.id = d.tenant_id"
                    " WHERE d.key_hash = :key ORDER BY t.name"
                ),
                {"key": key},
            )
            found = [OtherOrganization(row.tenant_id, row.name) for row in rows]
            await session.rollback()
        return found


def pro_url(settings: Settings) -> Callable[[UUID], str]:
    base = settings.web_base_url.rstrip("/")
    return lambda tenant_id: f"{base}/p/pro/{tenant_id}"


def build_pro_runtime(settings: Settings) -> ProRuntime:
    messaging = messaging_services(settings)
    captcha = build_captcha(settings)
    show_codes = settings.env == "local" and settings.sends_held
    index = ControlPlaneIndex(settings)
    url = pro_url(settings)

    def links(session: AsyncSession) -> SecureLinkService:
        return SecureLinkService(SqlLinkStore(session))

    def sign_in(session: AsyncSession) -> ProSignIn:
        return ProSignIn(
            SqlProStore(session),
            ProPortalSender(session, messaging(session)),
            links(session),
            captcha=captcha,
            index=index,
            show_codes=show_codes,
        )

    def portal(session: AsyncSession) -> ProPortal:
        return ProPortal(
            SqlProStore(session),
            ProPortalRecords(session, settings),
            ProPortalNeedsYou(session),
            sign_in(session),
            actor=lambda member_id: member_id,
        )

    def staff(session: AsyncSession) -> ProStaff:
        return ProStaff(
            SqlProStore(session),
            links(session),
            ProPortalRecords(session, settings),
            ProPortalSender(session, messaging(session)),
            ProPortalNeedsYou(session),
            portal_url=url,
            index_enabled=settings.pro_organizations,
            recipients=PortalRecipients(session),
        )

    def organization(session: AsyncSession) -> ProPortalRecords:
        return ProPortalRecords(session, settings)

    return ProRuntime(
        staff=staff, sign_in=sign_in, portal=portal, records=organization, base_url=url
    )
