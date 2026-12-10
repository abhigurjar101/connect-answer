"""The old Product, Serial Numbers, Transfer and Dashboard screens' last fields, with the
records in memory. All names are invented.

- A product's details: group, category, reference id, retail price, billing unit and
  quantity, reorder quantity, associated products, maintenance, description and video
  link; kept whole, checked, and each change in the item's history.
- A serial unit's asset number.
- A transfer's type, the resource it is assigned to and its route day.
- The items that moved most between two days.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.inventory.application.service import InventoryService, TransferLineDraft
from connect.modules.inventory.domain.stock import Actor, ItemDetails
from connect.modules.inventory.infrastructure.repository import details_data, details_of
from connect.modules.inventory.tests.fakes import KnownBranches, MemoryInventoryStore
from connect.platform.common.errors import NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 5, 15, 0, tzinfo=UTC)
PERSON = Actor(user_id=USER)


def _service() -> InventoryService:
    return InventoryService(MemoryInventoryStore(), KnownBranches(), now=lambda: NOW)


async def test_a_products_details_are_kept_checked_and_in_its_history() -> None:
    service = _service()
    humidifier = await service.add_item(TENANT, code="hum", name="Humidifier")
    machine = await service.add_item(
        TENANT,
        code="cpap",
        name="CPAP machine",
        serialized=True,
        details=ItemDetails(
            product_group="SLEEP",
            product_category="CPAP",
            retail_price=89900,
            billing_unit="MO",
            billing_quantity=1,
            reorder_quantity=5,
            associated_item_ids=(humidifier.id,),
            maintenance_required=True,
            maintenance_frequency="annual",
            description="  Fixed pressure  ",
            video_url="https://video.example.test/cpap",
        ),
    )
    assert machine.details.product_group == "SLEEP"
    assert machine.details.description == "Fixed pressure"
    assert machine.details.associated_item_ids == (humidifier.id,)

    changed = await service.change_item(
        TENANT,
        machine.id,
        name=machine.name,
        billing_code="",
        manufacturer="",
        unit="each",
        reorder_point=0,
        active=True,
        details=ItemDetails(product_group="SLEEP", reorder_quantity=8),
    )
    assert changed.details.reorder_quantity == 8 and changed.details.retail_price is None
    kept = await service.change_item(
        TENANT,
        machine.id,
        name=machine.name,
        billing_code="",
        manufacturer="",
        unit="each",
        reorder_point=0,
        active=True,
    )
    assert kept.details.reorder_quantity == 8
    history, _ = await service.changes(TENANT, "item", machine.id)
    fields = {name for change in history for name in change.fields}
    assert {"reorder_quantity", "retail_price", "maintenance_required"} <= fields


@pytest.mark.parametrize(
    "details",
    [
        ItemDetails(retail_price=-1),
        ItemDetails(billing_quantity=0),
        ItemDetails(maintenance_required=True, maintenance_frequency="weekly"),
        ItemDetails(video_url="javascript:alert(1)"),
        ItemDetails(associated_item_ids=(uuid4(),)),
    ],
)
async def test_details_that_do_not_hold_are_refused(details: ItemDetails) -> None:
    with pytest.raises(ValidationError):
        await _service().add_item(TENANT, code="x1", name="Thing", details=details)


def test_details_round_trip_as_kept_and_bad_parts_fall_back() -> None:
    details = ItemDetails(product_group="G", retail_price=100, associated_item_ids=(USER,))
    assert details_of(details_data(details)) == details
    odd = details_of(
        {"retail_price": "lots", "billing_quantity": True, "associated_item_ids": ["x"]}
    )
    assert odd.retail_price is None and odd.billing_quantity == 1 and odd.associated_item_ids == ()


async def test_asset_numbers_are_set_by_serial() -> None:
    service = _service()
    main = await service.add_location(
        TENANT, code="main", name="Main", kind="warehouse", branch_id=None
    )
    unit = await service.add_item(TENANT, code="conc", name="Concentrator", serialized=True)
    plain = await service.add_item(TENANT, code="tube", name="Tubing")
    await service.receive(
        TENANT, PERSON, item_id=unit.id, location_id=main.id, quantity=2, serials=["S1", "S2"]
    )
    saved = await service.set_asset_numbers(TENANT, unit.id, {"S1": " A-100 ", "S2": ""})
    assert [s.asset_number for s in saved] == ["A-100", ""]
    found, _ = await service.serials(TENANT, item_id=unit.id)
    assert {s.serial: s.asset_number for s in found}["S1"] == "A-100"
    with pytest.raises(NotFoundError):
        await service.set_asset_numbers(TENANT, unit.id, {"S9": "A-9"})
    with pytest.raises(ValidationError):
        await service.set_asset_numbers(TENANT, plain.id, {"S1": "A"})


async def test_a_transfer_keeps_its_type_resource_and_day() -> None:
    service = _service()
    main = await service.add_location(
        TENANT, code="main", name="Main", kind="warehouse", branch_id=None
    )
    van = await service.add_location(TENANT, code="van", name="Van", kind="vehicle", branch_id=None)
    item = await service.add_item(TENANT, code="mask", name="Mask")
    await service.receive(TENANT, PERSON, item_id=item.id, location_id=main.id, quantity=4)
    driver = uuid4()
    transfer = await service.request_transfer(
        TENANT,
        PERSON,
        from_location_id=main.id,
        to_location_id=van.id,
        lines=[TransferLineDraft(item_id=item.id, quantity=2)],
        kind="LOAD",
        assigned_to=driver,
        route_on=date(2026, 12, 6),
    )
    again = await service.transfer_record(TENANT, transfer.id)
    assert (again.kind, again.assigned_to, again.route_on) == ("LOAD", driver, date(2026, 12, 6))


async def test_top_items_between_two_days() -> None:
    service = _service()
    main = await service.add_location(
        TENANT, code="main", name="Main", kind="warehouse", branch_id=None
    )
    item = await service.add_item(TENANT, code="mask", name="Mask")
    await service.receive(TENANT, PERSON, item_id=item.id, location_id=main.id, quantity=4)
    today = NOW.date()
    found = await service.top_items(TENANT, ("receive",), today, today)
    assert [(row.code, row.units) for row in found] == [("MASK", 4)]
    assert await service.top_items(TENANT, ("receive",), date(2026, 1, 1), date(2026, 1, 2)) == []
    with pytest.raises(ValidationError):
        await service.top_items(TENANT, ("receive",), today, date(2026, 1, 1))
