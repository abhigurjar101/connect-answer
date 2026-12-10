"""Compliance over HTTP, with the records in memory: the routes, the permission each needs
(usage behind `compliance.see`), the serial and the maker's references never returned,
the search and date filters, an order's devices for billing, and the role defaults. All
names and numbers are invented."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.compliance.api.dependencies import ComplianceClient, get_compliance
from connect.modules.compliance.api.permissions import CHANGE, SEE, SETTINGS
from connect.modules.compliance.application.ports import ContactState, DeliveredOrder
from connect.modules.compliance.application.service import ComplianceService
from connect.modules.compliance.domain.rules import UsageRule
from connect.modules.compliance.tests.fakes import (
    FixedBranches,
    FixedRules,
    KnownContacts,
    KnownOrders,
    KnownSerials,
    MemoryComplianceStore,
    RaisedItems,
    SentCoaching,
)
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings
from connect.platform.security.catalog import (
    COMPLIANCE_CHANGE,
    COMPLIANCE_SEE,
    COMPLIANCE_SETTINGS_CHANGE,
    ROLE_DEFAULTS,
    Level,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
CONTACT = UUID("55555555-5555-4555-8555-555555555555")
ORDER = UUID("66666666-6666-4666-8666-666666666666")
BASE = f"/api/v1/tenants/{TENANT}/compliance"
DENIED = "your permissions in this organization do not allow this"
SETUP = date(2026, 9, 1)
NOW = datetime(2026, 9, 25, 15, 0, tzinfo=UTC)


class Rig:
    def __init__(self) -> None:
        self.app: FastAPI = create_app(
            Settings(env="local", auth_dev_bypass=True, anthropic_api_key="")
        )
        self.allowed = {"see": True, "change": True, "settings": True}
        self.client = TestClient(self.app)
        self.service = ComplianceService(
            MemoryComplianceStore(),
            contacts=KnownContacts({CONTACT: ContactState(found=True)}),
            orders=KnownOrders(
                {
                    ORDER: DeliveredOrder(
                        id=ORDER, contact_id=CONTACT, codes=frozenset({"E0601"}), delivered_on=SETUP
                    )
                }
            ),
            rules=FixedRules(UsageRule(240, 70, 30, 90)),
            serials=KnownSerials({(ORDER, "E0601"): "SN-FIXTURE-1"}),
            branches=FixedBranches(),
            coaching=SentCoaching(),
            queue=RaisedItems(),
            now=lambda: NOW,
        )

        async def compliance() -> ComplianceClient:
            return ComplianceClient(tenant_id=TENANT, user_id=USER, compliance=self.service)

        def gate(name: str) -> Any:
            async def check() -> None:
                if not self.allowed[name]:
                    raise PermissionDeniedError(DENIED)

            return check

        self.app.dependency_overrides[get_compliance] = compliance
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


def test_compliance_over_http() -> None:
    rig = Rig()
    made = rig.call(
        "POST",
        "/devices",
        {
            "contact_id": str(CONTACT),
            "order_id": str(ORDER),
            "item_code": "E0601",
            "patient_reference": "PT-FIXTURE",
        },
    )
    assert made.status_code == 200, made.text
    body = made.json()
    assert body["has_serial"] and "serial" not in body and "legacy_id" not in body
    assert "patient_reference" not in body and "device_reference" not in body
    device_id = body["id"]
    days = [{"day": (SETUP + timedelta(days=i)).isoformat(), "minutes": 300} for i in range(21)]
    met = rig.call("POST", f"/devices/{device_id}/usage", {"days": days})
    assert met.status_code == 200, met.text
    assert met.json()["status"] == "met"
    usage = rig.call("GET", f"/devices/{device_id}/usage?start={SETUP + timedelta(days=20)}")
    assert [u["minutes"] for u in usage.json()] == [300]
    windows = rig.call("GET", f"/devices/{device_id}/windows").json()
    assert windows[0]["result"] == "met" and windows[0]["inputs"]["days_required"] == 21
    found = rig.call("GET", f"/devices?q=e0601&setup_from={SETUP}&setup_to={SETUP}").json()
    assert found["total"] == 1
    assert rig.call("GET", "/devices?status=at_risk").json()["total"] == 0
    assert rig.call("GET", f"/devices?setup_from={SETUP}&setup_to=2026-08-01").status_code == 400
    order = rig.call("GET", f"/orders/{ORDER}").json()
    assert order["met"] is True and len(order["devices"]) == 1
    history = rig.call("GET", f"/devices/{device_id}/history").json()
    assert [h["to_status"] for h in history] == ["monitoring", "met"]
    settings = rig.call("PUT", "/settings", {"coaching": True, "alerts": True}).json()
    assert settings["coaching"] is True and settings["alerts"] is True
    assert settings["connected"] is False and settings["order_when_met"] is False
    assert settings["long_term"] is False and settings["follow_up_days"] == {}
    ended = rig.call("POST", f"/devices/{device_id}/end", {"reason": "Returned"})
    assert ended.json()["status"] == "ended"
    assert rig.call("DELETE", f"/devices/{device_id}").status_code == 405


def test_each_route_needs_its_permission() -> None:
    rig = Rig()
    rig.allowed["settings"] = False
    assert rig.call("PUT", "/settings", {"coaching": True}).status_code == 403
    rig.allowed["change"] = False
    body = {"contact_id": str(CONTACT), "order_id": str(ORDER), "item_code": "E0601"}
    assert rig.call("POST", "/devices", body).status_code == 403
    assert rig.call("GET", "/devices").status_code == 200
    rig.allowed["see"] = False
    assert rig.call("GET", "/devices").status_code == 403
    assert rig.call("GET", f"/orders/{ORDER}").status_code == 403


def test_role_defaults() -> None:
    member = ROLE_DEFAULTS["member"]
    assert member[COMPLIANCE_SEE] == Level.READ
    assert member[COMPLIANCE_CHANGE] == Level.WRITE
    assert member[COMPLIANCE_SETTINGS_CHANGE] == Level.DENY
    assert ROLE_DEFAULTS["admin"][COMPLIANCE_SETTINGS_CHANGE] == Level.WRITE
    assert ROLE_DEFAULTS["owner"][COMPLIANCE_SETTINGS_CHANGE] == Level.WRITE
