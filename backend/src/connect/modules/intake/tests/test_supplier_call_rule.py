# pyright: reportPrivateUsage=false
"""Medicare's supplier call rule (42 U.S.C. 1395m(a)(17)) on Voice AI patient calls: a
Medicare patient is called only with written permission, about an order already delivered,
or after a delivery in the last 15 months; checked when the call is queued and again right
before it is dialed. Payer calls and patients of other payers are not under it. Synthetic
data only."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from connect.modules.contacts.domain.people import ChannelConsent, call_consent
from connect.modules.intake.application.calls import SupplierRuleRefused
from connect.modules.intake.domain.calls import (
    SUPPLIER_RULE_REFUSED,
    Delivered,
    months_before,
    supplier_call_check,
)
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.tests.call_fakes import MemoryDeliveries, phone_consent, with_calls
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World, all_at
from connect.platform.common.errors import ValidationError

NOW = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)
ORDER = uuid4()
OTHER = uuid4()

# ---- the rule, pure ---------------------------------------------------------------------


def _check(**kwargs: object) -> str:
    values: dict[str, object] = {
        "medicare": True,
        "written_permission": False,
        "order_id": ORDER,
        "delivered": (),
        "now": NOW,
    }
    values.update(kwargs)
    return supplier_call_check(**values).basis  # type: ignore[arg-type]


def test_a_patient_who_is_not_on_medicare_is_not_under_the_rule() -> None:
    assert _check(medicare=False) == "not_medicare"


def test_a_written_permission_allows_the_call() -> None:
    assert _check(written_permission=True) == "written"


def test_a_call_about_an_order_already_delivered_is_allowed() -> None:
    long_ago = Delivered(ORDER, NOW - timedelta(days=900))
    assert _check(delivered=(long_ago,)) == "furnished"


def test_a_delivery_in_the_last_15_months_allows_the_call() -> None:
    assert _check(delivered=(Delivered(OTHER, NOW - timedelta(days=400)),)) == "recent"
    edge = Delivered(OTHER, datetime(2025, 9, 1, 15, 0, tzinfo=UTC))
    assert _check(delivered=(edge,)) == "recent"


def test_nothing_written_and_nothing_delivered_lately_is_refused() -> None:
    found = supplier_call_check(
        medicare=True,
        written_permission=False,
        order_id=ORDER,
        delivered=(Delivered(OTHER, datetime(2025, 8, 31, 15, 0, tzinfo=UTC)),),
        now=NOW,
    )
    assert not found.allowed
    assert found.reason == SUPPLIER_RULE_REFUSED
    assert "no written permission" in found.reason and "15 months" in found.reason
    assert _check() == "refused"


def test_fifteen_months_are_counted_in_calendar_months() -> None:
    assert months_before(NOW, 15) == datetime(2025, 9, 1, 15, 0, tzinfo=UTC)
    end_of_may = datetime(2027, 5, 31, tzinfo=UTC)
    assert months_before(end_of_may, 15) == datetime(2026, 2, 28, tzinfo=UTC)


def test_written_permission_needs_the_consent_how_and_the_wording_version() -> None:
    at = NOW
    given = call_consent(
        ChannelConsent(text=True, phone="5550100142"),
        call=True,
        written=True,
        source="signed_form",
        wording_version="consent.v1",
        by=USER,
        at=at,
    )
    assert given.written_call_permission and given.text and given.phone == "5550100142"
    assert (given.call_recorded_by, given.call_recorded_at) == (USER, at)
    with pytest.raises(ValidationError, match="how the written"):
        call_consent(
            ChannelConsent(),
            call=True,
            written=True,
            source="",
            wording_version="v1",
            by=USER,
            at=at,
        )
    with pytest.raises(ValidationError, match="version"):
        call_consent(
            ChannelConsent(),
            call=True,
            written=True,
            source="paper",
            wording_version=" ",
            by=USER,
            at=at,
        )
    withdrawn = call_consent(
        given, call=False, written=True, source="paper", wording_version="v1", by=USER, at=at
    )
    assert not withdrawn.call and not withdrawn.written_call_permission
    spoken = call_consent(
        ChannelConsent(), call=True, written=False, source="", wording_version="", by=USER, at=at
    )
    assert spoken.call and not spoken.written_call_permission


# ---- through the calls service ----------------------------------------------------------


def _medicare(world: World) -> None:
    world.payer_list = [
        replace(p, medicare=True) if p.payer_id == "SHP01" else p for p in world.payer_list
    ]


async def _patient_case(world: World) -> Case:
    case = await world.one()
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.patient_id is not None
    from connect.modules.intake.domain.messages import Consent

    await world.patients.save_consent(
        TENANT, case.patient_id, Consent(text=True, phone="5550100142")
    )
    item = world.open_item(case)
    await world.engine.resolve(TENANT, item.id, Resolution("retry"), by=USER)
    for _ in range(3):
        world.later(days=2)
        await world.engine.run_due(TENANT)
    world.clock = world.clock.replace(hour=15)  # 10:00 in New York
    case = world.case(case)
    assert case.reason == "patient_not_responding"
    return case


async def test_a_medicare_patient_without_written_permission_or_delivery_is_not_called() -> None:
    world = World()
    _medicare(world)
    service, store, _voice = with_calls(world, deliveries=MemoryDeliveries())
    case = await _patient_case(world)
    assert case.patient_id is not None
    await phone_consent(world, case.patient_id)
    with pytest.raises(SupplierRuleRefused, match="supplier call rule"):
        await service.request(TENANT, case.id, "patient_schedule", by=USER)
    assert store.rows == {}
    # The item stays for a person.
    assert world.case(case).reason == "patient_not_responding"


async def test_automatic_flags_the_reason_and_calls_nobody() -> None:
    world = World()
    _medicare(world)
    service, store, _voice = with_calls(world, deliveries=MemoryDeliveries())
    case = await _patient_case(world)
    assert case.patient_id is not None
    await phone_consent(world, case.patient_id)
    await service.automatic(world.case(case), "patient_schedule")
    assert store.rows == {}
    flagged = [a for a in world.store.log if a.case_id == case.id and a.kind == "flag"]
    assert any(SUPPLIER_RULE_REFUSED in a.text for a in flagged)


async def test_a_medicare_patient_with_written_permission_is_called() -> None:
    world = World()
    _medicare(world)
    service, _store, voice = with_calls(world, deliveries=MemoryDeliveries())
    case = await _patient_case(world)
    assert case.patient_id is not None
    await phone_consent(world, case.patient_id, written=True)
    await service.chosen(world.case(case), "patient_schedule", by=USER)
    [call] = await service.for_case(TENANT, case.id)
    assert call.state != "cancelled"
    assert len(voice.placed) == 1  # type: ignore[union-attr]


async def test_a_call_about_a_delivered_order_or_after_a_recent_delivery_goes() -> None:
    for which in ("furnished", "recent"):
        world = World()
        _medicare(world)
        deliveries = MemoryDeliveries()
        service, _store, voice = with_calls(world, deliveries=deliveries)
        case = await _patient_case(world)
        assert case.patient_id is not None and case.order_id is not None
        await phone_consent(world, case.patient_id)
        order = case.order_id if which == "furnished" else uuid4()
        when = world.clock - timedelta(days=30 if which == "furnished" else 300)
        deliveries.rows[case.patient_id] = [Delivered(order, when)]
        await service.chosen(world.case(case), "patient_schedule", by=USER)
        assert len(voice.placed) == 1, which  # type: ignore[union-attr]


async def test_the_rule_is_checked_again_right_before_dialing() -> None:
    world = World()
    _medicare(world)
    service, _store, voice = with_calls(world, deliveries=MemoryDeliveries())
    case = await _patient_case(world)
    assert case.patient_id is not None
    await phone_consent(world, case.patient_id, written=True)
    world.clock = world.clock.replace(hour=2)  # 21:00 the evening before in New York
    await service.chosen(world.case(case), "patient_schedule", by=USER)
    [call] = await service.for_case(TENANT, case.id)
    assert call.state == "queued"
    # The written permission is withdrawn before the call goes.
    await phone_consent(world, case.patient_id, written=False)
    world.clock = world.clock.replace(hour=15)
    await service.collect(TENANT)
    [call] = await service.for_case(TENANT, case.id)
    assert call.state == "cancelled" and SUPPLIER_RULE_REFUSED in call.outcome
    assert voice.placed == []  # type: ignore[union-attr]
    flagged = [a for a in world.store.log if a.case_id == case.id and a.kind == "flag"]
    assert any(SUPPLIER_RULE_REFUSED in a.text for a in flagged)


async def test_a_patient_of_another_payer_is_not_under_the_rule() -> None:
    world = World()
    service, _store, voice = with_calls(world, deliveries=MemoryDeliveries())
    case = await _patient_case(world)
    assert case.patient_id is not None
    await phone_consent(world, case.patient_id)
    await service.chosen(world.case(case), "patient_schedule", by=USER)
    assert len(voice.placed) == 1  # type: ignore[union-attr]


async def test_payer_calls_are_not_under_the_rule() -> None:
    world = World()
    world.set_settings(autonomy=all_at("automatic", prior_auth_assistant="suggest"))
    service, _store, voice = with_calls(world, deliveries=MemoryDeliveries())
    world.set_settings(auth_check_limit=2)
    world.payer_list = [
        replace(p, phone="5550100111", medicare=True) if p.payer_id == "SHP01" else p
        for p in world.payer_list
    ]
    case = await world.one(CPAP_FAX.replace("ZZT0001234", "PEND000001"))
    if case.reason == "approve_step":
        item = world.open_item(case)
        case = await world.engine.resolve(TENANT, item.id, Resolution("approve"), by=USER)
    for _ in range(2):
        world.later(hours=25)
        await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.reason == "authorization_no_answer"
    item = world.open_item(case)
    await world.engine.resolve(TENANT, item.id, Resolution("ai_call:payer_auth_status"), by=USER)
    [call] = await service.for_case(TENANT, case.id)
    assert call.state == "answered"
    assert len(voice.placed) == 1  # type: ignore[union-attr]
