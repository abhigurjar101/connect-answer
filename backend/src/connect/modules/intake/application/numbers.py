"""Intake's numbers for a period, and the usage it could be priced by.

The large counts (faxes, orders, stage moves, checks, authorizations, messages) are added
up by the database, through the `Figures` port: the host's queries join Intake's tables
with the shared modules' tables, so no module reads another's tables. The small set of
open orders is read through the store and worked out here: where each one is, how long it
has waited, and the fee schedule value of those blocked at documents, eligibility or prior
authorization.

`usage` is the read the plans and billing module may call later. It changes no price and
bills nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Protocol
from uuid import UUID

from connect.modules.intake.application.lists import (
    CaseIndex,
    CaseRow,
    Paging,
    StoreIndex,
    clean_paging,
)
from connect.modules.intake.application.ports import Store
from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.contact_hours import DEFAULT_TIME_ZONE, zone
from connect.modules.intake.domain.messages import initials
from connect.modules.intake.domain.numbers import (
    MEANS,
    REJECTION_LABEL,
    REJECTIONS,
    UsageDay,
    by_age,
    month_totals,
    order_value,
    percent,
    rejection_of,
    usage_days,
)
from connect.modules.intake.domain.orders import OrderItem
from connect.modules.intake.domain.workflow import STAGE_LABEL, Stage
from connect.platform.common.errors import NotFoundError, ValidationError
from connect.platform.common.time import utcnow

DEFAULT_DAYS = 30
MAX_DAYS = 366
MAX_DENIALS = 500
"""Denied authorizations whose words are read and sorted for one period, the newest."""
BLOCKED: frozenset[Stage] = frozenset({"documents", "eligibility", "authorization"})
"""Steps where an order cannot ship until paperwork, coverage or an authorization comes."""
OPEN_STATES = frozenset({"running", "waiting", "needs_person"})
ORDERS_PAGE = 100
"""Open orders on one page of the report's list."""


@dataclass(frozen=True, slots=True)
class Window:
    """A period and the filters a person chose. `start` is in, `end` is out, both UTC."""

    start: datetime
    end: datetime
    time_zone: str
    payer_id: str = ""
    source: str = ""
    """An ordering doctor: the NPI, or the name when there is no NPI."""
    member: UUID | None = None
    """The person the orders are assigned to."""

    @property
    def filtered(self) -> bool:
        return bool(self.payer_id or self.source or self.member)


# ---- what the database adds up --------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FaxCounts:
    received: int = 0
    by_email: int = 0
    uploaded: int = 0
    sorted: int = 0
    """Read and sorted into orders or inbox documents (sorted or merged into another)."""
    failed: int = 0
    rejected: int = 0
    copies: int = 0
    pages: int = 0


@dataclass(frozen=True, slots=True)
class Count:
    key: str
    count: int


@dataclass(frozen=True, slots=True)
class Spread:
    """How long, over `count` orders or stays."""

    count: int = 0
    median: float | None = None
    p90: float | None = None
    average: float | None = None


@dataclass(frozen=True, slots=True)
class OrderCounts:
    opened: int = 0
    """Orders (new order faxes) opened in the period."""
    with_order: int = 0
    """Of those, the ones with an order record."""
    finished: int = 0
    """Orders finished in the period, not stopped in Shadow."""
    untouched: int = 0
    """Of those, the ones that never raised a Needs you item."""


@dataclass(frozen=True, slots=True)
class StageTime:
    stage: str
    stays: int
    median_minutes: float | None
    p90_minutes: float | None


@dataclass(frozen=True, slots=True)
class EligibilityWeek:
    payer_id: str
    week: date
    """The Monday the week starts on, in the client's time zone."""
    checks: int
    issues: int


@dataclass(frozen=True, slots=True)
class PayerAuths:
    payer_id: str
    payer_name: str
    sent: int
    approved: int
    denied: int
    median_days: float | None
    """Middle number of days from sending to the payer's decision."""
    first_decided: int
    first_approved: int


@dataclass(frozen=True, slots=True)
class Denial:
    authorization_id: UUID
    case_id: UUID | None
    payer_id: str
    payer_name: str
    reason: str
    """The payer's words, as recorded. Business text; it never names the patient here."""


@dataclass(frozen=True, slots=True)
class SourceCount:
    source: str
    label: str
    orders: int
    incomplete: int


@dataclass(frozen=True, slots=True)
class UsageCount:
    day: date
    unit: str
    count: int


class Figures(Protocol):
    """The large counts, added up by the database for one organization."""

    async def faxes(self, tenant_id: UUID, window: Window) -> FaxCounts: ...

    async def fax_kinds(self, tenant_id: UUID, window: Window) -> list[Count]:
        """Orders opened in the period, by what their fax was."""
        ...

    async def document_kinds(self, tenant_id: UUID, window: Window) -> list[Count]: ...

    async def orders(self, tenant_id: UUID, window: Window) -> OrderCounts: ...

    async def turnaround(self, tenant_id: UUID, window: Window) -> Spread:
        """Hours from the fax to the order finished."""
        ...

    async def ready_days(self, tenant_id: UUID, window: Window) -> Spread:
        """Days from the fax to the order first reaching Schedule."""
        ...

    async def stage_times(self, tenant_id: UUID, window: Window) -> list[StageTime]: ...

    async def first_history(self, tenant_id: UUID) -> datetime | None:
        """When the stage history began: the first move kept. None when none is kept."""
        ...

    async def eligibility(self, tenant_id: UUID, window: Window) -> list[EligibilityWeek]: ...

    async def authorizations(self, tenant_id: UUID, window: Window) -> list[PayerAuths]: ...

    async def denials(self, tenant_id: UUID, window: Window, *, limit: int) -> list[Denial]: ...

    async def sources(self, tenant_id: UUID, window: Window) -> list[SourceCount]: ...

    async def payer_names(self, tenant_id: UUID) -> dict[str, str]: ...

    async def usage(
        self, tenant_id: UUID, start: datetime, end: datetime, time_zone: str
    ) -> list[UsageCount]:
        """Each billable unit counted by the client's day, derived from the records."""
        ...


# ---- the report -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OrderNow:
    case_id: UUID
    number: str
    patient: str
    """Initials only."""
    items: tuple[str, ...]
    payer_id: str
    payer: str
    source: str
    status: str
    stage: str
    days_waiting: int
    assigned_to: UUID | None


@dataclass(frozen=True, slots=True)
class PayerLine:
    payer_id: str
    payer: str
    sent: int
    approved_percent: int | None
    denied_percent: int | None
    median_days: float | None
    eligibility_checks: int
    eligibility_issues: int


@dataclass(frozen=True, slots=True)
class RejectionLine:
    key: str
    label: str
    count: int


@dataclass(frozen=True, slots=True)
class SourceLine:
    source: str
    label: str
    orders: int
    incomplete: int
    incomplete_percent: int | None


@dataclass(frozen=True, slots=True)
class Revenue:
    cents: int = 0
    orders: int = 0
    unpriced: int = 0
    """Blocked orders with no fee schedule line for any item: they add nothing."""
    by_stage: tuple[tuple[str, int, int], ...] = ()
    """Each blocked step: its label, its orders, and their value in cents."""


@dataclass(frozen=True, slots=True)
class Report:
    start: date
    end: date
    """The last day in the period."""
    time_zone: str
    filtered: bool
    faxes: FaxCounts
    fax_kinds: tuple[Count, ...]
    document_kinds: tuple[Count, ...]
    orders: OrderCounts
    turnaround: Spread
    ready_days: Spread
    stage_times: tuple[StageTime, ...]
    history_from: datetime | None
    eligibility: tuple[EligibilityWeek, ...]
    payers: tuple[PayerLine, ...]
    rejections: tuple[RejectionLine, ...]
    denials: tuple[Denial, ...]
    sources: tuple[SourceLine, ...]
    stuck: tuple[tuple[str, int], ...]
    orders_now: tuple[OrderNow, ...]
    revenue: Revenue
    payer_names: dict[str, str] = field(default_factory=dict[str, str])
    means: dict[str, str] = field(default_factory=lambda: dict(MEANS))
    orders_total: int = 0
    """Open orders with the filters, of which `orders_now` is one page."""
    orders_offset: int = 0

    @property
    def exception_percent(self) -> int | None:
        return percent(self.faxes.failed + self.faxes.rejected, self.faxes.received)

    @property
    def touchless_percent(self) -> int | None:
        return percent(self.orders.untouched, self.orders.finished)

    @property
    def first_time_percent(self) -> int | None:
        decided = sum(line.first_decided for line in self.auths)
        approved = sum(line.first_approved for line in self.auths)
        return percent(approved, decided)

    auths: tuple[PayerAuths, ...] = ()


@dataclass(frozen=True, slots=True)
class Usage:
    start: date
    end: date
    time_zone: str
    days: tuple[UsageDay, ...]
    months: tuple[tuple[str, dict[str, int]], ...]


def _bounds(
    start: date | None, end: date | None, today: date, time_zone: str
) -> tuple[date, date, datetime, datetime]:
    last = end or today
    first = start or last - timedelta(days=DEFAULT_DAYS - 1)
    if first > last:
        raise ValidationError("the period must start on or before its last day")
    if (last - first).days + 1 > MAX_DAYS:
        raise ValidationError(f"choose a period of at most {MAX_DAYS} days")
    where = zone(time_zone)
    begins = datetime.combine(first, time(), where).astimezone(UTC)
    ends = datetime.combine(last + timedelta(days=1), time(), where).astimezone(UTC)
    return first, last, begins, ends


class IntakeNumbers:
    def __init__(
        self,
        store: Store,
        figures: Figures | None,
        *,
        now: Callable[[], datetime] = utcnow,
        index: CaseIndex | None = None,
    ) -> None:
        self._store = store
        self._figures = figures
        self._now = now
        # The open orders as the database lists them, without opening them. None: read
        # from the store, every order whole, as before.
        self._index: CaseIndex = index if index is not None else StoreIndex(store)

    async def _time_zone(self, tenant_id: UUID) -> str:
        agent = await self._store.agent(tenant_id)
        if agent is None:
            raise NotFoundError("the Intake employee is not hired")
        name = agent.settings.time_zone or DEFAULT_TIME_ZONE
        try:
            zone(name)
        except ValidationError:
            return DEFAULT_TIME_ZONE
        return name

    def _needed(self) -> Figures:
        if self._figures is None:
            raise NotFoundError("the numbers are not set up here")
        return self._figures

    async def report(
        self,
        tenant_id: UUID,
        *,
        start: date | None = None,
        end: date | None = None,
        payer_id: str = "",
        source: str = "",
        member: UUID | None = None,
        orders_offset: int = 0,
        orders_limit: int = ORDERS_PAGE,
    ) -> Report:
        """The numbers for the client's days `start` to `end`, the last 30 days by
        default, with the chosen filters. The open orders are counted, aged and valued
        whole; `orders_now` is one page of them (`orders_offset`, `orders_limit`), the
        longest waiting first."""
        paging = clean_paging(orders_offset, orders_limit)
        time_zone = await self._time_zone(tenant_id)
        figures = self._needed()
        now = self._now()
        today = now.astimezone(zone(time_zone)).date()
        first, last, begins, ends = _bounds(start, end, today, time_zone)
        window = Window(begins, ends, time_zone, payer_id.strip(), source.strip(), member)

        faxes = await figures.faxes(tenant_id, window)
        auths = await figures.authorizations(tenant_id, window)
        weeks = await figures.eligibility(tenant_id, window)
        denials = await figures.denials(tenant_id, window, limit=MAX_DENIALS)
        names = await figures.payer_names(tenant_id)
        open_now = await self._open(tenant_id, window, names, now, paging)
        return Report(
            start=first,
            end=last,
            time_zone=time_zone,
            filtered=window.filtered,
            faxes=faxes,
            fax_kinds=tuple(await figures.fax_kinds(tenant_id, window)),
            document_kinds=tuple(await figures.document_kinds(tenant_id, window)),
            orders=await figures.orders(tenant_id, window),
            turnaround=await figures.turnaround(tenant_id, window),
            ready_days=await figures.ready_days(tenant_id, window),
            stage_times=tuple(await figures.stage_times(tenant_id, window)),
            history_from=await figures.first_history(tenant_id),
            eligibility=tuple(sorted(weeks, key=lambda w: (w.week, w.payer_id))),
            payers=payer_lines(auths, weeks, names),
            rejections=rejection_lines(denials),
            denials=tuple(denials),
            sources=source_lines(await figures.sources(tenant_id, window)),
            stuck=open_now.stuck,
            orders_now=open_now.page,
            revenue=open_now.revenue,
            orders_total=open_now.total,
            orders_offset=paging.offset,
            payer_names=names,
            auths=tuple(auths),
        )

    async def _open(
        self,
        tenant_id: UUID,
        window: Window,
        names: dict[str, str],
        now: datetime,
        paging: Paging,
    ) -> _OpenNow:
        """Every open order now, with the filters, and the value of those blocked. Listed,
        aged and valued from the database's rows without opening an order; only the page
        shown is opened, for the patient's initials."""
        rows = [
            row
            for row in await self._index.rows(tenant_id, finished_limit=0)
            if row.state in OPEN_STATES and not row.shadow
        ]
        if window.payer_id:
            rows = [row for row in rows if row.payer_id == window.payer_id]
        if window.member:
            rows = [row for row in rows if row.assigned_to == window.member]
        if window.source:
            rows = [row for row in rows if row.has_order and row.order_source == window.source]
        lines = await self._store.fee_lines(tenant_id) if rows else []
        items = await self._index.order_lines(
            tenant_id, [row.order_id for row in rows if row.order_id is not None and row.has_order]
        )
        today = now.astimezone(zone(window.time_zone)).date().isoformat()
        blocked: dict[str, list[int]] = {}
        unpriced = 0
        for row in rows:
            if row.stage not in BLOCKED:
                continue
            order_items = items.get(row.order_id) if row.order_id is not None else None
            value = (
                order_value(order_items, row.payer_id or row.order_payer, today, lines)
                if row.has_order and order_items is not None
                else None
            )
            if value is None or not value.priced:
                unpriced += 1
            blocked.setdefault(row.stage, []).append(value.cents if value else 0)
        waiting = sorted(rows, key=lambda row: (-_days_waiting(row, now), row.number))
        page = waiting[paging.offset : paging.offset + paging.limit]
        cases = {
            case.id: case
            for case in await self._store.get_cases(tenant_id, [row.id for row in page])
        }
        stages = tuple(
            (STAGE_LABEL[stage], len(blocked[stage]), sum(blocked[stage]))
            for stage in ("documents", "eligibility", "authorization")
            if stage in blocked
        )
        return _OpenNow(
            page=tuple(
                _order_now(
                    row,
                    cases.get(row.id),
                    items.get(row.order_id, ()) if row.order_id else (),
                    names,
                    now,
                )
                for row in page
            ),
            total=len(rows),
            stuck=tuple(by_age(_days_waiting(row, now) for row in rows)),
            revenue=Revenue(
                cents=sum(cents for _label, _count, cents in stages),
                orders=sum(count for _label, count, _cents in stages),
                unpriced=unpriced,
                by_stage=stages,
            ),
        )

    async def usage(self, tenant_id: UUID, start: date | None, end: date | None) -> Usage:
        """Each billable unit by the client's day, and each month's totals. Derived from the
        records every time, so asking again gives the same counts and nothing is counted
        twice. Plans and billing may call this later; it sets no price."""
        time_zone = await self._time_zone(tenant_id)
        figures = self._needed()
        today = self._now().astimezone(zone(time_zone)).date()
        first, last, begins, ends = _bounds(start or today.replace(day=1), end, today, time_zone)
        counts = await figures.usage(tenant_id, begins, ends, time_zone)
        days = usage_days(((row.day, row.unit, row.count) for row in counts), first, last)
        return Usage(
            start=first,
            end=last,
            time_zone=time_zone,
            days=days,
            months=tuple(
                (month, {str(unit): count for unit, count in totals.items()})
                for month, totals in month_totals(days)
            ),
        )


@dataclass(frozen=True, slots=True)
class _OpenNow:
    page: tuple[OrderNow, ...]
    total: int
    stuck: tuple[tuple[str, int], ...]
    revenue: Revenue


def _days_waiting(row: CaseRow, now: datetime) -> int:
    return max(0, (now - (row.step_since or row.updated_at)).days)


def _order_now(
    row: CaseRow,
    case: Case | None,
    items: Sequence[OrderItem],
    names: dict[str, str],
    now: datetime,
) -> OrderNow:
    payer = row.payer_id or (row.order_payer if row.has_order else "")
    return OrderNow(
        case_id=row.id,
        number=row.number,
        patient=(
            initials(case.written("patient_first_name"), case.written("patient_last_name"))
            if case is not None
            else ""
        ),
        items=tuple(item.hcpcs for item in items) if row.has_order else (),
        payer_id=payer,
        payer=names.get(payer, payer),
        source=row.order_doctor if row.has_order else "",
        status=row.status().label,
        stage=STAGE_LABEL[row.stage],
        days_waiting=_days_waiting(row, now),
        assigned_to=row.assigned_to,
    )


def payer_lines(
    auths: Sequence[PayerAuths], weeks: Sequence[EligibilityWeek], names: dict[str, str]
) -> tuple[PayerLine, ...]:
    """One line per payer that had an authorization or a check in the period."""
    checks: dict[str, list[int]] = {}
    for week in weeks:
        line = checks.setdefault(week.payer_id, [0, 0])
        line[0] += week.checks
        line[1] += week.issues
    by_payer = {line.payer_id: line for line in auths}
    found: list[PayerLine] = []
    for payer_id in sorted(set(by_payer) | set(checks)):
        auth = by_payer.get(payer_id)
        decided = (auth.approved + auth.denied) if auth else 0
        found.append(
            PayerLine(
                payer_id=payer_id,
                payer=names.get(payer_id) or (auth.payer_name if auth else "") or payer_id,
                sent=auth.sent if auth else 0,
                approved_percent=percent(auth.approved, decided) if auth else None,
                denied_percent=percent(auth.denied, decided) if auth else None,
                median_days=auth.median_days if auth else None,
                eligibility_checks=checks.get(payer_id, [0, 0])[0],
                eligibility_issues=checks.get(payer_id, [0, 0])[1],
            )
        )
    found.sort(key=lambda line: (-line.sent, -line.eligibility_checks, line.payer))
    return tuple(found)


def rejection_lines(denials: Sequence[Denial]) -> tuple[RejectionLine, ...]:
    """Every reason, in order, with how many denials it has. Empty reasons show 0."""
    counts = dict.fromkeys(REJECTIONS, 0)
    for denial in denials:
        counts[rejection_of(denial.reason)] += 1
    return tuple(RejectionLine(key, REJECTION_LABEL[key], counts[key]) for key in REJECTIONS)


def source_lines(sources: Sequence[SourceCount]) -> tuple[SourceLine, ...]:
    """Each ordering doctor, the one with the most orders waiting for documents first."""
    lines = [
        SourceLine(
            source=line.source,
            label=line.label or "Not known",
            orders=line.orders,
            incomplete=line.incomplete,
            incomplete_percent=percent(line.incomplete, line.orders),
        )
        for line in sources
    ]
    lines.sort(key=lambda line: (-line.incomplete, -line.orders, line.label))
    return tuple(lines)
