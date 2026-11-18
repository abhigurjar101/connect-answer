"""Outbox relay process. It runs the handler for each queued event, in every database.

- the control plane's outbox (account and staff emails) and the platform's outbox;
- each tenant's outbox, for tenants announced in `tenant_work_item` (blueprint 08 §6). A
  sweep every five minutes announces every active tenant, in case an announcement was lost.

One dispatcher serves every tenant in v1 (ADR-017 D1), a batch at a time per tenant.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping
from datetime import datetime
from uuid import UUID

import structlog
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.hosts.migrate.main import cluster_for, fleet_for
from connect.hosts.worker.handlers import build_handlers
from connect.modules.identity.infrastructure.pending import seed_owner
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


async def relay_pending(
    session: AsyncSession,
    *,
    handlers: Mapping[str, OutboxHandler] | None = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> int:
    delivered = await relay_once(
        session, now=utcnow(), handlers=handlers, max_attempts=max_attempts
    )
    for fields in delivered:
        log.info("outbox.publish", **fields)
    return len(delivered)


async def _next_retry(session: AsyncSession) -> datetime | None:
    """When the earliest waiting row of this outbox may be tried again, if any is waiting."""
    return await session.scalar(
        select(func.min(OutboxRow.next_attempt_at)).where(
            OutboxRow.published_at.is_(None), OutboxRow.failed_at.is_(None)
        )
    )


async def relay_control_plane(
    databases: Databases, handlers: Mapping[str, OutboxHandler], max_attempts: int
) -> int:
    session = databases.control_plane()
    try:
        if not await role_enforces_rls(session):
            log.error("worker.rls_bypass")
            return 0
        await apply_session_context(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        sent = await relay_pending(session, handlers=handlers, max_attempts=max_attempts)
        await session.commit()
        return sent
    except Exception:
        await session.rollback()
        log.exception("outbox.relay_failed", database="control_plane")
        return 0
    finally:
        await session.close()


async def relay_platform(
    databases: Databases, handlers: Mapping[str, OutboxHandler], max_attempts: int
) -> int:
    session = databases.platform()
    try:
        sent = await relay_pending(session, handlers=handlers, max_attempts=max_attempts)
        await session.commit()
        return sent
    except Exception:
        await session.rollback()
        log.exception("outbox.relay_failed", database="platform")
        return 0
    finally:
        await session.close()


async def relay_tenants(
    databases: Databases, handlers: Mapping[str, OutboxHandler], max_attempts: int
) -> int:
    """Relay the outbox of each tenant with announced work, then round-robin to the next."""
    sent = 0
    for tenant_id in await claim_due(databases.platform):
        next_due: datetime | None = None
        try:
            async with databases.tenant(tenant_id, role="worker", require_serving=False) as session:
                try:
                    sent += await relay_pending(
                        session, handlers=handlers, max_attempts=max_attempts
                    )
                    next_due = await _next_retry(session)
                    await session.commit()
                except Exception:
                    await session.rollback()
                    raise
        except TenantStateError:
            # No database (yet), or it is down: the breaker and the sweep bring it back.
            log.warning("outbox.tenant_unavailable", tenant_id=str(tenant_id))
        except Exception:
            log.exception("outbox.relay_failed", database="tenant", tenant_id=str(tenant_id))
        await finish(databases.platform, tenant_id, next_due=next_due)
    return sent


async def sweep(databases: Databases) -> int:
    """Announce every active tenant, so work whose announcement was lost is found."""
    session = databases.control_plane()
    try:
        await apply_session_context(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        tenants = (
            (
                await session.execute(
                    text("SELECT id FROM tenants WHERE status IN ('active', 'suspended')")
                )
            )
            .scalars()
            .all()
        )
        await session.rollback()
    finally:
        await session.close()
    for tenant_id in tenants:
        await announce(databases.platform, tenant_id)
    return len(tenants)


def provision_waiting(fleet: Fleet, settings: Settings) -> list[UUID]:
    """Create the databases of organizations waiting for one (a verified sign-up, or one
    staff created). Returns the tenants that became active.

    Provisioning is DDL on its own synchronous connections (like migrations): the async
    worker runs this in a worker thread."""
    claimed = claim_provisioning(fleet.control_plane)
    if not claimed:
        return []
    cluster = cluster_for(settings, fleet)
    done: list[UUID] = []
    for tenant_id in claimed:
        try:
            fleet.provision(tenant_id, cluster=cluster)
        except Exception as exc:
            log.exception("tenant.provision_failed", tenant_id=str(tenant_id))
            finish_provisioning(fleet.control_plane, tenant_id, error=type(exc).__name__)
            continue
        finish_provisioning(fleet.control_plane, tenant_id)
        done.append(tenant_id)
    return done


async def seed_waiting_owners(databases: Databases) -> int:
    """Create the owner's account in each organization whose database is ready and whose
    sign-up was verified (D34). Safe to repeat: a seeded sign-up is deleted."""
    session = databases.control_plane()
    try:
        await apply_session_context(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        waiting = list(
            await session.scalars(
                text(
                    "SELECT p.tenant_id FROM pending_registration p"
                    " JOIN tenants t ON t.id = p.tenant_id"
                    " WHERE p.verified_at IS NOT NULL AND t.status = 'active'"
                )
            )
        )
        await session.rollback()
        seeded = 0
        for tenant_id in waiting:
            try:
                async with databases.tenant(
                    tenant_id, role="worker", require_serving=False
                ) as tenant:
                    if await seed_owner(session, tenant, tenant_id):
                        seeded += 1
                        log.info("tenant.owner_seeded", tenant_id=str(tenant_id))
            except Exception:
                await session.rollback()
                log.exception("tenant.owner_seed_failed", tenant_id=str(tenant_id))
        return seeded
    finally:
        await session.close()


async def run_forever(settings: Settings, *, sleep_seconds: float = 2.0) -> None:
    databases = get_databases(settings)
    fleet = fleet_for(settings)
    handlers = build_handlers(settings)
    log.info("worker.started", handlers=sorted(handlers), web_base_url=settings.web_base_url)
    swept_at = 0.0
    while True:
        if time.monotonic() - swept_at >= SWEEP_SECONDS:
            try:
                await sweep(databases)
            except Exception:
                log.exception("outbox.sweep_failed")
            swept_at = time.monotonic()
        try:
            for tenant_id in await asyncio.to_thread(provision_waiting, fleet, settings):
                databases.registry.invalidate(tenant_id=tenant_id)
        except Exception:
            log.exception("tenant.provision_pass_failed")
        try:
            await seed_waiting_owners(databases)
        except Exception:
            log.exception("tenant.owner_seed_pass_failed")
        attempts = settings.outbox_max_attempts
        await relay_control_plane(databases, handlers, attempts)
        await relay_platform(databases, handlers, attempts)
        try:
            await relay_tenants(databases, handlers, attempts)
        except Exception:
            log.exception("outbox.tenant_pass_failed")
        await databases.tenant_engines.sweep()
        await asyncio.sleep(sleep_seconds)


def main() -> None:
    settings = load_settings()
    configure_logging(settings)
    asyncio.run(run_forever(settings))
