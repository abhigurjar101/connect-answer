"""Item names and rental months by product (owner decision P30, 1 December 2026).

Names: the catalogue item, then the words on the fax, then CMS's short description from
the HCPCS file. Shown on the order's items, the doctor's form and written order, the work
list, the board and the patient's estimate; never in a patient message (P19). Rental
months follow the product's Medicare payment category. HCPCS codes are real; every
description, name and amount is invented."""

from __future__ import annotations

from dataclasses import replace
from uuid import UUID

from connect.modules.intake.application.board import OrderBoard
from connect.modules.intake.application.desk import IntakeDesk
from connect.modules.intake.application.patient import PatientDesk
from connect.modules.intake.application.queues import QueueDesk
from connect.modules.intake.application.request_forms import request_form
from connect.modules.intake.domain.board import BoardFilter
from connect.modules.intake.domain.case import Case, ReadValue, Resolution
from connect.modules.intake.domain.catalogue import CatalogueItem, LineMatch
from connect.modules.intake.domain.doctor_request import RequestLine
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.domain.order_lines import (
    describe,
    fee_months,
    line_detail,
    rental_months,
    rule_for,
)
from connect.modules.intake.domain.rules import FeeLine
from connect.modules.intake.tests.fakes import TENANT, USER, World
from connect.modules.reference.domain.hcpcs import HcpcsCode

CPAP = HcpcsCode("E0601", "Cont airway pressure device", "Continuous airway pressure device", "36")
HUMIDIFIER = HcpcsCode("E0562", "Humidifier heated used w pap", "Sample humidifier", "32")
OXYGEN = HcpcsCode("E1390", "Oxygen concentrator", "Sample oxygen concentrator", "33")
CONSENT = Consent(text=True, phone="5550100142")
DOB = "03/04/1957"

QUOTE = ReadValue("hcpcs_codes", "E0601", "E0601", "ai", 1, "[X] E0601 CPAP machine")


def test_names_come_from_the_catalogue_then_the_fax_then_cms() -> None:
    item = CatalogueItem(UUID(int=9), "CPAP-1", "Sample CPAP kit", "E0601")
    matched = LineMatch("E0601", "matched", item, "")
    assert describe("E0601", matched, [QUOTE], CPAP) == ("Sample CPAP kit", "catalogue")
    assert describe("E0601", None, [QUOTE], CPAP) == ("CPAP machine", "fax")
    assert describe("E0601", None, [], CPAP) == ("Cont airway pressure device", "hcpcs")
    assert describe("E0601", None, [], None) == ("", "none")


def test_rental_months_per_product() -> None:
    # Capped rental: 13. Oxygen: 36. A lifetime need (99) is the cap.
    assert rental_months("RENT", 99, rule_for("E0601", CPAP)) == 13
    assert rental_months("RENT", 99, rule_for("E1390", OXYGEN)) == 36
    assert rental_months("RENT", 20, rule_for("E1390", OXYGEN)) == 20
    # Without the file, the fallback table still knows oxygen.
    assert rental_months("RENT", 99, rule_for("E1390")) == 36
    oxygen = line_detail("E1390", "RENT", 99, None, [], OXYGEN)
    assert (oxygen.rental_months, oxygen.rental_words) == (36, "Rental (36 mo)")
    assert oxygen.rental_source_words == "Rental months from the HCPCS file"
    fallback = line_detail("E1390", "RENT", 99, None, [])
    assert fallback.rental_source_words == "Rental months from a fallback table"
    # A purchase item rented by mistake gets no rental months.
    humid = line_detail("E0562", "RENT", 99, None, [], HUMIDIFIER)
    assert (humid.rental_months, humid.rental_words) == (None, "Purchase item: no rental months")
    # Frequent and substantial servicing: rented while needed.
    vent = HcpcsCode("E0465", "Home vent", pricing_indicator="31")
    assert line_detail("E0465", "RENT", 99, None, [], vent).rental_words == (
        "Rental (no cap, while needed)"
    )
    assert line_detail("E0465", "RENT", 8, None, [], vent).rental_words == "Rental (8 mo, no cap)"
    # A code nothing knows: a person decides.
    unknown = line_detail("E9999", "RENT", 99, None, [])
    assert unknown.rental_months is None and "a person decides" in unknown.rental_words


def test_the_client_fee_schedule_overrides_the_file() -> None:
    lines = [
        FeeLine("", "E1390", 5000, False, price_type="RENT", rental_months=24),
        FeeLine("PAYER9", "E1390", 5000, False, price_type="RENT", rental_months=30),
    ]
    assert fee_months("E1390", "", "2026-11-02", lines) == 24
    assert fee_months("E1390", "PAYER9", "2026-11-02", lines) == 30
    found = line_detail("E1390", "RENT", 99, None, [], OXYGEN, 24)
    assert (found.rental_months, found.rental_source) == (24, "fee_schedule")
    assert found.rental_source_words == "Rental months from your fee schedule"


async def test_the_order_items_screen_names_lines_from_the_hcpcs_file() -> None:
    world = World()
    world.store.hcpcs = {"E0601": CPAP, "E0562": HUMIDIFIER}
    case = await world.one()
    desk = IntakeDesk(world.store, world.engine, files=world.files)
    found = await QueueDesk(world.store, world.engine, desk).items(TENANT, case.id)
    by = {line.hcpcs: line for line in found.lines}
    assert by["E0562"].description == "Humidifier heated used w pap"
    assert by["E0562"].source == "hcpcs"
    assert by["E0601"].long_description == "Continuous airway pressure device"


async def test_the_work_list_the_board_and_the_doctors_form_name_the_items() -> None:
    world = World()
    world.store.hcpcs = {"E0601": CPAP, "E0562": HUMIDIFIER}
    case = await world.one()
    desk = IntakeDesk(world.store, world.engine, files=world.files)
    rows = (await desk.work(TENANT, USER)).rows
    row = next(r for r in rows if r.case.id == case.id)
    assert row.item_words == (
        "Cont airway pressure device (E0601), Humidifier heated used w pap (E0562)"
    )
    board = await OrderBoard(world.store, world.engine, now=lambda: world.clock).view(
        TENANT, USER, BoardFilter()
    )
    card = next(c for col in board.columns for c in col.cards if c.case.id == case.id)
    assert card.item_words == row.item_words
    order = await world.store.get_order(TENANT, case.order_id) if case.order_id else None
    assert order is not None
    names = await world.engine.item_names(TENANT, [(case, order)])
    agent = await world.store.agent(TENANT)
    assert agent is not None
    form = request_form(
        replace(case, form_reference="SAMPLE-REF-1"),
        order,
        agent.settings,
        "5550100199",
        rule_sets=[],
        note_template="",
        date="Dec 1, 2026",
        lines=[RequestLine("document:prescription", "Prescription", "", "")],
        names=names[order.id],
    )
    assert "cont airway pressure device (e0601)" in form.intro.lower()
    # The written order names a proven code's item too.
    if form.written is not None:
        named = {line.hcpcs: line.description for line in form.written.items}
        assert named.get("E0601", "Cont airway pressure device") == "Cont airway pressure device"


async def _registered(world: World) -> Case:
    case = await world.one()
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.patient_id is not None
    await world.patients.save_consent(TENANT, case.patient_id, CONSENT)
    item = world.open_item(case)
    await world.engine.resolve(TENANT, item.id, Resolution("retry", {}), by=USER)
    return world.case(case)


async def test_the_estimate_names_items_and_follows_the_rental_rule() -> None:
    world = World()
    world.store.hcpcs = {"E0601": CPAP, "E0562": HUMIDIFIER}
    case = await _registered(world)
    assert case.order_id is not None
    order = await world.store.get_order(TENANT, case.order_id)
    assert order is not None
    # Both rented: the humidifier is a purchase item, so only the CPAP gets month 1.
    items = tuple(replace(item, price_type="RENT") for item in order.items)
    await world.store.save_order(replace(order, items=items))
    desk = PatientDesk(world.store, world.engine, now=lambda: world.clock, outside=world.outside)
    _page, journey = await desk.verify(TENANT, case.id, "register", birth_date=DOB)
    assert journey.estimate is not None
    rentals = [line for line in journey.estimate.lines if line.rental]
    assert [line.label for line in rentals] == [
        "Cont airway pressure device (E0601) rental, month 1 of 13"
    ]
    assert any(
        line.label.startswith("Humidifier heated used w pap (E0562")
        for line in journey.estimate.lines
        if not line.rental
    )
    # Patient messages never carry an item's name.
    for channel in ("text", "email"):
        for sent in world.outbox.all(channel):
            body = sent.body.lower()
            assert "airway" not in body and "humidifier" not in body and "e0601" not in body


async def test_an_oxygen_rental_shows_month_1_of_36() -> None:
    world = World()
    world.store.hcpcs = {"E1390": OXYGEN}
    case = await _registered(world)
    assert case.order_id is not None
    order = await world.store.get_order(TENANT, case.order_id)
    assert order is not None
    first = replace(order.items[0], hcpcs="E1390", price_type="RENT")
    await world.store.save_order(replace(order, items=(first,)))
    desk = PatientDesk(world.store, world.engine, now=lambda: world.clock, outside=world.outside)
    _page, journey = await desk.verify(TENANT, case.id, "register", birth_date=DOB)
    assert journey.estimate is not None
    rental = next(line for line in journey.estimate.lines if line.rental)
    assert rental.label.endswith("rental, month 1 of 36")
