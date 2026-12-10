"""Intake's lists page (volume test, 1 December 2026): the board by column, the work list,
Needs you and the report's open orders. Pages keep a stable order, never repeat or skip an
order, and every count is of the whole list, not of the page. All data is invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import pytest

from connect.modules.intake.application.board import OrderBoard
from connect.modules.intake.application.desk import Actor, WorkView, clean_work_view
from connect.modules.intake.application.lists import Paging, clean_paging
from connect.modules.intake.application.numbers import IntakeNumbers, Window
from connect.modules.intake.domain.board import clean_filter
from connect.modules.intake.domain.case import Case, NeedsYou
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World
from connect.platform.common.errors import ValidationError
from connect.platform.common.ids import new_id

FIRST_PAGE = CPAP_FAX.split("\f")[0]
ADMIN = Actor(USER, administrator=True)
COPIES = 130


async def _many(world: World) -> Case:
    """One order read from a fax, and `COPIES` more open orders like it."""
    case = await world.one(FIRST_PAGE)
    for number in range(COPIES):
        copy = replace(
            case,
            id=new_id(),
            fax_id=new_id(),
            number=f"IN-8{number:05d}",
            created_at=case.created_at + timedelta(minutes=number),
        )
        world.store.cases[copy.id] = copy
    return case


def _no_repeats(ids: list[UUID]) -> None:
    assert len(ids) == len(set(ids))


async def test_each_board_column_pages_on_its_own_with_its_count_exact() -> None:
    world = World()
    await _many(world)
    board = OrderBoard(world.store, world.engine, now=lambda: world.clock)
    whole = await board.view(TENANT, USER, clean_filter(), per_column=500)
    (busy,) = [column for column in whole.columns if column.total]
    everything = [card.case.id for card in busy.cards]
    assert busy.total == len(everything) == COPIES + 1

    first = await board.view(TENANT, USER, clean_filter(), per_column=50)
    column = next(c for c in first.columns if c.status.key == busy.status.key)
    assert (column.total, len(column.cards), column.offset) == (COPIES + 1, 50, 0)
    assert first.shown == COPIES + 1
    assert first.confidence_counts == whole.confidence_counts
    paged = [card.case.id for card in column.cards]
    offset = 50
    while offset < column.total:
        more = await board.view(
            TENANT, USER, clean_filter(), per_column=50, column=busy.status.key, offset=offset
        )
        # Only the column asked for carries cards; every column keeps its count.
        assert all(not c.cards for c in more.columns if c.status.key != busy.status.key)
        assert [c.total for c in more.columns] == [c.total for c in first.columns]
        shown = next(c for c in more.columns if c.status.key == busy.status.key)
        assert shown.offset == offset
        paged += [card.case.id for card in shown.cards]
        offset += 50
    _no_repeats(paged)
    assert paged == everything

    with pytest.raises(ValidationError):
        await board.view(TENANT, USER, clean_filter(), column="no_such_column")


async def test_the_work_list_pages_its_table_and_counts_the_whole_list() -> None:
    world = World()
    await _many(world)
    whole = await world.desk.work(TENANT, USER, clean_filter())
    assert whole.total == COPIES + 1 and len(whole.rows) == COPIES + 1
    paged: list[UUID] = []
    offset = 0
    while True:
        page = await world.desk.work(
            TENANT, USER, clean_filter(), WorkView(show="open", offset=offset, limit=40)
        )
        assert page.total == COPIES + 1
        assert (page.open_count, page.counts) == (whole.open_count, whole.counts)
        if not page.rows:
            break
        paged += [row.case.id for row in page.rows]
        offset += 40
    _no_repeats(paged)
    assert paged == [row.case.id for row in whole.rows]

    # A tile and a confidence narrow the table on the server; the counts say how many.
    level = whole.confidence_counts
    assert level[0] == ("all", COPIES + 1) or dict(level)["all"] == COPIES + 1
    some = next(key for key, count in level if key != "all" and count)
    narrowed = await world.desk.work(
        TENANT, USER, clean_filter(), WorkView(confidence=some, limit=10)
    )
    assert narrowed.total == dict(level)[some] and len(narrowed.rows) == min(10, narrowed.total)
    needs = await world.desk.work(TENANT, USER, clean_filter(), WorkView(tile="needs"))
    assert needs.total == whole.needs_person
    finished = await world.desk.work(TENANT, USER, clean_filter(), WorkView(show="finished"))
    assert finished.total == 0


def test_a_page_is_checked() -> None:
    assert clean_paging(0, 1) == Paging(0, 1)
    for offset, limit in ((-1, 10), (0, 0), (0, 501)):
        with pytest.raises(ValidationError):
            clean_paging(offset, limit)
    with pytest.raises(ValidationError):
        clean_work_view(show="nothing")
    with pytest.raises(ValidationError):
        clean_work_view(tile="tomorrow")
    with pytest.raises(ValidationError):
        clean_work_view(confidence="sure")
    assert clean_work_view().show == "all"


async def test_needs_you_pages_oldest_first_and_never_leaves_an_item_out() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    for number in range(120):
        item = NeedsYou(
            id=new_id(),
            tenant_id=TENANT,
            case_id=case.id,
            reason="confirm_field",
            sub="order_processor",
            stage=case.stage,
            detail=f"Sample item {number}",
            choices=(),
            created_at=world.clock + timedelta(minutes=number),
        )
        await world.store.add_item(item)
    every = [item.id for item, _case in await world.desk.needs(TENANT)]
    paged: list[UUID] = []
    offset = 0
    while True:
        page, total = await world.desk.needs_page(TENANT, offset=offset, limit=25)
        assert total == len(every)
        if not page:
            break
        paged += [item.id for item, _case in page]
        offset += 25
    _no_repeats(paged)
    assert paged == every
    _page, on_case = await world.desk.needs_page(TENANT, case_ids=[case.id], limit=1)
    assert on_case == len(every)
    _page, none = await world.desk.needs_page(TENANT, case_ids=[new_id()], limit=1)
    assert none == 0


async def test_the_reports_open_orders_page_and_count_every_order() -> None:
    world = World()
    await _many(world)
    numbers = IntakeNumbers(world.store, None, now=lambda: world.clock)
    window = Window(world.clock - timedelta(days=30), world.clock, "America/New_York")
    whole = await numbers._open(TENANT, window, {}, world.clock, Paging(0, 500))  # pyright: ignore[reportPrivateUsage]
    assert whole.total == len(whole.page) == COPIES + 1
    paged: list[UUID] = []
    for offset in range(0, COPIES + 1, 60):
        page = await numbers._open(TENANT, window, {}, world.clock, Paging(offset, 60))  # pyright: ignore[reportPrivateUsage]
        assert (page.total, page.stuck, page.revenue) == (whole.total, whole.stuck, whole.revenue)
        paged += [order.case_id for order in page.page]
    _no_repeats(paged)
    assert paged == [order.case_id for order in whole.page]


async def test_my_work_says_how_many_orders_are_mine_beyond_the_page() -> None:
    world = World()
    case = await _many(world)
    for found in list(world.store.cases.values())[:7]:
        await world.desk.assign_case(TENANT, ADMIN, found.id, USER)
    mine = await world.desk.mine(TENANT, ADMIN, limit=5)
    assert mine.cases_total == 7 and len(mine.cases) == 5
    assert case.id in {c.id for c in world.store.cases.values()}
