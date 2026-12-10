"""The order board: filters and search on the server, progress on each card, and who may
assign an order to whom. All data is invented."""

from __future__ import annotations

import copy
from dataclasses import replace
from datetime import date
from typing import Any
from uuid import UUID

import pytest

from connect.modules.intake.application.board import OrderBoard
from connect.modules.intake.application.desk import Actor, IntakeDesk, assignment_words
from connect.modules.intake.application.ports import Worker
from connect.modules.intake.domain.board import (
    OPEN_STATUSES,
    BoardFilter,
    clean_filter,
    fits_patient,
    names_match,
    patient_search,
    progress,
    reference_match,
)
from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.process import TEMPLATE_BY_KEY
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World
from connect.platform.common.errors import NotFoundError, PermissionDeniedError, ValidationError

FIRST_PAGE = CPAP_FAX.split("\f")[0]
ADMIN = Actor(USER, administrator=True)
MEMBER = Actor(UUID("44444444-4444-4444-8444-444444444444"), administrator=False)
OTHER = UUID("55555555-5555-4555-8555-555555555555")
OUTSIDER = UUID("66666666-6666-4666-8666-666666666666")


def _someone_else(text: str) -> str:
    return (
        text.replace("Testa Sampleton", "Rowan Exampleton")
        .replace("03/04/1957", "05/06/1960")
        .replace("ZZT0001234", "ZZT0009999")
        .replace("(555) 010-0142", "(555) 010-0188")
    )


class ListedWorkers:
    """The members the host says may work intake orders."""

    def __init__(self, *ids: UUID) -> None:
        self.ids = ids

    async def who(self, tenant_id: UUID) -> list[Worker]:
        return [Worker(user_id, f"Sample member {n}") for n, user_id in enumerate(self.ids)]


def _board(world: World, workers: ListedWorkers | None = None) -> OrderBoard:
    return OrderBoard(world.store, world.engine, workers=workers, now=lambda: world.clock)


def _desk(world: World, workers: ListedWorkers | None = None) -> IntakeDesk:
    return IntakeDesk(
        world.store, world.engine, files=world.files, now=lambda: world.clock, workers=workers
    )


async def _shown(world: World, wanted: BoardFilter, me: UUID = USER) -> set[UUID]:
    view = await _board(world).view(TENANT, me, wanted)
    return {card.case.id for column in view.columns for card in column.cards}


# ---- the filter as the browser sends it ----------------------------------------------


def test_no_status_chosen_means_the_open_ones() -> None:
    assert clean_filter().statuses == OPEN_STATUSES
    assert "finished" not in OPEN_STATUSES and "closed" not in OPEN_STATUSES
    assert clean_filter(statuses=["closed"]).statuses == {"closed"}


def test_a_filter_that_does_not_read_is_refused() -> None:
    with pytest.raises(ValidationError, match="statuses"):
        clean_filter(statuses=["nope"])
    with pytest.raises(ValidationError, match="not a date"):
        clean_filter(received_from="11/29/2026")
    with pytest.raises(ValidationError, match="before the first day"):
        clean_filter(received_from="2026-11-29", received_to="2026-11-01")
    with pytest.raises(ValidationError, match="assigned to"):
        clean_filter(assignee="someone")
    with pytest.raises(ValidationError, match="confidence"):
        clean_filter(confidence="sure")
    with pytest.raises(ValidationError, match="new or existing"):
        clean_filter(patient="old")
    with pytest.raises(ValidationError, match="at most"):
        clean_filter(search="x" * 101)
    assert clean_filter(assignee=str(OTHER)).assignee == str(OTHER)
    assert clean_filter(search="  Testa   Sampleton ").search == "Testa Sampleton"


def test_a_reference_matches_in_part_and_a_short_search_only_whole() -> None:
    assert reference_match("000001", ("IN-000001",))
    assert reference_match("in-000001", ("IN-000001",))
    assert not reference_match("00", ("IN-000001",))
    assert reference_match("A7", ("A7",))
    assert not reference_match("", ("IN-000001",))


def test_progress_counts_finished_stages_of_the_stages_that_run() -> None:
    assert progress(["done", "done", "current", "to_come", "skipped"]) == (2, 4)
    assert progress([]) == (0, 0)


# ---- filters on the server -------------------------------------------------------------


async def test_the_board_shows_open_orders_unless_finished_ones_are_asked_for() -> None:
    world = World()
    open_case = await world.one(FIRST_PAGE)
    finished = await world.one(_someone_else(FIRST_PAGE))
    await world.store.save_case(replace(world.case(finished), state="done"))

    assert await _shown(world, clean_filter()) == {open_case.id}
    both = clean_filter(statuses=[*OPEN_STATUSES, "finished"])
    assert await _shown(world, both) == {open_case.id, finished.id}
    assert await _shown(world, clean_filter(statuses=["finished"])) == {finished.id}


async def test_the_assignee_filter_reads_me_unassigned_and_a_person() -> None:
    world = World()
    mine = await world.one(FIRST_PAGE)
    theirs = await world.one(_someone_else(FIRST_PAGE))
    nobody = await world.one(_someone_else(FIRST_PAGE).replace("Rowan", "Sage"))
    await world.store.save_case(replace(world.case(mine), assigned_to=USER))
    await world.store.save_case(replace(world.case(theirs), assigned_to=OTHER))

    assert await _shown(world, clean_filter(assignee="me")) == {mine.id}
    assert await _shown(world, clean_filter(assignee="unassigned")) == {nobody.id}
    assert await _shown(world, clean_filter(assignee=str(OTHER))) == {theirs.id}
    assert len(await _shown(world, clean_filter(assignee="anyone"))) == 3
    # "Me" is whoever asks.
    assert await _shown(world, clean_filter(assignee="me"), me=OTHER) == {theirs.id}


async def test_tags_payers_order_types_and_received_days_narrow_the_board() -> None:
    world = World()
    tagged = await world.one(CPAP_FAX)
    plain = await world.one(_someone_else(FIRST_PAGE))
    fax = world.store.faxes[world.case(tagged).fax_id]
    world.store.faxes[fax.id] = replace(fax, tag="TAG1")

    assert await _shown(world, clean_filter(tags=["TAG1"])) == {tagged.id}
    order_id = world.case(tagged).order_id
    assert order_id is not None
    order = world.store.orders[order_id]
    payer = order.payer_id or world.case(tagged).payer_id
    assert payer == "SHP01"
    await world.store.save_case(replace(world.case(plain), payer_id="DEMO2"))
    plain_order = world.case(plain).order_id
    if plain_order is not None:
        world.store.orders[plain_order] = replace(world.store.orders[plain_order], payer_id="DEMO2")
    assert await _shown(world, clean_filter(payers=["SHP01"])) == {tagged.id}
    assert await _shown(world, clean_filter(payers=["DEMO2"])) == {plain.id}
    world.store.orders[order_id] = replace(
        order, extras=replace(order.extras, order_type="SAMPLE_TYPE")
    )
    assert await _shown(world, clean_filter(order_types=["SAMPLE_TYPE"])) == {tagged.id}

    today = world.clock.date().isoformat()
    assert len(await _shown(world, clean_filter(received_from=today, received_to=today))) == 2
    assert await _shown(world, clean_filter(received_to="2026-01-01")) == set()
    assert plain.id in await _shown(world, clean_filter(received_from="2026-01-01"))

    view = await _board(world).view(TENANT, USER, clean_filter())
    assert [(c.key, c.label) for c in view.payers] == [
        ("DEMO2", "Demo Medicare Advantage"),
        ("SHP01", "Sample Health Plan"),
    ]


async def test_new_and_existing_patients_split_the_board() -> None:
    world = World()
    first = await world.one(FIRST_PAGE)
    # The same patient again: the fax is filed on the open order and closed there.
    again = await world.one(CPAP_FAX)
    assert "patient:new" in world.case(first).marks
    assert "patient:existing" in world.case(again).marks
    assert world.case(again).filed_on is not None and world.case(again).state == "closed"

    with_closed = [*OPEN_STATUSES, "closed"]
    existing = clean_filter(patient="existing", statuses=with_closed)
    assert await _shown(world, existing) == {again.id}
    assert await _shown(world, clean_filter(patient="new", statuses=with_closed)) == {first.id}
    # A closed order is shown only when "Closed" is chosen.
    assert await _shown(world, clean_filter(patient="existing")) == set()
    filed = replace(world.case(first), filed_on=UUID(int=7), marks=frozenset())
    assert fits_patient(filed, "existing") and not fits_patient(filed, "new")


async def test_confidence_counts_are_taken_before_the_confidence_filter() -> None:
    world = World()
    await world.one(FIRST_PAGE)
    await world.one(_someone_else(CPAP_FAX))
    view = await _board(world).view(TENANT, USER, clean_filter())
    counts = dict(view.confidence_counts)
    assert counts["all"] == 2 == view.shown
    level, _count = next((k, v) for k, v in counts.items() if k != "all")
    narrowed = await _board(world).view(TENANT, USER, clean_filter(confidence=level))
    assert dict(narrowed.confidence_counts) == counts
    assert narrowed.shown == counts[level]


# ---- search --------------------------------------------------------------------------


async def test_search_finds_an_order_by_its_number_name_or_date_of_birth() -> None:
    world = World()
    testa = await world.one(FIRST_PAGE)
    rowan = await world.one(_someone_else(FIRST_PAGE))
    number = world.case(testa).number

    assert await _shown(world, clean_filter(search=number)) == {testa.id}
    assert await _shown(world, clean_filter(search="Sampleton")) == {testa.id}
    assert await _shown(world, clean_filter(search="testa sampleton")) == {testa.id}
    assert await _shown(world, clean_filter(search="05/06/1960")) == {rowan.id}
    assert await _shown(world, clean_filter(search="1960-05-06")) == {rowan.id}
    assert await _shown(world, clean_filter(search="Rowan 03/04/1957")) == set()
    # Names are whole words, as the sealed fingerprints are.
    assert await _shown(world, clean_filter(search="Sample")) == set()
    assert await _shown(world, clean_filter(search="Nobody")) == set()


async def test_search_finds_a_patient_on_file_by_the_contacts_fingerprints() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    patient_id = world.case(case).patient_id
    assert patient_id is not None
    # The order no longer carries the name: only the patient on file does.
    blank = tuple(
        replace(value, value="", raw="") if value.name.startswith("patient_") else value
        for value in world.case(case).values
    )
    await world.store.save_case(replace(world.case(case), values=blank))
    assert not names_match(world.case(case), patient_search("Sampleton"))

    assert await _shown(world, clean_filter(search="Sampleton")) == {case.id}


async def test_a_search_with_no_name_or_date_never_asks_contacts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = World()
    await world.one(FIRST_PAGE)
    asked: list[str] = []
    real = world.engine.patients.search_ids

    async def counting(tenant_id: UUID, query: str) -> frozenset[UUID]:
        asked.append(query)
        return await real(tenant_id, query)

    monkeypatch.setattr(world.engine.patients, "search_ids", counting)
    assert await _shown(world, clean_filter(search="--")) == set()
    assert asked == []
    await _shown(world, clean_filter(search="Sampleton"))
    assert asked == ["Sampleton"]


# ---- progress ------------------------------------------------------------------------


def _card(view: Any, case: Case) -> Any:
    return next(c for col in view.columns for c in col.cards if c.case.id == case.id)


async def test_progress_is_finished_stages_of_the_stages_in_the_process() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)  # waits at documents
    view = await _board(world).view(TENANT, USER, clean_filter())
    card = _card(view, case)
    path = (await world.desk.case(TENANT, case.id)).path
    assert (card.done, card.total) == progress(step.state for step in path)
    assert 0 < card.done < card.total

    # A stage the client switched off does not count.
    world.set_settings(off=frozenset({"same_similar"}))
    fewer = _card(await _board(world).view(TENANT, USER, clean_filter()), case)
    assert (fewer.done, fewer.total) == (card.done, card.total - 1)


async def test_progress_follows_the_process_the_order_runs_with() -> None:
    world = World()
    body = copy.deepcopy(dict(TEMPLATE_BY_KEY["standard"].body))
    for step in body["steps"]:
        if step["stage"] == "same_similar":
            step["on"] = False
    world.approve_process(body)
    case = await world.one(FIRST_PAGE)
    assert world.case(case).process_id is not None
    card = _card(await _board(world).view(TENANT, USER, clean_filter()), case)
    path = (await world.desk.case(TENANT, case.id)).path
    assert any(step.state == "skipped" for step in path)
    assert (card.done, card.total) == progress(step.state for step in path)


async def test_a_card_says_when_its_fax_arrived_and_how_old_it_is() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    world.later(hours=5)
    card = _card(await _board(world).view(TENANT, USER, clean_filter()), case)
    assert card.received_at == world.store.faxes[world.case(case).fax_id].received_at
    assert card.age == "5 h"
    assert card.status.key == "docs_missing"


# ---- assignment ----------------------------------------------------------------------


async def test_anyone_takes_an_order_and_puts_it_back_with_the_activity_by_ids() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    desk = _desk(world, ListedWorkers(USER, OTHER))
    taken = await desk.assign_case(TENANT, MEMBER, case.id, MEMBER.user_id)
    assert taken.assigned_to == MEMBER.user_id
    back = await desk.assign_case(TENANT, MEMBER, case.id, None)
    assert back.assigned_to is None
    said = world.said(case)
    assert assignment_words(MEMBER.user_id, MEMBER.user_id) in said
    assert assignment_words(MEMBER.user_id, None) in said
    # Ids only: no patient detail.
    assert not any("Sampleton" in line for line in said if "User " in line)


async def test_only_a_manager_gives_an_order_to_someone_or_takes_it_off_them() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    desk = _desk(world, ListedWorkers(USER, OTHER))
    with pytest.raises(PermissionDeniedError):
        await desk.assign_case(TENANT, MEMBER, case.id, OTHER)
    given = await desk.assign_case(TENANT, ADMIN, case.id, OTHER)
    assert given.assigned_to == OTHER
    assert assignment_words(USER, OTHER) in world.said(case)
    with pytest.raises(PermissionDeniedError):
        await desk.assign_case(TENANT, MEMBER, case.id, None)
    assert (await desk.assign_case(TENANT, ADMIN, case.id, None)).assigned_to is None


async def test_an_order_is_given_only_to_someone_who_may_work_intake() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    with pytest.raises(ValidationError, match="cannot work intake"):
        await _desk(world, ListedWorkers(USER, OTHER)).assign_case(TENANT, ADMIN, case.id, OUTSIDER)
    # Without the host's list a manager may give it to any id, as before.
    assert (await _desk(world).assign_case(TENANT, ADMIN, case.id, OUTSIDER)).assigned_to == (
        OUTSIDER
    )


async def test_assigning_to_the_same_person_again_changes_nothing() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    desk = _desk(world)
    await desk.assign_case(TENANT, ADMIN, case.id, USER)
    lines = len(world.said(case))
    await desk.assign_case(TENANT, ADMIN, case.id, USER)
    assert len(world.said(case)) == lines


async def test_bulk_assignment_checks_every_order_first() -> None:
    world = World()
    one = await world.one(FIRST_PAGE)
    two = await world.one(_someone_else(FIRST_PAGE))
    desk = _desk(world, ListedWorkers(USER, OTHER))
    done = await desk.assign_cases(TENANT, ADMIN, [one.id, two.id, one.id], OTHER)
    assert [case.assigned_to for case in done] == [OTHER, OTHER]
    assert world.case(one).assigned_to == world.case(two).assigned_to == OTHER

    with pytest.raises(PermissionDeniedError):
        await desk.assign_cases(TENANT, MEMBER, [one.id, two.id], None)
    with pytest.raises(NotFoundError):
        await desk.assign_cases(TENANT, ADMIN, [one.id, UUID(int=99)], USER)
    assert world.case(one).assigned_to == OTHER  # nothing changed
    with pytest.raises(ValidationError, match="choose the orders"):
        await desk.assign_cases(TENANT, ADMIN, [], USER)
    # A member may take several at once.
    mine = await desk.assign_cases(TENANT, ADMIN, [one.id, two.id], None)
    assert all(case.assigned_to is None for case in mine)
    taken = await desk.assign_cases(TENANT, MEMBER, [one.id, two.id], MEMBER.user_id)
    assert all(case.assigned_to == MEMBER.user_id for case in taken)


async def test_the_workers_are_the_hosts_list_or_only_you() -> None:
    world = World()
    listed = await _board(world, ListedWorkers(OTHER, USER)).workers(TENANT, USER)
    assert {worker.user_id for worker in listed} == {OTHER, USER}
    alone = await _board(world).workers(TENANT, USER)
    assert [worker.user_id for worker in alone] == [USER]


def test_the_day_filter_includes_both_ends() -> None:
    from connect.modules.intake.domain.board import fits_days

    day = date(2026, 11, 23)
    assert fits_days(day, day, day)
    assert not fits_days(day, date(2026, 11, 24), None)
    assert fits_days(day, None, None)
