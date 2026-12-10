"""What Intake records on its orders' paperwork: the documents it asks the doctor for, and
those the order qualified with, with the signed date it read. All names are invented."""

from __future__ import annotations

from connect.modules.intake.tests.fakes import CPAP_FAX, World


async def test_intake_records_what_it_asks_for_and_what_came_back() -> None:
    world = World()
    case = await world.one(CPAP_FAX.split("\f")[0])
    assert (case.stage, case.waiting_for) == ("documents", "doctor")
    asked = [line for line in world.paperwork.lines if line[0] == "asked"]
    assert [(order, document) for _, order, document, _ in asked] == [(case.order_id, "study")]
    assert asked[0][3].startswith("fax ")
    reply = (
        "SLEEP STUDY\nPatient: Testa Sampleton\nDOB: 03/04/1957\n"
        "Member ID: ZZT0001234\nAHI: 22\nHCPCS: E0601, E0562\n"
    )
    await world.one(reply)
    back = {line[2]: line[3] for line in world.paperwork.lines if line[0] == "came_back"}
    assert set(back) == {"prescription", "study"}
    assert back["prescription"] == world.case(case).value("signed_date")
    assert back["study"] == ""


async def test_a_complete_order_records_its_prescription_without_asking() -> None:
    world = World()
    await world.one(CPAP_FAX)
    kinds = [(line[0], line[2]) for line in world.paperwork.lines]
    assert ("came_back", "prescription") in kinds
    assert not any(kind == "asked" for kind, _ in kinds)
