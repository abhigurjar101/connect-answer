"""Eligibility checks over HTTP, with storage in memory and a scripted provider: the
permission each route needs, an organization without Eligibility (or Intake) switched on
refused, "not connected" with no provider, a list without the member's details, the
detail with the normalised answer and history, and the role defaults. All names and
numbers are invented."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.integrations.ports import CoverageReply
from connect.modules.coverage.api.dependencies import (
    EligibilityClient,
    EligibilityRuntime,
    get_eligibility,
    get_eligibility_runtime,
)
from connect.modules.coverage.api.permissions import (
    ELIGIBILITY_DECIDE,
    ELIGIBILITY_RUN,
    ELIGIBILITY_SEE,
    ELIGIBILITY_SETTINGS,
)
from connect.modules.coverage.application.checks import EligibilityChecks
from connect.modules.coverage.application.payers import PayerService
from connect.modules.coverage.domain.payers import Payer
from connect.modules.coverage.tests.check_fakes import (
    FixedProvider,
    MemoryCatalogue,
    MemoryCheckStore,
    MemoryNeedsYou,
    MemoryPeople,
    ScriptedSource,
    neutral_document,
)
from connect.modules.coverage.tests.fakes import (
    MemoryPayerStore,
    MemoryPolicyStore,
    MemoryResultStore,
)
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings
from connect.platform.security.catalog import (
    COVERAGE_ELIGIBILITY_DECIDE,
    COVERAGE_ELIGIBILITY_RUN,
    COVERAGE_ELIGIBILITY_SEE,
    COVERAGE_ELIGIBILITY_SETTINGS_CHANGE,
    ROLE_DEFAULTS,
    Level,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
BASE = f"/api/v1/tenants/{TENANT}/coverage/eligibility"
DENIED = "your permissions in this organization do not allow this"
MEMBER = "SYN0004321"


def _complete() -> CoverageReply:
    document = neutral_document(member_id=MEMBER, first="Sam", last="Sample")
    return CoverageReply("complete", reference="SYN-1", status_code="4", document=document, calls=2)


class Rig:
    def __init__(self, *, connected: bool = True) -> None:
        self.app: FastAPI = create_app(
            Settings(env="local", auth_dev_bypass=True, anthropic_api_key="")
        )
        self.allowed: dict[str, bool] = dict.fromkeys(("see", "run", "decide", "settings"), True)
        payers = MemoryPayerStore()
        payers.lists[TENANT] = [Payer("SYN01", "Synthetic Health Plan")]
        self.source = ScriptedSource(_complete())
        self.store = MemoryCheckStore()
        self.checks = EligibilityChecks(
            self.store,
            payers,
            MemoryPolicyStore(),
            MemoryResultStore(),
            source=self.source if connected else None,
            catalogue=MemoryCatalogue(),
            queue=MemoryNeedsYou(),
            people=MemoryPeople(),
            provider=FixedProvider(),
        )
        self.payers = PayerService(payers)
        self.client = TestClient(self.app)

        async def eligibility() -> EligibilityClient:
            return EligibilityClient(
                tenant_id=TENANT, user_id=USER, checks=self.checks, payers=self.payers
            )

        def gate(name: str) -> Any:
            async def check() -> None:
                if not self.allowed[name]:
                    raise PermissionDeniedError(DENIED)

            return check

        self.app.dependency_overrides[get_eligibility] = eligibility
        for name, needed in (
            ("see", ELIGIBILITY_SEE),
            ("run", ELIGIBILITY_RUN),
            ("decide", ELIGIBILITY_DECIDE),
            ("settings", ELIGIBILITY_SETTINGS),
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


BODY = {
    "payer_id": "SYN01",
    "member": {
        "member_id": MEMBER,
        "first_name": "Sam",
        "last_name": "Sample",
        "birth_date": "1970-01-01",
    },
    "service_types": ["12"],
}


def test_a_check_is_run_and_its_detail_has_the_answer_and_history() -> None:
    rig = Rig()
    found = rig.call("POST", "/checks", BODY)
    assert found.status_code == 200, found.text
    detail = found.json()
    assert detail["check"]["state"] == "complete" and detail["check"]["coverage"] == "active"
    assert detail["answer"]["coverage_where"] == "plans[0].statusCode"
    verdict = detail["verdict"]
    assert [q["code"] for q in verdict["questions"]][:3] == ["covered", "payer", "items"]
    covered = verdict["questions"][0]
    assert covered["certainty"] == "yes" and covered["required"] is True
    assert covered["question"] == "Covered on the date of service?"
    assert detail["document"]["plans"][0]["benefits"][0]["entries"]
    assert detail["member"]["member_id"] == MEMBER
    assert [m["to_state"] for m in detail["history"]] == ["requested", "queued", "complete"]
    listed = rig.call("GET", f"/checks?q={MEMBER}&status=complete&sort=-requested_at")
    assert listed.status_code == 200, listed.text
    (row,) = listed.json()["checks"]
    assert "member" not in row and "answer" not in row and row["decision"] in ("clear", "unclear")
    again = rig.call("POST", "/checks", BODY)
    assert again.json()["reused"] is True
    assert rig.call("GET", "/checks?status=lost").status_code == 400
    assert rig.call("GET", "/checks?sort=name").status_code == 400
    assert rig.call("GET", "/checks?limit=201").status_code == 400
    usage = rig.call("GET", "/usage").json()
    assert usage["checks_started"] == 1 and usage["provider_calls"] == 2


def test_what_is_missing_comes_back_on_the_check() -> None:
    rig = Rig()
    body = {**BODY, "member": {"member_id": MEMBER, "last_name": "Sample"}}
    found = rig.call("POST", "/checks", body).json()
    assert found["check"]["state"] == "waiting_for_details"
    assert [m["field"] for m in found["check"]["missing"]] == ["first_name", "birth_date"]
    assert rig.source.asked == []


def test_each_route_needs_its_permission() -> None:
    rig = Rig()
    check_id = rig.call("POST", "/checks", BODY).json()["check"]["id"]
    rig.allowed["settings"] = False
    assert rig.call("PUT", "/settings", {"threshold": 70}).status_code == 403
    assert rig.call("PUT", "/payers/SYN01/mapping", {"source_payer_id": "X"}).status_code == 403
    rig.allowed["decide"] = False
    manual = {"how": "portal", "checked_on": "2026-11-27", "active": True}
    assert rig.call("POST", f"/checks/{check_id}/manual-result", manual).status_code == 403
    assert rig.call("POST", f"/checks/{check_id}/resolve", {"usable": True}).status_code == 403
    rig.allowed["run"] = False
    assert rig.call("POST", "/checks", BODY).status_code == 403
    assert rig.call("POST", "/batches", {"checks": [BODY]}).status_code == 403
    assert rig.call("POST", f"/checks/{check_id}/retry").status_code == 403
    assert rig.call("POST", f"/checks/{check_id}/cancel", {"reason": "x"}).status_code == 403
    assert rig.call("GET", f"/checks/{check_id}").status_code == 200
    assert rig.call("GET", "/settings").status_code == 200
    rig.allowed["see"] = False
    for path in ("/checks", f"/checks/{check_id}", "/settings", "/usage", "/payers"):
        assert rig.call("GET", path).status_code == 403, path
    assert rig.call("DELETE", f"/checks/{check_id}").status_code == 405


def test_settings_and_the_payer_mapping_are_saved() -> None:
    rig = Rig()
    saved = rig.call("PUT", "/settings", {"threshold": 70, "days_before": 3})
    assert saved.status_code == 200, saved.text
    assert saved.json()["threshold"] == 70 and saved.json()["connected"] is True
    assert rig.call("PUT", "/settings", {"threshold": 170}).status_code == 400
    mapped = rig.call("PUT", "/payers/SYN01/mapping", {"source_payer_id": "AVSYN01"})
    assert mapped.json() == {"payer_id": "SYN01", "eligibility_payer_id": "AVSYN01"}
    needs = rig.call("GET", "/payers/SYN01/requirements").json()
    assert needs["source_payer_id"] == "AVSYN01" and needs["from_provider"] is False
    assert rig.call("GET", "/payers/NOPE/requirements").status_code == 404


def test_without_a_provider_a_check_answers_not_connected() -> None:
    rig = Rig(connected=False)
    found = rig.call("POST", "/checks", BODY)
    assert found.status_code == 503 and "not connected" in found.text
    assert rig.call("GET", "/settings").json()["connected"] is False


def test_an_organization_without_eligibility_switched_on_is_refused() -> None:
    rig = Rig()
    del rig.app.dependency_overrides[get_eligibility]

    async def off(_tenant: UUID) -> bool:
        return False

    rig.app.dependency_overrides[get_eligibility_runtime] = lambda: EligibilityRuntime(
        checks=lambda _session: rig.checks, switched_on=off
    )
    found = rig.call("GET", "/checks")
    assert found.status_code == 403 and "not switched on" in found.text


def test_role_defaults_keep_the_settings_for_administrators() -> None:
    member = ROLE_DEFAULTS["member"]
    assert member[COVERAGE_ELIGIBILITY_SEE] == Level.READ
    assert member[COVERAGE_ELIGIBILITY_RUN] == Level.WRITE
    assert member[COVERAGE_ELIGIBILITY_DECIDE] == Level.WRITE
    assert member[COVERAGE_ELIGIBILITY_SETTINGS_CHANGE] == Level.DENY
    for role in ("owner", "admin"):
        for code in (
            COVERAGE_ELIGIBILITY_SEE,
            COVERAGE_ELIGIBILITY_RUN,
            COVERAGE_ELIGIBILITY_DECIDE,
            COVERAGE_ELIGIBILITY_SETTINGS_CHANGE,
        ):
            assert ROLE_DEFAULTS[role][code] == Level.WRITE


def test_the_facts_and_a_suggestion_are_read_and_decided_over_http() -> None:
    rig = Rig()
    rig.source.replies = [
        CoverageReply(
            "complete",
            reference="SYN-2",
            status_code="4",
            document=neutral_document(member_id=MEMBER, first="Sammy", last="Sample"),
            calls=1,
        )
    ]
    detail = rig.call("POST", "/checks", BODY).json()
    check_id = detail["check"]["id"]
    facts = rig.call("GET", f"/facts?check_id={check_id}")
    assert facts.status_code == 200, facts.text
    by = {f["name"]: f for f in facts.json()["facts"]}
    assert by["eligibility.covered"]["value"] == "yes"
    assert by["eligibility.identity_matches"]["value"] == "no"
    assert by["eligibility.covered"]["type"] == "yes_no_unknown"
    assert rig.call("GET", "/facts").status_code == 400
    (suggestion,) = detail["verdict"]["suggestions"]
    assert suggestion["field"] == "first_name" and suggestion["state"] == "open"
    dismissed = rig.call("POST", f"/checks/{check_id}/suggestions/0/dismiss")
    assert dismissed.status_code == 200, dismissed.text
    assert dismissed.json()["verdict"]["suggestions"][0]["state"] == "dismissed"
    assert rig.call("POST", f"/checks/{check_id}/suggestions/0/accept").status_code == 409
    rig.allowed["decide"] = False
    assert rig.call("POST", f"/checks/{check_id}/suggestions/0/accept").status_code == 403


def test_the_settings_carry_the_clients_tables() -> None:
    rig = Rig()
    saved = rig.call(
        "PUT",
        "/settings",
        {
            "required_questions": ["covered"],
            "service_type_map": {"*": ["30"], "rental": ["18"]},
            "code_categories": {"ZZ*": "oxygen"},
            "note_rules": [{"flag": "after_deductible", "pattern": "DED FIRST"}],
        },
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["required_questions"] == ["covered"]
    assert body["service_type_map"] == {"*": ["30"], "rental": ["18"]}
    assert body["note_keywords"]["diabetic"]
    assert body["note_rules"] == [{"flag": "after_deductible", "pattern": "DED FIRST"}]
    bad = rig.call("PUT", "/settings", {"note_rules": [{"flag": "x", "pattern": "y"}]})
    assert bad.status_code == 400
    assert rig.call("PUT", "/settings", {"required_questions": ["nope"]}).status_code == 400


def test_batches_are_listed_and_a_batch_gives_its_checks() -> None:
    rig = Rig()
    member = {"member_id": "SYN0004322", "first_name": "Sam", "last_name": "Sample"}
    second = {**BODY, "member": {**member, "birth_date": "1970-01-01"}}
    made = rig.call("POST", "/batches", {"name": "Tomorrow's deliveries", "checks": [BODY, second]})
    assert made.status_code == 200, made.text
    batch_id = made.json()["batch"]["id"]
    listed = rig.call("GET", "/batches?q=deliveries&sort=-created_at&limit=10")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["total"] == 1 and body["batches"][0]["id"] == batch_id
    assert body["batches"][0]["counts"]
    assert rig.call("GET", "/batches?q=nothing-like-it").json()["total"] == 0
    assert rig.call("GET", "/batches?sort=nope").status_code == 400
    detail = rig.call("GET", f"/batches/{batch_id}?limit=1")
    assert detail.status_code == 200, detail.text
    found = detail.json()
    assert found["name"] == "Tomorrow's deliveries" and found["checks_total"] == 2
    assert len(found["checks"]) == 1 and "member" not in found["checks"][0]


def test_checks_are_filtered_by_decision_and_order() -> None:
    rig = Rig()
    rig.call("POST", "/checks", BODY)
    clear = rig.call("GET", "/checks?outcome=clear").json()
    waiting = rig.call("GET", "/checks?outcome=needs_person").json()
    assert clear["total"] + waiting["total"] == 1
    exact = rig.call("GET", "/checks?decision=clear&decision=unclear").json()
    assert exact["total"] == 1
    other = "99999999-9999-4999-8999-999999999999"
    assert rig.call("GET", f"/checks?order_id={other}").json()["total"] == 0
    assert rig.call("GET", "/checks?outcome=maybe").status_code == 400


def test_refusals_carry_a_code_a_screen_can_read() -> None:
    rig = Rig(connected=False)
    down = rig.call("POST", "/checks", BODY)
    assert down.status_code == 503 and down.json()["code"] == "eligibility_not_connected"
    on = Rig()
    del on.app.dependency_overrides[get_eligibility]

    async def off(_tenant: UUID) -> bool:
        return False

    on.app.dependency_overrides[get_eligibility_runtime] = lambda: EligibilityRuntime(
        checks=lambda _session: on.checks, switched_on=off
    )
    refused = on.call("GET", "/checks")
    assert refused.status_code == 403 and refused.json()["code"] == "eligibility_not_switched_on"
