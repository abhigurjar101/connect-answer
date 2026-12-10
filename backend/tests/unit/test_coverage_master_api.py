"""Payer and plan master data over HTTP (t_0107), with the records in memory: payer history
and end date, typed fees, plans naming an administrator and network, source ids and the payer
directory, and the permission each route needs. All names and numbers are invented."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.coverage.api.dependencies import CoverageClient, get_coverage
from connect.modules.coverage.api.permissions import CHANGE, SEE
from connect.modules.coverage.application.master import (
    HistoryRecorder,
    PartyService,
    PayerDirectory,
    SourceIdService,
)
from connect.modules.coverage.application.payers import PayerService
from connect.modules.coverage.application.plans import PlanService
from connect.modules.coverage.domain.payers import Payer
from connect.modules.coverage.tests.fakes import MemoryPayerStore
from connect.modules.coverage.tests.test_master import (
    MemoryHistory,
    MemoryParties,
    MemorySourceIds,
)
from connect.modules.coverage.tests.test_plans import MemoryPlanStore
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
BASE = f"/api/v1/tenants/{TENANT}/coverage"
DENIED = "your permissions in this organization do not allow this"
HEADERS = {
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
        self.may_see = True
        self.may_change = True
        payers = MemoryPayerStore()
        payers.lists[TENANT] = [
            Payer(
                "SHP01",
                "Sample Health Plan",
                route="portal",
                details={"portal_type": "Availity", "admin_fee_percent": "12.5%", "edi_837p": True},
            )
        ]
        history = HistoryRecorder(MemoryHistory())
        parties = MemoryParties()
        plans = MemoryPlanStore()
        sources = MemorySourceIds()
        client = CoverageClient(
            tenant_id=TENANT,
            user_id=USER,
            payers=PayerService(payers, history=history),
            plans=PlanService(plans, payers, history=history, parties=parties),
            history=history,
            parties=PartyService(parties, history=history),
            source_ids=SourceIdService(
                sources, payers=payers, plans=plans, parties=parties, history=history
            ),
            directory=PayerDirectory(payers, sources),
        )

        async def coverage() -> CoverageClient:
            return client

        async def see() -> None:
            if not self.may_see:
                raise PermissionDeniedError(DENIED)

        async def change() -> None:
            if not self.may_change:
                raise PermissionDeniedError(DENIED)

        self.app.dependency_overrides[get_coverage] = coverage
        self.app.dependency_overrides[SEE["dependencies"][0].dependency] = see
        self.app.dependency_overrides[CHANGE["dependencies"][0].dependency] = change
        self.client = TestClient(self.app)

    def call(self, method: str, path: str, body: Any = None) -> Any:
        return self.client.request(method, BASE + path, json=body, headers=HEADERS)


def test_a_payer_end_date_and_change_history_over_http() -> None:
    rig = Rig()
    payer = rig.call("GET", "/payers/SHP01").json()
    assert payer["end_date"] is None
    typed = {t["key"]: t for t in payer["typed_details"]}
    assert typed["admin_fee_percent"]["value"] == "12.5"
    ended = rig.call("PUT", "/payers/SHP01/end-date", {"end_date": "2027-01-31", "note": "ends"})
    assert ended.status_code == 200, ended.text
    assert ended.json()["end_date"] == "2027-01-31"
    changed = rig.call("PUT", "/payers/SHP01", {"name": "Sample Health West"})
    assert changed.status_code == 200, changed.text
    assert changed.json()["end_date"] == "2027-01-31"
    lines = rig.call("GET", "/payers/SHP01/history").json()["lines"]
    assert [x["action"] for x in lines] == ["changed", "ended"]
    assert lines[0]["by"] == str(USER)
    assert {"field": "name", "before": "Sample Health Plan", "after": "Sample Health West"} in (
        lines[0]["changes"]
    )


def test_a_fee_that_is_not_a_number_is_saved_with_a_warning() -> None:
    rig = Rig()
    saved = rig.call(
        "PUT",
        "/payers/SHP01",
        {"name": "Sample Health Plan", "details": {"penalty_flat": "see contract"}},
    )
    assert saved.status_code == 200, saved.text
    typed = {t["key"]: t for t in saved.json()["typed_details"]}
    assert typed["penalty_flat"]["value"] is None
    assert "not a number" in typed["penalty_flat"]["warning"]


def test_a_plan_names_an_administrator_and_network_record() -> None:
    rig = Rig()
    admin = rig.call("POST", "/plan-parties", {"kind": "administrator", "name": "Acme TPA"})
    assert admin.status_code == 201, admin.text
    network = rig.call("POST", "/plan-parties", {"kind": "network", "name": "Lone Star"}).json()
    listed = rig.call("GET", "/plan-parties?kind=network").json()["parties"]
    assert [p["name"] for p in listed] == ["Lone Star"]
    added = rig.call(
        "POST",
        "/payers/SHP01/plans",
        {
            "kind": "plan",
            "code": "GOLD 1",
            "administrator_id": admin.json()["id"],
            "network_id": network["id"],
            "end_date": "2027-12-31",
        },
    )
    assert added.status_code == 201, added.text
    plan = added.json()
    # A change that leaves the new fields out keeps them, as the plans screen did before.
    kept = rig.call("PUT", f"/plans/{plan['id']}", {"code": "GOLD 1", "name": "Gold"}).json()
    assert (kept["administrator_id"], kept["network_id"], kept["end_date"]) == (
        admin.json()["id"],
        network["id"],
        "2027-12-31",
    )
    history = rig.call("GET", f"/plans/{plan['id']}/history").json()["lines"]
    assert [x["action"] for x in history] == ["changed", "added"]
    off = rig.call(
        "PUT", f"/plan-parties/{network['id']}", {"name": "Lone Star", "active": False}
    ).json()
    assert off["active"] is False
    party_history = rig.call("GET", f"/plan-parties/{network['id']}/history").json()["lines"]
    assert [x["action"] for x in party_history] == ["deactivated", "added"]


def test_source_ids_are_added_resolved_and_switched_off() -> None:
    rig = Rig()
    added = rig.call(
        "POST",
        "/source-ids",
        {"entity_kind": "payer", "entity_key": "SHP01", "system": "legacy", "source_id": "17"},
    )
    assert added.status_code == 201, added.text
    found = rig.call("GET", "/source-ids/resolve?entity_kind=payer&system=legacy&source_id=17")
    assert found.json() == {"entity_key": "SHP01"}
    listed = rig.call("GET", "/source-ids?entity_kind=payer&entity_key=SHP01").json()
    assert [x["source_id"] for x in listed["source_ids"]] == ["17"]
    off = rig.call("POST", f"/source-ids/{added.json()['id']}/switch-off", {"note": "wrong"})
    assert off.json()["active"] is False


def test_the_payer_directory_over_http() -> None:
    rig = Rig()
    rig.call(
        "POST",
        "/source-ids",
        {"entity_kind": "payer", "entity_key": "SHP01", "system": "legacy", "source_id": "17"},
    )
    found = rig.call("GET", "/payer-directory?portal=availity").json()
    assert found["total"] == 1
    entry = found["entries"][0]
    assert (entry["authorization_route"], entry["portal"]["portal_type"]) == ("portal", "Availity")
    assert entry["edi"] == ["837P"]
    assert entry["source_ids"][0]["system"] == "legacy"
    assert rig.call("GET", "/payer-directory?portal=other").json()["total"] == 0


def test_without_the_permission_nothing_is_seen_or_changed() -> None:
    rig = Rig()
    rig.may_see = False
    for path in ("/payer-directory", "/payers/SHP01/history", "/plan-parties"):
        assert rig.call("GET", path).status_code == 403
    rig.may_change = False
    for method, path, body in (
        ("PUT", "/payers/SHP01/end-date", {"end_date": None}),
        ("POST", "/plan-parties", {"kind": "network", "name": "N"}),
        (
            "POST",
            "/source-ids",
            {"entity_kind": "payer", "entity_key": "SHP01", "system": "x", "source_id": "1"},
        ),
    ):
        assert rig.call(method, path, body).status_code == 403
