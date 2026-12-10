"""What the eligibility checks need from storage, from the shared payer catalogue and from
the modules around coverage. The host wires each one; coverage imports no other module."""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, Protocol
from uuid import UUID

from connect.integrations.ports import SourcePayer
from connect.modules.coverage.domain.checks import (
    Check,
    CheckMove,
    CheckState,
    Decision,
    EligibilitySettings,
    Reason,
    Requirements,
)
from connect.modules.coverage.domain.verdict import EstimateAnswer, EstimateAsk, OrderLine

CheckSort = Literal[
    "requested_at",
    "-requested_at",
    "service_date",
    "-service_date",
    "state",
    "-state",
    "payer_id",
    "-payer_id",
    "confidence",
    "-confidence",
]
UsageKind = Literal["check_started", "provider_call"]
BatchSort = Literal["created_at", "-created_at", "name", "-name", "total", "-total"]


@dataclass(frozen=True, slots=True)
class Batch:
    id: UUID
    tenant_id: UUID
    name: str
    created_at: datetime
    created_by: UUID | None
    total: int
    reason: Reason = "batch"


@dataclass(frozen=True, slots=True)
class UsageRow:
    day: date
    payer_id: str
    kind: UsageKind
    outcome: str
    count: int


@dataclass(frozen=True, slots=True)
class CataloguePayer:
    payer_id: str
    name: str
    eligibility: bool | None
    refreshed_at: datetime
    rules_at: datetime | None = None


class CheckStore(Protocol):
    """A client's eligibility checks, their moves, batches, settings and usage. Every call
    names the tenant."""

    async def add(self, check: Check, move: CheckMove) -> None: ...

    async def save(self, check: Check, move: CheckMove | None = None) -> None: ...

    async def get(self, tenant_id: UUID, check_id: UUID) -> Check | None: ...

    async def lock(self, tenant_id: UUID, check_id: UUID) -> Check | None:
        """The check read fresh and held until the transaction ends; None when another
        pass holds it."""
        ...

    async def fresh(self, tenant_id: UUID, material: str, since: datetime) -> Check | None:
        """The newest check of the same request (by fingerprint) asked since then that is
        open or complete."""
        ...

    async def previous(
        self, tenant_id: UUID, member_material: str, before: datetime, not_id: UUID
    ) -> Check | None:
        """The newest complete check of the same member at the same payer before then."""
        ...

    async def due(self, tenant_id: UUID, now: datetime, limit: int) -> builtins.list[UUID]:
        """Checks the runner moves on (queued, in progress, payer error) whose time came."""
        ...

    async def soonest(self, tenant_id: UUID) -> datetime | None:
        """When the next check in progress is due."""
        ...

    async def page(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        member_key: str = "",
        states: Sequence[CheckState] = (),
        payer_id: str = "",
        contact_id: UUID | None = None,
        policy_id: UUID | None = None,
        batch_id: UUID | None = None,
        order_id: UUID | None = None,
        decisions: Sequence[Decision] = (),
        since: datetime | None = None,
        until: datetime | None = None,
        service_from: date | None = None,
        service_to: date | None = None,
        sort: CheckSort = "-requested_at",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Check], int]: ...

    async def latest_complete(
        self, tenant_id: UUID, *, order_id: UUID | None = None, policy_id: UUID | None = None
    ) -> Check | None:
        """The newest complete check of an order or a policy."""
        ...

    async def moves(self, tenant_id: UUID, check_id: UUID) -> builtins.list[CheckMove]: ...

    async def known_on(self, tenant_id: UUID, policy_id: UUID, until: datetime) -> Check | None:
        """The newest complete check of the policy finished by then."""
        ...

    async def latest_usable(
        self, tenant_id: UUID, policy_id: UUID, since: datetime
    ) -> Check | None: ...

    async def has_reason(
        self,
        tenant_id: UUID,
        policy_id: UUID,
        reasons: Sequence[Reason],
        *,
        since: datetime | None = None,
        service_date: date | None = None,
    ) -> bool: ...

    async def policies_changed(self, tenant_id: UUID, since: datetime) -> builtins.list[UUID]:
        """Active policies changed since then and not checked after their change."""
        ...

    async def add_batch(self, batch: Batch) -> None: ...

    async def get_batch(self, tenant_id: UUID, batch_id: UUID) -> Batch | None: ...

    async def batch_counts(self, tenant_id: UUID, batch_id: UUID) -> dict[str, int]: ...

    async def batches(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        since: datetime | None = None,
        until: datetime | None = None,
        sort: BatchSort = "-created_at",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Batch], int]:
        """The organization's batches: `q` matches the name or the reason."""
        ...

    async def settings(self, tenant_id: UUID) -> EligibilitySettings | None: ...

    async def save_settings(self, settings: EligibilitySettings) -> None: ...

    async def count(
        self, tenant_id: UUID, day: date, payer_id: str, kind: UsageKind, outcome: str, n: int
    ) -> None: ...

    async def calls_on(self, tenant_id: UUID, day: date) -> int: ...

    async def usage(self, tenant_id: UUID, since: date, until: date) -> builtins.list[UsageRow]: ...


class PayerCatalogue(Protocol):
    """The provider's payers and each payer's rules, shared by every organization (platform
    database), refreshed by a scheduled job."""

    async def page(
        self, source: str, *, q: str = "", limit: int = 50, offset: int = 0
    ) -> tuple[builtins.list[CataloguePayer], int]: ...

    async def payer(self, source: str, payer_id: str) -> CataloguePayer | None: ...

    async def count(self, source: str) -> int: ...

    async def listed_at(self, source: str) -> datetime | None:
        """When the payer list was last saved."""
        ...

    async def rules(self, source: str, payer_id: str) -> Requirements | None: ...

    async def want(self, source: str, payer_id: str, at: datetime) -> None:
        """A check needed this payer's rules: the job fetches them."""
        ...

    async def save_listing(
        self, source: str, payers: Sequence[SourcePayer], at: datetime
    ) -> None: ...

    async def save_rules(
        self, source: str, payer_id: str, rules: Requirements | None, at: datetime
    ) -> None: ...

    async def rules_due(
        self, source: str, older_than: datetime, limit: int
    ) -> builtins.list[str]: ...


class NeedsYou(Protocol):
    """ "Needs you" items on a check, in the work queue. The host wires `workqueue`."""

    async def raise_item(
        self,
        tenant_id: UUID,
        check_id: UUID,
        *,
        kind: str,
        summary: str,
        details: Mapping[str, object],
        severity: str = "normal",
    ) -> UUID: ...

    async def settle(
        self, tenant_id: UUID, item_id: UUID, *, resolved: bool, words: str
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class LineShare:
    code: str
    allowed_cents: int
    deductible_cents: int
    coinsurance_cents: int
    copay_cents: int
    patient_cents: int
    payer_cents: int


@dataclass(frozen=True, slots=True)
class ShareSummary:
    estimate_id: UUID
    patient_cents: int
    payer_cents: int
    rule_version: int | None
    lines: tuple[LineShare, ...] = ()


class ShareEstimates(Protocol):
    """The patient's share of an order, by billing's share estimate. Raises
    `ValidationError` or `NotFoundError` when it cannot be estimated (no price)."""

    async def estimate(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID,
        order_id: UUID,
        result_id: UUID,
        policy_id: UUID | None,
    ) -> ShareSummary: ...

    async def get(self, tenant_id: UUID, estimate_id: UUID) -> ShareSummary | None: ...


@dataclass(frozen=True, slots=True)
class PersonIdentity:
    first_name: str
    last_name: str
    birth_date: str
    gender: str = ""


class PersonDetails(Protocol):
    """A contact's name, birth date and gender, asked of `contacts`, and whom an order is
    for, asked of `orders`."""

    async def identity(self, tenant_id: UUID, contact_id: UUID) -> PersonIdentity | None: ...

    async def order_contact(self, tenant_id: UUID, order_id: UUID) -> UUID | None:
        """The contact the order is for; None when it is not one of the organization's."""
        ...


@dataclass(frozen=True, slots=True)
class Provider:
    npi: str
    name: str = ""
    tax_id: str = ""
    """Sent only when a payer's rules ask for it. Never logged or kept on the check."""


class ProviderIdentity(Protocol):
    """The branch's billing identity (NPI and name), asked of `tenants`: the branch named,
    else the organization's default branch for billing."""

    async def billing(self, tenant_id: UUID, branch_id: UUID | None) -> Provider | None: ...


VisitKind = Literal["delivery", "appointment"]


@dataclass(frozen=True, slots=True)
class Visit:
    contact_id: UUID
    day: date
    kind: VisitKind
    order_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class Ongoing:
    contact_id: UUID
    order_id: UUID | None = None


class UpcomingWork(Protocol):
    """What re-checks follow: deliveries and appointments by day, active rentals and
    resupply enrolments. The host wires `scheduling`, `orders`, `billing` and `resupply`."""

    async def visits(self, tenant_id: UUID, start: date, end: date) -> builtins.list[Visit]: ...

    async def rentals(self, tenant_id: UUID) -> builtins.list[Ongoing]: ...

    async def enrolments(self, tenant_id: UUID) -> builtins.list[Ongoing]: ...


class OrderLines(Protocol):
    """An order's items for an eligibility check: each item's code, whether it is bought
    or rented, the quantity, and the allowed amount from billing's fee schedule (None when
    no price is kept). The host wires `billing`'s pricing."""

    async def lines(self, tenant_id: UUID, order_id: UUID) -> builtins.list[OrderLine]: ...


class LineEstimator(Protocol):
    """The patient's estimate per line, by the payer's approved `patient_share` rule set
    (billing's), from the inputs the business answers read. The host wires `billing`."""

    async def estimate(
        self, tenant_id: UUID, payer_id: str, day: date, ask: EstimateAsk
    ) -> EstimateAnswer: ...


class ContactCorrections(Protocol):
    """A person accepted a correction to a contact the payer's answer proposed: the
    contact's first name, last name or birth date. The host wires `contacts`."""

    async def correct(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, field: str, value: str
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class SavedNote:
    """A verification note kept as a note on the order. Its text is sealed where it is
    kept."""

    note_id: UUID
    at: datetime
    by: UUID | None
    text: str


class OrderNotes(Protocol):
    """Notes on the record a check was made for: an Intake case (`intake_case`) or an order
    (`order`). The host wires `workqueue`'s notes, where the text is sealed, and, for an
    Intake case, a line on its activity that names no patient detail."""

    async def save(
        self, tenant_id: UUID, *, record_type: str, record_id: UUID, text: str, by: UUID | None
    ) -> SavedNote: ...

    async def saved(
        self, tenant_id: UUID, *, record_type: str, record_id: UUID, marker: str
    ) -> SavedNote | None:
        """The newest verification note on the record whose text carries `marker`."""
        ...


class PeopleNames(Protocol):
    """A team member's name as screens show it. The host wires the account names."""

    async def name(self, tenant_id: UUID, user_id: UUID) -> str: ...
