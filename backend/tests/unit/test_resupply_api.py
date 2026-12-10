"""Resupply over HTTP, with the records in memory: the routes, the permission each needs,
`legacy_id` never returned, the contact's new address shown on one cycle only, the search
and date filters, and the role defaults. All names are invented."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

import anyio
from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.resupply.api.dependencies import ResupplyClient, get_resupply
from connect.modules.resupply.api.permissions import CHANGE, SEE, SETTINGS
from connect.modules.resupply.application.ports import ContactState
from connect.modules.resupply.application.service import ResupplyService
from connect.modules.resupply.tests.fakes import (
    FixedBranches,
    FixedCoverage,
    KnownContacts,
    MemoryOrders,
    MemoryResupplyStore,
    RaisedItems,
    SentAsks,
)
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings
from connect.platform.security.catalog import (
    RESUPPLY_CHANGE,
    RESUPPLY_SEE,
    RESUPPLY_SETTINGS_CHANGE,
    ROLE_DEFAULTS,
    Level,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
CONTACT = UUID("55555555-5555-4555-8555-555555555555")
BASE = f"/api/v1/tenants/{TENANT}/resupply"
DENIED = "your permissions in this organization do not allow this"
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)
TODAY = date(2026, 11, 26)


class Rig:
    def __init__(self) -> None:
        self.app: FastAPI = create_app(
            Settings(env="local", auth_dev_bypass=True, anthropic_api_key="")
        )
        self.allowed = {"see": True, "change": True, "settings": True}
        self.client = TestClient(self.app)
        self.orders = MemoryOrders()
        self.service = ResupplyService(
            MemoryResupplyStore(),
            contacts=KnownContacts({CONTACT: ContactState(found=True)}),
            orders=self.orders,
            coverage=FixedCoverage(),
            branches=FixedBranches(),
            outreach=SentAsks(),
            queue=RaisedItems(),
            now=lambda: NOW,
        )

        async def resupply() -> ResupplyClient:
            return ResupplyClient(tenant_id=TENANT, user_id=USER, resupply=self.service)

        def gate(name: str) -> Any:
            async def check() -> None:
                if not self.allowed[name]:
                    raise PermissionDeniedError(DENIED)

            return check

        self.app.dependency_overrides[get_resupply] = resupply
        for name, needed in (("see", SEE), ("change", CHANGE), ("settings", SETTINGS)):
            self.app.dependency_overrides[needed["dependencies"][0].dependency] = gate(name)

    def call(self, method: str, path: str, body: Any = None) -> Any:
        headers = {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(USER),
            "x-connect-dev-email": "person@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        }
        return self.client.request(method, BASE + path, json=body, headers=headers)


PROGRAM = {
    "name": "Sleep supplies",
    "items": [
        {
            "code": "a7032",
            "label": "Mask cushion",
            "every_days": 30,
            "quantity": 2,
            "max_quantity": 2,
        },
    ],
}


def test_resupply_over_http() -> None:
    rig = Rig()
    program = rig.call("POST", "/programs", PROGRAM)
    assert program.status_code == 200, program.text
    assert "legacy_id" not in program.json() and program.json()["items"][0]["code"] == "A7032"
    rig.orders.deliveries[(CONTACT, "A7032")] = TODAY - timedelta(days=30)
    enrolled = rig.call(
        "POST", "/enrolments", {"program_id": program.json()["id"], "contact_id": str(CONTACT)}
    )
    assert enrolled.status_code == 200, enrolled.text
    assert enrolled.json()["next_due_on"] == TODAY.isoformat()
    enrolment_id = enrolled.json()["id"]
    due = rig.call("GET", f"/enrolments/{enrolment_id}/due").json()
    assert due["items"][0]["eligible_on"] == TODAY.isoformat() and due["held"] == ""
    found = rig.call("GET", f"/enrolments?q=sleep&due_from={TODAY}&due_to={TODAY}").json()
    assert found["total"] == 1
    assert rig.call("GET", "/enrolments?q=nothing").json()["total"] == 0
    assert rig.call("GET", f"/enrolments?due_from={TODAY}&due_to=2026-11-01").status_code == 400

    anyio.run(rig.service.run, TENANT)
    cycles = rig.call("GET", "/cycles?status=asking&q=cushion").json()
    assert cycles["total"] == 1 and "new_address" not in cycles["cycles"][0]
    cycle_id = cycles["cycles"][0]["id"]
    confirmed = rig.call(
        "POST",
        f"/cycles/{cycle_id}/confirm",
        {
            "items": [{"code": "A7032", "quantity": 2}],
            "address_changed": True,
            "new_address": "1 Invented Way",
            "reference": "call",
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "ordered" and confirmed.json()["order_id"]
    assert confirmed.json()["new_address"] == "1 Invented Way"
    assert len(rig.orders.made) == 1
    history = rig.call("GET", f"/cycles/{cycle_id}/history").json()
    assert [h["to_status"] for h in history] == ["open", "asking", "confirmed", "ordered"]
    stop = rig.call("POST", f"/enrolments/{enrolment_id}/stop", {"reason": ""})
    assert stop.status_code == 400
    stop = rig.call("POST", f"/enrolments/{enrolment_id}/stop", {"reason": "Moved away"})
    assert stop.json()["status"] == "stopped"
    assert rig.call("DELETE", f"/enrolments/{enrolment_id}").status_code == 405


def test_each_route_needs_its_permission() -> None:
    rig = Rig()
    rig.allowed["settings"] = False
    assert rig.call("POST", "/programs", PROGRAM).status_code == 403
    rig.allowed["change"] = False
    body = {"program_id": str(CONTACT), "contact_id": str(CONTACT)}
    assert rig.call("POST", "/enrolments", body).status_code == 403
    assert rig.call("GET", "/cycles").status_code == 200
    rig.allowed["see"] = False
    assert rig.call("GET", "/enrolments").status_code == 403


def test_role_defaults() -> None:
    member = ROLE_DEFAULTS["member"]
    assert member[RESUPPLY_SEE] == Level.READ
    assert member[RESUPPLY_CHANGE] == Level.WRITE
    assert member[RESUPPLY_SETTINGS_CHANGE] == Level.DENY
    assert ROLE_DEFAULTS["admin"][RESUPPLY_SETTINGS_CHANGE] == Level.WRITE
    assert ROLE_DEFAULTS["owner"][RESUPPLY_SETTINGS_CHANGE] == Level.WRITE
