"""Stock matched to an order before delivery.

When an order reaches the schedule step, stock is held for each of its lines through the
line's catalogue item (`domain/catalogue.py`: matched by its HCPCS code, or chosen by a
person), by `inventory` through `orders` (`StockHolds`). Inventory picks the serial number
of a serialised item and the lot that expires first; every change is its own movement,
recorded as done by the Intake employee.

- A line with no catalogue item (none billed under its code, or a person said "no item")
  holds nothing and does not wait.
- A line with several items that fit waits for a person to choose one on the Order tab.
- Not enough stock: the order's paperwork is not touched; only the delivery waits, with a
  "Not enough stock for <item>" item (the item's code and name, never patient detail). "Try
  again" holds once stock came in; a person may also go on without holding stock.
- What is held is given back when the order is cancelled (by `orders` itself) or when the
  case is closed (`release_closed`, on the background pass).

In Shadow nothing is held: holding stock changes a record outside the order.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from uuid import UUID

import structlog

from connect.modules.intake.application.ports import (
    Catalogue,
    HeldStock,
    StockHolds,
    StockLine,
    Store,
)
from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.catalogue import (
    LINE_STATE_LABEL,
    CatalogueItem,
    LineMatch,
    match_lines,
    picks_of,
)
from connect.modules.intake.domain.orders import Order
from connect.platform.common.errors import NotFoundError, ServiceUnavailableError

_log = structlog.get_logger()

STOCK_HELD = "stock_held"
"""Case mark: the stock for the order's lines is held (or none was needed)."""
STOCK_TRIED = "stock_tried"
"""Case mark: stock was asked for at least once, so some may be held."""
STOCK_SKIPPED = "stock_skipped"
"""Case mark: a person said to go on without holding stock."""
STOCK_RELEASED = "stock_released"
"""Case mark: the case was closed and what was held was given back."""
SWEEP_DAYS = 60
"""How far back closed cases are looked at for stock to give back."""


def label_of(item: CatalogueItem) -> str:
    return f"{item.code} {item.name}".strip()[:120]


@dataclass(frozen=True, slots=True)
class StockPlan:
    lines: tuple[StockLine, ...] = ()
    undecided: tuple[str, ...] = ()
    """Words for each line where several items fit and nobody chose one."""
    matches: tuple[LineMatch, ...] = ()


def plan_stock(
    order: Order, catalogue: Sequence[CatalogueItem], marks: frozenset[str]
) -> StockPlan:
    """The lines to hold stock for, from each line's catalogue item."""
    matches = match_lines(order.items, catalogue, picks_of(marks))
    lines: list[StockLine] = []
    undecided: list[str] = []
    for item, match in zip(order.items, matches, strict=True):
        if match.item is not None and match.state in ("matched", "chosen"):
            lines.append(
                StockLine(
                    hcpcs=match.hcpcs,
                    item_id=match.item.id,
                    quantity=max(1, item.units),
                    label=label_of(match.item),
                )
            )
        elif match.state == "several":
            undecided.append(f"Choose the catalogue item for {match.hcpcs} on the Order tab")
    return StockPlan(tuple(lines), tuple(undecided), matches)


async def stock_plan(catalogue: Catalogue | None, case: Case, order: Order) -> StockPlan:
    if catalogue is None or not order.items:
        return StockPlan()
    items = await catalogue.items_for(case.tenant_id, [item.hcpcs for item in order.items])
    return plan_stock(order, items, case.marks)


def short_words(short: Sequence[str], undecided: Sequence[str]) -> str:
    """The item's words: "Not enough stock for <item>." for each, then what to choose."""
    said = [f"Not enough stock for {label}." for label in short]
    said.extend(f"{words}." for words in undecided)
    said.append(
        "The paperwork goes on; the delivery waits. Try again once stock is in, or go on "
        "without holding stock."
    )
    return " ".join(said)[:1000]


@dataclass(frozen=True, slots=True)
class StockLineView:
    hcpcs: str
    units: int
    state: str
    state_label: str
    item: str
    """The catalogue item's code and name, or empty."""
    held: tuple[HeldStock, ...]


@dataclass(frozen=True, slots=True)
class StockView:
    connected: bool
    """False when no stock is wired here: the schedule step does not wait for stock."""
    lines: tuple[StockLineView, ...]
    status: str
    """In words: held, waiting for stock, skipped, released, or not reached yet."""
    waiting: bool
    """The order waits at "Not enough stock"."""


def status_words(case: Case) -> str:
    if STOCK_RELEASED in case.marks:
        return "The order was closed. What was held was given back."
    if case.reason == "stock_short" and case.state == "needs_person":
        return "Waiting for stock."
    if STOCK_SKIPPED in case.marks:
        return "A person said to go on without holding stock."
    if STOCK_HELD in case.marks:
        return "Stock is held for this order."
    return "Stock is held when the order reaches the schedule step."


class StockDesk:
    """The stock of one order, for the Order tab."""

    def __init__(self, store: Store, stock: StockHolds | None, catalogue: Catalogue | None) -> None:
        self._store = store
        self._stock = stock
        self._catalogue = catalogue

    async def _case(self, tenant_id: UUID, case_id: UUID) -> tuple[Case, Order | None]:
        case = await self._store.get_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("order not found")
        order = (
            await self._store.get_order(tenant_id, case.order_id)
            if case.order_id is not None
            else None
        )
        return case, order

    async def view(self, tenant_id: UUID, case_id: UUID) -> StockView:
        case, order = await self._case(tenant_id, case_id)
        if order is None:
            return StockView(self._stock is not None, (), status_words(case), False)
        plan = await stock_plan(self._catalogue, case, order)
        held = await self._stock.held(tenant_id, order.id) if self._stock is not None else []
        lines: list[StockLineView] = []
        for item, match in zip(order.items, plan.matches or (), strict=False):
            mine = tuple(h for h in held if match.item is not None and h.item_id == match.item.id)
            lines.append(
                StockLineView(
                    hcpcs=match.hcpcs,
                    units=item.units,
                    state=match.state,
                    state_label=LINE_STATE_LABEL[match.state],
                    item=label_of(match.item) if match.item is not None else "",
                    held=mine,
                )
            )
        if not plan.matches:
            lines = [
                StockLineView(item.hcpcs, item.units, "none", "No catalogue connected", "", ())
                for item in order.items
            ]
        waiting = case.reason == "stock_short" and case.state == "needs_person"
        return StockView(self._stock is not None, tuple(lines), status_words(case), waiting)

    async def hold_now(self, tenant_id: UUID, case_id: UUID) -> StockView:
        """Hold what is not held yet, now (a person's "Hold stock now"). The order's own
        step is not moved: a waiting order goes on with "Try again" on its item."""
        if self._stock is None:
            raise ServiceUnavailableError("inventory is not connected for Intake")
        case, order = await self._case(tenant_id, case_id)
        if order is None:
            raise NotFoundError("this order has no order lines yet")
        plan = await stock_plan(self._catalogue, case, order)
        if plan.lines:
            await self._stock.hold(tenant_id, order.id, plan.lines)
        return await self.view(tenant_id, case_id)


async def release_closed(store: Store, stock: StockHolds, tenant_id: UUID, *, now: datetime) -> int:
    """Give back the stock of every recent case that was closed while it held some. Each
    case is marked so it is given back once. Returns how many units."""
    units = 0
    since = now - timedelta(days=SWEEP_DAYS)
    for case in await store.list_cases(tenant_id, limit=1000, since=since):
        if case.state != "closed" or not case.marks & {STOCK_HELD, STOCK_TRIED}:
            continue
        if STOCK_RELEASED in case.marks or case.order_id is None:
            continue
        units += await stock.release(tenant_id, case.order_id)
        await store.save_case(replace(case, marks=case.marks | {STOCK_RELEASED}))
        _log.info("intake.stock_released", case=str(case.id))
    return units
