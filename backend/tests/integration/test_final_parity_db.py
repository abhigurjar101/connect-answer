# pyright: reportPrivateUsage=false
"""The final parity round against PostgreSQL: CRM opportunities with stages, approval and
history; task comments sealed; check-ins and the map kept; and the work queue's comments,
buckets, queues, shifts and reminders. The database refuses changes to kept rows. All
names are invented."""

from datetime import UTC, datetime, time, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from test_crm_db import OWNER, _member
from test_outreach_send_db import TENANT, _tenants

from connect.composition.crm.wiring import CrmLocator, crm_opportunities, crm_with
from connect.composition.directory.wiring import directory_service
from connect.composition.workqueue.wiring import workqueue_organizer, workqueue_service
from connect.integrations.routing.fake import FakeGeocoder
from connect.modules.crm.application.opportunities import OpportunityInput
from connect.modules.directory.domain.entries import Place
from connect.modules.identity.application.api_accounts import ApiAccounts
from connect.modules.identity.infrastructure.api_account_store import SqlApiAccountStore
from connect.modules.reporting.application.ports import TrendPoint
from connect.modules.reporting.infrastructure.trends import SqlTrendStore
from connect.modules.tenants.application.audit_trail import AuditTrail, TrailQuery
from connect.modules.tenants.application.branding import OrganizationLook
from connect.modules.tenants.domain.branding import Branding
from connect.modules.tenants.infrastructure.audit_trail_repository import SqlAuditTrailStore
from connect.modules.tenants.infrastructure.branding_repository import (
    SqlBrandingStore,
    SqlLinkRegistry,
)
from connect.platform.common.errors import PermissionDeniedError, UnauthorizedError
from connect.platform.common.time import utcnow
from connect.platform.mobile.versions import AppVersionRule, SqlAppVersions, need
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.persistence.change_trail import acting, watch_changes
from connect.platform.persistence.databases import shared_engine
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

BOSS = UUID("55555555-5555-4555-8555-555555555555")
NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)


@pytest.mark.isolation
async def test_opportunities_comments_check_ins_and_the_map(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    await _member(tenant_dbs, OWNER)
    await _member(tenant_dbs, BOSS)
    async with tenant_dbs.session(TENANT) as session:
        clinic = await directory_service(session).add_place(
            TENANT,
            OWNER,
            Place(uuid4(), TENANT, "Fixture Clinic", NOW, NOW, line1="1 Test Way", city="Faketown"),
        )
        crm = crm_with(session)
        account = await crm.add_account(
            TENANT, OWNER, directory_kind="place", directory_id=clinic.id, owner_user_id=OWNER
        )
        deals = crm_opportunities(FakeGeocoder())(session, crm)
        found = await deals.add(
            TENANT,
            OWNER,
            account.account.id,
            OpportunityInput(name="Refit", amount="1200", competitors=["Other Co"]),
        )
        await deals.move(TENANT, OWNER, found.id, "propose")
        await deals.submit(TENANT, OWNER, found.id)
        with pytest.raises(PermissionDeniedError):
            await deals.decide(TENANT, OWNER, found.id, approve=True)
        approved = await deals.decide(TENANT, BOSS, found.id, approve=True)
        assert approved.approval == "approved"
        again = await deals.opportunity(TENANT, found.id)
        assert again.competitors == ("Other Co",) and str(again.amount) == "1200.00"
        history = await deals.history(TENANT, found.id)
        assert [c.action for c in history][::-1] == ["added", "moved", "submitted", "approved"]
        totals = {t.stage.key: t.count for t in await deals.pipeline(TENANT)}
        assert totals["propose"] == 1

        task = await crm.add_task(TENANT, OWNER, account.account.id, title="Bring samples")
        comment = await deals.comment(TENANT, OWNER, account.account.id, task, "Left a sample")
        assert [c.text for c in await deals.comments(TENANT, OWNER, account.account.id, task)] == [
            "Left a sample"
        ]

        plan = await crm.add_plan(
            TENANT, OWNER, rep_user_id=OWNER, day=utcnow().date() + timedelta(days=1)
        )
        stop = await crm.add_stop(
            TENANT, OWNER, plan.id, account_id=account.account.id, planned_at=time(9)
        )
        await deals.check_in(
            TENANT, OWNER, plan.id, stop.id, latitude=41.9, longitude=-87.6, accuracy_m=20
        )
        assert len(await deals.check_ins(TENANT, plan.id)) == 1

        locator = CrmLocator(session, FakeGeocoder())
        assert await locator.locate(TENANT, "place", clinic.id) is not None
        await deals.locate(TENANT, account.account.id)
        await deals.locate(TENANT, account.account.id)
        points, missing = await deals.map(TENANT)
        assert len(points) == 1 and missing == 0
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        sealed = await session.scalar(
            text("SELECT text_sealed FROM crm_task_comments WHERE id = :id"), {"id": comment.id}
        )
        assert sealed is not None and b"Left a sample" not in bytes(sealed)
        with pytest.raises(DBAPIError):
            await session.execute(text("DELETE FROM crm_opportunity_changes"))
        await session.rollback()


@pytest.mark.isolation
async def test_work_is_organized(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    await _member(tenant_dbs, OWNER)
    await _member(tenant_dbs, BOSS)
    async with tenant_dbs.session(TENANT) as session:
        organizer = workqueue_organizer(session)
        work = workqueue_service(session)
        queue = await organizer.save_queue(
            TENANT,
            OWNER,
            queue_id=None,
            key="fax-desk",
            name="Fax desk",
            rule="round_robin",
            manager_id=OWNER,
            active=True,
        )
        await organizer.save_shift(
            TENANT,
            OWNER,
            shift_id=None,
            queue_id=queue.id,
            name="All day",
            days=[0, 1, 2, 3, 4, 5, 6],
            starts="00:00",
            ends="23:59",
            time_zone="UTC",
            branch_id=None,
            members=[OWNER, BOSS],
            active=True,
        )
        first = await work.add_task(
            TENANT,
            OWNER,
            title="Read the fax",
            record_type="order",
            record_id=uuid4(),
            due_on=utcnow().date().isoformat(),
            bucket="queue:fax-desk",
        )
        assert first.assigned_to in (OWNER, BOSS)
        _handed, total = await organizer.assignments(TENANT, "fax-desk")
        assert total == 1
        await organizer.set_buckets(TENANT, OWNER, BOSS, ["queue:fax-desk", "record:order"])
        assert set(await organizer.buckets_of(TENANT, BOSS)) == {"queue:fax-desk", "record:order"}
        counts = await organizer.counts(TENANT, first.assigned_to or OWNER)
        assert counts.due_today == 1
        note = await work.add_note(
            TENANT, OWNER, record_type="order", record_id=uuid4(), text="Called the office"
        )
        await organizer.add_comment(TENANT, BOSS, note.id, "They will fax again")
        assert [c.text for c in await organizer.comments(TENANT, note.id)] == [
            "They will fax again"
        ]
        assert await organizer.send_reminders(TENANT) >= 1
        await session.commit()


@pytest.mark.isolation
async def test_branding_short_links_trends_and_app_versions(
    admin_engine: Engine,
    platform_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> None:
    _tenants(admin_engine, tenant_dbs)
    platform = AsyncSession(
        shared_engine(platform_engine.url.render_as_string(hide_password=False), null_pool=True),
        expire_on_commit=False,
    )
    try:
        registry = SqlLinkRegistry(platform)
        async with tenant_dbs.session(TENANT) as session:
            look = OrganizationLook(SqlBrandingStore(session), now=lambda: NOW)
            await look.save_branding(
                TENANT, OWNER, Branding(display_name="Fixture Supply", accent_color="#0b6bcb")
            )
            assert (await look.branding(TENANT)).accent_color == "#0b6bcb"
            link = await look.add_link(
                TENANT, OWNER, registry, target="/p/portal/x", label="Portal"
            )
            await platform.commit()
            assert await registry.owner(link.code) == TENANT
            assert await registry.claim(link.code, uuid4(), NOW) is False
            assert await look.follow(TENANT, link.code) == "/p/portal/x"
            assert (await look.links(TENANT))[0].uses == 1
            with pytest.raises(DBAPIError):
                async with session.begin_nested():
                    await session.execute(
                        text("UPDATE organization_short_links SET target = 'https://evil.test'")
                    )

            trends = SqlTrendStore(session)
            day = NOW.date()
            await trends.keep(TENANT, [TrendPoint("orders.by_status", day, "open", 3)])
            await trends.keep(TENANT, [TrendPoint("orders.by_status", day, "open", 4)])
            assert [p.value for p in await trends.series(TENANT, "orders.by_status", day)] == [4]
            await session.commit()

        versions = SqlAppVersions(platform)
        await versions.save(
            AppVersionRule("ios", minimum="1.2", latest="1.4"),
            by="staff@example.test",
            by_id=OWNER,
            now=NOW,
        )
        await platform.commit()
        assert need(await versions.rule("ios"), "1.1") == "required"
        assert await versions.rule("android") is None
        with pytest.raises(DBAPIError):
            await versions.save(
                AppVersionRule("ios", minimum="one", latest="1.4"), by="x", by_id=OWNER, now=NOW
            )
        await platform.rollback()
    finally:
        await platform.close()


@pytest.mark.isolation
async def test_change_trail_archive_and_integration_accounts(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    await _member(tenant_dbs, OWNER)
    async with tenant_dbs.session(TENANT) as session:
        watch_changes(session)
        acting("user", OWNER)
        clinic = await directory_service(session).add_place(
            TENANT, OWNER, Place(uuid4(), TENANT, "Trail Clinic", NOW, NOW, city="Faketown")
        )
        await session.flush()
        trail = AuditTrail(SqlAuditTrailStore(session), now=lambda: utcnow() + timedelta(days=400))
        rows, total = await trail.trail(TrailQuery(record_type="directory_places"))
        assert total >= 1 and rows[0].actor_id == OWNER and rows[0].action == "added"
        assert str(clinic.id) in {r.record_id for r in rows}
        with pytest.raises(DBAPIError):
            async with session.begin_nested():
                await session.execute(text("UPDATE record_changes SET action = 'removed'"))
        assert await trail.archive(TENANT) == 0  # kept forever by default
        await trail.save_keep_days(TENANT, OWNER, 365)
        assert await trail.archive(TENANT) >= 1
        archived, _ = await trail.trail(TrailQuery(record_type="directory_places", archived=True))
        assert archived

        accounts = ApiAccounts(SqlApiAccountStore(session), SqlAuditLog(session))
        account, secret = await accounts.add(TENANT, OWNER, name="Feed", scopes=["products.read"])
        value, _ = await accounts.issue_token(TENANT, account.client_id, secret)
        assert (
            await accounts.authenticate(TENANT, value, "products.read")
        ).account_id == account.id
        await accounts.revoke(TENANT, OWNER, account.id)
        with pytest.raises(UnauthorizedError):
            await accounts.authenticate(TENANT, value, "products.read")
        await session.commit()
