"""`connect-workflow-worker` (blueprint 08 §1, §9).

Its first flow is the stage messages a rule sends automatically: every `PASS_SECONDS` it
goes through each active organization's database and sends the queued ones, each
organization in its own transaction, in the name of the person who turned "send
automatically" on. A message waiting for a person is never touched here. One organization
failing does not stop the rest; a failure is logged with the organization's id and the
error's type only.

Timed moves stay with the scheduler (`run-timed-moves`). Temporal comes only with a
multi-day flow that needs it (blueprint 02 §2.4).
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.workflows.wiring import stage_message_services
from connect.hosts.continuous_worker.main import shared_databases_ready
from connect.modules.workflows.application.messages import StageMessageService
from connect.platform.config.settings import Settings, load_settings
from connect.platform.observability.health_server import start_health_server
from connect.platform.observability.logging import configure_logging
from connect.platform.persistence.databases import get_databases
from connect.platform.persistence.engine import get_sessionmaker
from connect.platform.tenancy.context import apply_session_context

log = structlog.get_logger()

PASS_SECONDS = 60
BATCH = 50


async def active_tenants(settings: Settings) -> list[UUID]:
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


async def send_stage_messages(
    settings: Settings,
    tenants: list[UUID],
    build: Callable[[AsyncSession], StageMessageService] | None = None,
) -> int:
    """One pass: the queued stage messages of each organization. How many were handled."""
    databases = get_databases(settings)
    services = build or stage_message_services(settings)
    handled = 0
    for tenant_id in tenants:
        try:
            async with databases.tenant(tenant_id, role="worker") as session:
                try:
                    handled += await services(session).send_queued(tenant_id, limit=BATCH)
                    await session.commit()
                except Exception:
                    await session.rollback()
                    raise
        except Exception as error:
            log.warning(
                "workflow_worker.stage_messages_failed",
                tenant_id=str(tenant_id),
                error=type(error).__name__,
            )
    return handled


async def run(settings: Settings, *, stop: asyncio.Event | None = None) -> None:
    start_health_server(settings.health_port, lambda: shared_databases_ready(settings))
    log.info("workflow_worker.started", flows=["stage_messages"])
    stopping = stop or asyncio.Event()
    while not stopping.is_set():
        try:
            handled = await send_stage_messages(settings, await active_tenants(settings))
            if handled:
                log.info("workflow_worker.stage_messages", handled=handled)
        except Exception as error:
            log.warning("workflow_worker.pass_failed", error=type(error).__name__)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stopping.wait(), timeout=PASS_SECONDS)


def main() -> None:
    settings = load_settings()
    configure_logging(settings)
    asyncio.run(run(settings))
