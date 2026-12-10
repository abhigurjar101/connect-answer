"""People's queues, filing on an existing order, the patient match details and the
order's item details.

- Queues: the client names its queues (Intake, Order owner, Doc follow-up, Eligibility,
  Auth, CSR), chooses who works each from the people allowed to work intake orders, and
  which queue each work status goes to. A queue member takes an order from their queue; a
  manager gives it to a member.
- Order match: for a "which order" item, every order of the patient with why it overlaps
  the fax, what filing does, and the alert the owner will get. Closed orders are listed
  but cannot be chosen.
- Reopening a closed order: a manager, within 90 days of its closing, with a reason
  (`domain/reopen.py`). An audit entry with ids only; the reason is a sealed note.
- Patient match details: each candidate's record number and last order, the fax pages,
  and the new patient form filled from the fax. Nothing here links a patient.
- Item details: each order line's description and rental months, and which way the Same
  or Similar check goes.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.engine import Engine, details_of
from connect.modules.intake.application.matches import MatchDesk
from connect.modules.intake.application.ports import IntakeAgent, Store, Worker, Workers
from connect.modules.intake.domain.case import Case, NeedsYou
from connect.modules.intake.domain.catalogue import LineMatch
from connect.modules.intake.domain.matching import fuzzy_name
from connect.modules.intake.domain.order_lines import (
    LineDetail,
    SameSimilarRoute,
    fee_months,
    line_detail,
    same_similar_route,
)
from connect.modules.intake.domain.order_overlap import (
    OrderOverlap,
    alert_words,
    fax_of,
    if_you_file,
    order_overlaps,
    page_range,
    page_words,
)
from connect.modules.intake.domain.order_type import KIND_LABEL
from connect.modules.intake.domain.orders import Order
from connect.modules.intake.domain.patient_form import NewPatientForm, prefill
from connect.modules.intake.domain.queue import (
    WORK_STATUSES,
    WorkStatus,
    case_status,
    clean_status_queues,
    queue_of,
)
from connect.modules.intake.domain.reopen import ReopenRule, clean_reason, reopen_rule
from connect.modules.intake.domain.work_queues import (
    SYSTEM_LABEL,
    StaffQueue,
    clean_overlap_days,
    clean_work_queues,
    may_take,
    status_queue_map,
)
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from connect.platform.common.time import utcnow


@dataclass(frozen=True, slots=True)
class QueueSettings:
    queues: tuple[StaffQueue, ...]
    status_queues: dict[str, str]
    """Every work status and its queue key ("" for none)."""
    statuses: tuple[WorkStatus, ...]
    overlap_days: int
    workers: tuple[Worker, ...]


@dataclass(frozen=True, slots=True)
class OrderChoice:
    overlap: OrderOverlap
    status: WorkStatus | None
    """The work status of the order's case, when it has one."""
    owner: str
    """The person the order is assigned to, else its queue's name."""
    if_you_file: str
    alert: str
    reopen: ReopenRule | None = None
    """For an order that is not open: whether this person may reopen it now."""


@dataclass(frozen=True, slots=True)
class Reopened:
    order: Order
    case: Case | None


@dataclass(frozen=True, slots=True)
class OrderMatchView:
    case: Case
    fax_pages: str
    fax_page_words: str
    choices: tuple[OrderChoice, ...]
    overlap_days: int


@dataclass(frozen=True, slots=True)
class CandidateExtra:
    patient_id: UUID
    record_number: str
    record_number_kept: bool
    """False when the patient has no record number from the client's system: the number
    shown is the start of the patient's id in Connect Answer."""
    last_order: str
    name_fuzzy: bool


@dataclass(frozen=True, slots=True)
class MatchDetails:
    fax_id: UUID
    pages: tuple[int, ...]
    candidates: tuple[CandidateExtra, ...]
    form: NewPatientForm


@dataclass(frozen=True, slots=True)
class ItemDetails:
    lines: tuple[LineDetail, ...]
    same_similar: SameSimilarRoute


class QueueDesk:
    def __init__(
        self,
        store: Store,
        engine: Engine,
        desk: IntakeDesk,
        *,
        workers: Workers | None = None,
        matches: MatchDesk | None = None,
        audit: AuditLog | None = None,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._engine = engine
        self._desk = desk
        self._workers = workers
        self._matches = matches
        self._audit = audit
        self._now = now

    async def _hired(self, tenant_id: UUID) -> IntakeAgent:
        agent = await self._store.agent(tenant_id)
        if agent is None:
            raise NotFoundError("the Intake employee is not hired")
        return agent

    async def _who(self, tenant_id: UUID) -> tuple[Worker, ...]:
        if self._workers is None:
            return ()
        return tuple(
            sorted(await self._workers.who(tenant_id), key=lambda worker: worker.name.casefold())
        )

    # ---- settings -------------------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> QueueSettings:
        agent = await self._hired(tenant_id)
        mapped = status_queue_map(agent.settings.status_queues)
        return QueueSettings(
            queues=agent.settings.work_queues,
            status_queues={status.key: mapped.get(status.key, "") for status in WORK_STATUSES},
            statuses=WORK_STATUSES,
            overlap_days=agent.settings.overlap_days,
            workers=await self._who(tenant_id),
        )

    async def save(
        self,
        tenant_id: UUID,
        actor: Actor,
        *,
        queues: Sequence[StaffQueue],
        status_queues: Mapping[str, str],
        overlap_days: int,
    ) -> QueueSettings:
        """Rename the queues, choose who works each, map statuses to queues and set the
        window for an overlapping order. Only an owner or administrator."""
        if not actor.administrator:
            raise PermissionDeniedError("only an owner or admin can change this")
        agent = await self._hired(tenant_id)
        cleaned = clean_work_queues(queues)
        members = {member for queue in cleaned for member in queue.members}
        if members and self._workers is not None:
            allowed = {worker.user_id for worker in await self._workers.who(tenant_id)}
            if members - allowed:
                raise ValidationError("each person in a queue must be allowed to work intake")
        settings = replace(
            agent.settings,
            work_queues=cleaned,
            status_queues=clean_status_queues(status_queues),
            overlap_days=clean_overlap_days(overlap_days),
        )
        await self._store.save_agent(replace(agent, settings=settings))
        return await self.settings(tenant_id)

    # ---- taking and giving ------------------------------------------------------------

    async def _case_and_queue(
        self, tenant_id: UUID, case_id: UUID
    ) -> tuple[Case, StaffQueue | None]:
        agent = await self._hired(tenant_id)
        case = await self._store.get_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        return case, queue_of(case_status(case), agent.settings)

    async def take(self, tenant_id: UUID, actor: Actor, case_id: UUID) -> Case:
        """A person takes an order from their queue. Someone else's order is taken off them
        only by a manager."""
        case, queue = await self._case_and_queue(tenant_id, case_id)
        if not may_take(actor.user_id, queue, administrator=actor.administrator):
            name = queue.name if queue is not None else SYSTEM_LABEL
            raise PermissionDeniedError(f"only people in the {name} queue can take this order")
        if case.assigned_to not in (None, actor.user_id) and not actor.administrator:
            raise ConflictError("someone else has this order. Ask a manager to give it to you.")
        return await self._desk.assign_case(tenant_id, actor, case_id, actor.user_id)

    async def give(self, tenant_id: UUID, actor: Actor, case_id: UUID, to: UUID) -> Case:
        """A manager gives an order to someone in its queue."""
        case, queue = await self._case_and_queue(tenant_id, case_id)
        if not may_take(to, queue, administrator=False):
            raise ValidationError(f"that person is not in the {queue.name if queue else ''} queue")
        del case
        return await self._desk.assign_case(tenant_id, actor, case_id, to)

    # ---- the order match ------------------------------------------------------------

    async def _item_case(
        self, tenant_id: UUID, item_id: UUID, reason: str
    ) -> tuple[NeedsYou, Case]:
        item = await self._store.get_item(tenant_id, item_id)
        if item is None:
            raise NotFoundError("item not found")
        if item.reason != reason:
            raise ValidationError("this item is not about that")
        case = await self._store.get_case(tenant_id, item.case_id)
        if case is None:
            raise NotFoundError("case not found")
        return item, case

    async def order_match(
        self, tenant_id: UUID, item_id: UUID, actor: Actor | None = None
    ) -> OrderMatchView:
        """For a "which order" item: every order of the patient beside the fax. An order
        that cannot take documents says whether `actor` may reopen it."""
        agent = await self._hired(tenant_id)
        _item, case = await self._item_case(tenant_id, item_id, "which_order")
        if case.patient_id is None:
            raise ValidationError("the order's patient is not known yet")
        orders = await self._store.orders_of(tenant_id, case.patient_id)
        targets: dict[UUID, Case] = {}
        for order in orders:
            found = await self._store.case_for_order(tenant_id, order.id)
            if found is not None:
                targets[order.id] = found
        waiting = frozenset(
            order_id for order_id, target in targets.items() if target.stage == "documents"
        )
        fax = await self._store.get_fax(tenant_id, case.fax_id)
        days = agent.settings.overlap_days
        overlaps = order_overlaps(
            fax_of(case),
            fax.received_at if fax is not None else case.created_at,
            orders,
            days=days,
            waiting_for_documents=waiting,
        )
        names = {worker.user_id: worker.name for worker in await self._who(tenant_id)}
        choices: list[OrderChoice] = []
        for overlap in overlaps:
            target = targets.get(overlap.order.id)
            status = case_status(target) if target is not None else None
            owner = self._owner(target, agent, names)
            choices.append(
                OrderChoice(
                    overlap=overlap,
                    status=status,
                    owner=owner,
                    if_you_file=if_you_file(overlap.order.number, case.documents, owner)
                    if overlap.fileable
                    else "",
                    alert=alert_words(overlap.order.number, case.number, case.documents)
                    if overlap.fileable
                    else "",
                    reopen=None
                    if overlap.fileable
                    else reopen_rule(
                        target,
                        overlap.order,
                        self._now(),
                        manager=actor is not None and actor.administrator,
                    ),
                )
            )
        return OrderMatchView(
            case=case,
            fax_pages=page_range(case.documents),
            fax_page_words=page_words(case.documents),
            choices=tuple(choices),
            overlap_days=days,
        )

    def _owner(self, target: Case | None, agent: IntakeAgent, names: Mapping[UUID, str]) -> str:
        if target is not None and target.assigned_to is not None:
            return names.get(target.assigned_to) or "the person it is assigned to"
        docs_filed = next(status for status in WORK_STATUSES if status.key == "docs_filed")
        queue = queue_of(docs_filed, agent.settings)
        return f"{queue.name} queue" if queue is not None else "Intake"

    # ---- reopening a closed order ------------------------------------------------------

    async def _order_and_case(self, tenant_id: UUID, order_id: UUID) -> tuple[Order, Case | None]:
        order = await self._store.get_order(tenant_id, order_id)
        if order is None:
            raise NotFoundError("that order is not on file")
        return order, await self._store.case_for_order(tenant_id, order_id)

    async def reopen_rule(self, tenant_id: UUID, actor: Actor, case_id: UUID) -> ReopenRule:
        """For the case page: whether the case's order is closed and this person may
        reopen it now."""
        case = await self._store.get_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        if case.order_id is None:
            return ReopenRule(False, False, "There is no order yet.")
        order, target = await self._order_and_case(tenant_id, case.order_id)
        return reopen_rule(target, order, self._now(), manager=actor.administrator)

    async def reopen(
        self, tenant_id: UUID, actor: Actor, order_id: UUID, *, reason: str
    ) -> Reopened:
        """A manager reopens a finished or closed order, within 90 days of its closing,
        with a reason. Written to the audit log by ids only; the reason is kept sealed with
        the order's case."""
        await self._hired(tenant_id)
        words = clean_reason(reason)
        if not words:
            raise ValidationError("say why the order is reopened")
        if not actor.administrator:
            raise PermissionDeniedError("only a manager (an owner or admin) can reopen an order")
        order, case = await self._order_and_case(tenant_id, order_id)
        rule = reopen_rule(case, order, self._now(), manager=True)
        if not rule.closed:
            raise ConflictError("the order is open: there is nothing to reopen")
        if not rule.allowed:
            raise ConflictError(rule.why)
        changed = await self._engine.reopen(tenant_id, order, case, reason=words, by=actor.user_id)
        if self._audit is not None:
            await self._audit.record(
                AuditRecord(
                    actor_kind="user",
                    actor_id=actor.user_id,
                    action="intake.order.reopened",
                    target_type="intake_order",
                    target_id=str(order.id),
                    detail={
                        "case": str(case.id) if case is not None else "",
                        "reason_length": len(words),
                        "closed_days": (self._now() - rule.closed_at).days
                        if rule.closed_at is not None
                        else 0,
                    },
                )
            )
        found = await self._store.get_order(tenant_id, order_id)
        return Reopened(found or order, changed)

    # ---- the patient match ----------------------------------------------------------

    async def match_details(self, tenant_id: UUID, item_id: UUID) -> MatchDetails:
        """For a "which patient" item: each candidate's record number and last order, the
        fax pages, and the new patient form filled from the fax. It links nothing."""
        await self._hired(tenant_id)
        item, case = await self._item_case(tenant_id, item_id, "which_patient")
        details = details_of(case)
        extras: list[CandidateExtra] = []
        for choice in item.choices:
            try:
                patient_id = UUID(choice.key)
            except ValueError:
                continue
            patient = await self._engine.patients.get(tenant_id, patient_id)
            if patient is None:
                continue
            kept = patient.details.legacy_id.strip()
            orders = await self._store.orders_of(tenant_id, patient_id)
            extras.append(
                CandidateExtra(
                    patient_id=patient_id,
                    record_number=kept or str(patient_id)[:8].upper(),
                    record_number_kept=bool(kept),
                    last_order=last_order_words(orders),
                    name_fuzzy=fuzzy_name(details, patient.details),
                )
            )
        pages = tuple(sorted({page for document in case.documents for page in document.pages}))
        return MatchDetails(case.fax_id, pages, tuple(extras), prefill(details))

    # ---- the order's items ----------------------------------------------------------

    async def items(self, tenant_id: UUID, case_id: UUID) -> ItemDetails:
        agent = await self._hired(tenant_id)
        case = await self._store.get_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        order = await self._store.get_order(tenant_id, case.order_id) if case.order_id else None
        if order is None:
            return ItemDetails(
                (),
                same_similar_route(
                    new_setup=False, runs=True, payer_known=False, medicare=False, state=""
                ),
            )
        matched: dict[str, LineMatch] = {}
        if self._matches is not None:
            view = await self._matches.catalogue(tenant_id, case_id)
            matched = {line.hcpcs: line for line in view.lines}
        payer_id = case.payer_id or order.payer_id
        # CMS's names and pricing indicators, and the fee schedule's rental months (P30).
        cms = await self._store.hcpcs_codes(tenant_id, [item.hcpcs for item in order.items])
        fees = await self._store.fee_lines(tenant_id)
        lines = tuple(
            line_detail(
                item.hcpcs,
                item.price_type,
                order.extras.length_of_need,
                matched.get(item.hcpcs),
                case.values,
                cms.get(item.hcpcs),
                fee_months(item.hcpcs, payer_id, order.order_date, fees),
            )
            for item in order.items
        )
        payer = next(
            (p for p in await self._engine.payers.all(tenant_id) if p.payer_id == payer_id),
            None,
        )
        route = same_similar_route(
            new_setup=order.new_setup,
            runs=agent.settings.runs("same_similar"),
            payer_known=payer is not None,
            medicare=payer is not None and payer.medicare,
            state=case.value("patient_state"),
            checked=order.same_similar,
        )
        return ItemDetails(lines, route)


def last_order_words(orders: Sequence[Order]) -> str:
    """The patient's most recent order: its date and items, such as "2024-03-02: E0601,
    A7030 (resupply)". Empty when there is none. Business data: codes, not products."""
    if not orders:
        return ""
    newest = max(orders, key=lambda order: order.created_at)
    codes = ", ".join(item.hcpcs for item in newest.items) or "no items"
    kind = KIND_LABEL[newest.kind].lower()
    return f"{newest.created_at.date().isoformat()}: {codes} ({kind})"
