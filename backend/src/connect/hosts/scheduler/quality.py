"""Intake's quality jobs: `sample-intake-audits` (daily) and `summarise-intake-quality`
(weekly).

The daily job draws each Intake organization's audit sample from orders finished at
Automatic and raises an "Audit" item for a person on each. The weekly job works out the
week's accuracy against the week before, the open suggestions and audits and any team
member with a warning, and keeps it to show on Intake's Quality tab. Nothing is emailed:
there is no email path for client summaries. Neither job changes a setting, a rule or a
reader.
"""

from __future__ import annotations

from uuid import UUID

from connect.composition.intake.wiring import build_outside, intake_store
from connect.composition.rules.wiring import rule_service
from connect.hosts.scheduler.intake import _intake_tenants  # pyright: ignore[reportPrivateUsage]
from connect.modules.intake.application.quality import QualityDesk
from connect.modules.intake.infrastructure.learning_repository import SqlLearning
from connect.platform.config.settings import Settings
from connect.platform.jobs import TenantPass, each_tenant
from connect.platform.persistence.databases import get_databases


async def _each(settings: Settings, event: str, weekly: bool) -> TenantPass:
    databases = get_databases(settings)
    files = build_outside(settings).files

    async def one(tenant_id: UUID) -> int:
        async with databases.tenant(tenant_id, role="worker") as session:
            try:
                desk = QualityDesk(
                    intake_store(session, files),
                    SqlLearning(session),
                    files=files,
                    rules=rule_service(session),
                )
                if weekly:
                    await desk.summarise_week(tenant_id)
                    done = 1
                else:
                    done = await desk.sample_audits(tenant_id)
                await session.commit()
            except Exception:
                await session.rollback()
                raise
        return done

    return await each_tenant(await _intake_tenants(databases), one, event=event)


async def sample_intake_audits(settings: Settings) -> TenantPass:
    """Draw each organization's audit sample. Counts the audits raised."""
    return await _each(settings, "intake.audit_sample_failed", weekly=False)


async def summarise_intake_quality(settings: Settings) -> TenantPass:
    """Keep each organization's weekly quality summary."""
    return await _each(settings, "intake.quality_summary_failed", weekly=True)
