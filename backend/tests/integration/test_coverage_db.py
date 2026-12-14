# pyright: reportPrivateUsage=false
"""Coverage's payers against PostgreSQL: t_0021 renames Intake's payer table with its key
and check and moves the payer type list to the owner "coverage"; payers round-trip through
the real store; and over HTTP a member may look but only an administrator may change a
payer. All names and numbers are invented."""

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

from connect.composition.coverage.wiring import payer_service
from connect.hosts.api.app import create_app
from connect.modules.coverage.domain.lists import KEYS, PAYER_DETAIL_LISTS
from connect.modules.coverage.domain.payers import Payer
from connect.platform.persistence import migrations
from connect.platform.persistence.engine import dispose_engine
from testsupport import (
    ROOT,
    DatabaseUrls,
    TenantDatabases,
    drop_database,
    recreate_database,
    with_database,
)

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 11, 26, tzinfo=UTC)
OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")

_NAMES = (
    # PostgreSQL 18 records NOT NULL as named constraints (contype n) that keep their old names.
    "SELECT conname FROM pg_constraint WHERE conrelid = to_regclass(:table) AND contype <> 'n'"
    " UNION SELECT indexname FROM pg_indexes WHERE tablename = :bare"
)


@pytest.mark.migration
def test_t_0021_renames_the_payers_and_moves_the_payer_type_list(
    database_urls: DatabaseUrls,
) -> None:
    name = f"{database_urls.prefix}_cov_t0021"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    try:
        migrations.upgrade("tenant", url, "t_0020")
        engine = create_engine(url, poolclass=pool.NullPool)
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO intake_payers (tenant_id, payer_id, name, aliases, appeal_days)"
                    " VALUES (:tenant, 'SHP01', 'Sample Health Plan', '[\"Sample Health\"]', 45)"
                ),
                {"tenant": TENANT},
            )
            for key in ("gender", "payer_type"):
                connection.execute(
                    text(
                        "INSERT INTO reference_lists (tenant_id, owner, key, options, updated_at)"
                        " VALUES (:tenant, 'intake', :key, CAST(:options AS jsonb), now())"
                    ),
                    {"tenant": TENANT, "key": key, "options": '[["X", "X", true]]'},
                )
        migrations.upgrade("tenant", url, "t_0021")
        with engine.connect() as connection:
            assert connection.execute(text("SELECT to_regclass('intake_payers')")).scalar() is None
            payer = connection.execute(
                text("SELECT payer_id, appeal_days, source, legacy_id FROM coverage_payers")
            ).one()
            assert tuple(payer) == ("SHP01", 45, "person", None)
            names = set(
                connection.execute(
                    text(_NAMES), {"table": "public.coverage_payers", "bare": "coverage_payers"}
                ).scalars()
            )
            assert names == {"coverage_payers_pkey", "coverage_payers_appeal_days"}
            rows = connection.execute(text("SELECT key, owner FROM reference_lists")).all()
            assert {str(key): str(owner) for key, owner in rows} == {
                "gender": "intake",
                "payer_type": "coverage",
            }
        # The check survives the rename.
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(text("UPDATE coverage_payers SET appeal_days = 0"))
        engine.dispose()
    finally:
        drop_database(database_urls.server, name)


def test_the_migration_moves_every_list_coverage_owns() -> None:
    versions = ROOT / "database" / "tenant" / "migrations" / "versions"
    body = "".join(
        (versions / name).read_text(encoding="utf-8")
        for name in ("20261126_t_0021_coverage_payers.py", "20261127_t_0023_coverage_records.py")
    )
    # The payer detail lists (t_0086) started in coverage, so there was nothing to move.
    for key in KEYS - {item.key for item in PAYER_DETAIL_LISTS}:
        assert f"'{key}'" in body or f'"{key}"' in body, key


@pytest.mark.isolation
async def test_payers_round_trip_through_the_real_store(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        service = payer_service(session)
        await service.add(
            TENANT, Payer("SHP01", "Sample Health Plan", ("Sample Health",), "availity")
        )
        await service.replace_all(
            TENANT,
            [
                Payer("SHP01", "Sample Health Plan", ("Sample Health",), phone="5550100500"),
                Payer("DEMO2", "Demo Medicare Advantage", medicare=True),
            ],
        )
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        service = payer_service(session)
        assert [p.payer_id for p in await service.all(TENANT)] == ["DEMO2", "SHP01"]
        found = await service.payer(TENANT, "SHP01")
        assert found is not None
        assert (found.aliases, found.phone, found.source, found.legacy_id) == (
            ("Sample Health",),
            "5550100500",
            "person",
            None,
        )
        page, total = await service.payers(TENANT, query="health")
        assert ([p.payer_id for p in page], total) == (["SHP01"], 1)
        await service.set_active(TENANT, "DEMO2", False)
        await session.commit()
        assert (await service.payers(TENANT))[1] == 1
        assert (await service.payers(TENANT, include_inactive=True))[1] == 2
    # The other organization's database holds nothing of it.
    async with tenant_dbs.session(OTHER) as session:
        assert await payer_service(session).all(OTHER) == []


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
            method, f"/api/v1/tenants/{TENANT}/coverage{path}", json=body, headers=headers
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
def test_a_member_looks_and_only_an_administrator_changes_a_payer(rig: Rig) -> None:
    # A business organization: coverage is not tied to an organization type.
    body = {"payer_id": "SHP01", "name": "Sample Health Plan"}
    refused = rig.call(MEMBER, "POST", "/payers", body)
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "permission_denied"
    added = rig.call(OWNER, "POST", "/payers", body)
    assert added.status_code == 200, added.text
    seen = rig.call(MEMBER, "GET", "/payers")
    assert seen.status_code == 200 and seen.json()["total"] == 1
    assert rig.call(MEMBER, "GET", "/payers/SHP01").status_code == 200
    assert rig.call(MEMBER, "POST", "/payers/SHP01/deactivate").status_code == 403
    assert rig.call(OWNER, "POST", "/payers/SHP01/deactivate").json()["active"] is False
    assert rig.call(MEMBER, "PUT", "/payers/SHP01", {"name": "X"}).status_code == 403
    # The whole list at once: administrators only, saved in the organization's database.
    whole = {"payers": [{**body, "active": False}, {"payer_id": "ZED01", "name": "Zed Plan"}]}
    assert rig.call(MEMBER, "PUT", "/payers", whole).status_code == 403
    saved = rig.call(OWNER, "PUT", "/payers", whole)
    assert saved.status_code == 200, saved.text
    assert [(p["payer_id"], p["active"]) for p in saved.json()["payers"]] == [
        ("SHP01", False),
        ("ZED01", True),
    ]
    assert rig.call(MEMBER, "GET", "/payers?inactive=true").json()["total"] == 2
