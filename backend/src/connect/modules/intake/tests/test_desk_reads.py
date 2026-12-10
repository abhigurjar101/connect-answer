"""What the desk reads: every open order however old, cases read in one go, and checks run
ahead dropped when the patient's insurance changes."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from connect.modules.intake.application.desk import FINISHED_SHOWN, Actor, WorkView
from connect.modules.intake.domain.case import Case
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World
from connect.modules.intake.tests.test_records import PATIENT
from connect.platform.common.ids import new_id

ADMIN = Actor(USER, administrator=True)
FIRST_PAGE = CPAP_FAX.split("\f")[0]


def _finished_copies(world: World, case: Case, count: int) -> None:
    """`count` finished orders, each newer than `case` and from a fax of its own."""
    for number in range(count):
        copy = replace(case, id=new_id(), fax_id=new_id(), number=f"IN-9{number:05d}", state="done")
        world.store.cases[copy.id] = copy


async def test_an_old_open_order_stays_on_the_work_list_behind_many_finished_ones() -> None:
    world = World()
    old = await world.one(FIRST_PAGE)
    assert old.state == "waiting"
    _finished_copies(world, old, FINISHED_SHOWN + 5)

    work = await world.desk.work(TENANT)
    # Every finished order shown counts; the rows are one page of them.
    assert work.total == FINISHED_SHOWN + 1
    assert {s.key: n for s, n in work.counts}["finished"] == FINISHED_SHOWN
    assert work.open_count == 1
    shown = await world.desk.work(TENANT, view=WorkView(show="open"))
    assert [row.case.id for row in shown.rows] == [old.id]
    live = await world.desk.live(TENANT)
    assert live.in_progress == 1
    board = await world.desk.board(TENANT)
    assert any(old.id in {case.id for case in column.cases} for column in board)


async def test_a_persons_own_work_keeps_an_old_order_given_to_them() -> None:
    world = World()
    old = await world.one(FIRST_PAGE)
    await world.desk.assign_case(TENANT, ADMIN, old.id, USER)
    _finished_copies(world, world.case(old), 2500)
    mine = await world.desk.mine(TENANT, ADMIN)
    assert [case.id for case in mine.cases] == [old.id]


async def test_the_needs_list_reads_its_cases_in_one_go() -> None:
    world = World()
    for text in (
        FIRST_PAGE.replace("ZZT0001234", "LAPSED0001"),
        FIRST_PAGE.replace("ZZT0001234", "LAPSED0002").replace("Testa", "Rowan"),
    ):
        await world.one(text)
    items = await world.store.items(TENANT)
    assert len({item.case_id for item in items}) >= 2
    world.store.case_reads = 0
    found = await world.desk.needs(TENANT)
    assert {item.id for item, _case in found} == {item.id for item in items}
    assert all(case.id == item.case_id for item, case in found)
    assert world.store.case_reads == 1


async def test_a_fax_lists_its_orders_and_a_rejected_fax_closes_an_old_one() -> None:
    world = World()
    old = await world.one(FIRST_PAGE)
    _finished_copies(world, old, 5100)
    faxes = await world.desk.faxes(TENANT)
    assert [case.id for fax, cases in faxes if fax.id == old.fax_id for case in cases] == [old.id]
    await world.desk.reject_fax(TENANT, ADMIN, old.fax_id, reason="DUP", comment="")
    assert world.case(old).state == "closed"


async def _with_ahead(world: World) -> Case:
    case = await world.one(FIRST_PAGE)
    assert case.ahead, "the sample order runs its checks ahead"
    return case


async def test_a_new_member_id_drops_the_checks_run_ahead() -> None:
    world = World()
    case = await _with_ahead(world)
    insurance: dict[str, Any] = {**PATIENT["insurances"][0], "policy_number": "ZZT0009999"}
    await world.desk.save_patient(TENANT, ADMIN, case.id, {**PATIENT, "insurances": [insurance]})
    assert world.case(case).ahead == ()


async def test_a_new_payer_drops_the_checks_run_ahead() -> None:
    world = World()
    case = await _with_ahead(world)
    await world.desk.save_patient(TENANT, ADMIN, case.id, PATIENT)
    checks = case.ahead
    await world.store.save_case(replace(world.case(case), ahead=checks))
    insurance: dict[str, Any] = {
        **PATIENT["insurances"][0],
        "payer_id": "DEMO2",
        "payer_name": "Demo Medicare Advantage",
    }
    await world.desk.save_patient(TENANT, ADMIN, case.id, {**PATIENT, "insurances": [insurance]})
    assert world.case(case).ahead == ()


async def test_a_change_that_is_not_the_insurance_keeps_the_checks_run_ahead() -> None:
    world = World()
    case = await _with_ahead(world)
    await world.desk.save_patient(TENANT, ADMIN, case.id, PATIENT)
    checks = case.ahead
    await world.store.save_case(replace(world.case(case), ahead=checks))
    await world.desk.save_patient(TENANT, ADMIN, case.id, {**PATIENT, "language": "es"})
    assert world.case(case).ahead == checks
