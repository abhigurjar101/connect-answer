"""The signed-in patient's portal, and the portal as staff work it."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from uuid import UUID, uuid4

from connect.modules.portal.application.links import SecureLinkService
from connect.modules.portal.application.ports import (
    BillsView,
    DetailsView,
    DocumentView,
    FileView,
    FormView,
    HomeCounts,
    IssuedLink,
    NeedsYou,
    OrderView,
    Organization,
    Patients,
    PolicyView,
    PortalStore,
    Records,
    Sender,
    StaffView,
)
from connect.modules.portal.application.sign_in import INVITE
from connect.modules.portal.domain.branches import Office, clean_zip, nearest
from connect.modules.portal.domain.links import clean_days
from connect.modules.portal.domain.requests import (
    CARD_SIDES,
    CARD_TYPES,
    MAX_CARD_BYTES,
    MAX_PENDING,
    Access,
    ChangeRequest,
    PortalSettings,
    RequestKind,
    RequestStatus,
    check_decision,
    clean_kinds,
    clean_pay_settings,
    clean_values,
    may_sign_in,
    online_fee,
    pay_amount,
)
from connect.modules.portal.domain.sign_in import AddressKind, Session
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from connect.platform.common.time import utcnow

MAX_PAGE = 200
INVITE_RECORD = "contact"
CLOSED_ORDER = frozenset({"done", "cancelled"})


def _acting(session: Session) -> UUID:
    if session.contact_id is None:
        raise PermissionDeniedError("choose which patient you are acting for first")
    return session.contact_id


class PatientPortal:
    """What a signed-in patient, or caregiver, sees and asks for. Every call acts for the
    patient the session chose, never for one the page names."""

    def __init__(
        self,
        store: PortalStore,
        records: Records,
        needs_you: NeedsYou | None,
        *,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._records = records
        self._needs_you = needs_you
        self._now = now
        self._new_id = new_id

    async def organization(self, tenant_id: UUID) -> Organization:
        return await self._records.organization(tenant_id)

    async def _kinds(self, tenant_id: UUID) -> tuple[str, ...]:
        return (await self._store.settings(tenant_id)).document_kinds

    async def home(self, session: Session) -> HomeCounts:
        contact_id = _acting(session)
        tenant_id = session.tenant_id
        orders = await self._records.orders(tenant_id, contact_id)
        documents = await self._records.documents(
            tenant_id, contact_id, await self._kinds(tenant_id)
        )
        forms = await self._records.forms(tenant_id, contact_id)
        bills = await self._records.bills(tenant_id, contact_id)
        requests, _ = await self._store.requests(
            tenant_id, contact_id=contact_id, status="pending", limit=MAX_PENDING, offset=0
        )
        return HomeCounts(
            open_orders=sum(1 for o in orders if o.status not in CLOSED_ORDER),
            documents=len(documents),
            to_sign=len(forms),
            open_requests=len(requests),
            balance_cents=bills.balance_cents,
        )

    async def orders(self, session: Session) -> list[OrderView]:
        return await self._records.orders(session.tenant_id, _acting(session))

    async def documents(self, session: Session) -> list[DocumentView]:
        return await self._records.documents(
            session.tenant_id, _acting(session), await self._kinds(session.tenant_id)
        )

    async def download(self, session: Session, document_id: UUID) -> FileView:
        found = await self._records.open_document(
            session.tenant_id,
            _acting(session),
            document_id,
            await self._kinds(session.tenant_id),
        )
        if found is None:
            raise NotFoundError("that document is not one of yours")
        return found

    async def forms(self, session: Session) -> list[FormView]:
        return await self._records.forms(session.tenant_id, _acting(session))

    async def sign(
        self,
        session: Session,
        order_id: UUID,
        form_id: UUID,
        *,
        name: str,
        relation: str,
        drawing: bytes,
        agreed: bool,
    ) -> None:
        """The patient, or the person acting for them, signs a form waiting for them. The
        signed copy is filed by orders like one signed at the office."""
        if not agreed:
            raise ValidationError("tick the box to agree that typing your name is your signature")
        contact_id = _acting(session)
        waiting = {
            f.id
            for f in await self._records.forms(session.tenant_id, contact_id)
            if f.order_id == order_id
        }
        if form_id not in waiting:
            raise NotFoundError("that form is not waiting for your signature")
        await self._records.sign_form(
            session.tenant_id,
            contact_id,
            order_id,
            form_id,
            name=name,
            relation=relation,
            drawing=drawing,
        )

    async def bills(self, session: Session) -> BillsView:
        found = await self._records.bills(session.tenant_id, _acting(session))
        settings = await self._store.settings(session.tenant_id)
        return replace(
            found,
            pay_minimum_cents=min(settings.pay_minimum_cents, max(found.balance_cents, 0)),
            pay_fee_cents=settings.pay_fee_cents,
            pay_fee_basis_points=settings.pay_fee_basis_points,
        )

    async def pay(self, session: Session, return_url: str, amount_cents: int | None = None) -> str:
        """A payment link for the balance, or for the part of it the patient chose. A fee,
        when the organization set one, is added on top and shown to them first."""
        bills = await self._records.bills(session.tenant_id, _acting(session))
        if not bills.can_pay:
            raise ConflictError("paying online is not switched on; please call the office")
        if bills.balance_cents <= 0:
            raise ConflictError("there is nothing to pay")
        settings = await self._store.settings(session.tenant_id)
        amount = pay_amount(settings, bills.balance_cents, amount_cents)
        return await self._records.pay(
            session.tenant_id,
            _acting(session),
            return_url,
            amount_cents=amount,
            fee_cents=online_fee(settings, amount),
        )

    async def offices(self, session: Session, zip_code: str = "") -> tuple[str, list[Office]]:
        """The offices nearest a ZIP code: the one asked for, else the patient's own."""
        wanted = zip_code.strip()
        if not wanted:
            wanted = (await self._records.details(session.tenant_id, _acting(session))).zip
        if not wanted:
            return "", []
        cleaned = clean_zip(wanted)
        found, here = await self._records.offices(session.tenant_id, cleaned)
        return cleaned, nearest(found, here, cleaned)

    async def attach_card(
        self, session: Session, request_id: UUID, *, side: str, data: bytes, content_type: str
    ) -> ChangeRequest:
        """A photo of the insurance card, front or back, on an insurance request still
        waiting. It is filed on the patient as an insurance card document; the person who
        decides the request sees it."""
        found = await self._store.get_request(session.tenant_id, request_id)
        if found is None or found.contact_id != _acting(session):
            raise NotFoundError("that request is not one of yours")
        if found.kind != "insurance" or found.status != "pending":
            raise ConflictError("add a card photo to an insurance request still waiting")
        field_name = CARD_SIDES.get(side)
        if field_name is None:
            raise ValidationError("say whether this is the front or the back of the card")
        if content_type not in CARD_TYPES:
            raise ValidationError("send a JPEG or PNG photo, or a PDF")
        if not data or len(data) > MAX_CARD_BYTES:
            raise ValidationError("the photo must be under 10 MB")
        document_id = await self._records.add_card(
            session.tenant_id,
            found.contact_id,
            side=side,
            data=data,
            content_type=content_type,
        )
        saved = replace(found, values={**found.values, field_name: str(document_id)})
        await self._store.save_request(saved)
        return saved

    async def details(self, session: Session) -> DetailsView:
        return await self._records.details(session.tenant_id, _acting(session))

    async def insurance(self, session: Session) -> list[PolicyView]:
        return await self._records.insurance(session.tenant_id, _acting(session))

    async def requests(self, session: Session) -> list[ChangeRequest]:
        found, _ = await self._store.requests(
            session.tenant_id,
            contact_id=_acting(session),
            status=None,
            limit=50,
            offset=0,
        )
        return found

    async def ask(self, session: Session, kind: str, values: Mapping[str, str]) -> ChangeRequest:
        """A change for the office to approve. A "Needs you" item tells them."""
        contact_id = _acting(session)
        cleaned = clean_values(kind, values)
        pending, total = await self._store.requests(
            session.tenant_id, contact_id=contact_id, status="pending", limit=1, offset=0
        )
        if total >= MAX_PENDING:
            raise ConflictError("the office has your earlier requests to look at first")
        del pending
        request = ChangeRequest(
            id=self._new_id(),
            tenant_id=session.tenant_id,
            contact_id=contact_id,
            kind=request_kind(kind),
            values=cleaned,
            status="pending",
            created_at=self._now(),
            account_id=session.account_id,
        )
        if self._needs_you is not None:
            request = replace(request, work_item_id=await self._needs_you.raise_item(request))
        await self._store.add_request(request)
        return request

    async def withdraw(self, session: Session, request_id: UUID) -> ChangeRequest:
        found = await self._store.get_request(session.tenant_id, request_id)
        if found is None or found.contact_id != _acting(session):
            raise NotFoundError("that request is not one of yours")
        if found.status != "pending":
            raise ConflictError("only a request still waiting can be withdrawn")
        done = replace(found, status="withdrawn", decided_at=self._now())
        await self._store.save_request(done)
        if self._needs_you is not None and found.work_item_id is not None:
            await self._needs_you.settle(
                session.tenant_id, found.work_item_id, found.contact_id, "Withdrawn by the patient"
            )
        return done


class PortalStaff:
    """The portal as the organization's people work it: who may sign in, invitations, the
    links sent, the requests to decide and the settings."""

    def __init__(
        self,
        store: PortalStore,
        links: SecureLinkService,
        patients: Patients,
        records: Records,
        sender: Sender | None,
        needs_you: NeedsYou | None,
        *,
        portal_url: Callable[[UUID], str],
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        """`portal_url` gives the address of the organization's portal sign-in page."""
        self._store = store
        self._links = links
        self._patients = patients
        self._records = records
        self._sender = sender
        self._needs_you = needs_you
        self._portal_url = portal_url
        self._now = now

    async def view(self, tenant_id: UUID, contact_id: UUID) -> StaffView:
        settings = await self._store.settings(tenant_id)
        access = await self._store.access(tenant_id, contact_id)
        on_file = await self._patients.on_file(tenant_id, contact_id)
        if not on_file.found:
            raise NotFoundError("that contact is not in your records")
        requests, _ = await self._store.requests(
            tenant_id, contact_id=contact_id, status=None, limit=20, offset=0
        )
        return StaffView(
            enabled=may_sign_in(settings, access),
            by_settings=access is None,
            changed_at=access.changed_at if access else None,
            changed_by=access.changed_by if access else None,
            last_sign_in_at=await self._store.last_sign_in(tenant_id, contact_id),
            can_text=bool(on_file.text),
            can_email=bool(on_file.email),
            links=tuple(await self._links.of_contact(tenant_id, contact_id, purpose=INVITE)),
            requests=tuple(requests),
        )

    async def set_access(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, enabled: bool
    ) -> StaffView:
        on_file = await self._patients.on_file(tenant_id, contact_id)
        if not on_file.found:
            raise NotFoundError("that contact is not in your records")
        await self._store.save_access(
            Access(tenant_id, contact_id, enabled, changed_at=self._now(), changed_by=by)
        )
        return await self.view(tenant_id, contact_id)

    async def invite(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, *, channel: str, days: int | None
    ) -> IssuedLink:
        """Send the patient a link to the portal by text or email. Sending one switches the
        portal on for them. The link still asks for the date of birth and a code."""
        on_file = await self._patients.on_file(tenant_id, contact_id)
        if not on_file.found:
            raise NotFoundError("that contact is not in your records")
        if not on_file.dob:
            raise ValidationError("add the date of birth first: the portal asks for it")
        kind: AddressKind
        if channel == "text":
            kind, address = "text", on_file.text
        elif channel == "email":
            kind, address = "email", on_file.email
        else:
            raise ValidationError("send it by text or email")
        if not address:
            raise ValidationError(
                f"there is no {'mobile phone' if kind == 'text' else 'email'} on file"
            )
        if self._sender is None:
            raise ConflictError("patient messaging is not connected yet")
        issued = await self._links.issue(
            tenant_id,
            purpose=INVITE,
            contact_id=contact_id,
            record_type=INVITE_RECORD,
            record_id=contact_id,
            days=days,
            single_use=True,
            by=by,
            by_module="portal",
        )
        await self._store.save_access(
            Access(tenant_id, contact_id, True, changed_at=self._now(), changed_by=by)
        )
        url = f"{self._portal_url(tenant_id)}/invite#t={issued.token}"
        sent = await self._sender.send_invite(
            tenant_id, contact_id, kind, address, url, issued.link.id, by, clean_days(days)
        )
        if not sent:
            raise ConflictError(
                "the invitation could not be sent; see the contact's messages for why"
            )
        return issued

    async def withdraw_link(self, tenant_id: UUID, by: UUID, link_id: UUID) -> None:
        await self._links.withdraw(tenant_id, by, link_id)

    async def requests(
        self,
        tenant_id: UUID,
        *,
        status: RequestStatus | None,
        contact_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[list[ChangeRequest], int]:
        return await self._store.requests(
            tenant_id,
            contact_id=contact_id,
            status=status,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def request(self, tenant_id: UUID, request_id: UUID) -> ChangeRequest:
        found = await self._store.get_request(tenant_id, request_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that request is not in your records")
        return found

    async def current(self, tenant_id: UUID, contact_id: UUID) -> DetailsView:
        """What is on file now, to show beside the request."""
        return await self._records.details(tenant_id, contact_id)

    async def decide(
        self, tenant_id: UUID, by: UUID, request_id: UUID, *, approve: bool, reason: str
    ) -> ChangeRequest:
        """A person approves or declines. Approved details are saved through contacts;
        approved insurance is entered on the contact's coverage by the person."""
        found = await self.request(tenant_id, request_id)
        cleaned = check_decision(found, approve, reason)
        if approve and found.kind == "details":
            await self._records.apply_details(tenant_id, by, found.contact_id, found.values)
        done = replace(
            found,
            status="approved" if approve else "declined",
            decided_at=self._now(),
            decided_by=by,
            reason=cleaned,
        )
        await self._store.save_request(done)
        if self._needs_you is not None and found.work_item_id is not None:
            await self._needs_you.settle(
                tenant_id,
                found.work_item_id,
                by,
                "Approved" if approve else f"Declined: {cleaned}",
            )
        return done

    async def settings(self, tenant_id: UUID) -> PortalSettings:
        return await self._store.settings(tenant_id)

    async def document_kinds(self, tenant_id: UUID) -> list[tuple[str, str]]:
        return await self._records.document_kinds(tenant_id)

    async def save_settings(
        self, tenant_id: UUID, by: UUID, *, everyone: bool, document_kinds: Sequence[str]
    ) -> PortalSettings:
        known = [code for code, _label in await self._records.document_kinds(tenant_id)]
        saved = replace(
            await self._store.settings(tenant_id),
            everyone=everyone,
            document_kinds=clean_kinds(document_kinds, known),
            updated_at=self._now(),
            updated_by=by,
        )
        await self._store.save_settings(saved)
        return saved

    async def save_pay_settings(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        minimum_cents: int,
        fee_cents: int,
        fee_basis_points: int,
    ) -> PortalSettings:
        clean_pay_settings(minimum_cents, fee_cents, fee_basis_points)
        current = await self._store.settings(tenant_id)
        saved = replace(
            current,
            pay_minimum_cents=minimum_cents,
            pay_fee_cents=fee_cents,
            pay_fee_basis_points=fee_basis_points,
            updated_at=self._now(),
            updated_by=by,
        )
        await self._store.save_settings(saved)
        return saved


def request_kind(value: str) -> RequestKind:
    if value == "details":
        return "details"
    if value == "insurance":
        return "insurance"
    raise ValidationError("ask to change contact details or insurance")
