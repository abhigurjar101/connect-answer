"""Scheduling over HTTP, with the records in memory: the routes, the permission each needs,
`legacy_id` never returned, nothing deleted, and the role defaults that take nothing from
today's Intake users. All names are invented."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.integrations.routing.fake import FakeGeocoder, FakeRouting
from connect.modules.scheduling.api.dependencies import SchedulingClient, get_scheduling
from connect.modules.scheduling.api.permissions import CHANGE, FIELD, ROUTES, SEE, SETTINGS
from connect.modules.scheduling.application.ports import TransferFacts, TransferPlace
from connect.modules.scheduling.application.routes import RouteService
from connect.modules.scheduling.application.service import SchedulingService
from connect.modules.scheduling.tests.fakes import (
    FixedBranches,
    FixedDepots,
    FixedDetails,
    KeptDeliveries,
    KeptPhotos,
    MemoryPushDevices,
    MemoryRouteStore,
    MemorySchedulingStore,
    MemoryTransfers,
    RaisedItems,
    SentNotices,
)
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings
from connect.platform.security.catalog import (
    ROLE_DEFAULTS,
    SCHEDULING_CHANGE,
    SCHEDULING_FIELD_WORK,
    SCHEDULING_ROUTES_CHANGE,
    SCHEDULING_SEE,
    SCHEDULING_SETTINGS_CHANGE,
    Level,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
BRANCH = UUID("44444444-4444-4444-8444-444444444444")
BASE = f"/api/v1/tenants/{TENANT}/scheduling"
DENIED = "your permissions in this organization do not allow this"
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)


def _headers() -> dict[str, str]:
    return {
        "x-connect-dev-kind": "client",
        "x-connect-dev-user-id": str(USER),
        "x-connect-dev-email": "person@example.test",
        "x-connect-dev-tenant-ids": str(TENANT),
    }


class Rig:
    def __init__(self) -> None:
        self.app: FastAPI = create_app(
            Settings(env="local", auth_dev_bypass=True, anthropic_api_key="")
        )
        self.store = MemorySchedulingStore()
        self.allowed = {
            "see": True,
            "change": True,
            "settings": True,
            "routes": True,
            "field": True,
        }
        self.client = TestClient(self.app)
        self.service = SchedulingService(
            self.store,
            FixedBranches({BRANCH: "America/Chicago"}),
            notices=SentNotices(),
            queue=RaisedItems(),
            now=lambda: NOW,
        )
        self.deliveries = KeptDeliveries()
        self.transfers = MemoryTransfers()
        self.devices = MemoryPushDevices()
        self.routes = RouteService(
            MemoryRouteStore(),
            self.service,
            depots=FixedDepots(),
            details=FixedDetails(),
            deliveries=self.deliveries,
            proofs=KeptPhotos(),
            geocoder=FakeGeocoder(),
            routing=FakeRouting(),
            transfers=self.transfers,
            devices=self.devices,
            now=lambda: NOW,
        )

        async def scheduling() -> SchedulingClient:
            return SchedulingClient(
                tenant_id=TENANT, user_id=USER, scheduling=self.service, routes=self.routes
            )

        def gate(name: str) -> Any:
            async def check() -> None:
                if not self.allowed[name]:
                    raise PermissionDeniedError(DENIED)

            return check

        self.app.dependency_overrides[get_scheduling] = scheduling
        for name, needed in (
            ("see", SEE),
            ("change", CHANGE),
            ("settings", SETTINGS),
            ("routes", ROUTES),
            ("field", FIELD),
        ):
            self.app.dependency_overrides[needed["dependencies"][0].dependency] = gate(name)

    def call(self, method: str, path: str, body: Any = None) -> Any:
        return self.client.request(method, BASE + path, json=body, headers=_headers())


def _set_up(rig: Rig) -> tuple[str, str]:
    resource = rig.call(
        "POST", "/resources", {"name": "Van one", "kind": "vehicle", "branch_id": str(BRANCH)}
    )
    assert resource.status_code == 200, resource.text
    week = [{"weekday": d, "starts": "09:00", "ends": "17:00"} for d in range(5)]
    hours = rig.call("PUT", f"/branches/{BRANCH}/hours", {"intervals": week})
    assert hours.status_code == 200 and len(hours.json()["intervals"]) == 5
    kind = rig.call(
        "POST",
        "/types",
        {
            "code": "del",
            "name": "Delivery",
            "minutes": 60,
            "buffer_minutes": 15,
            "resource_kinds": ["vehicle"],
            "mode": "delivery",
        },
    )
    assert kind.status_code == 200 and kind.json()["code"] == "DEL"
    return resource.json()["id"], kind.json()["id"]


def test_book_move_reschedule_and_list_over_http() -> None:
    rig = Rig()
    resource_id, type_id = _set_up(rig)
    slots = rig.call(
        "GET", f"/slots?type_id={type_id}&first_day=2026-11-30&last_day=2026-11-30"
    ).json()
    assert slots["total"] == 6
    first = slots["slots"][0]
    body = {
        "record_type": "order",
        "record_id": str(uuid4()),
        "type_id": type_id,
        "starts_at": "2026-11-30T09:00:00",
        "resource_id": resource_id,
        "address": "1 Fixture Lane",
    }
    booked = rig.call("POST", "/appointments", body)
    assert booked.status_code == 200, booked.text
    appointment = booked.json()
    assert appointment["starts_at"].startswith(first["starts_at"][:16])
    assert appointment["local_starts"] == "2026-11-30T09:00" and "legacy_id" not in appointment
    assert rig.call("POST", "/appointments", body).status_code == 409
    path = f"/appointments/{appointment['id']}"
    assert rig.call("POST", f"{path}/status", {"to": "cancelled"}).status_code == 400
    assert rig.call("POST", f"{path}/status", {"to": "confirmed"}).json()["status"] == "confirmed"
    moved = rig.call(
        "POST", f"{path}/reschedule", {"starts_at": "2026-12-01T10:00:00", "reason": "Asked"}
    )
    assert moved.status_code == 200 and moved.json()["rescheduled_from"] == appointment["id"]
    history = rig.call("GET", f"{path}/history").json()["moves"]
    assert [m["to_status"] for m in history] == ["booked", "confirmed", "rescheduled"]
    listed = rig.call("GET", "/appointments?status=booked").json()
    assert listed["total"] == 1
    assert rig.call("DELETE", path).status_code == 405
    assert rig.call("GET", f"/appointments/{uuid4()}").status_code == 404
    block = rig.call(
        "POST",
        "/blocks",
        {
            "kind": "time_off",
            "starts_at": "2026-12-01T00:00:00Z",
            "ends_at": "2026-12-02T00:00:00Z",
            "resource_id": resource_id,
        },
    ).json()
    assert block["booked"] == [moved.json()["id"]]
    assert rig.call("POST", f"/blocks/{block['block']['id']}/remove").json()["active"] is False
    settings = rig.call(
        "PUT",
        "/settings",
        {"reminder_hours": 12, "confirm_alert_hours": 24, "send_confirmations": False},
    )
    assert settings.json()["reminder_hours"] == 12
    assert rig.call("GET", "/settings").json()["send_confirmations"] is False


def test_each_route_needs_its_permission() -> None:
    rig = Rig()
    resource_id, type_id = _set_up(rig)
    rig.allowed["settings"] = False
    assert rig.call("POST", "/resources", {"name": "X", "kind": "room"}).status_code == 403
    assert (
        rig.call(
            "PUT",
            "/settings",
            {"reminder_hours": 1, "confirm_alert_hours": 1, "send_confirmations": True},
        ).status_code
        == 403
    )
    rig.allowed["change"] = False
    body = {
        "record_type": "order",
        "record_id": str(uuid4()),
        "type_id": type_id,
        "starts_at": "2026-11-30T09:00:00",
        "resource_id": resource_id,
    }
    assert rig.call("POST", "/appointments", body).status_code == 403
    assert rig.call("GET", "/resources").json()["total"] == 1
    rig.allowed["see"] = False
    assert rig.call("GET", "/appointments").status_code == 403
    assert rig.call("GET", "/types").status_code == 403


def test_role_defaults() -> None:
    member = ROLE_DEFAULTS["member"]
    assert member[SCHEDULING_SEE] == Level.READ
    assert member[SCHEDULING_CHANGE] == Level.WRITE
    assert member[SCHEDULING_SETTINGS_CHANGE] == Level.DENY
    assert member[SCHEDULING_ROUTES_CHANGE] == Level.WRITE
    assert member[SCHEDULING_FIELD_WORK] == Level.WRITE
    for role in ("owner", "admin"):
        assert ROLE_DEFAULTS[role][SCHEDULING_SETTINGS_CHANGE] == Level.WRITE


def _technician(rig: Rig) -> tuple[str, str]:
    tech = rig.call(
        "POST",
        "/resources",
        {"name": "Tech Able", "kind": "person", "branch_id": str(BRANCH), "user_id": str(USER)},
    )
    assert tech.status_code == 200, tech.text
    week = [{"weekday": d, "starts": "09:00", "ends": "17:00"} for d in range(5)]
    assert rig.call("PUT", f"/branches/{BRANCH}/hours", {"intervals": week}).status_code == 200
    kind = rig.call(
        "POST",
        "/types",
        {
            "code": "drop",
            "name": "Drop-off",
            "minutes": 30,
            "resource_kinds": ["person"],
            "mode": "delivery",
        },
    )
    assert kind.status_code == 200, kind.text
    return tech.json()["id"], kind.json()["id"]


def _book(rig: Rig, type_id: str, at: str, address: str, resource_id: str | None) -> str:
    body: dict[str, Any] = {
        "record_type": "order",
        "record_id": str(uuid4()),
        "order_id": str(uuid4()),
        "type_id": type_id,
        "starts_at": at,
        "branch_id": str(BRANCH),
        "address": address,
    }
    if resource_id:
        body["resource_id"] = resource_id
    booked = rig.call("POST", "/appointments", body)
    assert booked.status_code == 200, booked.text
    return booked.json()["id"]


def test_a_transfer_rides_a_route_and_a_phone_takes_notices_over_http() -> None:
    rig = Rig()
    tech, _kind = _technician(rig)
    place = TransferPlace(UUID(int=501), "Main warehouse", "1 Store Road, Testville", BRANCH)
    shelf = TransferPlace(UUID(int=502), "North shelf", "2 Shelf Lane, Testville", None)
    transfer = rig.transfers.add(
        TransferFacts(
            id=UUID(int=601),
            number="TR-000001",
            status="requested",
            source=place,
            destination=shelf,
            units=2,
            lines=1,
            requested_at=NOW,
        )
    )
    queue = rig.call("GET", "/routes/queue?day=2026-11-30").json()
    assert [t["number"] for t in queue["transfers"]] == ["TR-000001"]
    route_id = rig.call("POST", "/routes", {"day": "2026-11-30", "resource_id": tech}).json()["id"]
    added = rig.call("POST", f"/routes/{route_id}/transfers", {"transfer_ids": [str(transfer.id)]})
    assert added.status_code == 200, added.text
    stops = added.json()["stops"]
    assert [(s["kind"], s["appointment"]) for s in stops] == [("pickup", None), ("drop", None)]
    assert stops[0]["title"] == "Pick up transfer TR-000001 at Main warehouse"
    assert stops[1]["address"] == "2 Shelf Lane, Testville"
    picked = rig.call("POST", f"/my/stops/{stops[0]['id']}/delivered", {})
    assert picked.status_code == 200 and picked.json()["transfer"]["status"] == "shipped"

    token = "ExponentPushToken[made-up-phone-1]"
    kept = rig.call("PUT", "/my/push-device", {"token": token, "platform": "android"})
    assert kept.status_code == 200 and kept.json()["registered"] is True
    bad = rig.call("PUT", "/my/push-device", {"token": "not-a-real-token", "platform": "ios"})
    assert bad.status_code == 400
    gone = rig.call("POST", "/my/push-device/remove", {"token": token})
    assert gone.status_code == 200 and rig.devices.kept == {}
    rig.allowed["field"] = False
    assert (
        rig.call("PUT", "/my/push-device", {"token": token, "platform": "ios"}).status_code == 403
    )


def test_a_route_is_planned_and_worked_over_http() -> None:
    rig = Rig()
    tech, kind = _technician(rig)
    first = _book(rig, kind, "2026-11-30T09:00:00", "1 Route Road", None)
    second = _book(rig, kind, "2026-11-30T10:00:00", "2 Route Road", tech)
    queue = rig.call("GET", "/routes/queue?day=2026-11-30").json()["appointments"]
    assert [a["id"] for a in queue] == [first, second]
    suggestions = rig.call("GET", f"/appointments/{first}/suggestions").json()["suggestions"]
    assert [s["resource_id"] for s in suggestions] == [tech] and suggestions[0]["reasons"]

    planned = rig.call("POST", "/routes", {"day": "2026-11-30", "resource_id": tech})
    assert planned.status_code == 200, planned.text
    route_id = planned.json()["id"]
    assert (
        rig.call("POST", "/routes", {"day": "2026-11-30", "resource_id": tech}).status_code == 409
    )
    added = rig.call("POST", f"/routes/{route_id}/stops", {"appointment_ids": [first, second]})
    assert added.status_code == 200, added.text
    stops = added.json()["stops"]
    assert [s["appointment"]["id"] for s in stops] == [first, second]
    moved = rig.call("POST", f"/stops/{stops[1]['id']}/move", {"direction": "up"}).json()
    assert [s["appointment"]["id"] for s in moved["stops"]] == [second, first]
    proposal = rig.call("GET", f"/routes/{route_id}/proposal").json()
    assert sorted(proposal["stop_ids"]) == sorted(s["id"] for s in stops)
    taken = rig.call(
        "POST", f"/routes/{route_id}/proposal/take", {"stop_ids": proposal["stop_ids"]}
    ).json()
    assert taken["drive_minutes"] is not None
    today = rig.call("GET", "/routes/today?day=2026-11-30").json()["deliveries"]
    assert all(line["route_id"] == route_id for line in today)

    mine = rig.call("GET", "/my/routes?day=2026-11-30").json()["routes"]
    assert [r["id"] for r in mine] == [route_id]
    stop_id = mine[0]["stops"][0]["id"]
    arrived = rig.call("POST", f"/my/stops/{stop_id}/arrived")
    assert arrived.status_code == 200 and arrived.json()["status"] == "arrived"
    photo = rig.client.put(
        f"{BASE}/my/stops/{stop_id}/photo",
        content=b"made-up picture",
        headers={**_headers(), "content-type": "image/jpeg"},
    )
    assert photo.status_code == 200, photo.text
    proof = photo.json()["photo_document_id"]
    done = rig.call("POST", f"/my/stops/{stop_id}/delivered", {"proof_document_id": proof})
    assert done.status_code == 200 and done.json()["status_label"] == "Delivered"
    reasons = rig.call("GET", "/not-delivered-reasons").json()["reasons"]
    other = mine[0]["stops"][1]["id"]
    missed = rig.call(
        "POST", f"/my/stops/{other}/not-delivered", {"reason_code": reasons[0]["code"]}
    )
    assert missed.status_code == 200 and missed.json()["reason"] == reasons[0]["label"]
    # Outside a started route of today, a position is refused and nothing is kept.
    refused = rig.call("POST", "/my/location", {"latitude": 39.0, "longitude": -95.0})
    assert refused.status_code == 409
    assert rig.call("GET", "/positions").json()["positions"] == []
    assert rig.call("POST", f"/my/routes/{route_id}/finish").json()["status"] == "finished"

    rig.allowed["field"] = False
    assert rig.call("GET", "/my/routes?day=2026-11-30").status_code == 403
    rig.allowed["routes"] = False
    assert (
        rig.call("POST", "/routes", {"day": "2026-12-01", "resource_id": tech}).status_code == 403
    )
    assert rig.call("GET", "/routes?day=2026-11-30").status_code == 200


def test_hours_series_calendar_capacity_and_settings_over_http() -> None:
    rig = Rig()
    tech, kind = _technician(rig)
    late = _book(rig, kind, "2026-12-07T15:00:00", "3 Series Street", tech)
    week = [{"weekday": d, "starts": "09:00", "ends": "17:00"} for d in range(5)]
    added = rig.call(
        "POST",
        f"/resources/{tech}/hour-rules",
        {"starts_on": "2026-11-30", "every_weeks": 1, "intervals": week},
    )
    assert added.status_code == 200, added.text
    rule_id = added.json()["rule"]["id"]
    short = [{"weekday": d, "starts": "09:00", "ends": "13:00"} for d in range(5)]
    split_body = {"from_day": "2026-12-07", "intervals": short}
    preview = rig.call("POST", f"/hour-rules/{rule_id}/split/preview", split_body).json()
    assert [a["id"] for a in preview["clashes"]] == [late]
    split = rig.call("POST", f"/hour-rules/{rule_id}/split", split_body).json()
    assert split["ended"]["ends_on"] == "2026-12-06" and split["rule"]["split_from"] == rule_id
    rules = rig.call("GET", f"/resources/{tech}/hour-rules").json()["rules"]
    assert len(rules) == 2
    day_off = rig.call(
        "POST", f"/resources/{tech}/hour-exceptions", {"day": "2026-12-08", "reason": "Course"}
    ).json()
    assert day_off["exception"]["stretches"] == []
    listed = rig.call(
        "GET", f"/resources/{tech}/hour-exceptions?first_day=2026-12-01&last_day=2026-12-31"
    ).json()["exceptions"]
    assert len(listed) == 1
    removed = rig.call("POST", f"/hour-exceptions/{listed[0]['id']}/remove").json()
    assert removed["active"] is False

    calendar = rig.call("GET", "/calendar?first_day=2026-12-01&last_day=2026-12-31").json()
    assert calendar["days"] == [{"day": "2026-12-07", "status": "booked", "count": 1}]
    assert rig.call("GET", "/calendar?first_day=2026-12-01&last_day=2027-03-01").status_code == 400
    capacity = rig.call("GET", "/capacity?day=2026-12-07").json()["resources"]
    assert capacity[0]["held_minutes"] == 30

    holiday = rig.call(
        "POST",
        "/blocks",
        {
            "kind": "holiday",
            "starts_at": "2026-12-25T06:00:00Z",
            "ends_at": "2026-12-26T06:00:00Z",
            "branch_id": str(BRANCH),
            "yearly": True,
        },
    ).json()
    assert holiday["block"]["yearly"] is True
    stopped = rig.call("POST", f"/blocks/{holiday['block']['id']}/remove?every_year=true").json()
    assert stopped["yearly"] is False and stopped["active"] is False

    saved = rig.call(
        "PUT",
        "/settings",
        {
            "reminder_hours": 24,
            "confirm_alert_hours": 48,
            "send_confirmations": True,
            "order_moves": {"booked": "on_hold"},
        },
    )
    assert saved.status_code == 200 and saved.json()["order_moves"] == {"booked": "on_hold"}
    refused = rig.call(
        "PUT",
        "/settings",
        {
            "reminder_hours": 24,
            "confirm_alert_hours": 48,
            "send_confirmations": True,
            "order_moves": {"no_show": "cancelled"},
        },
    )
    assert refused.status_code == 400
