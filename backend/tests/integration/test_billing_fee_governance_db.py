"""Fee schedule and contract governance against PostgreSQL (t_0107): with the approval switch
on (it is off by default), a saved version waits and is never priced until a second person
approves it over HTTP; the decision is only ever added; the switch and the decision are in the
audit log; a column map imports a payer's file; reverting saves an earlier version again;
contract precedence names the governing contract by priority. All names are invented."""

from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

from connect.hosts.api.app import create_app
from connect.platform.persistence.engine import dispose_engine
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OWNER = UUID("33333333-3333-4333-8333-333333333333")
SECOND = UUID("55555555-5555-4555-8555-555555555555")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")
NOW = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)


class Rig:
    def __init__(self, client: TestClient, dbs: TenantDatabases) -> None:
        self.client = client
        self.dbs = dbs

    def call(
        self, who: UUID, method: str, path: str, body: Any = None, module: str = "billing"
    ) -> Any:
        headers = {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(who),
            "x-connect-dev-email": f"{who.hex[:12]}@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        }
        return self.client.request(
            method, f"/api/v1/tenants/{TENANT}/{module}{path}", json=body, headers=headers
        )

    def ok(self, who: UUID, method: str, path: str, body: Any = None) -> Any:
        answer = self.call(who, method, path, body)
        assert answer.status_code in (200, 201), answer.text
        return answer.json()


@pytest.fixture
def rig(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> Iterator[Rig]:
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                " updated_at, organization_type, lifecycle_status)"
                " VALUES (:id, 'Example', 'example', false, :now, :now, 'business', 'active')"
            ),
            {"id": TENANT, "now": NOW},
        )
    tenant_dbs.provision(TENANT)
    tenant_dbs.set_role(TENANT, OWNER, "owner")
    tenant_dbs.set_role(TENANT, SECOND, "owner")
    tenant_dbs.set_role(TENANT, MEMBER, "member")
    dispose_engine()
    app = create_app(database_urls.settings(auth_dev_bypass=True))
    try:
        yield Rig(TestClient(app), tenant_dbs)
    finally:
        dispose_engine()


def _version_numbers(rig: Rig, schedule: str) -> list[tuple[int, str]]:
    found = rig.ok(OWNER, "GET", f"/pricing/schedules/{schedule}/versions")["versions"]
    return [(v["number"], v["state"]) for v in found]


@pytest.mark.isolation
def test_a_version_waits_for_a_second_person_when_approval_is_on(rig: Rig) -> None:
    settings = rig.ok(MEMBER, "GET", "/pricing-governance/settings")
    assert settings["versions_need_approval"] is False
    assert settings["contract_precedence"] == "warn"
    schedule = rig.ok(OWNER, "POST", "/pricing/schedules", {"name": "Default"})["id"]
    versions = f"/pricing/schedules/{schedule}/versions"
    rig.ok(OWNER, "POST", versions, {"lines": [{"code": "A7030", "charge_cents": 4000}]})

    switch = {"on": True}
    assert rig.call(MEMBER, "PUT", "/pricing-governance/approval", switch).status_code == 403
    assert rig.call(OWNER, "PUT", "/pricing-governance/approval", switch).status_code == 400
    preview = rig.ok(OWNER, "POST", "/pricing-governance/approval/preview", switch)
    assert preview["recent_versions"] == 1
    switch["previewed"] = preview["recent_versions"]
    assert rig.ok(OWNER, "PUT", "/pricing-governance/approval", switch)["versions_need_approval"]

    rig.ok(OWNER, "POST", versions, {"lines": [{"code": "A7030", "charge_cents": 9900}]})
    assert _version_numbers(rig, schedule) == [(2, "waiting"), (1, "in_use")]
    waiting = rig.ok(MEMBER, "GET", "/pricing-governance/waiting")["versions"]
    assert [w["version"]["number"] for w in waiting] == [2]

    decide = f"/pricing-governance/schedules/{schedule}/versions/2/decision"
    assert rig.call(OWNER, "POST", decide, {"approve": True}).status_code == 400
    assert rig.ok(SECOND, "POST", decide, {"approve": True})["state"] == "in_use"
    assert rig.call(SECOND, "POST", decide, {"approve": True}).status_code == 409
    assert _version_numbers(rig, schedule) == [(2, "in_use"), (1, "in_use")]

    reverted = rig.ok(
        OWNER, "POST", f"/pricing-governance/schedules/{schedule}/versions/1/revert", {}
    )
    assert reverted["version"]["number"] == 3 and reverted["version"]["state"] == "waiting"
    assert reverted["lines"][0]["charge_cents"] == 4000


@pytest.mark.isolation
async def test_decisions_are_kept_and_the_switch_is_audited(rig: Rig) -> None:
    schedule = rig.ok(OWNER, "POST", "/pricing/schedules", {"name": "Default"})["id"]
    preview = rig.ok(OWNER, "POST", "/pricing-governance/approval/preview", {"on": True})
    rig.ok(
        OWNER,
        "PUT",
        "/pricing-governance/approval",
        {"on": True, "previewed": preview["recent_versions"]},
    )
    versions = f"/pricing/schedules/{schedule}/versions"
    rig.ok(OWNER, "POST", versions, {"lines": [{"code": "A7030", "charge_cents": 4000}]})
    decide = f"/pricing-governance/schedules/{schedule}/versions/1/decision"
    assert rig.call(SECOND, "POST", decide, {"approve": False}).status_code == 400
    rejected = rig.ok(SECOND, "POST", decide, {"approve": False, "note": "wrong code"})
    assert rejected["state"] == "rejected"
    async with rig.dbs.session(TENANT, admin=True) as session:
        for statement in (
            "UPDATE billing_fee_version_decisions SET decision = 'approved'",
            "DELETE FROM billing_fee_version_decisions",
        ):
            with pytest.raises(DBAPIError, match="cannot be changed"):
                await session.execute(text(statement))
            await session.rollback()
        actions = (
            (await session.execute(text("SELECT action FROM audit_entry ORDER BY chain_seq")))
            .scalars()
            .all()
        )
    assert "billing.pricing.approval_switched" in actions
    assert "billing.pricing.version_decided" in actions


@pytest.mark.isolation
def test_a_column_map_imports_a_payer_file(rig: Rig) -> None:
    schedule = rig.ok(OWNER, "POST", "/pricing/schedules", {"name": "Default"})["id"]
    made = rig.ok(
        OWNER,
        "POST",
        "/pricing-governance/import-maps",
        {"name": "Payer file", "columns": {"HCPCS": "code", "Fee": "charge", "Note": ""}},
    )
    assert (
        rig.call(
            OWNER, "POST", "/pricing-governance/import-maps", {"name": "Payer file", "columns": {}}
        ).status_code
        == 409
    )
    file = "HCPCS,Fee,Note\nE0601,123.45,x\n"
    body = {"text": file, "merge": False, "map_id": made["id"]}
    saved = rig.ok(OWNER, "POST", f"/pricing/schedules/{schedule}/import", body)
    assert saved["lines"][0]["charge_cents"] == 12345
    listed = rig.ok(MEMBER, "GET", "/pricing-governance/import-maps")
    assert listed["maps"][0]["columns"] == {"hcpcs": "code", "fee": "charge", "note": ""}


@pytest.mark.isolation
def test_contract_priority_names_the_governing_contract(rig: Rig) -> None:
    payer = rig.call(OWNER, "POST", "/payers", {"payer_id": "P1", "name": "Payer One"}, "coverage")
    assert payer.status_code == 200, payer.text
    for name, start, priority in (("Old", "2026-01-01", 1), ("New", "2026-06-01", 2)):
        answer = rig.call(
            OWNER,
            "POST",
            "/contracts",
            {"name": name, "payer_id": "P1", "effective_from": start, "priority": priority},
        )
        assert answer.status_code == 201, answer.text
        assert answer.json()["contract"]["priority"] == priority
    day = date(2026, 12, 1).isoformat()
    path = f"/pricing-governance/governing-contract?payer_id=P1&day={day}"
    warned = rig.ok(MEMBER, "GET", path)
    assert warned["conflict"] and warned["governing"] is None
    body = {"contract_precedence": "priority"}
    assert (
        rig.call(MEMBER, "PUT", "/pricing-governance/contract-precedence", body).status_code == 403
    )
    rig.ok(OWNER, "PUT", "/pricing-governance/contract-precedence", body)
    chosen = rig.ok(MEMBER, "GET", path)
    assert chosen["governing"]["name"] == "Old" and not chosen["conflict"]
