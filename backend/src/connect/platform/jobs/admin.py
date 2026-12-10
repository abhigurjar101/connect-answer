"""What staff see and do with the job store: the jobs, their runs, a run now, and a job
switched off for one organization.

- A run now is a one-time trigger due at once, with who asked and why kept on it; the
  scheduler takes it on its next tick and uses it up, so it runs once. It may name one
  organization: the run then works in that one only.
- A job switched off for an organization skips it on every pass (`each_tenant` follows the
  switch). Only a job that works organization by organization can be switched per
  organization: one that has recorded a run with organization counts.
- Nothing here deletes a definition, a trigger or a run.
"""

from __future__ import annotations

import builtins
import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

MAX_REASON = 500
_CODE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,127}$")


@dataclass(frozen=True, slots=True)
class JobRun:
    id: UUID
    scheduled_for: datetime
    fired_at: datetime
    completed_at: datetime | None
    state: str
    error: str
    """The error's type name only, never its message."""
    tenant_id: UUID | None
    organizations_tried: int | None
    organizations_done: int | None
    organizations_failed: int | None
    failed_organizations: builtins.list[dict[str, str]]
    by_person: bool
    requested_by: str
    reason: str


@dataclass(frozen=True, slots=True)
class PendingRun:
    id: UUID
    tenant_id: UUID | None
    requested_at: datetime
    requested_by: str
    reason: str


@dataclass(frozen=True, slots=True)
class JobSummary:
    code: str
    module: str
    active: bool
    every_seconds: int | None
    next_run_at: datetime | None
    schedule_state: str
    per_organization: bool
    switched_off: int
    """How many organizations staff switched it off for."""
    last_run: JobRun | None
    pending: int


@dataclass(frozen=True, slots=True)
class JobDetail:
    job: JobSummary
    runs: builtins.list[JobRun]
    pending: builtins.list[PendingRun]
    switched_off: builtins.list[UUID]


def clean_reason(value: str) -> str:
    reason = " ".join(value.split())
    if len(reason) < 3:
        raise ValidationError("say why")
    return reason[:MAX_REASON]


def _payload(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        value = json.loads(value)
    return dict(value) if isinstance(value, dict) else {}


def _run(row: Any) -> JobRun:
    payload = _payload(row.payload)
    failures = row.failed_organizations
    if isinstance(failures, str):
        failures = json.loads(failures)
    return JobRun(
        id=row.id,
        scheduled_for=row.scheduled_for,
        fired_at=row.fired_at,
        completed_at=row.completed_at,
        state=row.state,
        error=row.error or "",
        tenant_id=row.tenant_id,
        organizations_tried=row.organizations_tried,
        organizations_done=row.organizations_done,
        organizations_failed=row.organizations_failed,
        failed_organizations=[
            {str(k): str(v) for k, v in item.items()}
            for item in (failures or [])
            if isinstance(item, dict)
        ],
        by_person=row.kind == 1,
        requested_by=str(payload.get("requested_by", "")),
        reason=str(payload.get("reason", "")),
    )


_RUNS = (
    "SELECT f.id, f.scheduled_for, f.fired_at, f.completed_at, f.state, f.error,"
    " f.tenant_id, f.organizations_tried, f.organizations_done, f.organizations_failed,"
    " f.failed_organizations, t.kind, t.payload"
    " FROM job_fire f JOIN job_trigger t ON t.id = f.trigger_id"
)

_JOBS = text(
    "SELECT d.id, d.code, d.module, d.is_active,"
    " r.interval_seconds, r.next_fire_at, r.state AS schedule_state,"
    " EXISTS (SELECT 1 FROM job_fire f JOIN job_trigger t ON t.id = f.trigger_id"
    "   WHERE t.job_definition_id = d.id AND f.organizations_tried IS NOT NULL)"
    "   AS per_organization,"
    " (SELECT count(*) FROM job_tenant_binding b"
    "   WHERE b.job_definition_id = d.id AND NOT b.is_enabled) AS switched_off,"
    " (SELECT count(*) FROM job_trigger o WHERE o.job_definition_id = d.id AND o.kind = 1"
    "   AND o.state = 'scheduled') AS pending,"
    " (SELECT f.id FROM job_fire f JOIN job_trigger t ON t.id = f.trigger_id"
    "   WHERE t.job_definition_id = d.id ORDER BY f.fired_at DESC LIMIT 1) AS last_fire_id"
    " FROM job_definition d"
    " LEFT JOIN job_trigger r ON r.job_definition_id = d.id AND r.kind = 2"
    "   AND r.state <> 'unscheduled'"
    " {where} ORDER BY d.is_active DESC, d.module, d.code"
)


class JobAdmin:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _runs(self, where: str, values: dict[str, Any], limit: int) -> list[JobRun]:
        rows = await self._session.execute(
            text(f"{_RUNS} {where} ORDER BY f.fired_at DESC LIMIT :limit"),
            {**values, "limit": limit},
        )
        return [_run(row) for row in rows]

    async def _summaries(self, where: str, values: dict[str, Any]) -> list[JobSummary]:
        rows = list(await self._session.execute(text(_JOBS.text.format(where=where)), values))
        last_ids = [row.last_fire_id for row in rows if row.last_fire_id is not None]
        last = {
            run.id: run
            for run in (
                await self._runs("WHERE f.id = ANY(:ids)", {"ids": last_ids}, len(last_ids))
                if last_ids
                else []
            )
        }
        return [
            JobSummary(
                code=row.code,
                module=row.module,
                active=row.is_active,
                every_seconds=row.interval_seconds,
                next_run_at=row.next_fire_at,
                schedule_state=row.schedule_state or "none",
                per_organization=bool(row.per_organization),
                switched_off=int(row.switched_off),
                last_run=last.get(row.last_fire_id),
                pending=int(row.pending),
            )
            for row in rows
        ]

    async def jobs(self) -> list[JobSummary]:
        return await self._summaries("", {})

    async def _definition(self, code: str) -> UUID:
        if not _CODE.match(code):
            raise NotFoundError("there is no such job")
        found = await self._session.scalar(
            text("SELECT id FROM job_definition WHERE code = :code"), {"code": code}
        )
        if found is None:
            raise NotFoundError("there is no such job")
        return found

    async def job(self, code: str, *, limit: int = 50) -> JobDetail:
        definition = await self._definition(code)
        [summary] = await self._summaries("WHERE d.id = :d", {"d": definition})
        runs = await self._runs("WHERE t.job_definition_id = :d", {"d": definition}, limit)
        pending_rows = await self._session.execute(
            text(
                "SELECT id, tenant_id, created_at, payload FROM job_trigger"
                " WHERE job_definition_id = :d AND kind = 1 AND state = 'scheduled'"
                " ORDER BY created_at"
            ),
            {"d": definition},
        )
        pending = []
        for row in pending_rows:
            payload = _payload(row.payload)
            pending.append(
                PendingRun(
                    id=row.id,
                    tenant_id=row.tenant_id,
                    requested_at=row.created_at,
                    requested_by=str(payload.get("requested_by", "")),
                    reason=str(payload.get("reason", "")),
                )
            )
        off = await self._session.scalars(
            text(
                "SELECT tenant_id FROM job_tenant_binding"
                " WHERE job_definition_id = :d AND NOT is_enabled ORDER BY modified_at"
            ),
            {"d": definition},
        )
        return JobDetail(job=summary, runs=runs, pending=pending, switched_off=list(off))

    async def run_now(
        self, code: str, *, tenant_id: UUID | None, reason: str, by: str
    ) -> PendingRun:
        """Ask for one run at once. A job no longer in code, or one already asked for and
        not yet run for the same organization, is refused."""
        definition = await self._definition(code)
        why = clean_reason(reason)
        active = await self._session.scalar(
            text("SELECT is_active FROM job_definition WHERE id = :d"), {"d": definition}
        )
        if not active:
            raise ConflictError("this job is no longer in the product and cannot run")
        waiting = await self._session.scalar(
            text(
                "SELECT count(*) FROM job_trigger WHERE job_definition_id = :d AND kind = 1"
                " AND state = 'scheduled' AND tenant_id IS NOT DISTINCT FROM :t"
            ),
            {"d": definition, "t": tenant_id},
        )
        if waiting:
            raise ConflictError("a run of this job was already asked for and has not run yet")
        if tenant_id is not None and not (await self.job(code, limit=1)).job.per_organization:
            raise ValidationError("this job does not work organization by organization")
        now = utcnow()
        trigger_id = new_id()
        await self._session.execute(
            text(
                "INSERT INTO job_trigger (id, job_definition_id, tenant_id, kind, run_at,"
                " next_fire_at, payload, misfire_policy) VALUES (:id, :d, :t, 1, :now, :now,"
                " CAST(:payload AS jsonb), 1)"
            ),
            {
                "id": trigger_id,
                "d": definition,
                "t": tenant_id,
                "now": now,
                "payload": json.dumps({"requested_by": by, "reason": why}),
            },
        )
        return PendingRun(
            id=trigger_id, tenant_id=tenant_id, requested_at=now, requested_by=by, reason=why
        )

    async def switch(self, code: str, tenant_id: UUID, *, enabled: bool, reason: str) -> bool:
        """Switch the job on or off for one organization. Returns whether anything changed."""
        definition = await self._definition(code)
        clean_reason(reason)
        if not (await self.job(code, limit=1)).job.per_organization:
            raise ValidationError("this job does not work organization by organization")
        changed = await self._session.execute(
            text(
                "INSERT INTO job_tenant_binding (id, job_definition_id, tenant_id, is_enabled)"
                " VALUES (:id, :d, :t, :on) ON CONFLICT (job_definition_id, tenant_id)"
                " DO UPDATE SET is_enabled = excluded.is_enabled, modified_at = now(),"
                " concurrency_token = md5(random()::text)"
                " WHERE job_tenant_binding.is_enabled <> excluded.is_enabled"
            ),
            {"id": new_id(), "d": definition, "t": tenant_id, "on": enabled},
        )
        return bool(getattr(changed, "rowcount", 0))
