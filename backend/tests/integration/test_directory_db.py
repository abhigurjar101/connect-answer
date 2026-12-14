# pyright: reportPrivateUsage=false
"""The directory against PostgreSQL: t_0020 renames Intake's doctor and facility tables
with their keys, checks and indexes, and moves the directory's saved lists to the owner
"directory"; a person and a place round-trip through the real store; and over HTTP a
member may look but only an administrator may change an entry. All names and numbers are
invented."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.directory.wiring import directory_service
from connect.hosts.api.app import create_app
from connect.modules.directory.domain.entries import Person, Place
from connect.modules.directory.domain.lists import ADDED_KEYS, KEYS
from connect.modules.directory.infrastructure.repository import SqlDirectoryStore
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
DOCTOR = UUID("66666666-6666-4666-8666-666666666661")
FACILITY = UUID("66666666-6666-4666-8666-666666666662")

_NAMES = (
    # PostgreSQL 18 records NOT NULL as named constraints (contype n) that keep their old names.
    "SELECT conname FROM pg_constraint WHERE conrelid = to_regclass(:table) AND contype <> 'n'"
    " UNION SELECT indexname FROM pg_indexes WHERE tablename = :bare"
)


@pytest.mark.migration
def test_t_0020_renames_the_tables_and_moves_the_directory_lists(
    database_urls: DatabaseUrls,
) -> None:
    name = f"{database_urls.prefix}_dir_t0020"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    try:
        migrations.upgrade("tenant", url, "t_0019")
        engine = create_engine(url, poolclass=pool.NullPool)
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO intake_doctors (id, tenant_id, first_name, last_name, npi,"
                    " source, created_at, updated_at)"
                    " VALUES (:id, :tenant, 'Pat', 'Exampleson', '1999999984', 'intake',"
                    " now(), now())"
                ),
                {"id": DOCTOR, "tenant": TENANT},
            )
            connection.execute(
                text(
                    "INSERT INTO intake_facilities (id, tenant_id, name, source, created_at,"
                    " updated_at) VALUES (:id, :tenant, 'Sample Sleep Center', 'person',"
                    " now(), now())"
                ),
                {"id": FACILITY, "tenant": TENANT},
            )
            for key in ("gender", "speciality", "facility_type"):
                connection.execute(
                    text(
                        "INSERT INTO reference_lists (tenant_id, owner, key, options, updated_at)"
                        " VALUES (:tenant, 'intake', :key, CAST(:options AS jsonb), now())"
                    ),
                    {"tenant": TENANT, "key": key, "options": '[["X", "X", true]]'},
                )
        migrations.upgrade("tenant", url, "t_0020")
        with engine.connect() as connection:
            for old in ("intake_doctors", "intake_facilities"):
                assert (
                    connection.execute(text("SELECT to_regclass(:t)"), {"t": old}).scalar() is None
                )
            person = connection.execute(
                text("SELECT first_name, npi, source, legacy_id FROM directory_people")
            ).one()
            assert tuple(person) == ("Pat", "1999999984", "intake", None)
            place = connection.execute(text("SELECT name, legacy_id FROM directory_places")).one()
            assert tuple(place) == ("Sample Sleep Center", None)
            people_names = set(
                connection.execute(
                    text(_NAMES), {"table": "public.directory_people", "bare": "directory_people"}
                ).scalars()
            )
            assert people_names == {
                "directory_people_pkey",
                "directory_people_npi",
                "directory_people_source",
                "directory_people_npi_unique",
                "directory_people_name_idx",
                "directory_people_fax_idx",
                "directory_people_phone_idx",
            }
            place_names = set(
                connection.execute(
                    text(_NAMES), {"table": "public.directory_places", "bare": "directory_places"}
                ).scalars()
            )
            assert place_names == {
                "directory_places_pkey",
                "directory_places_npi",
                "directory_places_source",
                "directory_places_npi_unique",
                "directory_places_name_idx",
                "directory_places_fax_idx",
            }
            rows = connection.execute(text("SELECT key, owner FROM reference_lists")).all()
            owners = {str(key): str(owner) for key, owner in rows}
            assert owners == {
                "gender": "intake",
                "speciality": "directory",
                "facility_type": "directory",
            }
        # The checks survive the rename.
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(text("UPDATE directory_people SET npi = '123'"))
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(text("UPDATE directory_places SET source = 'robot'"))
        engine.dispose()
    finally:
        drop_database(database_urls.server, name)


def test_the_migration_moves_every_list_the_directory_owns() -> None:
    versions = ROOT / "database" / "tenant" / "migrations" / "versions"
    body = (versions / "20261126_t_0020_directory.py").read_text(encoding="utf-8")
    for key in KEYS - ADDED_KEYS:
        assert f"'{key}'" in body, key


@pytest.mark.isolation
async def test_a_person_and_a_place_round_trip_through_the_real_store(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        service = directory_service(session)
        pat = await service.add_person(
            TENANT,
            OWNER,
            Person(
                UUID(int=0), TENANT, "Pat", "Exampleson", NOW, NOW, npi="1999999984", state="TX"
            ),
        )
        center = Place(UUID(int=0), TENANT, "Sample Sleep Center", NOW, NOW, kind="SLEEP")
        center = await service.add_place(TENANT, OWNER, center)
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        service = directory_service(session)
        found = await service.person(TENANT, pat.id)
        assert found is not None
        assert (found.label, found.state, found.created_by, found.legacy_id) == (
            "Pat Exampleson (NPI 1999999984)",
            "TX",
            OWNER,
            None,
        )
        assert await service.place(TENANT, center.id) == center
        changed = await service.change_person(TENANT, OWNER, pat.id, replace(pat, city="Faketown"))
        assert changed.city == "Faketown"
        await service.set_place_active(TENANT, OWNER, center.id, False)
        await session.commit()
        assert (await service.places(TENANT))[1] == 0
        assert (await service.places(TENANT, include_inactive=True))[1] == 1
    # The other organization's database holds nothing of it.
    async with tenant_dbs.session(OTHER) as session:
        store = SqlDirectoryStore(session)
        assert await store.get_person(OTHER, pat.id) is None
        assert (await store.people(OTHER, include_inactive=True))[1] == 0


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
            method, f"/api/v1/tenants/{TENANT}/directory{path}", json=body, headers=headers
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
def test_a_member_looks_and_only_an_administrator_changes_an_entry(rig: Rig) -> None:
    body = {"first_name": "Pat", "last_name": "Exampleson", "npi": "1999999984"}
    refused = rig.call(MEMBER, "POST", "/people", body)
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "permission_denied"
    added = rig.call(OWNER, "POST", "/people", body)
    assert added.status_code == 200, added.text
    seen = rig.call(MEMBER, "GET", "/people")
    assert seen.status_code == 200 and seen.json()["total"] == 1
    person = added.json()["id"]
    assert rig.call(MEMBER, "POST", f"/people/{person}/deactivate").status_code == 403
    assert rig.call(OWNER, "POST", f"/people/{person}/deactivate").json()["active"] is False
    assert rig.call(MEMBER, "GET", "/places").status_code == 200
    assert rig.call(MEMBER, "POST", "/places", {"name": "Sample Sleep Center"}).status_code == 403
