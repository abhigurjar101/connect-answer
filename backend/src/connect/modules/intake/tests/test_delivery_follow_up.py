"""Wave 3, audit C0299 and C0319: after delivery, the patient is asked once how it is going.
Off for every organization until it switches it on; it goes only through the one sending
path. All data is invented."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.intake.api.accuracy_routes import AccuracyBody
from connect.modules.intake.domain.accuracy import (
    FOLLOW_UP_ASKED,
    accuracy_json,
    accuracy_of,
    changed_keys,
    clean_accuracy,
    follow_up_due,
    legacy,
    new_organization,
)
from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.tests.fakes import TENANT, World
from connect.modules.intake.tests.test_delays_and_overdue import MemoryAccuracy
from connect.platform.common.errors import ValidationError

CONSENT = Consent(text=True, phone="5550100142")


class Deliveries:
    def __init__(self) -> None:
        self.at: dict[UUID, datetime] = {}

    async def delivered_at(
        self, tenant_id: UUID, order_ids: Sequence[UUID]
    ) -> dict[UUID, datetime]:
        return {o: self.at[o] for o in order_ids if o in self.at}


def test_the_switch_is_off_for_every_organization_and_round_trips() -> None:
    for start in (legacy(), new_organization()):
        assert not start.delivery_follow_up and start.delivery_follow_up_days == 3
    on = clean_accuracy(replace(legacy(), delivery_follow_up=True, delivery_follow_up_days=5))
    again = accuracy_of(accuracy_json(on))
    assert (again.delivery_follow_up, again.delivery_follow_up_days) == (True, 5)
    assert set(changed_keys(legacy(), on)) == {"delivery_follow_up", "delivery_follow_up_days"}
    assert not accuracy_of({"wrong_patient_stop": True}).delivery_follow_up
    for days in (0, 61):
        with pytest.raises(ValidationError):
            clean_accuracy(replace(legacy(), delivery_follow_up_days=days))


def test_a_save_that_leaves_the_switch_out_keeps_it() -> None:
    kept = clean_accuracy(replace(legacy(), delivery_follow_up=True, delivery_follow_up_days=6))
    saved = AccuracyBody(send_allowed=["doctor_fax"]).settings(kept)
    assert (saved.delivery_follow_up, saved.delivery_follow_up_days) == (True, 6)
    off = AccuracyBody(delivery_follow_up=False).settings(kept)
    assert not off.delivery_follow_up and off.delivery_follow_up_days == 6


def test_the_rule_of_when_the_patient_is_asked() -> None:
    on = replace(legacy(), delivery_follow_up=True, delivery_follow_up_days=3)
    now = datetime(2026, 12, 7, 9)
    four = now - timedelta(days=4)
    assert follow_up_due(on, delivered_at=four, now=now, has_patient=True, asked=False)
    assert not follow_up_due(
        on, delivered_at=now - timedelta(days=2), now=now, has_patient=True, asked=False
    )
    assert not follow_up_due(legacy(), delivered_at=four, now=now, has_patient=True, asked=False)
    assert not follow_up_due(on, delivered_at=None, now=now, has_patient=True, asked=False)
    assert not follow_up_due(on, delivered_at=four, now=now, has_patient=False, asked=False)
    assert not follow_up_due(on, delivered_at=four, now=now, has_patient=True, asked=True)


async def _finished(world: World) -> tuple[Case, Deliveries]:
    case = await world.one()
    assert case.patient_id is not None
    await world.patients.save_consent(TENANT, case.patient_id, CONSENT)
    order = uuid4()
    done = replace(world.case(case), state="done", order_id=order)
    world.store.cases[case.id] = done
    deliveries = Deliveries()
    world.engine.deliveries = deliveries
    deliveries.at[order] = world.clock
    return done, deliveries


async def test_the_follow_up_is_asked_once_after_the_days_through_the_one_sending_path() -> None:
    world = World()
    case, _ = await _finished(world)
    world.later(days=4)
    # Switched off (today's behavior): nobody is asked.
    assert await world.engine.delivery_follow_ups(TENANT) == 0
    world.engine.accuracy = MemoryAccuracy(
        replace(legacy(), delivery_follow_up=True, delivery_follow_up_days=3)
    )
    assert await world.engine.delivery_follow_ups(TENANT) == 1
    sent = [
        m
        for m in await world.store.messages(TENANT, case.id)
        if m.key.startswith("delivery_follow_up:")
    ]
    assert sent and all(m.audience == "patient" and m.kind == "follow_up" for m in sent)
    assert f"{FOLLOW_UP_ASKED}{case.order_id}" in world.case(case).marks
    # Once, however many passes.
    world.later(days=5)
    assert await world.engine.delivery_follow_ups(TENANT) == 0


async def test_it_waits_for_its_days_and_never_without_a_delivery() -> None:
    world = World()
    case, deliveries = await _finished(world)
    world.engine.accuracy = MemoryAccuracy(
        replace(legacy(), delivery_follow_up=True, delivery_follow_up_days=3)
    )
    world.later(days=2)
    assert await world.engine.delivery_follow_ups(TENANT) == 0  # too soon
    deliveries.at.clear()
    world.later(days=9)
    assert await world.engine.delivery_follow_ups(TENANT) == 0  # never delivered
    assert case.order_id is not None


async def test_shadow_holds_it_and_nothing_goes_out() -> None:
    world = World(level="shadow")
    case, _ = await _finished(world)
    world.engine.accuracy = MemoryAccuracy(replace(legacy(), delivery_follow_up=True))
    world.later(days=4)
    await world.engine.delivery_follow_ups(TENANT)
    assert world.outbox.all("text") == []
    assert any("Shadow" in line or "was not sent" in line for line in world.said(case))
