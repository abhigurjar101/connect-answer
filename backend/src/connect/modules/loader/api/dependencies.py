"""Composition root for the staff loader routes.

The host builds one `LoaderRuntime` per process: the loader on a tenant's session (every
kind wired to its owner, in `composition/loader/wiring.py`) and the buckets files may be staged
from.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.loader.application.service import LoaderService
from connect.modules.loader.application.staging import LoaderSetup, StagingService
from connect.modules.loader.application.staging_ports import SourceCatalog
from connect.modules.loader.domain.staging import DEFAULT_MAX_ROWS, Batch
from connect.modules.loader.infrastructure.sheets import read_sheet
from connect.modules.loader.infrastructure.staging_repository import (
    SqlBatchStore,
    SqlMappingStore,
)
from connect.platform.auth.dependencies import get_request_settings
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.config.settings import Settings
from connect.platform.jobs.admin import JobAdmin
from connect.platform.persistence.databases import get_databases
from connect.platform.staff_ops import StaffOps, get_staff_ops


@dataclass(frozen=True, slots=True)
class LoaderRuntime:
    loader: Callable[[AsyncSession, UUID], LoaderService]
    sources: SourceCatalog
    keep_days: int = 7
    max_rows: int = DEFAULT_MAX_ROWS


def get_loader_runtime(request: Request) -> LoaderRuntime:
    runtime = getattr(request.app.state, "loader", None)
    if not isinstance(runtime, LoaderRuntime):
        raise ServiceUnavailableError("the loader is not configured")
    return runtime


Staff = Annotated[StaffOps, Depends(get_staff_ops)]
Runtime = Annotated[LoaderRuntime, Depends(get_loader_runtime)]


def setup_for(staff: StaffOps, runtime: LoaderRuntime) -> LoaderSetup:
    return LoaderSetup(mappings=SqlMappingStore(staff.platform), sources=runtime.sources)


@dataclass(frozen=True, slots=True)
class OrganizationLoader:
    staff: StaffOps
    tenant_id: UUID
    staging: StagingService


async def get_organization_loader(
    tenant_id: UUID,
    staff: Staff,
    runtime: Runtime,
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AsyncIterator[OrganizationLoader]:
    """Staff work on one organization's staged batches, on its own database. The
    organization must be serving; staff need `loader.read` at least."""
    staff.require("loader.read")
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield OrganizationLoader(
                staff=staff,
                tenant_id=tenant_id,
                staging=StagingService(
                    SqlBatchStore(session),
                    runtime.loader(session, tenant_id),
                    reader=read_sheet,
                    setup=setup_for(staff, runtime),
                    keep_days=runtime.keep_days,
                    max_rows=runtime.max_rows,
                ),
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise


RUN_JOBS = "run-loader-batches"
"""The scheduler job that runs queued loader jobs."""


async def run_jobs_soon(staff: StaffOps, tenant_id: UUID, batch: Batch) -> None:
    """Ask the platform's job system for a run of the loader jobs at once, for this
    organization. When it cannot be asked for (one is already waiting, or the scheduler has
    not listed the job yet) the job's own few-minute run picks the batch up."""
    if batch.job is None or batch.job.state != "queued":
        return
    reason = f"loader batch {batch.id}: {batch.job.action}"
    admin = JobAdmin(staff.platform)
    for scope in (tenant_id, None):
        try:
            async with staff.platform.begin_nested():
                await admin.run_now(RUN_JOBS, tenant_id=scope, reason=reason, by=staff.email)
            return
        except ValidationError:
            continue
        except ConflictError, NotFoundError:
            return
