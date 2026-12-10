"""Coverage's policies, eligibility results and authorizations over HTTP, with the records in
memory: the routes, the permission each needs, a tenant in the path the person does not
belong to, and that `legacy_id` is never returned. The real permission check against the
organization's database is in `integration/test_coverage_records_db.py`. All names and
numbers are invented."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.coverage.api.dependencies import CoverageClient, get_coverage
from connect.modules.coverage.api.permissions import CHANGE_RECORDS, DECIDE, SEE
from connect.modules.coverage.application.authorizations import AuthorizationService
from connect.modules.coverage.application.eligibility import EligibilityService
from connect.modules.coverage.application.payers import PayerService
from connect.modules.coverage.application.policies import PolicyService
from connect.modules.coverage.domain.lists import DEFAULT_LISTS
from connect.modules.coverage.domain.payers import Payer
from connect.modules.coverage.tests.fakes import (
    FixedLists,
    KnownPeople,
    MemoryAuthorizationStore,
    MemoryPayerStore,
    MemoryPolicyStore,
    MemoryResultStore,
)
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
ORDER = UUID("77777777-7777-4777-8777-777777777771")
BASE = f"/api/v1/tenants/{TENANT}/coverage"
DENIED = "your permissions in this organization do not allow this"
POLICY = {
    "contact_id": str(PERSON),
    "level": "P",
    "payer_id": "SHP01",
    "member_id": "ZZT0001234",
    "starts": "2026-01-01",
}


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
        self.payers = MemoryPayerStore()
        self.payers.lists[TENANT] = [Payer("SHP01", "Sample Health Plan")]
        self.policies = MemoryPolicyStore()
        self.results = MemoryResultStore()
        self.auths = MemoryAuthorizationStore()
        self.allowed = {"see": True, "records": True, "decide": True}
        self.client = TestClient(self.app)

    def in_memory(self) -> Rig:
        client = CoverageClient(
            tenant_id=TENANT,
            user_id=USER,
            payers=PayerService(self.payers),
            policies=PolicyService(self.policies, FixedLists(DEFAULT_LISTS), KnownPeople(PERSON)),
            results=EligibilityService(self.results, self.policies),
            authorizations=AuthorizationService(self.auths, self.payers),
        )

        async def coverage() -> CoverageClient:
            return client

        def gate(name: str) -> Any:
            async def check() -> None:
                if not self.allowed[name]:
                    raise PermissionDeniedError(DENIED)

            return check

        self.app.dependency_overrides[get_coverage] = coverage
        self.app.dependency_overrides[SEE["dependencies"][0].dependency] = gate("see")
        self.app.dependency_overrides[CHANGE_RECORDS["dependencies"][0].dependency] = gate(
            "records"
        )
        self.app.dependency_overrides[DECIDE["dependencies"][0].dependency] = gate("decide")
        return self

    def call(self, method: str, path: str, body: Any = None, **headers: str) -> Any:
        return self.client.request(method, BASE + path, json=body, headers=_headers(**headers))


def test_policies_are_added_found_changed_ended_and_deactivated() -> None:
    rig = Rig().in_memory()
    added = rig.call("POST", "/policies", POLICY)
    assert added.status_code == 200, added.text
    policy = added.json()
    assert (policy["level"], policy["source"], policy["in_force"]) == ("P", "person", True)
    assert "legacy_id" not in policy and "tenant_id" not in policy
    clash = rig.call("POST", "/policies", {**POLICY, "member_id": "OTHER"})
    assert clash.status_code == 409
    nobody = rig.call("POST", "/policies", {**POLICY, "contact_id": str(UUID(int=9))})
    assert nobody.status_code == 404
    self_pay = rig.call("POST", "/policies", {**POLICY, "level": "SP"})
    assert self_pay.status_code == 400 and "self pay" in self_pay.text

    found = rig.call("GET", f"/policies?contact_id={PERSON}").json()
    assert found["total"] == 1 and found["policies"][0]["id"] == policy["id"]
    assert rig.call("GET", "/policies?member_id=zzt-0001234").json()["total"] == 1
    changed = rig.call("PUT", f"/policies/{policy['id']}", {**POLICY, "ends": "2026-12-31"})
    assert changed.status_code == 200, changed.text
    assert changed.json()["shortened"] == {"ended_before": "", "ends": "2026-12-31"}
    ended = rig.call("POST", f"/policies/{policy['id']}/end", {"ends": "2026-12-01"})
    assert ended.json()["shortened"]["ended_before"] == "2026-12-31"
    gone = rig.call("POST", f"/policies/{policy['id']}/deactivate")
    assert gone.json()["active"] is False
    assert rig.call("GET", f"/policies?contact_id={PERSON}").json()["total"] == 0
    assert rig.call("POST", f"/policies/{policy['id']}/reactivate").json()["active"] is True
    assert rig.call("GET", f"/policies/{UUID(int=5)}").status_code == 404


def test_eligibility_results_are_recorded_by_phone_read_and_voided() -> None:
    rig = Rig().in_memory()
    policy = rig.call("POST", "/policies", POLICY).json()
    body = {
        "policy_id": policy["id"],
        "active": True,
        "copay_cents": 2500,
        "spoke_to": "Rep Example",
        "call_reference": "CALL-1",
        "call_date": "2026-11-20",
    }
    added = rig.call("POST", "/eligibility-results", body)
    assert added.status_code == 200, added.text
    result = added.json()
    assert (result["source"], result["status"], result["contact_id"]) == (
        "phone",
        "active",
        str(PERSON),
    )
    assert "legacy_id" not in result and "raw" not in result
    listed = rig.call("GET", f"/eligibility-results?policy_id={policy['id']}").json()
    assert listed["total"] == 1
    answer = rig.call("GET", f"/eligibility-results/{result['id']}/payer-answer").json()
    assert answer == {"answer": ""}
    assert rig.call("POST", f"/eligibility-results/{result['id']}/void").json()["voided"]
    assert rig.call("GET", f"/eligibility-results?contact_id={PERSON}").json()["total"] == 0


def test_an_authorization_is_added_decided_renewed_and_its_units_used() -> None:
    rig = Rig().in_memory()
    added = rig.call(
        "POST",
        "/authorizations",
        {
            "order_id": str(ORDER),
            "payer_id": "SHP01",
            "lines": [{"hcpcs": "A7030", "units_approved": 6}],
        },
    )
    assert added.status_code == 200, added.text
    auth_id = added.json()["authorization"]["id"]
    assert "legacy_id" not in added.json()["authorization"]
    wrong = rig.call("POST", f"/authorizations/{auth_id}/status", {"status": "approved"})
    assert wrong.status_code == 400 and "authorization number" in wrong.text
    approved = rig.call(
        "POST",
        f"/authorizations/{auth_id}/status",
        {"status": "approved", "number": "A-1", "starts": "2026-01-01", "ends": "2027-06-30"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["authorization"]["status"] == "approved"
    used = rig.call("POST", f"/authorizations/{auth_id}/units", {"hcpcs": "A7030", "units": 5})
    assert used.json()["lines"][0]["units_remaining"] == 1
    over = rig.call("POST", f"/authorizations/{auth_id}/units", {"hcpcs": "A7030", "units": 2})
    assert over.status_code == 409 and "remain" in over.text
    back = rig.call("POST", f"/authorizations/{auth_id}/status", {"status": "pending"})
    assert back.status_code == 400
    renewal = rig.call("POST", f"/authorizations/{auth_id}/renewals")
    assert renewal.status_code == 200, renewal.text
    assert renewal.json()["lines"][0]["carried"] is True
    listed = rig.call("GET", f"/authorizations?order_id={ORDER}").json()
    assert listed["total"] == 2
    one = rig.call("GET", f"/authorizations/{auth_id}").json()
    assert one["log"][0]["status"] == "approved"


def test_without_the_permission_nothing_is_seen_changed_or_decided() -> None:
    rig = Rig().in_memory()
    auth = rig.call("POST", "/authorizations", {"order_id": str(ORDER), "payer_id": "SHP01"})
    auth_id = auth.json()["authorization"]["id"]
    rig.allowed["decide"] = False
    refused = rig.call("POST", f"/authorizations/{auth_id}/status", {"status": "submitted"})
    assert refused.status_code == 403
    rig.allowed["records"] = False
    for method, path, body in (
        ("POST", "/policies", POLICY),
        ("PUT", f"/policies/{UUID(int=1)}", POLICY),
        ("POST", f"/policies/{UUID(int=1)}/end", {"ends": "2026-12-01"}),
        ("POST", f"/policies/{UUID(int=1)}/deactivate", None),
        ("POST", "/eligibility-results", {}),
        ("POST", f"/eligibility-results/{UUID(int=1)}/void", None),
        ("POST", "/authorizations", {}),
        ("PUT", f"/authorizations/{auth_id}", {}),
        ("PUT", f"/authorizations/{auth_id}/lines", {"lines": []}),
        ("POST", f"/authorizations/{auth_id}/renewals", None),
        ("POST", f"/authorizations/{auth_id}/units", {"hcpcs": "A7030", "units": 1}),
    ):
        answer = rig.call(method, path, body)
        assert answer.status_code == 403, (method, path, answer.text)
    assert rig.policies.rows == {}
    assert rig.call("GET", "/policies").status_code == 200
    rig.allowed["see"] = False
    for path in (
        "/policies",
        "/eligibility-results",
        "/authorizations",
        f"/authorizations/{auth_id}",
    ):
        assert rig.call("GET", path).status_code == 403, path


def test_a_tenant_the_person_does_not_belong_to_is_refused() -> None:
    rig = Rig()
    for method, path, body in (
        ("GET", "/policies", None),
        ("POST", "/policies", POLICY),
        ("GET", "/eligibility-results", None),
        ("GET", "/authorizations", None),
        ("POST", f"/authorizations/{UUID(int=1)}/status", {"status": "submitted"}),
    ):
        answer = rig.call(method, path, body, tenant_ids=str(OTHER))
        assert answer.status_code == 403, (method, path, answer.text)
        assert answer.json()["error"]["code"] == "permission_denied"
