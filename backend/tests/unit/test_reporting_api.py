"""Reporting over HTTP, with invented reports in memory: the permission each route needs,
a run and a streamed CSV export with the same checks, a report outside a person's
permissions answered as not found, and the role defaults. All values are invented."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.reporting.api.dependencies import ReportingClient, get_reporting
from connect.modules.reporting.api.permissions import DASHBOARDS, EXPORT, SEE
from connect.modules.reporting.application.service import ReportingService, Viewer
from connect.modules.reporting.tests.fakes import SEE_ORDERS, FixedCatalog, MemoryReportingStore
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings
from connect.platform.security.catalog import (
    REPORTING_DASHBOARDS_CHANGE,
    REPORTING_EXPORT,
    REPORTING_SEE,
    ROLE_DEFAULTS,
    Level,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
BASE = f"/api/v1/tenants/{TENANT}/reporting"
DENIED = "your permissions in this organization do not allow this"


class Rig:
    def __init__(self, grants: frozenset[str] = frozenset({SEE_ORDERS})) -> None:
        self.app: FastAPI = create_app(
            Settings(env="local", auth_dev_bypass=True, anthropic_api_key="")
        )
        self.allowed = {"see": True, "export": True, "dashboards": True}
        self.service = ReportingService(MemoryReportingStore(), FixedCatalog())
        self.client = TestClient(self.app)

        async def reporting() -> ReportingClient:
            return ReportingClient(
                tenant_id=TENANT, viewer=Viewer(USER, grants), reporting=self.service
            )

        def gate(name: str) -> Any:
            async def check() -> None:
                if not self.allowed[name]:
                    raise PermissionDeniedError(DENIED)

            return check

        self.app.dependency_overrides[get_reporting] = reporting
        for name, needed in (("see", SEE), ("export", EXPORT), ("dashboards", DASHBOARDS)):
            self.app.dependency_overrides[needed["dependencies"][0].dependency] = gate(name)

    def call(self, method: str, path: str, body: Any = None) -> Any:
        headers = {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(USER),
            "x-connect-dev-email": "person@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        }
        return self.client.request(method, BASE + path, json=body, headers=headers)


def test_run_and_export() -> None:
    rig = Rig()
    listed = rig.call("GET", "/reports").json()
    assert [r["id"] for r in listed] == ["orders.fixture"]
    assert [c["name"] for c in listed[0]["columns"]] == ["status", "orders"]
    ran = rig.call(
        "POST",
        "/reports/orders.fixture/run?limit=2",
        {"params": {"kind": "a"}, "sort": "orders", "descending": True},
    )
    assert ran.status_code == 200, ran.text
    body = ran.json()
    assert body["total"] == 3 and [r["orders"] for r in body["rows"]] == [5, 3]
    assert rig.call("POST", "/reports/billing.fixture/run", {}).status_code == 404
    assert (
        rig.call("POST", "/reports/orders.fixture/run", {"params": {"x": "1"}}).status_code == 400
    )
    exported = rig.call("POST", "/reports/orders.fixture/export", {})
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("text/csv")
    assert "attachment" in exported.headers["content-disposition"]
    assert exported.text.splitlines()[0] == "Status,Orders"


def test_each_route_needs_its_permission() -> None:
    rig = Rig()
    rig.allowed["export"] = False
    assert rig.call("POST", "/reports/orders.fixture/export", {}).status_code == 403
    rig.allowed["dashboards"] = False
    board = {"name": "Mine", "tiles": [{"report_id": "orders.fixture"}]}
    assert rig.call("POST", "/dashboards", board).status_code == 403
    rig.allowed["see"] = False
    assert rig.call("GET", "/reports").status_code == 403
    assert rig.call("GET", "/views").status_code == 403


def test_views_and_dashboards_over_http() -> None:
    rig = Rig()
    view = rig.call(
        "POST", "/views", {"report_id": "orders.fixture", "name": "Mine", "params": {"kind": "b"}}
    )
    assert view.status_code == 200, view.text
    assert rig.call("GET", "/views?q=mi").json()["total"] == 1
    assert rig.call("DELETE", f"/views/{view.json()['id']}").status_code == 204
    board = rig.call(
        "POST", "/dashboards", {"name": "Board", "tiles": [{"report_id": "orders.fixture"}]}
    )
    assert board.status_code == 200, board.text
    values = rig.call("GET", f"/dashboards/{board.json()['id']}/values").json()
    assert values["tiles"][0]["shown"] is True
    assert values["tiles"][0]["buckets"][0] == {"bucket": "done", "value": 5}


def test_role_defaults() -> None:
    member = ROLE_DEFAULTS["member"]
    assert member[REPORTING_SEE] == Level.READ
    assert member[REPORTING_EXPORT] == Level.DENY
    assert member[REPORTING_DASHBOARDS_CHANGE] == Level.WRITE
    for role in ("owner", "admin"):
        assert ROLE_DEFAULTS[role][REPORTING_EXPORT] == Level.WRITE
