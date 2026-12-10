# pyright: reportPrivateUsage=false
"""Intake's order as the shared order `orders` keeps (wave 1, step 8): the diagnoses, item
notes and details go into the medical part, which `orders` seals; the items keep their ids
from one save to the next; a person's branch, self pay and medical necessity survive an
Intake save; and the order reads back as Intake saved it. The sealing itself, and that an
order sealed before the move still opens, is tested with `orders`."""

from __future__ import annotations

from dataclasses import replace
from uuid import uuid4

from connect.modules.intake.domain.orders import Order, OrderItem
from connect.modules.intake.domain.records import Address, OrderExtras
from connect.modules.intake.infrastructure.models import IntakeOrderFactsRow
from connect.modules.intake.infrastructure.repository import (
    _facts_values,
    intake_order,
    shared_order,
)
from connect.modules.intake.tests.fakes import NOW, TENANT

ORDER = Order(
    id=uuid4(),
    tenant_id=TENANT,
    patient_id=uuid4(),
    number="ORD-000001",
    items=(
        OrderItem("E0601", 1, ("G47.33",), notes="Fixture note one"),
        OrderItem("A7030", 2, ("G47.30", "R06.83"), notes=""),
    ),
    state="open",
    new_setup=True,
    created_at=NOW,
    payer_id="P1",
    authorization_expires="2027-01-31",
    extras=OrderExtras(
        order_type="NS",
        date_needed="2026-12-01",
        scheduling_instructions="Fixture call after five",
        delivery_instructions="Fixture side door",
        delivery_address=Address(line1="12 Example Street"),
        pending_information=("SGRX",),
    ),
)


def _facts(order: Order) -> IntakeOrderFactsRow:
    return IntakeOrderFactsRow(order_id=order.id, **_facts_values(order))


def test_the_medical_part_carries_what_was_sealed_and_nothing_medical_is_plain() -> None:
    shared = shared_order(ORDER, None)
    plain = repr(replace(shared, medical=replace(shared.medical, lines=(), details={})))
    for secret in ("G47.33", "R06.83", "Fixture", "Example Street"):
        assert secret not in plain
    assert [item.code for item in shared.items] == ["E0601", "A7030"]
    assert shared.medical.line(shared.items[0].id).diagnoses == ("G47.33",)
    assert shared.medical.details["delivery_instructions"] == "Fixture side door"
    assert (shared.order_type, shared.needed_date, shared.source) == ("NS", "2026-12-01", "intake")
    assert intake_order(shared, _facts(ORDER)) == ORDER


def test_items_keep_their_ids_and_a_persons_fields_survive_an_intake_save() -> None:
    first = replace(
        shared_order(ORDER, None),
        branch_id=uuid4(),
        self_pay=True,
        medical=replace(shared_order(ORDER, None).medical, necessity="Fixture necessity"),
    )
    changed = replace(ORDER, items=(*ORDER.items, OrderItem("A7034")), physician_name="Dr Example")
    second = shared_order(changed, first)
    assert [item.id for item in second.items[:2]] == [item.id for item in first.items]
    assert second.items[2].id not in {item.id for item in first.items}
    assert (second.branch_id, second.self_pay) == (first.branch_id, True)
    assert second.medical.necessity == "Fixture necessity"
    assert second.prescriber_name == "Dr Example"
    assert intake_order(second, _facts(changed)) == changed


def test_an_order_a_person_put_on_hold_reads_as_open_to_intake() -> None:
    held = replace(shared_order(ORDER, None), status="on_hold")
    assert intake_order(held, _facts(ORDER)).state == "open"
    # The shared type wins over the one in the details once a person changes it.
    retyped = replace(held, order_type="RS")
    assert intake_order(retyped, _facts(ORDER)).extras.order_type == "RS"
