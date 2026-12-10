"""No automatic patient solicitation and no order added by itself (C0115): a sales
opportunity is a suggestion to staff. "Start an order" makes an empty order for a person,
and nothing is sent to the patient, the doctor or anyone else. Synthetic data only."""

from __future__ import annotations

from dataclasses import replace

from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.quality import OpportunityDesk, QualityDesk
from connect.modules.intake.domain.orders import OrderItem
from connect.modules.intake.tests.fakes import TENANT, USER, World
from connect.modules.intake.tests.learning_fakes import MemoryLearning

ADMIN = Actor(USER, administrator=True)


async def test_start_an_order_adds_no_item_and_sends_nothing() -> None:
    world = World()
    learning = MemoryLearning()
    world.engine.learning = learning
    desk = QualityDesk(world.store, learning, files=world.files, now=lambda: world.clock)
    sales = OpportunityDesk(world.store, learning, world.engine, desk, now=lambda: world.clock)
    case = await world.one()
    assert case.order_id is not None
    order = world.store.orders[case.order_id]
    world.store.orders[order.id] = replace(
        order, items=(OrderItem("E0601", diagnoses=("E119", "G4733")),)
    )
    sent_before = dict(world.outbox.sent)
    messages_before = dict(world.store.messaging_rows.rows)
    orders_before = set(world.store.orders)

    listed = await sales.list(TENANT)
    assert listed.found, "the opportunity is listed for staff"
    # Listing proposes only: no message, no order.
    assert world.outbox.sent == sent_before
    assert dict(world.store.messaging_rows.rows) == messages_before
    assert set(world.store.orders) == orders_before

    key = next(item.key for item in listed.found if item.family == "glucose_monitors")
    started = await sales.start(TENANT, ADMIN, key)
    # One order, empty, for a person to fill in; nothing sent to anyone.
    assert started.items == () and started.state == "open"
    assert len(set(world.store.orders) - orders_before) == 1
    assert world.outbox.sent == sent_before
    assert dict(world.store.messaging_rows.rows) == messages_before
