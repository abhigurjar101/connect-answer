"""The CRM over HTTP, with a stand-in service: the permission each route needs, what a
list returns (never `legacy_id`), the sort and filter checks, and the role defaults. All
names and numbers are invented."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.crm.api.dependencies import CrmClient, get_crm
from connect.modules.crm.api.permissions import CHANGE, SEE, SETTINGS
from connect.modules.crm.application.service import AccountView
from connect.modules.crm.domain.accounts import Account
from connect.modules.crm.domain.plans import Settings as CrmSettings
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings
from connect.platform.security.catalog import (
    CRM_CHANGE,
    CRM_SEE,
    CRM_SETTINGS_CHANGE,
    ROLE_DEFAULTS,
    Level,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
PLACE = UUID("55555555-5555-4555-8555-555555555555")
ACCOUNT = UUID("66666666-6666-4666-8666-666666666666")
BASE = f"/api/v1/tenants/{TENANT}/crm"
DENIED = "your permissions in this organization do not allow this"
NOW = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)


class StubCrm:
    """Answers the list and settings routes; records what it was asked."""

    def __init__(self) -> None:
        self.asked: dict[str, Any] = {}

    async def accounts(self, tenant_id: UUID, **kwargs: Any) -> tuple[list[AccountView], int]:
        self.asked = kwargs
        account = Account(
            id=ACCOUNT,
            tenant_id=tenant_id,
            directory_kind="place",
            directory_id=PLACE,
            status="active",
            created_at=NOW,
            updated_at=NOW,
            territory="North",
            legacy_id="OLD-1",
        )
        return [AccountView(account, "Fixture Clinic", True)], 1

    async def settings(self, tenant_id: UUID) -> CrmSettings:
        return CrmSettings(tenant_id)

    async def save_settings(self, tenant_id: UUID, by: UUID, **kwargs: Any) -> CrmSettings:
        return CrmSettings(tenant_id, **kwargs)


class Rig:
    def __init__(self) -> None:
        self.app: FastAPI = create_app(
            Settings(env="local", auth_dev_bypass=True, anthropic_api_key="")
        )
        self.allowed = {"see": True, "change": True, "settings": True}
        self.stub = StubCrm()
        self.client = TestClient(self.app)

        async def crm() -> CrmClient:
            return CrmClient(tenant_id=TENANT, user_id=USER, crm=cast(Any, self.stub))

        def gate(name: str) -> Any:
            async def check() -> None:
                if not self.allowed[name]:
                    raise PermissionDeniedError(DENIED)

            return check

        self.app.dependency_overrides[get_crm] = crm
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


def test_the_account_list_names_the_record_and_hides_the_legacy_id() -> None:
    rig = Rig()
    found = rig.call("GET", "/accounts?q=clinic&status=active&sort=-tier&created_from=2026-11-01")
    assert found.status_code == 200, found.text
    body = found.json()
    assert body["total"] == 1
    (account,) = body["accounts"]
    assert account["name"] == "Fixture Clinic" and account["territory"] == "North"
    assert "legacy_id" not in account
    assert rig.stub.asked["q"] == "clinic" and rig.stub.asked["sort"] == "-tier"
    assert rig.stub.asked["statuses"] == ["active"]


def test_sort_and_filters_are_a_whitelist() -> None:
    rig = Rig()
    assert rig.call("GET", "/accounts?sort=name").status_code == 400
    assert rig.call("GET", "/accounts?status=gone").status_code == 400
    assert rig.call("GET", "/accounts?limit=500").status_code == 400
    assert rig.call("GET", "/activities?sort=outcome").status_code == 400
    assert (
        rig.call("GET", "/referrals?start=2026-11-01&end=2026-11-30&sort=name").status_code == 400
    )


def test_each_route_needs_its_permission() -> None:
    rig = Rig()
    rig.allowed["settings"] = False
    assert rig.call("PUT", "/settings", {"quiet_days": 30}).status_code == 403
    goal = {
        "rep_user_id": str(USER),
        "metric": "visits",
        "period_start": "2026-11-01",
        "period_end": "2026-11-30",
        "target": 20,
    }
    assert rig.call("POST", "/goals", goal).status_code == 403
    assert rig.call("GET", "/settings").status_code == 200
    rig.allowed["change"] = False
    body = {"directory_kind": "place", "directory_id": str(PLACE)}
    assert rig.call("POST", "/accounts", body).status_code == 403
    assert rig.call("POST", f"/accounts/{ACCOUNT}/activities", {"kind": "call"}).status_code == 403
    assert (
        rig.call(
            "POST", "/visit-plans", {"rep_user_id": str(USER), "day": "2026-11-30"}
        ).status_code
        == 403
    )
    rig.allowed["see"] = False
    assert rig.call("GET", "/accounts").status_code == 403
    assert rig.call("GET", "/referrals?start=2026-11-01&end=2026-11-30").status_code == 403
    assert rig.call("DELETE", f"/accounts/{ACCOUNT}").status_code == 405


def test_role_defaults() -> None:
    member = ROLE_DEFAULTS["member"]
    assert member[CRM_SEE] == Level.READ
    assert member[CRM_CHANGE] == Level.WRITE
    assert member[CRM_SETTINGS_CHANGE] == Level.DENY
    for role in ("owner", "admin"):
        assert ROLE_DEFAULTS[role][CRM_SETTINGS_CHANGE] == Level.WRITE
