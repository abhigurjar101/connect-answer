"""Coverage checked before a resupply order is made: the order waits, with a "Needs you"
item, when coverage is not active, the member is not found, the payer changed, or an item
is not due yet; a person may release it anyway with a reason. Synthetic data."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.resupply.application.ports import PolicyState
from connect.modules.resupply.application.service import RELEASE_HELD
from connect.modules.resupply.domain.cycles import Confirmation
from connect.modules.resupply.domain.release import (
    CoverageAnswer,
    CoverageOutcome,
    ReleaseCheck,
    ReleaseSettings,
    clean_override,
)
from connect.modules.resupply.tests.test_resupply import TENANT, TODAY, USER, Rig
from connect.platform.common.errors import ValidationError


@dataclass
class StubCoverage:
    outcome: CoverageOutcome = "active"
    connected: bool = True
    asked: list[tuple[str, tuple[str, ...]]] = field(
        default_factory=list[tuple[str, tuple[str, ...]]]
    )

    async def check(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID,
        payer_id: str,
        codes: Sequence[str],
        cycle_id: UUID,
    ) -> CoverageAnswer:
        self.asked.append((payer_id, tuple(codes)))
        return CoverageAnswer(self.outcome, payer_id=payer_id, check_id=uuid4())


@dataclass
class MemoryReleases:
    settings: dict[UUID, ReleaseSettings] = field(default_factory=dict[UUID, ReleaseSettings])
    checks: dict[UUID, ReleaseCheck] = field(default_factory=dict[UUID, ReleaseCheck])
    history: list[ReleaseCheck] = field(default_factory=list[ReleaseCheck])

    async def release_settings(self, tenant_id: UUID) -> ReleaseSettings:
        return self.settings.get(tenant_id, ReleaseSettings(tenant_id=tenant_id))

    async def save_release_settings(self, settings: ReleaseSettings) -> None:
        self.settings[settings.tenant_id] = settings

    async def release_check(self, tenant_id: UUID, cycle_id: UUID) -> ReleaseCheck | None:
        return self.checks.get(cycle_id)

    async def save_release_check(self, check: ReleaseCheck) -> None:
        self.checks[check.cycle_id] = check
        self.history.append(check)

    async def last_released_payer(self, tenant_id: UUID, enrolment_id: UUID) -> str:
        done = [
            c
            for c in self.checks.values()
            if c.enrolment_id == enrolment_id and c.outcome != "held" and c.payer_id
        ]
        done.sort(key=lambda c: c.checked_at)
        return done[-1].payer_id if done else ""


def _rig(
    outcome: CoverageOutcome = "active", *, connected: bool = True
) -> tuple[Rig, StubCoverage, MemoryReleases]:
    rig = Rig()
    coverage = StubCoverage(outcome, connected)
    releases = MemoryReleases()
    rig.service._checks = coverage  # pyright: ignore[reportPrivateUsage]
    rig.service._releases = releases  # pyright: ignore[reportPrivateUsage]
    return rig, coverage, releases


async def _confirmed(rig: Rig, *, insurance_changed: bool = False) -> UUID:
    rig.delivered("A7032", TODAY - timedelta(days=28))
    enrolment_id = await rig.enrolled()
    await rig.service.run(TENANT)
    (cycle,), _ = await rig.service.cycles(TENANT, enrolment_id=enrolment_id)
    after = await rig.service.confirm(
        TENANT,
        cycle.id,
        Confirmation(
            "person",
            (("A7032", 2),),
            insurance_changed=insurance_changed,
            insurance_note="New card" if insurance_changed else "",
        ),
        by=USER,
    )
    return after.id


async def test_active_coverage_releases_the_order_with_the_items_codes() -> None:
    rig, coverage, releases = _rig("active")
    cycle_id = await _confirmed(rig)
    cycle = await rig.service.cycle(TENANT, cycle_id)
    assert cycle.status == "ordered" and len(rig.orders.made) == 1
    assert coverage.asked == [("P1", ("A7032",))]
    check = releases.checks[cycle_id]
    assert (check.outcome, check.coverage, check.payer_id) == ("released", "active", "P1")


@pytest.mark.parametrize(
    ("outcome", "words"),
    [
        ("inactive", "The coverage is not active."),
        ("not_found", "The payer did not find the member."),
        ("pending", "The payer has not answered yet."),
    ],
)
async def test_the_order_waits_with_an_item_when_coverage_does_not_hold(
    outcome: CoverageOutcome, words: str
) -> None:
    rig, _coverage, releases = _rig(outcome)
    cycle_id = await _confirmed(rig)
    cycle = await rig.service.cycle(TENANT, cycle_id)
    assert cycle.status == "confirmed" and cycle.order_id is None and rig.orders.made == []
    assert releases.checks[cycle_id].reason.startswith(words)
    assert [(kind, summary) for _id, kind, summary in rig.items.raised] == [
        (RELEASE_HELD, f"Resupply order held: {releases.checks[cycle_id].reason}")
    ]
    # Checked again on the job: the same reason raises no second item.
    await rig.service.run(TENANT)
    assert len(rig.items.raised) == 1


async def test_a_held_order_is_made_once_coverage_holds_on_the_next_run() -> None:
    rig, coverage, _releases = _rig("pending")
    cycle_id = await _confirmed(rig)
    coverage.outcome = "active"
    await rig.service.run(TENANT)
    assert (await rig.service.cycle(TENANT, cycle_id)).status == "ordered"


async def test_an_insurance_change_or_a_new_payer_holds_the_order() -> None:
    rig, _c, releases = _rig("active")
    cycle_id = await _confirmed(rig, insurance_changed=True)
    assert releases.checks[cycle_id].reason.startswith("The contact said their insurance changed")

    rig2, _c2, releases2 = _rig("active")
    first = await _confirmed(rig2)
    assert releases2.checks[first].outcome == "released"
    rig2.coverage.state = PolicyState(in_force=True, payer_id="P2")
    rig2.later(31)
    await rig2.service.run(TENANT)
    (cycle,), _ = await rig2.service.cycles(TENANT, statuses=("asking",))
    held = await rig2.service.confirm(
        TENANT, cycle.id, Confirmation("person", (("A7032", 2),)), by=USER
    )
    assert held.status == "confirmed"
    assert releases2.checks[held.id].reason.startswith("The payer changed")


async def test_an_item_not_due_yet_holds_the_order() -> None:
    rig, _c, releases = _rig("active")
    cycle_id = await _confirmed(rig)
    assert (await rig.service.cycle(TENANT, cycle_id)).status == "ordered"
    # Another delivery came meanwhile: the next cycle's item is not due on its day.
    rig.later(31)
    await rig.service.run(TENANT)
    (cycle,), _ = await rig.service.cycles(TENANT, statuses=("asking",))
    rig.delivered("A7032", TODAY + timedelta(days=30))
    held = await rig.service.confirm(
        TENANT, cycle.id, Confirmation("person", (("A7032", 2),)), by=USER
    )
    assert held.status == "confirmed"
    assert releases.checks[held.id].reason.startswith("Not due yet: A7032")


async def test_a_person_releases_anyway_with_a_reason_and_off_means_no_check() -> None:
    rig, coverage, releases = _rig("inactive")
    cycle_id = await _confirmed(rig)
    with pytest.raises(ValidationError):
        clean_override("  ")
    still = await rig.service.release(TENANT, cycle_id, by=USER)
    assert still.status == "confirmed"
    done = await rig.service.release(
        TENANT, cycle_id, by=USER, override_reason="Payer confirmed by phone"
    )
    assert done.status == "ordered"
    kept = releases.checks[cycle_id]
    assert (kept.outcome, kept.by, kept.payer_id) == ("overridden", USER, "P1")

    off, coverage2, _r = _rig("inactive")
    await off.service.save_release_settings(TENANT, USER, "off")
    cycle_id = await _confirmed(off)
    assert (await off.service.cycle(TENANT, cycle_id)).status == "ordered"
    assert coverage2.asked == []
    assert coverage.asked  # the first client was checked


async def test_by_default_coverage_is_checked_only_when_eligibility_is_connected() -> None:
    rig, coverage, _r = _rig("inactive", connected=False)
    cycle_id = await _confirmed(rig)
    assert (await rig.service.cycle(TENANT, cycle_id)).status == "ordered"
    assert coverage.asked == []
    found, connected = await rig.service.release_settings(TENANT)
    assert (found.check_coverage, connected, found.on(connected)) == ("default", False, False)
