"""The fax inbox: every fax with its kind, where it went, search and filters, the queues
for documents that are not orders, faxes set aside as a copy, and junk taken back.

Search runs here, after the faxes and their cases are read, because the words searched
(the cover note, the patient's name) are sealed where they are stored. The newest faxes
are searched (`LOOKED_AT`); an older fax is found on its order instead.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.modules.intake.application.engine import Engine
from connect.modules.intake.application.ports import IntakeAgent, Store, Workers
from connect.modules.intake.domain.case import Case, Fax
from connect.modules.intake.domain.inbox import (
    FILED_ON_PATIENT,
    INBOX_DONE,
    INBOX_KINDS,
    INBOX_STATUSES,
    KIND_FILTERS,
    KIND_LABEL,
    SET_ASIDE_JUNK,
    InboxQueue,
    InboxStatus,
    QueueKind,
    clean_copy_days,
    clean_queues,
    matches,
    queue_for,
    queue_kind,
)
from connect.modules.intake.domain.messages import initials
from connect.platform.common.errors import NotFoundError, PermissionDeniedError, ValidationError
from connect.platform.common.time import utcnow

LOOKED_AT = 500
"""The newest faxes the inbox reads, searches and counts."""
SHOWN = 200
"""Faxes shown at most, after the search and filters."""
TARGETS = 20
"""Orders and patients offered at most when filing a document."""


@dataclass(frozen=True, slots=True)
class InboxQuery:
    text: str = ""
    """Words to find: the sender or fax number, the email's subject or cover note, the
    patient's name once read, an order or case number, a form reference."""
    kind: str = ""
    """One of `KIND_FILTERS`, or empty for every kind."""
    queue: str = ""
    """A queue's kind: only faxes waiting in that queue now."""
    status: str = ""
    """One of `INBOX_STATUSES`, or empty for every status."""


@dataclass(frozen=True, slots=True)
class InboxEntry:
    fax: Fax
    cases: tuple[Case, ...]
    kind: str
    """One of `KIND_FILTERS`; empty while the fax is not sorted yet."""
    status: InboxStatus
    outcome: str
    """What will happen or happened to the fax, in one short phrase."""
    queue: QueueKind | None
    """The queue the fax waits in now, if any."""
    copy_of: Fax | None = None
    """For a fax set aside as a copy: the earlier fax it looks like."""


@dataclass(frozen=True, slots=True)
class InboxPage:
    entries: tuple[InboxEntry, ...]
    kinds: Mapping[str, int]
    """How many faxes of each kind match the search, queue and status."""
    statuses: Mapping[str, int]
    """How many faxes in each status match the search, kind and queue."""
    queues: tuple[InboxQueue, ...]
    copy_days: int
    matched: int
    """How many faxes match everything, before at most `SHOWN` are kept."""


@dataclass(frozen=True, slots=True)
class FileTarget:
    """An order or a patient a document can be filed on."""

    kind: Literal["order", "patient"]
    id: UUID
    label: str
    detail: str


def kind_of(cases: Sequence[Case]) -> str:
    """The kind of a whole fax: an order when any part of it is, otherwise its inbox kind,
    a prior authorization decision, or not known yet. Empty before it is sorted."""
    kinds = {case.kind for case in cases}
    if not kinds:
        return ""
    if "new_order" in kinds:
        return "new_order"
    for kind in INBOX_KINDS:
        if kind in kinds:
            return kind
    if "authorization_reply" in kinds:
        return "authorization_reply"
    return "other"


def status_of(fax: Fax, cases: Sequence[Case]) -> InboxStatus:
    """New while anything from the fax is still moving; processed once all of it is
    finished; set aside as a copy or as junk; an exception when it could not be read."""
    if fax.state == "rejected":
        return "rejected"
    if fax.state == "failed":
        return "exception"
    if fax.state == "copy":
        return "set_aside"
    if fax.state == "merged":
        return "processed"
    if cases and all(SET_ASIDE_JUNK in case.marks for case in cases):
        return "set_aside"
    moving = fax.state == "received" or any(case.state not in ("done", "closed") for case in cases)
    return "new" if moving else "processed"


def waiting_queue(cases: Sequence[Case]) -> QueueKind | None:
    for case in cases:
        if case.state == "needs_person" and case.reason == "inbox_document":
            found = queue_kind(case.kind)
            if found is not None:
                return found
    return None


def _case_outcome(case: Case, queues: Sequence[InboxQueue], orders: Mapping[UUID, str]) -> str:
    filed = f"Filed on order {orders.get(case.filed_on, '')}".strip() if case.filed_on else ""
    if SET_ASIDE_JUNK in case.marks:
        return "Set aside as junk"
    queue = queue_for(queues, case.kind)
    if queue is not None:
        if case.state == "needs_person" and case.reason == "inbox_document":
            return f"Sent to {queue.name}"
        if filed:
            return filed
        if FILED_ON_PATIENT in case.marks:
            return "Filed on a patient"
        if INBOX_DONE in case.marks:
            return f"Done in {queue.name}"
    if case.reason == "unknown_fax" and case.state == "needs_person":
        return "Waiting: what is this fax?"
    if filed:
        return filed
    if case.kind == "other" and case.state == "closed":
        return "Not an order"
    if case.kind == "authorization_reply":
        return f"Prior authorization decision {case.number}"
    if case.state == "closed":
        return f"Order {case.number}, closed"
    return f"Order {case.number}"


def outcome_of(
    fax: Fax, cases: Sequence[Case], queues: Sequence[InboxQueue], orders: Mapping[UUID, str]
) -> str:
    """What will happen or happened to a fax, in one short phrase."""
    by_state = {
        "received": "Sorting the pages",
        "failed": "Could not be read",
        "rejected": "Rejected",
        "merged": "Added to another fax",
        "copy": "Set aside as a copy",
    }
    if fax.state in by_state:
        return by_state[fax.state]
    phrases = list(dict.fromkeys(_case_outcome(case, queues, orders) for case in cases))
    return "; ".join(phrases) if phrases else "Sorted"


def _haystack(
    fax: Fax,
    cases: Sequence[Case],
    kind: str,
    queues: Sequence[InboxQueue],
    orders: Mapping[UUID, str],
) -> list[str]:
    words = [
        fax.sender,
        fax.subject,
        fax.cover_note,
        {
            "upload": "uploaded by hand",
            "parachute": "parachute order",
            "fax": "fax vendor",
            "typed": "typed in by staff",
        }.get(fax.source, "fax mailbox email"),
        KIND_LABEL.get(kind, ""),
    ]
    queue = queue_for(queues, kind)
    if queue is not None:
        words.append(queue.name)
    for case in cases:
        words.extend(
            (
                case.number,
                case.form_reference,
                case.written("patient_first_name"),
                case.written("patient_last_name"),
            )
        )
        for order_id in (case.order_id, case.filed_on):
            if order_id is not None and order_id in orders:
                words.append(orders[order_id])
    return words


class Inbox:
    def __init__(
        self,
        store: Store,
        engine: Engine,
        *,
        workers: Workers | None = None,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._engine = engine
        self._workers = workers
        self._now = now

    async def _hired(self, tenant_id: UUID) -> IntakeAgent:
        agent = await self._store.agent(tenant_id)
        if agent is None:
            raise NotFoundError("the Intake employee is not hired")
        return agent

    # ---- looking --------------------------------------------------------------------

    async def list(self, tenant_id: UUID, query: InboxQuery) -> InboxPage:
        agent = await self._hired(tenant_id)
        if query.kind and query.kind not in KIND_FILTERS:
            raise ValidationError("unknown kind of fax")
        if query.queue and queue_kind(query.queue) is None:
            raise ValidationError("unknown queue")
        if query.status and query.status not in INBOX_STATUSES:
            raise ValidationError("unknown status")
        queues = agent.settings.inbox_queues
        faxes = await self._store.list_faxes(tenant_id, limit=LOOKED_AT)
        by_fax: dict[UUID, list[Case]] = {}
        for case in await self._store.cases_of_faxes(tenant_id, [fax.id for fax in faxes]):
            by_fax.setdefault(case.fax_id, []).append(case)
        order_ids = {
            order_id
            for cases in by_fax.values()
            for case in cases
            for order_id in (case.order_id, case.filed_on)
            if order_id is not None
        }
        orders = {
            order.id: order.number
            for order in await self._store.get_orders(tenant_id, sorted(order_ids))
        }
        known = {fax.id: fax for fax in faxes}
        entries: list[InboxEntry] = []
        for fax in faxes:
            cases = tuple(sorted(by_fax.get(fax.id, ()), key=lambda case: case.part))
            copy_of = None
            if fax.copy_of is not None:
                copy_of = known.get(fax.copy_of) or await self._store.get_fax(
                    tenant_id, fax.copy_of
                )
            entries.append(
                InboxEntry(
                    fax=fax,
                    cases=cases,
                    kind=kind_of(cases),
                    status=status_of(fax, cases),
                    outcome=outcome_of(fax, cases, queues, orders),
                    queue=waiting_queue(cases),
                    copy_of=copy_of,
                )
            )
        found = [
            entry
            for entry in entries
            if matches(_haystack(entry.fax, entry.cases, entry.kind, queues, orders), query.text)
        ]

        def keep(entry: InboxEntry, *, kind: bool = True, status: bool = True) -> bool:
            return (
                (not kind or not query.kind or entry.kind == query.kind)
                and (not status or not query.status or entry.status == query.status)
                and (not query.queue or entry.queue == query.queue)
            )

        kinds = {name: 0 for name in KIND_FILTERS}
        statuses = {name: 0 for name in INBOX_STATUSES}
        for entry in found:
            if keep(entry, kind=False) and entry.kind:
                kinds[entry.kind] += 1
            if keep(entry, status=False):
                statuses[entry.status] += 1
        shown = [entry for entry in found if keep(entry)]
        return InboxPage(
            entries=tuple(shown[:SHOWN]),
            kinds=kinds,
            statuses=statuses,
            queues=queues,
            copy_days=agent.settings.copy_days,
            matched=len(shown),
        )

    async def targets(self, tenant_id: UUID, text: str) -> tuple[FileTarget, ...]:
        """Open orders and patients a document can be filed on, found by an order or case
        number, or the patient's name or birth date. Only orders and patients Intake has
        worked are searched. At least two characters are needed."""
        await self._hired(tenant_id)
        if len(text.strip()) < 2:
            return ()
        cases = await self._store.work_cases(tenant_id, finished_limit=LOOKED_AT)
        order_ids = sorted({case.order_id for case in cases if case.order_id is not None})
        orders = {order.id: order for order in await self._store.get_orders(tenant_id, order_ids)}
        found: list[FileTarget] = []
        patients: set[UUID] = set()
        for case in cases:
            first = case.written("patient_first_name")
            last = case.written("patient_last_name")
            born = case.value("patient_dob")
            order = orders.get(case.order_id) if case.order_id else None
            words = [case.number, first, last, born, order.number if order else ""]
            if not matches(words, text):
                continue
            who = initials(first, last)
            if order is not None and case.state not in ("done", "closed"):
                found.append(
                    FileTarget("order", order.id, f"Order {order.number}", f"{who} · {case.number}")
                )
            if case.patient_id is not None and case.patient_id not in patients:
                patients.add(case.patient_id)
                name = " ".join(part for part in (first, last) if part) or "Patient"
                found.append(
                    FileTarget("patient", case.patient_id, name, f"Born {born}" if born else "")
                )
            if len(found) >= TARGETS:
                break
        return tuple(found[:TARGETS])

    # ---- settings -------------------------------------------------------------------

    async def save_settings(
        self,
        tenant_id: UUID,
        *,
        administrator: bool,
        queues: Sequence[InboxQueue],
        copy_days: int,
    ) -> IntakeAgent:
        """Rename the queues, give each an owner, and set the days for a copy. A new item
        goes to its queue's owner; items already open keep who has them."""
        if not administrator:
            raise PermissionDeniedError("only an owner or admin can change this")
        agent = await self._hired(tenant_id)
        cleaned = clean_queues(queues)
        owners = {queue.owner for queue in cleaned if queue.owner is not None}
        if owners and self._workers is not None:
            allowed = {worker.user_id for worker in await self._workers.who(tenant_id)}
            if owners - allowed:
                raise ValidationError("a queue's owner must be someone who works intake orders")
        settings = replace(
            agent.settings, inbox_queues=cleaned, copy_days=clean_copy_days(copy_days)
        )
        agent = replace(agent, settings=settings)
        await self._store.save_agent(agent)
        return agent

    async def queues(self, tenant_id: UUID) -> tuple[tuple[InboxQueue, ...], int]:
        agent = await self._hired(tenant_id)
        return agent.settings.inbox_queues, agent.settings.copy_days

    # ---- acting ---------------------------------------------------------------------

    async def not_a_copy(self, tenant_id: UUID, fax_id: UUID) -> list[Case]:
        """A person said a fax set aside as a copy is not one: it is sorted and moved on."""
        await self._hired(tenant_id)
        cases = await self._engine.release_copy(tenant_id, fax_id)
        return [await self._engine.advance(tenant_id, case.id) for case in cases]

    async def take_back(self, tenant_id: UUID, case_id: UUID) -> Case:
        """Take a fax back from junk; a person then says what it is."""
        await self._hired(tenant_id)
        return await self._engine.restore_document(tenant_id, case_id)
