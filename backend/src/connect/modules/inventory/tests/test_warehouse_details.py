"""The old Warehouse page's details (servicing warehouse, reorder alert, permit, billing
address) and the Warehouse Allocation tab's state, days and dates on a service area. All
names are invented."""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID

import pytest

from connect.modules.inventory.application.service import InventoryService
from connect.modules.inventory.domain.location_details import (
    BillingAddress,
    LocationDetails,
    Permit,
    location_details_of,
    stored_location_details,
)
from connect.modules.inventory.tests.fakes import (
    KnownBranches,
    MemoryInventoryStore,
    RaisedItems,
)
from connect.platform.common.errors import ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)


def _service() -> InventoryService:
    return InventoryService(
        MemoryInventoryStore(), KnownBranches(), queue=RaisedItems(), now=lambda: NOW
    )


async def test_a_warehouse_keeps_its_details_and_a_change_without_them_keeps_them() -> None:
    service = _service()
    home = await service.add_location(
        TENANT, code="home", name="Home", kind="warehouse", branch_id=None
    )
    details = LocationDetails(
        servicing_location_id=home.id,
        auto_purchase=True,
        reorder_alert=5,
        description="  Back room  ",
        contact_last_name="Rivera",
        mobile="(555) 010-0188",
        permit=Permit(number="OX-1", issued_on=date(2026, 1, 1), expires_on=date(2027, 1, 1)),
        billing=BillingAddress(company="Example Supply", region="va", postal_code="22030"),
    )
    van = await service.add_location(
        TENANT, code="van1", name="Van one", kind="vehicle", branch_id=None, details=details
    )
    assert van.details.mobile == "5550100188" and van.details.billing.region == "VA"
    assert van.details.description == "Back room"
    kept = await service.change_location(
        TENANT, van.id, name="Van one", branch_id=None, active=True
    )
    assert kept.details == van.details
    assert location_details_of(stored_location_details(van.details)) == van.details
    with pytest.raises(ValidationError):
        await service.change_location(
            TENANT,
            home.id,
            name="Home",
            branch_id=None,
            active=True,
            details=LocationDetails(servicing_location_id=home.id),
        )
    with pytest.raises(ValidationError):
        await service.add_location(
            TENANT,
            code="bad",
            name="Bad",
            kind="warehouse",
            branch_id=None,
            details=LocationDetails(servicing_location_id=UUID(int=5)),
        )
    with pytest.raises(ValidationError):
        await service.add_location(
            TENANT,
            code="bad2",
            name="Bad",
            kind="warehouse",
            branch_id=None,
            details=LocationDetails(
                permit=Permit(issued_on=date(2027, 1, 1), expires_on=date(2026, 1, 1))
            ),
        )


async def test_an_area_served_on_some_days_between_dates() -> None:
    service = _service()
    north = await service.add_location(
        TENANT, code="north", name="North", kind="warehouse", branch_id=None
    )
    (area,) = await service.add_service_areas(
        TENANT,
        USER,
        north.id,
        postal_codes=["10001"],
        region="ny",
        weekdays=[3, 1, 1],
        starts_on=date(2026, 12, 1),
        ends_on=date(2027, 6, 30),
    )
    assert (area.region, area.weekdays) == ("NY", (1, 3))
    tuesday, wednesday = date(2026, 12, 8), date(2026, 12, 9)
    assert [loc.code for _a, loc in await service.serving(TENANT, "10001", day=tuesday)] == [
        "NORTH"
    ]
    assert await service.serving(TENANT, "10001", day=wednesday) == []
    assert await service.serving(TENANT, "10001", day=date(2027, 7, 6)) == []
    assert len(await service.serving(TENANT, "10001")) == 1
    # A change that leaves the days and dates out keeps them.
    changed = await service.change_service_area(TENANT, USER, area.id, city="", daily_limit=4)
    assert (changed.weekdays, changed.starts_on, changed.daily_limit) == (
        (1, 3),
        date(2026, 12, 1),
        4,
    )
    cleared = await service.change_service_area(
        TENANT, USER, area.id, city="", daily_limit=None, weekdays=[], window=(None, None)
    )
    assert (cleared.weekdays, cleared.starts_on, cleared.ends_on) == ((), None, None)
    for wrong in (
        {"weekdays": [7]},
        {"region": "New York"},
        {"window": (date(2027, 1, 2), date(2027, 1, 1))},
    ):
        with pytest.raises(ValidationError):
            await service.change_service_area(
                TENANT,
                USER,
                area.id,
                city="",
                daily_limit=None,
                **wrong,  # type: ignore[arg-type]
            )
