"""The monthly screening of doctors against public exclusion lists: `screen-provider-exclusions`.

The OIG refreshes its LEIE download monthly. Each pass screens every active doctor with an
NPI in each active medical organization (a business outside healthcare is never screened)
against the lists switched on (`directory_oig_leie_source`). The list is read once per
process and kept for a day, so a pass reads it once. A possible match or a failed lookup
becomes a "Needs you" item for a person; nothing is ever marked excluded by the pass.

With no list switched on (the default) the pass does nothing and fetches nothing.

Run once by hand:

    uv run --frozen --no-sync python -m connect.hosts.scheduler.exclusions
"""

from __future__ import annotations

import asyncio
from uuid import UUID

import structlog
from sqlalchemy import text

from connect.composition.directory.wiring import exclusion_lists, exclusion_service
from connect.platform.config.settings import Settings, load_settings
from connect.platform.jobs import TenantPass, each_tenant
from connect.platform.observability.logging import configure_logging
from connect.platform.persistence.databases import Databases, get_databases
from connect.platform.tenancy.context import apply_session_context, require_rls

log = structlog.get_logger()


async def _medical_tenants(databases: Databases) -> list[UUID]:
    """Every active organization that handles healthcare work."""
    session = databases.control_plane()
    try:
        await require_rls(session)
        await apply_session_context(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        found = await session.execute(
            text(
                "SELECT id FROM tenants WHERE status = 'active' AND organization_type <> 'business'"
            )
        )
        return list(found.scalars().all())
    finally:
        await session.rollback()
        await session.close()


async def screen_provider_exclusions(settings: Settings) -> TenantPass:
    """Screen each medical organization's doctors once against the lists switched on."""
    lists = exclusion_lists(settings)
    if not lists:
        return TenantPass()
    databases = get_databases(settings)
    tenants = await _medical_tenants(databases)
    if not tenants:
        return TenantPass()

    async def one(tenant_id: UUID) -> int:
        async with databases.tenant(tenant_id, role="worker") as session:
            try:
                done = await exclusion_service(session, lists).screen_all(tenant_id)
                await session.commit()
            except Exception:
                await session.rollback()
                raise
        return done

    return await each_tenant(tenants, one, event="directory.exclusion_screening_failed")


def main() -> None:
    settings = load_settings()
    configure_logging(settings)
    outcome = asyncio.run(screen_provider_exclusions(settings))
    log.info(
        "directory.exclusion_screening_done",
        organizations=outcome.tried,
        failed=outcome.failed,
        screened=outcome.handled,
    )


if __name__ == "__main__":
    main()
