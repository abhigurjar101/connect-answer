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


def test_emails_groups_and_lead_filters(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    with tenant_dbs.session(TENANT) as session:
        _set_up(session, FakeGoogle(), SecretBox(generate_key()), leads=3)
        templates = SqlTemplateStore(session)
        groups = SqlGroupStore(session)
        leads = SqlLeadStore(session)

        # The email saved earlier is the default; another can become the default.
        [main] = templates.all(TENANT)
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
        templates.add(other)
        templates.make_default(TENANT, other.id)
        session.commit()
        assert [item.name for item in templates.all(TENANT) if item.is_default] == ["Dentists"]

        # Groups: members are added once, and only this organization's leads.
        desk = _sales(session)
        group = desk.add_group(TENANT, name="Spring", template_id=main.id)
        ids = [lead.id for lead in leads.list(TENANT, query="", status=None, limit=10, offset=0)]
        assert groups.add_members(TENANT, group.id, [*ids[:2], uuid4()], now=NOW) == 2
        assert groups.add_members(TENANT, group.id, ids[:2], now=NOW) == 0
        session.commit()
        assert groups.by_id(TENANT, group.id).size == 2  # type: ignore[union-attr]
        assert set(groups.templates_for(TENANT, ids)) == set(ids[:2])
        assert leads.count(TENANT, query="", status=None, group_id=group.id) == 2
        assert SqlSendStore(session).count_unsent(TENANT, group_id=group.id) == 2

        # Editing a lead, and the "needs details" filter.
        desk.add_lead(
            TENANT, clean_lead(email="info@beta.test", first_name="", last_name="", company="")
        )
        session.commit()
        assert [
            lead.email
            for lead in leads.list(TENANT, query="", status=None, limit=10, offset=0, needs=True)
        ] == ["info@beta.test"]

    # Another organization's database holds none of it.
    with tenant_dbs.session(OTHER) as other_session:
        assert SqlTemplateStore(other_session).all(OTHER) == []
        assert SqlGroupStore(other_session).all(OTHER) == []
        assert SqlGroupStore(other_session).add_members(OTHER, group.id, ids, now=NOW) == 0
        other_session.rollback()
    assert OWNER is not None


def test_reads_profiles_and_weekly_reports(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    with tenant_dbs.session(TENANT) as session:
        _sales(session).hire(OWNER, TENANT, business_name="Example Co")
        session.commit()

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
        crawls.add(crawl)
        session.commit()
        assert crawls.claim(TENANT, crawl.id, now=NOW)
        assert not crawls.claim(TENANT, crawl.id, now=NOW)
        crawls.finish(TENANT, crawl.id, status="done", facts_added=4, error="", now=NOW)
        pages = SqlPageStore(session)
        pages.save(TENANT, "https://example.test/", digest="a", title="Home", now=NOW)
        pages.save(TENANT, "https://example.test/", digest="b", title="Home", now=NOW)
        profiles = SqlProfileStore(session)
        profiles.save(
            TENANT,
            Profile(name="Example Co", owner=TeamMember(name="Pat Lee", role="Owner")),
            source_url="https://example.test/",
            now=NOW,
        )
        session.commit()
        assert pages.hash_of(TENANT, "https://example.test/") == "b"
        found = profiles.get(TENANT)
        assert found is not None and found.owner == TeamMember(name="Pat Lee", role="Owner")
        assert [item.status for item in crawls.recent(TENANT, limit=5)] == ["done"]

        # The weekly numbers run against the real tables, and a week is kept once.
        numbers, emails, kinds = SqlReportStore(session).week(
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
        assert archive.add(report, now=NOW)
        assert not archive.add(report, now=NOW)
        session.commit()
        kept = archive.for_week(TENANT, NOW.date())
        assert kept is not None and kept.numbers.sent == 5 and kept.summary == "A quiet week."
        archive.mark_emailed(TENANT, kept.id, NOW)
        session.commit()
        assert archive.get(TENANT, kept.id).emailed_at is not None  # type: ignore[union-attr]

    with tenant_dbs.session(OTHER) as other:
        assert SqlArchiveStore(other).recent(OTHER, limit=5) == []
        assert SqlProfileStore(other).get(TENANT) is None
        assert SqlCrawlStore(other).recent(TENANT, limit=5) == []


def test_a_read_that_stopped_saying_it_is_alive_is_given_up_on_in_minutes(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    from datetime import UTC, datetime

    _tenants(admin_engine, tenant_dbs)
    with tenant_dbs.session(TENANT) as session:
        _sales(session).hire(OWNER, TENANT, business_name="Example Co")
        session.commit()
        now = datetime.now(UTC)
        crawls = SqlCrawlStore(session)

        def make(age_minutes: int) -> Crawl:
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
            crawls.add(crawl)
            assert crawls.claim(TENANT, crawl.id, now=now - timedelta(minutes=age_minutes))
            return crawl

        # Alive a moment ago: it blocks a second read.
        fresh = make(2)
        crawls.heartbeat(TENANT, fresh.id, now=now)
        session.commit()
        assert crawls.active(TENANT) is not None
        # Said nothing for 20 minutes: no longer blocks, and the scheduler marks it failed.
        crawls.heartbeat(TENANT, fresh.id, now=now - timedelta(minutes=20))
        session.commit()
        assert crawls.active(TENANT) is None
        assert crawls.waiting(queued_before=now) == []
        session.commit()
        assert [item.status for item in crawls.recent(TENANT, limit=1)] == ["failed"]
