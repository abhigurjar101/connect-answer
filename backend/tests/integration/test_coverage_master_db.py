# pyright: reportPrivateUsage=false
"""Payer and plan master data against PostgreSQL (t_0107): a payer's end date and history
round-trip through the real stores, history is only added to, administrators and networks are
unique by name, one id of one system names one record, and over HTTP the history, plan
parties, source ids and directory work against the organization's own database. All names and
numbers are invented."""

from collections.abc import Generator, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import DBAPIError, IntegrityError
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.coverage.wiring import payer_service
from connect.hosts.api.app import create_app
from connect.modules.coverage.application.master import HistoryRecorder, SourceIdService
from connect.modules.coverage.domain.payers import Payer
from connect.modules.coverage.infrastructure.master_repository import (
    SqlHistoryStore,
    SqlSourceIdStore,
)
from connect.modules.coverage.infrastructure.repository import SqlPayerStore
from connect.platform.persistence.engine import dispose_engine
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 12, 7, tzinfo=UTC)
OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")


@contextmanager
def _connection(tenant_dbs: TenantDatabases) -> Generator[Connection]:
    engine = create_engine(tenant_dbs.url(TENANT, admin=True), poolclass=pool.NullPool)
    try:
        with engine.begin() as connection:
            yield connection
    finally:
        engine.dispose()


@pytest.mark.isolation
async def test_a_payer_end_date_and_history_round_trip(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        service = payer_service(session)
        await service.add(TENANT, Payer("SHP01", "Sample Health Plan"), by=OWNER)
        await service.set_end_date(TENANT, "SHP01", date(2027, 1, 31), by=OWNER, note="ends")
        await service.change(TENANT, "SHP01", Payer("SHP01", "Sample Health West"), by=OWNER)
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        found = await payer_service(session).payer(TENANT, "SHP01")
        assert found is not None and found.end_date == date(2027, 1, 31)
        lines = await HistoryRecorder(SqlHistoryStore(session)).of(TENANT, "payer", "SHP01")
        assert [x.action for x in lines] == ["changed", "ended", "added"]
        assert lines[0].by == OWNER
        assert ("name", "Sample Health Plan", "Sample Health West") in [
            (c.field, c.before, c.after) for c in lines[0].changes
        ]
    # History is only added to.
    with _connection(tenant_dbs) as connection:
        with pytest.raises(DBAPIError), connection.begin_nested():
            connection.execute(text("UPDATE coverage_master_history SET note = 'x'"))
        with pytest.raises(DBAPIError), connection.begin_nested():
            connection.execute(text("DELETE FROM coverage_master_history"))
    # The other organization's database holds none of it.
    async with tenant_dbs.session(OTHER) as session:
        assert await HistoryRecorder(SqlHistoryStore(session)).of(OTHER, "payer", "SHP01") == []


@pytest.mark.isolation
async def test_one_id_of_one_system_names_one_record(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        await payer_service(session).add(TENANT, Payer("SHP01", "Sample Health Plan"))
        ids = SourceIdService(SqlSourceIdStore(session), payers=SqlPayerStore(session))
        added = await ids.add(
            TENANT, OWNER, entity_kind="payer", entity_key="SHP01", system="legacy", source_id="17"
        )
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        ids = SourceIdService(SqlSourceIdStore(session), payers=SqlPayerStore(session))
        assert await ids.resolve(TENANT, "payer", "legacy", "17") == "SHP01"
        await ids.switch_off(TENANT, OWNER, added.id)
        await session.commit()
    with _connection(tenant_dbs) as connection:
        insert = text(
            "INSERT INTO coverage_source_ids (id, tenant_id, entity_kind, entity_key, system,"
            " source_id, created_at, updated_at) VALUES (:id, :tenant, 'payer', :key, 'legacy',"
            " '18', now(), now())"
        )
        connection.execute(insert, {"id": uuid4(), "tenant": TENANT, "key": "SHP01"})
        with pytest.raises(IntegrityError), connection.begin_nested():
            connection.execute(insert, {"id": uuid4(), "tenant": TENANT, "key": "SHP02"})
        with pytest.raises(IntegrityError), connection.begin_nested():
            connection.execute(
                text(
                    "INSERT INTO coverage_plan_parties (id, tenant_id, kind, name,"
                    " created_at, updated_at) VALUES (:id, :tenant, 'carrier', 'X', now(),"
                    " now())"
                ),
                {"id": uuid4(), "tenant": TENANT},
            )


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
def test_master_data_over_http_against_the_organizations_database(rig: Rig) -> None:
    added = rig.call(
        OWNER,
        "POST",
        "/payers",
        {"payer_id": "SHP01", "name": "Sample Health Plan", "details": {"portal_type": "Web"}},
    )
    assert added.status_code == 200, added.text
    ended = rig.call(OWNER, "PUT", "/payers/SHP01/end-date", {"end_date": "2027-01-31"})
    assert ended.status_code == 200, ended.text
    admin = rig.call(OWNER, "POST", "/plan-parties", {"kind": "administrator", "name": "Acme"})
    assert admin.status_code == 201, admin.text
    plan = rig.call(
        OWNER,
        "POST",
        "/payers/SHP01/plans",
        {"kind": "plan", "code": "GOLD", "administrator_id": admin.json()["id"]},
    )
    assert plan.status_code == 201, plan.text
    assert plan.json()["administrator_id"] == admin.json()["id"]
    mapped = rig.call(
        OWNER,
        "POST",
        "/source-ids",
        {"entity_kind": "payer", "entity_key": "SHP01", "system": "legacy", "source_id": "17"},
    )
    assert mapped.status_code == 201, mapped.text
    # A member looks; only an administrator changes.
    history = rig.call(MEMBER, "GET", "/payers/SHP01/history")
    assert history.status_code == 200, history.text
    assert [x["action"] for x in history.json()["lines"]] == ["added", "ended", "added"]
    directory = rig.call(MEMBER, "GET", "/payer-directory").json()
    assert directory["entries"][0]["end_date"] == "2027-01-31"
    assert directory["entries"][0]["source_ids"][0]["source_id"] == "17"
    refused = rig.call(MEMBER, "POST", "/plan-parties", {"kind": "network", "name": "N"})
    assert refused.status_code == 403
