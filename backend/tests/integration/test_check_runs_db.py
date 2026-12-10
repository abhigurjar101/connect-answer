"""Check runs against PostgreSQL (wave 3): t_0104 adds the runs (only added to) and the
re-evaluations; over HTTP a person runs an order's checks and the run keeps its versions,
a re-evaluation lists what fails and moves no order, a rule set gets an end date and is
restored and rolled back as drafts, what applies is shown before an order exists, and the
order type's skip flags change no check result (C0121). All names and codes are invented.

Uses the DB test prefix `w3i`."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine

from connect.hosts.api.app import create_app
from connect.platform.persistence import migrations
from connect.platform.persistence.engine import dispose_engine
from testsupport import (
    DatabaseUrls,
    TenantDatabases,
    drop_database,
    recreate_database,
    with_database,
)

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")


@pytest.mark.migration
def test_t_0104_adds_runs_that_are_only_added_to(database_urls: DatabaseUrls) -> None:
    name = f"{database_urls.prefix}_checks_t0104"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    try:
        migrations.upgrade("tenant", url, "t_0104")
        engine = create_engine(url, poolclass=pool.NullPool)
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO rules_check_runs (id, tenant_id, order_id, trigger, at)"
                    " VALUES (gen_random_uuid(), :t, gen_random_uuid(), 'request', now())"
                ),
                {"t": TENANT},
            )
            columns = connection.execute(
                text(
                    "SELECT column_name FROM information_schema.columns"
                    " WHERE table_name = 'rules_rule_sets' AND column_name = 'effective_to'"
                )
            ).all()
            assert len(columns) == 1
        with engine.connect() as connection, pytest.raises(Exception, match="only added"):
            connection.execute(text("DELETE FROM rules_check_runs"))
        engine.dispose()
    finally:
        drop_database(database_urls.server, name)


class Rig:
    def __init__(self, client: TestClient) -> None:
        self.client = client

    def headers(self, who: UUID) -> dict[str, str]:
        return {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(who),
            "x-connect-dev-email": f"{who.hex[:12]}@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        }

    def call(self, who: UUID, method: str, path: str, body: Any = None) -> Any:
        return self.client.request(
            method, f"/api/v1/tenants/{TENANT}{path}", json=body, headers=self.headers(who)
        )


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
    tenant_dbs.set_role(TENANT, MEMBER, "member")
    dispose_engine()
    app = create_app(database_urls.settings(auth_dev_bypass=True))
    try:
        yield Rig(TestClient(app))
    finally:
        dispose_engine()


def _order(rig: Rig) -> str:
    person = {"first_name": "Testa", "last_name": "Sampleton", "dob": "1950-01-02"}
    contact = rig.call(MEMBER, "POST", "/contacts", person)
    assert contact.status_code == 200, contact.text
    body = {
        "contact_id": contact.json()["contact"]["id"],
        "order_type": "CP",
        "self_pay": False,
        "items": [{"code": "E0601", "authorization_required": True}],
    }
    added = rig.call(MEMBER, "POST", "/orders", body)
    assert added.status_code == 200, added.text
    return str(added.json()["id"])


def _results(rig: Rig, order: str) -> dict[str, tuple[str, str]]:
    found = rig.call(MEMBER, "GET", f"/orders/{order}/checks").json()["results"]
    return {r["key"]: (r["state"], r["severity"]) for r in found}


@pytest.mark.isolation
def test_runs_pin_versions_and_a_reevaluation_moves_no_order(rig: Rig) -> None:
    order = _order(rig)
    vocabulary = rig.call(MEMBER, "GET", "/rules/checks/results").json()
    assert vocabulary["results"] == ["pass", "fail", "review", "not_applicable", "not_run"]

    run = rig.call(OWNER, "POST", f"/rules/checks/orders/{order}/runs")
    assert run.status_code == 200, run.text
    kept = run.json()
    assert kept["trigger"] == "request"
    assert "order_checks" in kept["pins"]["settings"]
    assert all(line["result"] in vocabulary["results"] for line in kept["lines"])

    before = rig.call(MEMBER, "GET", f"/orders/{order}").json()["status"]
    job = rig.call(OWNER, "POST", "/rules/checks/reevaluations", {"reason": "sample change"})
    assert job.status_code == 200, job.text
    assert job.json()["state"] == "done" and job.json()["changed_orders"] == 0
    assert job.json()["scanned"] >= 1
    assert rig.call(MEMBER, "GET", f"/orders/{order}").json()["status"] == before
    runs = rig.call(MEMBER, "GET", f"/rules/checks/orders/{order}/runs").json()["runs"]
    assert {r["trigger"] for r in runs} >= {"request", "reevaluation"}
    monitoring = rig.call(MEMBER, "GET", "/rules/checks/monitoring?days=7").json()
    assert monitoring["runs"] >= 2


@pytest.mark.isolation
def test_end_date_restore_and_rollback_are_drafts_for_the_approver(rig: Rig) -> None:
    body = {"owner": "billing", "kind": "claim_scrub", "scope": {"payer_id": "P1"}}
    first = rig.call(
        OWNER,
        "POST",
        "/rules/rule-sets/approved",
        body | {"body": {"checks": {"lines_present": "warning"}}},
    )
    assert first.status_code == 200, first.text
    second = rig.call(
        OWNER,
        "POST",
        "/rules/rule-sets/approved",
        body | {"body": {"checks": {"lines_present": "warning"}}, "name": "v2"},
    ).json()
    back = rig.call(OWNER, "POST", f"/rules/rule-sets/{second['id']}/rollback", {})
    assert back.status_code == 200, back.text
    assert back.json()["state"] == "draft"
    restored = rig.call(OWNER, "POST", f"/rules/rule-sets/{first.json()['id']}/restore", {})
    assert restored.json()["state"] == "draft"
    day = (NOW.date() + timedelta(days=3650)).isoformat()
    ended = rig.call(OWNER, "POST", f"/rules/rule-sets/{second['id']}/end", {"last_day": day})
    assert ended.status_code == 200, ended.text
    assert ended.json()["effective_to"] == day
    assert (
        rig.call(
            MEMBER, "POST", f"/rules/rule-sets/{second['id']}/end", {"last_day": day}
        ).status_code
        == 403
    )
    conflicts = rig.call(MEMBER, "GET", "/rules/conflicts?owner=billing&kind=claim_scrub")
    assert conflicts.status_code == 200


@pytest.mark.isolation
def test_what_applies_before_an_order_and_templates_as_drafts(rig: Rig) -> None:
    preview = rig.call(
        MEMBER, "POST", "/rules/checks/what-applies", {"order_type": "CP", "hcpcs": ["E0601"]}
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["checks"]
    templates = rig.call(MEMBER, "GET", "/rules/checks/templates").json()["templates"]
    assert len(templates) == 10
    applied = rig.call(OWNER, "POST", "/rules/checks/templates/cpap_bipap/apply", {"scope": {}})
    assert applied.status_code == 200, applied.text
    assert all(d["state"] == "draft" for d in applied.json()["drafts"])


@pytest.mark.isolation
def test_the_skip_flags_change_no_check_result(rig: Rig) -> None:
    order = _order(rig)
    before = _results(rig, order)
    setup = {"skip_billing_validation": True, "skip_insurance_claim": True}
    saved = rig.call(OWNER, "PUT", "/orders/types/CP/setup", setup)
    assert saved.status_code == 200, saved.text
    assert _results(rig, order) == before
