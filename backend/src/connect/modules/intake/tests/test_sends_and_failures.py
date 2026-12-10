"""Sends that go only to the right number and only once, and cases that keep failing.

The doctor's fax number must be read at high confidence or match the directory before
patient data is faxed (a floor at every level). A send that timed out is looked up, or a
person is asked, before it could go again. A case whose step keeps failing waits longer
each time and then goes to a person, out of the due queue."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from uuid import UUID

import pytest

from connect.integrations.ports import Attachment, NoAnswer, ProposedValue
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.domain.directory import Doctor
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.domain.workflow import Autonomy
from connect.modules.intake.infrastructure.simulators import Outbox
from connect.modules.intake.tests.fakes import (
    CPAP_FAX,
    NOW,
    TENANT,
    USER,
    SecondLabelReader,
    World,
    all_at,
)
from connect.modules.intake.tests.test_engine_review_fixes import Transactions
from connect.modules.intake.tests.test_process import (
    _standard,  # pyright: ignore[reportPrivateUsage]
    _step,  # pyright: ignore[reportPrivateUsage]
)

PARTIAL = CPAP_FAX.split("\f")[0]
"""The order form alone: the doctor is asked for the rest."""


class NoFaxSecondReading(SecondLabelReader):
    """A second reading that does not find the doctor's fax: it is then read once only,
    at medium."""

    def propose(self, **kwargs: object) -> Sequence[ProposedValue]:  # type: ignore[override]
        found = super().propose(**kwargs)  # pyright: ignore[reportArgumentType]
        return [value for value in found if value.name != "physician_fax"]


def _fax_at_medium(level: Autonomy = "automatic") -> World:
    world = World(level=level)
    world.engine._outside = replace(world.outside, second=NoFaxSecondReading())  # pyright: ignore[reportPrivateUsage]
    return world


async def _settle(world: World, case: Case, action: str, **values: str) -> Case:
    item = world.open_item(case)
    return await world.engine.resolve(TENANT, item.id, Resolution(action, values), by=USER)


# ---- 6. the doctor's fax number --------------------------------------------------------


@pytest.mark.parametrize("level", ["suggest", "automatic"])
async def test_floor_a_fax_number_not_sure_is_confirmed_before_patient_data_goes(
    level: Autonomy,
) -> None:
    world = _fax_at_medium(level)
    case = await world.one(PARTIAL)
    assert (case.stage, case.reason) == ("documents", "confirm_fax_number")
    assert world.outbox.all("fax") == []
    item = world.open_item(case)
    assert "(555) 010-0199" in item.detail and "In the directory: none" in item.detail
    assert 'page 1: "' in item.detail  # the proof
    case = await _settle(world, case, "fax_number_right")
    assert case.waiting_for == "doctor"
    assert [sent.to for sent in world.outbox.all("fax")] == ["5550100199"]


async def test_a_person_can_correct_the_fax_number_and_the_send_goes_there() -> None:
    world = _fax_at_medium()
    case = await world.one(PARTIAL)
    case = await _settle(world, case, "fax_number_corrected", physician_fax="(555) 010-0111")
    assert case.waiting_for == "doctor"
    assert [sent.to for sent in world.outbox.all("fax")] == ["5550100111"]


async def test_a_number_that_matches_the_directory_is_sent_without_asking() -> None:
    world = _fax_at_medium()
    world.directory_store.people_rows[UUID(int=7)] = Doctor(
        id=UUID(int=7),
        tenant_id=TENANT,
        first_name="Pat",
        last_name="Exampleson",
        created_at=NOW,
        updated_at=NOW,
        npi="1999999984",
        fax="5550100199",
    )
    case = await world.one(PARTIAL)
    assert case.waiting_for == "doctor"
    assert len(world.outbox.all("fax")) == 1


async def test_floor_a_process_cannot_switch_the_fax_number_check_off() -> None:
    world = _fax_at_medium()
    world.set_settings(autonomy=all_at("automatic"), process_ceiling="automatic")
    world.approve_process(_step(_standard(), "documents", autonomy="automatic"))
    case = await world.one(PARTIAL)
    assert case.reason == "confirm_fax_number"
    assert world.outbox.all("fax") == []


# ---- 7a. no blind second send ------------------------------------------------------------


class TimesOutOnce(Outbox):
    """The fax goes, but the first answer never comes back in time."""

    def __init__(self, *, can_look_up: bool) -> None:
        super().__init__()
        self.calls = 0
        self._can_look_up = can_look_up

    def send(
        self,
        *,
        idempotency_key: str,
        body: str,
        channel: str = "fax",
        to: str = "",
        to_number: str = "",
        subject: str = "",
        attachment: Attachment | None = None,
    ) -> str:
        self.calls += 1
        reference = super().send(
            idempotency_key=f"{idempotency_key}#{self.calls}",
            body=body,
            channel=channel,
            to=to,
            to_number=to_number,
            subject=subject,
            attachment=attachment,
        )
        self.keys[idempotency_key] = reference
        if self.calls == 1:
            raise NoAnswer("the fax service did not answer in time")
        return reference

    def sent_reference(self, idempotency_key: str) -> str | None:
        if not self._can_look_up:
            raise AssertionError("this fax service cannot be asked")
        return self.keys.get(idempotency_key)

    @property
    def keys(self) -> dict[str, str]:
        found: dict[str, str] = self.__dict__.setdefault("_keys", {})
        return found


class CannotLookUp(TimesOutOnce):
    def __getattribute__(self, name: str) -> object:
        if name == "sent_reference":
            raise AttributeError(name)
        return super().__getattribute__(name)


def _world_with(fax: Outbox) -> World:
    world = World()
    world.outbox = fax
    world.engine._outside = replace(world.outside, fax=fax)  # pyright: ignore[reportPrivateUsage]
    return world


async def test_a_timed_out_fax_is_looked_up_and_not_sent_again() -> None:
    fax = TimesOutOnce(can_look_up=True)
    world = _world_with(fax)
    case = await world.one(PARTIAL)
    assert case.state == "waiting"  # retried later, as before
    world.later(minutes=1)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.waiting_for == "doctor"
    assert fax.calls == 1


async def test_a_timed_out_fax_that_cannot_be_looked_up_goes_to_a_person() -> None:
    fax = CannotLookUp(can_look_up=False)
    world = _world_with(fax)
    case = await world.one(PARTIAL)
    assert (case.state, case.reason) == ("needs_person", "delivery_unknown")
    world.later(hours=1)
    await world.engine.run_due(TENANT)
    assert fax.calls == 1  # never resent while nobody knows
    case = await _settle(world, world.case(case), "delivered")
    assert case.waiting_for == "doctor"
    assert fax.calls == 1


async def test_a_person_who_says_it_did_not_arrive_sends_it_again() -> None:
    fax = CannotLookUp(can_look_up=False)
    world = _world_with(fax)
    case = await world.one(PARTIAL)
    case = await _settle(world, case, "send_again")
    assert case.waiting_for == "doctor"
    assert fax.calls == 2


class TextTimesOutOnce(Outbox):
    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def send(self, **kwargs: object) -> str:  # type: ignore[override]
        self.calls += 1
        reference = super().send(**kwargs)  # pyright: ignore[reportArgumentType]
        if self.calls == 1:
            raise NoAnswer("the text service did not answer in time")
        return reference


async def test_a_patient_text_that_timed_out_is_not_sent_again_blindly() -> None:
    world = World()
    provider = TextTimesOutOnce()
    world.use_provider(provider)
    case = await world.one()
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.stage == "registration"
    assert case.patient_id is not None
    await world.patients.save_consent(
        TENANT, case.patient_id, Consent(text=True, phone="5550100142")
    )
    case = await _settle(world, case, "retry", phone="5550100142")
    assert (case.state, case.reason) == ("needs_person", "delivery_unknown")
    world.later(hours=1)
    await world.engine.run_due(TENANT)
    assert provider.calls == 1
    case = await _settle(world, world.case(case), "delivered")
    assert case.waiting_for == "patient"
    assert provider.calls == 1


# ---- 7b. a case that keeps failing -------------------------------------------------------


async def test_a_case_that_keeps_failing_is_retried_with_gaps_then_raised() -> None:
    world = World()
    case = await world.one(PARTIAL)
    assert case.waiting_for == "doctor"

    async def broken(case: Case, agent: object) -> Case:
        raise RuntimeError("a bug in this step")

    world.engine._steps["documents"] = broken  # pyright: ignore[reportPrivateUsage, reportArgumentType]
    database = Transactions(world.store)
    world.later(days=4)
    waits: list[float] = []
    for _ in range(5):
        await world.engine.run_due(TENANT, checkpoint=database.checkpoint)
        found = world.case(case)
        if found.state == "needs_person":
            break
        assert found.state == "waiting" and found.wait_until is not None
        waits.append((found.wait_until - world.clock).total_seconds())
        world.later(seconds=waits[-1] + 1)
    found = world.case(case)
    assert waits == sorted(waits) and len(waits) == 4
    assert (found.state, found.reason) == ("needs_person", "step_keeps_failing")
    # Out of the due queue: a newer case is no longer blocked by it.
    assert found.id not in {c.id for c in await world.store.due_cases(TENANT, world.clock)}
