# pyright: reportPrivateUsage=false
"""Intake's patient messages go out only through `messaging`: its consent gate stops a
message to a patient marked do-not-contact, its quiet hours hold a text in the patient's own
time zone until they end, and Intake's pass sends it then. Each of Intake's messages has a
purpose and a template registered with messaging. All data is invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

from connect.modules.intake.domain.templates import (
    CHANNELS,
    MESSAGE_KINDS,
    PURPOSE,
    TEMPLATES,
)
from connect.modules.intake.tests.fakes import TENANT, World
from connect.modules.intake.tests.test_messages import FIRST_PAGE, UUID_PATIENT, _known_patient


def _rows(world: World, kind: str) -> list[tuple[str, str]]:
    return [(m.status, m.problem) for m in world.store.message_rows.values() if m.kind == kind]


async def test_a_patient_marked_do_not_contact_gets_no_text_and_it_is_kept_as_blocked() -> None:
    world = World()
    await _known_patient(world)
    person = world.contact_store.rows[UUID_PATIENT]
    world.contact_store.rows[UUID_PATIENT] = replace(person, do_not_contact=True)
    case = await world.one(FIRST_PAGE)
    assert world.outbox.all("text") == []
    assert _rows(world, "order_received") == [("blocked", "the contact is marked do not contact")]
    assert any(
        "was not sent: the contact is marked do not contact" in line for line in world.said(case)
    )
    # The doctor's fax does not pass the gate: it goes to the doctor, not the patient.
    assert len(world.outbox.all("fax")) == 1


async def test_a_text_waits_for_the_quiet_hours_to_end_in_the_patients_time_zone() -> None:
    world = World()
    await _known_patient(world)
    person = world.contact_store.rows[UUID_PATIENT]
    # 15:00 UTC is 10:00 for the client in New York, inside its contact hours, but 07:00
    # for the patient in Los Angeles: still the quiet hours there.
    world.contact_store.rows[UUID_PATIENT] = replace(person, time_zone="America/Los_Angeles")
    await world.one(FIRST_PAGE)
    assert world.outbox.all("text") == []
    [held] = [m for m in world.store.message_rows.values() if m.kind == "order_received"]
    assert held.status == "scheduled"
    assert held.send_at == datetime(2026, 11, 23, 16, 0, tzinfo=UTC)
    world.later(hours=1, minutes=5)
    await world.engine.deliver_due(TENANT)
    # It, and the "waiting on your doctor" text held with it, go once the hours end.
    assert len(world.outbox.all("text")) == 2
    assert world.store.message_rows[held.id].status == "delivered"
    attempts = await world.messaging.attempts(TENANT, held.id)
    assert [a.status for a in attempts] == ["scheduled", "delivered"]


def test_every_intake_message_has_a_purpose_and_a_template_in_messaging() -> None:
    assert set(PURPOSE) == set(MESSAGE_KINDS)
    assert {(t.key, t.channel) for t in TEMPLATES} == {
        (kind, channel) for kind in MESSAGE_KINDS for channel in CHANNELS[kind]
    }
    assert all(t.owner == "intake" for t in TEMPLATES)
    # Only the confirmation of a time the patient booked is transactional among the
    # patient messages; every other one needs consent and waits out the quiet hours.
    transactional = {
        kind
        for kind in MESSAGE_KINDS
        if "text" in CHANNELS[kind] and PURPOSE[kind] == "transactional"
    }
    assert transactional == {"setup_confirmed"}
