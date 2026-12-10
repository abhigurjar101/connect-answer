"""The people's queue as a server-side filter on the work list and the board, with the
counts of the strip and the tiles narrowed, and the queue on each board card (owner
decision, 1 December 2026; wireframe W3). All data is invented."""

from __future__ import annotations

from dataclasses import replace

import pytest

from connect.modules.intake.application.board import OrderBoard
from connect.modules.intake.domain.board import MY_QUEUES, clean_filter, fits_queue
from connect.modules.intake.domain.work_queues import StaffQueue, clean_work_queues
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World
from connect.platform.common.errors import ValidationError

FIRST_PAGE = CPAP_FAX.split("\f")[0]
"""Without its sleep study: it waits for the doctor (Docs missing, the Doc follow-up queue)."""


def _other_patient(text: str) -> str:
    return (
        text.replace("Testa Sampleton", "Rowan Exampleton")
        .replace("03/04/1957", "05/06/1960")
        .replace("ZZT0001234", "ZZT0009999")
        .replace("(555) 010-0142", "(555) 010-0188")
    )


async def _two_orders(world: World) -> None:
    waiting = await world.one(FIRST_PAGE)
    assert world.case(waiting).stage == "documents"
    clean = await world.one(_other_patient(CPAP_FAX))
    assert world.case(clean).stage != "documents"


def _member_of(world: World, key: str) -> None:
    agent = world.store.agents[TENANT]
    queues = clean_work_queues([StaffQueue(key, "Doc follow-up", (USER,))])  # type: ignore[arg-type]
    world.store.agents[TENANT] = replace(
        agent, settings=replace(agent.settings, work_queues=queues)
    )


def test_the_queue_filter_is_checked_and_matched() -> None:
    assert clean_filter(queue="doc_follow_up").queue == "doc_follow_up"
    assert clean_filter(queue=" mine ").queue == MY_QUEUES
    assert clean_filter().queue == ""
    with pytest.raises(ValidationError, match="queue"):
        clean_filter(queue="nowhere")
    assert fits_queue("auth", "")
    assert fits_queue("auth", "auth") and not fits_queue("csr", "auth")
    assert fits_queue("auth", MY_QUEUES, ("auth",)) and not fits_queue("csr", MY_QUEUES, ("auth",))
    # An order Intake works alone ("System") is in nobody's queues.
    assert not fits_queue("", MY_QUEUES, ("auth",))


async def test_the_work_list_filters_by_queue_on_the_server_and_counts_the_rows() -> None:
    world = World()
    await _two_orders(world)
    every = await world.desk.work(TENANT, USER, clean_filter())
    assert len(every.rows) == 2
    assert {row.queue for row in every.rows} >= {"doc_follow_up"}

    narrowed = await world.desk.work(TENANT, USER, clean_filter(queue="doc_follow_up"))
    assert [row.status.key for row in narrowed.rows] == ["docs_missing"]
    assert narrowed.rows[0].queue_name == "Doc follow-up"
    assert narrowed.filtered and narrowed.open_count == 1
    counts = {status.key: count for status, count in narrowed.counts}
    assert counts["docs_missing"] == 1 and sum(counts.values()) == 1

    # "My queues": none yet, then the Doc follow-up queue.
    assert (await world.desk.work(TENANT, USER, clean_filter(queue=MY_QUEUES))).rows == ()
    _member_of(world, "doc_follow_up")
    mine = await world.desk.work(TENANT, USER, clean_filter(queue=MY_QUEUES))
    assert [row.status.key for row in mine.rows] == ["docs_missing"]


async def test_the_board_filters_by_queue_and_each_card_names_its_queue() -> None:
    world = World()
    await _two_orders(world)
    board = OrderBoard(world.store, world.engine, now=lambda: world.clock)
    every = await board.view(TENANT, USER, clean_filter())
    cards = [card for column in every.columns for card in column.cards]
    assert len(cards) == 2
    waiting = next(card for card in cards if card.status.key == "docs_missing")
    assert waiting.queue is not None and waiting.queue.name == "Doc follow-up"

    narrowed = await board.view(TENANT, USER, clean_filter(queue="doc_follow_up"))
    assert narrowed.shown == 1 and narrowed.wanted.queue == "doc_follow_up"
    assert [c.status.key for column in narrowed.columns for c in column.cards] == ["docs_missing"]
    nothing = await board.view(TENANT, USER, clean_filter(queue="eligibility"))
    assert nothing.shown == 0
