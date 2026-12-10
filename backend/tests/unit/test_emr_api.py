"""The order system's settings over HTTP (GF16), with the in-memory store and the fake
order system: what it lists (every operation, supported or not, base ones on, optional ones
off), switching on only what is supported, the field map, the history, the local "try it"
and the permission each route needs. All names and numbers are invented."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.integrations.dme.fake_emr import FakeEmr
from connect.modules.integrations.api.emr_routes import EmrClient, get_emr
from connect.modules.integrations.api.permissions import SEE, SETTINGS
from connect.modules.integrations.application.emr import EmrService
from connect.modules.integrations.tests.test_emr import MemoryEmrStore, Tasks
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
BASE = f"/api/v1/tenants/{TENANT}/integrations/order-system"
DENIED = "your permissions in this organization do not allow this"


class Rig:
    def __init__(self, *, try_it: bool = True) -> None:
        self.app: FastAPI = create_app(
            Settings(env="local", auth_dev_bypass=True, anthropic_api_key="")
        )
        self.fake = FakeEmr(
            [
                "orders.enter",
                "orders.read",
                "patients.search",
                "patients.create",
                "documents.to_patient",
            ]
        )
        self.service = EmrService(MemoryEmrStore(), system=self.fake, tasks=Tasks(), try_it=try_it)
        self.allowed = {"see": True, "settings": True}
        self.client = TestClient(self.app)

        async def emr() -> EmrClient:
            return EmrClient(tenant_id=TENANT, user_id=USER, emr=self.service)

        def gate(name: str) -> Any:
            async def check() -> None:
                if not self.allowed[name]:
                    raise PermissionDeniedError(DENIED)

            return check

        self.app.dependency_overrides[get_emr] = emr
        for name, needed in (("see", SEE), ("settings", SETTINGS)):
            self.app.dependency_overrides[needed["dependencies"][0].dependency] = gate(name)

    def call(self, method: str, path: str = "", body: Any = None) -> Any:
        headers = {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(USER),
            "x-connect-dev-email": "person@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        }
        return self.client.request(method, BASE + path, json=body, headers=headers)


def test_the_system_lists_every_operation_with_optional_ones_off() -> None:
    rig = Rig()
    found = rig.call("GET")
    assert found.status_code == 200, found.text
    body = found.json()
    assert body["system"] == "fake" and body["connected"] and body["try_it"]
    by_op = {op["operation"]: op for op in body["operations"]}
    assert by_op["orders.enter"] == {
        "operation": "orders.enter",
        "label": "Enter a finished order",
        "base": True,
        "supported": True,
        "enabled": True,
    }
    assert by_op["patients.create"]["supported"] and not by_op["patients.create"]["enabled"]
    assert not by_op["documents.to_order"]["supported"]
    assert "patient.phone" in body["sources"] and body["field_map"] == []


def test_switching_on_takes_only_supported_operations() -> None:
    rig = Rig()
    refused = rig.call("PUT", "/operations", {"enabled": ["documents.to_order"]})
    assert refused.status_code == 400, refused.text
    assert "not supported by this system" in refused.text
    done = rig.call("PUT", "/operations", {"enabled": ["patients.create", "patients.search"]})
    assert done.status_code == 200, done.text
    on = {op["operation"] for op in done.json()["operations"] if op["enabled"] and not op["base"]}
    assert on == {"patients.search", "patients.create"}
    mapped = rig.call(
        "PUT",
        "/field-map",
        {"rules": [{"source": "patient.phone", "target": "Phone", "format": "digits"}]},
    )
    assert mapped.status_code == 200, mapped.text
    assert mapped.json()["field_map"][0]["target"] == "Phone"
    bad = rig.call("PUT", "/field-map", {"rules": [{"source": "patient.ssn", "target": "S"}]})
    assert bad.status_code == 400


def test_try_it_fills_the_history() -> None:
    rig = Rig()
    rig.call("PUT", "/operations", {"enabled": ["patients.create", "documents.to_patient"]})
    tried = rig.call("POST", "/try")
    assert tried.status_code == 200, tried.text
    assert [r["state"] for r in tried.json()["results"]] == ["done", "done"]
    history = rig.call("GET", "/history?state=done&limit=10")
    assert history.status_code == 200, history.text
    assert history.json()["total"] == 2
    assert {r["operation"] for r in history.json()["operations"]} == {
        "patients.create",
        "documents.to_patient",
    }
    assert rig.call("GET", "/history?state=lost").status_code == 400


def test_try_it_is_refused_without_the_local_fake() -> None:
    rig = Rig(try_it=False)
    assert rig.call("POST", "/try").status_code == 409


def test_each_route_needs_its_permission() -> None:
    rig = Rig()
    rig.allowed["settings"] = False
    assert rig.call("PUT", "/operations", {"enabled": []}).status_code == 403
    assert rig.call("PUT", "/field-map", {"rules": []}).status_code == 403
    assert rig.call("POST", "/try").status_code == 403
    assert rig.call("GET").status_code == 200
    rig.allowed["see"] = False
    assert rig.call("GET").status_code == 403
    assert rig.call("GET", "/history").status_code == 403
