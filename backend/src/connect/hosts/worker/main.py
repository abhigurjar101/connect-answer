"""Outbox relay process. It runs the handler for each queued event, in every database.

- the control plane's outbox (account and staff emails) and the platform's outbox;
- each tenant's outbox, for tenants announced in `tenant_work_item` (blueprint 08 §6). A
  sweep every five minutes announces every active tenant, in case an announcement was lost.

One dispatcher serves every tenant in v1 (ADR-017 D1), a batch at a time per tenant.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from datetime import datetime

import structlog
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from connect.hosts.migrate.main import cluster_for
from connect.hosts.worker.handlers import build_handlers
from connect.modules.tenants.infrastructure.fleet import (
    Fleet,
    claim_provisioning,
    finish_provisioning,
)
from connect.platform.common.errors import TenantStateError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings, load_settings
from connect.platform.messaging.models import OutboxRow
from connect.platform.messaging.relay import DEFAULT_MAX_ATTEMPTS, OutboxHandler, relay_once
from connect.platform.messaging.work_items import announce, claim_due, finish
from connect.platform.observability.logging import configure_logging
from connect.platform.persistence.databases import Databases, get_databases
from connect.platform.tenancy.context import apply_session_context, role_enforces_rls

log = structlog.get_logger()

SWEEP_SECONDS = 300.0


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


def _next_retry(session: Session) -> datetime | None:
    """When the earliest waiting row of this outbox may be tried again, if any is waiting."""
    return session.scalar(
        select(func.min(OutboxRow.next_attempt_at)).where(
            OutboxRow.published_at.is_(None), OutboxRow.failed_at.is_(None)
        )
    )


def relay_control_plane(
    databases: Databases, handlers: Mapping[str, OutboxHandler], max_attempts: int
) -> int:
    session = databases.control_plane()
    try:
        if not role_enforces_rls(session):
            log.error("worker.rls_bypass")
            return 0
        apply_session_context(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        sent = relay_pending(session, handlers=handlers, max_attempts=max_attempts)
        session.commit()
        return sent
    except Exception:
        session.rollback()
        log.exception("outbox.relay_failed", database="control_plane")
        return 0
    finally:
        session.close()


def relay_platform(
    databases: Databases, handlers: Mapping[str, OutboxHandler], max_attempts: int
) -> int:
    session = databases.platform()
    try:
        sent = relay_pending(session, handlers=handlers, max_attempts=max_attempts)
        session.commit()
        return sent
    except Exception:
        session.rollback()
        log.exception("outbox.relay_failed", database="platform")
        return 0
    finally:
        session.close()


def relay_tenants(
    databases: Databases, handlers: Mapping[str, OutboxHandler], max_attempts: int
) -> int:
    """Relay the outbox of each tenant with announced work, then round-robin to the next."""
    sent = 0
    for tenant_id in claim_due(databases.platform):
        next_due: datetime | None = None
        try:
            with databases.tenant(tenant_id, role="worker", require_serving=False) as session:
                try:
                    sent += relay_pending(session, handlers=handlers, max_attempts=max_attempts)
                    next_due = _next_retry(session)
                    session.commit()
                except Exception:
                    session.rollback()
                    raise
        except TenantStateError:
            # No database (yet), or it is down: the breaker and the sweep bring it back.
            log.warning("outbox.tenant_unavailable", tenant_id=str(tenant_id))
        except Exception:
            log.exception("outbox.relay_failed", database="tenant", tenant_id=str(tenant_id))
        finish(databases.platform, tenant_id, next_due=next_due)
    return sent


def sweep(databases: Databases) -> int:
    """Announce every active tenant, so work whose announcement was lost is found."""
    session = databases.control_plane()
    try:
        apply_session_context(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        tenants = (
            session.execute(text("SELECT id FROM tenants WHERE status IN ('active', 'suspended')"))
            .scalars()
            .all()
        )
        session.rollback()
    finally:
        session.close()
    for tenant_id in tenants:
        announce(databases.platform, tenant_id)
    return len(tenants)


def provision_waiting(databases: Databases, settings: Settings) -> int:
    """Create the databases of organizations waiting for one (a verified sign-up, or one
    staff created). Returns how many became active."""
    claimed = claim_provisioning(databases.control_plane)
    if not claimed:
        return 0
    fleet = Fleet(
        control_plane=databases.control_plane,
        admin_url=settings.tenant_cluster_direct_url,
        secrets=databases.secrets,
    )
    cluster = cluster_for(settings, fleet)
    done = 0
    for tenant_id in claimed:
        try:
            fleet.provision(tenant_id, cluster=cluster)
        except Exception as exc:
            log.exception("tenant.provision_failed", tenant_id=str(tenant_id))
            finish_provisioning(databases.control_plane, tenant_id, error=type(exc).__name__)
            continue
        finish_provisioning(databases.control_plane, tenant_id)
        databases.registry.invalidate(tenant_id=tenant_id)
        done += 1
    return done


def run_forever(settings: Settings, *, sleep_seconds: float = 2.0) -> None:
    databases = get_databases(settings)
    handlers = build_handlers(settings)
    log.info("worker.started", handlers=sorted(handlers), web_base_url=settings.web_base_url)
    swept_at = 0.0
    while True:
        if time.monotonic() - swept_at >= SWEEP_SECONDS:
            try:
                sweep(databases)
            except Exception:
                log.exception("outbox.sweep_failed")
            swept_at = time.monotonic()
        try:
            provision_waiting(databases, settings)
        except Exception:
            log.exception("tenant.provision_pass_failed")
        attempts = settings.outbox_max_attempts
        relay_control_plane(databases, handlers, attempts)
        relay_platform(databases, handlers, attempts)
        try:
            relay_tenants(databases, handlers, attempts)
        except Exception:
            log.exception("outbox.tenant_pass_failed")
        databases.tenant_engines.sweep()
        time.sleep(sleep_seconds)


def main() -> None:
    settings = load_settings()
    configure_logging(settings)
    run_forever(settings)
