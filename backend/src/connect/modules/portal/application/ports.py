"""What the portal needs from storage and from the modules around it. The host wires each
port to `contacts`, `orders`, `documents`, `billing`, `coverage`, `messaging`, `workqueue`
and `tenants`; the portal imports none of them."""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Protocol
from uuid import UUID

from connect.modules.portal.domain.branches import Office
from connect.modules.portal.domain.links import SecureLink
from connect.modules.portal.domain.requests import (
    Access,
    ChangeRequest,
    PortalSettings,
    RequestStatus,
)
from connect.modules.portal.domain.sign_in import (
    Account,
    AddressKind,
    Challenge,
    Counts,
    Outcome,
    Session,
)

# ---- storage ---------------------------------------------------------------------------


class LinkStore(Protocol):
    async def add_link(self, link: SecureLink) -> None: ...

    async def link_by_token(self, tenant_id: UUID, token_hash: bytes) -> SecureLink | None: ...

    async def get_link(self, tenant_id: UUID, link_id: UUID) -> SecureLink | None: ...

    async def save_link(self, link: SecureLink) -> None: ...

    async def links_of(
        self, tenant_id: UUID, contact_id: UUID, *, purpose: str | None, limit: int
    ) -> builtins.list[SecureLink]: ...


class PortalStore(Protocol):
    async def fingerprint(self, tenant_id: UUID, kind: str, value: str) -> bytes:
        """A keyed fingerprint of a phone, an email or a caller address: the same value
        gives the same fingerprint for this organization, and it cannot be reversed."""
        ...

    async def counts(
        self, tenant_id: UUID, address: bytes, caller: bytes, now: datetime
    ) -> Counts: ...

    async def add_event(
        self,
        tenant_id: UUID,
        *,
        address: bytes | None,
        caller: bytes,
        outcome: Outcome,
        at: datetime,
    ) -> None: ...

    async def add_challenge(self, challenge: Challenge) -> None: ...

    async def get_challenge(self, tenant_id: UUID, challenge_id: UUID) -> Challenge | None:
        """Locked for the rest of the transaction."""
        ...

    async def save_challenge(self, challenge: Challenge) -> None: ...

    async def account(
        self, tenant_id: UUID, kind: AddressKind, address: bytes
    ) -> Account | None: ...

    async def get_account(self, tenant_id: UUID, account_id: UUID) -> Account | None: ...

    async def save_account(self, account: Account) -> None: ...

    async def add_session(self, session: Session) -> None: ...

    async def session_by_token(self, tenant_id: UUID, token_hash: bytes) -> Session | None: ...

    async def save_session(self, session: Session) -> None: ...

    async def settings(self, tenant_id: UUID) -> PortalSettings: ...

    async def save_settings(self, settings: PortalSettings) -> None: ...

    async def access(self, tenant_id: UUID, contact_id: UUID) -> Access | None: ...

    async def accesses(
        self, tenant_id: UUID, contact_ids: Sequence[UUID]
    ) -> dict[UUID, Access]: ...

    async def save_access(self, access: Access) -> None: ...

    async def last_sign_in(self, tenant_id: UUID, contact_id: UUID) -> datetime | None:
        """When a session that may act for this patient last began."""
        ...

    async def add_request(self, request: ChangeRequest) -> None: ...

    async def get_request(self, tenant_id: UUID, request_id: UUID) -> ChangeRequest | None:
        """Locked for the rest of the transaction."""
        ...

    async def save_request(self, request: ChangeRequest) -> None: ...

    async def requests(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID | None,
        status: RequestStatus | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[ChangeRequest], int]: ...


# ---- the modules around ----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Match:
    """Who a phone or email with a date of birth may act for."""

    contact_ids: tuple[UUID, ...] = ()
    """The patients: the one with the date of birth whose phone or email it is, and every
    patient linked to a responsible party or guardian whose phone or email it is."""
    send_to: UUID | None = None
    """The contact whose phone or email it is: the message is recorded against them."""


@dataclass(frozen=True, slots=True)
class OnFile:
    """Where a patient can be reached, for an invitation."""

    found: bool
    dob: str = ""
    text: str = ""
    email: str = ""


@dataclass(frozen=True, slots=True)
class PatientName:
    contact_id: UUID
    first_name: str
    last_initial: str


class Patients(Protocol):
    async def match(self, tenant_id: UUID, dob: str, kind: AddressKind, address: str) -> Match: ...

    async def on_file(self, tenant_id: UUID, contact_id: UUID) -> OnFile: ...

    async def names(
        self, tenant_id: UUID, contact_ids: Sequence[UUID]
    ) -> dict[UUID, PatientName]: ...


class Sender(Protocol):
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
        """Send the one-time code. False when it could not go."""
        ...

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
    ) -> bool: ...


@dataclass(frozen=True, slots=True)
class Organization:
    name: str
    phone: str = ""
    # The organization's branding (final parity); empty keeps the product's own look.
    accent_color: str = ""
    accent_ink: str = ""
    welcome: str = ""


@dataclass(frozen=True, slots=True)
class OrderLine:
    code: str
    quantity: int
    name: str = ""
    """What the product is called, when known."""


@dataclass(frozen=True, slots=True)
class OrderView:
    id: UUID
    number: str
    status: str
    status_label: str
    created_on: date
    items: tuple[OrderLine, ...] = ()
    delivery: str = ""
    """How it comes: courier, shipment, pickup."""
    delivery_status: str = ""
    """planned or delivered; empty when not planned yet."""
    delivery_on: datetime | None = None
    tracking: str = ""


@dataclass(frozen=True, slots=True)
class DocumentView:
    id: UUID
    title: str
    kind: str
    received_at: datetime
    content_type: str
    order_number: str = ""


@dataclass(frozen=True, slots=True)
class FileView:
    title: str
    content_type: str
    data: bytes


@dataclass(frozen=True, slots=True)
class FormView:
    """A printed form waiting for the patient's signature."""

    id: UUID
    order_id: UUID
    order_number: str
    title: str
    document_id: UUID
    printed_at: datetime


@dataclass(frozen=True, slots=True)
class InvoiceView:
    id: UUID
    number: str
    issued_on: date
    due_on: date | None
    amount_cents: int
    open_cents: int
    status: str


@dataclass(frozen=True, slots=True)
class PayLinkView:
    id: UUID
    amount_cents: int
    description: str
    url: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class BillsView:
    balance_cents: int
    currency: str
    invoices: tuple[InvoiceView, ...] = ()
    pay_links: tuple[PayLinkView, ...] = ()
    """Payment links waiting to be paid."""
    can_pay: bool = False
    """Paying online is switched on for the organization."""
    pay_minimum_cents: int = 0
    pay_fee_cents: int = 0
    pay_fee_basis_points: int = 0


@dataclass(frozen=True, slots=True)
class DetailsView:
    first_name: str
    last_name: str
    mobile: str = ""
    phone: str = ""
    email: str = ""
    address: str = ""
    address2: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""


@dataclass(frozen=True, slots=True)
class PolicyView:
    payer_name: str
    rank: str
    member_id_end: str
    """The last four characters of the member ID only."""
    active: bool
    starts_on: date | None = None
    ends_on: date | None = None


@dataclass(frozen=True, slots=True)
class HomeCounts:
    """What the patient's home page counts."""

    open_orders: int = 0
    documents: int = 0
    to_sign: int = 0
    open_requests: int = 0
    balance_cents: int = 0


class Records(Protocol):
    """The patient's own records, each asked of its owner module."""

    async def organization(self, tenant_id: UUID) -> Organization: ...

    async def document_kinds(self, tenant_id: UUID) -> builtins.list[tuple[str, str]]:
        """The organization's document types: code and label."""
        ...

    async def orders(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[OrderView]: ...

    async def documents(
        self, tenant_id: UUID, contact_id: UUID, kinds: Sequence[str]
    ) -> builtins.list[DocumentView]:
        """Documents of the patient and of their orders, of these kinds, and every signed
        form."""
        ...

    async def open_document(
        self, tenant_id: UUID, contact_id: UUID, document_id: UUID, kinds: Sequence[str]
    ) -> FileView | None:
        """The bytes, when the document is one `documents` (or a form waiting) shows."""
        ...

    async def forms(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[FormView]: ...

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
    ) -> None: ...

    async def bills(self, tenant_id: UUID, contact_id: UUID) -> BillsView: ...

    async def pay(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        return_url: str,
        *,
        amount_cents: int,
        fee_cents: int,
    ) -> str:
        """A payment link for this amount and fee: the waiting one for the same amount
        and fee, or a new one from billing."""
        ...

    async def add_card(
        self, tenant_id: UUID, contact_id: UUID, *, side: str, data: bytes, content_type: str
    ) -> UUID:
        """File a photo of the insurance card on the patient; its document id."""
        ...

    async def offices(
        self, tenant_id: UUID, zip_code: str
    ) -> tuple[builtins.list[Office], tuple[float, float] | None]:
        """The organization's active offices, each located when it can be, and where the
        ZIP code is (None when it cannot be located)."""
        ...

    async def details(self, tenant_id: UUID, contact_id: UUID) -> DetailsView: ...

    async def insurance(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[PolicyView]: ...

    async def apply_details(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, values: Mapping[str, str]
    ) -> None:
        """Save approved details through `contacts`' own service."""
        ...


class NeedsYou(Protocol):
    async def raise_item(self, request: ChangeRequest) -> UUID: ...

    async def settle(self, tenant_id: UUID, item_id: UUID, by: UUID, resolution: str) -> None: ...


@dataclass(frozen=True, slots=True)
class Started:
    challenge_id: UUID
    sent_to: str
    """Where the code went, masked."""
    resend_after_seconds: int
    message: str
    local_code: str = ""
    """On a developer's machine only, where nothing is really sent: the code."""


@dataclass(frozen=True, slots=True)
class SignedIn:
    token: str
    session: Session


@dataclass(frozen=True, slots=True)
class IssuedLink:
    link: SecureLink
    token: str


@dataclass(frozen=True, slots=True)
class StaffView:
    """The portal on one contact's page."""

    enabled: bool
    by_settings: bool
    """No choice was made for this patient: the organization's setting decides."""
    changed_at: datetime | None = None
    changed_by: UUID | None = None
    last_sign_in_at: datetime | None = None
    can_text: bool = False
    can_email: bool = False
    links: tuple[SecureLink, ...] = field(default_factory=tuple[SecureLink, ...])
    requests: tuple[ChangeRequest, ...] = field(default_factory=tuple[ChangeRequest, ...])
