"""What the resupply use cases need from storage and from the modules around them.

The contact is kept by `contacts`, the original order and its delivery by `orders`, a
policy by `coverage`, a payer's own schedule by `rules`, a rental by `billing`, a returned
device by `inventory`, the branch's time zone by `tenants`, a message by `messaging` and a
"Needs you" item by `workqueue`. The host wires each port, so resupply imports no other
module.
"""

from __future__ import annotations

import builtins
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Protocol
from uuid import UUID

from connect.modules.resupply.domain.cycles import Cycle, CycleMove, CycleStatus
from connect.modules.resupply.domain.enrolments import Enrolment, EnrolmentMove, EnrolmentStatus
from connect.modules.resupply.domain.primary import PrimaryChange, PrimaryLine, PrimaryRole
from connect.modules.resupply.domain.programs import PayerSchedule, Program
from connect.modules.resupply.domain.questions import Answer, QuestionSet
from connect.modules.resupply.domain.release import CoverageAnswer, ReleaseCheck, ReleaseSettings


class ResupplyStore(Protocol):
    # ---- programs
    async def add_program(self, program: Program) -> None: ...

    async def get_program(self, tenant_id: UUID, program_id: UUID) -> Program | None: ...

    async def save_program(self, program: Program) -> None: ...

    async def programs(
        self, tenant_id: UUID, *, q: str, active_only: bool, limit: int, offset: int
    ) -> tuple[builtins.list[Program], int]:
        """By name, and how many fit in all. `q` matches the name or an item's code or
        label."""
        ...

    # ---- enrolments
    async def add_enrolment(self, enrolment: Enrolment) -> None:
        """A contact already enrolled (not stopped) in the program is refused
        (`ConflictError`)."""
        ...

    async def get_enrolment(self, tenant_id: UUID, enrolment_id: UUID) -> Enrolment | None: ...

    async def lock_enrolment(self, tenant_id: UUID, enrolment_id: UUID) -> Enrolment | None: ...

    async def save_enrolment(self, enrolment: Enrolment) -> None: ...

    async def enrolments(
        self,
        tenant_id: UUID,
        *,
        q: str,
        statuses: Collection[EnrolmentStatus],
        program_id: UUID | None,
        contact_id: UUID | None,
        due_from: date | None,
        due_to: date | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Enrolment], int]:
        """Soonest next date first, and how many fit in all. `q` matches the program's name
        or an item's code."""
        ...

    async def active_enrolments(self, tenant_id: UUID) -> builtins.list[Enrolment]:
        """Every active and paused enrolment, for the job."""
        ...

    async def of_order(self, tenant_id: UUID, order_id: UUID) -> builtins.list[Enrolment]: ...

    async def add_enrolment_move(self, move: EnrolmentMove) -> None: ...

    async def enrolment_moves(
        self, tenant_id: UUID, enrolment_id: UUID
    ) -> builtins.list[EnrolmentMove]:
        """Oldest first."""
        ...

    # ---- cycles
    async def add_cycle(self, cycle: Cycle) -> None:
        """A second live cycle of one enrolment is refused (`ConflictError`)."""
        ...

    async def get_cycle(self, tenant_id: UUID, cycle_id: UUID) -> Cycle | None: ...

    async def lock_cycle(self, tenant_id: UUID, cycle_id: UUID) -> Cycle | None: ...

    async def save_cycle(self, cycle: Cycle) -> None: ...

    async def cycles(
        self,
        tenant_id: UUID,
        *,
        q: str,
        statuses: Collection[CycleStatus],
        enrolment_id: UUID | None,
        contact_id: UUID | None,
        due_from: date | None,
        due_to: date | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Cycle], int]:
        """Soonest first, and how many fit in all. `q` matches the program's name or an
        item's code or label."""
        ...

    async def live_cycle(self, tenant_id: UUID, enrolment_id: UUID) -> Cycle | None: ...

    async def asking(self, tenant_id: UUID) -> builtins.list[Cycle]:
        """Open and asking cycles, for the job."""
        ...

    async def add_cycle_move(self, move: CycleMove) -> None: ...

    async def cycle_moves(self, tenant_id: UUID, cycle_id: UUID) -> builtins.list[CycleMove]:
        """Oldest first."""
        ...

    async def repoint_contact(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        """Every enrolment and cycle of contact `from_id` now names `to_id`."""
        ...

    async def counts(self, tenant_id: UUID, today: date) -> ResupplyCounts:
        """The summary counts of the resupply screens."""
        ...

    # ---- the primary mask and tubing
    async def save_primary(
        self, tenant_id: UUID, enrolment_id: UUID, role: PrimaryRole, line: PrimaryLine | None
    ) -> None:
        """Keep the enrolment's primary of the role; None clears it."""
        ...

    async def add_primary_change(self, change: PrimaryChange) -> None: ...

    async def primary_changes(
        self, tenant_id: UUID, enrolment_id: UUID
    ) -> builtins.list[PrimaryChange]:
        """Oldest first."""
        ...

    # ---- an audience from a filter
    async def matching(
        self, tenant_id: UUID, where: EnrolmentFilter, *, limit: int
    ) -> builtins.list[Enrolment]:
        """The enrolments the filter matches (all but the payer, which the service asks of
        coverage), soonest next date first, at most `limit`."""
        ...


@dataclass(frozen=True, slots=True)
class EnrolmentFilter:
    """Which enrolments an audience is. Empty or None: not filtered."""

    q: str = ""
    statuses: tuple[EnrolmentStatus, ...] = ()
    program_id: UUID | None = None
    branch_id: UUID | None = None
    due_from: date | None = None
    due_to: date | None = None
    code: str = ""
    """Enrolments that take this item."""
    payer_id: str = ""
    """Contacts whose primary policy in force is with this payer (asked of coverage)."""


@dataclass(frozen=True, slots=True)
class CandidateFilter:
    """Which contacts to enrol: those with an order (not cancelled) that fits."""

    order_type: str = ""
    code: str = ""
    """An order with this item code."""
    branch_id: UUID | None = None
    ordered_from: date | None = None
    ordered_to: date | None = None
    payer_id: str = ""
    """Asked of coverage by the service."""


@dataclass(frozen=True, slots=True)
class Candidate:
    """A contact to enrol and the newest order of theirs that fits (the equipment's)."""

    contact_id: UUID
    order_id: UUID
    branch_id: UUID | None = None


class OrderCandidates(Protocol):
    """Contacts with orders that fit a filter, kept by `orders`."""

    async def candidates(
        self, tenant_id: UUID, where: CandidateFilter, *, limit: int
    ) -> builtins.list[Candidate]:
        """One line per contact (their newest fitting order), at most `limit`."""
        ...


class Broadcasts(Protocol):
    """A draft broadcast in `messaging`: a second person approves it there before anything
    goes, and the consent gate and quiet hours apply to every contact."""

    async def draft(
        self,
        tenant_id: UUID,
        *,
        by: UUID,
        name: str,
        body: str,
        purpose: str,
        contact_ids: Sequence[UUID],
    ) -> UUID:
        """The draft's id."""
        ...


@dataclass(frozen=True, slots=True)
class OpenedLink:
    """A secure link as resupply's page sees it."""

    link_id: UUID
    record_id: UUID
    """The cycle."""
    contact_id: UUID
    state: str
    """`open`, `expired`, `used` or `withdrawn`."""
    message: str = ""
    """What to tell the person when it no longer works."""


class Links(Protocol):
    """Secure links to a cycle (purpose `resupply.confirm`), kept by `portal`'s shared
    service: only a hash of the token is kept, a link expires, and it is used once."""

    async def issue(self, tenant_id: UUID, *, contact_id: UUID, cycle_id: UUID, days: int) -> str:
        """A new link's full address, to put in the ask."""
        ...

    async def open(self, tenant_id: UUID, token: str, *, count: bool) -> OpenedLink:
        """The link, whatever its state (`count`: this is an opening of the page). A token
        that is no link for resupply raises `NotFoundError`."""
        ...

    async def use(self, tenant_id: UUID, link_id: UUID) -> None:
        """The cycle was answered: the link stops working."""
        ...


@dataclass(frozen=True, slots=True)
class ResupplyCounts:
    cycles: Mapping[str, int]
    """Cycles in each status."""
    enrolments: Mapping[str, int]
    """Enrolments in each status."""
    due_week: int = 0
    """Active enrolments with an item due within seven days (or overdue)."""
    due_month: int = 0
    """Active enrolments with an item due within thirty days (or overdue)."""
    waiting_order: int = 0
    """Confirmed cycles still without their order (held by coverage or for a person)."""
    review: int = 0
    """Confirmed cycles an answer asked a person to look at."""


class QuestionStore(Protocol):
    """The client's question sets and each cycle's answers."""

    async def question_sets(
        self, tenant_id: UUID, *, active_only: bool
    ) -> builtins.list[QuestionSet]:
        """By name."""
        ...

    async def get_question_set(self, tenant_id: UUID, set_id: UUID) -> QuestionSet | None: ...

    async def add_question_set(self, found: QuestionSet) -> None: ...

    async def save_question_set(self, found: QuestionSet) -> None: ...

    async def answers(self, tenant_id: UUID, cycle_id: UUID) -> builtins.list[Answer]:
        """Oldest first. The answers opened."""
        ...

    async def save_answer(self, answer: Answer) -> None:
        """Keep the answer, sealed; a later answer to the same question replaces it."""
        ...


@dataclass(frozen=True, slots=True)
class ContactState:
    found: bool
    active: bool = True
    merged: bool = False
    do_not_contact: bool = False


class Contacts(Protocol):
    """Whether a contact may be asked, kept by `contacts`."""

    async def state(self, tenant_id: UUID, contact_id: UUID) -> ContactState: ...


@dataclass(frozen=True, slots=True)
class OriginalOrder:
    """What resupply reads of the order the equipment came on."""

    id: UUID
    contact_id: UUID
    codes: frozenset[str]
    branch_id: UUID | None = None
    order_type: str = ""
    self_pay: bool = False
    prescriber_name: str = ""
    prescriber_npi: str = ""
    delivered_on: date | None = None


@dataclass(frozen=True, slots=True)
class DraftOrder:
    """The order a confirmed cycle asks `orders` to make."""

    cycle_id: UUID
    contact_id: UUID
    items: tuple[tuple[str, int], ...]
    """Item code and quantity."""
    needed_on: date
    branch_id: UUID | None = None
    order_type: str = ""
    self_pay: bool = False
    prescriber_name: str = ""
    prescriber_npi: str = ""
    by_user: UUID | None = None
    owner_id: UUID | None = None
    assignee_id: UUID | None = None
    charges: tuple[tuple[str, int], ...] = ()
    """Item code and the charge in cents a person set on the cycle (t_0084)."""


class Orders(Protocol):
    """The orders of a contact, kept by `orders`."""

    async def original(self, tenant_id: UUID, order_id: UUID) -> OriginalOrder | None: ...

    async def last_delivered(
        self, tenant_id: UUID, contact_id: UUID, codes: Sequence[str]
    ) -> dict[str, date]:
        """For each code, the last day an order of the contact with it was delivered."""
        ...

    async def create(self, tenant_id: UUID, draft: DraftOrder) -> UUID:
        """An open order with the items, which then follows orders' own checks,
        paperwork, pricing and stock. Returns its id."""
        ...


@dataclass(frozen=True, slots=True)
class PolicyState:
    in_force: bool
    payer_id: str = ""
    """The payer of the primary policy in force, "" with none."""


class Coverage(Protocol):
    async def policy(self, tenant_id: UUID, contact_id: UUID, day: date) -> PolicyState: ...


class Schedules(Protocol):
    """A payer's own schedule for an item, an approved rule set kept by `rules`."""

    async def schedules(
        self, tenant_id: UUID, payer_id: str, codes: Sequence[str], day: date
    ) -> Mapping[str, PayerSchedule]: ...


class Equipment(Protocol):
    """Whether the equipment of an order is gone: returned (`inventory`) or a rental
    ended (`billing`)."""

    async def ended(self, tenant_id: UUID, order_id: UUID) -> str:
        """Why the enrolment stops, or "" while the equipment is still with the contact."""
        ...


class Branches(Protocol):
    async def time_zone(self, tenant_id: UUID, branch_id: UUID | None) -> str:
        """The branch's time zone, else the organization's, else ""."""
        ...


class Outreach(Protocol):
    """Asks the contact what they need, through `messaging` (which asks the contact's
    consent and keeps the quiet hours)."""

    async def ask(
        self, cycle: Cycle, program: Program, attempt: int, link: str = "", channel: str = ""
    ) -> bool:
        """Whether a message was kept for it; never raises for a refusal or a provider's
        failure. `link` is the secure link to answer online, when there is one. `channel`
        is the one the resupply employee chose; empty lets outreach choose as before."""
        ...


@dataclass(frozen=True, slots=True)
class AskDecision:
    """What the resupply employee says about one ask: send it now (on this channel, or
    outreach's own choice when empty), or hold it (Shadow, waiting for a person, or not
    allowed). A held ask changes nothing on the cycle."""

    send: bool
    channel: str = ""


class EmployeeHooks(Protocol):
    """The resupply AI employee, when the organization has it (`application/employee.py`).
    Without it resupply works exactly as before."""

    async def before_ask(self, cycle: Cycle, program: Program, attempt: int) -> AskDecision:
        """Asked before each ask of a cycle."""
        ...

    async def noted(self, cycle: Cycle, kind: str) -> None:
        """Something happened on a cycle: `due`, `confirmed`, `declined`, `not_now`,
        `no_answer`, `handed_off` or `ordered`."""
        ...

    async def claim_order(self, cycle: Cycle) -> bool:
        """Before a confirmed cycle's order is made: True when no order was made for the
        same patient, period and items by another cycle (the key is kept), False when one
        was (a person is told and nothing is made)."""
        ...


class WorkQueue(Protocol):
    """A "Needs you" item on a cycle, kept by `workqueue`."""

    async def raise_item(self, cycle: Cycle, kind: str, summary: str) -> None: ...


class CoverageCheck(Protocol):
    """The contact's coverage checked now with the payer for these item codes, by
    `coverage`'s eligibility checks (one path to the payer for every module)."""

    @property
    def connected(self) -> bool:
        """Whether eligibility is connected here (the default for checking before release)."""
        ...

    async def check(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID,
        payer_id: str,
        codes: Sequence[str],
        cycle_id: UUID,
    ) -> CoverageAnswer: ...


class ReleaseStore(Protocol):
    """The client's choice and each cycle's latest check before its order."""

    async def release_settings(self, tenant_id: UUID) -> ReleaseSettings: ...

    async def save_release_settings(self, settings: ReleaseSettings) -> None: ...

    async def release_check(self, tenant_id: UUID, cycle_id: UUID) -> ReleaseCheck | None: ...

    async def save_release_check(self, check: ReleaseCheck) -> None: ...

    async def last_released_payer(self, tenant_id: UUID, enrolment_id: UUID) -> str:
        """The payer the enrolment's newest released order was checked with, "" when none."""
        ...
