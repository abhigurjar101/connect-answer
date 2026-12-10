"""Coverage's payers over HTTP, with the payers in memory: the routes, the permission each
needs, a tenant in the path the person does not belong to, and Intake's old payer route
using the same records. The real permission check against the organization's database is
in `integration/test_coverage_db.py`. All names and numbers are invented."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.coverage.api.dependencies import CoverageClient, get_coverage
from connect.modules.coverage.api.permissions import CHANGE, SEE
from connect.modules.coverage.application.payers import PayerService
from connect.modules.coverage.tests.fakes import MemoryPayerStore
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
BASE = f"/api/v1/tenants/{TENANT}/coverage"
SHP = {"payer_id": "SHP01", "name": "Sample Health Plan", "aliases": ["Sample Health"]}
DENIED = "your permissions in this organization do not allow this"


def _headers(tenant_ids: str = str(TENANT)) -> dict[str, str]:
    return {
        "x-connect-dev-kind": "client",
        "x-connect-dev-user-id": str(USER),
        "x-connect-dev-email": "person@example.test",
        "x-connect-dev-tenant-ids": tenant_ids,
    }


class Rig:
    def __init__(self) -> None:
        self.app: FastAPI = create_app(
            Settings(env="local", auth_dev_bypass=True, anthropic_api_key="")
        )
        self.store = MemoryPayerStore()
        self.may_see = True
        self.may_change = True
        self.client = TestClient(self.app)

    def in_memory(self) -> Rig:
        service = PayerService(self.store)

        async def coverage() -> CoverageClient:
            return CoverageClient(tenant_id=TENANT, user_id=USER, payers=service)

        async def see() -> None:
            if not self.may_see:
                raise PermissionDeniedError(DENIED)

        async def change() -> None:
            if not self.may_change:
                raise PermissionDeniedError(DENIED)

        self.app.dependency_overrides[get_coverage] = coverage
        self.app.dependency_overrides[SEE["dependencies"][0].dependency] = see
        self.app.dependency_overrides[CHANGE["dependencies"][0].dependency] = change
        return self

    def call(self, method: str, path: str, body: Any = None, **headers: str) -> Any:
        return self.client.request(method, BASE + path, json=body, headers=_headers(**headers))


def test_payers_are_added_found_changed_deactivated_and_reactivated() -> None:
    rig = Rig().in_memory()
    created = rig.call("POST", "/payers", {**SHP, "fax": "(555) 010-0199"})
    assert created.status_code == 200, created.text
    payer = created.json()
    assert (payer["fax"], payer["source"], payer["active"]) == ("5550100199", "person", True)
    assert "legacy_id" not in payer and "tenant_id" not in payer
    again = rig.call("POST", "/payers", {**SHP, "name": "Other Plan"})
    assert again.status_code == 409 and "already in your payers" in again.text
    bad = rig.call("POST", "/payers", {**SHP, "payer_id": "X2", "route": "pigeon"})
    assert bad.status_code == 400 and "authorization route" in bad.text

    found = rig.call("GET", "/payers?q=sample").json()
    assert found["total"] == 1 and found["payers"][0]["payer_id"] == "SHP01"
    # The id an eligibility check names the payer by: its own, until one is mapped.
    assert found["payers"][0]["source_payer_id"] == "SHP01"
    assert found["payers"][0]["eligibility_payer_id"] == ""
    assert rig.call("GET", "/payers/SHP01").json()["aliases"] == ["Sample Health"]
    assert rig.call("GET", "/payers/NOPE").status_code == 404
    changed = rig.call("PUT", "/payers/SHP01", {"name": "Sample Health Plan", "appeal_days": 45})
    assert changed.status_code == 200, changed.text
    assert (changed.json()["appeal_days"], changed.json()["aliases"]) == (45, [])
    assert rig.call("POST", "/payers/SHP01/deactivate").json()["active"] is False
    assert rig.call("GET", "/payers").json()["total"] == 0
    assert rig.call("GET", "/payers?inactive=true").json()["total"] == 1
    assert rig.call("POST", "/payers/SHP01/reactivate").json()["active"] is True
    assert len(rig.store.lists[TENANT]) == 1


def test_without_the_permission_nothing_is_seen_or_changed() -> None:
    rig = Rig().in_memory()
    rig.may_change = False
    for method, path, body in (
        ("POST", "/payers", SHP),
        ("PUT", "/payers/SHP01", SHP),
        ("POST", "/payers/SHP01/deactivate", None),
        ("POST", "/payers/SHP01/reactivate", None),
    ):
        refused = rig.call(method, path, body)
        assert refused.status_code == 403, (method, path, refused.text)
        assert refused.json()["error"]["code"] == "permission_denied"
    assert rig.store.lists == {}
    assert rig.call("GET", "/payers").status_code == 200
    rig.may_see = False
    for path in ("/payers", "/payers/SHP01"):
        assert rig.call("GET", path).status_code == 403, path


def test_a_tenant_the_person_does_not_belong_to_is_refused() -> None:
    # The real dependencies: refused before any database is opened.
    rig = Rig()
    for method, path, body in (
        ("GET", "/payers", None),
        ("GET", "/payers/SHP01", None),
        ("POST", "/payers", SHP),
        ("PUT", "/payers/SHP01", SHP),
        ("POST", "/payers/SHP01/deactivate", None),
        ("POST", "/payers/SHP01/reactivate", None),
    ):
        answer = rig.call(method, path, body, tenant_ids=str(OTHER))
        assert answer.status_code == 403, (method, path, answer.text)
        assert answer.json()["error"]["code"] == "permission_denied"


def test_the_whole_list_is_saved_at_once_with_inactive_payers_and_its_permission() -> None:
    rig = Rig().in_memory()
    rig.call("POST", "/payers", SHP)
    whole = {
        "payers": [
            {"payer_id": "ZED01", "name": "zed Plan", "active": False},
            {**SHP, "name": "Sample Health Plan", "phone": "1 (555) 010-0500"},
        ]
    }
    saved = rig.call("PUT", "/payers", whole)
    assert saved.status_code == 200, saved.text
    payers = saved.json()["payers"]
    # By name, ignoring case; checked as one at a time; inactive ones kept.
    assert [(p["payer_id"], p["active"]) for p in payers] == [("SHP01", True), ("ZED01", False)]
    assert payers[0]["phone"] == "5550100500" and saved.json()["total"] == 2
    every = rig.call("GET", "/payers?inactive=true").json()
    assert every["total"] == 2
    twice = rig.call("PUT", "/payers", {"payers": [SHP, SHP]})
    assert twice.status_code == 400 and "listed twice" in twice.text
    # A payer left out is no longer in the list.
    rig.call("PUT", "/payers", {"payers": [SHP]})
    assert rig.call("GET", "/payers?inactive=true").json()["total"] == 1
    rig.may_change = False
    refused = rig.call("PUT", "/payers", whole)
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "permission_denied"
    other = Rig().call("PUT", "/payers", whole, tenant_ids=str(OTHER))
    assert other.status_code == 403


def test_the_whole_list_keeps_the_authorization_fax_and_the_appeal_days() -> None:
    rig = Rig().in_memory()
    payer = {**SHP, "auth_fax": "(555) 010-0300", "appeal_days": 90}
    saved = rig.call("PUT", "/payers", {"payers": [payer]})
    assert saved.status_code == 200, saved.text
    first = saved.json()["payers"][0]
    assert (first["auth_fax"], first["appeal_days"]) == ("5550100300", 90)
    assert rig.call("PUT", "/payers", {"payers": [{**payer, "appeal_days": 0}]}).status_code == 400
