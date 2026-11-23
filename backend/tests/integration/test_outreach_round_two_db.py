# pyright: reportPrivateUsage=false
"""Round two against PostgreSQL: several emails and groups, lead filters, hot-lead
reminders, website reads, profiles, and weekly reports. Each store's own SQL, in the
organization's own database."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy.engine import Engine
from test_outreach_send_db import NOW, OTHER, OWNER, TENANT, _sales, _set_up, _tenants

from connect.modules.outreach.domain.crawl import Crawl, Profile, TeamMember
from connect.modules.outreach.domain.groups import SavedTemplate
from connect.modules.outreach.domain.lead import clean_lead
from connect.modules.outreach.domain.weekly import WeeklyReport, WeekNumbers
from connect.modules.outreach.infrastructure.repository import (
    SqlArchiveStore,
    SqlCrawlStore,
    SqlGroupStore,
    SqlLeadStore,
    SqlPageStore,
    SqlProfileStore,
    SqlReportStore,
    SqlSendStore,
    SqlTemplateStore,
)
from connect.modules.outreach.tests.fakes import FakeGoogle
from connect.platform.security.secrets import SecretBox, generate_key
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]


async def test_emails_groups_and_lead_filters(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        await _set_up(session, FakeGoogle(), SecretBox(generate_key()), leads=3)
        templates = SqlTemplateStore(session)
        groups = SqlGroupStore(session)
        leads = SqlLeadStore(session)

        # The email saved earlier is the default; another can become the default.
        [main] = await templates.all(TENANT)
        assert main.is_default
        other = SavedTemplate(
            id=uuid4(),
            tenant_id=TENANT,
            name="Dentists",
            subject="Hi",
            body="Hello",
            is_default=False,
            created_at=NOW,
            updated_at=NOW,
        )
        await templates.add(other)
        await templates.make_default(TENANT, other.id)
        await session.commit()
        assert [item.name for item in await templates.all(TENANT) if item.is_default] == [
            "Dentists"
        ]

        # Groups: members are added once, and only this organization's leads.
        desk = _sales(session)
        group = await desk.add_group(TENANT, name="Spring", template_id=main.id)
        ids = [
            lead.id for lead in await leads.list(TENANT, query="", status=None, limit=10, offset=0)
        ]
        assert await groups.add_members(TENANT, group.id, [*ids[:2], uuid4()], now=NOW) == 2
        assert await groups.add_members(TENANT, group.id, ids[:2], now=NOW) == 0
        await session.commit()
        assert (await groups.by_id(TENANT, group.id)).size == 2  # type: ignore[union-attr]
        assert set(await groups.templates_for(TENANT, ids)) == set(ids[:2])
        assert await leads.count(TENANT, query="", status=None, group_id=group.id) == 2
        assert await SqlSendStore(session).count_unsent(TENANT, group_id=group.id) == 2

        # Editing a lead, and the "needs details" filter.
        await desk.add_lead(
            TENANT, clean_lead(email="info@beta.test", first_name="", last_name="", company="")
        )
        await session.commit()
        assert [
            lead.email
            for lead in await leads.list(
                TENANT, query="", status=None, limit=10, offset=0, needs=True
            )
        ] == ["info@beta.test"]

    # Another organization's database holds none of it.
    async with tenant_dbs.session(OTHER) as other_session:
        assert await SqlTemplateStore(other_session).all(OTHER) == []
        assert await SqlGroupStore(other_session).all(OTHER) == []
        assert await SqlGroupStore(other_session).add_members(OTHER, group.id, ids, now=NOW) == 0
        await other_session.rollback()
    assert OWNER is not None


async def test_reads_profiles_and_weekly_reports(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        await _sales(session).hire(OWNER, TENANT, business_name="Example Co")
        await session.commit()

        crawls = SqlCrawlStore(session)
        crawl = Crawl(
            id=uuid4(),
            tenant_id=TENANT,
            url="https://example.test/",
            status="queued",
            pages_found=0,
            pages_read=0,
            facts_added=0,
            error="",
            created_at=NOW,
            started_at=None,
            finished_at=None,
        )
        await crawls.add(crawl)
        await session.commit()
        assert await crawls.claim(TENANT, crawl.id, now=NOW)
        assert not await crawls.claim(TENANT, crawl.id, now=NOW)
        await crawls.finish(TENANT, crawl.id, status="done", facts_added=4, error="", now=NOW)
        pages = SqlPageStore(session)
        await pages.save(TENANT, "https://example.test/", digest="a", title="Home", now=NOW)
        await pages.save(TENANT, "https://example.test/", digest="b", title="Home", now=NOW)
        profiles = SqlProfileStore(session)
        await profiles.save(
            TENANT,
            Profile(name="Example Co", owner=TeamMember(name="Pat Lee", role="Owner")),
            source_url="https://example.test/",
            now=NOW,
        )
        await session.commit()
        assert await pages.hash_of(TENANT, "https://example.test/") == "b"
        found = await profiles.get(TENANT)
        assert found is not None and found.owner == TeamMember(name="Pat Lee", role="Owner")
        assert [item.status for item in await crawls.recent(TENANT, limit=5)] == ["done"]

        # The weekly numbers run against the real tables, and a week is kept once.
        numbers, emails, kinds = await SqlReportStore(session).week(
            TENANT, NOW - timedelta(days=7), NOW + timedelta(days=1)
        )
        assert numbers.sent == 0 and emails == [] and kinds == {}
        archive = SqlArchiveStore(session)
        report = WeeklyReport(
            id=uuid4(),
            tenant_id=TENANT,
            period_start=NOW.date(),
            period_end=NOW.date() + timedelta(days=6),
            numbers=WeekNumbers(sent=5, replies=1),
            summary="A quiet week.",
        )
        assert await archive.add(report, now=NOW)
        assert not await archive.add(report, now=NOW)
        await session.commit()
        kept = await archive.for_week(TENANT, NOW.date())
        assert kept is not None and kept.numbers.sent == 5 and kept.summary == "A quiet week."
        await archive.mark_emailed(TENANT, kept.id, NOW)
        await session.commit()
        assert (await archive.get(TENANT, kept.id)).emailed_at is not None  # type: ignore[union-attr]

    async with tenant_dbs.session(OTHER) as other:
        assert await SqlArchiveStore(other).recent(OTHER, limit=5) == []
        assert await SqlProfileStore(other).get(TENANT) is None
        assert await SqlCrawlStore(other).recent(TENANT, limit=5) == []


async def test_a_read_that_stopped_saying_it_is_alive_is_given_up_on_in_minutes(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    from datetime import UTC, datetime

    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        await _sales(session).hire(OWNER, TENANT, business_name="Example Co")
        await session.commit()
        now = datetime.now(UTC)
        crawls = SqlCrawlStore(session)

        async def make(age_minutes: int) -> Crawl:
            crawl = Crawl(
                id=uuid4(),
                tenant_id=TENANT,
                url="https://example.test/",
                status="queued",
                pages_found=0,
                pages_read=0,
                facts_added=0,
                error="",
                created_at=now - timedelta(minutes=age_minutes),
                started_at=None,
                finished_at=None,
            )
            await crawls.add(crawl)
            assert await crawls.claim(TENANT, crawl.id, now=now - timedelta(minutes=age_minutes))
            return crawl

        # Alive a moment ago: it blocks a second read.
        fresh = await make(2)
        await crawls.heartbeat(TENANT, fresh.id, now=now)
        await session.commit()
        assert await crawls.active(TENANT) is not None
        # Said nothing for 20 minutes: no longer blocks, and the scheduler marks it failed.
        await crawls.heartbeat(TENANT, fresh.id, now=now - timedelta(minutes=20))
        await session.commit()
        assert await crawls.active(TENANT) is None
        assert await crawls.waiting(queued_before=now) == []
        await session.commit()
        assert [item.status for item in await crawls.recent(TENANT, limit=1)] == ["failed"]
