"""GF1 against PostgreSQL: t_0111 adds the payer class to payers and plans (empty, so every
payer keeps today's behavior); over HTTP a payer's class is set on its own route and kept by
a whole-list save; a plan's class wins over its payer's; a custom check scoped by payer class
applies only where the order's payer has that class, and two organizations that class the
same payer differently get different results. RMS Golden Rules 1 and 2 are expressed as
configuration (custom checks scoped by class), and Golden Rule 12 as two client qualification
sets scoped by class. All names, payers and codes are invented."""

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

NOW = datetime(2026, 12, 9, 9, 0, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")
CGM = "A9276"


@pytest.mark.migration
def test_t_0111_adds_an_empty_payer_class_to_payers_and_plans(
    database_urls: DatabaseUrls,
) -> None:
    name = f"{database_urls.prefix}_gf1_t0111"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    try:
        migrations.upgrade("tenant", url, "t_0110")
        migrations.upgrade("tenant", url, "t_0111")
        engine = create_engine(url, poolclass=pool.NullPool)
        with engine.connect() as connection:
            rows = connection.execute(
                text(
                    "SELECT table_name, is_nullable, column_default FROM information_schema.columns"
                    " WHERE column_name = 'payer_class' AND table_schema = 'public'"
                    " ORDER BY table_name"
                )
            ).all()
        engine.dispose()
        assert [(r[0], r[1]) for r in rows] == [
            ("coverage_payer_plans", "NO"),
            ("coverage_payers", "NO"),
        ]
        assert all("''" in str(r[2]) for r in rows)
    finally:
        drop_database(database_urls.server, name)


class Rig:
    def __init__(self, client: TestClient) -> None:
        self.client = client

    def call(
        self, who: UUID, method: str, path: str, body: Any = None, tenant: UUID = TENANT
    ) -> Any:
        headers = {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(who),
            "x-connect-dev-email": f"{who.hex[:12]}@example.test",
            "x-connect-dev-tenant-ids": f"{TENANT},{OTHER}",
        }
        return self.client.request(
            method, f"/api/v1/tenants/{tenant}{path}", json=body, headers=headers
        )

    def ok(self, who: UUID, method: str, path: str, body: Any = None, tenant: UUID = TENANT) -> Any:
        found = self.call(who, method, path, body, tenant)
        assert found.status_code in (200, 201), found.text
        return found.json()

    def payer(self, payer_id: str, payer_class: str, tenant: UUID = TENANT, **more: Any) -> Any:
        self.ok(
            OWNER,
            "POST",
            "/coverage/payers",
            {"payer_id": payer_id, "name": payer_id, **more},
            tenant,
        )
        return self.ok(
            OWNER, "PUT", f"/coverage/payers/{payer_id}/class", {"payer_class": payer_class}, tenant
        )

    def order(
        self, payer_id: str, quantity: int, tenant: UUID = TENANT, plan_number: str = ""
    ) -> str:
        person = {
            "first_name": "Testa",
            "last_name": "Sampleton",
            "dob": "1950-01-02",
            "address": "12 Example Street",
            "city": "Faketown",
            "state": "TX",
            "zip": "75001",
            "allow_duplicate": True,
        }
        contact = self.ok(MEMBER, "POST", "/contacts", person, tenant)["contact"]["id"]
        self.ok(
            MEMBER,
            "POST",
            "/coverage/policies",
            {
                "contact_id": contact,
                "level": "P",
                "payer_id": payer_id,
                "member_id": "1EG4TE5MK73",
                "plan_number": plan_number,
                "starts": "2026-01-01",
            },
            tenant,
        )
        body = {
            "contact_id": contact,
            "order_type": "CP",
            "self_pay": False,
            "items": [{"code": CGM, "quantity": quantity}],
        }
        return str(self.ok(MEMBER, "POST", "/orders", body, tenant)["id"])

    def custom(
        self, key: str, scope: dict[str, str], block: dict[str, Any], tenant: UUID = TENANT
    ) -> None:
        body = {
            "key": key,
            "label": key.replace("_", " "),
            "stage": 4,
            "severity": "error",
            "block": block,
        }
        made = self.ok(
            OWNER, "POST", "/rules/checks/custom", {"body": body, "scope": scope}, tenant
        )
        self.ok(OWNER, "POST", f"/rules/rule-sets/{made['id']}/approve", {}, tenant)

    def custom_results(self, order: str, tenant: UUID = TENANT) -> dict[str, dict[str, Any]]:
        results = self.ok(MEMBER, "GET", f"/orders/{order}/checks", None, tenant)["results"]
        return {r["key"]: r for r in results if r["key"].startswith("custom.")}


@pytest.fixture
def rig(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> Iterator[Rig]:
    with admin_engine.begin() as connection:
        for tenant, slug in ((TENANT, "example"), (OTHER, "other")):
            connection.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                    " updated_at, organization_type, lifecycle_status)"
                    " VALUES (:id, :slug, :slug, false, :now, :now, 'business', 'active')"
                ),
                {"id": tenant, "slug": slug, "now": NOW},
            )
    for tenant in (TENANT, OTHER):
        tenant_dbs.provision(tenant)
        tenant_dbs.set_role(tenant, OWNER, "owner")
        tenant_dbs.set_role(tenant, MEMBER, "member")
    dispose_engine()
    app = create_app(database_urls.settings(auth_dev_bypass=True))
    try:
        yield Rig(TestClient(app))
    finally:
        dispose_engine()


def _quantity(compare: str, value: int) -> dict[str, Any]:
    return {
        "type": "number_calc",
        "terms": ["order.item_quantity_total"],
        "calc": "sum",
        "compare": compare,
        "value": value,
    }


@pytest.mark.isolation
def test_a_payers_class_is_set_on_its_own_route_and_a_plans_class_wins(rig: Rig) -> None:
    # Derived from the record before any class is set, never from the name.
    added = rig.ok(
        OWNER, "POST", "/coverage/payers", {"payer_id": "ACME1", "name": "Acme", "medicare": True}
    )
    assert (added["payer_class"], added["payer_class_effective"], added["payer_class_from"]) == (
        "",
        "medicare",
        "derived",
    )
    assert (
        rig.call(
            MEMBER, "PUT", "/coverage/payers/ACME1/class", {"payer_class": "commercial"}
        ).status_code
        == 403
    )
    refused = rig.call(OWNER, "PUT", "/coverage/payers/ACME1/class", {"payer_class": "9 lives"})
    assert refused.status_code in (400, 422)
    saved = rig.ok(OWNER, "PUT", "/coverage/payers/ACME1/class", {"payer_class": "Commercial"})
    assert (saved["payer_class"], saved["payer_class_from"]) == ("commercial", "payer")
    # Saving the payer without its class keeps it.
    kept = rig.ok(OWNER, "PUT", "/coverage/payers/ACME1", {"name": "Acme Health", "medicare": True})
    assert kept["payer_class"] == "commercial"
    plan = rig.ok(
        OWNER,
        "POST",
        "/coverage/payers/ACME1/plans",
        {"kind": "plan", "code": "GOLD 1", "payer_class": "medicaid_replacement"},
    )
    assert plan["payer_class"] == "medicaid_replacement"
    # A custom check for the plan's class applies to an order on that plan only.
    rig.custom(
        "managed_medicaid_30_days", {"payer_class": "medicaid_replacement"}, _quantity("at_most", 1)
    )
    on_plan = rig.order("ACME1", 3, plan_number="gold1")
    off_plan = rig.order("ACME1", 3)
    assert rig.custom_results(on_plan)["custom.managed_medicaid_30_days"]["state"] == "failed"
    assert "custom.managed_medicaid_30_days" not in rig.custom_results(off_plan)


@pytest.mark.isolation
def test_golden_rules_1_and_2_are_custom_checks_scoped_by_class(rig: Rig) -> None:
    """GR1: 90-day CGM supplies for Medicare, Medicare replacement and commercial. GR2:
    30-day only for Medicaid and Medicaid replacement. Until the supply engine (GF5) reads
    durations, the quantity on the order stands for them: 3 boxes for 90 days, 1 for 30."""
    for code in ("medicare", "medicare_replacement", "commercial"):
        rig.custom(
            f"cgm_90_days_{code}", {"hcpcs": CGM, "payer_class": code}, _quantity("at_least", 3)
        )
    for code in ("medicaid", "medicaid_replacement"):
        rig.custom(
            f"cgm_30_days_{code}", {"hcpcs": CGM, "payer_class": code}, _quantity("at_most", 1)
        )
    rig.payer("ALPHA", "medicare_replacement")
    rig.payer("BETA", "medicaid")
    rig.ok(OWNER, "POST", "/coverage/payers", {"payer_id": "GAMMA", "name": "Gamma"})

    alpha = rig.custom_results(rig.order("ALPHA", 3))
    assert {k: r["state"] for k, r in alpha.items()} == {
        "custom.cgm_90_days_medicare_replacement": "passed"
    }
    beta = rig.custom_results(rig.order("BETA", 3))
    assert {k: r["state"] for k, r in beta.items()} == {"custom.cgm_30_days_medicaid": "failed"}
    # A payer with no class: each check naming a class needs a person, never a pass.
    gamma = rig.custom_results(rig.order("GAMMA", 1))
    assert len(gamma) == 5
    assert all(r["state"] == "failed" and "needs review" in r["detail"] for r in gamma.values())
    assert all("payer.class" in r["detail"] for r in gamma.values())


@pytest.mark.isolation
def test_two_organizations_classing_one_payer_differently_get_different_results(
    rig: Rig,
) -> None:
    for tenant, payer_class in ((TENANT, "medicare"), (OTHER, "medicaid")):
        rig.custom(
            "cgm_30_days",
            {"hcpcs": CGM, "payer_class": "medicaid"},
            _quantity("at_most", 1),
            tenant,
        )
        rig.payer("SHARED1", payer_class, tenant)
    mine = rig.custom_results(rig.order("SHARED1", 3), TENANT)
    theirs = rig.custom_results(rig.order("SHARED1", 3, tenant=OTHER), OTHER)
    assert mine == {}
    assert theirs["custom.cgm_30_days"]["state"] == "failed"
    # Neither sees the other's payers.
    assert (
        rig.call(OWNER, "GET", "/coverage/payers/SHARED1", tenant=TENANT).json()["payer_class"]
        == "medicare"
    )
    assert (
        rig.call(OWNER, "GET", "/coverage/payers/SHARED1", tenant=OTHER).json()["payer_class"]
        == "medicaid"
    )


@pytest.mark.isolation
def test_golden_rule_12_is_two_client_qualification_sets_scoped_by_class(rig: Rig) -> None:
    """GR12 as configuration: the client's qualification sets for a PAP code and the
    replacement order type, one for Medicare and one for Medicare replacement, each asking
    for the stated reason. The base rules are not scoped (Q10 is not decided)."""
    requirement = {
        "kind": "finding",
        "key": "replacement_reason",
        "label": "Broken beyond repair or motor life expectancy met",
    }
    for code in ("medicare", "medicare_replacement"):
        made = rig.ok(
            OWNER,
            "POST",
            "/rules/rule-sets/approved",
            {
                "owner": "intake",
                "kind": "qualification_client",
                "scope": {"item_code": "E0601", "payer_class": code},
                "body": {"requirements": [requirement], "order_types": ["replacement"]},
                "name": f"PAP replacement, {code}",
            },
        )
        assert made["scope"] == {"item_code": "E0601", "payer_class": code}
    refused = rig.call(
        OWNER,
        "POST",
        "/rules/rule-sets/approved",
        {
            "owner": "intake",
            "kind": "qualification_base",
            "scope": {"item_code": "E0601", "payer_class": "medicare"},
            "body": {"requirements": [requirement]},
        },
    )
    assert refused.status_code in (400, 422)
    current = rig.ok(MEMBER, "GET", "/rules/current?owner=intake&kind=qualification_client")[
        "rule_sets"
    ]
    assert sorted(s["scope"]["payer_class"] for s in current) == [
        "medicare",
        "medicare_replacement",
    ]
