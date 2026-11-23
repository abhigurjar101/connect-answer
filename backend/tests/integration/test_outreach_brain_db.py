# pyright: reportPrivateUsage=false
"""Sam's Brain against PostgreSQL: facts and sources, the monthly limit that two requests
cannot both beat, forgetting a source, and one organization's database never holding
another's Brain."""

import json

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession
from test_outreach_send_db import NOW, OTHER, OWNER, TENANT, _sales, _tenants

from connect.modules.outreach.application.brain import BrainDesk
from connect.modules.outreach.domain.brain import LIMITS
from connect.modules.outreach.infrastructure.repository import (
    SqlAgentStore,
    SqlBrainStore,
    SqlStyleStore,
    SqlUsageStore,
)
from connect.modules.outreach.tests.fakes import FakeWriter
from connect.platform.common.errors import ConflictError
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]


def _desk(session: AsyncSession, writer: FakeWriter) -> BrainDesk:
    return BrainDesk(
        agents=SqlAgentStore(session),
        brain=SqlBrainStore(session),
        style=SqlStyleStore(session),
        usage=SqlUsageStore(session),
        writer=writer,
        pages=None,
        clock=lambda: NOW,
    )


FACTS = json.dumps(
    [
        {"kind": "about", "text": f"A fact number {number} about the business."}
        for number in range(5)
    ]
)


async def test_the_brain_works_against_the_real_database(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        await _sales(session).hire(OWNER, TENANT, business_name="Example Co")
        await session.commit()

        writer = FakeWriter(answers=[FACTS, "We deliver next day."])
        desk = _desk(session, writer)
        learned = await desk.learn(TENANT, source="typed", text="Some brochure text to learn from.")
        typed = await desk.add_fact(
            TENANT, kind="offer", text="Next-day delivery on orders before noon."
        )
        await session.commit()

        view = await desk.view(TENANT)
        assert len(view.facts) == 6 and view.enough
        assert view.left["learn"] == LIMITS["learn"] - 1
        assert [source.id for source in view.sources] == [learned.source.id]

        assert (await desk.ask(TENANT, "How fast is delivery?")).known
        await desk.save_style(TENANT, "Short sentences.")
        await session.commit()
        assert (await desk.view(TENANT)).style == "Short sentences."

    # Another organization's database holds none of it.
    async with tenant_dbs.session(OTHER) as other:
        assert await SqlBrainStore(other).facts(OTHER) == []
        assert await SqlBrainStore(other).facts(TENANT) == []
        assert await SqlStyleStore(other).get(TENANT) == ""
        assert await SqlUsageStore(other).count(TENANT, "2026-11", "learn") == 0
        for table in ("sales_brain_facts", "sales_brain_sources"):
            assert await other.scalar(text(f"SELECT count(*) FROM {table}")) == 0

    # Forgetting the source takes its facts with it and keeps the typed one.
    async with tenant_dbs.session(TENANT) as session:
        desk = _desk(session, FakeWriter())
        await desk.forget_source(TENANT, learned.source.id)
        await session.commit()
        assert [fact.id for fact in (await desk.view(TENANT)).facts] == [typed.id]


async def test_the_monthly_limit_is_counted_by_the_database(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        usage = SqlUsageStore(session)
        for _ in range(3):
            assert await usage.use(TENANT, "2026-11", "draft", 3)
        assert not await usage.use(TENANT, "2026-11", "draft", 3)
        assert await usage.count(TENANT, "2026-11", "draft") == 3
        # Another month and another kind start from zero.
        assert await usage.use(TENANT, "2026-12", "draft", 3)
        assert await usage.use(TENANT, "2026-11", "ask", 3)
        await session.commit()

    # Another organization's count is its own.
    async with tenant_dbs.session(OTHER) as other:
        assert await SqlUsageStore(other).use(OTHER, "2026-11", "draft", 3)
        await other.rollback()

    # A desk reads the same count: with the month's drafts used up, the next is refused.
    async with tenant_dbs.session(TENANT) as session:
        usage = SqlUsageStore(session)
        await _sales(session).hire(OWNER, TENANT, business_name="Example Co")
        desk = _desk(session, FakeWriter(answers=["unused"]))
        for number in range(5):
            await desk.add_fact(TENANT, kind="about", text=f"Fact {number} about the business.")
        for _ in range(LIMITS["draft"]):
            await usage.use(TENANT, "2026-11", "draft", LIMITS["draft"])
        with pytest.raises(ConflictError, match="AI drafts"):
            await desk.draft(TENANT, "")
