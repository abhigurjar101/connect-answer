"""Payables over HTTP, with a stand-in service: the permission each route needs, what a
vendor list returns (no bank detail, never `legacy_id`), the sort and filter checks, and
the role defaults (members see at most). All names and numbers are invented."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.payables.api.dependencies import PayablesClient, get_payables
from connect.modules.payables.api.permissions import APPROVE, CHANGE, PAY, SEE, SETTINGS
from connect.modules.payables.domain.errors import ApprovalRefused
from connect.modules.payables.domain.records import Settings as PayablesSettings
from connect.modules.payables.domain.records import Vendor
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings
from connect.platform.security.catalog import (
    PAYABLES_APPROVE,
    PAYABLES_CHANGE,
    PAYABLES_PAY,
    PAYABLES_SEE,
    PAYABLES_SETTINGS_CHANGE,
    ROLE_DEFAULTS,
    Level,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
VENDOR = UUID("55555555-5555-4555-8555-555555555555")
BILL = UUID("66666666-6666-4666-8666-666666666666")
BASE = f"/api/v1/tenants/{TENANT}/payables"
DENIED = "your permissions in this organization do not allow this"
NOW = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)


class StubPayables:
    def __init__(self) -> None:
        self.asked: dict[str, Any] = {}

    async def vendors(self, tenant_id: UUID, **kwargs: Any) -> tuple[list[Vendor], int]:
        self.asked = kwargs
        vendor = Vendor(
            id=VENDOR,
            tenant_id=tenant_id,
            name="Fixture Supply Co",
            created_at=NOW,
            updated_at=NOW,
            remittance_note="Pay by check to the PO box",
            remittance_secret_ref="vendor-fixture-bank",
            legacy_id="OLD-9",
        )
        return [vendor], 1

    async def settings(self, tenant_id: UUID) -> PayablesSettings:
        return PayablesSettings(tenant_id)

    async def approve_bill(self, tenant_id: UUID, by: UUID, bill_id: UUID) -> Any:
        raise ApprovalRefused("someone other than the person who entered the bill approves it")

    async def approve_po(self, tenant_id: UUID, by: UUID, po_id: UUID) -> Any:
        raise ApprovalRefused("this order is above what your role may approve")


class Rig:
    def __init__(self) -> None:
        self.app: FastAPI = create_app(
            Settings(env="local", auth_dev_bypass=True, anthropic_api_key="")
        )
        self.allowed: dict[str, bool] = dict.fromkeys(
            ("see", "change", "approve", "pay", "settings"), True
        )
        self.stub = StubPayables()
        self.client = TestClient(self.app)

        async def payables() -> PayablesClient:
            return PayablesClient(tenant_id=TENANT, user_id=USER, payables=cast(Any, self.stub))

        def gate(name: str) -> Any:
            async def check() -> None:
                if not self.allowed[name]:
                    raise PermissionDeniedError(DENIED)

            return check

        self.app.dependency_overrides[get_payables] = payables
        for name, needed in (
            ("see", SEE),
            ("change", CHANGE),
            ("approve", APPROVE),
            ("pay", PAY),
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


def test_the_vendor_list_keeps_bank_details_and_the_legacy_id_out() -> None:
    rig = Rig()
    found = rig.call("GET", "/vendors?q=fixture&active=true&sort=-name")
    assert found.status_code == 200, found.text
    (vendor,) = found.json()["vendors"]
    assert vendor["has_remittance_note"] is True and "remittance_note" not in vendor
    assert vendor["remittance_secret_ref"] == "vendor-fixture-bank"
    assert "legacy_id" not in vendor
    assert rig.stub.asked["active"] is True and rig.stub.asked["sort"] == "-name"
    assert rig.call("GET", "/vendors?sort=balance").status_code == 400
    assert rig.call("GET", "/bills?status=lost").status_code == 400
    assert rig.call("GET", "/payments?limit=201").status_code == 400


def test_each_route_needs_its_permission() -> None:
    rig = Rig()
    rig.allowed["settings"] = False
    assert rig.call("PUT", "/settings", {}).status_code == 403
    rig.allowed["pay"] = False
    payment = {
        "vendor_id": str(VENDOR),
        "paid_on": "2026-11-27",
        "method": "check",
        "lines": [{"bill_id": str(BILL), "amount": 100}],
    }
    assert rig.call("POST", "/payments", payment).status_code == 403
    assert rig.call("POST", f"/bills/{BILL}/schedule", {"pay_on": "2026-12-01"}).status_code == 403
    rig.allowed["approve"] = False
    assert rig.call("POST", f"/bills/{BILL}/approve").status_code == 403
    assert rig.call("POST", f"/bills/{BILL}/accept", {"reason": "ok"}).status_code == 403
    rig.allowed["change"] = False
    assert rig.call("POST", "/vendors", {"name": "Fixture Supply Co"}).status_code == 403
    assert rig.call("POST", f"/bills/{BILL}/match").status_code == 403
    assert rig.call("GET", "/settings").status_code == 200
    rig.allowed["see"] = False
    assert rig.call("GET", "/vendors").status_code == 403
    assert rig.call("GET", "/aging").status_code == 403
    assert rig.call("DELETE", f"/vendors/{VENDOR}").status_code == 405


def test_role_defaults_give_members_looking_at_most() -> None:
    member = ROLE_DEFAULTS["member"]
    assert member[PAYABLES_SEE] == Level.READ
    for code in (PAYABLES_CHANGE, PAYABLES_APPROVE, PAYABLES_PAY, PAYABLES_SETTINGS_CHANGE):
        assert member[code] == Level.DENY
        for role in ("owner", "admin"):
            assert ROLE_DEFAULTS[role][code] == Level.WRITE


def test_a_rule_refusing_an_approval_has_its_own_code_not_a_missing_permission() -> None:
    rig = Rig()
    bill = rig.call("POST", f"/bills/{BILL}/approve")
    assert bill.status_code == 409, bill.text
    assert bill.json()["error"]["code"] == "approval_refused"
    assert "someone other than" in bill.json()["error"]["message"]
    order = rig.call("POST", f"/purchase-orders/{BILL}/approve")
    assert (order.status_code, order.json()["error"]["code"]) == (409, "approval_refused")
    # Without the permission it is still the permission that refuses.
    rig.allowed["approve"] = False
    refused = rig.call("POST", f"/bills/{BILL}/approve")
    assert (refused.status_code, refused.json()["error"]["code"]) == (403, "permission_denied")


def test_direct_purchase_and_tracking_routes_need_their_permissions() -> None:
    rig = Rig()
    purchase = {
        "vendor_id": str(VENDOR),
        "lines": [{"quantity": 1, "unit_cost": 100, "description": "Fixture freight"}],
    }
    assert rig.call("GET", "/purchases?status=lost").status_code == 400
    rig.allowed["change"] = False
    assert rig.call("POST", "/purchases", purchase).status_code == 403
    assert rig.call("POST", f"/purchases/{BILL}/receive", {}).status_code == 403
    assert rig.call("POST", f"/purchases/{BILL}/cancel", {"reason": "x"}).status_code == 403
    assert rig.call("PUT", f"/purchases/{BILL}/tracking", {"numbers": []}).status_code == 403
    rig.allowed["see"] = False
    assert rig.call("GET", "/purchases").status_code == 403
    assert rig.call("GET", f"/purchases/{BILL}/tracking/status").status_code == 403
    assert rig.call("GET", f"/purchase-orders/{BILL}/tracking/status").status_code == 403
