"""The check catalog against PostgreSQL: t_0089 gives every organization with records a row
that keeps today's behavior and none to a new one; over HTTP a new organization's locked
mandatory check stops an order's completion, the Check Studio writes the order check settings
the order screens read, the safety switch needs the approver and is audited, and an order's
stage map and effective configuration are read. All names and codes are invented."""

from collections.abc import Iterator
from datetime import UTC, datetime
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

NOW = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
OLD_TENANT = UUID("22222222-2222-4222-8222-222222222222")
OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")


@pytest.mark.migration
def test_t_0089_keeps_todays_behavior_for_an_organization_with_records(
    database_urls: DatabaseUrls,
) -> None:
    name = f"{database_urls.prefix}_checks_t0089"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    try:
        migrations.upgrade("tenant", url, "t_0087")
        engine = create_engine(url, poolclass=pool.NullPool)
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO orders_check_settings (tenant_id, order_type, status, checks,"
                    " updated_at) VALUES (:tenant, '', 'done', '[]'::jsonb, :at)"
                ),
                {"tenant": OLD_TENANT, "at": NOW},
            )
        migrations.upgrade("tenant", url, "t_0089")
        with engine.connect() as connection:
            rows = connection.execute(
                text(
                    "SELECT tenant_id, mandatory_lock, payer_adds, starter"
                    " FROM rules_check_switches"
                )
            ).all()
            assert [tuple(r) for r in rows] == [(OLD_TENANT, False, False, "needs_review")]
            with pytest.raises(Exception, match="only added"):
                connection.execute(
                    text(
                        "INSERT INTO rules_check_history (id, tenant_id, at, action)"
                        " VALUES (gen_random_uuid(), :t, now(), 'set')"
                    ),
                    {"t": OLD_TENANT},
                )
                connection.execute(text("DELETE FROM rules_check_history"))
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


@pytest.mark.isolation
def test_a_new_organization_locks_mandatory_checks_and_the_studio_writes_settings(
    rig: Rig,
) -> None:
    switches = rig.call(MEMBER, "GET", "/rules/checks/switches").json()
    assert switches["mandatory_lock"] and switches["payer_adds"] and not switches["kept"]
    order = _order(rig)
    blocked = rig.call(MEMBER, "POST", f"/orders/{order}/status", {"to": "done"})
    assert blocked.status_code == 409 and "authorization" in blocked.text
    checks = rig.call(MEMBER, "GET", f"/orders/{order}/checks").json()["results"]
    assert {r["key"]: r["severity"] for r in checks}["authorization_present"] == "error"

    # The Studio writes the order check settings the order screens read.
    member = rig.call(
        MEMBER, "PUT", "/rules/checks/catalog/s2.hcpcs/setting", {"severity": "error"}
    )
    assert member.status_code == 403
    saved = rig.call(OWNER, "PUT", "/rules/checks/catalog/s2.hcpcs/setting", {"severity": "error"})
    assert saved.status_code == 200, saved.text
    settings = rig.call(MEMBER, "GET", "/orders/check-settings").json()
    assert any(
        s["status"] == "done" and any(c["key"] == "items_present" for c in s["checks"])
        for s in settings["settings"]
    )
    locked = rig.call(
        OWNER, "PUT", "/rules/checks/catalog/s5.auth_resolved/setting", {"severity": "warning"}
    )
    assert locked.status_code == 409
    catalog = rig.call(MEMBER, "GET", "/rules/checks/catalog?stage=2").json()
    hcpcs = next(c for c in catalog["checks"] if c["key"] == "s2.hcpcs")
    assert hcpcs["current"] == "error" and len(catalog["checks"]) == 16

    # The stage map and the effective configuration of the order.
    stages = rig.call(MEMBER, "GET", f"/rules/checks/orders/{order}/stages")
    assert stages.status_code == 200, stages.text
    assert [m["key"] for m in stages.json()["milestones"]] == [
        "intake_complete",
        "qualification_resolved",
        "fulfillment_complete",
        "billing_ready",
        "claim_paid",
    ]
    effective = rig.call(OWNER, "GET", f"/rules/checks/orders/{order}/effective")
    assert effective.status_code == 200, effective.text
    rows = {r["key"]: r for r in effective.json()["checks"]}
    assert rows["s5.auth_resolved"]["locked"] and rows["s5.auth_resolved"]["blocking"]
    assert rows["s2.hcpcs"]["source"] == "every order type"
    assert len(rows) == 140


@pytest.mark.isolation
def test_switching_the_lock_off_needs_the_approver_and_is_audited(rig: Rig) -> None:
    order = _order(rig)
    body = {"mandatory_lock": False, "payer_adds": True}
    assert rig.call(MEMBER, "PUT", "/rules/checks/switches", body).status_code == 403
    off = rig.call(OWNER, "PUT", "/rules/checks/switches", body)
    assert off.status_code == 200, off.text
    assert off.json()["kept"] and not off.json()["mandatory_lock"]
    checks = rig.call(MEMBER, "GET", f"/orders/{order}/checks").json()["results"]
    assert {r["key"]: r["severity"] for r in checks}["authorization_present"] == "information"
    # Switching it back on needs the preview's count.
    on = {"mandatory_lock": True, "payer_adds": True}
    assert rig.call(OWNER, "PUT", "/rules/checks/switches", on).status_code == 400
    preview = rig.call(OWNER, "POST", "/rules/checks/switches/preview", on).json()
    assert [a["order_id"] for a in preview["affected"]] == [order]
    again = rig.call(OWNER, "PUT", "/rules/checks/switches", on | {"previewed": 1})
    assert again.status_code == 200, again.text
    history = rig.call(MEMBER, "GET", "/rules/checks/history").json()["lines"]
    assert [line["action"] for line in history][:2] == ["switched", "switched"]
