"""The resupply use cases: programs, enrolments, the due dates, cycles, the contact's
answer and the order it makes, and the job that asks.

Who may do it is decided before the call, by the route's permission. Every call names the
organization; a record of another organization is answered as not found. `move_enrolment`
and `_move_cycle` are the only ways a status changes, each with a history line. The model
proposes, code decides: dates come from `domain.due`, and no order is made without a
recorded confirmation from the contact or a staff member, once per cycle.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from connect.modules.resupply.application.ports import (
    AskDecision,
    Branches,
    Broadcasts,
    Candidate,
    CandidateFilter,
    Contacts,
    ContactState,
    Coverage,
    CoverageCheck,
    DraftOrder,
    EmployeeHooks,
    EnrolmentFilter,
    Equipment,
    Links,
    OpenedLink,
    OrderCandidates,
    Orders,
    Outreach,
    PolicyState,
    QuestionStore,
    ReleaseStore,
    ResupplyCounts,
    ResupplyStore,
    Schedules,
    WorkQueue,
)
from connect.modules.resupply.domain.cycles import (
    ANSWERABLE,
    LIVE,
    Confirmation,
    Cycle,
    CycleItem,
    CycleMove,
    CycleStatus,
    Origin,
    added_item,
    apply_confirmation,
    check_cycle_move,
    clean_confirmation,
    order_needed_on,
)
from connect.modules.resupply.domain.detail import OrderDetail, clean_detail
from connect.modules.resupply.domain.due import DueItem, due_items, due_now, next_due
from connect.modules.resupply.domain.enrolments import (
    Enrolment,
    EnrolmentItem,
    EnrolmentMove,
    EnrolmentStatus,
    check_enrolment_move,
)
from connect.modules.resupply.domain.enrolments import Origin as EnrolmentOrigin
from connect.modules.resupply.domain.primary import (
    PrimaryChange,
    PrimaryLine,
    PrimaryRole,
    chosen_items,
    clean_primary,
    product_of,
)
from connect.modules.resupply.domain.programs import (
    Program,
    ProgramItem,
    check_program,
    clean_code,
    clean_reason,
    program_items,
)
from connect.modules.resupply.domain.questions import (
    Answer,
    AnsweredBy,
    Question,
    QuestionSet,
    applies,
    ask_reply,
    check_question_set,
    clean_answer,
    effect_of,
    pending,
)
from connect.modules.resupply.domain.release import (
    CheckCoverage,
    CoverageAnswer,
    ReleaseCheck,
    ReleaseSettings,
    clean_override,
    hold_reason,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.time import utcnow

MAX_PAGE = 200
DEFAULT_TIME_ZONE = "America/New_York"
NO_ANSWER = "resupply_no_answer"
"""The kind of "Needs you" item for a contact who did not answer."""
DETAILS_CHANGED = "resupply_details_changed"
RELEASE_HELD = "resupply_release_held"
"""The kind of "Needs you" item for an order held by the coverage check."""
ANSWER_REVIEW = "resupply_answer_review"
"""The kind of "Needs you" item for an answer that asks a person to look."""
REPLY_UNCLEAR = "resupply_reply_unclear"
"""The kind of "Needs you" item for a text reply that was not one of the choices."""
ASK = "ask"
"""What the ask asks, in messaging's words: a reply to it is passed back here."""
QUESTION = "question"
MAX_BULK = 500
MAX_AUDIENCE = 1000
"""The most enrolments or contacts one action from a filter reaches (a broadcast's most)."""
LINK_PURPOSE = "resupply.confirm"
_NOTED: frozenset[CycleStatus] = frozenset({"confirmed", "declined", "not_now", "ordered"})
"""The moves the resupply employee is told about (`EmployeeHooks.noted`)."""


def question_asks(set_id: UUID, key: str) -> str:
    """What a texted question asks, in messaging's words."""
    return f"{QUESTION}:{set_id.hex}:{key}"


def asked_question(asks: str) -> tuple[UUID, str] | None:
    parts = asks.split(":")
    if len(parts) != 3 or parts[0] != QUESTION:
        return None
    try:
        return UUID(hex=parts[1]), parts[2]
    except ValueError:
        return None


TextKind = Literal[
    "confirmed", "held", "not_now", "declined", "question", "not_understood", "closed"
]


@dataclass(frozen=True, slots=True)
class TextOutcome:
    """What a contact's text reply did to their cycle."""

    kind: TextKind
    question: Question | None = None
    """For `question`: the next question to text."""
    question_set_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class CycleQuestions:
    """A cycle's questions, its answers and the next one still to answer."""

    sets: tuple[QuestionSet, ...]
    answers: tuple[Answer, ...]
    next: tuple[QuestionSet, Question] | None


@dataclass(frozen=True, slots=True)
class BulkResult:
    """One line of a bulk action: the record it was for, the record made or moved, and why
    it was not done."""

    target: UUID
    done: UUID | None = None
    problem: str = ""


@dataclass(frozen=True, slots=True)
class ProgramDraft:
    name: str
    items: tuple[ProgramItem, ...]
    order_type: str = ""
    lead_days: int = 7
    attempts: int = 3
    attempt_gap_days: int = 2
    not_now_days: int = 14
    requires_policy: bool = False


@dataclass(frozen=True, slots=True)
class DueView:
    """An enrolment's items with their dates, and why it would not be asked today."""

    items: tuple[DueItem, ...]
    policy: PolicyState
    today: date
    held: str = ""


def link_days(program: Program) -> int:
    """How long the ask's link works: until the last ask has had its time, at least a
    week, at most the 90 days a secure link may work."""
    return max(7, min(90, program.attempts * program.attempt_gap_days + program.lead_days + 2))


@dataclass(frozen=True, slots=True)
class Audience:
    """The enrolments a filter matches now, for a person to look at before acting."""

    enrolments: tuple[Enrolment, ...]
    too_many: bool = False
    """More than `MAX_AUDIENCE` match: narrow the filter."""

    @property
    def count(self) -> int:
        return len(self.enrolments)

    @property
    def contact_ids(self) -> tuple[UUID, ...]:
        return tuple(dict.fromkeys(e.contact_id for e in self.enrolments))


@dataclass(frozen=True, slots=True)
class EnrolAudience:
    """The contacts a filter of orders matches now, not yet in the program."""

    candidates: tuple[Candidate, ...]
    already: int = 0
    """Contacts that fit but are already enrolled in the program."""
    too_many: bool = False

    @property
    def count(self) -> int:
        return len(self.candidates)


LinkOutcome = Literal["confirmed", "held", "not_now", "declined"]


@dataclass(frozen=True, slots=True)
class LinkPage:
    """What the contact's page shows: the link's state and, while it works and the cycle
    may be answered, the items and the next question."""

    state: str
    """`open`, `answered` (the cycle is closed), `expired`, `used` or `withdrawn`."""
    message: str = ""
    cycle: Cycle | None = None
    questions: CycleQuestions | None = None
    link_id: UUID | None = None
    max_day: date | None = None
    """The last day the contact may name for "not now"."""


ANSWERED = "Thank you. This resupply was already answered. Call the office to change it."


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name or DEFAULT_TIME_ZONE)
    except ZoneInfoNotFoundError, ValueError:
        return ZoneInfo(DEFAULT_TIME_ZONE)


class ResupplyService:
    def __init__(
        self,
        store: ResupplyStore,
        *,
        contacts: Contacts,
        orders: Orders,
        coverage: Coverage | None = None,
        schedules: Schedules | None = None,
        equipment: Equipment | None = None,
        branches: Branches | None = None,
        outreach: Outreach | None = None,
        queue: WorkQueue | None = None,
        checks: CoverageCheck | None = None,
        releases: ReleaseStore | None = None,
        questions: QuestionStore | None = None,
        links: Links | None = None,
        broadcasts: Broadcasts | None = None,
        candidates: OrderCandidates | None = None,
        employee: EmployeeHooks | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._contacts = contacts
        self._orders = orders
        self._coverage = coverage
        self._schedules = schedules
        self._equipment = equipment
        self._branches = branches
        self._outreach = outreach
        self._queue = queue
        # Coverage checked before a confirmed cycle's order is made (`domain/release.py`).
        self._checks = checks
        self._releases = releases
        # The question sets asked before a resupply ships, and each cycle's answers.
        self._questions = questions
        # The contact's secure link to answer online (`portal`'s shared link service).
        self._links = links
        # A broadcast to an audience is a draft in `messaging`, approved there.
        self._broadcasts = broadcasts
        # Contacts with fitting orders, to enrol from a filter.
        self._candidates = candidates
        # The resupply AI employee, when the organization has it: it decides each ask
        # (Shadow, Suggest, Automatic and the contact permission), is told what happened,
        # and keeps one order per patient, period and items. None: resupply as before.
        self._employee = employee
        self._now = now
        self._new_id = new_id

    def now(self) -> datetime:
        return self._now()

    async def today(self, tenant_id: UUID, branch_id: UUID | None) -> date:
        """Today in the branch's time zone, else the organization's."""
        name = ""
        if self._branches is not None:
            name = await self._branches.time_zone(tenant_id, branch_id)
        return self._now().astimezone(_zone(name)).date()

    # ---- programs ----------------------------------------------------------------------

    async def program(self, tenant_id: UUID, program_id: UUID) -> Program:
        found = await self._store.get_program(tenant_id, program_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that program is not in your records")
        return found

    async def programs(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        active_only: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Program], int]:
        return await self._store.programs(
            tenant_id,
            q=" ".join(q.split())[:80],
            active_only=active_only,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def add_program(self, tenant_id: UUID, by: UUID, draft: ProgramDraft) -> Program:
        now = self._now()
        program = check_program(
            Program(
                id=self._new_id(),
                tenant_id=tenant_id,
                name=draft.name,
                items=draft.items,
                created_at=now,
                updated_at=now,
                order_type=draft.order_type,
                lead_days=draft.lead_days,
                attempts=draft.attempts,
                attempt_gap_days=draft.attempt_gap_days,
                not_now_days=draft.not_now_days,
                requires_policy=draft.requires_policy,
                created_by=by,
                updated_by=by,
            )
        )
        await self._store.add_program(program)
        return program

    async def change_program(
        self, tenant_id: UUID, by: UUID, program_id: UUID, draft: ProgramDraft
    ) -> Program:
        """A change applies to the next cycles; a cycle already open keeps its items."""
        found = await self.program(tenant_id, program_id)
        changed = check_program(
            replace(
                found,
                name=draft.name,
                items=draft.items,
                order_type=draft.order_type,
                lead_days=draft.lead_days,
                attempts=draft.attempts,
                attempt_gap_days=draft.attempt_gap_days,
                not_now_days=draft.not_now_days,
                requires_policy=draft.requires_policy,
                updated_at=self._now(),
                updated_by=by,
            )
        )
        await self._store.save_program(changed)
        return changed

    async def set_program_active(
        self, tenant_id: UUID, by: UUID, program_id: UUID, active: bool
    ) -> Program:
        """An inactive program asks nobody; its enrolments stay as they are."""
        found = await self.program(tenant_id, program_id)
        changed = replace(found, active=active, updated_at=self._now(), updated_by=by)
        await self._store.save_program(changed)
        return changed

    # ---- enrolments --------------------------------------------------------------------

    async def enrolment(self, tenant_id: UUID, enrolment_id: UUID) -> Enrolment:
        found = await self._store.get_enrolment(tenant_id, enrolment_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that enrolment is not in your records")
        return found

    async def _locked_enrolment(self, tenant_id: UUID, enrolment_id: UUID) -> Enrolment:
        found = await self._store.lock_enrolment(tenant_id, enrolment_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that enrolment is not in your records")
        return found

    async def enrolments(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        statuses: Collection[EnrolmentStatus] = (),
        program_id: UUID | None = None,
        contact_id: UUID | None = None,
        due_from: date | None = None,
        due_to: date | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Enrolment], int]:
        if due_from is not None and due_to is not None and due_to < due_from:
            raise ValidationError("the end of the dates is before their start")
        return await self._store.enrolments(
            tenant_id,
            q=" ".join(q.split())[:80],
            statuses=tuple(statuses),
            program_id=program_id,
            contact_id=contact_id,
            due_from=due_from,
            due_to=due_to,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def enrolment_history(self, tenant_id: UUID, enrolment_id: UUID) -> list[EnrolmentMove]:
        await self.enrolment(tenant_id, enrolment_id)
        return await self._store.enrolment_moves(tenant_id, enrolment_id)

    async def _contact(self, tenant_id: UUID, contact_id: UUID) -> ContactState:
        state = await self._contacts.state(tenant_id, contact_id)
        if not state.found:
            raise ValidationError("that contact is not in your records")
        if state.merged:
            raise ValidationError("that contact was merged into another; enrol the one kept")
        return state

    async def enrol(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        program_id: UUID,
        contact_id: UUID,
        order_id: UUID | None = None,
        codes: Sequence[str] = (),
        branch_id: UUID | None = None,
    ) -> Enrolment:
        """Enrol a contact in an active program, with the order the equipment came on.
        The order must be the contact's."""
        program = await self.program(tenant_id, program_id)
        if not program.active:
            raise ValidationError("that program is not active")
        await self._contact(tenant_id, contact_id)
        if order_id is not None:
            original = await self._orders.original(tenant_id, order_id)
            if original is None:
                raise ValidationError("that order is not in your records")
            if original.contact_id != contact_id:
                raise ValidationError("that order is not the contact's")
            branch_id = branch_id or original.branch_id
        items = program_items(program.items, codes)
        now = self._now()
        enrolment = Enrolment(
            id=self._new_id(),
            tenant_id=tenant_id,
            program_id=program.id,
            contact_id=contact_id,
            status="active",
            started_on=await self.today(tenant_id, branch_id),
            created_at=now,
            updated_at=now,
            items=tuple(EnrolmentItem(code=i.code) for i in items),
            order_id=order_id,
            branch_id=branch_id,
            created_by=by,
            updated_by=by,
        )
        await self._store.add_enrolment(enrolment)
        await self._store.add_enrolment_move(
            EnrolmentMove(
                id=self._new_id(),
                tenant_id=tenant_id,
                enrolment_id=enrolment.id,
                from_status=None,
                to_status="active",
                at=now,
                origin="person",
                by_user=by,
            )
        )
        return await self._refresh(enrolment, program)

    def _items(self, enrolment: Enrolment, program: Program) -> list[ProgramItem]:
        """The program's items the enrolment takes (an item removed from the program is no
        longer asked about). Of a role with a primary (the contact's mask, their tubing),
        only the primary's item."""
        taken = [i for i in program.items if i.code in enrolment.codes]
        return chosen_items(taken, enrolment.primary)

    async def _due(self, enrolment: Enrolment, program: Program, today: date) -> DueView:
        items = self._items(enrolment, program)
        codes = [i.code for i in items]
        delivered = await self._orders.last_delivered(
            enrolment.tenant_id, enrolment.contact_id, codes
        )
        policy = (
            await self._coverage.policy(enrolment.tenant_id, enrolment.contact_id, today)
            if self._coverage is not None
            else PolicyState(in_force=False)
        )
        payers = (
            await self._schedules.schedules(enrolment.tenant_id, policy.payer_id, codes, today)
            if self._schedules is not None and policy.payer_id
            else {}
        )
        found = tuple(due_items(items, enrolment.items, delivered, payers))
        held = ""
        if program.requires_policy and not policy.in_force:
            held = "the contact has no policy in force"
        elif not program.active:
            held = "the program is not active"
        elif enrolment.status != "active":
            held = f"the enrolment is {enrolment.status}"
        return DueView(items=found, policy=policy, today=today, held=held)

    async def due(self, tenant_id: UUID, enrolment_id: UUID) -> DueView:
        enrolment = await self.enrolment(tenant_id, enrolment_id)
        program = await self.program(tenant_id, enrolment.program_id)
        return await self._due(enrolment, program, await self.today(tenant_id, enrolment.branch_id))

    async def _refresh(self, enrolment: Enrolment, program: Program) -> Enrolment:
        view = await self._due(
            enrolment, program, await self.today(enrolment.tenant_id, enrolment.branch_id)
        )
        upcoming = next_due(view.items)
        if upcoming == enrolment.next_due_on:
            return enrolment
        changed = replace(enrolment, next_due_on=upcoming)
        await self._store.save_enrolment(changed)
        return changed

    async def move_enrolment(
        self,
        tenant_id: UUID,
        enrolment_id: UUID,
        to: EnrolmentStatus,
        *,
        by: UUID | None,
        reason: str = "",
        origin: EnrolmentOrigin = "person",
    ) -> Enrolment:
        """The one way an enrolment's status moves, with history. Pausing or stopping
        cancels its live cycle; an order already made stays with orders."""
        found = await self._locked_enrolment(tenant_id, enrolment_id)
        cleaned = check_enrolment_move(found.status, to, reason)
        now = self._now()
        moved = replace(
            found,
            status=to,
            status_reason=cleaned,
            updated_at=now,
            updated_by=by or found.updated_by,
        )
        await self._store.save_enrolment(moved)
        await self._store.add_enrolment_move(
            EnrolmentMove(
                id=self._new_id(),
                tenant_id=tenant_id,
                enrolment_id=found.id,
                from_status=found.status,
                to_status=to,
                at=now,
                origin=origin,
                by_user=by,
                reason=cleaned,
            )
        )
        if to in ("paused", "stopped"):
            live = await self._store.live_cycle(tenant_id, found.id)
            if live is not None:
                locked = await self._locked_cycle(tenant_id, live.id)
                await self._move_cycle(
                    locked,
                    "cancelled",
                    origin="system" if origin == "system" else "person",
                    by=by,
                    reason=f"the enrolment was {to}: {cleaned}",
                )
        return moved

    async def set_next_date(
        self, tenant_id: UUID, by: UUID, enrolment_id: UUID, code: str, day: date
    ) -> Enrolment:
        """A person moves an item's date later. It never makes it earlier than allowed, and
        it is never a day already past."""
        found = await self._locked_enrolment(tenant_id, enrolment_id)
        cleaned = clean_code(code)
        if found.item(cleaned) is None:
            raise ValidationError(f"{cleaned} is not an item of this enrolment")
        if day < await self.today(tenant_id, found.branch_id):
            raise ValidationError("the date cannot be in the past")
        if (day - await self.today(tenant_id, found.branch_id)).days > 730:
            raise ValidationError("the date is at most two years ahead")
        items = tuple(replace(i, not_before=day) if i.code == cleaned else i for i in found.items)
        changed = replace(found, items=items, updated_at=self._now(), updated_by=by)
        await self._store.save_enrolment(changed)
        return await self._refresh(changed, await self.program(tenant_id, found.program_id))

    # ---- cycles ------------------------------------------------------------------------

    async def cycle(self, tenant_id: UUID, cycle_id: UUID) -> Cycle:
        found = await self._store.get_cycle(tenant_id, cycle_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that cycle is not in your records")
        return found

    async def _locked_cycle(self, tenant_id: UUID, cycle_id: UUID) -> Cycle:
        found = await self._store.lock_cycle(tenant_id, cycle_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that cycle is not in your records")
        return found

    async def cycles(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        statuses: Collection[CycleStatus] = (),
        enrolment_id: UUID | None = None,
        contact_id: UUID | None = None,
        due_from: date | None = None,
        due_to: date | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Cycle], int]:
        if due_from is not None and due_to is not None and due_to < due_from:
            raise ValidationError("the end of the dates is before their start")
        return await self._store.cycles(
            tenant_id,
            q=" ".join(q.split())[:80],
            statuses=tuple(statuses),
            enrolment_id=enrolment_id,
            contact_id=contact_id,
            due_from=due_from,
            due_to=due_to,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def cycle_history(self, tenant_id: UUID, cycle_id: UUID) -> list[CycleMove]:
        await self.cycle(tenant_id, cycle_id)
        return await self._store.cycle_moves(tenant_id, cycle_id)

    async def _move_cycle(
        self,
        cycle: Cycle,
        to: CycleStatus,
        *,
        origin: Origin,
        by: UUID | None = None,
        reason: str = "",
        changed: Cycle | None = None,
    ) -> Cycle:
        """The one way a cycle's status moves, with history. `changed` is the cycle with
        the fields the move sets."""
        cleaned = check_cycle_move(cycle.status, to, reason)
        now = self._now()
        moved = replace(changed or cycle, status=to, updated_at=now)
        if to in ("declined", "not_now", "cancelled"):
            moved = replace(moved, outcome_reason=cleaned)
        await self._store.save_cycle(moved)
        await self._store.add_cycle_move(
            CycleMove(
                id=self._new_id(),
                tenant_id=cycle.tenant_id,
                cycle_id=cycle.id,
                from_status=cycle.status,
                to_status=to,
                at=now,
                origin=origin,
                by_user=by,
                reason=cleaned,
            )
        )
        if self._employee is not None and to in _NOTED:
            await self._employee.noted(moved, to)
        return moved

    async def _open_cycle(
        self, enrolment: Enrolment, program: Program, due: Sequence[DueItem]
    ) -> Cycle:
        now = self._now()
        items = tuple(
            CycleItem(
                code=i.code,
                label=i.label,
                eligible_on=i.eligible_on or i.due_on or now.date(),
                due_on=i.due_on or now.date(),
                quantity=i.quantity,
                max_quantity=i.max_quantity,
                product=product_of(enrolment.primary, i.code),
            )
            for i in due
        )
        cycle = Cycle(
            id=self._new_id(),
            tenant_id=enrolment.tenant_id,
            enrolment_id=enrolment.id,
            program_id=program.id,
            contact_id=enrolment.contact_id,
            status="open",
            due_on=min(i.due_on for i in items),
            items=items,
            created_at=now,
            updated_at=now,
            branch_id=enrolment.branch_id,
        )
        await self._store.add_cycle(cycle)
        await self._store.add_cycle_move(
            CycleMove(
                id=self._new_id(),
                tenant_id=cycle.tenant_id,
                cycle_id=cycle.id,
                from_status=None,
                to_status="open",
                at=now,
                origin="system",
            )
        )
        if self._employee is not None:
            await self._employee.noted(cycle, "due")
        return cycle

    async def _after_cycle(
        self, cycle: Cycle, program: Program, *, next_on: Callable[[CycleItem], date]
    ) -> None:
        """Each item of a closed cycle gets the day it may be asked about again."""
        enrolment = await self._locked_enrolment(cycle.tenant_id, cycle.enrolment_id)
        days = {i.code: next_on(i) for i in cycle.items}
        items = tuple(
            replace(i, not_before=max(days[i.code], i.not_before or days[i.code]))
            if i.code in days
            else i
            for i in enrolment.items
        )
        changed = replace(enrolment, items=items, updated_at=self._now())
        await self._store.save_enrolment(changed)
        await self._refresh(changed, program)

    def _every(self, program: Program, code: str) -> int:
        found = program.item(code)
        return found.every_days if found is not None else 30

    async def confirm(
        self,
        tenant_id: UUID,
        cycle_id: UUID,
        confirmation: Confirmation,
        *,
        by: UUID | None,
    ) -> Cycle:
        """Record what the contact needs, then make the draft order, once. A staff member's
        entry names the person; the contact's own answer names how it came."""
        if confirmation.by == "person" and by is None:
            raise ValidationError("a staff member's entry names the staff member")
        if confirmation.by == "contact" and not confirmation.reference.strip():
            raise ValidationError("say how the contact answered")
        cycle = await self._locked_cycle(tenant_id, cycle_id)
        if cycle.status == "ordered":
            return cycle
        if cycle.status not in ANSWERABLE and cycle.status != "confirmed":
            raise ConflictError(f"a cycle that is {cycle.status.replace('_', ' ')} is closed")
        program = await self.program(tenant_id, cycle.program_id)
        enrolment = await self.enrolment(tenant_id, cycle.enrolment_id)
        if enrolment.status != "active":
            raise ConflictError(f"the enrolment is {enrolment.status}")
        if cycle.status != "confirmed":
            cleaned = clean_confirmation(confirmation)
            today = await self.today(tenant_id, cycle.branch_id)
            asked = await self._cycle_questions(cycle)
            for set_id, key, value in cleaned.answers:
                await self._record_answer(
                    cycle,
                    asked.sets,
                    set_id,
                    key,
                    value,
                    by=cleaned.by,
                    by_user=by if cleaned.by == "person" else None,
                    reference=cleaned.reference,
                )
            asked = await self._cycle_questions(cycle)
            if asked.next is not None:
                raise ValidationError(f"answer the question first: {asked.next[1].text}")
            skipped = {a.item_code for a in asked.answers if a.effect == "skip_item"}
            review = [a.question for a in asked.answers if a.effect == "needs_person"]
            quantities = tuple(
                (code, 0 if code in skipped else quantity) for code, quantity in cleaned.quantities
            )
            items = apply_confirmation(
                cycle.items, replace(cleaned, quantities=quantities), today, program.lead_days
            )
            review_reason = (
                ("An answer asks a person to look: " + "; ".join(review))[:500] if review else ""
            )
            cycle = await self._move_cycle(
                cycle,
                "confirmed",
                origin="person" if cleaned.by == "person" else "contact",
                by=by,
                changed=replace(
                    cycle,
                    items=items,
                    confirmed_at=self._now(),
                    confirmed_by=cleaned.by,
                    confirmed_by_user=by if cleaned.by == "person" else None,
                    confirmed_reference=cleaned.reference,
                    address_changed=cleaned.address_changed,
                    new_address=cleaned.new_address,
                    insurance_changed=cleaned.insurance_changed,
                    insurance_note=cleaned.insurance_note,
                    review_reason=review_reason,
                ),
            )
            if review_reason and self._queue is not None:
                await self._queue.raise_item(
                    cycle,
                    ANSWER_REVIEW,
                    "An answer to a resupply question needs a person before the order",
                )
            if (cleaned.address_changed or cleaned.insurance_changed) and self._queue is not None:
                what = " and ".join(
                    w
                    for w, on in (
                        ("a new address", cleaned.address_changed),
                        ("an insurance change", cleaned.insurance_changed),
                    )
                    if on
                )
                await self._queue.raise_item(
                    cycle, DETAILS_CHANGED, f"The contact gave {what} for their resupply order"
                )
        return await self._place(cycle, program, enrolment, by)

    async def _place(
        self,
        cycle: Cycle,
        program: Program,
        enrolment: Enrolment,
        by: UUID | None,
        *,
        override: str = "",
    ) -> Cycle:
        if cycle.order_id is not None:
            return cycle
        if cycle.status != "confirmed" or cycle.confirmed_at is None:
            raise ConflictError("no order is made without a recorded confirmation")
        if cycle.review_reason:
            if by is None:
                return cycle
            # A person releases it: they looked at the answers.
            cycle = replace(cycle, review_reason="", updated_at=self._now())
            await self._store.save_cycle(cycle)
        if await self._held(cycle, program, enrolment, by=by, override=override):
            return cycle
        if self._employee is not None and not await self._employee.claim_order(cycle):
            # The same patient, period and items were ordered by another cycle: a person
            # was told; nothing is made.
            return cycle
        original = (
            await self._orders.original(cycle.tenant_id, enrolment.order_id)
            if enrolment.order_id is not None
            else None
        )
        today = await self.today(cycle.tenant_id, cycle.branch_id)
        detail = cycle.detail
        wanted = cycle.wanted()
        priced = [detail.line(i.code) for i in wanted]
        order_id = await self._orders.create(
            cycle.tenant_id,
            DraftOrder(
                cycle_id=cycle.id,
                contact_id=cycle.contact_id,
                items=tuple((i.code, i.confirmed_quantity or 0) for i in wanted),
                needed_on=order_needed_on(cycle.items, today),
                branch_id=cycle.branch_id or (original.branch_id if original else None),
                order_type=program.order_type or (original.order_type if original else ""),
                self_pay=(
                    all(line is not None and line.self_pay for line in priced)
                    if any(line is not None and line.self_pay for line in priced)
                    else (original.self_pay if original is not None else False)
                ),
                prescriber_name=detail.prescriber_name
                or (original.prescriber_name if original is not None else ""),
                prescriber_npi=detail.prescriber_npi
                if detail.prescriber_name
                else (original.prescriber_npi if original is not None else ""),
                by_user=by,
                owner_id=cycle.owner_id,
                assignee_id=cycle.assignee_id,
                charges=tuple(
                    (line.code, line.charge_cents)
                    for line in priced
                    if line is not None and line.charge_cents is not None
                ),
            ),
        )
        placed = await self._move_cycle(
            cycle,
            "ordered",
            origin="person" if by is not None else "system",
            by=by,
            changed=replace(cycle, order_id=order_id),
        )
        await self._after_cycle(
            placed,
            program,
            next_on=lambda i: i.due_on + timedelta(days=self._every(program, i.code)),
        )
        return placed

    # ---- coverage before the order (`domain/release.py`) ---------------------------------

    def _release_store(self) -> ReleaseStore:
        if self._releases is None:
            raise ServiceUnavailableError("checking coverage before release is not set up")
        return self._releases

    async def release_settings(self, tenant_id: UUID) -> tuple[ReleaseSettings, bool]:
        """The client's choice, and whether eligibility is connected (the default)."""
        found = await self._release_store().release_settings(tenant_id)
        return found, self._checks is not None and self._checks.connected

    async def save_release_settings(
        self, tenant_id: UUID, by: UUID, check_coverage: CheckCoverage
    ) -> tuple[ReleaseSettings, bool]:
        store = self._release_store()
        await store.save_release_settings(
            ReleaseSettings(
                tenant_id=tenant_id,
                check_coverage=check_coverage,
                updated_at=self._now(),
                updated_by=by,
            )
        )
        return await self.release_settings(tenant_id)

    async def release_check(self, tenant_id: UUID, cycle_id: UUID) -> ReleaseCheck | None:
        await self.cycle(tenant_id, cycle_id)
        if self._releases is None:
            return None
        return await self._releases.release_check(tenant_id, cycle_id)

    async def release(
        self, tenant_id: UUID, cycle_id: UUID, *, by: UUID, override_reason: str = ""
    ) -> Cycle:
        """Check the coverage again and make the order when it may be made; with a reason,
        make it without the check (the person and the reason are kept)."""
        override = clean_override(override_reason) if override_reason.strip() else ""
        cycle = await self._locked_cycle(tenant_id, cycle_id)
        if cycle.status == "ordered":
            return cycle
        if cycle.status != "confirmed":
            raise ConflictError("only a confirmed cycle waits for its order")
        program = await self.program(tenant_id, cycle.program_id)
        enrolment = await self.enrolment(tenant_id, cycle.enrolment_id)
        return await self._place(cycle, program, enrolment, by, override=override)

    async def _held(
        self,
        cycle: Cycle,
        program: Program,
        enrolment: Enrolment,
        *,
        by: UUID | None,
        override: str,
    ) -> bool:
        """Whether the order must wait for the coverage. Each check is kept for the cycle;
        a new reason to wait raises one "Needs you" item."""
        if self._releases is None:
            return False
        tenant_id = cycle.tenant_id
        now = self._now()
        if override:
            today = await self.today(tenant_id, cycle.branch_id)
            policy = (
                await self._coverage.policy(tenant_id, cycle.contact_id, today)
                if self._coverage is not None
                else PolicyState(in_force=False)
            )
            await self._releases.save_release_check(
                ReleaseCheck(
                    tenant_id=tenant_id,
                    cycle_id=cycle.id,
                    enrolment_id=enrolment.id,
                    checked_at=now,
                    outcome="overridden",
                    coverage="skipped",
                    reason=override,
                    payer_id=policy.payer_id,
                    by=by,
                )
            )
            return False
        settings = await self._releases.release_settings(tenant_id)
        if not settings.on(self._checks is not None and self._checks.connected):
            return False
        today = await self.today(tenant_id, cycle.branch_id)
        view = await self._due(enrolment, program, today)
        needed = order_needed_on(cycle.items, today)
        wanted = {item.code for item in cycle.wanted()}
        not_yet = [
            (item.code, item.eligible_on)
            for item in view.items
            if item.code in wanted and item.eligible_on is not None and item.eligible_on > needed
        ]
        payer_now = view.policy.payer_id
        if self._checks is None:
            answer = CoverageAnswer("not_connected")
        elif not payer_now:
            answer = CoverageAnswer("inactive", detail="no policy in force")
        else:
            answer = await self._checks.check(
                tenant_id,
                contact_id=cycle.contact_id,
                payer_id=payer_now,
                codes=sorted(wanted),
                cycle_id=cycle.id,
            )
        before = await self._releases.last_released_payer(tenant_id, enrolment.id)
        reason = hold_reason(
            answer,
            payer_now=payer_now,
            payer_before=before,
            insurance_changed=cycle.insurance_changed,
            not_yet=not_yet,
        )
        if not payer_now and not reason:
            reason = "The contact has no policy in force."
        earlier = await self._releases.release_check(tenant_id, cycle.id)
        await self._releases.save_release_check(
            ReleaseCheck(
                tenant_id=tenant_id,
                cycle_id=cycle.id,
                enrolment_id=enrolment.id,
                checked_at=now,
                outcome="held" if reason else "released",
                coverage=answer.outcome,
                reason=reason,
                payer_id=answer.payer_id or payer_now,
                check_id=answer.check_id,
            )
        )
        if reason and self._queue is not None and (earlier is None or earlier.reason != reason):
            await self._queue.raise_item(cycle, RELEASE_HELD, f"Resupply order held: {reason}")
        return bool(reason)

    async def _release_held(self, tenant_id: UUID) -> int:
        """Confirmed cycles still without an order: their coverage is checked again."""
        if self._releases is None:
            return 0
        found, _total = await self._store.cycles(
            tenant_id,
            q="",
            statuses=("confirmed",),
            enrolment_id=None,
            contact_id=None,
            due_from=None,
            due_to=None,
            limit=MAX_PAGE,
            offset=0,
        )
        placed = 0
        for cycle in found:
            if cycle.order_id is not None or cycle.confirmed_at is None or cycle.review_reason:
                continue
            locked = await self._locked_cycle(tenant_id, cycle.id)
            program = await self.program(tenant_id, locked.program_id)
            enrolment = await self.enrolment(tenant_id, locked.enrolment_id)
            if enrolment.status != "active":
                continue
            after = await self._place(locked, program, enrolment, None)
            placed += 1 if after.order_id is not None else 0
        return placed

    async def _answerable(self, tenant_id: UUID, cycle_id: UUID) -> Cycle:
        cycle = await self._locked_cycle(tenant_id, cycle_id)
        if cycle.status not in ANSWERABLE:
            raise ConflictError(f"a cycle that is {cycle.status.replace('_', ' ')} is closed")
        return cycle

    async def decline(
        self,
        tenant_id: UUID,
        cycle_id: UUID,
        *,
        by: UUID | None,
        reason: str = "",
        origin: Origin = "person",
    ) -> Cycle:
        """The contact does not want supplies this time: each item is asked about again
        a full schedule from today."""
        cycle = await self._answerable(tenant_id, cycle_id)
        program = await self.program(tenant_id, cycle.program_id)
        today = await self.today(tenant_id, cycle.branch_id)
        closed = await self._move_cycle(
            cycle, "declined", origin=origin, by=by, reason=clean_reason(reason, needed=False)
        )
        await self._after_cycle(
            closed,
            program,
            next_on=lambda i: max(i.due_on, today) + timedelta(days=self._every(program, i.code)),
        )
        return closed

    async def not_now(
        self,
        tenant_id: UUID,
        cycle_id: UUID,
        *,
        by: UUID | None,
        day: date | None = None,
        reason: str = "",
        origin: Origin = "person",
    ) -> Cycle:
        """Not now: asked again on the day the contact named, else after the program's
        days for not now. Never earlier than allowed."""
        cycle = await self._answerable(tenant_id, cycle_id)
        program = await self.program(tenant_id, cycle.program_id)
        today = await self.today(tenant_id, cycle.branch_id)
        if day is not None and not today < day <= today + timedelta(days=365):
            raise ValidationError("the day is after today and within a year")
        again = day or today + timedelta(days=program.not_now_days)
        closed = await self._move_cycle(
            cycle,
            "not_now",
            origin=origin,
            by=by,
            reason=clean_reason(reason, needed=False),
            changed=replace(cycle, next_on=again),
        )
        await self._after_cycle(closed, program, next_on=lambda i: max(again, i.due_on))
        return closed

    async def cancel(self, tenant_id: UUID, cycle_id: UUID, *, by: UUID, reason: str) -> Cycle:
        """A person cancels a cycle that made no order. Its items are asked about again
        when they are next due."""
        cycle = await self._locked_cycle(tenant_id, cycle_id)
        return await self._move_cycle(
            cycle, "cancelled", origin="person", by=by, reason=clean_reason(reason, needed=True)
        )

    # ---- the order's detail before it is made (`domain/detail.py`) -----------------------

    async def set_detail(
        self,
        tenant_id: UUID,
        cycle_id: UUID,
        *,
        owner_id: UUID | None,
        assignee_id: UUID | None,
        detail: OrderDetail,
    ) -> Cycle:
        """A person sets the owner, the assignee and the order's detail of a cycle still in
        hand. Once the order is made, they are changed on the order."""
        cycle = await self._locked_cycle(tenant_id, cycle_id)
        if cycle.status not in LIVE:
            raise ConflictError(
                "the cycle is closed; change the order it made, or the next cycle, instead"
            )
        changed = replace(
            cycle,
            owner_id=owner_id,
            assignee_id=assignee_id,
            detail=clean_detail(detail, [i.code for i in cycle.items]),
            updated_at=self._now(),
        )
        await self._store.save_cycle(changed)
        return changed

    async def add_item(
        self, tenant_id: UUID, cycle_id: UUID, *, code: str, label: str, quantity: int
    ) -> Cycle:
        """A person adds a product to a cycle not yet answered (the old "Add Product")."""
        cycle = await self._locked_cycle(tenant_id, cycle_id)
        if cycle.status not in ANSWERABLE:
            raise ConflictError("products are added before the patient's answer is recorded")
        today = await self.today(tenant_id, cycle.branch_id)
        changed = replace(
            cycle,
            items=added_item(cycle.items, code, label, quantity, today),
            updated_at=self._now(),
        )
        await self._store.save_cycle(changed)
        return changed

    # ---- question sets and answers ------------------------------------------------------

    def _question_store(self) -> QuestionStore:
        if self._questions is None:
            raise ServiceUnavailableError("question sets are not set up")
        return self._questions

    async def question_sets(
        self, tenant_id: UUID, *, active_only: bool = False
    ) -> list[QuestionSet]:
        if self._questions is None:
            return []
        return await self._questions.question_sets(tenant_id, active_only=active_only)

    async def question_set(self, tenant_id: UUID, set_id: UUID) -> QuestionSet:
        found = await self._question_store().get_question_set(tenant_id, set_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that question set is not in your records")
        return found

    async def save_question_set(
        self,
        tenant_id: UUID,
        by: UUID,
        draft: QuestionSet,
        *,
        set_id: UUID | None = None,
    ) -> QuestionSet:
        """Add a question set, or change one. A change applies to the questions asked from
        now; answers already given keep the question as it was asked."""
        store = self._question_store()
        now = self._now()
        if set_id is None:
            made = check_question_set(
                replace(
                    draft,
                    id=self._new_id(),
                    tenant_id=tenant_id,
                    created_at=now,
                    updated_at=now,
                    created_by=by,
                    updated_by=by,
                )
            )
            await store.add_question_set(made)
            return made
        found = await self.question_set(tenant_id, set_id)
        changed = check_question_set(
            replace(
                found,
                name=draft.name,
                questions=draft.questions,
                codes=draft.codes,
                payer_id=draft.payer_id,
                active=draft.active,
                updated_at=now,
                updated_by=by,
            )
        )
        await store.save_question_set(changed)
        return changed

    async def _payer(self, cycle: Cycle) -> str:
        if self._coverage is None:
            return ""
        today = await self.today(cycle.tenant_id, cycle.branch_id)
        return (await self._coverage.policy(cycle.tenant_id, cycle.contact_id, today)).payer_id

    async def order_type_of(self, cycle: Cycle) -> str:
        """The order type of the order the cycle makes: the program's, else the original
        order's."""
        program = await self.program(cycle.tenant_id, cycle.program_id)
        if program.order_type:
            return program.order_type
        enrolment = await self.enrolment(cycle.tenant_id, cycle.enrolment_id)
        if enrolment.order_id is None:
            return ""
        original = await self._orders.original(cycle.tenant_id, enrolment.order_id)
        return original.order_type if original is not None else ""

    async def _cycle_questions(self, cycle: Cycle) -> CycleQuestions:
        if self._questions is None:
            return CycleQuestions(sets=(), answers=(), next=None)
        payer = await self._payer(cycle)
        order_type = await self.order_type_of(cycle)
        codes = [i.code for i in cycle.items]
        sets = tuple(
            found
            for found in await self._questions.question_sets(cycle.tenant_id, active_only=True)
            if applies(found, codes, payer, order_type)
        )
        answers = tuple(await self._questions.answers(cycle.tenant_id, cycle.id))
        by_key = {(a.question_set_id, a.question_key): a for a in answers}
        return CycleQuestions(sets=sets, answers=answers, next=pending(sets, by_key))

    async def cycle_questions(self, tenant_id: UUID, cycle_id: UUID) -> CycleQuestions:
        """The questions asked of this cycle, its answers, and the next one to answer.

        This is also the hook for the contact's step-by-step confirmation on a secure link
        (a later step): the link shows `next`, records each answer with `answer` (by
        "contact", with the link as the reference) and ends with `confirm`."""
        return await self._cycle_questions(await self.cycle(tenant_id, cycle_id))

    async def _record_answer(
        self,
        cycle: Cycle,
        sets: Sequence[QuestionSet],
        set_id: UUID,
        key: str,
        value: str,
        *,
        by: AnsweredBy,
        by_user: UUID | None,
        reference: str,
    ) -> Answer:
        found = next((s for s in sets if s.id == set_id), None)
        question = found.question(key) if found is not None else None
        if found is None or question is None:
            raise ValidationError("that question is not asked of this cycle")
        answer = clean_answer(question, value)
        kept = Answer(
            id=self._new_id(),
            tenant_id=cycle.tenant_id,
            cycle_id=cycle.id,
            question_set_id=found.id,
            question_key=question.key,
            question=question.text,
            answer=answer,
            effect=effect_of(question, answer),
            answered_by=by,
            answered_at=self._now(),
            item_code=question.item_code,
            by_user=by_user,
            reference=" ".join(reference.split())[:200],
        )
        await self._question_store().save_answer(kept)
        return kept

    async def answer(
        self,
        tenant_id: UUID,
        cycle_id: UUID,
        *,
        set_id: UUID,
        key: str,
        value: str,
        by: AnsweredBy,
        by_user: UUID | None,
        reference: str = "",
    ) -> CycleQuestions:
        """Record one answer on a cycle still open: a staff member's, or the contact's own
        (a text reply now; the secure link later). Returns what is still to answer."""
        if by == "person" and by_user is None:
            raise ValidationError("a staff member's answer names the staff member")
        cycle = await self._answerable(tenant_id, cycle_id)
        asked = await self._cycle_questions(cycle)
        await self._record_answer(
            cycle, asked.sets, set_id, key, value, by=by, by_user=by_user, reference=reference
        )
        return await self._cycle_questions(cycle)

    # ---- a contact's text reply (passed on by messaging) --------------------------------

    async def text_reply(
        self, tenant_id: UUID, cycle_id: UUID, *, asks: str, text: str, reference: str
    ) -> TextOutcome:
        """The contact answered the ask or a question by text. 1 sends the usual supplies
        once every question is answered, 2 waits, 3 needs nothing this time; a question's
        answer is recorded and the next one asked. A reply that is not understood is
        passed to a person; a cycle already closed is left as it is."""
        cycle = await self._locked_cycle(tenant_id, cycle_id)
        if cycle.status not in ANSWERABLE:
            return TextOutcome("closed")
        why = "the contact replied by text"
        if asks == ASK:
            said = ask_reply(text)
            if said is None:
                return await self._unclear(cycle)
            if said == "not_now":
                await self.not_now(tenant_id, cycle.id, by=None, reason=why, origin="contact")
                return TextOutcome("not_now")
            if said == "none":
                await self.decline(tenant_id, cycle.id, by=None, reason=why, origin="contact")
                return TextOutcome("declined")
            return await self._after_answers(cycle, reference)
        named = asked_question(asks)
        if named is None:
            return await self._unclear(cycle)
        set_id, key = named
        asked = await self._cycle_questions(cycle)
        found = next((s for s in asked.sets if s.id == set_id), None)
        question = found.question(key) if found is not None else None
        if question is None:
            return await self._after_answers(cycle, reference)
        try:
            await self._record_answer(
                cycle,
                asked.sets,
                set_id,
                key,
                text,
                by="contact",
                by_user=None,
                reference=reference,
            )
        except ValidationError:
            return TextOutcome("question", question, set_id)
        return await self._after_answers(cycle, reference)

    async def _unclear(self, cycle: Cycle) -> TextOutcome:
        if self._queue is not None:
            await self._queue.raise_item(
                cycle,
                REPLY_UNCLEAR,
                "The contact replied by text but not with one of the choices: read the reply",
            )
        return TextOutcome("not_understood")

    async def _after_answers(self, cycle: Cycle, reference: str) -> TextOutcome:
        asked = await self._cycle_questions(cycle)
        if asked.next is not None:
            found, question = asked.next
            return TextOutcome("question", question, found.id)
        done = await self.confirm(
            cycle.tenant_id,
            cycle.id,
            Confirmation(
                by="contact",
                quantities=tuple((i.code, i.quantity) for i in cycle.items),
                reference=f"text reply {reference}".strip(),
            ),
            by=None,
        )
        return TextOutcome("confirmed" if done.order_id is not None else "held")

    # ---- many at once -------------------------------------------------------------------

    async def enrol_many(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        program_id: UUID,
        contact_ids: Sequence[UUID],
        codes: Sequence[str] = (),
    ) -> list[BulkResult]:
        """Enrol each contact in the program; one that cannot be enrolled (already in it,
        merged, not on file) says why and the rest go on."""
        unique = list(dict.fromkeys(contact_ids))
        if not unique:
            raise ValidationError("choose at least one contact")
        if len(unique) > MAX_BULK:
            raise ValidationError(f"enrol at most {MAX_BULK} contacts at once")
        await self.program(tenant_id, program_id)
        results: list[BulkResult] = []
        for contact_id in unique:
            try:
                made = await self.enrol(
                    tenant_id, by, program_id=program_id, contact_id=contact_id, codes=codes
                )
            except (ValidationError, ConflictError) as error:
                results.append(BulkResult(contact_id, problem=str(error)))
                continue
            results.append(BulkResult(contact_id, done=made.id))
        return results

    async def move_many(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        enrolment_ids: Sequence[UUID],
        to: EnrolmentStatus,
        reason: str,
    ) -> list[BulkResult]:
        """Pause, stop or resume each enrolment, with one reason and a history line each."""
        unique = list(dict.fromkeys(enrolment_ids))
        if not unique:
            raise ValidationError("choose at least one enrolment")
        if len(unique) > MAX_BULK:
            raise ValidationError(f"change at most {MAX_BULK} enrolments at once")
        results: list[BulkResult] = []
        for enrolment_id in unique:
            try:
                moved = await self.move_enrolment(tenant_id, enrolment_id, to, by=by, reason=reason)
            except (ValidationError, ConflictError, NotFoundError) as error:
                results.append(BulkResult(enrolment_id, problem=str(error)))
                continue
            results.append(BulkResult(enrolment_id, done=moved.id))
        return results

    async def summary(self, tenant_id: UUID) -> ResupplyCounts:
        """The counts the resupply screens show at the top."""
        return await self._store.counts(tenant_id, await self.today(tenant_id, None))

    # ---- the primary mask and tubing ----------------------------------------------------

    async def set_primary(
        self,
        tenant_id: UUID,
        by: UUID,
        enrolment_id: UUID,
        role: PrimaryRole,
        *,
        code: str,
        product: str = "",
        size: str = "",
        reason: str = "",
    ) -> Enrolment:
        """A person sets (or, with no code, clears) the contact's current mask or tubing.
        From the next cycle, only that item of the role is asked about and ordered, with
        its product and size. A cycle already open keeps its items. Each change is kept."""
        enrolment = await self._locked_enrolment(tenant_id, enrolment_id)
        if enrolment.status == "stopped":
            raise ConflictError("the enrolment is stopped")
        program = await self.program(tenant_id, enrolment.program_id)
        before = enrolment.primary_of(role)
        now = self._now()
        after: PrimaryLine | None = None
        if code.strip():
            after = replace(
                clean_primary(
                    role,
                    code,
                    product=product,
                    size=size,
                    items=program.items,
                    codes=enrolment.codes,
                ),
                set_at=now,
                set_by=by,
            )
        if before is None and after is None:
            raise ValidationError("there is no primary to clear")
        if (
            before is not None
            and after is not None
            and (before.code, before.product, before.size)
            == (after.code, after.product, after.size)
        ):
            return enrolment
        cleaned = clean_reason(reason, needed=False)
        await self._store.save_primary(tenant_id, enrolment.id, role, after)
        await self._store.add_primary_change(
            PrimaryChange(
                id=self._new_id(),
                tenant_id=tenant_id,
                enrolment_id=enrolment.id,
                role=role,
                at=now,
                before=before,
                after=after,
                by_user=by,
                reason=cleaned,
            )
        )
        primary = tuple(line for line in enrolment.primary if line.role != role)
        changed = replace(
            enrolment,
            primary=(*primary, after) if after is not None else primary,
            updated_at=now,
            updated_by=by,
        )
        await self._store.save_enrolment(changed)
        return await self._refresh(changed, program)

    async def primary_history(self, tenant_id: UUID, enrolment_id: UUID) -> list[PrimaryChange]:
        await self.enrolment(tenant_id, enrolment_id)
        return await self._store.primary_changes(tenant_id, enrolment_id)

    # ---- an audience from a filter ------------------------------------------------------

    async def _policy_payer(self, tenant_id: UUID, contact_id: UUID, today: date) -> str:
        if self._coverage is None:
            return ""
        return (await self._coverage.policy(tenant_id, contact_id, today)).payer_id

    async def audience(self, tenant_id: UUID, where: EnrolmentFilter) -> Audience:
        """The enrolments the filter matches now. Nothing is changed."""
        if (
            where.due_from is not None
            and where.due_to is not None
            and where.due_to < where.due_from
        ):
            raise ValidationError("the end of the dates is before their start")
        cleaned = replace(
            where,
            q=" ".join(where.q.split())[:80],
            code=clean_code(where.code) if where.code.strip() else "",
            payer_id=" ".join(where.payer_id.split())[:80],
        )
        found = await self._store.matching(tenant_id, cleaned, limit=MAX_AUDIENCE * 5 + 1)
        if cleaned.payer_id:
            today = await self.today(tenant_id, None)
            payers: dict[UUID, str] = {}
            kept: list[Enrolment] = []
            for enrolment in found:
                if enrolment.contact_id not in payers:
                    payers[enrolment.contact_id] = await self._policy_payer(
                        tenant_id, enrolment.contact_id, today
                    )
                if payers[enrolment.contact_id] == cleaned.payer_id:
                    kept.append(enrolment)
            found = kept
        return Audience(enrolments=tuple(found[:MAX_AUDIENCE]), too_many=len(found) > MAX_AUDIENCE)

    async def _confirmed_audience(
        self, tenant_id: UUID, where: EnrolmentFilter, expected: int
    ) -> Audience:
        """The audience, when it is still the one the person looked at."""
        found = await self.audience(tenant_id, where)
        if found.too_many:
            raise ValidationError(f"more than {MAX_AUDIENCE} enrolments match; narrow the filter")
        if found.count != expected:
            raise ConflictError(
                f"the filter now matches {found.count}, not {expected}; look at the count again"
            )
        if not found.count:
            raise ValidationError("no enrolment matches the filter")
        return found

    async def move_audience(
        self,
        tenant_id: UUID,
        by: UUID,
        where: EnrolmentFilter,
        *,
        to: EnrolmentStatus,
        reason: str,
        expected: int,
    ) -> list[BulkResult]:
        """Pause, stop or resume every enrolment the filter matches, after a person saw how
        many (`expected`). Each gets its own history line; one that cannot move says why."""
        found = await self._confirmed_audience(tenant_id, where, expected)
        results: list[BulkResult] = []
        for enrolment in found.enrolments:
            try:
                moved = await self.move_enrolment(tenant_id, enrolment.id, to, by=by, reason=reason)
            except (ValidationError, ConflictError, NotFoundError) as error:
                results.append(BulkResult(enrolment.id, problem=str(error)))
                continue
            results.append(BulkResult(enrolment.id, done=moved.id))
        return results

    async def broadcast_audience(
        self,
        tenant_id: UUID,
        by: UUID,
        where: EnrolmentFilter,
        *,
        name: str,
        body: str,
        purpose: str,
        expected: int,
    ) -> tuple[UUID, int]:
        """A draft broadcast in messaging to the contacts of the enrolments the filter
        matches. A second person approves it there before anything goes. Returns the
        draft's id and how many contacts it names."""
        if self._broadcasts is None:
            raise ServiceUnavailableError("broadcasts are not set up")
        found = await self._confirmed_audience(tenant_id, where, expected)
        contacts = found.contact_ids
        made = await self._broadcasts.draft(
            tenant_id, by=by, name=name, body=body, purpose=purpose, contact_ids=contacts
        )
        return made, len(contacts)

    async def enrol_audience(
        self, tenant_id: UUID, program_id: UUID, where: CandidateFilter
    ) -> EnrolAudience:
        """The contacts with a fitting order who are not in the program yet. Nothing is
        changed."""
        if self._candidates is None:
            raise ServiceUnavailableError("enrolling from a filter is not set up")
        await self.program(tenant_id, program_id)
        if (
            where.ordered_from is not None
            and where.ordered_to is not None
            and where.ordered_to < where.ordered_from
        ):
            raise ValidationError("the end of the dates is before their start")
        cleaned = replace(
            where,
            order_type="".join(where.order_type.split()).upper()[:40],
            code=clean_code(where.code) if where.code.strip() else "",
            payer_id=" ".join(where.payer_id.split())[:80],
        )
        found = await self._candidates.candidates(tenant_id, cleaned, limit=MAX_AUDIENCE * 5 + 1)
        today = await self.today(tenant_id, None)
        kept: list[Candidate] = []
        already = 0
        for candidate in found:
            mine, _count = await self._store.enrolments(
                tenant_id,
                q="",
                statuses=("active", "paused"),
                program_id=program_id,
                contact_id=candidate.contact_id,
                due_from=None,
                due_to=None,
                limit=1,
                offset=0,
            )
            if mine:
                already += 1
                continue
            if cleaned.payer_id and (
                await self._policy_payer(tenant_id, candidate.contact_id, today) != cleaned.payer_id
            ):
                continue
            kept.append(candidate)
        return EnrolAudience(
            candidates=tuple(kept[:MAX_AUDIENCE]),
            already=already,
            too_many=len(kept) > MAX_AUDIENCE,
        )

    async def enrol_matching(
        self,
        tenant_id: UUID,
        by: UUID,
        program_id: UUID,
        where: CandidateFilter,
        *,
        expected: int,
        codes: Sequence[str] = (),
    ) -> list[BulkResult]:
        """Enrol every contact the filter matches, each with the order that fits, after a
        person saw how many (`expected`)."""
        found = await self.enrol_audience(tenant_id, program_id, where)
        if found.too_many:
            raise ValidationError(f"more than {MAX_AUDIENCE} contacts match; narrow the filter")
        if found.count != expected:
            raise ConflictError(
                f"the filter now matches {found.count}, not {expected}; look at the count again"
            )
        if not found.count:
            raise ValidationError("no contact to enrol matches the filter")
        results: list[BulkResult] = []
        for candidate in found.candidates:
            try:
                made = await self.enrol(
                    tenant_id,
                    by,
                    program_id=program_id,
                    contact_id=candidate.contact_id,
                    order_id=candidate.order_id,
                    codes=codes,
                    branch_id=candidate.branch_id,
                )
            except (ValidationError, ConflictError) as error:
                results.append(BulkResult(candidate.contact_id, problem=str(error)))
                continue
            results.append(BulkResult(candidate.contact_id, done=made.id))
        return results

    # ---- the contact's own answer by secure link ----------------------------------------

    def _link_service(self) -> Links:
        if self._links is None:
            raise ServiceUnavailableError("answering by link is not set up")
        return self._links

    async def _link(
        self, tenant_id: UUID, token: str, *, count: bool = False
    ) -> tuple[OpenedLink, Cycle | None]:
        """The link and, while it works and its cycle may still be answered, the cycle."""
        opened = await self._link_service().open(tenant_id, token, count=count)
        if opened.state != "open":
            return opened, None
        cycle = await self._store.get_cycle(tenant_id, opened.record_id)
        if cycle is None or cycle.tenant_id != tenant_id or cycle.contact_id != opened.contact_id:
            raise NotFoundError("this link is not valid")
        if cycle.status not in ANSWERABLE:
            return opened, None
        return opened, cycle

    async def _page(self, opened: OpenedLink, cycle: Cycle | None) -> LinkPage:
        if opened.state != "open":
            return LinkPage(state=opened.state, message=opened.message)
        if cycle is None:
            return LinkPage(state="answered", message=ANSWERED)
        today = await self.today(cycle.tenant_id, cycle.branch_id)
        return LinkPage(
            state="open",
            cycle=cycle,
            questions=await self._cycle_questions(cycle),
            link_id=opened.link_id,
            max_day=today + timedelta(days=365),
        )

    async def link_page(self, tenant_id: UUID, token: str) -> LinkPage:
        """The page a contact's link opens (counted as an opening)."""
        opened, cycle = await self._link(tenant_id, token, count=True)
        return await self._page(opened, cycle)

    async def _open_cycle_of(self, tenant_id: UUID, token: str) -> tuple[OpenedLink, Cycle]:
        opened, cycle = await self._link(tenant_id, token)
        if opened.state != "open":
            raise ConflictError(opened.message or "this link no longer works")
        if cycle is None:
            raise ConflictError(ANSWERED)
        return opened, cycle

    @staticmethod
    def _by_link(opened: OpenedLink) -> str:
        return f"secure link {opened.link_id}"

    async def link_answer(
        self, tenant_id: UUID, token: str, *, set_id: UUID, key: str, value: str
    ) -> LinkPage:
        """The contact answers one question on their link."""
        opened, cycle = await self._open_cycle_of(tenant_id, token)
        await self.answer(
            tenant_id,
            cycle.id,
            set_id=set_id,
            key=key,
            value=value,
            by="contact",
            by_user=None,
            reference=self._by_link(opened),
        )
        return await self._page(opened, await self.cycle(tenant_id, cycle.id))

    async def link_confirm(
        self,
        tenant_id: UUID,
        token: str,
        *,
        quantities: Sequence[tuple[str, int]],
        address_changed: bool = False,
        new_address: str = "",
        insurance_changed: bool = False,
        insurance_note: str = "",
    ) -> LinkOutcome:
        """The contact confirms what they need on their link; the order is made as for any
        recorded confirmation (or waits for a person). The link is then used."""
        opened, cycle = await self._open_cycle_of(tenant_id, token)
        done = await self.confirm(
            tenant_id,
            cycle.id,
            Confirmation(
                by="contact",
                quantities=tuple(quantities),
                address_changed=address_changed,
                new_address=new_address,
                insurance_changed=insurance_changed,
                insurance_note=insurance_note,
                reference=self._by_link(opened),
            ),
            by=None,
        )
        await self._link_service().use(tenant_id, opened.link_id)
        return "confirmed" if done.order_id is not None else "held"

    async def link_not_now(self, tenant_id: UUID, token: str, *, day: date | None) -> LinkOutcome:
        opened, cycle = await self._open_cycle_of(tenant_id, token)
        await self.not_now(
            tenant_id,
            cycle.id,
            by=None,
            day=day,
            reason="the contact answered on their link",
            origin="contact",
        )
        await self._link_service().use(tenant_id, opened.link_id)
        return "not_now"

    async def link_decline(self, tenant_id: UUID, token: str) -> LinkOutcome:
        opened, cycle = await self._open_cycle_of(tenant_id, token)
        await self.decline(
            tenant_id,
            cycle.id,
            by=None,
            reason="the contact answered on their link",
            origin="contact",
        )
        await self._link_service().use(tenant_id, opened.link_id)
        return "declined"

    # ---- the job -----------------------------------------------------------------------

    async def _ask(
        self, cycle: Cycle, program: Program, *, approved: AskDecision | None = None
    ) -> Cycle:
        attempt = cycle.attempts + 1
        decision = approved
        if decision is None and self._employee is not None:
            decision = await self._employee.before_ask(cycle, program, attempt)
            if not decision.send:
                # Held by the employee (Shadow, waiting for a person, not allowed): the
                # cycle is left as it is.
                return cycle
        channel = decision.channel if decision is not None else ""
        now = self._now()
        if cycle.status == "open":
            asked = await self._move_cycle(
                cycle,
                "asking",
                origin="system",
                changed=replace(cycle, attempts=attempt, last_attempt_at=now),
            )
        else:
            asked = replace(cycle, attempts=attempt, last_attempt_at=now, updated_at=now)
            await self._store.save_cycle(asked)
        if self._outreach is not None:
            link = ""
            if self._links is not None:
                link = await self._links.issue(
                    asked.tenant_id,
                    contact_id=asked.contact_id,
                    cycle_id=asked.id,
                    days=link_days(program),
                )
            if channel:
                await self._outreach.ask(asked, program, attempt, link, channel)
            else:
                await self._outreach.ask(asked, program, attempt, link)
        return asked

    async def ask_approved(self, tenant_id: UUID, cycle_id: UUID, channel: str) -> Cycle:
        """An ask a person approved (the resupply employee at Suggest): sent now on that
        channel, as the cycle's next ask."""
        cycle = await self._locked_cycle(tenant_id, cycle_id)
        if cycle.status not in ("open", "asking"):
            raise ConflictError(f"a cycle that is {cycle.status.replace('_', ' ')} is not asked")
        if self._outreach is None:
            raise ServiceUnavailableError("asking the contact is not set up")
        program = await self.program(tenant_id, cycle.program_id)
        return await self._ask(cycle, program, approved=AskDecision(send=True, channel=channel))

    async def _escalate(self, cycle: Cycle, summary: str, *, kind: str = "no_answer") -> Cycle:
        escalated = await self._move_cycle(
            cycle,
            "escalated",
            origin="system",
            reason=summary,
            changed=replace(cycle, escalated_at=self._now()),
        )
        if self._queue is not None:
            await self._queue.raise_item(escalated, NO_ANSWER, summary)
        if self._employee is not None:
            await self._employee.noted(escalated, kind)
        return escalated

    async def _stop_if_gone(self, enrolment: Enrolment) -> bool:
        if self._equipment is None or enrolment.order_id is None:
            return False
        reason = await self._equipment.ended(enrolment.tenant_id, enrolment.order_id)
        if not reason:
            return False
        await self.move_enrolment(
            enrolment.tenant_id, enrolment.id, "stopped", by=None, reason=reason, origin="system"
        )
        return True

    async def equipment_ended(self, tenant_id: UUID, order_id: UUID, reason: str) -> int:
        """The equipment of an order came back or its rental ended: every enrolment on the
        order stops, and its live cycle is cancelled. Returns how many stopped."""
        stopped = 0
        for enrolment in await self._store.of_order(tenant_id, order_id):
            if enrolment.status != "stopped":
                await self.move_enrolment(
                    tenant_id,
                    enrolment.id,
                    "stopped",
                    by=None,
                    reason=clean_reason(reason, needed=True),
                    origin="system",
                )
                stopped += 1
        return stopped

    async def _ask_held(
        self, tenant_id: UUID, program_of: Callable[[UUID], Awaitable[Program]]
    ) -> int:
        asked = 0
        found, _ = await self._store.cycles(
            tenant_id,
            q="",
            statuses=("open",),
            enrolment_id=None,
            contact_id=None,
            due_from=None,
            due_to=None,
            limit=MAX_BULK,
            offset=0,
        )
        for cycle in found:
            if cycle.attempts or cycle.source != "person":
                continue
            program = await program_of(cycle.program_id)
            if not program.active:
                continue
            state = await self._contacts.state(tenant_id, cycle.contact_id)
            if not state.found or not state.active or state.merged or state.do_not_contact:
                continue
            locked = await self._locked_cycle(tenant_id, cycle.id)
            if locked.status != "open" or locked.attempts:
                continue
            after = await self._ask(locked, program)
            asked += 1 if after.attempts else 0
        return asked

    async def run(self, tenant_id: UUID) -> int:
        """One pass: stop enrolments whose equipment is gone, open a cycle for each active
        enrolment with items due (skipping a contact who may not be asked), ask again
        when the gap has passed, and tell a person after the last ask. Returns how many
        cycles were opened, asked or escalated."""
        handled = 0
        programs: dict[UUID, Program] = {}

        async def program_of(program_id: UUID) -> Program:
            if program_id not in programs:
                programs[program_id] = await self.program(tenant_id, program_id)
            return programs[program_id]

        for enrolment in await self._store.active_enrolments(tenant_id):
            if await self._stop_if_gone(enrolment):
                continue
            if enrolment.status != "active":
                continue
            if await self._store.live_cycle(tenant_id, enrolment.id) is not None:
                continue
            state = await self._contacts.state(tenant_id, enrolment.contact_id)
            if not state.found or not state.active or state.merged or state.do_not_contact:
                continue
            program = await program_of(enrolment.program_id)
            view = await self._due(
                enrolment, program, await self.today(tenant_id, enrolment.branch_id)
            )
            upcoming = next_due(view.items)
            if upcoming != enrolment.next_due_on:
                enrolment = replace(enrolment, next_due_on=upcoming)
                await self._store.save_enrolment(enrolment)
            if view.held:
                continue
            due = due_now(view.items, view.today, program.lead_days)
            if not due:
                continue
            cycle = await self._open_cycle(enrolment, program, due)
            handled += 1
            await self._ask(cycle, program)
        if self._employee is not None and self._outreach is not None:
            # Cycles the employee held before their first ask are looked at again: the
            # level, the outbound switch or the contact's permission may have changed.
            handled += await self._ask_held(tenant_id, program_of)
        # Orders held by the coverage check are checked again.
        handled += await self._release_held(tenant_id)
        for cycle in await self._store.asking(tenant_id):
            program = await program_of(cycle.program_id)
            if not program.active:
                continue
            state = await self._contacts.state(tenant_id, cycle.contact_id)
            if not state.found or not state.active or state.merged or state.do_not_contact:
                await self._escalate(
                    await self._locked_cycle(tenant_id, cycle.id),
                    "The contact may not be asked now; ask them yourself or close the cycle",
                    kind="handed_off",
                )
                handled += 1
                continue
            gap = timedelta(days=program.attempt_gap_days)
            waited = cycle.last_attempt_at is None or self._now() - cycle.last_attempt_at >= gap
            if not waited:
                continue
            locked = await self._locked_cycle(tenant_id, cycle.id)
            if locked.attempts < program.attempts and self._outreach is not None:
                await self._ask(locked, program)
            else:
                asked = locked.attempts
                await self._escalate(
                    locked,
                    f"No answer after {asked} ask{'s' if asked != 1 else ''}: ask the contact"
                    " what they need",
                )
            handled += 1
        return handled
