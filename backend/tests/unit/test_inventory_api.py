"""Inventory over HTTP, with the records in memory: the routes, the permission each needs,
`legacy_id` never returned, nothing deleted, and the role defaults. All names are
invented."""

from __future__ import annotations

import base64
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.inventory.api.dependencies import InventoryClient, get_inventory
from connect.modules.inventory.api.permissions import ADJUST, CHANGE, SEE, SETTINGS
from connect.modules.inventory.application.service import InventoryService
from connect.modules.inventory.tests.fakes import (
    KeptPhotos,
    KnownBranches,
    MemoryInventoryStore,
    RaisedItems,
)
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings
from connect.platform.security.catalog import (
    INVENTORY_ADJUST,
    INVENTORY_CHANGE,
    INVENTORY_SEE,
    INVENTORY_SETTINGS_CHANGE,
    ROLE_DEFAULTS,
    Level,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
BASE = f"/api/v1/tenants/{TENANT}/inventory"
DENIED = "your permissions in this organization do not allow this"
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)


class Rig:
    def __init__(self) -> None:
        self.app: FastAPI = create_app(
            Settings(env="local", auth_dev_bypass=True, anthropic_api_key="")
        )
        self.allowed = {"see": True, "change": True, "adjust": True, "settings": True}
        self.client = TestClient(self.app)
        self.service = InventoryService(
            MemoryInventoryStore(), KnownBranches(), queue=RaisedItems(), now=lambda: NOW
        )

        async def inventory() -> InventoryClient:
            return InventoryClient(tenant_id=TENANT, user_id=USER, inventory=self.service)

        def gate(name: str) -> Any:
            async def check() -> None:
                if not self.allowed[name]:
                    raise PermissionDeniedError(DENIED)

            return check

        self.app.dependency_overrides[get_inventory] = inventory
        for name, needed in (
            ("see", SEE),
            ("change", CHANGE),
            ("adjust", ADJUST),
            ("settings", SETTINGS),
        ):
            self.app.dependency_overrides[needed["dependencies"][0].dependency] = gate(name)

    def call(self, method: str, path: str, body: Any = None) -> Any:
        headers = {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(USER),
            "x-connect-dev-email": "person@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        }
        return self.client.request(method, BASE + path, json=body, headers=headers)


def test_stock_over_http() -> None:
    rig = Rig()
    item = rig.call("POST", "/items", {"code": "cpap", "name": "Fixture unit", "serialized": True})
    assert item.status_code == 200, item.text
    assert "legacy_id" not in item.json() and item.json()["code"] == "CPAP"
    main = rig.call("POST", "/locations", {"code": "main", "name": "Main", "kind": "warehouse"})
    van = rig.call("POST", "/locations", {"code": "van", "name": "Van", "kind": "vehicle"})
    received = rig.call(
        "POST",
        "/receive",
        {
            "item_id": item.json()["id"],
            "location_id": main.json()["id"],
            "quantity": 2,
            "serials": ["SN-1", "SN-2"],
        },
    )
    assert received.status_code == 200 and received.json()["total"] == 2
    moved = rig.call(
        "POST",
        "/transfer",
        {
            "item_id": item.json()["id"],
            "from_location_id": main.json()["id"],
            "to_location_id": van.json()["id"],
            "quantity": 1,
            "serials": ["SN-1"],
        },
    )
    assert moved.status_code == 200, moved.text
    serials = rig.call("GET", f"/serials?location_id={van.json()['id']}").json()
    assert [s["serial"] for s in serials["serials"]] == ["SN-1"]
    off = rig.call(
        "POST",
        "/write-off",
        {
            "item_id": item.json()["id"],
            "location_id": van.json()["id"],
            "quantity": 1,
            "reason": "Damaged",
            "serials": ["SN-1"],
        },
    )
    assert off.status_code == 200
    assert rig.call("GET", "/movements").json()["total"] == 4
    assert rig.call("DELETE", f"/items/{item.json()['id']}").status_code == 405
    assert rig.call("GET", f"/items/{uuid4()}").status_code == 404
    assert rig.call("PUT", "/settings", {"expiry_warning_days": 10}).json() == {
        "expiry_warning_days": 10
    }


def test_each_route_needs_its_permission() -> None:
    rig = Rig()
    rig.allowed["settings"] = False
    assert rig.call("POST", "/items", {"code": "x", "name": "X"}).status_code == 403
    rig.allowed["adjust"] = False
    body = {"item_id": str(uuid4()), "location_id": str(uuid4()), "change": 1, "reason": "x"}
    assert rig.call("POST", "/adjust", body).status_code == 403
    count = {
        "location_id": str(uuid4()),
        "reason": "x",
        "lines": [{"item_id": str(uuid4()), "counted": 1}],
    }
    assert rig.call("POST", "/counts", count).status_code == 403
    rig.allowed["change"] = False
    receive = {"item_id": str(uuid4()), "location_id": str(uuid4()), "quantity": 1}
    assert rig.call("POST", "/receive", receive).status_code == 403
    assert rig.call("GET", "/items").status_code == 200
    rig.allowed["see"] = False
    assert rig.call("GET", "/stock").status_code == 403


def test_role_defaults() -> None:
    member = ROLE_DEFAULTS["member"]
    assert member[INVENTORY_SEE] == Level.READ
    assert member[INVENTORY_CHANGE] == Level.WRITE
    assert member[INVENTORY_ADJUST] == Level.DENY
    assert member[INVENTORY_SETTINGS_CHANGE] == Level.DENY
    assert ROLE_DEFAULTS["admin"][INVENTORY_ADJUST] == Level.WRITE


def test_transfers_par_levels_and_history_over_http() -> None:
    rig = Rig()
    item = rig.call("POST", "/items", {"code": "mask", "name": "Fixture mask", "unit_cost": 425})
    assert item.status_code == 200 and item.json()["unit_cost"] == 425
    item_id = item.json()["id"]
    main = rig.call(
        "POST",
        "/locations",
        {
            "code": "main",
            "name": "Main",
            "kind": "warehouse",
            "place": {"city": "Testville", "contact_name": "Pat Example"},
        },
    ).json()
    van = rig.call("POST", "/locations", {"code": "van", "name": "Van", "kind": "vehicle"}).json()
    assert main["place"]["city"] == "Testville"
    rig.call("POST", "/receive", {"item_id": item_id, "location_id": main["id"], "quantity": 10})
    par = {"item_id": item_id, "location_id": van["id"], "minimum": 2, "maximum": 6}
    assert rig.call("PUT", "/par-levels", par).status_code == 200
    restock = rig.call("GET", f"/restock?location_id={van['id']}").json()["suggestions"]
    assert restock[0]["quantity"] == 6 and restock[0]["sources"][0]["spare"] == 10
    asked = rig.call(
        "POST",
        "/transfers",
        {
            "from_location_id": main["id"],
            "to_location_id": van["id"],
            "lines": [{"item_id": item_id, "quantity": 6}],
        },
    )
    assert asked.status_code == 200, asked.text
    transfer = asked.json()
    assert transfer["number"] == "TR-000001" and transfer["status"] == "requested"
    figures = rig.call("GET", f"/items/{item_id}/figures").json()
    assert figures["held_for_transfers"] == 6 and figures["available"] == 4
    assert rig.call("POST", f"/transfers/{transfer['id']}/ship", {}).json()["status"] == "shipped"
    line = transfer["lines"][0]["id"]
    short: dict[str, Any] = {"arrived": [{"line_id": line, "quantity": 5}]}
    assert rig.call("POST", f"/transfers/{transfer['id']}/receive", short).status_code == 400
    short["reason"] = "One torn"
    done = rig.call("POST", f"/transfers/{transfer['id']}/receive", short)
    assert done.status_code == 200 and done.json()["lines"][0]["received"] == 5
    history = rig.call("GET", f"/items/{item_id}/history").json()
    assert history["changes"][0]["fields"][0]["field"].startswith("par VAN")
    assert rig.call("GET", f"/locations/{main['id']}/history").json()["total"] == 1


def test_transfer_and_par_routes_need_their_permissions() -> None:
    rig = Rig()
    rig.allowed["settings"] = False
    par = {"item_id": str(uuid4()), "location_id": str(uuid4()), "minimum": 1, "maximum": 2}
    assert rig.call("PUT", "/par-levels", par).status_code == 403
    assert rig.call("DELETE", f"/par-levels/{uuid4()}").status_code == 403
    rig.allowed["change"] = False
    body = {
        "from_location_id": str(uuid4()),
        "to_location_id": str(uuid4()),
        "lines": [{"item_id": str(uuid4()), "quantity": 1}],
    }
    assert rig.call("POST", "/transfers", body).status_code == 403
    assert rig.call("POST", f"/transfers/{uuid4()}/ship", {}).status_code == 403
    assert rig.call("GET", "/transfers").status_code == 200
    rig.allowed["see"] = False
    assert rig.call("GET", "/restock").status_code == 403
    assert rig.call("GET", "/figures").status_code == 403


def test_photos_service_areas_many_items_and_the_dashboard_over_http() -> None:
    rig = Rig()
    rig.service = InventoryService(
        MemoryInventoryStore(), KnownBranches(), photos=KeptPhotos(), now=lambda: NOW
    )
    item = rig.call(
        "POST",
        "/items",
        {
            "code": "filter",
            "name": "Fixture filter",
            "purchase_unit": "case",
            "units_per_purchase": 10,
        },
    ).json()
    assert (item["purchase_unit"], item["units_per_purchase"]) == ("case", 10)
    picture = base64.b64encode(b"\x89PNG\r\n\x1a\nfixture").decode()
    photos = f"/items/{item['id']}/photos"
    added = rig.call("POST", photos, {"content_type": "image/png", "data": picture})
    assert added.status_code == 200, added.text
    photo = added.json()["document_id"]
    bad = rig.call("POST", photos, {"content_type": "image/png", "data": "@@@@"})
    assert bad.status_code == 400
    listed = rig.call("GET", photos).json()["photos"]
    assert [p["document_id"] for p in listed] == [photo] and listed[0]["main"]
    shown = rig.call("GET", f"{photos}/{photo}/file").json()
    assert shown == {"content_type": "image/png", "data": picture}
    assert rig.call("POST", f"{photos}/{photo}/remove").status_code == 200
    assert rig.call("GET", photos).json()["photos"] == []

    off = rig.call("POST", "/items/active", {"item_ids": [item["id"]], "active": False})
    assert off.status_code == 200 and off.json()[0]["active"] is False

    place = rig.call(
        "POST", "/locations", {"code": "north", "name": "North", "kind": "warehouse"}
    ).json()
    areas = rig.call(
        "POST",
        f"/locations/{place['id']}/service-areas",
        {"postal_codes": ["10001", "10002"], "daily_limit": 6},
    )
    assert areas.status_code == 200, areas.text
    assert [a["postal_code"] for a in areas.json()["areas"]] == ["10001", "10002"]
    found = rig.call("GET", "/service-areas/lookup?zip=10001-0001").json()
    assert found["postal_code"] == "10001"
    assert found["serving"][0]["code"] == "NORTH"
    assert found["serving"][0]["area"]["daily_limit"] == 6
    assert rig.call("GET", "/service-areas/lookup?zip=99999").json()["serving"] == []
    assert rig.call("GET", "/service-areas/lookup?zip=abcde").status_code == 400
    area = areas.json()["areas"][1]["id"]
    changed = rig.call("PUT", f"/service-areas/{area}", {"city": "Testville", "daily_limit": None})
    assert changed.json()["city"] == "Testville"
    assert rig.call("DELETE", f"/service-areas/{area}").status_code == 200
    assert len(rig.call("GET", f"/locations/{place['id']}/service-areas").json()["areas"]) == 1

    board = rig.call("GET", "/dashboard")
    assert board.status_code == 200, board.text
    assert board.json()["purchasing"] is None and board.json()["days"] == 30

    rig.allowed["settings"] = False
    more = {"postal_codes": ["10003"]}
    assert rig.call("POST", f"/locations/{place['id']}/service-areas", more).status_code == 403
    again = {"item_ids": [item["id"]], "active": True}
    assert rig.call("POST", "/items/active", again).status_code == 403
    assert rig.call("GET", "/service-areas/lookup?zip=10001").status_code == 200
    rig.allowed["see"] = False
    assert rig.call("GET", "/dashboard").status_code == 403
