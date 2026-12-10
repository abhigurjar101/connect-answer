# pyright: reportPrivateUsage=false
"""Sam's living lists against PostgreSQL (t_0064): an import batch and its comparison are
kept and read back whole, every detail's source is kept, one organization per domain or
name, the re-import rules through the real stores, saved mappings, the daily address check,
do-not-contact on an organization or domain in the main sequence, and audit entries with no
lead details."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from test_outreach_campaigns_db import Clock, _campaigns
from test_outreach_send_db import OWNER, TENANT, _set_up, _tenants

from connect.modules.outreach.application.batches import BatchRecorder
from connect.modules.outreach.application.desk import SalesDesk
from connect.modules.outreach.application.imports import ImportDesk
from connect.modules.outreach.application.orgs import OrgDesk
from connect.modules.outreach.domain.orgs import Org, OrgKey
from connect.modules.outreach.infrastructure.campaign_repository import SqlCampaignStore
from connect.modules.outreach.infrastructure.files import read_table
from connect.modules.outreach.infrastructure.import_repository import (
    SqlDomainCheckStore,
    SqlImportStore,
    SqlOrgStore,
)
from connect.modules.outreach.infrastructure.repository import (
    SqlAgentStore,
    SqlFollowUpStore,
    SqlGroupStore,
    SqlLeadStore,
    SqlMailboxStore,
    SqlSendStore,
    SqlTemplateStore,
)
from connect.modules.outreach.tests.fakes import FakeGoogle
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.security.secrets import SecretBox, generate_key
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

NOW = datetime(2026, 12, 7, 14, 0, tzinfo=UTC)
HEADERS = "Name,Email,Title,Organization,How sure,Notes\n"
FIRST = (
    HEADERS
    + "Avery Abbot,avery@hospital-a.example.org,DME Director,Hospital A,verified,\n"
    + "Kim Ray,kim@hospital-a.example.org,COO,Hospital A,verified,\n"
    + "Casey Oakes,casey@hospital-c.example.org,VP Ops,Hospital C,verified,\n"
    + "Drew Vance,drew@hospital-d.example.org,Director,Hospital D,verified,\n"
)
REVISED = (
    HEADERS
    + "Avery Abbot,avery@hospital-a.example.org,VP DME,Hospital A,verified,\n"
    + "Kim Ray,kim@hospital-a.example.org,COO,Hospital A,verified,prefers mornings\n"
    + "Drew Vance,drew@hospital-d.example.org,Director,Hospital D,verified,\n"
    + "Harper Dalton,harper@hospital-h.example.org,COO,Hospital H,verified,\n"
)


def _orgs(session: AsyncSession, clock: Clock) -> OrgDesk:
    return OrgDesk(orgs=SqlOrgStore(session), clock=clock, audit=SqlAuditLog(session))


def _imports(session: AsyncSession, clock: Clock) -> ImportDesk:
    return ImportDesk(
        agents=SqlAgentStore(session),
        leads=SqlLeadStore(session),
        campaigns=SqlCampaignStore(session),
        imports=SqlImportStore(session),
        orgs=_orgs(session, clock),
        desk=_campaigns(session, clock),
        tables=read_table,
        clock=clock,
        audit=SqlAuditLog(session),
    )


async def test_a_revised_file_through_the_real_stores(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    clock = Clock()
    async with tenant_dbs.session(TENANT) as session:
        await _set_up(session, FakeGoogle(), SecretBox(generate_key()), leads=0)
        desk = _imports(session, clock)
        first = await desk.preview(
            TENANT,
            filename="weekly.csv",
            data=FIRST.encode(),
            by=OWNER.user_id,
            source_name="Weekly list",
        )
        await session.commit()
        # The comparison is read back whole from the database.
        again = await desk.batch(TENANT, first.id)
        assert again.diff == first.diff and again.counts["new"] == 4
        await desk.apply(TENANT, first.id, by=OWNER.user_id, groups=["new"], keys=[])
        await session.commit()
        leads = SqlLeadStore(session)
        drew = (
            await SqlCampaignStore(session).leads_by_email(TENANT, ["drew@hospital-d.example.org"])
        )["drew@hospital-d.example.org"]
        await leads.set_status(TENANT, drew.id, "unsubscribed", now=clock.now)
        await session.commit()

        revised = await desk.preview(
            TENANT,
            filename="weekly 2.csv",
            data=REVISED.encode(),
            by=OWNER.user_id,
            source_name="Weekly list",
        )
        await session.commit()
        kinds = {item.email: item.kind for item in revised.diff}
        assert kinds == {
            "avery@hospital-a.example.org": "conflict",
            "kim@hospital-a.example.org": "changed",
            "drew@hospital-d.example.org": "stopped",
            "harper@hospital-h.example.org": "new",
            "casey@hospital-c.example.org": "missing",
        }
        assert revised.profile_id is not None
        await desk.apply(
            TENANT,
            revised.id,
            by=OWNER.user_id,
            groups=["new", "changed", "conflict", "stopped", "missing"],
            keys=[],
        )
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        rows = (
            await session.execute(
                text("SELECT email, title, status, notes, org_id FROM sales_leads ORDER BY email")
            )
        ).all()
        assert [row.email for row in rows] == [
            "avery@hospital-a.example.org",
            "casey@hospital-c.example.org",
            "drew@hospital-d.example.org",
            "harper@hospital-h.example.org",
            "kim@hospital-a.example.org",
        ]
        by_email = {row.email: row for row in rows}
        assert by_email["avery@hospital-a.example.org"].title == "VP DME"
        assert by_email["kim@hospital-a.example.org"].notes == "prefers mornings"
        assert by_email["drew@hospital-d.example.org"].status == "unsubscribed"
        # Two people at one hospital share one organization.
        assert (
            by_email["avery@hospital-a.example.org"].org_id
            == by_email["kim@hospital-a.example.org"].org_id
        )
        assert (await session.execute(text("SELECT count(*) FROM sales_orgs"))).scalar() == 4
        batches = (
            await session.execute(
                text(
                    "SELECT origin, state, source_name FROM sales_import_batches"
                    " ORDER BY created_at"
                )
            )
        ).all()
        assert [tuple(row) for row in batches] == [
            ("imports", "applied", "Weekly list"),
            ("imports", "applied", "Weekly list"),
        ]
        titles = (
            (
                await session.execute(
                    text(
                        "SELECT s.source_value FROM sales_lead_sources s JOIN sales_leads l"
                        " ON l.id = s.lead_id WHERE l.email = 'avery@hospital-a.example.org'"
                        " AND s.field = 'title' ORDER BY s.created_at"
                    )
                )
            )
            .scalars()
            .all()
        )
        assert titles == ["DME Director", "VP DME"]
        assert (
            await session.execute(text("SELECT count(*) FROM sales_mapping_profiles"))
        ).scalar() == 1
        # Audit entries hold counts, never a name, an address or a file name.
        details = (
            (
                await session.execute(
                    text(
                        "SELECT detail::text FROM audit_entry"
                        " WHERE action LIKE 'outreach.imports.%'"
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(details) == 4
        joined = " ".join(details).lower()
        assert "@" not in joined and "hospital" not in joined and "weekly" not in joined


async def test_one_organization_per_domain_or_name(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    clock = Clock()
    async with tenant_dbs.session(TENANT) as session:
        orgs = _orgs(session, clock)
        keys = [
            OrgKey(domain="hospital-a.example.org", name_key="hospital a", name="Hospital A"),
            OrgKey(domain="", name_key="acme clinic", name="Acme Clinic"),
        ]
        first = await orgs.resolve(TENANT, keys)
        second = await orgs.resolve(TENANT, keys)
        assert {key: org.id for key, org in first.items()} == {
            key: org.id for key, org in second.items()
        }
        # Two imports at once: the second insert of the same key is ignored.
        await SqlOrgStore(session).add(
            [
                Org(
                    id=uuid4(),
                    tenant_id=TENANT,
                    name="Hospital A again",
                    name_key="hospital a",
                    domain="hospital-a.example.org",
                    do_not_contact=False,
                    created_at=clock.now,
                    updated_at=clock.now,
                )
            ]
        )
        await session.commit()
        assert (await session.execute(text("SELECT count(*) FROM sales_orgs"))).scalar() == 2
        for domain, name_key in (("hospital-a.example.org", "other"), ("", "acme clinic")):
            with pytest.raises(IntegrityError):
                await session.execute(
                    text(
                        "INSERT INTO sales_orgs (id, tenant_id, name, name_key, domain,"
                        " created_at, updated_at) VALUES (:id, :t, 'X', :k, :d, now(), now())"
                    ),
                    {"id": uuid4(), "t": TENANT, "k": name_key, "d": domain},
                )
            await session.rollback()
        # A name-only organization and a domain one may share a name.
        await session.execute(
            text(
                "INSERT INTO sales_orgs (id, tenant_id, name, name_key, domain, created_at,"
                " updated_at) VALUES (:id, :t, 'Acme', 'acme clinic', 'acme.example.org',"
                " now(), now())"
            ),
            {"id": uuid4(), "t": TENANT},
        )
        await session.commit()


async def test_leads_tab_imports_are_batches_and_blocks_reach_the_main_sequence(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    clock = Clock()
    async with tenant_dbs.session(TENANT) as session:
        await _set_up(session, FakeGoogle(), SecretBox(generate_key()), leads=0)
        recorder = BatchRecorder(
            imports=SqlImportStore(session), orgs=_orgs(session, clock), clock=clock
        )
        sales = SalesDesk(
            agents=SqlAgentStore(session),
            leads=SqlLeadStore(session),
            templates=SqlTemplateStore(session),
            mailboxes=SqlMailboxStore(session),
            follow_ups=SqlFollowUpStore(session),
            groups=SqlGroupStore(session),
            files=read_table,
            clock=clock,
            recorder=recorder,
        )
        result = await sales.import_leads(
            TENANT,
            "Email,First name,Company\n"
            "ann@hospital-a.example.org,Ann,Hospital A\n"
            "bo@hospital-b.example.org,Bo,Hospital B\n",
            by=OWNER.user_id,
        )
        assert result.added == 2
        await session.commit()
        [batch] = await SqlImportStore(session).batches(TENANT, limit=10)
        assert (batch.origin, batch.state, batch.counts["added"]) == ("leads", "applied", 2)
        sends = SqlSendStore(session)
        assert await sends.count_unsent(TENANT) == 2
        orgs = _orgs(session, clock)
        await orgs.set_domain(TENANT, "hospital-a.example.org", stop=True, by=OWNER.user_id)
        await session.commit()
        assert {lead.email for lead in await sends.unsent_leads(TENANT, limit=10)} == {
            "bo@hospital-b.example.org"
        }
        listed, _ = await orgs.list(TENANT, query="hospital b", limit=10, offset=0)
        await orgs.set_do_not_contact(TENANT, listed[0].id, stop=True, by=OWNER.user_id)
        await session.commit()
        assert await sends.count_unsent(TENANT) == 0
        await orgs.set_domain(TENANT, "hospital-a.example.org", stop=False, by=OWNER.user_id)
        await session.commit()
        assert await sends.count_unsent(TENANT) == 1

        checks = SqlDomainCheckStore(session)
        assert await checks.get(TENANT, "hospital-a.example.org", NOW.date()) is None
        await checks.save(TENANT, "hospital-a.example.org", NOW.date(), False)
        await checks.save(TENANT, "hospital-a.example.org", NOW.date(), True)
        await session.commit()
        assert await checks.get(TENANT, "hospital-a.example.org", NOW.date()) is False
