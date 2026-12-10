"""Check runs and re-evaluations in the tenant's database (t_0104). A run is only added."""

from __future__ import annotations

import builtins
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.rules.domain.results import result_from
from connect.modules.rules.domain.runs import (
    CheckRun,
    JobState,
    ReevaluatedOrder,
    Reevaluation,
    RunLine,
    pins_of,
    trigger_of,
)
from connect.modules.rules.infrastructure.models import CheckRunRow, ReevaluationRow

_STATES: tuple[JobState, ...] = ("running", "done", "failed")


def _state(value: str) -> JobState:
    for state in _STATES:
        if state == value:
            return state
    return "failed"


def _line_data(line: RunLine) -> dict[str, Any]:
    return {
        "key": line.key,
        "label": line.label,
        "engine": line.engine,
        "result": line.result,
        "severity": line.severity,
        "own": line.own,
        "detail": line.detail,
    }


def _line(data: dict[str, Any]) -> RunLine:
    return RunLine(
        key=str(data.get("key") or ""),
        label=str(data.get("label") or ""),
        engine=str(data.get("engine") or ""),
        result=result_from(data.get("result")),
        severity=str(data.get("severity") or ""),
        own=str(data.get("own") or ""),
        detail=str(data.get("detail") or ""),
    )


def _run(row: CheckRunRow) -> CheckRun:
    return CheckRun(
        id=row.id,
        tenant_id=row.tenant_id,
        order_id=row.order_id,
        trigger=trigger_of(row.trigger),
        at=row.at,
        lines=tuple(_line(item) for item in row.lines or []),
        pins=pins_of(row.pins or {}),
        claim_id=row.claim_id,
        status=row.status,
        by_user=row.by_user,
        reevaluation_id=row.reevaluation_id,
        note=row.note,
    )


def _order_data(found: ReevaluatedOrder) -> dict[str, Any]:
    return {
        "order_id": str(found.order_id),
        "failing": list(found.failing),
        "blocking": list(found.blocking),
        "review": list(found.review),
    }


def _job_values(job: Reevaluation) -> dict[str, Any]:
    return {
        "tenant_id": job.tenant_id,
        "state": job.state,
        "reason": job.reason,
        "scope": dict(job.scope),
        "rule_set_id": job.rule_set_id,
        "check_key": job.check_key,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
        "by_user": job.by_user,
        "scanned": job.scanned,
        "limited": job.limited,
        "orders": [_order_data(o) for o in job.orders],
        "error": job.error,
    }


def _job(row: ReevaluationRow) -> Reevaluation:
    return Reevaluation(
        id=row.id,
        tenant_id=row.tenant_id,
        state=_state(row.state),
        reason=row.reason,
        scope={str(k): str(v) for k, v in (row.scope or {}).items()},
        started_at=row.started_at,
        by_user=row.by_user,
        rule_set_id=row.rule_set_id,
        check_key=row.check_key,
        finished_at=row.finished_at,
        scanned=row.scanned,
        limited=row.limited,
        orders=tuple(
            ReevaluatedOrder(
                order_id=UUID(str(o["order_id"])),
                failing=tuple(str(k) for k in o.get("failing") or []),
                blocking=tuple(str(k) for k in o.get("blocking") or []),
                review=tuple(str(k) for k in o.get("review") or []),
            )
            for o in row.orders or []
        ),
        error=row.error,
    )


class SqlRunStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_run(self, run: CheckRun) -> None:
        self._session.add(
            CheckRunRow(
                id=run.id,
                tenant_id=run.tenant_id,
                order_id=run.order_id,
                claim_id=run.claim_id,
                trigger=run.trigger,
                at=run.at,
                status=run.status,
                lines=[_line_data(line) for line in run.lines],
                pins=run.pins.data(),
                by_user=run.by_user,
                reevaluation_id=run.reevaluation_id,
                note=run.note[:500],
            )
        )
        await self._session.flush()

    async def runs(
        self,
        tenant_id: UUID,
        *,
        order_id: UUID | None = None,
        since: datetime | None = None,
        limit: int = 100,
    ) -> builtins.list[CheckRun]:
        query = select(CheckRunRow).where(CheckRunRow.tenant_id == tenant_id)
        if order_id is not None:
            query = query.where(CheckRunRow.order_id == order_id)
        if since is not None:
            query = query.where(CheckRunRow.at >= since)
        rows = await self._session.scalars(
            query.order_by(CheckRunRow.at.desc()).limit(max(1, min(limit, 5000)))
        )
        return [_run(row) for row in rows]

    async def add_reevaluation(self, job: Reevaluation) -> None:
        self._session.add(ReevaluationRow(id=job.id, **_job_values(job)))
        await self._session.flush()

    async def save_reevaluation(self, job: Reevaluation) -> None:
        values = _job_values(job)
        update = {k: v for k, v in values.items() if k != "tenant_id"}
        await self._session.execute(
            insert(ReevaluationRow)
            .values(id=job.id, **values)
            .on_conflict_do_update(index_elements=[ReevaluationRow.id], set_=update)
        )

    async def reevaluation(self, tenant_id: UUID, job_id: UUID) -> Reevaluation | None:
        row = await self._session.scalar(
            select(ReevaluationRow)
            .where(ReevaluationRow.tenant_id == tenant_id, ReevaluationRow.id == job_id)
            .execution_options(populate_existing=True)
        )
        return _job(row) if row is not None else None

    async def reevaluations(self, tenant_id: UUID, limit: int = 50) -> builtins.list[Reevaluation]:
        rows = await self._session.scalars(
            select(ReevaluationRow)
            .where(ReevaluationRow.tenant_id == tenant_id)
            .order_by(ReevaluationRow.started_at.desc())
            .limit(max(1, min(limit, 200)))
            .execution_options(populate_existing=True)
        )
        return [_job(row) for row in rows]
