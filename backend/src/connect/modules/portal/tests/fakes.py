"""In-memory stand-ins for the portal's ports. All people are invented."""

from __future__ import annotations

import builtins
import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from uuid import UUID, uuid4

from connect.modules.portal.application.ports import (
    BillsView,
    DetailsView,
    DocumentView,
    FileView,
    FormView,
    Match,
    OnFile,
    OrderView,
    Organization,
    PatientName,
    PolicyView,
)
from connect.modules.portal.domain.branches import Office
from connect.modules.portal.domain.links import SecureLink
from connect.modules.portal.domain.requests import (
    Access,
    ChangeRequest,
    PortalSettings,
    RequestStatus,
)
from connect.modules.portal.domain.sign_in import (
    DAY,
    FAILURES,
    HOUR,
    LOCK_WINDOW,
    Account,
    AddressKind,
    Challenge,
    Counts,
    Outcome,
    Session,
    same_address,
)
from connect.platform.common.errors import NotFoundError


class MemoryLinks:
    def __init__(self) -> None:
        self.links: dict[UUID, SecureLink] = {}

    async def add_link(self, link: SecureLink) -> None:
        self.links[link.id] = link

    async def link_by_token(self, tenant_id: UUID, token_hash: bytes) -> SecureLink | None:
        return next(
            (
                link
                for link in self.links.values()
                if link.tenant_id == tenant_id and link.token_hash == token_hash
            ),
            None,
        )

    async def get_link(self, tenant_id: UUID, link_id: UUID) -> SecureLink | None:
        found = self.links.get(link_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_link(self, link: SecureLink) -> None:
        self.links[link.id] = link

    async def links_of(
        self, tenant_id: UUID, contact_id: UUID, *, purpose: str | None, limit: int
    ) -> builtins.list[SecureLink]:
        found = [
            link
            for link in self.links.values()
            if link.tenant_id == tenant_id
            and link.contact_id == contact_id
            and (purpose is None or link.purpose == purpose)
        ]
        return sorted(found, key=lambda link: link.created_at, reverse=True)[:limit]


@dataclass
class Event:
    tenant_id: UUID
    address: bytes | None
    caller: bytes
    outcome: Outcome
    at: datetime


class MemoryPortal:
    def __init__(self) -> None:
        self.events: list[Event] = []
        self.challenges: dict[UUID, Challenge] = {}
        self.accounts: dict[UUID, Account] = {}
        self.sessions: dict[UUID, Session] = {}
        self.portal_settings: dict[UUID, PortalSettings] = {}
        self.access_rows: dict[tuple[UUID, UUID], Access] = {}
        self.change_requests: dict[UUID, ChangeRequest] = {}

    async def fingerprint(self, tenant_id: UUID, kind: str, value: str) -> bytes:
        return hashlib.sha256(f"{tenant_id}:{kind}:{value}".encode()).digest()

    async def counts(self, tenant_id: UUID, address: bytes, caller: bytes, now: datetime) -> Counts:
        mine = [e for e in self.events if e.tenant_id == tenant_id]
        own = [e for e in mine if e.address == address]
        fails = [e for e in own if e.outcome in FAILURES]
        theirs = [e for e in mine if e.caller == caller]
        return Counts(
            sends_hour=sum(1 for e in own if e.outcome == "sent" and e.at > now - HOUR),
            failures_window=sum(1 for e in fails if e.at > now - LOCK_WINDOW),
            failures_day=sum(1 for e in fails if e.at > now - DAY),
            last_failure=max((e.at for e in fails), default=None),
            caller_sends_hour=sum(1 for e in theirs if e.outcome == "sent" and e.at > now - HOUR),
            caller_failures_hour=sum(
                1
                for e in theirs
                if e.outcome in (*FAILURES, "captcha_failed") and e.at > now - HOUR
            ),
        )

    async def add_event(
        self,
        tenant_id: UUID,
        *,
        address: bytes | None,
        caller: bytes,
        outcome: Outcome,
        at: datetime,
    ) -> None:
        self.events.append(Event(tenant_id, address, caller, outcome, at))

    async def add_challenge(self, challenge: Challenge) -> None:
        self.challenges[challenge.id] = challenge

    async def get_challenge(self, tenant_id: UUID, challenge_id: UUID) -> Challenge | None:
        found = self.challenges.get(challenge_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_challenge(self, challenge: Challenge) -> None:
        self.challenges[challenge.id] = challenge

    async def account(self, tenant_id: UUID, kind: AddressKind, address: bytes) -> Account | None:
        return next(
            (
                a
                for a in self.accounts.values()
                if a.tenant_id == tenant_id
                and a.address_kind == kind
                and a.address_lookup == address
            ),
            None,
        )

    async def get_account(self, tenant_id: UUID, account_id: UUID) -> Account | None:
        return self.accounts.get(account_id)

    async def save_account(self, account: Account) -> None:
        self.accounts[account.id] = account

    async def add_session(self, session: Session) -> None:
        self.sessions[session.id] = session

    async def session_by_token(self, tenant_id: UUID, token_hash: bytes) -> Session | None:
        return next(
            (
                s
                for s in self.sessions.values()
                if s.tenant_id == tenant_id and s.token_hash == token_hash
            ),
            None,
        )

    async def save_session(self, session: Session) -> None:
        self.sessions[session.id] = session

    async def last_sign_in(self, tenant_id: UUID, contact_id: UUID) -> datetime | None:
        return max(
            (s.created_at for s in self.sessions.values() if contact_id in s.contact_ids),
            default=None,
        )

    async def settings(self, tenant_id: UUID) -> PortalSettings:
        return self.portal_settings.get(tenant_id, PortalSettings(tenant_id))

    async def save_settings(self, settings: PortalSettings) -> None:
        self.portal_settings[settings.tenant_id] = settings

    async def access(self, tenant_id: UUID, contact_id: UUID) -> Access | None:
        return self.access_rows.get((tenant_id, contact_id))

    async def accesses(self, tenant_id: UUID, contact_ids: Sequence[UUID]) -> dict[UUID, Access]:
        return {
            cid: self.access_rows[(tenant_id, cid)]
            for cid in contact_ids
            if (tenant_id, cid) in self.access_rows
        }

    async def save_access(self, access: Access) -> None:
        self.access_rows[(access.tenant_id, access.contact_id)] = access

    async def add_request(self, request: ChangeRequest) -> None:
        self.change_requests[request.id] = request

    async def get_request(self, tenant_id: UUID, request_id: UUID) -> ChangeRequest | None:
        found = self.change_requests.get(request_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_request(self, request: ChangeRequest) -> None:
        self.change_requests[request.id] = request

    async def requests(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID | None,
        status: RequestStatus | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[ChangeRequest], int]:
        found = [
            r
            for r in self.change_requests.values()
            if r.tenant_id == tenant_id
            and (contact_id is None or r.contact_id == contact_id)
            and (status is None or r.status == status)
        ]
        found.sort(key=lambda r: r.created_at, reverse=True)
        return found[offset : offset + limit], len(found)


@dataclass
class Person:
    id: UUID
    first_name: str
    last_name: str
    dob: str
    mobile: str = ""
    email: str = ""
    cares_for: tuple[UUID, ...] = ()
    """For a caregiver: the patients whose responsible party or guardian they are."""


class KnownPatients:
    """Patients and caregivers on file, matched as the host does."""

    def __init__(self, people: Sequence[Person]) -> None:
        self.people = {p.id: p for p in people}

    def _has(self, person: Person, kind: AddressKind, address: str) -> bool:
        value = person.mobile if kind == "text" else person.email
        return same_address(kind, address, value)

    async def match(self, tenant_id: UUID, dob: str, kind: AddressKind, address: str) -> Match:
        patients: list[UUID] = []
        send_to: UUID | None = None
        for person in self.people.values():
            if person.dob != dob or person.cares_for:
                continue
            if self._has(person, kind, address):
                patients.append(person.id)
                send_to = send_to or person.id
            for carer in self.people.values():
                if person.id in carer.cares_for and self._has(carer, kind, address):
                    send_to = send_to or carer.id
                    patients.extend(c for c in carer.cares_for if c not in patients)
        return Match(tuple(patients), send_to if patients else None)

    async def on_file(self, tenant_id: UUID, contact_id: UUID) -> OnFile:
        found = self.people.get(contact_id)
        if found is None:
            return OnFile(found=False)
        return OnFile(found=True, dob=found.dob, text=found.mobile, email=found.email)

    async def names(self, tenant_id: UUID, contact_ids: Sequence[UUID]) -> dict[UUID, PatientName]:
        return {
            cid: PatientName(cid, self.people[cid].first_name, self.people[cid].last_name[:1])
            for cid in contact_ids
            if cid in self.people
        }


@dataclass
class SentCodes:
    codes: list[tuple[UUID, str, str]] = field(default_factory=list[tuple[UUID, str, str]])
    invites: list[tuple[UUID, str, str]] = field(default_factory=list[tuple[UUID, str, str]])
    working: bool = True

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
        if self.working:
            self.codes.append((contact_id, address, code))
        return self.working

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
        self.invites.append((contact_id, address, url))
        return self.working

    def last_code(self) -> str:
        return self.codes[-1][2]


class PlainRecords:
    """One patient's records, invented."""

    def __init__(self) -> None:
        self.orders_of: dict[UUID, list[OrderView]] = {}
        self.documents_of: dict[UUID, list[DocumentView]] = {}
        self.forms_of: dict[UUID, list[FormView]] = {}
        self.signed: list[tuple[UUID, UUID, str]] = []
        self.applied: list[tuple[UUID, dict[str, str]]] = []
        self.balance = 0
        self.kinds = [("DT", "Delivery ticket"), ("INV", "Invoice")]
        self.paid: list[tuple[int, int]] = []
        self.cards: list[tuple[UUID, str, UUID]] = []
        self.office_list: list[Office] = []
        self.located: dict[str, tuple[float, float]] = {}

    async def organization(self, tenant_id: UUID) -> Organization:
        return Organization("Sample Medical Supply", "5550100100")

    async def document_kinds(self, tenant_id: UUID) -> builtins.list[tuple[str, str]]:
        return list(self.kinds)

    async def orders(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[OrderView]:
        return self.orders_of.get(contact_id, [])

    async def documents(
        self, tenant_id: UUID, contact_id: UUID, kinds: Sequence[str]
    ) -> builtins.list[DocumentView]:
        return [d for d in self.documents_of.get(contact_id, []) if d.kind in kinds]

    async def open_document(
        self, tenant_id: UUID, contact_id: UUID, document_id: UUID, kinds: Sequence[str]
    ) -> FileView | None:
        for d in await self.documents(tenant_id, contact_id, kinds):
            if d.id == document_id:
                return FileView(d.title, d.content_type, b"%PDF-1.4 sample")
        return None

    async def forms(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[FormView]:
        return self.forms_of.get(contact_id, [])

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
        self.signed.append((contact_id, form_id, name))
        self.forms_of[contact_id] = [
            f for f in self.forms_of.get(contact_id, []) if f.id != form_id
        ]

    async def bills(self, tenant_id: UUID, contact_id: UUID) -> BillsView:
        return BillsView(balance_cents=self.balance, currency="USD", can_pay=True)

    async def pay(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        return_url: str,
        *,
        amount_cents: int,
        fee_cents: int,
    ) -> str:
        self.paid.append((amount_cents, fee_cents))
        return "https://pay.example.test/session/1"

    async def add_card(
        self, tenant_id: UUID, contact_id: UUID, *, side: str, data: bytes, content_type: str
    ) -> UUID:
        made = uuid4()
        self.cards.append((contact_id, side, made))
        return made

    async def offices(
        self, tenant_id: UUID, zip_code: str
    ) -> tuple[builtins.list[Office], tuple[float, float] | None]:
        return list(self.office_list), self.located.get(zip_code)

    async def details(self, tenant_id: UUID, contact_id: UUID) -> DetailsView:
        return DetailsView(first_name="Riley", last_name="Fixture", mobile="5550100111")

    async def insurance(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[PolicyView]:
        return [PolicyView("Sample Health Plan", "primary", "4321", True)]

    async def apply_details(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, values: Mapping[str, str]
    ) -> None:
        if contact_id not in (self.orders_of.keys() | {contact_id}):
            raise NotFoundError("no")
        self.applied.append((contact_id, dict(values)))


@dataclass
class RaisedItems:
    raised: list[ChangeRequest] = field(default_factory=list[ChangeRequest])
    settled: list[tuple[UUID, str]] = field(default_factory=list[tuple[UUID, str]])

    async def raise_item(self, request: ChangeRequest) -> UUID:
        self.raised.append(request)
        return uuid4()

    async def settle(self, tenant_id: UUID, item_id: UUID, by: UUID, resolution: str) -> None:
        self.settled.append((item_id, resolution))


def with_status(request: ChangeRequest, status: RequestStatus) -> ChangeRequest:
    return replace(request, status=status)
