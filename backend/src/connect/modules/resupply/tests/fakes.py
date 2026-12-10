"""In-memory stand-ins for resupply's store and the modules around it. Invented data."""

from __future__ import annotations

import builtins
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from uuid import UUID, uuid4

from connect.modules.resupply.application.ports import (
    Candidate,
    CandidateFilter,
    ContactState,
    DraftOrder,
    EnrolmentFilter,
    OpenedLink,
    OriginalOrder,
    PolicyState,
    ResupplyCounts,
)
from connect.modules.resupply.domain.cycles import LIVE, Cycle, CycleMove, CycleStatus
from connect.modules.resupply.domain.enrolments import Enrolment, EnrolmentMove, EnrolmentStatus
from connect.modules.resupply.domain.primary import PrimaryChange, PrimaryLine, PrimaryRole
from connect.modules.resupply.domain.programs import PayerSchedule, Program
from connect.modules.resupply.domain.questions import Answer, QuestionSet
from connect.platform.common.errors import ConflictError, NotFoundError


class MemoryResupplyStore:
    def __init__(self) -> None:
        self.programs_by_id: dict[UUID, Program] = {}
        self.enrolments_by_id: dict[UUID, Enrolment] = {}
        self.cycles_by_id: dict[UUID, Cycle] = {}
        self.enrolment_lines: list[EnrolmentMove] = []
        self.cycle_lines: list[CycleMove] = []
        self.primary_lines: list[PrimaryChange] = []

    async def add_program(self, program: Program) -> None:
        self.programs_by_id[program.id] = program

    async def get_program(self, tenant_id: UUID, program_id: UUID) -> Program | None:
        found = self.programs_by_id.get(program_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_program(self, program: Program) -> None:
        self.programs_by_id[program.id] = program

    async def programs(
        self, tenant_id: UUID, *, q: str, active_only: bool, limit: int, offset: int
    ) -> tuple[builtins.list[Program], int]:
        found = [
            p
            for p in self.programs_by_id.values()
            if p.tenant_id == tenant_id
            and (p.active or not active_only)
            and (
                not q
                or q.lower() in p.name.lower()
                or any(q.lower() in (i.code + i.label).lower() for i in p.items)
            )
        ]
        found.sort(key=lambda p: p.name)
        return found[offset : offset + limit], len(found)

    async def add_enrolment(self, enrolment: Enrolment) -> None:
        for other in self.enrolments_by_id.values():
            if (
                other.tenant_id == enrolment.tenant_id
                and other.program_id == enrolment.program_id
                and other.contact_id == enrolment.contact_id
                and other.status != "stopped"
            ):
                raise ConflictError("the contact is already enrolled in this program")
        self.enrolments_by_id[enrolment.id] = enrolment

    async def get_enrolment(self, tenant_id: UUID, enrolment_id: UUID) -> Enrolment | None:
        found = self.enrolments_by_id.get(enrolment_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def lock_enrolment(self, tenant_id: UUID, enrolment_id: UUID) -> Enrolment | None:
        return await self.get_enrolment(tenant_id, enrolment_id)

    async def save_enrolment(self, enrolment: Enrolment) -> None:
        self.enrolments_by_id[enrolment.id] = enrolment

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
        def fits(e: Enrolment) -> bool:
            program = self.programs_by_id.get(e.program_id)
            return (
                e.tenant_id == tenant_id
                and (not statuses or e.status in statuses)
                and (program_id is None or e.program_id == program_id)
                and (contact_id is None or e.contact_id == contact_id)
                and (due_from is None or (e.next_due_on is not None and e.next_due_on >= due_from))
                and (due_to is None or (e.next_due_on is not None and e.next_due_on <= due_to))
                and (
                    not q
                    or (program is not None and q.lower() in program.name.lower())
                    or any(q.upper() in c for c in e.codes)
                )
            )

        found = sorted(
            (e for e in self.enrolments_by_id.values() if fits(e)),
            key=lambda e: (e.next_due_on or date.max, e.created_at),
        )
        return found[offset : offset + limit], len(found)

    async def active_enrolments(self, tenant_id: UUID) -> builtins.list[Enrolment]:
        return [
            e
            for e in self.enrolments_by_id.values()
            if e.tenant_id == tenant_id and e.status in ("active", "paused")
        ]

    async def of_order(self, tenant_id: UUID, order_id: UUID) -> builtins.list[Enrolment]:
        return [
            e
            for e in self.enrolments_by_id.values()
            if e.tenant_id == tenant_id and e.order_id == order_id
        ]

    async def add_enrolment_move(self, move: EnrolmentMove) -> None:
        self.enrolment_lines.append(move)

    async def enrolment_moves(
        self, tenant_id: UUID, enrolment_id: UUID
    ) -> builtins.list[EnrolmentMove]:
        return [
            m
            for m in self.enrolment_lines
            if m.tenant_id == tenant_id and m.enrolment_id == enrolment_id
        ]

    async def add_cycle(self, cycle: Cycle) -> None:
        if any(
            c.enrolment_id == cycle.enrolment_id and c.status in LIVE
            for c in self.cycles_by_id.values()
        ):
            raise ConflictError("the enrolment already has a cycle in hand")
        self.cycles_by_id[cycle.id] = cycle

    async def get_cycle(self, tenant_id: UUID, cycle_id: UUID) -> Cycle | None:
        found = self.cycles_by_id.get(cycle_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def lock_cycle(self, tenant_id: UUID, cycle_id: UUID) -> Cycle | None:
        return await self.get_cycle(tenant_id, cycle_id)

    async def save_cycle(self, cycle: Cycle) -> None:
        self.cycles_by_id[cycle.id] = cycle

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
        def fits(c: Cycle) -> bool:
            program = self.programs_by_id.get(c.program_id)
            return (
                c.tenant_id == tenant_id
                and (not statuses or c.status in statuses)
                and (enrolment_id is None or c.enrolment_id == enrolment_id)
                and (contact_id is None or c.contact_id == contact_id)
                and (due_from is None or c.due_on >= due_from)
                and (due_to is None or c.due_on <= due_to)
                and (
                    not q
                    or (program is not None and q.lower() in program.name.lower())
                    or any(q.lower() in (i.code + i.label).lower() for i in c.items)
                )
            )

        found = sorted((c for c in self.cycles_by_id.values() if fits(c)), key=lambda c: c.due_on)
        return found[offset : offset + limit], len(found)

    async def live_cycle(self, tenant_id: UUID, enrolment_id: UUID) -> Cycle | None:
        return next(
            (
                c
                for c in self.cycles_by_id.values()
                if c.tenant_id == tenant_id and c.enrolment_id == enrolment_id and c.live
            ),
            None,
        )

    async def asking(self, tenant_id: UUID) -> builtins.list[Cycle]:
        return [
            c
            for c in self.cycles_by_id.values()
            if c.tenant_id == tenant_id and c.status in ("open", "asking")
        ]

    async def add_cycle_move(self, move: CycleMove) -> None:
        self.cycle_lines.append(move)

    async def cycle_moves(self, tenant_id: UUID, cycle_id: UUID) -> builtins.list[CycleMove]:
        return [m for m in self.cycle_lines if m.tenant_id == tenant_id and m.cycle_id == cycle_id]

    async def repoint_contact(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        for e in list(self.enrolments_by_id.values()):
            if e.tenant_id == tenant_id and e.contact_id == from_id:
                self.enrolments_by_id[e.id] = replace(e, contact_id=to_id)
        for c in list(self.cycles_by_id.values()):
            if c.tenant_id == tenant_id and c.contact_id == from_id:
                self.cycles_by_id[c.id] = replace(c, contact_id=to_id)

    async def counts(self, tenant_id: UUID, today: date) -> ResupplyCounts:
        cycles = [c for c in self.cycles_by_id.values() if c.tenant_id == tenant_id]
        enrolments = [e for e in self.enrolments_by_id.values() if e.tenant_id == tenant_id]

        def tally(values: list[str]) -> dict[str, int]:
            found: dict[str, int] = {}
            for value in values:
                found[value] = found.get(value, 0) + 1
            return found

        def due_by(days: int) -> int:
            end = today + timedelta(days=days)
            return sum(
                1
                for e in enrolments
                if e.status == "active" and e.next_due_on is not None and e.next_due_on <= end
            )

        waiting = [c for c in cycles if c.status == "confirmed" and c.order_id is None]
        return ResupplyCounts(
            cycles=tally([c.status for c in cycles]),
            enrolments=tally([e.status for e in enrolments]),
            due_week=due_by(7),
            due_month=due_by(30),
            waiting_order=len(waiting),
            review=sum(1 for c in waiting if c.review_reason),
        )

    async def save_primary(
        self, tenant_id: UUID, enrolment_id: UUID, role: PrimaryRole, line: PrimaryLine | None
    ) -> None:
        found = self.enrolments_by_id[enrolment_id]
        kept = tuple(p for p in found.primary if p.role != role)
        self.enrolments_by_id[enrolment_id] = replace(
            found, primary=(*kept, line) if line is not None else kept
        )

    async def add_primary_change(self, change: PrimaryChange) -> None:
        self.primary_lines.append(change)

    async def primary_changes(
        self, tenant_id: UUID, enrolment_id: UUID
    ) -> builtins.list[PrimaryChange]:
        return [
            c
            for c in self.primary_lines
            if c.tenant_id == tenant_id and c.enrolment_id == enrolment_id
        ]

    async def matching(
        self, tenant_id: UUID, where: EnrolmentFilter, *, limit: int
    ) -> builtins.list[Enrolment]:
        found, _total = await self.enrolments(
            tenant_id,
            q=where.q,
            statuses=where.statuses,
            program_id=where.program_id,
            contact_id=None,
            due_from=where.due_from,
            due_to=where.due_to,
            limit=100000,
            offset=0,
        )
        return [
            e
            for e in found
            if (where.branch_id is None or e.branch_id == where.branch_id)
            and (not where.code or where.code in e.codes)
        ][:limit]


class MemoryQuestionStore:
    def __init__(self) -> None:
        self.sets: dict[UUID, QuestionSet] = {}
        self.kept: dict[tuple[UUID, UUID, str], Answer] = {}

    async def question_sets(
        self, tenant_id: UUID, *, active_only: bool
    ) -> builtins.list[QuestionSet]:
        found = [
            s
            for s in self.sets.values()
            if s.tenant_id == tenant_id and (s.active or not active_only)
        ]
        return sorted(found, key=lambda s: s.name)

    async def get_question_set(self, tenant_id: UUID, set_id: UUID) -> QuestionSet | None:
        found = self.sets.get(set_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def add_question_set(self, found: QuestionSet) -> None:
        self.sets[found.id] = found

    async def save_question_set(self, found: QuestionSet) -> None:
        self.sets[found.id] = found

    async def answers(self, tenant_id: UUID, cycle_id: UUID) -> builtins.list[Answer]:
        found = [
            a for a in self.kept.values() if a.tenant_id == tenant_id and a.cycle_id == cycle_id
        ]
        return sorted(found, key=lambda a: a.answered_at)

    async def save_answer(self, answer: Answer) -> None:
        self.kept[(answer.cycle_id, answer.question_set_id, answer.question_key)] = answer


@dataclass
class KnownContacts:
    states: dict[UUID, ContactState] = field(default_factory=dict[UUID, ContactState])

    async def state(self, tenant_id: UUID, contact_id: UUID) -> ContactState:
        return self.states.get(contact_id, ContactState(found=False))


@dataclass
class MemoryOrders:
    originals: dict[UUID, OriginalOrder] = field(default_factory=dict[UUID, OriginalOrder])
    deliveries: dict[tuple[UUID, str], date] = field(default_factory=dict[tuple[UUID, str], date])
    """The last delivery of a code for a contact."""
    made: list[DraftOrder] = field(default_factory=list[DraftOrder])

    async def original(self, tenant_id: UUID, order_id: UUID) -> OriginalOrder | None:
        return self.originals.get(order_id)

    async def last_delivered(
        self, tenant_id: UUID, contact_id: UUID, codes: Sequence[str]
    ) -> dict[str, date]:
        return {c: d for (who, c), d in self.deliveries.items() if who == contact_id and c in codes}

    async def create(self, tenant_id: UUID, draft: DraftOrder) -> UUID:
        self.made.append(draft)
        return uuid4()


@dataclass
class FixedCoverage:
    state: PolicyState = field(default_factory=lambda: PolicyState(in_force=True, payer_id="P1"))

    async def policy(self, tenant_id: UUID, contact_id: UUID, day: date) -> PolicyState:
        return self.state


@dataclass
class FixedSchedules:
    by_payer: dict[tuple[str, str], PayerSchedule] = field(
        default_factory=dict[tuple[str, str], PayerSchedule]
    )

    async def schedules(
        self, tenant_id: UUID, payer_id: str, codes: Sequence[str], day: date
    ) -> Mapping[str, PayerSchedule]:
        return {c: s for (p, c), s in self.by_payer.items() if p == payer_id and c in codes}


@dataclass
class GoneEquipment:
    reasons: dict[UUID, str] = field(default_factory=dict[UUID, str])

    async def ended(self, tenant_id: UUID, order_id: UUID) -> str:
        return self.reasons.get(order_id, "")


@dataclass
class FixedBranches:
    zone: str = "America/Chicago"

    async def time_zone(self, tenant_id: UUID, branch_id: UUID | None) -> str:
        return self.zone


@dataclass
class SentAsks:
    asked: list[tuple[UUID, int]] = field(default_factory=list[tuple[UUID, int]])
    links: list[str] = field(default_factory=list[str])
    channels: list[str] = field(default_factory=list[str])

    async def ask(
        self, cycle: Cycle, program: Program, attempt: int, link: str = "", channel: str = ""
    ) -> bool:
        self.asked.append((cycle.id, attempt))
        self.links.append(link)
        self.channels.append(channel)
        return True


@dataclass
class MemoryLinks:
    """Links to cycles: the token is the key; a used link stops working."""

    issued: dict[str, tuple[UUID, UUID, UUID]] = field(
        default_factory=dict[str, tuple[UUID, UUID, UUID]]
    )
    """Token: the link, the cycle, the contact."""
    used: set[UUID] = field(default_factory=set[UUID])
    expired: set[str] = field(default_factory=set[str])
    days: list[int] = field(default_factory=list[int])
    opened: int = 0

    async def issue(self, tenant_id: UUID, *, contact_id: UUID, cycle_id: UUID, days: int) -> str:
        token = f"token-{len(self.issued) + 1:04d}-{uuid4().hex}"
        self.issued[token] = (uuid4(), cycle_id, contact_id)
        self.days.append(days)
        return f"https://example.test/p/resupply/{tenant_id}#t={token}"

    async def open(self, tenant_id: UUID, token: str, *, count: bool) -> OpenedLink:
        found = self.issued.get(token)
        if found is None:
            raise NotFoundError("this link is not valid")
        link_id, cycle_id, contact_id = found
        self.opened += 1 if count else 0
        state = "used" if link_id in self.used else "expired" if token in self.expired else "open"
        return OpenedLink(
            link_id=link_id,
            record_id=cycle_id,
            contact_id=contact_id,
            state=state,
            message="" if state == "open" else f"This link is {state}.",
        )

    async def use(self, tenant_id: UUID, link_id: UUID) -> None:
        self.used.add(link_id)

    def token_of(self, cycle_id: UUID) -> str:
        return next(t for t, (_l, c, _p) in self.issued.items() if c == cycle_id)


@dataclass
class DraftBroadcasts:
    drafts: list[tuple[str, tuple[UUID, ...]]] = field(
        default_factory=list[tuple[str, tuple[UUID, ...]]]
    )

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
        self.drafts.append((name, tuple(contact_ids)))
        return uuid4()


@dataclass
class FixedCandidates:
    lines: list[tuple[Candidate, str, str]] = field(
        default_factory=list[tuple[Candidate, str, str]]
    )
    """A candidate, the order type and a code of its order."""

    async def candidates(
        self, tenant_id: UUID, where: CandidateFilter, *, limit: int
    ) -> builtins.list[Candidate]:
        return [
            c
            for c, order_type, code in self.lines
            if (not where.order_type or where.order_type == order_type)
            and (not where.code or where.code == code)
            and (where.branch_id is None or where.branch_id == c.branch_id)
        ][:limit]


@dataclass
class RaisedItems:
    raised: list[tuple[UUID, str, str]] = field(default_factory=list[tuple[UUID, str, str]])

    async def raise_item(self, cycle: Cycle, kind: str, summary: str) -> None:
        self.raised.append((cycle.id, kind, summary))
