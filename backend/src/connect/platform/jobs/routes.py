"""The job store for staff, under `/admin/jobs`.

Looking needs `jobs.read`; a run now and a switch per organization need `jobs.manage`, a
reason, and are written to the staff audit log with who and why. Errors of a run are shown
by type only, as the store keeps them.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, Field

from connect.platform.common.time import utcnow
from connect.platform.jobs.admin import JobAdmin, JobRun, JobSummary, PendingRun
from connect.platform.staff_ops import StaffOps, get_staff_ops

router = APIRouter(prefix="/admin/jobs", tags=["jobs"])

Staff = Annotated[StaffOps, Depends(get_staff_ops)]
Code = Annotated[str, Path(min_length=1, max_length=128, pattern=r"^[a-z0-9][a-z0-9_.-]*$")]


class JobRunModel(BaseModel):
    id: UUID
    scheduled_for: datetime
    fired_at: datetime
    completed_at: datetime | None
    state: str
    """running, succeeded, partial, failed or misfired (skipped after an outage)."""
    error: str
    tenant_id: UUID | None
    organizations_tried: int | None
    organizations_done: int | None
    organizations_failed: int | None
    failed_organizations: list[dict[str, str]]
    by_person: bool
    requested_by: str
    reason: str

    @classmethod
    def of(cls, run: JobRun) -> JobRunModel:
        return cls(
            id=run.id,
            scheduled_for=run.scheduled_for,
            fired_at=run.fired_at,
            completed_at=run.completed_at,
            state=run.state,
            error=run.error,
            tenant_id=run.tenant_id,
            organizations_tried=run.organizations_tried,
            organizations_done=run.organizations_done,
            organizations_failed=run.organizations_failed,
            failed_organizations=run.failed_organizations,
            by_person=run.by_person,
            requested_by=run.requested_by,
            reason=run.reason,
        )


class JobModel(BaseModel):
    code: str
    module: str
    active: bool
    every_seconds: int | None
    next_run_at: datetime | None
    schedule_state: str
    per_organization: bool
    switched_off: int
    last_run: JobRunModel | None
    pending: int

    @classmethod
    def of(cls, job: JobSummary) -> JobModel:
        return cls(
            code=job.code,
            module=job.module,
            active=job.active,
            every_seconds=job.every_seconds,
            next_run_at=job.next_run_at,
            schedule_state=job.schedule_state,
            per_organization=job.per_organization,
            switched_off=job.switched_off,
            last_run=JobRunModel.of(job.last_run) if job.last_run else None,
            pending=job.pending,
        )


class PendingRunModel(BaseModel):
    id: UUID
    tenant_id: UUID | None
    requested_at: datetime
    requested_by: str
    reason: str

    @classmethod
    def of(cls, run: PendingRun) -> PendingRunModel:
        return cls(
            id=run.id,
            tenant_id=run.tenant_id,
            requested_at=run.requested_at,
            requested_by=run.requested_by,
            reason=run.reason,
        )


class JobsResponse(BaseModel):
    jobs: list[JobModel]


class JobDetailResponse(BaseModel):
    job: JobModel
    runs: list[JobRunModel]
    """Newest first."""
    pending: list[PendingRunModel]
    switched_off: list[UUID]
    """The organizations the job is switched off for."""


class RunNowBody(BaseModel):
    tenant_id: UUID | None = None
    """One organization; None runs it for every organization it is switched on for."""
    reason: str = Field(min_length=3, max_length=500)


class JobSwitchBody(BaseModel):
    enabled: bool
    reason: str = Field(min_length=3, max_length=500)


@router.get("")
async def list_jobs(staff: Staff) -> JobsResponse:
    staff.require("jobs.read")
    return JobsResponse(jobs=[JobModel.of(job) for job in await JobAdmin(staff.platform).jobs()])


@router.get("/{code}")
async def get_job(code: Code, staff: Staff) -> JobDetailResponse:
    staff.require("jobs.read")
    found = await JobAdmin(staff.platform).job(code)
    return JobDetailResponse(
        job=JobModel.of(found.job),
        runs=[JobRunModel.of(run) for run in found.runs],
        pending=[PendingRunModel.of(run) for run in found.pending],
        switched_off=found.switched_off,
    )


@router.post("/{code}/run")
async def run_job_now(code: Code, body: RunNowBody, staff: Staff) -> PendingRunModel:
    """Ask for one run at once; the scheduler starts it within seconds."""
    staff.require("jobs.manage")
    pending = await JobAdmin(staff.platform).run_now(
        code, tenant_id=body.tenant_id, reason=body.reason, by=staff.email
    )
    await staff.audit.record_action(
        actor_id=staff.user_id,
        actor_email=staff.email,
        action="jobs.run_now",
        tenant_id=body.tenant_id,
        subject=code,
        reason=pending.reason,
        now=utcnow(),
    )
    return PendingRunModel.of(pending)


@router.put("/{code}/organizations/{tenant_id}")
async def switch_job_for_organization(
    code: Code, tenant_id: UUID, body: JobSwitchBody, staff: Staff
) -> JobDetailResponse:
    staff.require("jobs.manage")
    admin = JobAdmin(staff.platform)
    if await admin.switch(code, tenant_id, enabled=body.enabled, reason=body.reason):
        await staff.audit.record_action(
            actor_id=staff.user_id,
            actor_email=staff.email,
            action="jobs.switched_on" if body.enabled else "jobs.switched_off",
            tenant_id=tenant_id,
            subject=code,
            reason=" ".join(body.reason.split()),
            now=utcnow(),
        )
    return await get_job(code, staff)
