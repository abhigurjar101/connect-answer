"""Outbox relay process."""

import time

import structlog
from sqlalchemy.orm import Session

from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings, load_settings
from connect.platform.messaging.relay import relay_once
from connect.platform.observability.logging import configure_logging
from connect.platform.persistence.engine import get_sessionmaker
from connect.platform.tenancy.context import apply_session_context, role_enforces_rls

log = structlog.get_logger()


def relay_pending(session: Session) -> int:
    delivered = relay_once(session, now=utcnow())
    for fields in delivered:
        log.info("outbox.publish", **fields)
    return len(delivered)


def run_forever(settings: Settings, *, sleep_seconds: float = 2.0) -> None:
    factory = get_sessionmaker(settings)
    while True:
        session = factory()
        try:
            if not role_enforces_rls(session):
                log.error("worker.rls_bypass")
                session.rollback()
            else:
                apply_session_context(
                    session,
                    principal_kind="staff",
                    tenant_id=None,
                    tenant_ids=frozenset(),
                )
                relay_pending(session)
                session.commit()
        except Exception:
            session.rollback()
            log.exception("outbox.relay_failed")
        finally:
            session.close()
        time.sleep(sleep_seconds)


def main() -> None:
    settings = load_settings()
    configure_logging(settings)
    run_forever(settings)
