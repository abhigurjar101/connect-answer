"""Outbox relay process. It runs the handler for each queued event."""

import time
from collections.abc import Mapping

import structlog
from sqlalchemy.orm import Session

from connect.hosts.worker.handlers import build_handlers
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings, load_settings
from connect.platform.messaging.relay import DEFAULT_MAX_ATTEMPTS, OutboxHandler, relay_once
from connect.platform.observability.logging import configure_logging
from connect.platform.persistence.engine import get_sessionmaker
from connect.platform.tenancy.context import apply_session_context, role_enforces_rls

log = structlog.get_logger()


def relay_pending(
    session: Session,
    *,
    handlers: Mapping[str, OutboxHandler] | None = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> int:
    delivered = relay_once(session, now=utcnow(), handlers=handlers, max_attempts=max_attempts)
    for fields in delivered:
        log.info("outbox.publish", **fields)
    return len(delivered)


def run_forever(settings: Settings, *, sleep_seconds: float = 2.0) -> None:
    factory = get_sessionmaker(settings)
    handlers = build_handlers(settings)
    log.info("worker.started", handlers=sorted(handlers), web_base_url=settings.web_base_url)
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
                relay_pending(session, handlers=handlers, max_attempts=settings.outbox_max_attempts)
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
