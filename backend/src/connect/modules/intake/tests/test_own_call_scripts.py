# pyright: reportPrivateUsage=false
"""An organization's own voice scripts (Messaging, Voice scripts) in Voice AI patient
calls: its default opening and voicemail are said when it has them, the identity question
and the recording notice are always kept, words that hold anything clinical are never
said, and with no script the built-in words stay. Synthetic data only."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from uuid import UUID

from connect.integrations.ports import OutboundCall
from connect.modules.intake.domain.calls import (
    PATIENT_IDENTITY_ASK,
    SlotOption,
    patient_call_words,
    patient_words_ok,
)
from connect.modules.intake.tests.call_fakes import phone_consent, with_calls
from connect.modules.intake.tests.fakes import TENANT, USER, World, all_at
from connect.modules.intake.tests.test_voice_calls import _patient_case


def _options() -> tuple[SlotOption, ...]:
    start = datetime(2026, 11, 24, 15, 0, tzinfo=UTC)
    return (
        SlotOption(start, start + timedelta(hours=2), "Tuesday, November 24, 10:00 AM to 12:00 PM"),
    )


def test_with_no_own_script_the_built_in_words_stay() -> None:
    first, told = patient_call_words(
        practice="Sample Medical Supply", callback="555-010-0100", options=_options()
    )
    assert first.startswith("Hello, this is the automated scheduling assistant for Sample")
    assert (
        "leave only this message: 'This is Sample Medical Supply calling to set up a visit. "
        "Please call us at 555-010-0100.'" in told
    )


def test_the_own_opening_is_followed_by_the_identity_question() -> None:
    first, told = patient_call_words(
        practice="Sample Medical Supply",
        callback="555-010-0100",
        options=_options(),
        opening="Good day from the Sample Medical Supply scheduling desk.",
        voicemail="Sample Medical Supply here. Please ring us back at 555-010-0100.",
    )
    assert (
        first == f"Good day from the Sample Medical Supply scheduling desk. {PATIENT_IDENTITY_ASK}"
    )
    assert "leave only this message: 'Sample Medical Supply here. Please ring us back" in told
    assert patient_words_ok(first) and patient_words_ok(told)


def test_own_words_that_name_anything_clinical_are_not_said() -> None:
    first, told = patient_call_words(
        practice="Sample Medical Supply",
        callback="555-010-0100",
        options=_options(),
        opening="Hello, we are calling about your CPAP.",
        voicemail="Call us about your oxygen order.",
    )
    assert "CPAP" not in first and first.startswith("Hello, this is the automated scheduling")
    assert "oxygen" not in told.casefold()
    assert "calling to set up a visit" in told


class FakeWords:
    """Messaging's library, as Intake sees it: the default script of a use, filled."""

    def __init__(self, scripts: Mapping[str, str]) -> None:
        self.scripts = dict(scripts)
        self.asked: list[tuple[UUID, str, dict[str, str]]] = []

    async def voice_words(self, tenant_id: UUID, use: str, values: Mapping[str, str]) -> str | None:
        self.asked.append((tenant_id, use, dict(values)))
        found = self.scripts.get(use)
        if found is None:
            return None
        for name, value in values.items():
            found = found.replace("{" + name + "}", value)
        return found


async def test_a_patient_call_says_the_organizations_own_opening_and_voicemail() -> None:
    world = World()
    world.set_settings(autonomy=all_at("automatic", scheduling_assistant="suggest"))
    service, _store, voice = with_calls(world)
    words = FakeWords(
        {
            "outbound_call": "Hi, this is {organization_name} calling to find a visit time.",
            "voicemail": "This is {organization_name}. Call us back at {callback_number}.",
        }
    )
    service._own_words = words
    case = await _patient_case(world)
    assert case.patient_id is not None
    await phone_consent(world, case.patient_id)
    await service.chosen(world.case(case), "patient_schedule", by=USER)
    placed: OutboundCall = voice.placed[0]  # type: ignore[union-attr]
    assert placed.first_message.startswith("Hi, this is ")
    assert placed.first_message.endswith(PATIENT_IDENTITY_ASK)
    assert "Call us back at" in placed.instructions
    # Only the organization's name and number go in: nothing about the patient.
    for _tenant, _use, values in words.asked:
        assert set(values) == {"organization_name", "organization_phone", "callback_number"}
    for word in ("Testa", "Sampleton", "1957"):
        assert word not in placed.first_message and word not in placed.instructions
    assert {use for _t, use, _v in words.asked} == {"outbound_call", "voicemail"}
    assert all(tenant == TENANT for tenant, _u, _v in words.asked)


async def test_with_no_default_script_the_call_keeps_the_built_in_words() -> None:
    world = World()
    world.set_settings(autonomy=all_at("automatic", scheduling_assistant="suggest"))
    service, _store, voice = with_calls(world)
    service._own_words = FakeWords({})
    case = await _patient_case(world)
    assert case.patient_id is not None
    await phone_consent(world, case.patient_id)
    await service.chosen(world.case(case), "patient_schedule", by=USER)
    placed: OutboundCall = voice.placed[0]  # type: ignore[union-attr]
    assert placed.first_message.startswith("Hello, this is the automated scheduling assistant")
    assert "calling to set up a visit" in placed.instructions
