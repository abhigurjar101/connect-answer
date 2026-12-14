# pyright: reportPrivateUsage=false
"""Rules against PostgreSQL: t_0028 renames Intake's rule sets, gives each its owner, kind,
scope and body, approves the newest version of each product and payer and retires the
older ones, with a history line each; Intake reads and saves its rules through its store
as before; the database refuses two approved versions of one scope from one day; and over
HTTP a member sees the rule sets but only an owner drafts and approves them. All names and
codes are invented."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.intake.wiring import intake_store
from connect.composition.rules.wiring import rule_service
from connect.hosts.api.app import create_app
from connect.modules.intake.domain.rules import Requirement, RuleSet
from connect.modules.rules.domain.rules import Actor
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

NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)
OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")
OLD = UUID("55555555-5555-4555-8555-555555555551")
NEW = UUID("55555555-5555-4555-8555-555555555552")
BASE = UUID("55555555-5555-4555-8555-555555555553")

_NAMES = (
    # PostgreSQL 18 records NOT NULL as named constraints (contype n) that keep their old names.
    "SELECT conname FROM pg_constraint WHERE conrelid = to_regclass(:table) AND contype <> 'n'"
    " UNION SELECT indexname FROM pg_indexes WHERE tablename = :bare"
)


@pytest.mark.migration
def test_t_0028_moves_the_rule_sets_to_rules(database_urls: DatabaseUrls) -> None:
    name = f"{database_urls.prefix}_rules_t0028"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    try:
        migrations.upgrade("tenant", url, "t_0027")
        engine = create_engine(url, poolclass=pool.NullPool)
        requirements = '[["document", "prescription", "A signed prescription", 0]]'
        with engine.begin() as connection:
            for row_id, source, payer, version in (
                (OLD, "client", "P1", 1),
                (NEW, "client", "P1", 2),
                (BASE, "medicare", "", 1),
            ):
                connection.execute(
                    text(
                        "INSERT INTO intake_rule_sets (id, tenant_id, source, hcpcs, payer_id,"
                        " version, name, requirements, created_at) VALUES (:id, :tenant,"
                        " :source, 'E0601', :payer, :version, 'CPAP', CAST(:req AS jsonb),"
                        " :at)"
                    ),
                    {
                        "id": row_id,
                        "tenant": TENANT,
                        "source": source,
                        "payer": payer,
                        "version": version,
                        "req": requirements,
                        "at": NOW,
                    },
                )
        migrations.upgrade("tenant", url, "t_0028")
        with engine.connect() as connection:
            assert (
                connection.execute(text("SELECT to_regclass('intake_rule_sets')")).scalar() is None
            )
            rows = {
                row.id: row
                for row in connection.execute(
                    text(
                        "SELECT id, owner, kind, scope, scope_key, version, state, body,"
                        " effective_from, source, approved_by, legacy_id FROM rules_rule_sets"
                    )
                )
            }
            new, old, base = rows[NEW], rows[OLD], rows[BASE]
            assert (new.owner, new.kind, new.state, new.source) == (
                "intake",
                "qualification_client",
                "approved",
                "person",
            )
            assert new.scope == {"item_code": "E0601", "payer_id": "P1"}
            assert new.scope_key == "item_code=E0601|payer_id=P1"
            assert new.body == {
                "requirements": [
                    {
                        "kind": "document",
                        "key": "prescription",
                        "label": "A signed prescription",
                        "days": 0,
                    }
                ]
            }
            assert new.effective_from == NOW.date() and new.approved_by is None
            assert old.state == "retired" and new.legacy_id is None
            assert (base.kind, base.scope, base.source, base.state) == (
                "qualification_base",
                {"item_code": "E0601"},
                "intake",
                "approved",
            )
            lines = connection.execute(
                text("SELECT action, count(*) FROM rules_rule_set_history GROUP BY action")
            ).all()
            assert [tuple(line) for line in lines] == [("moved", 3)]
            names = set(
                connection.execute(
                    text(_NAMES), {"table": "public.rules_rule_sets", "bare": "rules_rule_sets"}
                ).scalars()
            )
            assert {
                "rules_rule_sets_pkey",
                "rules_rule_sets_version_unique",
                "rules_rule_sets_current_idx",
                "rules_rule_sets_state",
            } <= names
            assert not any(n.startswith("intake_") for n in names)
            columns = set(
                connection.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns"
                        " WHERE table_name = 'rules_rule_sets'"
                    )
                ).scalars()
            )
            assert not {"hcpcs", "payer_id", "requirements"} & columns
        engine.dispose()
    finally:
        drop_database(database_urls.server, name)


@pytest.mark.isolation
async def test_intake_reads_and_saves_its_rules_through_the_rules_module(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    cpap = RuleSet(
        id=OLD,
        source="client",
        hcpcs="E0601",
        payer_id="",
        version=1,
        requirements=(Requirement("document", "prescription", "A signed prescription"),),
        name="CPAP",
    )
    async with tenant_dbs.session(TENANT) as session:
        store = intake_store(session)
        first = await store.save_rule_set(TENANT, cpap, by=OWNER)
        second = await store.save_rule_set(TENANT, cpap, by=OWNER)
        assert (first.version, second.version) == (1, 2)
        now = await store.rule_sets(TENANT)
        assert [(r.id, r.hcpcs, r.version, r.current) for r in now] == [
            (second.id, "E0601", 2, True)
        ]
        every = await store.rule_sets(TENANT, every_version=True)
        assert {(r.version, r.current) for r in every} == {(1, False), (2, True)}
        assert every[0].requirements == cpap.requirements
        rules = rule_service(session)
        draft = await rules.draft(
            TENANT,
            Actor.ai_employee("intake"),
            "intake",
            "qualification_client",
            {"item_code": "E0601"},
            {"requirements": [{"kind": "field", "key": "ahi", "label": "AHI", "days": 0}]},
        )
        # A proposed draft is not used until a person approves it.
        assert [r.version for r in await store.rule_sets(TENANT)] == [2]
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        # Two approved versions of one scope may not apply from the same day.
        day = await _effective(session, second.id)
        with pytest.raises(IntegrityError):
            await session.execute(
                text(
                    "UPDATE rules_rule_sets SET state = 'approved', approved_at = now(),"
                    " effective_from = :day WHERE id = :id"
                ),
                {"day": day, "id": draft.id},
            )
    async with tenant_dbs.session(OTHER) as session:
        assert await intake_store(session).rule_sets(OTHER) == []
        assert await rule_service(session).get(OTHER, draft.id) is None


async def _effective(session: Any, rule_set_id: UUID) -> Any:
    return (
        await session.execute(
            text("SELECT effective_from FROM rules_rule_sets WHERE id = :id"), {"id": rule_set_id}
        )
    ).scalar_one()


class Rig:
    def __init__(self, client: TestClient) -> None:
        self.client = client

    def call(self, who: UUID, method: str, path: str, body: Any = None) -> Any:
        headers = {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(who),
            "x-connect-dev-email": f"{who.hex[:12]}@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        }
        return self.client.request(
            method, f"/api/v1/tenants/{TENANT}/rules{path}", json=body, headers=headers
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


@pytest.mark.isolation
def test_a_member_sees_and_an_owner_drafts_and_approves(rig: Rig) -> None:
    body = {
        "owner": "orders",
        "kind": "payer_checks",
        "scope": {"payer_id": "P1"},
        "body": {"statuses": {"done": [{"key": "items_present", "severity": "error"}]}},
    }
    assert rig.call(MEMBER, "POST", "/rule-sets", body).status_code == 403
    made = rig.call(OWNER, "POST", "/rule-sets", body)
    assert made.status_code == 200, made.text
    path = f"/rule-sets/{made.json()['id']}"
    assert rig.call(MEMBER, "POST", f"{path}/approve", {}).status_code == 403
    approved = rig.call(OWNER, "POST", f"{path}/approve", {})
    assert approved.status_code == 200, approved.text
    assert approved.json()["approved_by"] == str(OWNER)
    seen = rig.call(MEMBER, "GET", "/rule-sets?owner=orders")
    assert seen.status_code == 200 and seen.json()["total"] == 1
    resolved = rig.call(MEMBER, "GET", "/resolve?owner=orders&kind=payer_checks&scope=payer_id=P1")
    assert resolved.json()["rule_set"]["version"] == 1
    assert rig.call(MEMBER, "GET", f"{path}/history").json()["lines"][-1]["action"] == "approved"
