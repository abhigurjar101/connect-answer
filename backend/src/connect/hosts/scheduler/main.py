"""Periodic jobs. Render runs this as its own process. There is no workflow engine."""

import structlog
from apscheduler.schedulers.blocking import BlockingScheduler

from connect.hosts.payments import build_payments
from connect.hosts.scheduler.alerts import run_alert_checks
from connect.hosts.scheduler.billing import run_charges
from connect.hosts.scheduler.outreach import (
    read_replies,
    run_crawls,
    send_outreach,
    send_summaries,
    write_weekly_reports,
)
from connect.modules.identity.infrastructure.retention import (
    delete_users,
    purge_ended_sessions,
    unverified_users,
)
from connect.modules.tenants.infrastructure.retention import remove_unverified_organizations
from connect.platform.common.time import utc_cutoff, utcnow
from connect.platform.config.settings import Settings, load_settings
from connect.platform.messaging.relay import purge_published
from connect.platform.observability.logging import configure_logging
from connect.platform.persistence.engine import get_sessionmaker
from connect.platform.tenancy.context import apply_session_context, role_enforces_rls

log = structlog.get_logger()

_SESSION_RETENTION_DAYS = 30


def purge_outbox(settings: Settings) -> int:
    session = get_sessionmaker(settings)()
    try:
        if not role_enforces_rls(session):
            log.error("scheduler.rls_bypass")
            session.rollback()
            return 0
        apply_session_context(
            session,
            principal_kind="staff",
            tenant_id=None,
            tenant_ids=frozenset(),
        )
        removed = purge_published(
            session,
            older_than=utc_cutoff(now=utcnow(), days=settings.outbox_retention_days),
        )
        session.commit()
        log.info("outbox.purged", removed=removed)
        return removed
    except Exception:
        session.rollback()
        log.exception("outbox.purge_failed")
        return 0
    finally:
        session.close()


def purge_sessions(settings: Settings) -> int:
    """Delete sessions that ended more than `_SESSION_RETENTION_DAYS` ago."""
    session = get_sessionmaker(settings)()
    try:
        removed = purge_ended_sessions(
            session,
            ended_before=utc_cutoff(now=utcnow(), days=_SESSION_RETENTION_DAYS),
        )
        session.commit()
        log.info("sessions.purged", removed=removed)
        return removed
    except Exception:
        session.rollback()
        log.exception("sessions.purge_failed")
        return 0
    finally:
        session.close()


def purge_unverified_signups(settings: Settings) -> int:
    """Remove people who registered and never verified, with the organization they opened."""
    session = get_sessionmaker(settings)()
    try:
        if not role_enforces_rls(session):
            log.error("scheduler.rls_bypass")
            session.rollback()
            return 0
        apply_session_context(
            session,
            principal_kind="staff",
            tenant_id=None,
            tenant_ids=frozenset(),
        )
        stale = unverified_users(
            session,
            created_before=utc_cutoff(now=utcnow(), days=settings.unverified_signup_days),
        )
        organizations = remove_unverified_organizations(session, stale)
        removed = delete_users(session, stale)
        session.commit()
        log.info("signups.purged", users=removed, organizations=organizations)
        return removed
    except Exception:
        session.rollback()
        log.exception("signups.purge_failed")
        return 0
    finally:
        session.close()


def check_alerts(settings: Settings) -> int:
    """Look for things that are broken and keep the staff alerts in step. Returns how
    many alerts opened."""
    session = get_sessionmaker(settings)()
    try:
        outcome = run_alert_checks(session, now=utcnow())
        session.commit()
        log.info("alerts.checked", opened=outcome.opened, resolved=outcome.resolved)
        return outcome.opened
    except Exception:
        session.rollback()
        log.exception("alerts.check_failed")
        return 0
    finally:
        session.close()


def charge_subscriptions(settings: Settings) -> int:
    """Charge every subscription that is due. Returns how many were paid."""
    payments = build_payments(settings)
    if not payments.configured:
        log.info("billing.charges_skipped", reason="payments not configured")
        return 0
    session = get_sessionmaker(settings)()
    try:
        if not role_enforces_rls(session):
            log.error("scheduler.rls_bypass")
            session.rollback()
            return 0
        run = run_charges(session, payments=payments, now=utcnow())
        session.commit()
        log.info(
            "billing.charged",
            paid=run.paid,
            failed=run.failed,
            uncertain=run.uncertain,
            skipped=run.skipped,
        )
        return run.paid
    except Exception:
        session.rollback()
        log.exception("billing.charge_run_failed")
        return 0
    finally:
        session.close()


def heartbeat() -> None:
    log.info("scheduler.heartbeat")


def build_scheduler(settings: Settings) -> BlockingScheduler:
    scheduler = BlockingScheduler()
    scheduler.add_job(heartbeat, "interval", minutes=1, id="heartbeat", replace_existing=True)
    scheduler.add_job(
        lambda: purge_outbox(settings),
        "interval",
        hours=24,
        id="purge-outbox",
        replace_existing=True,
    )
    scheduler.add_job(
        lambda: purge_sessions(settings),
        "interval",
        hours=24,
        id="purge-sessions",
        replace_existing=True,
    )
    scheduler.add_job(
        lambda: purge_unverified_signups(settings),
        "interval",
        hours=24,
        id="purge-unverified-signups",
        replace_existing=True,
    )
    scheduler.add_job(
        lambda: charge_subscriptions(settings),
        "interval",
        hours=1,
        id="charge-subscriptions",
        replace_existing=True,
        # Two runs at once could race on the same subscription.
        max_instances=1,
    )
    scheduler.add_job(
        lambda: write_weekly_reports(settings),
        "interval",
        minutes=30,
        id="weekly-reports",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        lambda: run_crawls(settings),
        "interval",
        minutes=5,
        id="run-crawls",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        lambda: send_summaries(settings),
        "interval",
        minutes=30,
        id="send-summaries",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        lambda: read_replies(settings),
        "interval",
        minutes=5,
        id="read-replies",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        lambda: send_outreach(settings),
        "interval",
        minutes=5,
        id="send-outreach",
        replace_existing=True,
        # A pass that runs long must not overlap the next.
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        lambda: check_alerts(settings),
        "interval",
        minutes=5,
        id="check-alerts",
        replace_existing=True,
    )
    return scheduler


def main() -> None:
    settings = load_settings()
    configure_logging(settings)
    build_scheduler(settings).start()
