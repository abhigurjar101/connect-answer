"""What the professionals' portal needs from storage and from the modules around it. The
host wires each port to `directory`, `orders`, `documents`, `compliance`, `contacts`,
`messaging`, `workqueue`, `tenants` and the platform's index of organizations; the portal
imports none of them."""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Protocol
from uuid import UUID

from connect.modules.portal.application.ports import DocumentView, FileView
from connect.modules.portal.domain.pros import (
    Activity,
    Member,
    ProChallenge,
    ProfileRequest,
    ProKind,
    ProRequestStatus,
    ProSession,
    ProSettings,
    Share,
    SignRequest,
    SignStatus,
)
from connect.modules.portal.domain.sign_in import Counts, Outcome

# ---- storage ---------------------------------------------------------------------------


class ProStore(Protocol):
    async def fingerprint(self, tenant_id: UUID, kind: str, value: str) -> bytes: ...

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

    async def add_member(self, member: Member) -> None: ...

    async def save_member(self, member: Member) -> None: ...

    async def get_member(self, tenant_id: UUID, member_id: UUID) -> Member | None: ...

    async def members_by_address(
        self, tenant_id: UUID, kind: str, lookup: bytes
    ) -> builtins.list[Member]: ...

    async def members(
        self,
        tenant_id: UUID,
        *,
        kind: ProKind | None,
        directory_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Member], int]: ...

    async def add_challenge(self, challenge: ProChallenge) -> None: ...

    async def get_challenge(self, tenant_id: UUID, challenge_id: UUID) -> ProChallenge | None:
        """Locked for the rest of the transaction."""
        ...

    async def save_challenge(self, challenge: ProChallenge) -> None: ...

    async def add_session(self, session: ProSession) -> None: ...

    async def session_by_token(self, tenant_id: UUID, token_hash: bytes) -> ProSession | None: ...

    async def save_session(self, session: ProSession) -> None: ...

    async def add_sign_request(self, request: SignRequest) -> None: ...

    async def save_sign_request(self, request: SignRequest) -> None: ...

    async def get_sign_request(self, tenant_id: UUID, request_id: UUID) -> SignRequest | None:
        """Locked for the rest of the transaction."""
        ...

    async def sign_requests(
        self,
        tenant_id: UUID,
        *,
        doctor_id: UUID | None = None,
        order_id: UUID | None = None,
        statuses: Sequence[SignStatus] = (),
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[builtins.list[SignRequest], int]: ...

    async def add_share(self, share: Share) -> None: ...

    async def save_share(self, share: Share) -> None: ...

    async def get_share(self, tenant_id: UUID, share_id: UUID) -> Share | None: ...

    async def shares(
        self,
        tenant_id: UUID,
        *,
        place_id: UUID | None = None,
        order_id: UUID | None = None,
        live_only: bool = True,
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[builtins.list[Share], int]: ...

    async def add_profile_request(self, request: ProfileRequest) -> None: ...

    async def save_profile_request(self, request: ProfileRequest) -> None: ...

    async def get_profile_request(
        self, tenant_id: UUID, request_id: UUID
    ) -> ProfileRequest | None: ...

    async def profile_requests(
        self,
        tenant_id: UUID,
        *,
        member_id: UUID | None,
        status: ProRequestStatus | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[ProfileRequest], int]: ...

    async def pro_settings(self, tenant_id: UUID) -> ProSettings: ...

    async def save_pro_settings(self, settings: ProSettings) -> None: ...

    async def add_activity(self, activity: Activity) -> None: ...

    async def activity(
        self, tenant_id: UUID, member_id: UUID, limit: int
    ) -> builtins.list[Activity]: ...


# ---- the modules around ----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DoctorView:
    id: UUID
    first_name: str
    last_name: str
    credential: str = ""
    npi: str = ""
    specialty: str = ""
    phone: str = ""
    fax: str = ""
    email: str = ""
    line1: str = ""
    line2: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""
    practice_name: str = ""
    active: bool = True

    @property
    def name(self) -> str:
        return " ".join(p for p in (self.first_name, self.last_name, self.credential) if p)


@dataclass(frozen=True, slots=True)
class PlaceView:
    id: UUID
    name: str
    kind: str = ""
    active: bool = True


@dataclass(frozen=True, slots=True)
class ProItem:
    code: str
    name: str
    """The product's name: the client's own item, else the code's description."""
    quantity: int


@dataclass(frozen=True, slots=True)
class ProOrder:
    id: UUID
    number: str
    status: str
    status_label: str
    created_on: date
    contact_id: UUID
    patient_name: str
    patient_dob: str
    order_type: str = ""
    prescriber_npi: str = ""
    items: tuple[ProItem, ...] = ()


@dataclass(frozen=True, slots=True)
class ProPaper:
    """A paper of an order, as the doctor and the office see it."""

    id: UUID
    order_id: UUID
    order_number: str
    kind: str
    kind_label: str
    state: str
    state_label: str
    contact_id: UUID
    patient_name: str
    patient_dob: str
    requested_from: UUID | None = None
    signed_on: date | None = None
    valid_until: date | None = None
    document_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class ProPatient:
    contact_id: UUID
    name: str
    dob: str
    phone: str = ""
    city: str = ""
    state: str = ""


@dataclass(frozen=True, slots=True)
class ComplianceView:
    device_id: UUID
    contact_id: UUID
    order_id: UUID
    item_code: str
    item_name: str
    setup_on: date
    status: str
    status_label: str
    days_met: int = 0
    days_required: int = 0
    window_end: date | None = None


@dataclass(frozen=True, slots=True)
class Signed:
    """What signing a paper made."""

    document_id: UUID


class ProRecords(Protocol):
    """The records a professional may see, each asked of its owner module."""

    async def doctor(self, tenant_id: UUID, person_id: UUID) -> DoctorView | None: ...

    async def place(self, tenant_id: UUID, place_id: UUID) -> PlaceView | None: ...

    async def organization_name(self, tenant_id: UUID) -> tuple[str, str]:
        """The organization's name and phone."""
        ...

    async def paper(self, tenant_id: UUID, order_id: UUID, paper_id: UUID) -> ProPaper | None: ...

    async def papers(self, tenant_id: UUID, order_id: UUID) -> builtins.list[ProPaper]: ...

    async def ask_paper(
        self, tenant_id: UUID, by: UUID, order_id: UUID, paper_id: UUID, doctor_id: UUID
    ) -> None:
        """Record on the paper that it was asked of the doctor through the portal."""
        ...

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
        """File the signed copy (the draft with a signature page) on the order and mark the
        paper received and signed through `orders`' own service."""
        ...

    async def order(self, tenant_id: UUID, order_id: UUID) -> ProOrder | None: ...

    async def orders_by_npi(self, tenant_id: UUID, npi: str) -> builtins.list[ProOrder]: ...

    async def order_number(self, tenant_id: UUID, number: str) -> ProOrder | None: ...

    async def documents(
        self, tenant_id: UUID, order_ids: Sequence[UUID], kinds: Sequence[str]
    ) -> builtins.list[DocumentView]: ...

    async def order_documents_all(
        self, tenant_id: UUID, order_id: UUID
    ) -> builtins.list[DocumentView]:
        """Every active document of the order, for the office to choose a draft from."""
        ...

    async def open_document(self, tenant_id: UUID, document_id: UUID) -> FileView | None: ...

    async def patient(self, tenant_id: UUID, contact_id: UUID) -> ProPatient | None: ...

    async def compliance(
        self, tenant_id: UUID, order_ids: Sequence[UUID]
    ) -> builtins.list[ComplianceView]: ...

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
    ) -> UUID: ...

    async def apply_profile(
        self, tenant_id: UUID, by: UUID, doctor_id: UUID, values: Mapping[str, str]
    ) -> None:
        """Save approved changes through `directory`'s own service."""
        ...

    async def document_kinds(self, tenant_id: UUID) -> builtins.list[tuple[str, str]]: ...


class ProSender(Protocol):
    async def send_code(
        self,
        tenant_id: UUID,
        member_id: UUID,
        kind: str,
        address: str,
        code: str,
        challenge_id: UUID,
        attempt: int,
    ) -> bool: ...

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
    ) -> bool: ...


@dataclass(frozen=True, slots=True)
class Raised:
    kind: str
    record_type: str
    record_id: UUID
    summary: str
    details: Mapping[str, str] = field(default_factory=dict[str, str])


class ShareRecipients(Protocol):
    """The organization's recipient check before patient data leaves, kept by `messaging`
    (off for every organization until an administrator switches it on)."""

    async def waits(self, tenant_id: UUID, *, place_id: UUID, order_id: UUID) -> str:
        """Why sharing this order with this place waits for a person (a "Needs you" item is
        raised), or "" when it goes."""
        ...


class ProNeedsYou(Protocol):
    async def raise_item(self, tenant_id: UUID, raised: Raised) -> UUID: ...

    async def settle(self, tenant_id: UUID, item_id: UUID, by: UUID, resolution: str) -> None: ...


@dataclass(frozen=True, slots=True)
class OtherOrganization:
    tenant_id: UUID
    name: str


class OrganizationIndex(Protocol):
    """The platform's index of the organizations a doctor works with: keys and tenant ids
    only, in the shared control plane. Off unless the platform switches it on."""

    @property
    def enabled(self) -> bool: ...

    async def note(self, tenant_id: UUID, key: str) -> None: ...

    async def find(self, key: str) -> builtins.list[OtherOrganization]: ...


# ---- answers ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ProStarted:
    challenge_id: UUID
    sent_to: str
    resend_after_seconds: int
    message: str
    local_code: str = ""


@dataclass(frozen=True, slots=True)
class ProSignedIn:
    token: str
    session: ProSession
    member: Member


@dataclass(frozen=True, slots=True)
class ProHome:
    to_sign: int = 0
    signed_recently: int = 0
    open_orders: int = 0
    patients: int = 0
    shared_orders: int = 0
    documents: int = 0


@dataclass(frozen=True, slots=True)
class SignItem:
    request: SignRequest
    paper: ProPaper | None


@dataclass(frozen=True, slots=True)
class MemberView:
    member: Member
    directory_name: str
    can_text: bool
    can_email: bool
