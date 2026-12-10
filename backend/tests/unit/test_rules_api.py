"""Two rule set routes over HTTP, with the sets in memory: the versions in force per scope,
and writing a version that applies at once, which needs both `rules.change` and
`rules.approve`. All names and codes are invented."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.rules.api.dependencies import RulesClient, get_rules
from connect.modules.rules.api.permissions import CHANGE, SEE, WRITE_AND_APPROVE
from connect.modules.rules.application.service import RuleService
from connect.modules.rules.tests.fakes import PAYER_ONLY, SAMPLE, MemoryRuleStore
from connect.platform.auth.permissions import EXTENSION
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
BASE = f"/api/v1/tenants/{TENANT}/rules"
NOW = datetime(2026, 11, 26, 9, tzinfo=UTC)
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
        self.service = RuleService(MemoryRuleStore(), (SAMPLE, PAYER_ONLY), now=lambda: NOW)
        self.allowed = {"see": True, "change": True, "approve": True}
        self.client = TestClient(self.app)

        async def rules() -> RulesClient:
            return RulesClient(tenant_id=TENANT, user_id=USER, rules=self.service)

        def gate(name: str) -> Any:
            async def check() -> None:
                if not self.allowed[name]:
                    raise PermissionDeniedError(DENIED)

            return check

        change, approve = WRITE_AND_APPROVE["dependencies"]
        self.app.dependency_overrides[get_rules] = rules
        self.app.dependency_overrides[SEE["dependencies"][0].dependency] = gate("see")
        self.app.dependency_overrides[change.dependency] = gate("change")
        self.app.dependency_overrides[CHANGE["dependencies"][0].dependency] = gate("change")
        self.app.dependency_overrides[approve.dependency] = gate("approve")

    def call(self, method: str, path: str, body: Any = None, **headers: str) -> Any:
        return self.client.request(method, BASE + path, json=body, headers=_headers(**headers))


def _approved(scope: dict[str, str], limit: int) -> dict[str, Any]:
    return {
        "owner": "sample",
        "kind": "limits",
        "scope": scope,
        "body": {"limit": limit},
        "name": "Limits",
    }


def test_a_version_written_and_approved_at_once_is_the_one_in_force() -> None:
    rig = Rig()
    first = rig.call("POST", "/rule-sets/approved", _approved({"item_code": "E0601"}, 7))
    assert first.status_code == 200, first.text
    made = first.json()
    assert (made["state"], made["version"], made["approved_by"]) == ("approved", 1, str(USER))
    assert made["effective_from"] == NOW.date().isoformat()
    second = rig.call("POST", "/rule-sets/approved", _approved({"item_code": "E0601"}, 8)).json()
    rig.call("POST", "/rule-sets/approved", _approved({"item_code": "A7030"}, 2))
    draft = rig.call(
        "POST",
        "/rule-sets",
        {
            "owner": "sample",
            "kind": "limits",
            "scope": {"item_code": "K0001"},
            "body": {"limit": 1},
        },
    )
    assert draft.status_code == 200, draft.text

    current = rig.call("GET", "/current?owner=sample&kind=limits")
    assert current.status_code == 200, current.text
    listed = current.json()["rule_sets"]
    # One per scope, the newest approved; a draft is not in force.
    assert sorted((s["scope"]["item_code"], s["version"]) for s in listed) == [
        ("A7030", 1),
        ("E0601", 2),
    ]
    assert next(s for s in listed if s["scope"]["item_code"] == "E0601")["id"] == second["id"]
    history = rig.call("GET", f"/rule-sets/{second['id']}/history").json()["lines"]
    assert [line["action"] for line in history][-1] == "approved"

    bad = rig.call("POST", "/rule-sets/approved", {**_approved({}, 1), "kind": "nope"})
    assert bad.status_code == 404
    assert rig.call("GET", "/current?owner=sample&kind=nope").status_code == 404


def test_writing_and_approving_at_once_needs_both_permissions() -> None:
    rig = Rig()
    rig.allowed["approve"] = False
    refused = rig.call("POST", "/rule-sets/approved", _approved({"item_code": "E0601"}, 7))
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "permission_denied"
    rig.allowed.update(approve=True, change=False)
    assert (
        rig.call("POST", "/rule-sets/approved", _approved({"item_code": "E0601"}, 7)).status_code
        == 403
    )
    rig.allowed["see"] = False
    assert rig.call("GET", "/current?owner=sample&kind=limits").status_code == 403
    rig.app.dependency_overrides.pop(get_rules)
    other = rig.call("GET", "/current?owner=sample&kind=limits", tenant_ids=str(OTHER))
    assert other.status_code == 403


def test_the_catalog_names_the_approval_for_the_one_step_route() -> None:
    operation = create_app().openapi()["paths"][
        "/api/v1/tenants/{tenant_id}/rules/rule-sets/approved"
    ]
    assert operation["post"][EXTENSION] == {"code": "rules.approve", "level": "write"}
