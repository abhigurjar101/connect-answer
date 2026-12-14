"""The eligibility jobs: moving checks on, the scheduled re-checks, and the payer catalogue.

- `run-eligibility-checks` sends queued checks and looks again at those in progress, within
  the call budget, for organizations with Eligibility or Intake switched on. Each check's
  step is its own transaction, so a provider call made is never made again because a later
  step failed.
- `recheck-eligibility` asks the re-checks (before deliveries and appointments, at the start
  of the month for rentals and resupply, for policies added or changed) for organizations
  with Eligibility switched on.
- `refresh-eligibility-payers` keeps the provider's payer list and the rules of the payers
  checks needed, in the platform database, and drops spent per-second budget rows.
"""

from __future__ import annotations

from datetime import timedelta
from uuid import UUID

import structlog

from connect.composition.coverage.eligibility import (
    build_budget,
    build_eligibility_source,
    eligibility_checks_with,
    switched_tenants,
)
from connect.modules.coverage.application.catalogue import refresh_catalogue
from connect.modules.coverage.infrastructure.platform_stores import SqlPayerCatalogue
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.jobs import TenantPass, each_tenant
from connect.platform.persistence.databases import get_databases

log = structlog.get_logger()


async def run_eligibility_checks(settings: Settings) -> TenantPass:
    databases = get_databases(settings)
    source = build_eligibility_source(settings, databases)
    if source is None:
        return TenantPass()
    catalogue = SqlPayerCatalogue(databases.platform)

    async def one(tenant_id: UUID) -> int:
        async with databases.tenant(tenant_id, role="worker") as session:
            try:
                checks = eligibility_checks_with(session, source, catalogue)
                done = await checks.run_due(tenant_id, checkpoint=session.commit)
                await session.commit()
            except Exception:
                await session.rollback()
                raise
        return done

    tenants = await switched_tenants(databases, intake_too=True)
    return await each_tenant(tenants, one, event="eligibility.run_failed")


async def recheck_eligibility(settings: Settings) -> TenantPass:
    databases = get_databases(settings)
    source = build_eligibility_source(settings, databases)
    if source is None:
        return TenantPass()
    catalogue = SqlPayerCatalogue(databases.platform)

    async def one(tenant_id: UUID) -> int:
        async with databases.tenant(tenant_id, role="worker") as session:
            try:
                asked = await eligibility_checks_with(session, source, catalogue).recheck(tenant_id)
                await session.commit()
            except Exception:
                await session.rollback()
                raise
        return asked

    tenants = await switched_tenants(databases, intake_too=False)
    return await each_tenant(tenants, one, event="eligibility.recheck_failed")


async def refresh_eligibility_payers(settings: Settings) -> int:
    databases = get_databases(settings)
    source = build_eligibility_source(settings, databases)
    if source is None:
        return 0
    catalogue = SqlPayerCatalogue(databases.platform)
    now = utcnow()
    done = await refresh_catalogue(
        source, catalogue, now=now, listed_at=await catalogue.listed_at(source.name)
    )
    pruned = await build_budget(settings, databases).prune(now - timedelta(hours=1))
    log.info("eligibility.budget_pruned", rows=pruned)
    return done.payers + done.rules
