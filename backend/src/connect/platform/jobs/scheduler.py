"""Recurring jobs on the platform database (blueprint 02 §2.4 "Scheduler — Decided").

- Definitions are synced from code (`code`, `module`, `handler_key`); a definition no longer in
  code is set inactive, never deleted.
- Each recurring job has one trigger: an interval, a `next_fire_at` cursor and a misfire
  policy. A fire later than `misfire_after` behind schedule is a misfire: `SKIP` records it and
  moves to the next slot, `FIRE_NOW` runs once now, `FIRE_ALL` runs each missed slot.
- One scheduler fires at a time: the leader holds a PostgreSQL advisory lock on a direct
  connection (blueprint 17 §2.5; the platform database is reached directly in v1). A second
  replica waits and takes over if the leader dies.
- Every run is a `job_fire` row (running → succeeded / partial / failed), with an error
  summary only. A job that works organization by organization returns a `TenantPass`
  (`connect.platform.jobs.fanout`): the run is `partial` when some organizations failed and
  `failed` when all did, with the counts and each failed organization's id and error type.
  A job that could not do its work raises: the run is `failed` with the error's type name,
  and the trigger has already moved on, so it runs again at its next slot, not at once.
- Unscheduling sets the trigger `unscheduled`; nothing is deleted.

v1 runs the handler in the scheduler process, as APScheduler did; Taskiq workers execute when
a job needs to leave this process (decision D24).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import IntEnum
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.jobs.fanout import PassScope, TenantPass, pass_scope

log = structlog.get_logger()

_LEADER_LOCK = 0x5C4ED  # one constant: "the scheduler"


class Misfire(IntEnum):
    FIRE_NOW = 1
    SKIP = 2
    FIRE_ALL = 3


@dataclass(frozen=True, slots=True)
class Job:
    code: str
    module: str
    every: timedelta
    run: Callable[[], Awaitable[object]]
    misfire: Misfire = Misfire.SKIP
    # The first fire, relative to when the job is first scheduled.
    first_after: timedelta = timedelta(0)


class JobScheduler:
    def __init__(
        self,
        engine: AsyncEngine,
        jobs: Sequence[Job],
        *,
        misfire_after: timedelta = timedelta(seconds=60),
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        """`engine` reaches the platform database directly (not through a pooler)."""
        self._engine = engine
        self._jobs = {job.code: job for job in jobs}
        self._misfire_after = misfire_after
        self._clock = clock

    # Definitions and triggers

    async def sync(self) -> None:
        """Make the store match the code: one active definition and one recurring trigger
        per job; definitions no longer in code become inactive."""
        now = self._clock()
        async with self._engine.begin() as connection:
            for job in self._jobs.values():
                definition = (
                    await connection.execute(
                        text(
                            "INSERT INTO job_definition (id, code, module, handler_key, is_active)"
                            " VALUES (:id, :code, :module, :code, true)"
                            " ON CONFLICT (code) DO UPDATE"
                            " SET module = excluded.module, is_active = true, modified_at = now()"
                            " RETURNING id"
                        ),
                        {"id": new_id(), "code": job.code, "module": job.module},
                    )
                ).scalar_one()
                trigger = (
                    await connection.execute(
                        text(
                            "SELECT id, interval_seconds FROM job_trigger"
                            " WHERE job_definition_id = :d"
                            " AND kind = 2 AND state <> 'unscheduled'"
                        ),
                        {"d": definition},
                    )
                ).one_or_none()
                seconds = int(job.every.total_seconds())
                if trigger is None:
                    await connection.execute(
                        text(
                            "INSERT INTO job_trigger (id, job_definition_id, kind,"
                            " interval_seconds,"
                            " misfire_policy, next_fire_at) VALUES (:id, :d, 2, :s, :m, :next)"
                        ),
                        {
                            "id": new_id(),
                            "d": definition,
                            "s": seconds,
                            "m": int(job.misfire),
                            "next": now + job.first_after,
                        },
                    )
                elif trigger.interval_seconds != seconds:
                    await connection.execute(
                        text(
                            "UPDATE job_trigger SET interval_seconds = :s, misfire_policy ="
                            " :m WHERE id = :id"
                        ),
                        {"id": trigger.id, "s": seconds, "m": int(job.misfire)},
                    )
            await connection.execute(
                text("UPDATE job_definition SET is_active = false WHERE NOT (code = ANY(:codes))"),
                {"codes": list(self._jobs)},
            )

    async def unschedule(self, code: str) -> None:
        async with self._engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE job_trigger SET state = 'unscheduled', modified_at = now() WHERE"
                    " job_definition_id = (SELECT id FROM job_definition WHERE code = :code)"
                ),
                {"code": code},
            )

    # Firing

    async def _due(self, connection: AsyncConnection) -> list[object]:
        return list(
            (
                await connection.execute(
                    text(
                        "SELECT t.id, t.kind, t.tenant_id, t.interval_seconds, t.misfire_policy,"
                        " t.next_fire_at, d.id AS definition_id, d.code"
                        " FROM job_trigger t JOIN job_definition d ON d.id = t.job_definition_id"
                        " WHERE t.state = 'scheduled' AND d.is_active AND t.next_fire_at <= :now"
                        " ORDER BY t.next_fire_at"
                    ),
                    {"now": self._clock()},
                )
            ).all()
        )

    async def run_due(self) -> int:
        """Fire every trigger that is due. Returns how many handler runs happened."""
        ran = 0
        async with self._engine.connect() as connection:
            due = await self._due(connection)
            await connection.rollback()
        for row in due:
            ran += await self._fire(row)
        return ran

    async def _fire(self, row: object) -> int:
        job = self._jobs.get(row.code)  # type: ignore[attr-defined]
        if job is None:
            return 0
        if row.kind == 1:  # type: ignore[attr-defined]
            return await self._fire_once(job, row)
        now = self._clock()
        interval = timedelta(seconds=row.interval_seconds)  # type: ignore[attr-defined]
        slot: datetime = row.next_fire_at  # type: ignore[attr-defined]
        slots: list[datetime] = []
        while slot <= now:
            slots.append(slot)
            slot += interval
        late = now - slots[0] > self._misfire_after
        policy = Misfire(row.misfire_policy)  # type: ignore[attr-defined]
        if not late:
            runs = [slots[-1]]
        elif policy is Misfire.SKIP:
            runs = []
        elif policy is Misfire.FIRE_NOW:
            runs = [slots[-1]]
        else:
            runs = slots
        async with self._engine.begin() as connection:
            moved = (
                await connection.execute(
                    text(
                        "UPDATE job_trigger SET next_fire_at = :next, modified_at = now()"
                        " WHERE id = :id AND next_fire_at = :was"
                    ),
                    {"id": row.id, "next": slot, "was": row.next_fire_at},  # type: ignore[attr-defined]
                )
            ).rowcount
            if not moved:
                return 0  # someone else fired it
            if late and policy is Misfire.SKIP:
                await connection.execute(
                    text(
                        "INSERT INTO job_fire (id, trigger_id, scheduled_for, fired_at,"
                        " completed_at, state)"
                        " VALUES (:id, :t, :at, :now, :now, 'misfired')"
                    ),
                    {"id": new_id(), "t": row.id, "at": slots[0], "now": now},  # type: ignore[attr-defined]
                )
        if runs:
            skip = await self._switched_off(row.definition_id)  # type: ignore[attr-defined]
            for scheduled_for in runs:
                await self._run(job, row.id, scheduled_for, PassScope(skip=skip))  # type: ignore[attr-defined]
        return len(runs)

    async def _fire_once(self, job: Job, row: object) -> int:
        """A run a person asked for: once, now, for one organization or for every one that
        has the job switched on. The trigger is used up before the run, so it never runs
        twice."""
        async with self._engine.begin() as connection:
            taken = (
                await connection.execute(
                    text(
                        "UPDATE job_trigger SET state = 'unscheduled', modified_at = now()"
                        " WHERE id = :id AND state = 'scheduled'"
                    ),
                    {"id": row.id},  # type: ignore[attr-defined]
                )
            ).rowcount
        if not taken:
            return 0
        tenant_id: UUID | None = row.tenant_id  # type: ignore[attr-defined]
        scope = (
            PassScope(skip=await self._switched_off(row.definition_id))  # type: ignore[attr-defined]
            if tenant_id is None
            else PassScope(only=frozenset({tenant_id}))
        )
        await self._run(job, row.id, row.next_fire_at, scope, tenant_id=tenant_id)  # type: ignore[attr-defined]
        return 1

    async def _switched_off(self, definition_id: object) -> frozenset[UUID]:
        """The organizations staff switched this job off for."""
        async with self._engine.connect() as connection:
            rows = await connection.execute(
                text(
                    "SELECT tenant_id FROM job_tenant_binding"
                    " WHERE job_definition_id = :d AND NOT is_enabled"
                ),
                {"d": definition_id},
            )
            found = frozenset(rows.scalars())
            await connection.rollback()
        return found

    async def _run(
        self,
        job: Job,
        trigger_id: object,
        scheduled_for: datetime,
        scope: PassScope,
        *,
        tenant_id: UUID | None = None,
    ) -> None:
        fire_id = new_id()
        async with self._engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO job_fire (id, trigger_id, tenant_id, scheduled_for, fired_at,"
                    " state) VALUES (:id, :t, :tenant, :at, :now, 'running')"
                ),
                {
                    "id": fire_id,
                    "t": trigger_id,
                    "tenant": tenant_id,
                    "at": scheduled_for,
                    "now": self._clock(),
                },
            )
        state, error = "succeeded", None
        organizations: TenantPass | None = None
        try:
            with pass_scope(scope):
                result = await job.run()
            if isinstance(result, TenantPass):
                organizations = result
        except Exception as exc:
            state, error = "failed", f"{type(exc).__name__}"[:1024]
            log.exception("job.failed", job=job.code)
        if organizations is not None:
            state = organizations.state
            if organizations.failed:
                # The error types only, each once, in the order first seen.
                types = dict.fromkeys(item.error_type for item in organizations.failures)
                error = ", ".join(types)[:1024]
                log.warning(
                    "job.organizations_failed",
                    job=job.code,
                    state=state,
                    tried=organizations.tried,
                    done=organizations.done,
                    failed=organizations.failed,
                )
        summary = organizations.summary() if organizations is not None else None
        async with self._engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE job_fire SET state = :state, error = :error, completed_at = :now,"
                    " organizations_tried = :tried, organizations_done = :done,"
                    " organizations_failed = :failed,"
                    " failed_organizations = CAST(:failures AS jsonb)"
                    " WHERE id = :id"
                ),
                {
                    "id": fire_id,
                    "state": state,
                    "error": error,
                    "now": self._clock(),
                    "tried": summary["tried"] if summary else None,
                    "done": summary["done"] if summary else None,
                    "failed": summary["failed"] if summary else None,
                    "failures": json.dumps(summary["failures"]) if summary else None,
                },
            )

    # Leadership

    async def run_forever(
        self, *, tick_seconds: float = 5.0, stop: Callable[[], bool] = lambda: False
    ) -> None:
        """Sync, then fire due jobs every tick while holding leadership."""
        await self.sync()
        while not stop():
            async with self._engine.connect() as leader:
                held = (
                    await leader.execute(
                        text("SELECT pg_try_advisory_lock(:k)"), {"k": _LEADER_LOCK}
                    )
                ).scalar()
                await leader.commit()
                if not held:
                    await asyncio.sleep(tick_seconds)
                    continue
                log.info("scheduler.leader")
                try:
                    while not stop():
                        try:
                            await self.run_due()
                        except Exception:
                            log.exception("scheduler.tick_failed")
                        await asyncio.sleep(tick_seconds)
                finally:
                    await leader.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _LEADER_LOCK})
                    await leader.commit()
