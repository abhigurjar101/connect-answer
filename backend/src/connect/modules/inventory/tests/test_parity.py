"""Product photos, many items switched at once, the ZIP codes a location serves, the
purchase unit of an item, and the dashboard, with the records in memory. All names are
invented.

Parity list (from the existing product's inventory screens, as tests):

- Photos of each product, uploaded and viewed; a removed photo is switched off, not
  deleted, and the change is in the item's history.
- Bulk activate and deactivate of products, each kept in the item's history.
- The ZIP codes (and city) each warehouse serves, with a daily limit, and which
  warehouse serves an address.
- A purchase unit compared with the stock unit (a case of 10 each).
- A dashboard: vendors, open orders, transfers, low stock, serials by status, stock by
  location, the items that moved most and the latest activity.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.inventory.application.service import InventoryService
from connect.modules.inventory.domain.areas import ServiceArea, clean_zip, ranked
from connect.modules.inventory.domain.stock import Actor
from connect.modules.inventory.tests.fakes import (
    KeptPhotos,
    KnownBranches,
    MemoryInventoryStore,
    OnOrder,
    RaisedItems,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)
PERSON = Actor(user_id=USER)
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


class Rig:
    def __init__(self, *, photos: bool = True) -> None:
        self.store = MemoryInventoryStore()
        self.photos = KeptPhotos()
        self.ordered = OnOrder()
        self.service = InventoryService(
            self.store,
            KnownBranches(),
            queue=RaisedItems(),
            purchasing=self.ordered,
            photos=self.photos if photos else None,
            now=lambda: NOW,
        )


def _area(location: UUID, city: str = "") -> ServiceArea:
    return ServiceArea(
        id=uuid4(),
        tenant_id=TENANT,
        location_id=location,
        postal_code="10001",
        city=city,
        created_at=NOW,
        updated_at=NOW,
    )


def test_a_zip_is_five_digits_and_the_best_area_comes_first() -> None:
    assert clean_zip(" 10001-2345 ") == "10001"
    with pytest.raises(ValidationError):
        clean_zip("1000")
    north, south, east = uuid4(), uuid4(), uuid4()
    codes = {north: "NORTH", south: "SOUTH", east: "EAST"}
    areas = [_area(north), _area(south, "Fixture Falls"), _area(east, "Elsewhere")]
    assert [a.location_id for a in ranked(areas, "fixture falls", codes)] == [south, north]
    assert [a.location_id for a in ranked(areas, "", codes)] == [north, east, south]


async def test_photos_are_kept_shown_and_switched_off() -> None:
    rig = Rig()
    item = await rig.service.add_item(TENANT, code="mask", name="Fixture mask")
    first = await rig.service.add_photo(TENANT, USER, item.id, data=PNG, content_type="image/png")
    second = await rig.service.add_photo(
        TENANT, USER, item.id, data=PNG, content_type="image/jpeg", title="Side"
    )
    assert first.title == "Photo of MASK"
    with pytest.raises(ValidationError):
        await rig.service.add_photo(TENANT, USER, item.id, data=PNG, content_type="image/gif")
    with pytest.raises(ValidationError):
        await rig.service.add_photo(TENANT, USER, item.id, data=b"", content_type="image/png")
    shown = await rig.service.photos(TENANT, item.id)
    assert [p.document_id for p in shown] == [first.document_id, second.document_id]
    assert shown[0].main and not shown[1].main

    await rig.service.set_main_photo(TENANT, USER, item.id, second.document_id)
    assert (await rig.service.photos(TENANT, item.id))[0].document_id == second.document_id
    await rig.service.remove_photo(TENANT, USER, item.id, second.document_id)
    assert rig.photos.kept[second.document_id][3] is False
    assert (await rig.service.item(TENANT, item.id)).photo_document_id is None
    with pytest.raises(NotFoundError):
        await rig.service.photo_file(TENANT, item.id, second.document_id)
    other = await rig.service.add_item(TENANT, code="tube", name="Fixture tube")
    with pytest.raises(NotFoundError):
        await rig.service.photo_file(TENANT, other.id, first.document_id)
    history, _ = await rig.service.changes(TENANT, "item", item.id)
    assert any("removed Side" in c.fields.get("photo", ("", ""))[1] for c in history)


async def test_photos_need_their_store() -> None:
    rig = Rig(photos=False)
    item = await rig.service.add_item(TENANT, code="mask", name="Fixture mask")
    with pytest.raises(ConflictError):
        await rig.service.photos(TENANT, item.id)


async def test_many_items_switched_off_at_once() -> None:
    rig = Rig()
    one = await rig.service.add_item(TENANT, code="one", name="Fixture one")
    two = await rig.service.add_item(TENANT, code="two", name="Fixture two")
    changed = await rig.service.set_items_active(TENANT, [one.id, two.id, one.id], False, PERSON)
    assert [i.active for i in changed] == [False, False]
    with pytest.raises(NotFoundError):
        await rig.service.set_items_active(TENANT, [one.id, uuid4()], True, PERSON)
    assert not (await rig.service.item(TENANT, one.id)).active
    history, _ = await rig.service.changes(TENANT, "item", two.id)
    assert history[0].fields["active"] == ("True", "False")


async def test_a_purchase_unit_holds_more_than_one() -> None:
    rig = Rig()
    with pytest.raises(ValidationError):
        await rig.service.add_item(TENANT, code="f", name="Filter", units_per_purchase=10)
    item = await rig.service.add_item(
        TENANT, code="f", name="Filter", purchase_unit="case", units_per_purchase=10
    )
    assert item.buying_unit == "case"
    changed = await rig.service.change_item(
        TENANT,
        item.id,
        name="Filter",
        billing_code="",
        manufacturer="",
        unit="each",
        reorder_point=0,
        active=True,
        buying=("box", 4),
        by=PERSON,
    )
    assert (changed.purchase_unit, changed.units_per_purchase) == ("box", 4)
    history, _ = await rig.service.changes(TENANT, "item", item.id)
    assert history[0].fields["units_per_purchase"] == ("10", "4")


async def test_service_areas_and_the_lookup() -> None:
    rig = Rig()
    north = await rig.service.add_location(
        TENANT, code="north", name="North", kind="warehouse", branch_id=None
    )
    south = await rig.service.add_location(
        TENANT, code="south", name="South", kind="warehouse", branch_id=None
    )
    await rig.service.add_service_areas(
        TENANT, USER, north.id, postal_codes=["10001", "10002"], daily_limit=5
    )
    await rig.service.add_service_areas(
        TENANT, USER, south.id, postal_codes=["10001"], city="Fixture Falls"
    )
    with pytest.raises(ValidationError):
        await rig.service.add_service_areas(TENANT, USER, north.id, postal_codes=[" "])
    with pytest.raises(ValidationError):
        await rig.service.add_service_areas(
            TENANT, USER, north.id, postal_codes=["10003"], daily_limit=0
        )
    found = await rig.service.serving(TENANT, "10001", "Fixture Falls")
    assert [loc.code for _a, loc in found] == ["SOUTH", "NORTH"]
    await rig.service.change_location(TENANT, south.id, name="South", branch_id=None, active=False)
    found = await rig.service.serving(TENANT, "10001", "Fixture Falls")
    assert [(loc.code, area.daily_limit) for area, loc in found] == [("NORTH", 5)]


async def test_the_dashboard_counts() -> None:
    rig = Rig()
    rig.ordered.ordered = {uuid4(): 3}
    main = await rig.service.add_location(
        TENANT, code="main", name="Main", kind="warehouse", branch_id=None
    )
    low = await rig.service.add_item(TENANT, code="low", name="Low item", reorder_point=4)
    unit = await rig.service.add_item(TENANT, code="unit", name="Unit", serialized=True)
    await rig.service.receive(TENANT, PERSON, item_id=low.id, location_id=main.id, quantity=2)
    await rig.service.receive(
        TENANT, PERSON, item_id=unit.id, location_id=main.id, quantity=1, serials=["SN-9"]
    )
    board = await rig.service.dashboard(TENANT)
    assert board.purchasing is not None and board.purchasing.open_orders == 1
    assert board.low_stock == 1 and board.below_par == 0
    assert board.serials == {"in_stock": 1}
    assert board.by_location[0].on_hand == 3
    assert [row.code for row in board.top_items] == ["LOW", "UNIT"]
    assert len(board.recent) == 2
