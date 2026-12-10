"""Rental months by product (owner decision P30, 1 December 2026): how many months billing
charges a rental, and so when the monthly card charge on file stops (it stops when the
rental is capped). Codes are real HCPCS codes; every name and amount is invented."""

from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

from connect.modules.billing.application.claims import ClaimService
from connect.modules.billing.domain.orders import OrderLine
from connect.modules.billing.domain.pricing import FeeLine
from connect.modules.billing.tests.fakes import NOW, TENANT, USER
from connect.modules.billing.tests.test_claims import Rig
from connect.modules.reference.application.hcpcs import HcpcsReference
from connect.modules.reference.domain.hcpcs import HcpcsCode
from connect.modules.reference.tests.fakes import MemoryHcpcsStore


async def _rig(*lines: FeeLine, codes: tuple[HcpcsCode, ...] = ()) -> Rig:
    rig = Rig()
    store = MemoryHcpcsStore()
    if codes:
        await store.replace(TENANT, codes, effective=date(2026, 10, 1), source="test.zip")
    rig.claims = ClaimService(
        rig.store,
        rig.pricing,
        coverage=rig.coverage,
        medical=rig.medical,
        authorizations=rig.auths,
        identities=rig.identities,
        work=rig.work,
        scrub_rules=rig.rules,
        now=lambda: rig.clock,
        hcpcs=HcpcsReference(store),
    )
    schedule = await rig.pricing.add_schedule(TENANT, USER, name="Default")
    await rig.pricing.add_version(TENANT, USER, schedule.id, list(lines))
    rig.policy()
    return rig


async def _cap(rig: Rig, code: str) -> int:
    order = rig.order(OrderLine(uuid4(), code, price_type="RENT"), delivered=date(2026, 11, 1))
    await rig.claims.charge_order(TENANT, order.id, by=USER)
    rental = next(r for r in rig.store.rentals_by_id.values() if r.code == code)
    return rental.cap_months


def _rent(code: str, month_to: int | None = None) -> FeeLine:
    return FeeLine(uuid4(), code, 5000, price_type="RENT", rental_month_to=month_to)


async def test_oxygen_is_rented_36_months_and_a_capped_rental_13() -> None:
    rig = await _rig(_rent("E1390"), _rent("E0601"))
    # No HCPCS file loaded: the fallback table.
    assert await _cap(rig, "E1390") == 36
    assert await _cap(rig, "E0601") == 13


async def test_the_hcpcs_files_pricing_indicator_decides() -> None:
    rig = await _rig(
        _rent("E0465"),
        _rent("E9001"),
        codes=(
            HcpcsCode("E0465", "Home vent invasive interface", pricing_indicator="31"),
            HcpcsCode("E9001", "Sample oxygen device", pricing_indicator="33"),
        ),
    )
    assert await _cap(rig, "E0465") == 0, "frequent and substantial servicing: no cap"
    assert await _cap(rig, "E9001") == 36


async def test_the_fee_schedules_last_rental_month_wins() -> None:
    rig = await _rig(_rent("E1390", month_to=24))
    assert await _cap(rig, "E1390") == 24


async def test_an_oxygen_rental_stops_after_36_months() -> None:
    rig = await _rig(_rent("E1390"))
    order = rig.order(OrderLine(uuid4(), "E1390", price_type="RENT"), delivered=date(2023, 1, 1))
    rig.clock = NOW + timedelta(days=60)
    await rig.claims.charge_order(TENANT, order.id, by=USER)
    rental = next(iter(rig.store.rentals_by_id.values()))
    # Delivered nearly four years ago: 36 months charged, then capped (the card stops).
    assert (rental.months_charged, rental.status) == (36, "capped")
