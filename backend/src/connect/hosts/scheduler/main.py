"""Recurring jobs, on the platform-owned job store (blueprint 02 §2.4, decision D24)."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
from uuid import UUID

import structlog
from sqlalchemy import text

from connect.hosts.payments import build_payments
from connect.hosts.scheduler.alerts import run_alert_checks, sign_in_findings
from connect.hosts.scheduler.billing import run_charges
from connect.hosts.scheduler.outreach import (
    read_replies,
    run_crawls,
    send_outreach,
    send_summaries,
    write_weekly_reports,
)
from connect.modules.identity.infrastructure.retention import (
    purge_ended_sessions,
    unverified_signups,
)
from connect.modules.tenants.infrastructure.retention import remove_unverified_organizations
from connect.platform.common.time import utc_cutoff, utcnow
from connect.platform.config.settings import Settings, load_settings
from connect.platform.jobs import Job, JobScheduler, Misfire
from connect.platform.messaging.relay import purge_published
from connect.platform.observability.logging import configure_logging
from connect.platform.persistence.databases import get_databases, shared_engine
from connect.platform.persistence.engine import get_sessionmaker
from connect.platform.tenancy.context import apply_session_context, role_enforces_rls

log = structlog.get_logger()

_SESSION_RETENTION_DAYS = 30


async def purge_outbox(settings: Settings) -> int:
    session = get_sessionmaker(settings)()
    try:
        if not await role_enforces_rls(session):
            log.error("scheduler.rls_bypass")
            await session.rollback()
            return 0
        await apply_session_context(
            session,
            principal_kind="staff",
            tenant_id=None,
            tenant_ids=frozenset(),
        )
        removed = await purge_published(
            session,
            older_than=utc_cutoff(now=utcnow(), days=settings.outbox_retention_days),
        )
        await session.commit()
        log.info("outbox.purged", removed=removed)
        return removed
    except Exception:
        await session.rollback()
        log.exception("outbox.purge_failed")
        return 0
    finally:
        await session.close()


async def _tenants_with_databases(settings: Settings) -> list[UUID]:
    session = get_sessionmaker(settings)()
    try:
        await apply_session_context(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        found = await session.scalars(text("SELECT id FROM tenants WHERE status = 'active'"))
        return list(found)
    finally:
        await session.rollback()
        await session.close()


async def _codes(settings: Settings, tenant_ids: list[UUID]) -> dict[UUID, str]:
    registry = get_databases(settings).registry
    codes: dict[UUID, str] = {}
    for tenant_id in tenant_ids:
        try:
            codes[tenant_id] = (await registry.by_id(tenant_id)).code
        except Exception:
            log.warning("alerts.tenant_lookup_failed", tenant_id=str(tenant_id))
    return codes


async def purge_sessions(settings: Settings) -> int:
    """Delete sessions that ended more than `_SESSION_RETENTION_DAYS` ago, in each
    organization's own database (D30). One organization failing does not stop the rest."""
    databases = get_databases(settings)
    cutoff = utc_cutoff(now=utcnow(), days=_SESSION_RETENTION_DAYS)
    removed = 0
    for tenant_id in await _tenants_with_databases(settings):
        try:
            async with databases.tenant(tenant_id, role="worker", require_serving=False) as session:
                removed += await purge_ended_sessions(session, ended_before=cutoff)
                await session.commit()
        except Exception:
            log.exception("sessions.purge_failed", tenant_id=str(tenant_id))
    log.info("sessions.purged", removed=removed)
    return removed


async def purge_unverified_signups(settings: Settings) -> int:
    """Remove sign-ups that were never verified, with the organization they opened (D34).
    Neither has a database yet."""
    session = get_sessionmaker(settings)()
    try:
        if not await role_enforces_rls(session):
            log.error("scheduler.rls_bypass")
            await session.rollback()
            return 0
        await apply_session_context(
            session,
            principal_kind="staff",
            tenant_id=None,
            tenant_ids=frozenset(),
        )
        stale = await unverified_signups(
            session,
            created_before=utc_cutoff(now=utcnow(), days=settings.unverified_signup_days),
        )
        removed = await remove_unverified_organizations(session, stale)
        await session.commit()
        log.info("signups.purged", organizations=removed)
        return removed
    except Exception:
        await session.rollback()
        log.exception("signups.purge_failed")
        return 0
    finally:
        await session.close()


async def check_alerts(settings: Settings) -> int:
    """Look for things that are broken and keep the staff alerts in step. Returns how
    many alerts opened."""
    now = utcnow()
    tenants = await _tenants_with_databases(settings)
    codes = await _codes(settings, tenants)
    tenant_findings = await sign_in_findings(
        get_databases(settings),
        [(tenant_id, codes.get(tenant_id, "")) for tenant_id in tenants],
        now=now,
    )
    session = get_sessionmaker(settings)()
    try:
        outcome = await run_alert_checks(session, now=now, tenant_findings=tenant_findings)
        await session.commit()
        log.info("alerts.checked", opened=outcome.opened, resolved=outcome.resolved)
        return outcome.opened
    except Exception:
        await session.rollback()
        log.exception("alerts.check_failed")
        return 0
    finally:
        await session.close()


async def charge_subscriptions(settings: Settings) -> int:
    """Charge every subscription that is due. Returns how many were paid."""
    payments = build_payments(settings)
    if not payments.configured:
        log.info("billing.charges_skipped", reason="payments not configured")
        return 0
    session = get_sessionmaker(settings)()
    try:
        if not await role_enforces_rls(session):
            log.error("scheduler.rls_bypass")
            await session.rollback()
            return 0
        run = await run_charges(session, payments=payments, now=utcnow())
        await session.commit()
        log.info(
            "billing.charged",
            paid=run.paid,
            failed=run.failed,
            uncertain=run.uncertain,
            skipped=run.skipped,
        )
        return run.paid
    except Exception:
        await session.rollback()
        log.exception("billing.charge_run_failed")
        return 0
    finally:
        await session.close()


def scheduled_jobs(settings: Settings) -> list[Job]:
    """Every recurring job, by code. The store (platform database) keeps when each runs
    next; a missed slot is skipped, never fired in a burst after an outage (misfire SKIP)."""

    def job(code: str, module: str, every: timedelta, run: Callable[[], Awaitable[object]]) -> Job:
        return Job(code=code, module=module, every=every, run=run, misfire=Misfire.SKIP)

    return [
        job("check-alerts", "alerts", timedelta(minutes=5), lambda: check_alerts(settings)),
        job(
            "charge-subscriptions",
            "plans",
            timedelta(hours=1),
            lambda: charge_subscriptions(settings),
        ),
        job("send-outreach", "outreach", timedelta(minutes=5), lambda: send_outreach(settings)),
        job("read-replies", "outreach", timedelta(minutes=5), lambda: read_replies(settings)),
        job("send-summaries", "outreach", timedelta(minutes=30), lambda: send_summaries(settings)),
        job("run-crawls", "outreach", timedelta(minutes=5), lambda: run_crawls(settings)),
        job(
            "weekly-reports",
            "outreach",
            timedelta(minutes=30),
            lambda: write_weekly_reports(settings),
        ),
        job("purge-outbox", "messaging", timedelta(hours=24), lambda: purge_outbox(settings)),
        job("purge-sessions", "identity", timedelta(hours=24), lambda: purge_sessions(settings)),
        job(
            "purge-unverified-signups",
            "identity",
            timedelta(hours=24),
            lambda: purge_unverified_signups(settings),
        ),
    ]


def build_scheduler(settings: Settings) -> JobScheduler:
    """The platform-owned scheduler (blueprint 02 §2.4): schedules in the platform database,
    one leader at a time, every run recorded. Jobs run one after another, so a long pass
    never overlaps the next."""
    return JobScheduler(shared_engine(settings.platform_database_url), scheduled_jobs(settings))


async def run(settings: Settings) -> None:
    from connect.hosts.continuous_worker.main import shared_databases_ready
    from connect.platform.observability.health_server import start_health_server

    start_health_server(settings.health_port, lambda: shared_databases_ready(settings))
    await build_scheduler(settings).run_forever()


def main() -> None:
    settings = load_settings()
    configure_logging(settings)
    asyncio.run(run(settings))
