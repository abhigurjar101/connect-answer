"""Wave 3 knowledge storage against PostgreSQL: terms acceptances in the control plane
(`cp_0014`, one current per source), an organization source's governance and plan kept in
its own database (`t_0107`), a restricted or unreadable source left out of search, the
benchmark values kept per metric, a catalogue entry added in code gets its row, and an
LCD's articles found by their `related_lcds`. All data is invented."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, date, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.knowledge.application.benchmarks import BenchmarkService
from connect.modules.knowledge.application.library import LibraryService
from connect.modules.knowledge.application.search import PolicySearch
from connect.modules.knowledge.application.sources import OrgSourceService
from connect.modules.knowledge.domain.library import SOURCES, Item
from connect.modules.knowledge.domain.passages import SearchFilter
from connect.modules.knowledge.domain.sources import Governance, SourceDraft, Viewer
from connect.modules.knowledge.domain.terms import TermsAcceptance
from connect.modules.knowledge.infrastructure.benchmark_repository import SqlBenchmarkStore
from connect.modules.knowledge.infrastructure.library_repository import SqlLibraryStore
from connect.modules.knowledge.infrastructure.org_repository import SqlOrgStore
from connect.modules.knowledge.infrastructure.terms_repository import SqlTermsStore
from connect.modules.knowledge.tests.fakes import FakeEmbedder, FixedParser, MemorySnapshots
from connect.platform.persistence.databases import shared_engine
from connect.platform.tenancy.context import apply_session_context
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

TENANT = UUID("a7a7a7a7-0000-4000-8000-0000000000c1")
LEAD = UUID("a7a7a7a7-0000-4000-8000-0000000000a1")
NAMED = UUID("a7a7a7a7-0000-4000-8000-0000000000a2")
NOW = datetime(2026, 12, 7, 12, tzinfo=UTC)


def _tenant(admin_engine: Engine, tenant_dbs: TenantDatabases) -> None:
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                " updated_at, organization_type, lifecycle_status)"
                " VALUES (:id, 'W3l Co', 'w3l', false, :now, :now, 'business', 'onboarding')"
            ),
            {"id": TENANT, "now": NOW},
        )
    tenant_dbs.provision_all()


@asynccontextmanager
async def _session(url: str) -> AsyncGenerator[AsyncSession]:
    engine = shared_engine(url, null_pool=True)
    session = AsyncSession(engine, expire_on_commit=False)
    try:
        yield session
    finally:
        await session.close()
        await engine.dispose()


async def test_terms_acceptances_keep_one_current_per_source(
    database_urls: DatabaseUrls, clean_database: None
) -> None:
    async with _session(database_urls.app) as control:
        await apply_session_context(
            control, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        store = SqlTermsStore(control)
        first = TermsAcceptance(
            id=uuid4(),
            source_code="cms_lcd",
            kind="terms",
            accepted_by=LEAD,
            accepted_by_name="Pat Staff",
            accepted_at=NOW,
            terms_note="read the licence screen",
        )
        await store.add(first)
        await control.commit()
        # The context is transaction-local: a new transaction needs it again.
        await apply_session_context(
            control, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        assert await store.current("cms_lcd") == first
        with pytest.raises(IntegrityError):
            await store.add(replace(first, id=uuid4()))
        await control.rollback()


async def test_governance_plan_and_benchmarks_are_kept_in_the_organizations_database(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> None:
    _tenant(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as tenant:
        sources = OrgSourceService(SqlOrgStore(tenant), embedder=FakeEmbedder())
        made = await sources.add(
            TENANT,
            LEAD,
            SourceDraft(
                title="Gold plan PAP policy",
                kind="payer_policy",
                owner_user_id=LEAD,
                scope={"payers": ["example-health-plan"], "plans": ["Gold"]},
                text="Gold plan pays for a PAP device after a 90 day trial.",
                governance=Governance(
                    original_location="https://example.test/gold.pdf",
                    licence="payer contract",
                    visible_to=(f"user:{NAMED}",),
                ),
            ),
        )
        await sources.submit(TENANT, LEAD, made.id)
        await sources.approve(TENANT, LEAD, made.id)
        await tenant.commit()
        kept = await sources.existing(TENANT, made.id)
        assert kept.governance.original_location == "https://example.test/gold.pdf"
        assert kept.governance.visible_to == (f"user:{NAMED}",)
        search = PolicySearch(library=None, org=SqlOrgStore(tenant))
        named = await search.search(
            "trial", SearchFilter(plan="gold"), tenant_id=TENANT, viewer=Viewer(NAMED)
        )
        assert named.hits and named.hits[0].passage.plan == "gold"
        hidden = await search.search("trial", SearchFilter(), tenant_id=TENANT)
        assert hidden.hits == ()
        await sources.record_access(TENANT, LEAD, made.id, "inaccessible", "portal lapsed")
        await tenant.commit()
        gone = await search.search("trial", SearchFilter(), tenant_id=TENANT, viewer=Viewer(NAMED))
        assert gone.hits == ()
        assert [s.id for s in await sources.dependencies(TENANT)] == [made.id]

        benchmarks = BenchmarkService(SqlBenchmarkStore(tenant))
        for end, value in ((date(2026, 10, 31), 9.0), (date(2026, 11, 30), 7.5)):
            await benchmarks.record(
                TENANT,
                "denial_rate",
                period_start=end.replace(day=1),
                period_end=end,
                value=value,
                sample_size=100,
                by="intelligence",
            )
        await tenant.commit()
        row = next(r for r in await benchmarks.table(TENANT) if r.metric.key == "denial_rate")
        assert row.latest is not None and row.latest.value == 7.5


async def test_a_new_catalogue_entry_gets_its_row_and_articles_relate_to_lcds(
    database_urls: DatabaseUrls, clean_database: None
) -> None:
    async with _session(database_urls.platform_app) as platform:
        store = SqlLibraryStore(platform)
        await store.ensure_source(SOURCES["cms_dmepos_fee"])
        await store.ensure_source(SOURCES["cms_dmepos_fee"])  # once only
        await platform.commit()
        assert await store.source("cms_dmepos_fee") is not None
        article = Item(
            key="A90001",
            title="PAP billing article",
            text="Bill E0601 with KX.",
            body={"related_lcds": ["L90001"], "icd10": ["G47.33"]},
        )
        service = LibraryService(
            store,
            parsers={"cms_articles": FixedParser([article])},
            snapshots=MemorySnapshots(),
        )
        release = await service.load_file("cms_articles", b"a", "a.zip", by="s@example.test")
        await platform.commit()
        assert [i.key for i in await store.items_relating(release.id, "L90001")] == ["A90001"]
        assert await store.items_relating(release.id, "L00000") == []
