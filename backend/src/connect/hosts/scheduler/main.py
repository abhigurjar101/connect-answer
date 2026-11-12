"""Periodic jobs. Render runs this as its own process. There is no workflow engine."""

import structlog
from apscheduler.schedulers.blocking import BlockingScheduler

from connect.platform.common.time import utc_cutoff, utcnow
from connect.platform.config.settings import Settings, load_settings
from connect.platform.messaging.relay import purge_published
from connect.platform.observability.logging import configure_logging
from connect.platform.persistence.engine import get_sessionmaker
from connect.platform.tenancy.context import apply_session_context, role_enforces_rls

log = structlog.get_logger()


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
    return scheduler


def main() -> None:
    settings = load_settings()
    configure_logging(settings)
    build_scheduler(settings).start()
