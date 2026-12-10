"""Integrations over HTTP, with a stand-in service: the permission each route needs, what a
connection and a message list return (never `legacy_id`, no payload in a list), the sort
and filter checks, and the role defaults (connections and maps for administrators). All
names and numbers are invented."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.integrations.api.dependencies import IntegrationClient, get_integrations
from connect.modules.integrations.api.permissions import (
    CHANGE,
    RAW_SEE,
    RESULTS_CHANGE,
    RESULTS_SEE,
    SEE,
    SETTINGS,
)
from connect.modules.integrations.domain.hl7_records import Observation, ResultFacts
from connect.modules.integrations.domain.records import Connection, InboundMessage
from connect.modules.integrations.domain.results import Result
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings
from connect.platform.security.catalog import (
    INTEGRATIONS_CHANGE,
    INTEGRATIONS_RAW_SEE,
    INTEGRATIONS_RESULTS_CHANGE,
    INTEGRATIONS_RESULTS_SEE,
    INTEGRATIONS_SEE,
    INTEGRATIONS_SETTINGS_CHANGE,
    ROLE_DEFAULTS,
    Level,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
CONNECTION = UUID("55555555-5555-4555-8555-555555555555")
MESSAGE = UUID("66666666-6666-4666-8666-666666666666")
CONTACT = UUID("77777777-7777-4777-8777-777777777777")
RESULT = UUID("88888888-8888-4888-8888-888888888888")
BASE = f"/api/v1/tenants/{TENANT}/integrations"
DENIED = "your permissions in this organization do not allow this"
NOW = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)


class StubIntegrations:
    def __init__(self) -> None:
        self.asked: dict[str, Any] = {}

    def connected(self, connection: Connection) -> bool:
        return True

    async def connections(self, tenant_id: UUID, **kwargs: Any) -> tuple[list[Connection], int]:
        self.asked = kwargs
        found = Connection(
            id=CONNECTION,
            tenant_id=tenant_id,
            name="Fixture Health",
            kind="health_system",
            direction="both",
            created_at=NOW,
            updated_at=NOW,
            secret_ref="fixture-health-sftp",
            legacy_id="OLD-1",
        )
        return [found], 1

    async def inbound(self, tenant_id: UUID, **kwargs: Any) -> tuple[list[InboundMessage], int]:
        self.asked = kwargs
        message = InboundMessage(
            id=MESSAGE,
            tenant_id=tenant_id,
            connection_id=CONNECTION,
            kind="referral",
            external_id="M-1",
            payload={"patient": {"last": "Fixture"}},
            status="needs_person",
            sent_at=NOW,
            received_at=NOW,
            updated_at=NOW,
        )
        return [message], 1

    def _result(self, tenant_id: UUID, contact_id: UUID, facts: ResultFacts) -> Result:
        return Result(
            id=RESULT,
            tenant_id=tenant_id,
            contact_id=contact_id,
            status="final",
            facts=facts,
            source="person",
            created_at=NOW,
        )

    async def results(
        self, tenant_id: UUID, contact_id: UUID, **kwargs: Any
    ) -> tuple[list[Result], int]:
        self.asked = kwargs
        facts = ResultFacts(
            "LAB-1",
            "ORD-1",
            "LAB-1",
            "SPO2",
            "Overnight oximetry",
            "final",
            NOW,
            None,
            (Observation("MIN", "Lowest saturation", "88", units="%", flag="L"),),
        )
        return [self._result(tenant_id, contact_id, facts)], 1

    async def add_result(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, facts: ResultFacts, **kwargs: Any
    ) -> Result:
        self.asked = {"facts": facts, **kwargs}
        return self._result(tenant_id, contact_id, facts)


class Rig:
    def __init__(self) -> None:
        self.app: FastAPI = create_app(
            Settings(env="local", auth_dev_bypass=True, anthropic_api_key="")
        )
        self.allowed: dict[str, bool] = dict.fromkeys(
            ("see", "change", "settings", "raw", "results", "results_change"), True
        )
        self.stub = StubIntegrations()
        self.client = TestClient(self.app)

        async def integrations() -> IntegrationClient:
            return IntegrationClient(
                tenant_id=TENANT, user_id=USER, integrations=cast(Any, self.stub)
            )

        def gate(name: str) -> Any:
            async def check() -> None:
                if not self.allowed[name]:
                    raise PermissionDeniedError(DENIED)

            return check

        self.app.dependency_overrides[get_integrations] = integrations
        for name, needed in (
            ("see", SEE),
            ("change", CHANGE),
            ("settings", SETTINGS),
            ("raw", RAW_SEE),
            ("results", RESULTS_SEE),
            ("results_change", RESULTS_CHANGE),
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


def test_lists_keep_the_legacy_id_and_the_payload_out() -> None:
    rig = Rig()
    found = rig.call("GET", "/connections?q=fixture&active=true&sort=-name")
    assert found.status_code == 200, found.text
    (connection,) = found.json()["connections"]
    assert connection["secret_ref"] == "fixture-health-sftp" and connection["connected"]
    assert "legacy_id" not in connection
    assert rig.stub.asked["active"] is True and rig.stub.asked["sort"] == "-name"
    messages = rig.call(
        "GET", "/messages/in?status=needs_person&sort=kind&received_from=2026-11-01T00:00:00Z"
    )
    assert messages.status_code == 200, messages.text
    (message,) = messages.json()["messages"]
    assert "payload" not in message and message["status"] == "needs_person"
    assert rig.stub.asked["statuses"] == ["needs_person"]
    assert rig.call("GET", "/connections?sort=secret").status_code == 400
    assert rig.call("GET", "/messages/in?status=lost").status_code == 400
    assert rig.call("GET", "/messages/out?limit=201").status_code == 400


def test_each_route_needs_its_permission() -> None:
    rig = Rig()
    rig.allowed["settings"] = False
    body = {"name": "Fixture Health", "kind": "lab", "direction": "in"}
    assert rig.call("POST", "/connections", body).status_code == 403
    assert rig.call("PUT", f"/connections/{CONNECTION}", body).status_code == 403
    rule = {"kind": "referral", "rules": [{"path": "a", "target": "contact.last_name"}]}
    assert rig.call("POST", f"/connections/{CONNECTION}/maps", rule).status_code == 403
    rig.allowed["change"] = False
    assert rig.call("POST", f"/messages/in/{MESSAGE}/retry").status_code == 403
    assert rig.call("POST", f"/messages/in/{MESSAGE}/reject", {"reason": "x"}).status_code == 403
    assert rig.call("POST", f"/messages/in/{MESSAGE}/resolve", {}).status_code == 403
    assert rig.call("POST", f"/messages/out/{MESSAGE}/retry").status_code == 403
    assert rig.call("GET", "/connections").status_code == 200
    rig.allowed["see"] = False
    assert rig.call("GET", "/connections").status_code == 403
    assert rig.call("GET", "/messages/out").status_code == 403
    assert rig.call("DELETE", f"/connections/{CONNECTION}").status_code == 405


def test_results_are_listed_and_typed() -> None:
    rig = Rig()
    found = rig.call("GET", f"/contacts/{CONTACT}/results?limit=10")
    assert found.status_code == 200, found.text
    (result,) = found.json()["results"]
    assert result["test_name"] == "Overnight oximetry" and result["source"] == "person"
    assert result["observations"][0]["flag"] == "L" and rig.stub.asked["limit"] == 10
    body = {
        "test_name": "Oximetry",
        "observations": [{"code": "MIN", "name": "Lowest saturation", "value": "90"}],
    }
    added = rig.call("POST", f"/contacts/{CONTACT}/results", body)
    assert added.status_code == 200, added.text
    assert rig.stub.asked["facts"].test_name == "Oximetry"
    assert rig.call("POST", f"/contacts/{CONTACT}/results", {"test_name": ""}).status_code == 400


def test_the_raw_message_and_results_need_their_own_permissions() -> None:
    rig = Rig()
    rig.allowed["raw"] = False
    assert rig.call("GET", f"/messages/in/{MESSAGE}/raw").status_code == 403
    assert rig.call("GET", f"/messages/out/{MESSAGE}/raw").status_code == 403
    rig.allowed["results_change"] = False
    body = {"test_name": "Oximetry"}
    assert rig.call("POST", f"/contacts/{CONTACT}/results", body).status_code == 403
    assert rig.call("GET", f"/contacts/{CONTACT}/results").status_code == 200
    rig.allowed["results"] = False
    assert rig.call("GET", f"/contacts/{CONTACT}/results").status_code == 403
    assert rig.call("GET", f"/results/{RESULT}").status_code == 403


def test_role_defaults_keep_raw_messages_for_administrators() -> None:
    member = ROLE_DEFAULTS["member"]
    assert member[INTEGRATIONS_RESULTS_SEE] == Level.READ
    assert member[INTEGRATIONS_RESULTS_CHANGE] == Level.DENY
    assert member[INTEGRATIONS_RAW_SEE] == Level.DENY
    for role in ("owner", "admin"):
        assert ROLE_DEFAULTS[role][INTEGRATIONS_RAW_SEE] == Level.WRITE


def test_role_defaults_keep_connections_for_administrators() -> None:
    member = ROLE_DEFAULTS["member"]
    assert member[INTEGRATIONS_SEE] == Level.READ
    assert member[INTEGRATIONS_CHANGE] == Level.WRITE
    assert member[INTEGRATIONS_SETTINGS_CHANGE] == Level.DENY
    for role in ("owner", "admin"):
        for code in (INTEGRATIONS_SEE, INTEGRATIONS_CHANGE, INTEGRATIONS_SETTINGS_CHANGE):
            assert ROLE_DEFAULTS[role][code] == Level.WRITE
