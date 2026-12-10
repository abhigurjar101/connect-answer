"""What a client's people do with the Intake employee: hire it, watch it, settle what it
asks, and set its rules."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Literal, cast
from uuid import UUID

from connect.integrations.ports import DocumentText
from connect.modules.intake.application.case_documents import (
    AttachOutcome,
    CaseDocuments,
    FileToAttach,
)
from connect.modules.intake.application.engine import Engine, details_of, words_from_json
from connect.modules.intake.application.inbox import Inbox
from connect.modules.intake.application.item_names import items_words
from connect.modules.intake.application.lists import (
    MAX_PAGE,
    CaseIndex,
    CaseRow,
    StoreIndex,
    added,
    clean_paging,
    completed,
    day_bounds,
    level_of,
)
from connect.modules.intake.application.ports import (
    Files,
    IntakeAgent,
    Opportunity,
    OpportunityRule,
    Store,
    Workers,
)
from connect.modules.intake.application.reader import pages_of
from connect.modules.intake.domain.accuracy import new_organization
from connect.modules.intake.domain.board import CONFIDENCE_LEVELS, BoardFilter, fits_order
from connect.modules.intake.domain.case import (
    Activity,
    Case,
    Fax,
    NeedsYou,
    Note,
    Resolution,
    calibration_of,
    field_tally,
)
from connect.modules.intake.domain.confidence import Calibration, StepConfidence
from connect.modules.intake.domain.directory import Doctor, Facility
from connect.modules.intake.domain.exceptions import (
    Category,
    Cause,
    by_category,
    by_cause,
    reasons_in,
)
from connect.modules.intake.domain.extraction import Box
from connect.modules.intake.domain.fields import normalise
from connect.modules.intake.domain.lists import (
    BY_KEY,
    ListDef,
    Option,
    allows,
    merged,
)
from connect.modules.intake.domain.matching import MatchScore, rank
from connect.modules.intake.domain.order_checks import (
    ManualSameSimilar,
    SameSimilarResult,
    manual_result,
)
from connect.modules.intake.domain.order_type import KIND_LABEL, ORDER_KINDS, kind_of
from connect.modules.intake.domain.orders import Order, Patient, PatientDetails, clean_items
from connect.modules.intake.domain.queue import (
    READY,
    WORK_STATUSES,
    WorkStatus,
    age_words,
    local_day,
    over_limit,
    queue_of,
)
from connect.modules.intake.domain.records import clean_order_extras, clean_patient
from connect.modules.intake.domain.request_tracking import plan_of
from connect.modules.intake.domain.review import find_place
from connect.modules.intake.domain.rules import (
    Branch,
    FeeLine,
    Payer,
    Requirement,
    RuleSet,
    RuleSource,
    clean_requirements,
    price,
)
from connect.modules.intake.domain.typed_referral import TypedReferral
from connect.modules.intake.domain.work_queues import StaffQueue, queues_of
from connect.modules.intake.domain.workflow import (
    CHECKS_STAGE,
    OWNER,
    STAGE_LABEL,
    STAGES,
    TEAM,
    Autonomy,
    Settings,
    Stage,
    Status,
    SubEmployee,
    board_status,
    clean_settings,
)
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

MAX_FAX_BYTES = 25 * 1024 * 1024
FAX_TYPES = frozenset({"application/pdf", "image/tiff", "image/png", "image/jpeg", "text/plain"})
MAX_ATTACH = 10
"""Files a person can attach on an order at once."""
FINISHED_SHOWN = 1000
"""Finished and closed orders shown on the work list, the newest. Open ones are all shown."""
NEEDS_PAGE = 50
WORK_PAGE = 100
"""Orders on one page of the work list."""
"""Open items on one page of Needs you."""
MINE_PAGE = 200
"""Orders, and items, shown on My work; how many there are in all is said."""
INSURANCE_FIELDS = ("first_name", "last_name", "dob", "member_id", "payer_name", "group_number")
"""Patient details a check run ahead was made with. When one changes, those checks are
dropped and run again."""
MAX_BULK_ASSIGN = 200
"""Orders one bulk assignment from the board may change."""


MAX_BULK_FAXES = 200


@dataclass(frozen=True, slots=True)
class FaxBulkChange:
    """What to set on many faxes at once (3 December 2026). None leaves a field as it is;
    `assign` with `assigned_to` None takes the faxes off whoever has them."""

    priority: str | None = None
    tag: str | None = None
    comment: str | None = None
    assign: bool = False
    assigned_to: UUID | None = None
    reject_reason: str | None = None
    reject_comment: str = ""

    @property
    def asks_anything(self) -> bool:
        return (
            self.priority is not None
            or self.tag is not None
            or self.comment is not None
            or self.assign
            or self.reject_reason is not None
        )


@dataclass(frozen=True, slots=True)
class Actor:
    user_id: UUID
    administrator: bool


MemberState = Literal["working", "idle", "needs_person"]


@dataclass(frozen=True, slots=True)
class MemberView:
    key: SubEmployee
    name: str
    does: str
    duties: tuple[str, ...]
    level: Autonomy
    state: MemberState
    doing: str
    orders: int
    waiting_on_person: int


@dataclass(frozen=True, slots=True)
class LiveView:
    team: tuple[MemberView, ...]
    activity: tuple[Activity, ...]
    faxes_today: int
    in_progress: int
    needs_you: int
    no_touch_percent: int | None
    """Of finished orders, the share no person had to touch. None before any is finished."""


@dataclass(frozen=True, slots=True)
class PathStep:
    stage: Stage
    label: str
    sub: SubEmployee
    state: Literal["done", "current", "to_come", "skipped"]
    confidence: StepConfidence | None = None
    """How sure the stage was, once it has decided."""


@dataclass(frozen=True, slots=True)
class CaseView:
    case: Case
    fax: Fax | None
    patient: Patient | None
    order: Order | None
    items: tuple[NeedsYou, ...]
    activity: tuple[Activity, ...]
    path: tuple[PathStep, ...]
    status: str
    custom_step_label: str = ""
    """The name of the client's custom step the order waits at, when it does."""


@dataclass(frozen=True, slots=True)
class Column:
    status: Status
    cases: tuple[Case, ...]


@dataclass(frozen=True, slots=True)
class Numbers:
    days: int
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
    calibration: tuple[Calibration, ...] = ()
    """For each level the AI gave a field, how often a person later changed it."""
    fields_confirmed: int = 0
    """Fields a person set or confirmed."""
    by_category: tuple[tuple[Category, int], ...] = ()
    """GF14: the period's items by exception category, every category listed."""
    by_cause: tuple[tuple[Cause, int], ...] = ()
    """GF14: the period's items by cause: real exceptions, AI or reading mistakes,
    configuration gaps and integration limitations."""


@dataclass(frozen=True, slots=True)
class MyWork:
    faxes: tuple[Fax, ...]
    cases: tuple[Case, ...]
    items: tuple[tuple[NeedsYou, Case], ...]
    notes: tuple[tuple[Note, Case], ...]
    cases_total: int = 0
    """Open orders assigned to the person, of which `cases` is the newest page."""
    items_total: int = 0
    """Open items assigned to the person, of which `items` is the oldest page."""


@dataclass(frozen=True, slots=True)
class Place:
    """Where on the fax a value's words are."""

    index: int
    """The value's position in the case's values."""
    page: int
    box: tuple[float, float, float, float] | None
    """Left, top, right and bottom as fractions of the page. None when only the page is
    known."""
    fax_id: UUID | None = None
    """The fax the page is on."""


@dataclass(frozen=True, slots=True)
class WorkRow:
    """One order on the work list."""

    case: Case
    status: WorkStatus
    received_at: datetime
    """When the fax arrived. The order's age counts from here."""
    age: str
    over: bool
    today: bool = False
    """The fax arrived today, in the client's time zone."""
    order_type: str = ""
    """The order type's code in the client's list, or empty before there is an order."""
    order_type_label: str = ""
    assigned_name: str = ""
    """The name of the person the order is assigned to, when the host knows it."""
    queue: str = ""
    """The key of the people's queue its status goes to; empty when Intake works it alone."""
    queue_name: str = ""
    item_words: str = ""
    """The order's items named (P30), such as "Cont airway pressure device (E0601)".
    Empty before there is an order."""


@dataclass(frozen=True, slots=True)
class WorkList:
    rows: tuple[WorkRow, ...]
    counts: tuple[tuple[WorkStatus, int], ...]
    """Each status and how many orders are in it, in the order the work passes through."""
    open_count: int
    faxes_today: int
    faxes_today_sorted: int
    needs_person: int
    needs_person_statuses: int
    """How many statuses the orders waiting on a person are spread over."""
    over_limit: int
    oldest_over: str
    """The age of the oldest order over the time limit, or empty."""
    ready_to_schedule: int
    sla_hours: int
    payers: tuple[tuple[str, str], ...] = ()
    """(payer id, name) of the payers on the orders read, for the payer filter."""
    filtered: bool = False
    """Whether a filter narrowed the rows; the counts are then of the narrowed rows."""
    total: int = 0
    """How many orders the view shows in all; `rows` is one page of them."""
    offset: int = 0
    limit: int = 0
    confidence_counts: tuple[tuple[str, int], ...] = ()
    """For each confidence level, and "all", how many orders fit the view but its
    confidence."""


WORK_SHOWS = ("open", "all")
"""What the work list's table shows besides one status: every open order, or every one."""
WORK_TILES = ("", "today", "needs", "over", "ready")


@dataclass(frozen=True, slots=True)
class WorkView:
    """What the work list's table shows and which page. The strip and tile counts are
    not narrowed by it."""

    show: str = "all"
    """"open", "all", or one status's key."""
    tile: str = ""
    """"", "today", "needs" (waiting on a person), "over" (the time limit) or "ready"."""
    confidence: str = ""
    offset: int = 0
    limit: int = MAX_PAGE


def clean_work_view(
    *, show: str = "", tile: str = "", confidence: str = "", offset: int = 0, limit: int = 100
) -> WorkView:
    wanted = show.strip() or "all"
    if wanted not in WORK_SHOWS and wanted not in {s.key for s in WORK_STATUSES}:
        raise ValidationError("choose the status from the list")
    if tile not in WORK_TILES:
        raise ValidationError("choose the tile from the list")
    if confidence and confidence not in CONFIDENCE_LEVELS:
        raise ValidationError("choose the confidence from the list")
    paging = clean_paging(offset, limit)
    return WorkView(wanted, tile, confidence, paging.offset, paging.limit)


@dataclass(frozen=True, slots=True)
class _Listed:
    """An order on the work list before its page is opened."""

    row: CaseRow
    status: WorkStatus
    queue: StaffQueue | None
    over: bool
    today: bool

    def fits(self, show: str, tile: str) -> bool:
        if show == "open" and not self.status.open:
            return False
        if show not in WORK_SHOWS and self.status.key != show:
            return False
        if tile == "today":
            return self.today
        if tile == "needs":
            return self.row.state == "needs_person" and self.status.open
        if tile == "over":
            return self.over
        if tile == "ready":
            return self.status.key == READY.key
        return True


Choice = tuple[str, str]
"""(key, label)."""


async def payer_choices(engine: Engine, tenant_id: UUID, ids: set[str]) -> tuple[Choice, ...]:
    """The payers by id with their names from the client's payer list, by name."""
    if not ids:
        return ()
    names = {payer.payer_id: payer.name for payer in await engine.payers.all(tenant_id)}
    return tuple(sorted(((i, names.get(i, i)) for i in ids), key=lambda c: c[1].casefold()))


def path_of(case: Case, settings: Settings) -> tuple[PathStep, ...]:
    """The order's path in the order its stages run in (the client's process, when one
    applies)."""
    order = settings.order if case.stage in settings.order else STAGES
    at = order.index(case.stage)
    steps: list[PathStep] = []
    for index, stage in enumerate(order):
        if stage in ("sort", "done"):
            continue
        if stage == CHECKS_STAGE and not settings.configured_checks:
            # GF11: an organization that has not switched the stage on does not see it.
            continue
        if not settings.runs(stage):
            state = "skipped"
        elif index < at or (case.state == "done" and not case.shadow):
            state = "done"
        elif index == at:
            state = "current"
        else:
            state = "to_come"
        steps.append(PathStep(stage, STAGE_LABEL[stage], OWNER[stage], state, case.step(stage)))
    return tuple(steps)


def _chosen(case: Case, agent: IntakeAgent) -> str:
    """The board status a client's process moved the case to, while it is one of theirs."""
    keys = {status.key for status in agent.settings.statuses}
    return case.board if case.board in keys else ""


class IntakeDesk:
    def __init__(
        self,
        store: Store,
        engine: Engine,
        *,
        files: Files | None = None,
        now: Callable[[], datetime] = utcnow,
        workers: Workers | None = None,
        audit: AuditLog | None = None,
        index: CaseIndex | None = None,
    ) -> None:
        self._store = store
        self._engine = engine
        self._now = now
        self._files = files
        self._audit = audit
        # The orders, items and faxes as the database lists and counts them, without
        # opening an order. None: read from the store, every order whole, as before.
        self._index: CaseIndex = index if index is not None else StoreIndex(store)
        # Who an order can be given to. None: the host does not list them, so a manager
        # may give an order to any id, as before.
        self._workers = workers

    @property
    def inbox(self) -> Inbox:
        """The fax inbox: kinds, queues, copies and search (`application/inbox.py`)."""
        return Inbox(self._store, self._engine, workers=self._workers, now=self._now)

    @property
    def documents(self) -> CaseDocuments:
        """An order's Documents tab and its "What is waiting" summary
        (`application/case_documents.py`)."""
        return CaseDocuments(
            self._store, self._engine, workers=self._workers, audit=self._audit, now=self._now
        )

    async def attach(
        self,
        tenant_id: UUID,
        actor: Actor,
        case_id: UUID,
        files: Sequence[tuple[str, str, bytes]],
    ) -> tuple[AttachOutcome, ...]:
        """Attach files (name, content type, data) on an order, checked like an upload. Each
        is sorted and read like a fax and filed on this order without matching."""
        await self._hired(tenant_id)
        if len(files) > MAX_ATTACH:
            raise ValidationError(f"attach at most {MAX_ATTACH} files at once")
        checked = [
            FileToAttach(name, _fax_type(content_type, data), data)
            for name, content_type, data in files
        ]
        return await self.documents.attach(tenant_id, actor.user_id, case_id, checked)

    # ---- hiring and settings ------------------------------------------------------

    async def agent(self, tenant_id: UUID) -> IntakeAgent | None:
        return await self._store.agent(tenant_id)

    async def _named(
        self, tenant_id: UUID, rows: list[WorkRow], orders: dict[UUID, Order]
    ) -> list[WorkRow]:
        """Each row with its order's items named, in one read for the whole list."""
        pairs: list[tuple[Case, Order]] = []
        for row in rows:
            order = orders.get(row.case.order_id) if row.case.order_id is not None else None
            if order is not None:
                pairs.append((row.case, order))
        names = await self._engine.item_names(tenant_id, pairs)
        return [
            replace(row, item_words=items_words(names[row.case.order_id]))
            if row.case.order_id is not None and row.case.order_id in names
            else row
            for row in rows
        ]

    async def hire(self, tenant_id: UUID, actor: Actor) -> IntakeAgent:
        self._administrator(actor)
        existing = await self._store.agent(tenant_id)
        if existing is not None:
            return existing
        agent = IntakeAgent(tenant_id, self._now(), actor.user_id, Settings(), Branch())
        await self._store.save_agent(agent)
        accuracy = self._engine.accuracy
        if accuracy is not None and await accuracy.get(tenant_id) is None:
            # An organization that hires Intake from now on starts with the new accuracy
            # defaults: sends wait for a person at Suggest until it switches a channel on.
            now = self._now()
            await accuracy.save(
                tenant_id, new_organization(now, actor.user_id), at=now, by=actor.user_id
            )
        return agent

    async def save_settings(
        self, tenant_id: UUID, actor: Actor, settings: Settings, branch: Branch
    ) -> IntakeAgent:
        self._administrator(actor)
        agent = await self._hired(tenant_id)
        cleaned = clean_settings(settings)
        # The time the fax mailbox was set is kept by code, never taken from the browser:
        # only mail received after it is collected, so old mail is never read as faxes.
        old = agent.settings
        mailbox = cleaned.fax_mailbox.strip().lower()
        if not mailbox:
            start = None
        elif mailbox == old.fax_mailbox.strip().lower() and old.fax_start_at is not None:
            start = old.fax_start_at
        else:
            start = self._now()
        # GF11: the Configured checks switch is changed only on its own card, after its
        # preview (`application/configured_checks.py`): this save keeps it as it is.
        # GF15: so are the workflow endpoint and its switch (`application/endpoint.py`).
        cleaned = replace(
            cleaned,
            fax_start_at=start,
            configured_checks=old.configured_checks,
            endpoint_on=old.endpoint_on,
            endpoint=old.endpoint,
        )
        tidy = Branch(branch.name.strip()[:200], _digits(branch.npi), _digits(branch.tax_id))
        if tidy.npi and len(tidy.npi) != 10:
            raise ValidationError("an NPI has 10 digits")
        if tidy.tax_id and len(tidy.tax_id) != 9:
            raise ValidationError("a tax ID has 9 digits")
        agent = replace(agent, settings=cleaned, branch=tidy)
        await self._store.save_agent(agent)
        if cleaned.doctor_reminder_days != old.doctor_reminder_days:
            await self._move_reminders(tenant_id, old, cleaned)
        return agent

    async def _move_reminders(self, tenant_id: UUID, old: Settings, new: Settings) -> None:
        """The client changed the days between doctor reminders: each reminder already
        waiting on an order that follows the setting moves, with a line on its activity."""
        for found in await self._store.work_cases(tenant_id, finished_limit=0):
            if found.waiting_for != "doctor" or found.doctor_request.reminder_days is not None:
                continue
            case = await self._store.lock_case(tenant_id, found.id)
            if case is None:
                continue
            before = plan_of(
                case.doctor_request,
                reminders=old.doctor_reminders,
                days=old.doctor_reminder_days,
                text_patient=old.text_waiting_on_doctor,
            )
            moved = self._engine.moved_reminder(case, before.days, new)
            if moved is None:
                continue
            await self._store.save_case(replace(moved[0], updated_at=self._now()))
            await self._store.add_activity(
                Activity(
                    id=new_id(),
                    tenant_id=tenant_id,
                    case_id=case.id,
                    at=self._now(),
                    sub="document_chaser",
                    kind="info",
                    text=f"Your settings changed the days between reminders. {moved[1]}",
                )
            )

    # ---- watching -----------------------------------------------------------------

    async def live(self, tenant_id: UUID) -> LiveView:
        """The team at work. Counted by the database: no order is opened."""
        agent = await self._hired(tenant_id)
        rows = await self._index.rows(tenant_id, finished_limit=0)
        asking_by = await self._index.open_by_sub(tenant_id)
        activity = await self._store.activity(tenant_id, limit=40)
        unsorted_faxes = await self._index.unsorted_faxes(tenant_id)
        start, end = day_bounds(self._now(), agent.settings.time_zone)
        today = await self._index.faxes_between(tenant_id, start, end)
        live = [row for row in rows if row.state in ("running", "waiting", "needs_person")]
        last_said: dict[SubEmployee, str] = {}
        for line in activity:
            last_said.setdefault(line.sub, line.text)
        team: list[MemberView] = []
        for member in TEAM:
            mine = [row for row in live if row.owner == member.key]
            asking = asking_by.get(member.key, 0)
            unsorted = unsorted_faxes if member.key == "document_sorter" else 0
            busy = [row for row in mine if row.state != "needs_person"]
            if asking:
                state: MemberState = "needs_person"
                doing = f"{asking} waiting on a person"
            elif busy or unsorted:
                state = "working"
                doing = last_said.get(member.key, "Working")
            else:
                state, doing = "idle", "Idle"
            team.append(
                MemberView(
                    key=member.key,
                    name=member.name,
                    does=member.does,
                    duties=member.duties,
                    level=agent.settings.level(member.key),
                    state=state,
                    doing=doing,
                    orders=len(mine) + unsorted,
                    waiting_on_person=asking,
                )
            )
        finished, untouched = await self._index.untouched(tenant_id, finished_limit=FINISHED_SHOWN)
        return LiveView(
            team=tuple(team),
            activity=tuple(activity),
            faxes_today=today.received,
            in_progress=len(live),
            needs_you=sum(asking_by.values()),
            no_touch_percent=round(100 * untouched / finished) if finished else None,
        )

    async def board(self, tenant_id: UUID) -> tuple[Column, ...]:
        agent = await self._hired(tenant_id)
        cases = await self._store.work_cases(tenant_id, finished_limit=500)
        by_status: dict[str, list[Case]] = {}
        for case in cases:
            if case.state == "closed":
                continue
            by_status.setdefault(
                board_status(case.state, case.stage, case.reason, _chosen(case, agent)), []
            ).append(case)
        return tuple(
            Column(status, tuple(by_status.get(status.key, ())))
            for status in agent.settings.statuses
        )

    async def work(
        self,
        tenant_id: UUID,
        me: UUID | None = None,
        wanted: BoardFilter | None = None,
        view: WorkView | None = None,
    ) -> WorkList:
        """Every order with its status, age, order type, owner and the person it is
        assigned to, and the counts for the strip and the tiles above it. Every open order,
        however old, and the newest finished ones. "Today" is the client's day, in its own
        time zone. `wanted` narrows the rows by the filters the board uses (received days,
        assignee, payer, order type, people's queue); its statuses, tags, patient and
        search are not used here, and the counts are then of the narrowed rows.

        `view` is what the table shows of them (a status or every open one, a tile, a
        confidence) and which page: the counts are exact whatever the page, and only the
        orders on the page are opened."""
        agent = await self._hired(tenant_id)
        shown = view if view is not None else WorkView()
        paging = clean_paging(shown.offset, shown.limit)
        rows = await completed(
            self._store,
            tenant_id,
            await self._index.rows(tenant_id, finished_limit=FINISHED_SHOWN),
        )
        now = self._now()
        hours = agent.settings.sla_hours
        time_zone = agent.settings.time_zone
        start, end = day_bounds(now, time_zone)
        arrived_today = await self._index.faxes_between(tenant_id, start, end)
        today = local_day(now, time_zone)
        listed: list[_Listed] = []
        payers: set[str] = set()
        mine = queues_of(me, agent.settings.work_queues) if me is not None else ()
        for row in rows:
            if row.kind == "other" and row.state == "closed":
                # Pages that were not an order: kept with the fax, not worked.
                continue
            payer = row.payer()
            if payer:
                payers.add(payer)
            kind = row.order_type if row.has_order else ""
            arrived = row.received_at
            status = row.status()
            queue = queue_of(status, agent.settings)
            if wanted is not None and not fits_order(
                row,
                local_day(arrived, time_zone),
                payer=payer,
                order_type=kind,
                me=me or new_id(),
                wanted=wanted,
                queue=queue.key if queue is not None else "",
                my_queues=mine,
            ):
                continue
            listed.append(
                _Listed(
                    row,
                    status,
                    queue,
                    over_limit(status, arrived, now, hours),
                    local_day(arrived, time_zone) == today,
                )
            )
        counted: dict[str, int] = {}
        for item in listed:
            counted[item.status.key] = counted.get(item.status.key, 0) + 1
        waiting = [item for item in listed if item.status.open and item.row.state == "needs_person"]
        over = [item for item in listed if item.over]

        chosen = [item for item in listed if item.fits(shown.show, shown.tile)]
        levels: dict[str, int] = {"all": len(chosen)}
        for item in chosen:
            level = level_of(item.row)
            levels[level] = levels.get(level, 0) + 1
        if shown.confidence:
            chosen = [item for item in chosen if level_of(item.row) == shown.confidence]
        page = chosen[paging.offset : paging.offset + paging.limit]
        return WorkList(
            rows=tuple(await self._work_rows(tenant_id, page, now)),
            counts=tuple((status, counted.get(status.key, 0)) for status in WORK_STATUSES),
            open_count=sum(1 for item in listed if item.status.open),
            faxes_today=arrived_today.received,
            faxes_today_sorted=arrived_today.sorted,
            needs_person=len(waiting),
            needs_person_statuses=len({item.status.key for item in waiting}),
            over_limit=len(over),
            oldest_over=(
                age_words(now - min(item.row.received_at for item in over)) if over else ""
            ),
            ready_to_schedule=counted.get(READY.key, 0),
            sla_hours=hours,
            payers=await payer_choices(self._engine, tenant_id, payers),
            filtered=wanted is not None and wanted != BoardFilter(),
            total=len(chosen),
            offset=paging.offset,
            limit=paging.limit,
            confidence_counts=tuple(sorted(levels.items())),
        )

    async def _work_rows(
        self, tenant_id: UUID, page: Sequence[_Listed], now: datetime
    ) -> list[WorkRow]:
        """The work list's rows of one page: only these orders are opened."""
        cases = {
            case.id: case
            for case in await self._store.get_cases(tenant_id, [item.row.id for item in page])
        }
        orders = {
            order.id: order
            for order in await self._store.get_orders(
                tenant_id, [item.row.order_id for item in page if item.row.order_id is not None]
            )
        }
        types = {
            option.code: option.label
            for item in await self._engine.list_defs(tenant_id)
            if item.key == "order_type"
            for option in item.options
        }
        names = (
            {worker.user_id: worker.name for worker in await self._workers.who(tenant_id)}
            if self._workers is not None and page
            else {}
        )
        rows: list[WorkRow] = []
        for item in page:
            case = cases.get(item.row.id)
            if case is None:
                continue
            order = orders.get(case.order_id) if case.order_id is not None else None
            kind = order.extras.order_type if order is not None else ""
            arrived = item.row.received_at
            rows.append(
                WorkRow(
                    case=case,
                    status=item.status,
                    received_at=arrived,
                    age=age_words(now - arrived),
                    over=item.over,
                    today=item.today,
                    order_type=kind,
                    # The client's list names the type; without a code for it, Intake's word.
                    order_type_label=types.get(kind, kind)
                    or (KIND_LABEL[order.kind] if order is not None else ""),
                    assigned_name=names.get(case.assigned_to, "") if case.assigned_to else "",
                    queue=item.queue.key if item.queue is not None else "",
                    queue_name=item.queue.name if item.queue is not None else "",
                )
            )
        return await self._named(tenant_id, rows, orders)

    async def case(self, tenant_id: UUID, case_id: UUID) -> CaseView:
        agent = await self._hired(tenant_id)
        case = await self._store.get_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        plan = await self._engine.processes.plan(case, agent)
        custom = (
            plan.applied.process.custom(case.custom_step)
            if plan.applied is not None and case.custom_step
            else None
        )
        return CaseView(
            custom_step_label=custom.label if custom is not None else "",
            case=case,
            fax=await self._store.get_fax(tenant_id, case.fax_id),
            patient=(
                await self._engine.patients.get(tenant_id, case.patient_id)
                if case.patient_id
                else None
            ),
            order=await self._store.get_order(tenant_id, case.order_id) if case.order_id else None,
            items=tuple(await self._store.items(tenant_id, open_only=False, case_id=case.id)),
            activity=tuple(await self._store.activity(tenant_id, limit=200, case_id=case.id)),
            path=path_of(case, plan.agent.settings),
            status=board_status(case.state, case.stage, case.reason, _chosen(case, agent)),
        )

    async def pages(self, tenant_id: UUID, case_id: UUID) -> DocumentText:
        """The words of the case's own fax pages, with where each line sits, so a person can
        check a value against the page it came from."""
        return next(iter(await self.fax_pages(tenant_id, case_id)))[1]

    async def fax_pages(
        self, tenant_id: UUID, case_id: UUID
    ) -> tuple[tuple[UUID, DocumentText], ...]:
        """The words of every page on the order, by the fax each page is on: the case's own
        fax first, then each fax documents were filed from. A page number means a page of
        its own fax only. A filed fax whose words cannot be read is left out."""
        case = await self._store.get_case(tenant_id, case_id)
        fax = await self._store.get_fax(tenant_id, case.fax_id) if case else None
        if case is None or fax is None or self._files is None:
            raise NotFoundError("case not found")
        wanted: dict[UUID, set[int]] = {fax.id: set()}
        for document in case.documents:
            wanted.setdefault(document.fax_id or fax.id, set()).update(document.pages)
        found: list[tuple[UUID, DocumentText]] = []
        for fax_id, numbers in wanted.items():
            source = fax if fax_id == fax.id else await self._store.get_fax(tenant_id, fax_id)
            if source is None:
                continue
            try:
                text = words_from_json(await self._files.get(key=f"{source.file_key}.words.json"))
            except Exception:
                if source is fax:
                    raise
                continue
            found.append(
                (fax_id, DocumentText(tuple(p for p in text.pages if p.number in numbers)))
            )
        return tuple(found)

    async def places(self, tenant_id: UUID, case_id: UUID) -> tuple[Place, ...]:
        """For each value read from the fax, by its position in the case's values: the page
        and the box its words are on. Found again from the words of the pages, so a value
        whose words are not on the case's pages has no place."""
        case = await self._store.get_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        by_fax = {
            fax_id: pages_of(text) for fax_id, text in await self.fax_pages(tenant_id, case_id)
        }
        found: list[Place] = []
        for index, value in enumerate(case.values):
            # The value's own fax first, then the order's other faxes.
            home = value.fax_id or case.fax_id
            order = [home, *(fax_id for fax_id in by_fax if fax_id != home)]
            spot: tuple[UUID, int, Box] | None = None
            if value.source == "ai":
                for fax_id in order:
                    hint = value.page if fax_id == home else 0
                    hit = find_place(by_fax.get(fax_id, ()), value.quote, hint)
                    if hit is not None:
                        spot = (fax_id, hit[0], hit[1])
                        break
            if spot is not None:
                fax_id, page, box = spot
                found.append(Place(index, page, (box.left, box.top, box.right, box.bottom), fax_id))
            elif value.source == "ai" and value.page:
                # Its page only, with no box to draw.
                found.append(Place(index, value.page, None, home))
        return tuple(found)

    async def mark_requirement(
        self,
        tenant_id: UUID,
        actor: Actor,
        case_id: UUID,
        requirement: str,
        passed: bool | None,
        note: str,
    ) -> Case:
        await self._hired(tenant_id)
        return await self._engine.mark_requirement(
            tenant_id, case_id, requirement, passed, note, by=actor.user_id
        )

    async def recheck(self, tenant_id: UUID, actor: Actor, case_id: UUID) -> Case:
        """Re-run qualification and the Rx checks on the order ("Re-run checks")."""
        await self._hired(tenant_id)
        return await self._engine.recheck(tenant_id, case_id, by=actor.user_id)

    async def same_similar_on_file(
        self, tenant_id: UUID, case_id: UUID
    ) -> tuple[SameSimilarResult, ...]:
        """The Same or Similar checks on the file of the order's patient, newest first."""
        await self._hired(tenant_id)
        case = await self._store.get_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        if case.patient_id is None:
            return ()
        return await self._engine.patients.same_similar(tenant_id, case.patient_id)

    async def record_same_similar(
        self, tenant_id: UUID, actor: Actor, case_id: UUID, typed: ManualSameSimilar
    ) -> Case:
        """A Same or Similar result a person got by phone or from a portal, kept like an
        automatic one and shown as recorded by them (decision P31). The audit entry names
        the order, the source and the result, never the patient or the note."""
        await self._hired(tenant_id)
        name = ""
        if self._workers is not None:
            name = next(
                (
                    worker.name
                    for worker in await self._workers.who(tenant_id)
                    if worker.user_id == actor.user_id
                ),
                "",
            )
        case = await self._store.get_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        result = manual_result(
            typed, now=self._now(), by=actor.user_id, by_name=name, case_number=case.number
        )
        case = await self._engine.record_same_similar(tenant_id, case_id, result, by=actor.user_id)
        if self._audit is not None:
            await self._audit.record(
                AuditRecord(
                    actor_kind="user",
                    actor_id=actor.user_id,
                    action="intake.same_similar.recorded",
                    target_type="intake_case",
                    target_id=str(case_id),
                    detail={
                        "source": typed.source,
                        "result": "found" if result.similar_found else "clear",
                        "codes": len(result.codes),
                        "years": result.years,
                    },
                )
            )
        return case

    async def reclassify(
        self,
        tenant_id: UUID,
        actor: Actor,
        case_id: UUID,
        page: int,
        kind: str,
        fax_id: UUID | None = None,
    ) -> Case:
        await self._hired(tenant_id)
        return await self._engine.reclassify(
            tenant_id, case_id, page, kind, by=actor.user_id, fax_id=fax_id
        )

    async def match(
        self, tenant_id: UUID, item_id: UUID
    ) -> tuple[PatientDetails, tuple[MatchScore, ...]]:
        """For a "which patient" item: the patient as the fax gives them, and each patient
        on file the item offers, best score first, with the fields side by side. Built here,
        on the server, for a person who may see the order."""
        await self._hired(tenant_id)
        item = await self._store.get_item(tenant_id, item_id)
        if item is None:
            raise NotFoundError("item not found")
        if item.reason != "which_patient":
            raise ValidationError("this item is not about which patient an order is for")
        case = await self._store.get_case(tenant_id, item.case_id)
        if case is None:
            raise NotFoundError("case not found")
        patients: list[Patient] = []
        for choice in item.choices:
            try:
                patient_id = UUID(choice.key)
            except ValueError:
                continue
            patient = await self._engine.patients.get(tenant_id, patient_id)
            if patient is not None:
                patients.append(patient)
        details = details_of(case)
        return details, rank(details, patients)

    async def faxes(self, tenant_id: UUID) -> list[tuple[Fax, tuple[Case, ...]]]:
        await self._hired(tenant_id)
        faxes = await self._store.list_faxes(tenant_id, limit=100)
        cases = await self._store.cases_of_faxes(tenant_id, [fax.id for fax in faxes])
        by_fax: dict[UUID, list[Case]] = {}
        for case in cases:
            by_fax.setdefault(case.fax_id, []).append(case)
        return [(fax, tuple(sorted(by_fax.get(fax.id, ()), key=lambda c: c.part))) for fax in faxes]

    async def needs(self, tenant_id: UUID) -> list[tuple[NeedsYou, Case]]:
        """Every open item with its order, oldest first. For a screen, `needs_page`."""
        found, _total = await self.needs_page(tenant_id, offset=0, limit=10**6)
        return found

    async def needs_page(
        self,
        tenant_id: UUID,
        *,
        offset: int = 0,
        limit: int = NEEDS_PAGE,
        case_ids: Sequence[UUID] | None = None,
        categories: Sequence[str] | None = None,
    ) -> tuple[list[tuple[NeedsYou, Case]], int]:
        """One page of the open items, oldest first, each with its order, and how many
        are open in all (on these orders, when `case_ids` is given; of these exception
        categories, when `categories` is given, GF14). Only the page's orders are opened;
        nothing open is left out of the count."""
        await self._hired(tenant_id)
        if offset < 0 or limit < 1:
            raise ValidationError("a page starts at 0 and has at least one item")
        reasons = reasons_in(categories) if categories else None
        items, total = await self._index.open_items(
            tenant_id, offset=offset, limit=limit, case_ids=case_ids, reasons=reasons
        )
        cases = {
            case.id: case
            for case in await self._store.get_cases(tenant_id, [item.case_id for item in items])
        }
        return [(item, cases[item.case_id]) for item in items if item.case_id in cases], total

    async def open_by_category(self, tenant_id: UUID) -> dict[Category, int]:
        """GF14: how many items are open in each exception category, every category
        listed, for the Needs you list's counts."""
        await self._hired(tenant_id)
        return by_category(await self._index.open_by_reason(tenant_id))

    async def numbers(self, tenant_id: UUID, days: int = 30) -> Numbers:
        """The Numbers tiles for the last `days` days, counted by the database whole: no
        cap on the orders, faxes or items counted. An order saved before its field counts
        were kept (t_0061) is opened for them."""
        await self._hired(tenant_id)
        if not 1 <= days <= 365:
            raise ValidationError("days must be between 1 and 365")
        since = self._now() - timedelta(days=days)
        counts = await self._index.numbers(tenant_id, since=since)
        tally = counts.tally
        if counts.unknown:
            opened = await self._store.get_cases(tenant_id, list(counts.unknown))
            tally = added((tally, *(field_tally(case) for case in opened)))
        return Numbers(
            days=days,
            faxes=counts.faxes,
            faxes_by_email=counts.faxes_by_email,
            faxes_uploaded=counts.faxes_uploaded,
            cases=counts.cases,
            new_patients=counts.new_patients,
            existing_patients=counts.existing_patients,
            finished=counts.finished,
            needed_a_person=counts.needed_a_person,
            fields_corrected=counts.fields_corrected,
            waiting_now=counts.waiting_now,
            by_day=counts.by_day,
            calibration=calibration_of((tally,)),
            fields_confirmed=tally.person,
            by_category=tuple(by_category(dict(counts.items_by_reason)).items()),
            by_cause=tuple(by_cause(dict(counts.items_by_reason)).items()),
        )

    # ---- acting -------------------------------------------------------------------

    async def upload(
        self, tenant_id: UUID, actor: Actor, *, data: bytes, content_type: str, name: str
    ) -> list[Case]:
        """A person adds a fax by hand. It goes through the same steps as one that arrived."""
        await self._hired(tenant_id)
        kind = _fax_type(content_type, data)
        fax = await self._engine.receive(
            tenant_id, data=data, content_type=kind, source="upload", sender=name
        )
        cases = await self._engine.sort(tenant_id, fax.id)
        return [await self._engine.advance(tenant_id, case.id) for case in cases]

    async def start_typed(self, tenant_id: UUID, actor: Actor, referral: TypedReferral) -> Case:
        """A person starts a case from typed-in fields, with no document (a referral that
        came by phone). It goes through the same steps as one read from a fax."""
        await self._hired(tenant_id)
        case = await self._engine.start_typed(
            tenant_id, referral.values(), by=actor.user_id, sender="Typed in by staff"
        )
        return await self._engine.advance(tenant_id, case.id)

    async def resolve(
        self, tenant_id: UUID, actor: Actor, item_id: UUID, resolution: Resolution
    ) -> Case:
        await self._hired(tenant_id)
        return await self._engine.resolve(tenant_id, item_id, resolution, by=actor.user_id)

    async def setup_done(self, tenant_id: UUID, case_id: UUID) -> Case:
        await self._hired(tenant_id)
        return await self._engine.event(tenant_id, case_id, "setup_done")

    # ---- the patient and order records --------------------------------------------

    async def _lists(self, tenant_id: UUID) -> tuple[ListDef, ...]:
        return await self._engine.list_defs(tenant_id)

    async def record(
        self, tenant_id: UUID, case_id: UUID
    ) -> tuple[Case, Patient | None, Order | None]:
        """The patient and the order behind a case, as a person edits them."""
        case = await self._store.get_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        patient = (
            await self._engine.patients.get(tenant_id, case.patient_id) if case.patient_id else None
        )
        order = await self._store.get_order(tenant_id, case.order_id) if case.order_id else None
        return case, patient, order

    async def save_patient(
        self, tenant_id: UUID, actor: Actor, case_id: UUID, raw: Mapping[str, object]
    ) -> Patient:
        """Save the patient a person edited. The order case follows: its name, date of
        birth, address and primary insurance become what the person saved."""
        case, patient, _order = await self.record(tenant_id, case_id)
        if patient is None:
            raise ConflictError("this order has no patient yet")
        cleaned = clean_patient(raw, await self._lists(tenant_id), self._now().date())
        before = patient.details
        patient = replace(patient, details=replace(patient.details, **cast(Any, cleaned)))
        await self._engine.patients.save(patient)
        details = patient.details
        follows = {
            "patient_first_name": details.first_name,
            "patient_last_name": details.last_name,
            "patient_dob": details.dob,
            "patient_phone": details.phone or details.mobile,
            "patient_address": details.address,
            "patient_city": details.city,
            "patient_state": details.state,
            "patient_zip": details.zip,
            "member_id": details.member_id,
            "payer_name": details.payer_name,
            "group_number": details.group_number,
        }
        edited = self._engine.with_values(
            case, {name: value for name, value in follows.items() if value}
        )
        await self._engine.learn_edit(case, edited, by=actor.user_id)
        case = edited
        if any(getattr(before, name) != getattr(details, name) for name in INSURANCE_FIELDS):
            # Checks run ahead were made for the patient and the insurance as they were.
            case = replace(case, ahead=())
        await self._store.save_case(replace(case, updated_at=self._now()))
        return patient

    async def save_member(
        self,
        tenant_id: UUID,
        actor: Actor,
        case_id: UUID,
        *,
        member_id: str,
        group_number: str,
    ) -> Case:
        """The member ID and group number a person typed in the eligibility panel before
        running eligibility. They are the fields the Patient tab edits: the patient's
        primary insurance in force today, and the order's values. Without a patient on file
        yet, only the order's values change. Checks run ahead are dropped."""
        member = " ".join(member_id.split())
        group = " ".join(group_number.split())
        if not member:
            raise ValidationError("give the member ID")
        if len(member) > 45 or len(group) > 45:
            raise ValidationError("a member ID or group number is at most 45 characters")
        case, patient, _order = await self.record(tenant_id, case_id)
        if case.state in ("done", "closed"):
            raise ConflictError("this order is closed")
        if patient is not None:
            today = self._now().date()
            details = patient.details
            insurances = list(details.insurances)
            at = next(
                (
                    index
                    for index, policy in enumerate(insurances)
                    if policy.kind == "P" and policy.active_on(today)
                ),
                None,
            )
            if at is not None:
                insurances[at] = replace(insurances[at], policy_number=member, group_number=group)
            details = replace(
                details, member_id=member, group_number=group, insurances=tuple(insurances)
            )
            await self._engine.patients.save(replace(patient, details=details))
        edited = self._engine.with_values(case, {"member_id": member, "group_number": group})
        await self._engine.learn_edit(case, edited, by=actor.user_id)
        case = replace(edited, ahead=(), updated_at=self._now())
        await self._store.save_case(case)
        return case

    async def save_order(
        self, tenant_id: UUID, actor: Actor, case_id: UUID, raw: Mapping[str, object]
    ) -> Order:
        """Save the order a person edited: its type, doctor, items and instructions. The
        items are priced again from the fee schedule."""
        case, _patient, order = await self.record(tenant_id, case_id)
        if order is None:
            raise ConflictError("this order has not been created yet")
        if order.state != "open":
            raise ConflictError("a finished or cancelled order cannot be changed")
        extras = clean_order_extras(raw, await self._lists(tenant_id))
        if (
            extras.doctor_id
            and await self._engine.directory.person(tenant_id, UUID(extras.doctor_id)) is None
        ):
            raise ValidationError("that doctor is not in the directory")
        if (
            extras.facility_id
            and await self._engine.directory.place(tenant_id, UUID(extras.facility_id)) is None
        ):
            raise ValidationError("that facility is not in the directory")
        items = clean_items(raw.get("items"), await self._lists(tenant_id))
        npi = _digits(str(raw.get("physician_npi") or ""))
        if npi and len(npi) != 10:
            raise ValidationError("an NPI has 10 digits")
        chosen = kind_of(raw.get("order_kind"))
        if raw.get("order_kind") not in (None, "") and chosen is None:
            raise ValidationError(f"unknown order kind. Use {', '.join(ORDER_KINDS)}")
        if chosen is None:
            # Only "New setup" was sent, as before replacement and recertification.
            new_setup = raw.get("new_setup") is not False
            same = new_setup == order.new_setup
            chosen = order.kind if same else ("new_setup" if new_setup else "resupply")
        new_setup = chosen == "new_setup"
        # A person who changes the type, or chooses one Intake could not decide, decides it
        # from now on: Intake never changes it.
        if (
            chosen != order.kind
            or extras.order_type != order.extras.order_type
            or (order.extras.type_review and kind_of(raw.get("order_kind")) is not None)
        ):
            extras = replace(
                extras,
                type_reason="A person set the order type.",
                type_by="person",
                type_kind=chosen,
                type_review=False,
            )
        else:
            extras = replace(
                extras,
                type_reason=order.extras.type_reason,
                type_by=order.extras.type_by,
                type_kind=order.extras.type_kind,
                type_review=order.extras.type_review,
            )
        # What the hand-over did is Intake's record, never a person's field: it stays.
        extras = replace(extras, handover=order.extras.handover)
        order = replace(
            order,
            items=price(
                items,
                order.payer_id or case.payer_id,
                _date(str(raw.get("order_date") or "")),
                await self._store.fee_lines(tenant_id),
            ),
            physician_name=" ".join(str(raw.get("physician_name") or "").split())[:200],
            physician_npi=npi,
            order_date=_date(str(raw.get("order_date") or "")),
            signed_date=_date(str(raw.get("signed_date") or "")),
            new_setup=new_setup,
            extras=extras,
        )
        await self._store.save_order(order)
        follows = {
            "hcpcs_codes": ",".join(item.hcpcs for item in order.items),
            "icd10_codes": ",".join(
                dict.fromkeys(code for item in order.items for code in item.diagnoses)
            ),
            "physician_npi": order.physician_npi,
            "physician_name": order.physician_name,
            "physician_fax": extras.physician_fax,
            "physician_phone": extras.physician_phone,
            "order_date": order.order_date,
            "signed_date": order.signed_date,
            "length_of_need": str(extras.length_of_need) if extras.length_of_need else "",
        }
        edited = self._engine.with_values(
            case, {name: value for name, value in follows.items() if value}
        )
        await self._engine.learn_edit(case, edited, by=actor.user_id)
        case = edited
        await self._store.save_case(replace(case, updated_at=self._now()))
        return order

    # ---- fax triage, assignment and notes -----------------------------------------

    async def _allowed(self, tenant_id: UUID, key: str, code: str, what: str) -> str:
        code = code.strip()
        lists = await self._engine.list_defs(tenant_id)
        if not allows(lists, key, code):
            raise ValidationError(f"choose {what} from the list")
        return code

    def _may_give(self, actor: Actor, to: UUID | None) -> None:
        """Anyone may take work or put it back. Giving it to someone else is for admins."""
        if to is not None and to != actor.user_id:
            self._administrator(actor)

    async def _fax(self, tenant_id: UUID, fax_id: UUID) -> Fax:
        fax = await self._store.get_fax(tenant_id, fax_id)
        if fax is None:
            raise NotFoundError("fax not found")
        return fax

    async def triage_fax(
        self,
        tenant_id: UUID,
        actor: Actor,
        fax_id: UUID,
        *,
        priority: str,
        tag: str,
        comment: str,
        assigned_to: UUID | None,
    ) -> Fax:
        """Set who works a fax, how urgent it is, its tag and a comment."""
        fax = await self._fax(tenant_id, fax_id)
        if assigned_to != fax.assigned_to:
            self._may_give(actor, assigned_to)
        fax = replace(
            fax,
            priority=await self._allowed(tenant_id, "fax_priority", priority, "the priority"),
            tag=await self._allowed(tenant_id, "fax_tag", tag, "the tag"),
            comment=comment.strip()[:500],
            assigned_to=assigned_to,
        )
        await self._store.save_fax(fax)
        return fax

    async def reject_fax(
        self, tenant_id: UUID, actor: Actor, fax_id: UUID, *, reason: str, comment: str
    ) -> Fax:
        """A fax that is not for us, a duplicate, or unreadable. Its open orders are closed."""
        fax = await self._fax(tenant_id, fax_id)
        if fax.state == "rejected":
            raise ConflictError("this fax is already rejected")
        code = await self._allowed(tenant_id, "fax_reject_reason", reason, "the reason")
        if not code:
            raise ValidationError("say why the fax is rejected")
        for case in await self._store.cases_of_faxes(tenant_id, [fax.id]):
            if case.state in ("done", "closed"):
                continue
            for item in await self._store.items(tenant_id, case_id=case.id):
                await self._store.save_item(replace(item, state="withdrawn"))
            closed = replace(
                case,
                state="closed",
                reason=None,
                detail="The fax was rejected.",
                wait_until=None,
                waiting_for="",
                updated_at=self._now(),
            )
            await self._store.save_case(closed)
            # Its authorizations still open are cancelled, as when a person closes it (C4).
            await self._engine.order_closed(closed, by=actor.user_id)
        fax = replace(
            fax,
            state="rejected",
            reject_reason=code,
            comment=comment.strip()[:500] or fax.comment,
        )
        await self._store.save_fax(fax)
        return fax

    async def bulk_faxes(
        self,
        tenant_id: UUID,
        actor: Actor,
        fax_ids: Sequence[UUID],
        change: FaxBulkChange,
    ) -> list[Fax]:
        """Set the priority, tag, comment or assignee of many faxes at once, or reject
        them, by the same rules as one. Every fax and value is checked before any fax is
        changed. A fax already rejected is left as it is when rejecting."""
        unique = list(dict.fromkeys(fax_ids))
        if not unique:
            raise ValidationError("choose the faxes to change")
        if len(unique) > MAX_BULK_FAXES:
            raise ValidationError(f"change at most {MAX_BULK_FAXES} faxes at a time")
        if not change.asks_anything:
            raise ValidationError("say what to change on the faxes")
        faxes = [await self._fax(tenant_id, fax_id) for fax_id in unique]
        priority = (
            await self._allowed(tenant_id, "fax_priority", change.priority, "the priority")
            if change.priority is not None
            else None
        )
        tag = (
            await self._allowed(tenant_id, "fax_tag", change.tag, "the tag")
            if change.tag is not None
            else None
        )
        if change.assign and any(fax.assigned_to != change.assigned_to for fax in faxes):
            self._may_give(actor, change.assigned_to)
            if change.assigned_to is None and any(
                fax.assigned_to not in (None, actor.user_id) for fax in faxes
            ):
                # Taking a fax off someone else is giving work out, like assigning it.
                self._administrator(actor)
        if change.reject_reason is not None:
            code = await self._allowed(
                tenant_id, "fax_reject_reason", change.reject_reason, "the reason"
            )
            if not code:
                raise ValidationError("say why the faxes are rejected")
        done: list[Fax] = []
        for fax in faxes:
            changed = replace(
                fax,
                priority=fax.priority if priority is None else priority,
                tag=fax.tag if tag is None else tag,
                comment=fax.comment if change.comment is None else change.comment.strip()[:500],
                assigned_to=change.assigned_to if change.assign else fax.assigned_to,
            )
            if changed != fax:
                await self._store.save_fax(changed)
            if change.reject_reason is not None and changed.state != "rejected":
                changed = await self.reject_fax(
                    tenant_id,
                    actor,
                    changed.id,
                    reason=change.reject_reason,
                    comment=change.reject_comment,
                )
            done.append(changed)
        return done

    async def index_fax_words(self, tenant_id: UUID, *, limit: int = 500) -> int:
        """Put the words already read on the newest faxes into documents' search index: for
        faxes read before the index existed. A fax never read, or whose words were not
        kept, is passed over. How many were indexed."""
        if self._files is None:
            raise ServiceUnavailableError("Fax files are not connected yet")
        done = 0
        for fax in await self._store.list_faxes(tenant_id, limit=max(1, min(limit, 2000))):
            try:
                text = words_from_json(await self._files.get(key=f"{fax.file_key}.words.json"))
            except Exception:  # Never read, or the words were not kept.
                continue
            await self._store.index_fax_words(
                tenant_id,
                fax.id,
                fax.version,
                ["\n".join(line.text for line in page.lines) for page in text.pages],
            )
            done += 1
        return done

    async def restore_fax(self, tenant_id: UUID, actor: Actor, fax_id: UUID) -> list[Case]:
        """Take a rejected or unreadable fax back in. It is sorted and read again."""
        fax = await self._fax(tenant_id, fax_id)
        if fax.state not in ("rejected", "failed"):
            raise ConflictError("only a rejected or unreadable fax can be taken back in")
        await self._store.save_fax(replace(fax, state="received", reject_reason="", problem=""))
        cases = await self._engine.sort(tenant_id, fax.id)
        return [await self._engine.advance(tenant_id, case.id) for case in cases]

    async def assign_case(
        self, tenant_id: UUID, actor: Actor, case_id: UUID, to: UUID | None
    ) -> Case:
        """Take an order, put it back, or (a manager) give it to someone or take it off
        them. A person it is given to must be allowed to work intake orders, when the host
        lists who is. The activity says who did it, by ids only."""
        case = await self._store.get_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        await self._may_assign(tenant_id, actor, (case,), to)
        return await self._assign(case, actor, to)

    async def _may_assign(
        self, tenant_id: UUID, actor: Actor, cases: Sequence[Case], to: UUID | None
    ) -> None:
        self._may_give(actor, to)
        if to is None and any(case.assigned_to not in (None, actor.user_id) for case in cases):
            # Taking an order off someone else is giving work out, like assigning it.
            self._administrator(actor)
        if (
            to is not None
            and to != actor.user_id
            and self._workers is not None
            and to not in {worker.user_id for worker in await self._workers.who(tenant_id)}
        ):
            raise ValidationError("that person cannot work intake orders")

    async def _assign(self, case: Case, actor: Actor, to: UUID | None) -> Case:
        if to == case.assigned_to:
            return case
        tenant_id = case.tenant_id
        case = replace(case, assigned_to=to, updated_at=self._now())
        await self._store.save_case(case)
        await self._store.add_activity(
            Activity(
                id=new_id(),
                tenant_id=tenant_id,
                case_id=case.id,
                at=self._now(),
                sub="intake",
                kind="info",
                text=assignment_words(actor.user_id, to),
            )
        )
        return case

    async def assign_cases(
        self, tenant_id: UUID, actor: Actor, case_ids: Sequence[UUID], to: UUID | None
    ) -> list[Case]:
        """Assign several orders from the board at once, by the same rules as one. Every
        order is checked before any is changed."""
        unique = list(dict.fromkeys(case_ids))
        if not unique:
            raise ValidationError("choose the orders to assign")
        if len(unique) > MAX_BULK_ASSIGN:
            raise ValidationError(f"assign at most {MAX_BULK_ASSIGN} orders at once")
        found = {case.id: case for case in await self._store.get_cases(tenant_id, unique)}
        if len(found) != len(unique):
            raise NotFoundError("case not found")
        await self._may_assign(tenant_id, actor, tuple(found.values()), to)
        return [await self._assign(found[case_id], actor, to) for case_id in unique]

    async def notes(self, tenant_id: UUID, case_id: UUID) -> list[Note]:
        return await self._store.notes(tenant_id, case_id=case_id)

    async def add_note(
        self,
        tenant_id: UUID,
        actor: Actor,
        case_id: UUID,
        *,
        text: str,
        kind: str = "",
        reason: str = "",
        severity: str = "",
        assigned_to: UUID | None = None,
        needed_by: str = "",
    ) -> Note:
        if await self._store.get_case(tenant_id, case_id) is None:
            raise NotFoundError("case not found")
        body = text.strip()
        if not body:
            raise ValidationError("write the note")
        if len(body) > 4000:
            raise ValidationError("a note can be at most 4,000 characters")
        self._may_give(actor, assigned_to)
        note = Note(
            id=new_id(),
            tenant_id=tenant_id,
            case_id=case_id,
            kind=await self._allowed(tenant_id, "note_type", kind, "the note type"),
            reason=await self._allowed(tenant_id, "note_reason", reason, "the reason"),
            severity=await self._allowed(tenant_id, "note_severity", severity, "the severity"),
            text=body,
            created_by=actor.user_id,
            created_at=self._now(),
            assigned_to=assigned_to,
            needed_by=_date(needed_by),
        )
        await self._store.add_note(note)
        return note

    async def close_note(self, tenant_id: UUID, actor: Actor, note_id: UUID) -> Note:
        note = await self._store.get_note(tenant_id, note_id)
        if note is None:
            raise NotFoundError("note not found")
        if note.state == "closed":
            return note
        note = replace(note, state="closed", closed_at=self._now(), closed_by=actor.user_id)
        await self._store.save_note(note)
        return note

    async def mine(self, tenant_id: UUID, actor: Actor, *, limit: int = MINE_PAGE) -> MyWork:
        """Everything given to this person: faxes, orders, items to settle and open notes.
        At most `limit` orders and `limit` items, the newest orders and the oldest items,
        with how many there are in all; only those orders are opened."""
        await self._hired(tenant_id)
        me = actor.user_id
        rows = [
            row
            for row in await self._index.rows(tenant_id, finished_limit=0, assigned_to=me)
            if row.state not in ("done", "closed")
        ]
        items, items_total = await self._index.open_items(
            tenant_id, offset=0, limit=limit, assigned_to=me
        )
        notes = [
            note
            for note in await self._store.notes(tenant_id, open_only=True)
            if note.assigned_to == me
        ]
        wanted = [row.id for row in rows[:limit]]
        wanted += [line.case_id for line in (*items, *notes)]
        by_id = {case.id: case for case in await self._store.get_cases(tenant_id, wanted)}
        return MyWork(
            faxes=tuple(
                fax
                for fax in await self._store.list_faxes(tenant_id, limit=500)
                if fax.assigned_to == me and fax.state not in ("rejected", "merged")
            ),
            cases=tuple(by_id[row.id] for row in rows[:limit] if row.id in by_id),
            items=tuple((item, by_id[item.case_id]) for item in items if item.case_id in by_id),
            notes=tuple((note, by_id[note.case_id]) for note in notes if note.case_id in by_id),
            cases_total=len(rows),
            items_total=items_total,
        )

    # ---- rules, fee schedule and payers -------------------------------------------

    async def rule_sets(self, tenant_id: UUID) -> list[RuleSet]:
        """Every version ever approved, each saying whether it applies today."""
        return sorted(
            await self._store.rule_sets(tenant_id, every_version=True),
            key=lambda rule: (rule.hcpcs, rule.payer_id, rule.source, -rule.version),
        )

    async def save_rule_set(
        self,
        tenant_id: UUID,
        actor: Actor,
        *,
        hcpcs: str,
        payer_id: str,
        name: str,
        requirements: Sequence[Requirement],
        source: RuleSource = "client",
    ) -> RuleSet:
        """Saving never changes a rule set in place: it adds the next version, so every
        past result can still be traced to the rules that produced it. The administrator
        saving it approves it, and it applies from today."""
        self._administrator(actor)
        code = normalise("code", hcpcs)
        if not code:
            raise ValidationError("give the HCPCS code these rules are for")
        payer = payer_id.strip()
        versions = [
            rule.version
            for rule in await self._store.rule_sets(tenant_id, every_version=True)
            if (rule.hcpcs, rule.payer_id, rule.source) == (code, payer, source)
        ]
        rule_set = RuleSet(
            id=new_id(),
            source=source,
            hcpcs=code,
            payer_id=payer,
            version=max(versions, default=0) + 1,
            requirements=clean_requirements(requirements),
            name=name.strip()[:200],
        )
        return await self._store.save_rule_set(tenant_id, rule_set, by=actor.user_id)

    async def fee_lines(self, tenant_id: UUID) -> list[FeeLine]:
        return sorted(
            await self._store.fee_lines(tenant_id), key=lambda line: (line.hcpcs, line.payer_id)
        )

    async def save_fee_lines(
        self, tenant_id: UUID, actor: Actor, lines: Sequence[FeeLine]
    ) -> list[FeeLine]:
        self._administrator(actor)
        lists = await self._lists(tenant_id)
        cleaned: list[FeeLine] = []
        for line in lines:
            code = normalise("code", line.hcpcs)
            if not code:
                raise ValidationError("each fee line needs an HCPCS code")
            if line.charge_cents < 0 or line.max_units < 0:
                raise ValidationError(f"the charge and units for {code} cannot be negative")
            begins, ends = _date(line.begins), _date(line.ends)
            if begins and ends and ends < begins:
                raise ValidationError(f"the end date for {code} is before its start date")
            price_type = line.price_type.strip()
            if not allows(lists, "price_type", price_type):
                raise ValidationError(f"choose rental or purchase for {code} from the list")
            cleaned.append(
                replace(
                    line,
                    hcpcs=code,
                    payer_id=line.payer_id.strip(),
                    begins=begins,
                    ends=ends,
                    price_type=price_type,
                )
            )
        await self._store.replace_fee_lines(tenant_id, cleaned)
        return cleaned

    async def payers(self, tenant_id: UUID) -> list[Payer]:
        return sorted(await self._engine.payers.all(tenant_id), key=lambda p: p.name.casefold())

    async def save_payers(
        self, tenant_id: UUID, actor: Actor, payers: Sequence[Payer]
    ) -> list[Payer]:
        """Save the whole payer list. `coverage` keeps it and checks each payer."""
        self._administrator(actor)
        return await self._engine.payers.replace_all(tenant_id, payers)

    # ---- the doctor and facility directories ----------------------------------------

    async def doctors(
        self,
        tenant_id: UUID,
        *,
        query: str = "",
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Doctor], int]:
        """One page of the doctor directory. Inactive doctors only when asked for, so a
        person choosing a doctor is not offered one. The `directory` module keeps them."""
        return await self._engine.directory.people(
            tenant_id, query=query, include_inactive=include_inactive, limit=limit, offset=offset
        )

    async def add_doctor(self, tenant_id: UUID, actor: Actor, doctor: Doctor) -> Doctor:
        """A person adds a doctor. The same NPI twice, or the same name and fax without an
        NPI, is refused with the entry already there."""
        self._administrator(actor)
        return await self._engine.directory.add_person(tenant_id, actor.user_id, doctor)

    async def save_doctor(
        self, tenant_id: UUID, actor: Actor, doctor_id: UUID, doctor: Doctor
    ) -> Doctor:
        """A person changes a doctor. Who added it, and when, stay as they were."""
        self._administrator(actor)
        return await self._engine.directory.change_person(
            tenant_id, actor.user_id, doctor_id, doctor
        )

    async def set_doctor_active(
        self, tenant_id: UUID, actor: Actor, doctor_id: UUID, active: bool
    ) -> Doctor:
        """A doctor is never deleted: deactivating keeps it on the orders it is on."""
        self._administrator(actor)
        return await self._engine.directory.set_person_active(
            tenant_id, actor.user_id, doctor_id, active
        )

    async def facilities(
        self,
        tenant_id: UUID,
        *,
        query: str = "",
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Facility], int]:
        return await self._engine.directory.places(
            tenant_id, query=query, include_inactive=include_inactive, limit=limit, offset=offset
        )

    async def add_facility(self, tenant_id: UUID, actor: Actor, facility: Facility) -> Facility:
        self._administrator(actor)
        return await self._engine.directory.add_place(tenant_id, actor.user_id, facility)

    async def save_facility(
        self, tenant_id: UUID, actor: Actor, facility_id: UUID, facility: Facility
    ) -> Facility:
        self._administrator(actor)
        return await self._engine.directory.change_place(
            tenant_id, actor.user_id, facility_id, facility
        )

    async def set_facility_active(
        self, tenant_id: UUID, actor: Actor, facility_id: UUID, active: bool
    ) -> Facility:
        self._administrator(actor)
        return await self._engine.directory.set_place_active(
            tenant_id, actor.user_id, facility_id, active
        )

    async def opportunity_rules(self, tenant_id: UUID) -> list[OpportunityRule]:
        return await self._store.opportunity_rules(tenant_id)

    async def save_opportunity_rules(
        self, tenant_id: UUID, actor: Actor, rules: Sequence[OpportunityRule]
    ) -> list[OpportunityRule]:
        self._administrator(actor)
        cleaned = [
            OpportunityRule(normalise("code", rule.icd_prefix), rule.suggestion.strip()[:300])
            for rule in rules
        ]
        if any(not rule.icd_prefix or not rule.suggestion for rule in cleaned):
            raise ValidationError("each opportunity needs a diagnosis code and a suggestion")
        await self._store.replace_opportunity_rules(tenant_id, cleaned)
        return cleaned

    async def opportunities(self, tenant_id: UUID) -> list[Opportunity]:
        return await self._store.opportunities(tenant_id)

    async def dismiss_opportunity(self, tenant_id: UUID, opportunity_id: UUID) -> None:
        await self._store.dismiss_opportunity(tenant_id, opportunity_id)

    # ---- dropdown lists -----------------------------------------------------------

    async def lists(self, tenant_id: UUID) -> tuple[tuple[ListDef, bool], ...]:
        """Every dropdown list with its values, and whether this client changed it."""
        overrides = await self._engine.lists.overrides(tenant_id)
        return tuple((item, item.key in overrides) for item in merged(overrides))

    async def save_list(
        self, tenant_id: UUID, actor: Actor, key: str, options: Sequence[Option]
    ) -> None:
        self._administrator(actor)
        if key not in BY_KEY:
            raise NotFoundError("there is no such list")
        await self._engine.lists.save(tenant_id, key, options)

    async def reset_list(self, tenant_id: UUID, actor: Actor, key: str) -> None:
        self._administrator(actor)
        if key not in BY_KEY:
            raise NotFoundError("there is no such list")
        await self._engine.lists.reset(tenant_id, key)

    # ---- helpers ------------------------------------------------------------------

    async def _hired(self, tenant_id: UUID) -> IntakeAgent:
        agent = await self._store.agent(tenant_id)
        if agent is None:
            raise NotFoundError("the Intake employee is not hired")
        return agent

    @staticmethod
    def _administrator(actor: Actor) -> None:
        if not actor.administrator:
            raise PermissionDeniedError("only an owner or admin can change this")


def assignment_words(by: UUID, to: UUID | None) -> str:
    """The activity line for an assignment: who did it and to whom, by ids only. No
    patient detail."""
    if to is None:
        return f"User {by} took the order off its assignee."
    if to == by:
        return f"User {by} took the order."
    return f"User {by} assigned the order to user {to}."


def _fax_type(content_type: str, data: bytes) -> str:
    """The file's type when it can be taken as a fax: a PDF, TIFF, PNG, JPEG or plain text
    file, not empty and at most 25 MB."""
    kind = content_type.split(";")[0].strip().lower()
    if kind not in FAX_TYPES:
        raise ValidationError("upload a PDF, TIFF, PNG or JPEG file")
    if not data:
        raise ValidationError("the file is empty")
    if len(data) > MAX_FAX_BYTES:
        raise ValidationError("the file is larger than 25 MB")
    return kind


def _digits(text: str) -> str:
    return "".join(character for character in text if character.isdigit())


def _date(text: str) -> str:
    if not text.strip():
        return ""
    value = normalise("date", text)
    if not value:
        raise ValidationError(f"'{text}' is not a date")
    return value
