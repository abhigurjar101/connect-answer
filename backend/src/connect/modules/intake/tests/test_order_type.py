"""New setup or resupply, rental or purchase from the fee schedule, and length of need."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from connect.modules.intake.application.desk import Actor
from connect.modules.intake.domain.fields import normalise, supports
from connect.modules.intake.domain.lists import BY_KEY, Option
from connect.modules.intake.domain.order_type import (
    EarlierOrder,
    decide_order_type,
    is_equipment,
    order_type_code,
    years_before,
)
from connect.modules.intake.domain.rules import FeeLine, Requirement
from connect.modules.intake.tests.fakes import CPAP_FAX, RULES_CPAP, TENANT, USER, World
from connect.platform.common.errors import ValidationError

TODAY = date(2026, 11, 23)
ADMIN = Actor(USER, administrator=True)


def _earlier(*codes: str, on: date) -> EarlierOrder:
    return EarlierOrder(frozenset(codes), on)


# ---- the rule -------------------------------------------------------------------------


def test_equipment_and_supply_codes() -> None:
    assert is_equipment("E0601") and is_equipment("k0001")
    assert not is_equipment("A7030") and not is_equipment("L0650")


def test_equipment_with_no_history_is_a_new_setup() -> None:
    decision = decide_order_type(["E0601", "A7030"], [], today=TODAY, years=5)
    assert decision.kind == "new_setup"
    assert decision.reason == "No E0601 on file for this patient in the last 5 years."


def test_equipment_on_file_is_a_resupply_and_the_look_back_edge_counts() -> None:
    edge = years_before(TODAY, 5)
    assert edge == date(2021, 11, 23)
    on_edge = decide_order_type(["E0601"], [_earlier("E0601", on=edge)], today=TODAY, years=5)
    assert on_edge.kind == "resupply"
    assert "E0601 already on file" in on_edge.reason

    day_before = date(2021, 11, 22)
    older = decide_order_type(["E0601"], [_earlier("E0601", on=day_before)], today=TODAY, years=5)
    assert older.kind == "new_setup"
    # A shorter look-back puts the same order out of reach.
    two_years = decide_order_type(
        ["E0601"], [_earlier("E0601", on=date(2023, 6, 1))], today=TODAY, years=2
    )
    assert two_years.kind == "new_setup"
    assert two_years.reason == "No E0601 on file for this patient in the last 2 years."


def test_every_equipment_code_must_be_on_file_for_a_resupply() -> None:
    history = [_earlier("E0601", on=date(2025, 1, 1))]
    decision = decide_order_type(["E0601", "E0562"], history, today=TODAY, years=5)
    assert decision.kind == "new_setup"
    assert decision.reason == "No E0562 on file for this patient in the last 5 years."


def test_supplies_only_follow_the_equipment_on_file() -> None:
    long_ago = [_earlier("E0601", on=date(2015, 1, 1))]
    resupply = decide_order_type(["A7030", "A7038"], long_ago, today=TODAY, years=5)
    assert resupply.kind == "resupply"
    assert resupply.reason == "Supplies only, and E0601 is on file for this patient."
    first = decide_order_type(["A7030"], [_earlier("A7031", on=TODAY)], today=TODAY, years=5)
    assert first.kind == "new_setup"
    assert first.reason == "Supplies only, and no equipment on file for this patient."


def test_no_codes_and_a_leap_day() -> None:
    assert decide_order_type([], [], today=TODAY, years=5).kind == "new_setup"
    assert years_before(date(2028, 2, 29), 1) == date(2027, 2, 28)


def test_the_order_type_code_comes_from_the_clients_list_or_is_left_empty() -> None:
    default = (Option("UA", "Unassigned"), Option("CP", "CPAP"), Option("RS", "Resupply"))
    assert order_type_code("resupply", default) == "RS"
    assert order_type_code("new_setup", default) == ""
    assert order_type_code("new_setup", BY_KEY["order_type"].options) == "NS"
    own = (Option("NEWSET", "New setup"), Option("RS", "Resupply", active=False))
    assert order_type_code("new_setup", own) == "NEWSET"
    assert order_type_code("resupply", own) == ""


# ---- the engine -----------------------------------------------------------------------


async def test_a_new_order_says_its_type_and_why() -> None:
    world = World()
    case = await world.one()
    order = world.store.orders[case.order_id]  # pyright: ignore[reportArgumentType]
    assert order.new_setup
    assert (
        order.extras.type_reason
        == "No E0562 or E0601 on file for this patient in the last 5 years."
    )
    assert (order.extras.order_type, order.extras.type_by) == ("NS", "intake")
    assert any(
        line.startswith(f"Order {order.number} created as a new setup. No E0562")
        for line in world.said(case)
    )
    assert world.store.orders[order.id].same_similar == "None found."


async def test_a_repeat_order_is_a_resupply_and_skips_same_or_similar() -> None:
    world = World()
    first = await world.one()
    done = world.store.orders[first.order_id]  # pyright: ignore[reportArgumentType]
    await world.store.save_order(replace(done, state="done"))
    world.later(days=400)
    again = await world.one(CPAP_FAX.replace("11/02/2026", "12/20/2027"))
    order = world.store.orders[again.order_id]  # pyright: ignore[reportArgumentType]
    assert not order.new_setup
    assert order.extras.order_type == "RS"
    assert "already on file for this patient in the last 5 years" in order.extras.type_reason
    step = again.step("same_similar")
    assert step is not None and step.reason == "Not a new setup, so no check is needed."
    assert order.same_similar == ""


async def test_a_persons_type_is_never_changed_by_intake() -> None:
    world = World()
    case = await world.one()
    record = world.store.orders[case.order_id]  # pyright: ignore[reportArgumentType]
    saved = await world.desk.save_order(
        TENANT,
        ADMIN,
        case.id,
        {
            "new_setup": False,
            "physician_npi": record.physician_npi,
            "order_date": record.order_date,
            "signed_date": record.signed_date,
            "items": [
                {"hcpcs": item.hcpcs, "diagnoses": list(item.diagnoses)} for item in record.items
            ],
        },
    )
    assert (saved.new_setup, saved.extras.type_by) == (False, "person")
    assert saved.extras.type_reason == "A person set the order type."
    # Qualification decides the type again for Intake's own orders, but not this one.
    await world.store.save_case(replace(world.case(case), stage="qualify", state="running"))
    await world.engine.advance(TENANT, case.id)
    kept = world.store.orders[saved.id]
    assert (kept.new_setup, kept.extras.type_by) == (False, "person")

    # Saving again without touching the type keeps the person's decision.
    again = await world.desk.save_order(
        TENANT,
        ADMIN,
        case.id,
        {
            "new_setup": False,
            "physician_npi": record.physician_npi,
            "items": [{"hcpcs": "E0601", "diagnoses": ["G47.33"]}],
        },
    )
    assert again.extras.type_by == "person"


async def test_intake_decides_again_when_the_items_change() -> None:
    world = World()
    first = await world.one()
    done = world.store.orders[first.order_id]  # pyright: ignore[reportArgumentType]
    await world.store.save_order(replace(done, state="done"))
    second = await world.one(CPAP_FAX.split("\f")[0].replace("E0601, E0562", "E0570"))
    order = world.store.orders[second.order_id]  # pyright: ignore[reportArgumentType]
    assert order.new_setup
    await world.store.save_order(
        replace(order, items=tuple(replace(item, hcpcs="E0601") for item in order.items))
    )
    await world.store.save_case(replace(world.case(second), stage="qualify", state="running"))
    await world.engine.advance(TENANT, second.id)
    changed = world.store.orders[order.id]
    assert not changed.new_setup and changed.extras.type_by == "intake"
    assert any("is now a resupply" in line for line in world.said(second))


# ---- rental or purchase and the authorization flag ------------------------------------


async def test_each_item_takes_rental_or_purchase_from_the_fee_schedule() -> None:
    world = World()
    world.store.fees = [
        FeeLine("", "E0601", 90000, True, price_type="RENT"),
        FeeLine("", "E0562", 30000, False),
    ]
    case = await world.one()
    order = world.store.orders[case.order_id]  # pyright: ignore[reportArgumentType]
    cpap, humidifier = order.items
    assert (cpap.price_type, cpap.authorization_required) == ("RENT", True)
    assert (humidifier.price_type, humidifier.authorization_required) == ("", False)


async def test_the_fee_schedule_takes_rental_or_purchase_from_the_list() -> None:
    world = World()
    saved = await world.desk.save_fee_lines(
        TENANT, ADMIN, [FeeLine("", "e0601", 90000, True, price_type="RENT")]
    )
    assert saved[0].price_type == "RENT"
    with pytest.raises(ValidationError, match="rental or purchase"):
        await world.desk.save_fee_lines(
            TENANT, ADMIN, [FeeLine("", "E0601", 90000, True, price_type="LEASE")]
        )


# ---- length of need -------------------------------------------------------------------


def test_length_of_need_is_read_as_months_and_lifetime_is_99() -> None:
    assert normalise("months", "13 months") == "13"
    assert normalise("months", "Lifetime") == "99"
    assert normalise("months", "99") == "99"
    assert normalise("months", "120 months") == ""
    assert normalise("months", "6 to 12") == ""
    assert supports("months", "Length of need: 13 months", "13")
    assert supports("months", "LON: lifetime", "99")
    assert not supports("months", "Length of need: 12 months", "13")


async def test_length_of_need_is_read_from_the_fax_with_its_proof() -> None:
    world = World()
    text = CPAP_FAX.replace("Signed: 11/02/2026", "Signed: 11/02/2026   Length of need: lifetime")
    case = await world.one(text)
    value = next(v for v in case.values if v.name == "length_of_need")
    assert (value.value, value.page, value.confidence) == ("99", 1, "high")
    assert "lifetime" in value.quote
    order = world.store.orders[case.order_id]  # pyright: ignore[reportArgumentType]
    assert order.extras.length_of_need == 99


def _needs_length(world: World) -> World:
    rules = world.store.rules[RULES_CPAP]
    world.store.rules[RULES_CPAP] = replace(
        rules,
        requirements=(
            *rules.requirements,
            Requirement("field", "length_of_need", "Length of need"),
        ),
    )
    return world


async def test_a_rule_can_require_length_of_need_and_the_doctor_is_asked_for_it() -> None:
    world = _needs_length(World())
    # Without a length of need: the client's rule asks for it. The Rx check only warns.
    case = await world.one(CPAP_FAX.replace("   Length of need: 99", ""))
    assert (case.stage, case.waiting_for) == ("documents", "doctor")
    assert case.missing == ("Length of need",)
    assert "1. Length of need" in world.outbox.all("fax")[0].body

    with_length = CPAP_FAX.replace("Length of need: 99", "LON: 12 months")
    passing = await _needs_length(World()).one(with_length)
    assert passing.stage == "authorization" and passing.missing == ()
