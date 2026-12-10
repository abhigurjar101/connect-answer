"""Wave 3, audit C0262 and C0264: the delay notice to the patient and overdue items on the
built-in process. Both are off for every organization until it switches them on; a preview
says what switching them on would do. All data is invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import Any
from uuid import UUID

import pytest

from connect.modules.intake.api.accuracy_routes import AccuracyBody, AccuracyResponse
from connect.modules.intake.application.accuracy import AccuracyDesk, AccuracyView
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.domain.accuracy import (
    BUILTIN_HOURS,
    TIMED_STAGES,
    AccuracySettings,
    accuracy_json,
    accuracy_of,
    builtin_over,
    changed_keys,
    clean_accuracy,
    delayed,
    legacy,
    new_organization,
)
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.domain.templates import BUILT_IN, KIND_LABEL, STARTER_KINDS
from connect.modules.intake.tests.fakes import TENANT, USER, World
from connect.platform.common.errors import ValidationError

CONSENT = Consent(text=True, phone="5550100142")
ADMIN = Actor(user_id=USER, administrator=True)


class MemoryAccuracy:
    def __init__(self, settings: AccuracySettings | None = None) -> None:
        self.kept: dict[UUID, AccuracySettings] = {}
        if settings is not None:
            self.kept[TENANT] = settings

    async def get(self, tenant_id: UUID) -> AccuracySettings | None:
        return self.kept.get(tenant_id)

    async def save(
        self, tenant_id: UUID, settings: AccuracySettings, *, at: datetime, by: UUID | None
    ) -> None:
        self.kept[tenant_id] = replace(settings, saved=True, updated_at=at, updated_by=by)


class MemoryAudit:
    def __init__(self) -> None:
        self.records: list[Any] = []

    async def record(self, record: Any) -> None:
        self.records.append(record)


async def _delays(world: World, case: Case) -> list[Any]:
    found = await world.store.messages(TENANT, case.id)
    return [m for m in found if m.kind == "order_delayed"]


# ---- the switches ---------------------------------------------------------------------


def test_both_switches_are_off_for_every_organization_old_and_new() -> None:
    for start in (legacy(), new_organization()):
        assert not start.delay_notice and not start.builtin_overdue
        assert start.delay_notice_days == 7
        assert dict(start.builtin_hours) == BUILTIN_HOURS
    # A row saved before the switches existed keeps them off with the starter values.
    old = accuracy_of({"wrong_patient_stop": True})
    assert not old.delay_notice and not old.builtin_overdue
    assert dict(old.builtin_hours) == BUILTIN_HOURS


def test_the_switches_round_trip_and_are_checked() -> None:
    on = clean_accuracy(
        replace(
            legacy(),
            delay_notice=True,
            delay_notice_days=10,
            builtin_overdue=True,
            builtin_hours=(("authorization", 48), ("documents", 0)),
        )
    )
    # Every step is listed; the steps not given keep their starter hours.
    assert [stage for stage, _ in on.builtin_hours] == list(TIMED_STAGES)
    assert on.step_hours("authorization") == 48 and on.step_hours("documents") == 0
    assert on.step_hours("review") == BUILTIN_HOURS["review"]
    again = accuracy_of(accuracy_json(on))
    assert (again.delay_notice, again.delay_notice_days, again.builtin_overdue) == (True, 10, True)
    assert again.builtin_hours == on.builtin_hours
    assert set(changed_keys(legacy(), on)) == {
        "delay_notice",
        "delay_notice_days",
        "builtin_overdue",
        "builtin_hours",
    }
    for bad in (
        replace(legacy(), delay_notice_days=0),
        replace(legacy(), delay_notice_days=61),
        replace(legacy(), builtin_hours=(("done", 4),)),
        replace(legacy(), builtin_hours=(("review", -1),)),
    ):
        with pytest.raises(ValidationError):
            clean_accuracy(bad)


def test_a_save_that_leaves_the_new_switches_out_keeps_them() -> None:
    """A screen that does not know the new switches never turns them off by saving."""
    kept = clean_accuracy(
        replace(
            legacy(),
            delay_notice=True,
            delay_notice_days=5,
            builtin_overdue=True,
            builtin_hours=(("review", 12),),
        )
    )
    body = AccuracyBody(send_allowed=["doctor_fax"], wrong_patient_stop=True)
    saved = body.settings(kept)
    assert (saved.delay_notice, saved.delay_notice_days, saved.builtin_overdue) == (True, 5, True)
    assert saved.step_hours("review") == 12 and saved.wrong_patient_stop
    changed = AccuracyBody(delay_notice=False, builtin_hours={"documents": 72}).settings(kept)
    assert not changed.delay_notice and changed.builtin_overdue
    assert changed.step_hours("documents") == 72 and changed.step_hours("review") == 12
    with pytest.raises(ValidationError):
        AccuracyBody(builtin_hours={"done": 4}).settings(kept)
    shown = AccuracyResponse.of(AccuracyView(kept, "saved"))
    assert [step.key for step in shown.builtin_steps] == list(TIMED_STAGES)
    review = next(step for step in shown.builtin_steps if step.key == "review")
    assert (review.hours, review.starter_hours) == (12, BUILTIN_HOURS["review"])


def test_the_rules_of_a_delay_and_of_an_overdue_step() -> None:
    on = replace(legacy(), delay_notice=True, builtin_overdue=True)

    def told(
        settings: AccuracySettings,
        hours: float,
        *,
        stage: str = "authorization",
        state: str = "waiting",
        waiting_for: str = "payer",
        has_patient: bool = True,
    ) -> bool:
        return delayed(
            settings,
            stage=stage,
            state=state,
            waiting_for=waiting_for,
            hours=hours,
            has_patient=has_patient,
        )

    assert told(on, 7 * 24)
    assert not told(on, 7 * 24 - 1)
    assert not told(legacy(), 30 * 24)  # switched off
    assert not told(on, 30 * 24, waiting_for="patient")
    assert not told(on, 30 * 24, state="running")
    assert not told(on, 30 * 24, stage="read")
    assert not told(on, 30 * 24, has_patient=False)
    assert builtin_over(on, stage="authorization", state="waiting", hours=121) == 120
    assert builtin_over(on, stage="authorization", state="waiting", hours=119) is None
    assert builtin_over(legacy(), stage="authorization", state="waiting", hours=999) is None
    no_limit = replace(on, builtin_hours=(("authorization", 0),))
    assert builtin_over(no_limit, stage="authorization", state="waiting", hours=999) is None


def test_the_delay_message_is_plain_and_a_starter_for_review() -> None:
    assert "order_delayed" in STARTER_KINDS
    assert "needs your review" in KIND_LABEL["order_delayed"]
    words = BUILT_IN["order_delayed"]
    assert "{client_name}" in words and "STOP" in words
    for clinical in ("doctor", "insurance", "authorization", "diagnosis", "{link}"):
        assert clinical not in words


# ---- C0264: overdue on the built-in process --------------------------------------------


async def test_builtin_overdue_raises_one_item_and_settling_it_moves_nothing() -> None:
    """Mirrors test_a_time_limit_raises_one_item_and_settling_it_moves_nothing on the
    built-in process, once the organization switched its step times on."""
    world = World()
    case = await world.one()
    assert (case.stage, case.state) == ("authorization", "waiting")
    world.later(hours=200)
    # Switched off (today's behavior): nothing is timed on the built-in process.
    assert await world.engine.time_limits(TENANT) == 0
    world.engine.accuracy = MemoryAccuracy(
        replace(legacy(), builtin_overdue=True, builtin_hours=(("authorization", 2),))
    )
    assert await world.engine.time_limits(TENANT) == 1
    assert await world.engine.time_limits(TENANT) == 0  # said once for this visit
    item = world.open_item(case)
    assert item.reason == "step_over_time"
    assert "Prior authorization has taken over 2 hours" in item.detail
    before = world.case(case)
    after = await world.engine.resolve(TENANT, item.id, Resolution("done"), by=USER)
    assert (after.stage, after.state) == (before.stage, before.state)
    world.later(hours=5)
    assert await world.engine.time_limits(TENANT) == 0  # settled: not raised again


async def test_builtin_overdue_preview_counts_the_open_orders_and_the_change_is_audited() -> None:
    world = World()
    await world.one()
    world.later(hours=200)
    kept = MemoryAccuracy()
    world.engine.accuracy = kept
    audit = MemoryAudit()
    desk = AccuracyDesk(world.store, world.engine, kept, audit=audit, now=lambda: world.clock)  # type: ignore[arg-type]
    proposed = replace(legacy(), builtin_overdue=True)
    lines = {line.key: line for line in await desk.preview(TENANT, proposed)}
    assert lines["builtin_overdue"].count == 1
    assert "would now get a" in lines["builtin_overdue"].words
    # The preview changed nothing.
    assert await kept.get(TENANT) is None
    _, saved = await desk.save(TENANT, ADMIN, proposed, now=world.clock)
    assert [line.key for line in saved] == ["builtin_overdue"]
    (record,) = audit.records
    assert record.action == "intake.accuracy_changed"
    assert "builtin_overdue" in record.detail["changed"]
    assert record.detail["builtin_overdue"] is True


# ---- C0262: the delay notice -------------------------------------------------------------


async def test_the_delay_notice_is_drafted_once_per_delay_through_the_one_sending_path() -> None:
    world = World()
    case = await world.one()
    await world.patients.save_consent(TENANT, case.patient_id, CONSENT)  # pyright: ignore[reportArgumentType]
    assert (case.stage, case.state) == ("authorization", "waiting")
    world.later(days=8)
    # Switched off (today's behavior): nobody is told.
    assert await world.engine.delay_notices(TENANT) == 0
    assert await _delays(world, case) == []
    world.engine.accuracy = MemoryAccuracy(replace(legacy(), delay_notice=True))
    assert await world.engine.delay_notices(TENANT) == 1
    found = await _delays(world, case)
    assert found and all(m.audience == "patient" for m in found)
    assert {m.status for m in found} <= {"queued", "sent", "delivered", "scheduled"}
    assert any("delay notice" in line for line in world.said(case))
    # Once for this delay, however many passes.
    world.later(days=3)
    assert await world.engine.delay_notices(TENANT) == 0
    assert len(await _delays(world, case)) == len(found)
    # The order itself did not move.
    assert (world.case(case).stage, world.case(case).state) == ("authorization", "waiting")


async def test_the_delay_notice_waits_for_its_days_and_respects_shadow_and_consent() -> None:
    world = World(level="shadow")
    case = await world.one()
    world.engine.accuracy = MemoryAccuracy(
        replace(legacy(), delay_notice=True, delay_notice_days=3)
    )
    world.later(days=2)
    assert await world.engine.delay_notices(TENANT) == 0  # not long enough yet
    world.later(days=2)
    await world.engine.delay_notices(TENANT)
    # Shadow, or no consent on file: nothing goes to the patient, and it is said.
    sent = await _delays(world, case)
    assert not [m for m in sent if m.status in ("queued", "sent", "delivered")]
    assert any(
        "Shadow: would now tell the patient" in line or "was not sent" in line
        for line in world.said(case)
    )
    assert world.outbox.all("text") == []


async def test_the_delay_notice_preview_counts_the_patients_who_would_be_told() -> None:
    world = World()
    await world.one()
    world.later(days=8)
    kept = MemoryAccuracy()
    world.engine.accuracy = kept
    desk = AccuracyDesk(world.store, world.engine, kept, now=lambda: world.clock)  # type: ignore[arg-type]
    lines = {
        line.key: line for line in await desk.preview(TENANT, replace(legacy(), delay_notice=True))
    }
    assert lines["delay_notice"].count == 1
    assert "would now be told" in lines["delay_notice"].words
