"""The order board: a column per board status, filtered and searched on the server.

The board lists the orders it always listed (every open one and the newest finished
ones) as plain rows from the database (`application/lists.py`), narrows them by the
person's filter, counts every column and confidence exactly, and opens only the orders on
the page shown: each column pages on its own ("Show more"). A patient search asks
`contacts` by its sealed fingerprints for patients on file and compares the fingerprints
of the names read on each order; no patient table is read whole and no order is opened
for it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID

import structlog

from connect.modules.intake.application.desk import path_of, payer_choices
from connect.modules.intake.application.engine import Engine
from connect.modules.intake.application.item_names import items_words
from connect.modules.intake.application.lists import (
    CaseIndex,
    CaseRow,
    StoreIndex,
    clean_paging,
    completed,
    level_of,
)
from connect.modules.intake.application.ports import IntakeAgent, Store, Worker, Workers
from connect.modules.intake.domain.board import (
    BoardFilter,
    asks_for_patient,
    fits_order,
    fits_patient,
    patient_search,
    progress,
    reference_match,
)
from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.lists import ListDef
from connect.modules.intake.domain.process import Applied, effective_settings, process_of
from connect.modules.intake.domain.queue import (
    WorkStatus,
    age_words,
    local_day,
    queue_of,
)
from connect.modules.intake.domain.work_queues import StaffQueue, queues_of
from connect.modules.intake.domain.workflow import Status, board_status
from connect.platform.common.errors import NotFoundError, ValidationError
from connect.platform.common.time import utcnow

_log = structlog.get_logger(__name__)

FINISHED_ON_BOARD = 500
"""Finished and closed orders the board reads, the newest. Open ones are all read."""
PER_COLUMN = 50
"""Cards in a column's first page. "Show more" asks for the next ones of that column."""


@dataclass(frozen=True, slots=True)
class BoardCard:
    case: Case
    status: WorkStatus
    received_at: datetime
    """When the fax arrived. The order's age counts from here."""
    age: str
    tag: str
    """The tag a person gave the order's fax, as a code of the fax tag list."""
    done: int
    """Stages finished."""
    total: int
    """Stages in this order's process. A stage switched off does not count."""
    queue: StaffQueue | None = None
    """The people's queue its work status goes to. None when Intake works it alone."""
    item_words: str = ""
    """The order's items named (P30). Empty before there is an order."""


@dataclass(frozen=True, slots=True)
class BoardColumn:
    status: Status
    cards: tuple[BoardCard, ...]
    """One page of the column's cards."""
    total: int = 0
    """How many cards the column has in all, with the filters."""
    offset: int = 0
    """Where the page starts in the column."""


@dataclass(frozen=True, slots=True)
class Choice:
    key: str
    label: str


@dataclass(frozen=True, slots=True)
class BoardView:
    columns: tuple[BoardColumn, ...]
    wanted: BoardFilter
    """The filter as cleaned and applied."""
    shown: int
    confidence_counts: tuple[tuple[str, int], ...]
    """For each confidence level, and "all", how many orders fit every other filter."""
    payers: tuple[Choice, ...]
    """The payers of the orders the board read, for the payer filter."""
    tags: tuple[Choice, ...]
    order_types: tuple[Choice, ...]
    per_column: int = 0
    """The most cards a column's page has."""


class OrderBoard:
    def __init__(
        self,
        store: Store,
        engine: Engine,
        *,
        workers: Workers | None = None,
        now: Callable[[], datetime] = utcnow,
        index: CaseIndex | None = None,
    ) -> None:
        self._store = store
        self._engine = engine
        self._workers = workers
        self._now = now
        # The orders as the database lists them, without opening them. None: read from
        # the store, every order whole, as before.
        self._index: CaseIndex = index if index is not None else StoreIndex(store)

    async def workers(self, tenant_id: UUID, me: UUID) -> tuple[Worker, ...]:
        """Who an order can be assigned to, by name. Without the host's list, only the
        person asking, who may always take an order."""
        if self._workers is None:
            return (Worker(me, ""),)
        return tuple(sorted(await self._workers.who(tenant_id), key=lambda w: w.name.casefold()))

    async def view(
        self,
        tenant_id: UUID,
        me: UUID,
        wanted: BoardFilter,
        *,
        per_column: int = PER_COLUMN,
        column: str = "",
        offset: int = 0,
    ) -> BoardView:
        """The board: every column's count exact, and its first `per_column` cards. With
        `column`, only that column's cards from `offset` ("Show more"); the other columns
        keep their counts and no cards. Only the orders on the page are opened."""
        agent = await self._store.agent(tenant_id)
        if agent is None:
            raise NotFoundError("the Intake employee is not hired")
        paging = clean_paging(offset, per_column)
        keys = [status.key for status in agent.settings.statuses]
        if column and column not in keys:
            raise ValidationError("choose a column of the board")
        search = patient_search(wanted.search) if wanted.search else None
        if search is not None and not asks_for_patient(search):
            search = None
        rows = await self._index.rows(tenant_id, finished_limit=FINISHED_ON_BOARD, search=search)
        rows = await completed(self._store, tenant_id, rows, search)
        time_zone = agent.settings.time_zone
        now = self._now()
        found_patients = await self._found_patients(tenant_id, wanted.search)
        mine = frozenset(queues_of(me, agent.settings.work_queues))

        fitting: list[tuple[CaseRow, WorkStatus]] = []
        for row in rows:
            if row.kind == "other" and row.state == "closed":
                # Pages that were not an order: kept with the fax, not worked.
                continue
            status = row.status()
            queue = queue_of(status, agent.settings)
            if not self._fits(
                row,
                status,
                local_day(row.received_at, time_zone),
                row.tag,
                me,
                wanted,
                queue=queue.key if queue is not None else "",
                my_queues=mine,
            ):
                continue
            if wanted.search and not self._searched(row, wanted.search, found_patients):
                continue
            fitting.append((row, status))

        counts: dict[str, int] = {"all": len(fitting)}
        for row, _status in fitting:
            level = level_of(row)
            counts[level] = counts.get(level, 0) + 1
        if wanted.confidence:
            fitting = [item for item in fitting if level_of(item[0]) == wanted.confidence]

        by_column: dict[str, list[tuple[CaseRow, WorkStatus]]] = {}
        for row, status in fitting:
            key = board_status(row.state, row.stage, row.reason, _chosen(row.board, agent))
            by_column.setdefault(key, []).append((row, status))
        pages: dict[str, list[tuple[CaseRow, WorkStatus]]] = {}
        for key in keys:
            if column and key != column:
                pages[key] = []
                continue
            start = paging.offset if column else 0
            pages[key] = by_column.get(key, [])[start : start + paging.limit]
        cards = await self._cards(
            tenant_id, agent, [item for page in pages.values() for item in page], now
        )

        lists = await self._engine.list_defs(tenant_id)
        return BoardView(
            columns=tuple(
                BoardColumn(
                    status,
                    tuple(cards[row.id] for row, _s in pages[status.key] if row.id in cards),
                    total=len(by_column.get(status.key, ())),
                    offset=paging.offset if column == status.key else 0,
                )
                for status in agent.settings.statuses
            ),
            wanted=wanted,
            shown=len(fitting),
            confidence_counts=tuple(sorted(counts.items())),
            payers=await self._payers(tenant_id, rows),
            tags=_options(lists, "fax_tag"),
            order_types=_options(lists, "order_type"),
            per_column=paging.limit,
        )

    async def _cards(
        self,
        tenant_id: UUID,
        agent: IntakeAgent,
        page: list[tuple[CaseRow, WorkStatus]],
        now: datetime,
    ) -> dict[UUID, BoardCard]:
        """The cards of the orders on the page: only these are opened."""
        cases = {
            case.id: case
            for case in await self._store.get_cases(tenant_id, [row.id for row, _s in page])
        }
        orders = {
            order.id: order
            for order in await self._store.get_orders(
                tenant_id, [row.order_id for row, _s in page if row.order_id is not None]
            )
        }
        named = await self._engine.item_names(
            tenant_id,
            [
                (case, orders[case.order_id])
                for case in cases.values()
                if case.order_id is not None and case.order_id in orders
            ],
        )
        applied: dict[UUID, Applied | None] = {}
        found: dict[UUID, BoardCard] = {}
        for row, status in page:
            case = cases.get(row.id)
            if case is None:
                continue
            done, total = await self._progress(case, agent, applied)
            found[row.id] = BoardCard(
                case,
                status,
                row.received_at,
                age_words(now - row.received_at),
                row.tag,
                done,
                total,
                queue_of(status, agent.settings),
                item_words=items_words(named.get(case.order_id, {}))
                if case.order_id is not None
                else "",
            )
        return found

    # ---- filters ------------------------------------------------------------------

    @staticmethod
    def _fits(
        row: CaseRow,
        status: WorkStatus,
        received: date,
        tag: str,
        me: UUID,
        wanted: BoardFilter,
        *,
        queue: str = "",
        my_queues: frozenset[str] = frozenset(),
    ) -> bool:
        if status.key not in wanted.statuses:
            return False
        if not fits_patient(row, wanted.patient):
            return False
        if wanted.tags and tag not in wanted.tags:
            return False
        return fits_order(
            row,
            received,
            payer=row.payer(),
            order_type=row.order_type if row.has_order else "",
            me=me,
            wanted=wanted,
            queue=queue,
            my_queues=my_queues,
        )

    async def _found_patients(self, tenant_id: UUID, search: str) -> frozenset[UUID]:
        """Patients on file a search names, found by `contacts` fingerprints."""
        if not search or not asks_for_patient(patient_search(search)):
            return frozenset()
        try:
            return await self._engine.patients.search_ids(tenant_id, search)
        except ValidationError:
            return frozenset()

    @staticmethod
    def _searched(row: CaseRow, search: str, found_patients: frozenset[UUID]) -> bool:
        references = (
            row.number,
            row.reference,
            row.form_reference,
            row.order_number if row.has_order else "",
        )
        if reference_match(search, references):
            return True
        if row.patient_id is not None and row.patient_id in found_patients:
            return True
        return bool(row.name_hit)

    # ---- progress -----------------------------------------------------------------

    async def _progress(
        self, case: Case, agent: IntakeAgent, applied: dict[UUID, Applied | None]
    ) -> tuple[int, int]:
        """Stages finished of the stages in the process the order last ran with. Each
        process version is read once per board."""
        process: Applied | None = None
        key = case.process_id
        if key is not None:
            if key not in applied:
                applied[key] = await self._applied(case.tenant_id, key)
            process = applied[key]
        settings = effective_settings(agent.settings, process, case.stage, case.marks)
        return progress(step.state for step in path_of(case, settings))

    async def _applied(self, tenant_id: UUID, rule_set_id: UUID) -> Applied | None:
        found = await self._store.process_set(tenant_id, rule_set_id)
        if found is None:
            return None
        try:
            return Applied(process_of(found.body), str(found.id), found.version, found.name)
        except ValidationError:
            _log.warning("intake.board_process_unreadable", rule_set_id=str(rule_set_id))
            return None

    async def _payers(self, tenant_id: UUID, rows: list[CaseRow]) -> tuple[Choice, ...]:
        ids = {payer for row in rows if (payer := row.payer())}
        found = await payer_choices(self._engine, tenant_id, ids)
        return tuple(Choice(key, label) for key, label in found)


def _chosen(board: str, agent: IntakeAgent) -> str:
    keys = {status.key for status in agent.settings.statuses}
    return board if board in keys else ""


def _options(lists: tuple[ListDef, ...], key: str) -> tuple[Choice, ...]:
    for item in lists:
        if item.key == key:
            return tuple(Choice(o.code, o.label) for o in item.options if o.active)
    return ()
