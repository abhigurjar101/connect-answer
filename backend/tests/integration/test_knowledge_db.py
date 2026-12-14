"""The knowledge library against PostgreSQL: a release loaded into the platform database,
compared, approved, published (its passages searchable), rolled back; a weekly job's release
recorded once; an organization's own source in its own database, approved and searched beside
the library and never seen by another organization; a rule proposal tested on golden cases
and sent to `rules` as a draft through rules' own service; the library's updates marked read
per organization; and the impact read across organizations through rules' and orders' own
services. All policies, names and facts are invented."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.knowledge.wiring import KnowledgeRuleDrafts, TenantImpact
from connect.composition.rules.wiring import rule_service
from connect.modules.knowledge.application.assistant import PolicyRuleAssistant
from connect.modules.knowledge.application.library import LibraryService
from connect.modules.knowledge.application.search import PolicySearch
from connect.modules.knowledge.application.sources import LibraryUpdates, OrgSourceService
from connect.modules.knowledge.domain.library import Item
from connect.modules.knowledge.domain.passages import SearchFilter
from connect.modules.knowledge.domain.sources import SourceDraft
from connect.modules.knowledge.infrastructure.library_repository import SqlLibraryStore
from connect.modules.knowledge.infrastructure.org_repository import SqlOrgStore
from connect.modules.knowledge.tests.fakes import (
    FakeEmbedder,
    FakeReader,
    FixedParser,
    ListRanker,
    MemorySnapshots,
)
from connect.platform.persistence.databases import shared_engine
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

TENANT = UUID("e5e5e5e5-0000-4000-8000-0000000000c1")
OTHER = UUID("e5e5e5e5-0000-4000-8000-0000000000c2")
LEAD = UUID("e5e5e5e5-0000-4000-8000-0000000000a1")
NOW = datetime(2026, 12, 6, 12, tzinfo=UTC)
POLICY = (
    "A positive airway pressure device is covered when the apnea hypopnea index is at least 15"
    " events per hour."
)
FIRST = [
    Item(
        key="L90001",
        title="Positive airway pressure devices",
        text=POLICY,
        hcpcs=("E0601",),
        payer="medicare",
        jurisdiction="Jurisdiction A",
        effective_from=date(2026, 1, 1),
    )
]
SECOND = [
    *FIRST,
    Item(key="L90002", title="Oxygen equipment", text="Home oxygen is covered.", hcpcs=("E1390",)),
]
AHI = {
    "key": "ahi",
    "label": "AHI of at least 15",
    "fact": "ahi",
    "operator": "at_least",
    "value": 15,
    "quote": "apnea hypopnea index is at least 15 events per hour",
}


def _tenants(admin_engine: Engine, tenant_dbs: TenantDatabases) -> None:
    with admin_engine.begin() as connection:
        for tenant_id, slug in ((TENANT, "example"), (OTHER, "other")):
            connection.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                    " updated_at, organization_type, lifecycle_status)"
                    " VALUES (:id, :name, :slug, false, :now, :now, 'business', 'onboarding')"
                ),
                {"id": tenant_id, "name": f"{slug.title()} Co", "slug": slug, "now": NOW},
            )
    tenant_dbs.provision_all()


@asynccontextmanager
async def _platform(urls: DatabaseUrls) -> AsyncGenerator[AsyncSession]:
    engine = shared_engine(urls.platform_app, null_pool=True)
    session = AsyncSession(engine, expire_on_commit=False)
    try:
        yield session
    finally:
        await session.close()
        await engine.dispose()


def _library(session: AsyncSession, items: list[Item]) -> LibraryService:
    return LibraryService(
        SqlLibraryStore(session),
        parsers={"cms_lcd": FixedParser(items)},
        snapshots=MemorySnapshots(),
        embedder=FakeEmbedder(),
    )


async def test_a_release_is_compared_approved_published_searched_and_rolled_back(
    database_urls: DatabaseUrls, clean_database: None
) -> None:
    async with _platform(database_urls) as session:
        service = _library(session, FIRST)
        first = await service.load_file("cms_lcd", b"one", "lcd.zip", by="staff@example.test")
        await service.approve(first.id, by="lead@example.test", note="checked")
        await service.publish(first.id, by="lead@example.test")
        await session.commit()

        service = _library(session, SECOND)
        second = await service.load_file("cms_lcd", b"two", "lcd.zip", by="staff@example.test")
        _, change = await service.release(second.id)
        assert change is not None and change.diff.added == ("L90002",)
        await service.approve(second.id, by="lead@example.test", note="checked")
        published = await service.publish(second.id, by="lead@example.test")
        await session.commit()
        assert published.previous_id == first.id

        search = PolicySearch(
            library=SqlLibraryStore(session), embedder=FakeEmbedder(), public_ranker=ListRanker()
        )
        found = await search.search("oxygen", SearchFilter(hcpcs="E1390"))
        assert [h.passage.item_key for h in found.hits] == ["L90002"]
        assert found.vectors
        dated = await search.search(
            "apnea", SearchFilter(payer="medicare", date_of_service=date(2026, 3, 1))
        )
        assert [h.passage.item_key for h in dated.hits] == ["L90001"]

        restored = await service.roll_back("cms_lcd", by="lead@example.test", reason="bad file")
        await session.commit()
        assert restored.id == first.id
        again = await search.search("oxygen", SearchFilter())
        assert again.hits == ()
        items, total = await SqlLibraryStore(session).items(first.id, query="", limit=10, offset=0)
        assert total == 1 and items[0].hcpcs == ("E0601",)


async def test_a_weekly_job_release_is_recorded_once(
    database_urls: DatabaseUrls, clean_database: None
) -> None:
    codes = [Item(key="E0601", title="Cpap device", hcpcs=("E0601",))]
    async with _platform(database_urls) as session:
        service = _library(session, [])
        recorded = await service.record_job_release(
            "cms_hcpcs",
            codes,
            job="refresh-hcpcs-codes",
            version="2026-10-01",
            effective_from=date(2026, 10, 1),
            file_name="october-2026.zip",
        )
        await session.commit()
        assert recorded is not None and recorded.state == "published"
        assert (
            await service.record_job_release(
                "cms_hcpcs",
                codes,
                job="refresh-hcpcs-codes",
                version="2026-10-01",
                effective_from=date(2026, 10, 1),
                file_name="october-2026.zip",
            )
            is None
        )


async def test_an_organizations_source_and_proposal_stay_its_own(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with _platform(database_urls) as platform:
        service = _library(platform, FIRST)
        release = await service.load_file("cms_lcd", b"one", "lcd.zip", by="staff@example.test")
        await service.approve(release.id, by="lead@example.test", note="")
        await service.publish(release.id, by="lead@example.test")
        await platform.commit()

        async with tenant_dbs.session(TENANT) as tenant:
            sources = OrgSourceService(SqlOrgStore(tenant), embedder=FakeEmbedder())
            source = await sources.add(
                TENANT,
                LEAD,
                SourceDraft(
                    title="Example Health Plan PAP policy",
                    kind="payer_policy",
                    scope={"payers": ["example-health-plan"], "hcpcs": ["E0601"]},
                    text="Example Health Plan pays for a PAP device after a 90 day trial.",
                ),
            )
            await sources.submit(TENANT, LEAD, source.id)
            await sources.approve(TENANT, LEAD, source.id, note="matches the contract")
            await tenant.commit()
            assert [h.action for h in await sources.history(TENANT, source.id)] == [
                "registered",
                "sent for review",
                "approved",
            ]

            search = PolicySearch(library=SqlLibraryStore(platform), org=SqlOrgStore(tenant))
            mine = await search.search("trial device", SearchFilter(), tenant_id=TENANT)
            assert {h.passage.scope for h in mine.hits} == {"organization", "public"}

            assistant = PolicyRuleAssistant(
                SqlOrgStore(tenant),
                library=SqlLibraryStore(platform),
                reader=FakeReader([AHI]),
                rules=KnowledgeRuleDrafts(tenant),
            )
            proposal = await assistant.propose_from_library(
                TENANT, LEAD, release.id, "L90001", {"payer_id": "medicare", "hcpcs": "E0601"}
            )
            await assistant.add_case(
                TENANT, LEAD, name="Qualifies", facts={"ahi": 22}, expected="pass"
            )
            await assistant.add_case(TENANT, LEAD, name="Mild", facts={"ahi": 6}, expected="fail")
            tested = await assistant.run_regression(TENANT, proposal.id)
            assert tested.regression is not None and tested.regression.passed
            sent = await assistant.submit(TENANT, LEAD, proposal.id)
            await tenant.commit()
            assert sent.rule_set_id is not None
            drafted = await rule_service(tenant).existing(TENANT, sent.rule_set_id)
            assert drafted.state == "draft"
            assert (drafted.owner, drafted.kind) == ("knowledge", "policy_checks")
            assert drafted.body["requirements"][0]["quote"] == AHI["quote"]

            updates = LibraryUpdates(SqlLibraryStore(platform), SqlOrgStore(tenant))
            rows, total, unread = await updates.page(TENANT)
            assert total == 1 and unread == 1
            await updates.mark_read(TENANT, rows[0].change.id, LEAD)
            await tenant.commit()
            assert (await updates.page(TENANT))[2] == 0

        async with tenant_dbs.session(OTHER) as other:
            theirs = PolicySearch(library=SqlLibraryStore(platform), org=SqlOrgStore(other))
            found = await theirs.search("trial device", SearchFilter(), tenant_id=OTHER)
            assert {h.passage.scope for h in found.hits} == {"public"}
            assert (await SqlOrgStore(other).proposals(OTHER, state="", limit=10, offset=0))[1] == 0
            assert (
                await LibraryUpdates(SqlLibraryStore(platform), SqlOrgStore(other)).page(OTHER)
            )[2] == 1

    impact = await TenantImpact(database_urls.settings()).assess(["E0601"], ["L90001"])
    assert all(o.error == "" for o in impact)
