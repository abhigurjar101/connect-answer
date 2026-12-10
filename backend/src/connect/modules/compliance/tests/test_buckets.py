"""The old dashboard's other buckets (no data, ad hoc, therapy, AHI, central apnoea,
initial, long term, no issue), its filter by what other modules keep, the facts the old
grids showed beside a device, and "Mark as Long Term". Records in memory; all names and
numbers are invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from connect.modules.compliance.application.ports import OrderFacts
from connect.modules.compliance.domain.devices import DeviceIssue
from connect.modules.compliance.domain.work import Therapy
from connect.modules.compliance.tests.fakes import FakeFacts
from connect.modules.compliance.tests.test_work import ORDER, SETUP, TENANT, USER, Rig
from connect.platform.common.errors import ConflictError

NPI = "1234567893"
TECH = UUID("77777777-7777-4777-8777-777777777777")


async def _in(rig: Rig, issue: DeviceIssue) -> bool:
    found, total = await rig.service.devices(TENANT, issue=issue)
    return total == 1 and len(found) == 1


async def test_a_device_without_recent_use_is_no_data_and_typed_use_is_ad_hoc() -> None:
    rig = Rig()
    await rig.device()
    rig.on(SETUP + timedelta(days=10))
    assert await _in(rig, "no_data")
    # No maker's system: its use comes from reports, the old "Ad hoc".
    assert await _in(rig, "ad_hoc")
    assert not await _in(rig, "no_issue")


async def test_therapy_ahi_and_central_apnoea_buckets_come_from_the_therapy_detail() -> None:
    rig = Rig()
    device_id = await rig.device()
    day = SETUP + timedelta(days=5)
    rig.on(day + timedelta(days=1))
    await rig.service.record_usage(TENANT, device_id, [(day, 300)])
    assert await _in(rig, "no_issue")
    received = datetime(2026, 9, 7, tzinfo=UTC)
    await rig.store.put_therapy(
        [
            Therapy(
                device_id=device_id,
                day=day,
                minutes=300,
                received_at=received,
                ahi=6.0,
                leak_95=30.0,
                central_ai=5.5,
            )
        ]
    )
    for issue in ("therapy", "ahi", "central_apnea"):
        assert await _in(rig, issue)
    assert not await _in(rig, "no_issue")
    assert not await _in(rig, "no_data")


async def test_a_person_marks_a_met_device_as_long_term() -> None:
    rig = Rig()
    device_id = await rig.met()
    assert await _in(rig, "initial")
    marked = await rig.service.mark_long_term(TENANT, USER, device_id)
    assert marked.long_term_since is not None and marked.next_check_on is not None
    assert await _in(rig, "long_term") and not await _in(rig, "initial")
    assert (await rig.service.history(TENANT, device_id))[-1].reason == "Marked as long term"
    with pytest.raises(ConflictError, match="already"):
        await rig.service.mark_long_term(TENANT, USER, device_id)


async def test_only_a_met_device_goes_to_long_term() -> None:
    rig = Rig()
    device_id = await rig.device()
    with pytest.raises(ConflictError, match="only a device that met"):
        await rig.service.mark_long_term(TENANT, USER, device_id)


async def test_the_filter_matches_the_doctor_payer_plan_and_technician() -> None:
    rig = Rig()
    device_id = await rig.met()
    facts = OrderFacts(
        prescriber_npi=NPI,
        prescriber_name="Dr. Invented",
        primary_payer_id="P1",
        primary_payer="Invented Health",
        plan_type="PPO",
        technician_id=TECH,
        technician="Van 1",
        last_note="Called the patient",
    )
    fake = FakeFacts({ORDER: replace(facts, facility="Sample Care Home", stat="Yes")})
    rig.service._facts = fake  # pyright: ignore[reportPrivateUsage]
    assert (await rig.service.devices(TENANT, prescriber_npi=NPI))[1] == 1
    assert not fake.details_asked
    assert (await rig.service.devices(TENANT, prescriber_npi="1111111111"))[1] == 0
    assert (await rig.service.devices(TENANT, payer_id="P1", plan_type="ppo"))[1] == 1
    assert (await rig.service.devices(TENANT, technician_id=TECH))[1] == 1
    assert (await rig.service.devices(TENANT, maker="resmed"))[1] == 0
    [(device, fact, window, days)] = await rig.service.device_facts(TENANT, [device_id])
    assert device.id == device_id and fact.technician == "Van 1"
    assert fake.details_asked and (fact.facility, fact.stat) == ("Sample Care Home", "Yes")
    assert window is not None and window.result == "met" and days == 21
    choices = await rig.service.filter_choices(TENANT)
    assert choices[0][1].prescriber_npi == NPI


async def test_facts_leave_out_another_organizations_device() -> None:
    rig = Rig()
    device_id = await rig.device()
    stored = rig.store.devices_by_id[device_id]
    rig.store.devices_by_id[device_id] = replace(stored, tenant_id=USER)
    assert await rig.service.device_facts(TENANT, [device_id]) == []
