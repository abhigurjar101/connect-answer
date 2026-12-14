"""What Intake's lists read of its orders without opening them, and how they page.

The board, the work list, Live, My work, Needs you, the report's open orders and the
Numbers tiles once read every open order whole: its sealed values opened, its order and
its eligibility result read, about half a millisecond of Python an order and 1 to 3
seconds a request at one client's volume (volume test, 1 December 2026). They now filter,
count and sort `CaseRow`s, an order's plain columns as the database keeps them, and open
only the orders on the page shown.

`CaseIndex` is the port. The host's (`hosts/intake_lists.py`) reads the rows and counts
in the tenant's database, joining the shared modules' tables as `composition/intake/figures.py`
does. `StoreIndex` gives the same answers from the `Store` alone, by reading the orders
whole as before: the reference the database's answers are tested against, and what runs
when no host index is wired (the unit tests' memory store).

An order saved before its list columns were kept (t_0061) has no confidence and no name
fingerprints yet: `completed` opens such orders, and only those, until the scheduler's
pass fills their columns.
"""

from __future__ import annotations

import builtins
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta
from typing import Protocol
from uuid import UUID

from connect.modules.contacts.domain.people import Search
from connect.modules.intake.application.ports import Store
from connect.modules.intake.domain.board import asks_for_patient, names_match
from connect.modules.intake.domain.case import (
    Case,
    Fax,
    FieldTally,
    NeedsYou,
    field_tally,
    overall,
)
from connect.modules.intake.domain.confidence import Confidence
from connect.modules.intake.domain.contact_hours import DEFAULT_TIME_ZONE, zone
from connect.modules.intake.domain.orders import Order, OrderItem
from connect.modules.intake.domain.queue import DOCS_FILED_MARK, WorkStatus, work_status
from connect.modules.intake.domain.workflow import (
    AFTER_THE_FACT,
    OWNER,
    CaseState,
    NeedsReason,
    Stage,
    SubEmployee,
)
from connect.platform.common.errors import ValidationError

MAX_PAGE = 500
"""The most rows one page of a list may ask for."""


@dataclass(frozen=True, slots=True)
class CaseRow:
    """One order as the lists read it: its own plain columns, its fax's arrival and tag,
    and its order's number, type, payer and ordering doctor. Nothing sealed."""

    id: UUID
    tenant_id: UUID
    fax_id: UUID
    number: str
    kind: str
    stage: Stage
    state: CaseState
    reason: NeedsReason | None
    waiting_for: str
    shadow: bool
    marks: frozenset[str]
    board: str
    assigned_to: UUID | None
    filed_on: UUID | None
    patient_id: UUID | None
    order_id: UUID | None
    payer_id: str
    """The payer read from the fax (the case's own)."""
    reference: str
    form_reference: str
    created_at: datetime
    updated_at: datetime
    step_since: datetime | None
    received_at: datetime
    """When its fax arrived; its own creation time when the fax is not found."""
    tag: str = ""
    """The tag a person gave its fax."""
    has_order: bool = False
    """Its order was found."""
    order_payer: str = ""
    order_number: str = ""
    order_type: str = ""
    order_source: str = ""
    """The ordering doctor's NPI, else name, as the report filters by it."""
    order_doctor: str = ""
    """The ordering doctor's name, else NPI, as the report shows it."""
    level: Confidence | None = None
    """The order's confidence. None when it is not kept yet (saved before t_0061)."""
    name_hit: bool | None = None
    """For a search: whether the patient's name and date of birth as read fit it. None
    when no search was asked or it is not known without opening the order."""

    @property
    def owner(self) -> SubEmployee:
        return OWNER[self.stage]

    def status(self) -> WorkStatus:
        return work_status(
            self.stage,
            self.state,
            shadow=self.shadow,
            reason=self.reason,
            waiting_for=self.waiting_for,
            docs_filed=DOCS_FILED_MARK in self.marks,
        )

    def payer(self) -> str:
        """The order's payer, or the one read from the fax before there is an order (as
        `payer_of`)."""
        return (self.order_payer if self.has_order else "") or self.payer_id


def row_of(
    case: Case,
    fax: Fax | None,
    order: Order | None,
    search: Search | None = None,
) -> CaseRow:
    """A whole case as the lists read it: what `StoreIndex` gives, and what the
    database's rows are tested against."""
    return CaseRow(
        id=case.id,
        tenant_id=case.tenant_id,
        fax_id=case.fax_id,
        number=case.number,
        kind=case.kind,
        stage=case.stage,
        state=case.state,
        reason=case.reason,
        waiting_for=case.waiting_for,
        shadow=case.shadow,
        marks=case.marks,
        board=case.board,
        assigned_to=case.assigned_to,
        filed_on=case.filed_on,
        patient_id=case.patient_id,
        order_id=case.order_id,
        payer_id=case.payer_id,
        reference=case.reference,
        form_reference=case.form_reference,
        created_at=case.created_at,
        updated_at=case.updated_at,
        step_since=case.step_since,
        received_at=fax.received_at if fax is not None else case.created_at,
        tag=fax.tag if fax is not None else "",
        has_order=order is not None,
        order_payer=order.payer_id if order is not None else "",
        order_number=order.number if order is not None else "",
        order_type=order.extras.order_type if order is not None else "",
        order_source=(order.physician_npi or order.physician_name) if order is not None else "",
        order_doctor=(order.physician_name or order.physician_npi) if order is not None else "",
        level=overall(case).level,
        name_hit=names_match(case, search) if search is not None else None,
    )


@dataclass(frozen=True, slots=True)
class FaxDay:
    received: int
    sorted: int


@dataclass(frozen=True, slots=True)
class NumberCounts:
    """The Numbers tiles for a period, counted whole."""

    faxes: int
    faxes_by_email: int
    faxes_uploaded: int
    cases: int
    new_patients: int
    existing_patients: int
    finished: int
    needed_a_person: int
    fields_corrected: int
    waiting_now: int
    by_day: tuple[tuple[str, int], ...]
    tally: FieldTally
    """The field counts of the period's orders, added up."""
    unknown: tuple[UUID, ...] = ()
    """Orders of the period whose field counts are not kept yet (saved before t_0061):
    their counts are not in `tally`."""
    items_by_reason: tuple[tuple[str, int], ...] = ()
    """GF14: the items raised on the period's orders, open or settled, by reason, leaving
    out those after the fact (`AFTER_THE_FACT`). Read by category and cause through the
    exception catalogue (`domain/exceptions.py`)."""


class CaseIndex(Protocol):
    """Intake's orders, items and faxes, read and counted for its lists without opening
    an order."""

    async def rows(
        self,
        tenant_id: UUID,
        *,
        finished_limit: int,
        search: Search | None = None,
        assigned_to: UUID | None = None,
    ) -> builtins.list[CaseRow]:
        """Every order still worked (only those assigned to `assigned_to`, when given),
        however old, then the newest `finished_limit` finished or closed ones. Newest
        first. With a search, each row says whether the patient as read fits it."""
        ...

    async def open_items(
        self,
        tenant_id: UUID,
        *,
        offset: int,
        limit: int,
        assigned_to: UUID | None = None,
        case_ids: Sequence[UUID] | None = None,
        reasons: Collection[str] | None = None,
    ) -> tuple[builtins.list[NeedsYou], int]:
        """One page of the open "Needs you" items, oldest first (then by id), and how many
        there are in all. `reasons` (GF14: the reasons of the categories asked for) narrows
        both."""
        ...

    async def open_by_sub(self, tenant_id: UUID) -> dict[str, int]:
        """How many open items each team member raised."""
        ...

    async def open_by_reason(self, tenant_id: UUID) -> dict[str, int]:
        """GF14: how many items are open for each reason."""
        ...

    async def untouched(self, tenant_id: UUID, *, finished_limit: int) -> tuple[int, int]:
        """Of the newest `finished_limit` finished or closed orders: how many Intake
        finished (not in Shadow), and how many of those never had an item."""
        ...

    async def faxes_between(self, tenant_id: UUID, start: datetime, end: datetime) -> FaxDay:
        """Faxes that arrived from `start` up to `end`, and how many of them are sorted."""
        ...

    async def unsorted_faxes(self, tenant_id: UUID) -> int:
        """Faxes received and not sorted yet."""
        ...

    async def numbers(self, tenant_id: UUID, *, since: datetime) -> NumberCounts:
        """The Numbers tiles for the orders and faxes since `since`."""
        ...

    async def order_lines(
        self, tenant_id: UUID, order_ids: Sequence[UUID]
    ) -> dict[UUID, tuple[OrderItem, ...]]:
        """Each order's items: code, units and rental or purchase. No diagnoses or
        notes."""
        ...


# ---- paging -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Paging:
    offset: int = 0
    limit: int = 100


def clean_paging(offset: int, limit: int, *, most: int = MAX_PAGE) -> Paging:
    if offset < 0:
        raise ValidationError("the offset cannot be negative")
    if not 1 <= limit <= most:
        raise ValidationError(f"a page has 1 to {most} rows")
    return Paging(offset, limit)


def day_bounds(now: datetime, time_zone: str) -> tuple[datetime, datetime]:
    """The start and end of the client's day `now` falls on, as moments. A zone that no
    longer reads counts as the default one, as `local_day` does."""
    try:
        where = zone(time_zone)
    except ValidationError:
        where = zone(DEFAULT_TIME_ZONE)
    today = now.astimezone(where).date()
    start = datetime.combine(today, time(), where)
    end = datetime.combine(today + timedelta(days=1), time(), where)
    return start, end


async def completed(
    store: Store, tenant_id: UUID, rows: Sequence[CaseRow], search: Search | None = None
) -> builtins.list[CaseRow]:
    """The rows with their confidence, and with a patient search whether the patient fits
    it, where the database could not say: an order saved before its list columns were
    kept. Only those orders are opened."""
    asks = search is not None and asks_for_patient(search)
    missing = [row.id for row in rows if row.level is None or (asks and row.name_hit is None)]
    if not missing:
        return list(rows)
    cases = {case.id: case for case in await store.get_cases(tenant_id, missing)}
    done: list[CaseRow] = []
    for row in rows:
        case = cases.get(row.id)
        if case is None:
            done.append(row)
            continue
        done.append(
            replace(
                row,
                level=row.level if row.level is not None else overall(case).level,
                name_hit=(
                    names_match(case, search)
                    if asks and search is not None and row.name_hit is None
                    else row.name_hit
                ),
            )
        )
    return done


def level_of(row: CaseRow) -> Confidence:
    """The row's confidence; an order that could not be read counts as low."""
    return row.level or "low"


# ---- the same answers from the store alone --------------------------------------------


class StoreIndex:
    """`CaseIndex` from the `Store`: every order read whole, as the lists did before. The
    reference the database's answers are tested against, and what runs without a host
    index."""

    def __init__(self, store: Store) -> None:
        self._store = store

    async def rows(
        self,
        tenant_id: UUID,
        *,
        finished_limit: int,
        search: Search | None = None,
        assigned_to: UUID | None = None,
    ) -> builtins.list[CaseRow]:
        cases = await self._store.work_cases(tenant_id, finished_limit=finished_limit)
        if assigned_to is not None:
            cases = [
                case
                for case in cases
                if case.assigned_to == assigned_to and case.state not in ("done", "closed")
            ]
        faxes = {
            fax.id: fax
            for fax in await self._store.get_faxes(tenant_id, [case.fax_id for case in cases])
        }
        orders = {
            order.id: order
            for order in await self._store.get_orders(
                tenant_id, [case.order_id for case in cases if case.order_id is not None]
            )
        }
        return [
            row_of(
                case,
                faxes.get(case.fax_id),
                orders.get(case.order_id) if case.order_id is not None else None,
                search,
            )
            for case in cases
        ]

    async def open_items(
        self,
        tenant_id: UUID,
        *,
        offset: int,
        limit: int,
        assigned_to: UUID | None = None,
        case_ids: Sequence[UUID] | None = None,
        reasons: Collection[str] | None = None,
    ) -> tuple[builtins.list[NeedsYou], int]:
        wanted = set(case_ids) if case_ids is not None else None
        kinds = set(reasons) if reasons is not None else None
        items = [
            item
            for item in await self._store.items(tenant_id)
            if (assigned_to is None or item.assigned_to == assigned_to)
            and (wanted is None or item.case_id in wanted)
            and (kinds is None or item.reason in kinds)
        ]
        return items[offset : offset + limit], len(items)

    async def open_by_sub(self, tenant_id: UUID) -> dict[str, int]:
        counts: dict[str, int] = {}
        for item in await self._store.items(tenant_id):
            counts[item.sub] = counts.get(item.sub, 0) + 1
        return counts

    async def open_by_reason(self, tenant_id: UUID) -> dict[str, int]:
        counts: dict[str, int] = {}
        for item in await self._store.items(tenant_id):
            counts[item.reason] = counts.get(item.reason, 0) + 1
        return counts

    async def untouched(self, tenant_id: UUID, *, finished_limit: int) -> tuple[int, int]:
        cases = await self._store.work_cases(tenant_id, finished_limit=finished_limit)
        finished = [case for case in cases if case.state == "done" and not case.shadow]
        touched = {item.case_id for item in await self._store.items(tenant_id, open_only=False)}
        return len(finished), sum(1 for case in finished if case.id not in touched)

    async def faxes_between(self, tenant_id: UUID, start: datetime, end: datetime) -> FaxDay:
        faxes = [
            fax
            for fax in await self._store.list_faxes(tenant_id, limit=5000, since=start)
            if fax.received_at < end
        ]
        return FaxDay(len(faxes), sum(1 for fax in faxes if fax.state == "sorted"))

    async def unsorted_faxes(self, tenant_id: UUID) -> int:
        return sum(
            1
            for fax in await self._store.list_faxes(tenant_id, limit=500)
            if fax.state == "received"
        )

    async def numbers(self, tenant_id: UUID, *, since: datetime) -> NumberCounts:
        cases = await self._store.list_cases(tenant_id, limit=5000, since=since)
        faxes = await self._store.list_faxes(tenant_id, limit=5000, since=since)
        ids = {case.id for case in cases}
        items = [
            item
            for item in await self._store.items(tenant_id, open_only=False)
            if item.case_id in ids
        ]
        per_reason: dict[str, int] = {}
        for item in items:
            if item.reason not in AFTER_THE_FACT:
                per_reason[item.reason] = per_reason.get(item.reason, 0) + 1
        per_day: dict[str, int] = {}
        for case in cases:
            day = case.created_at.date().isoformat()
            per_day[day] = per_day.get(day, 0) + 1
        return NumberCounts(
            faxes=len(faxes),
            faxes_by_email=sum(1 for fax in faxes if fax.source == "email"),
            faxes_uploaded=sum(1 for fax in faxes if fax.source == "upload"),
            cases=len(cases),
            new_patients=sum(1 for case in cases if "patient:new" in case.marks),
            existing_patients=sum(1 for case in cases if "patient:existing" in case.marks),
            finished=sum(1 for case in cases if case.state == "done" and not case.shadow),
            needed_a_person=len(
                {item.case_id for item in items if item.reason not in AFTER_THE_FACT}
            ),
            fields_corrected=sum(1 for item in items if item.reason == "confirm_field"),
            waiting_now=sum(1 for item in items if item.state == "open"),
            by_day=tuple(sorted(per_day.items())),
            tally=added(field_tally(case) for case in cases),
            items_by_reason=tuple(sorted(per_reason.items())),
        )

    async def order_lines(
        self, tenant_id: UUID, order_ids: Sequence[UUID]
    ) -> dict[UUID, tuple[OrderItem, ...]]:
        return {
            order.id: order.items
            for order in await self._store.get_orders(tenant_id, list(order_ids))
        }


def added(tallies: Iterable[FieldTally]) -> FieldTally:
    """Field counts added up."""
    fields = [0, 0, 0]
    changed = [0, 0, 0]
    person = 0
    for tally in tallies:
        for at in range(3):
            fields[at] += tally.fields[at]
            changed[at] += tally.changed[at]
        person += tally.person
    return FieldTally(
        (fields[0], fields[1], fields[2]), (changed[0], changed[1], changed[2]), person
    )
