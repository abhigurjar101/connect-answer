"""Wave 3 against PostgreSQL: the list checks read the knowledge library's published WOPD and
prior authorization lists (the platform database) at the level the Check Studio keeps, off
until set; the payer prescription rules switch is off, needs the approver and the preview,
and is kept in `rules_feature_switches`; a diagnosis mapping needs a published article
release. All names and codes are invented or public code examples."""

from collections.abc import AsyncGenerator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.checks.lists import LibraryLists, OrderListChecks
from connect.hosts.api.app import create_app
from connect.modules.knowledge.application.library import LibraryService
from connect.modules.knowledge.domain.library import Item
from connect.modules.knowledge.infrastructure.library_repository import SqlLibraryStore
from connect.modules.knowledge.tests.fakes import FixedParser, MemorySnapshots
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.platform.persistence.databases import shared_engine
from connect.platform.persistence.engine import dispose_engine
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")


class Rig:
    def __init__(self, client: TestClient, urls: DatabaseUrls, tenants: TenantDatabases) -> None:
        self.client = client
        self.urls = urls
        self.tenants = tenants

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
        yield Rig(TestClient(app), database_urls, tenant_dbs)
    finally:
        dispose_engine()


@asynccontextmanager
async def _platform(urls: DatabaseUrls) -> AsyncGenerator[AsyncSession]:
    engine = shared_engine(urls.platform_app, null_pool=True)
    session = AsyncSession(engine, expire_on_commit=False)
    try:
        yield session
    finally:
        await session.close()
        await engine.dispose()


async def _publish(urls: DatabaseUrls, source: str, items: list[Item]) -> None:
    async with _platform(urls) as session:
        service = LibraryService(
            SqlLibraryStore(session),
            parsers={"cms_required_list": FixedParser(items)},
            snapshots=MemorySnapshots(),
        )
        release = await service.load_file(source, b"list", "list.csv", by="staff@example.test")
        await service.approve(release.id, by="lead@example.test", note="checked")
        await service.publish(release.id, by="lead@example.test")
        await session.commit()


def _order(rig: Rig) -> str:
    person = {"first_name": "Testa", "last_name": "Sampleton", "dob": "1950-01-02"}
    contact = rig.call(MEMBER, "POST", "/contacts", person)
    assert contact.status_code == 200, contact.text
    body = {
        "contact_id": contact.json()["contact"]["id"],
        "order_type": "CP",
        "self_pay": False,
        "items": [
            {"code": "E0601", "authorization_required": False},
            {"code": "K0856", "authorization_required": False},
        ],
    }
    added = rig.call(MEMBER, "POST", "/orders", body)
    assert added.status_code == 200, added.text
    return str(added.json()["id"])


async def test_list_checks_read_the_published_lists_at_the_level_set(rig: Rig) -> None:
    await _publish(
        rig.urls, "cms_wopd_list", [Item(key="E0601", title="CPAP device", hcpcs=("E0601",))]
    )
    await _publish(
        rig.urls, "cms_pa_list", [Item(key="K0856", title="Power wheelchair", hcpcs=("K0856",))]
    )
    order_id = UUID(_order(rig))

    def library() -> Any:
        return _platform(rig.urls)

    async with rig.tenants.session(TENANT) as session:
        order = await SqlOrderStore(session).get(TENANT, order_id)
        assert order is not None
        checks = OrderListChecks(session, LibraryLists(library))
        # Off for every organization until a person sets a level.
        assert await checks.results(order, "done") == ()

    listed = rig.call(MEMBER, "GET", "/rules/lists/checks")
    assert listed.status_code == 200, listed.text
    assert {c["key"]: c["level"] for c in listed.json()["checks"]} == {
        "wopd_list": "off",
        "pa_list": "off",
        "competitive_bidding_list": "off",
    }
    for key in ("wopd_list", "pa_list"):
        saved = rig.call(OWNER, "PUT", f"/rules/lists/checks/{key}", {"level": "warning"})
        assert saved.status_code == 200, saved.text
    refused = rig.call(OWNER, "PUT", "/rules/lists/checks/wopd_list", {"level": "error"})
    assert refused.status_code == 400

    async with rig.tenants.session(TENANT) as session:
        order = await SqlOrderStore(session).get(TENANT, order_id)
        assert order is not None
        found = {
            r.key: r
            for r in await OrderListChecks(session, LibraryLists(library)).results(order, "done")
        }
        assert found["list.wopd_list"].state == "failed"
        assert "E0601" in found["list.wopd_list"].detail
        assert found["list.wopd_list"].severity == "warning"
        assert found["list.pa_list"].state == "failed" and "K0856" in found["list.pa_list"].detail
        # Another move than completing the order runs none of them.
        assert await OrderListChecks(session, LibraryLists(library)).results(order, "on_hold") == ()


async def test_the_payer_prescription_rules_switch_needs_the_approver_and_a_preview(
    rig: Rig,
) -> None:
    preview = rig.call(OWNER, "POST", "/rules/lists/rx-switch/preview")
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["switch"]["on"] is False and body["sets"] == [] and body["open_cases"] == 0
    assert (
        rig.call(MEMBER, "PUT", "/rules/lists/rx-switch", {"on": True, "previewed": 0}).status_code
        == 403
    )
    assert rig.call(OWNER, "PUT", "/rules/lists/rx-switch", {"on": True}).status_code == 400
    saved = rig.call(OWNER, "PUT", "/rules/lists/rx-switch", {"on": True, "previewed": 0})
    assert saved.status_code == 200, saved.text and saved.json()["on"] is True
    async with rig.tenants.session(TENANT) as session:
        kept = (await session.execute(text('SELECT key, "on" FROM rules_feature_switches'))).all()
        assert [tuple(r) for r in kept] == [("rx_payer_rules", True)]
        audited = (
            await session.execute(
                text(
                    "SELECT count(*) FROM audit_entry"
                    " WHERE action = 'rules.checks.rx_payer_rules_switched'"
                )
            )
        ).scalar_one()
        assert audited == 1


async def test_a_diagnosis_mapping_needs_a_published_article_release(rig: Rig) -> None:
    refused = rig.call(
        OWNER, "POST", "/rules/lists/diagnosis-mappings/extract", {"hcpcs": ["E0601"]}
    )
    # The app's own platform database has no published article release.
    assert refused.status_code in (409, 503), refused.text
    listed = rig.call(MEMBER, "GET", "/rules/lists/diagnosis-mappings")
    assert listed.status_code == 200 and listed.json()["mappings"] == []
