# pyright: reportPrivateUsage=false
"""The lists of values against PostgreSQL: t_0018 moves Intake's saved lists to
`reference_lists` with the owner "intake", a saved list round-trips through the real
store, and over HTTP a member may look but only an administrator may change a list. All
lists and values are invented."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.reference.wiring import list_registry
from connect.hosts.api.app import create_app
from connect.modules.reference.application.lists import ReferenceLists
from connect.modules.reference.domain.lists import Option
from connect.modules.reference.infrastructure.repository import SqlListStore
from connect.platform.persistence import migrations
from connect.platform.persistence.engine import dispose_engine
from testsupport import (
    DatabaseUrls,
    TenantDatabases,
    drop_database,
    recreate_database,
    with_database,
)

pytestmark = [pytest.mark.integration, pytest.mark.migration]

NOW = datetime(2026, 11, 26, tzinfo=UTC)
OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")


def test_t_0018_renames_intake_lists_and_keeps_the_rows(database_urls: DatabaseUrls) -> None:
    name = f"{database_urls.prefix}_ref_t0018"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    try:
        migrations.upgrade("tenant", url, "t_0017")
        engine = create_engine(url, poolclass=pool.NullPool)
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO intake_lists (tenant_id, key, options, updated_at)"
                    " VALUES (:tenant, 'gender', CAST(:options AS jsonb), now())"
                ),
                {"tenant": TENANT, "options": '[["M", "Man", true]]'},
            )
        migrations.upgrade("tenant", url)
        with engine.connect() as connection:
            rows = connection.execute(
                text(
                    "SELECT tenant_id, owner, key, options, legacy_id, source FROM reference_lists"
                )
            ).all()
            assert [tuple(row) for row in rows] == [
                (TENANT, "intake", "gender", [["M", "Man", True]], None, None)
            ]
            assert (
                connection.execute(text("SELECT to_regclass('public.intake_lists')")).scalar()
                is None
            )
            key = connection.execute(
                text(
                    "SELECT array_agg(a.attname ORDER BY k.ord) FROM pg_constraint c"
                    " CROSS JOIN LATERAL unnest(c.conkey) WITH ORDINALITY AS k(attnum, ord)"
                    " JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum"
                    " WHERE c.conname = 'reference_lists_pkey'"
                )
            ).scalar()
            assert key == ["tenant_id", "owner", "key"]
            default = connection.execute(
                text(
                    "SELECT column_default FROM information_schema.columns"
                    " WHERE table_name = 'reference_lists' AND column_name = 'owner'"
                )
            ).scalar()
            assert default is None
        engine.dispose()
    finally:
        drop_database(database_urls.server, name)


async def test_a_saved_list_round_trips_through_the_real_store(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        lists = ReferenceLists(SqlListStore(session), list_registry())
        await lists.save(
            TENANT, "intake", "gender", [Option("M", "Man"), Option("F", "Woman", False)]
        )
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        lists = ReferenceLists(SqlListStore(session), list_registry())
        gender = await lists.one(TENANT, "intake", "gender")
        assert gender.changed
        assert gender.definition.options == (Option("M", "Man"), Option("F", "Woman", False))
        assert await lists.for_owner("intake").overrides(TENANT) == {
            "gender": (Option("M", "Man"), Option("F", "Woman", False))
        }
        await lists.reset(TENANT, "intake", "gender")
        await session.commit()
        assert not (await lists.one(TENANT, "intake", "gender")).changed
    # The other organization's database never held the list.
    async with tenant_dbs.session(OTHER) as session:
        assert await SqlListStore(session).saved(OTHER) == {}


class Rig:
    def __init__(self, client: TestClient) -> None:
        self.client = client

    def call(self, who: UUID, method: str, path: str = "", body: Any = None) -> Any:
        headers = {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(who),
            "x-connect-dev-email": f"{who.hex[:12]}@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        }
        return self.client.request(
            method,
            f"/api/v1/tenants/{TENANT}/reference/lists{path}",
            json=body,
            headers=headers,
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


def test_a_member_looks_and_only_an_administrator_changes_a_list(rig: Rig) -> None:
    body = {"options": [{"code": "M", "label": "Man"}]}
    refused = rig.call(MEMBER, "PUT", "/intake/gender", body)
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "permission_denied"
    saved = rig.call(OWNER, "PUT", "/intake/gender", body)
    assert saved.status_code == 200, saved.text
    seen = rig.call(MEMBER, "GET", "/intake/gender")
    assert seen.status_code == 200 and seen.json()["changed"] is True
    assert rig.call(MEMBER, "DELETE", "/intake/gender").status_code == 403
    every = rig.call(MEMBER, "GET", "?owner=intake")
    assert every.status_code == 200
    assert {item["owner"] for item in every.json()["lists"]} == {"intake"}
    reset = rig.call(OWNER, "DELETE", "/intake/gender")
    assert reset.status_code == 200 and reset.json()["changed"] is False
