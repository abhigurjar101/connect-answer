"""Staged batches and their rows in the tenant's database; saved mappings in the platform
database.

A row's values are sealed with the organization's own field key (`FieldCipher.seal`),
bound to the batch and the line, so they cannot be read or moved to another row without
that key. Problems are kept in words, never with a value.
"""

from __future__ import annotations

import builtins
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.loader.domain.staging import (
    BATCH_SOURCES,
    BATCH_STATUSES,
    JOB_ACTIONS,
    JOB_STATES,
    Batch,
    BatchJob,
    BatchSource,
    BatchStatus,
    JobAction,
    JobState,
    RowIssue,
    SavedMapping,
    StagedRow,
)
from connect.modules.loader.infrastructure.models import (
    BatchModel,
    BatchRowModel,
    SavedMappingModel,
)
from connect.platform.persistence.field_keys import field_cipher

_CHUNK = 1000


def _where(batch_id: UUID, line: int) -> bytes:
    return b"loader_batch_rows:" + batch_id.bytes + line.to_bytes(4, "big")


def _status(value: str) -> BatchStatus:
    for status in BATCH_STATUSES:
        if status == value:
            return status
    return "staged"


def _source(value: str) -> BatchSource:
    for source in BATCH_SOURCES:
        if source == value:
            return source
    return "upload"


def _when(value: Any) -> datetime | None:
    return datetime.fromisoformat(value) if isinstance(value, str) and value else None


def _job(row: BatchModel) -> BatchJob | None:
    found: dict[str, Any] = dict(row.job or {})
    action: JobAction | None = None
    for a in JOB_ACTIONS:
        if a == found.get("action"):
            action = a
    state: JobState | None = None
    for st in JOB_STATES:
        if st == row.job_state:
            state = st
    queued_at = _when(found.get("queued_at"))
    if action is None or state is None or state == "idle" or queued_at is None:
        return None
    expected = found.get("expected_rows")
    return BatchJob(
        action=action,
        state=state,
        queued_by=str(found.get("queued_by", "")),
        queued_at=queued_at,
        expected_rows=int(expected) if isinstance(expected, int) else None,
        started_at=_when(found.get("started_at")),
        finished_at=_when(found.get("finished_at")),
        heartbeat_at=row.job_heartbeat_at,
        phase=row.job_phase,
        done=row.job_done,
        total=row.job_total,
        message=str(found.get("message", "")),
    )


def _job_values(job: BatchJob | None) -> dict[str, object]:
    if job is None:
        return {"job": {}, "job_state": "idle"}
    return {
        "job": {
            "action": job.action,
            "queued_by": job.queued_by,
            "queued_at": job.queued_at.isoformat(),
            "expected_rows": job.expected_rows,
            "started_at": job.started_at.isoformat() if job.started_at else None,
            "finished_at": job.finished_at.isoformat() if job.finished_at else None,
            "message": job.message[:300],
        },
        "job_state": job.state,
        "job_heartbeat_at": job.heartbeat_at,
        "job_phase": job.phase,
        "job_done": job.done,
        "job_total": job.total,
    }


def _issues(found: Any) -> tuple[RowIssue, ...]:
    return tuple(
        RowIssue(str(item.get("field", "")), str(item.get("reason", ""))) for item in found or []
    )


def _plain(issues: Sequence[RowIssue]) -> list[dict[str, str]]:
    return [{"field": i.field, "reason": i.reason[:300]} for i in issues]


def _batch(row: BatchModel) -> Batch:
    return Batch(
        id=row.id,
        tenant_id=row.tenant_id,
        kind=row.kind,
        file_name=row.file_name,
        source=_source(row.source),
        header=tuple(row.header),
        mapping=dict(row.mapping),
        row_count=row.row_count,
        status=_status(row.status),
        created_by=row.created_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
        keep_until=row.keep_until,
        source_bucket=row.source_bucket,
        source_key=row.source_key,
        dropped=tuple(row.dropped),
        error_rows=row.error_rows,
        file_problems=_issues(row.file_problems),
        estimate=dict(row.estimate),
        validated_run_id=row.validated_run_id,
        load_run_id=row.load_run_id,
        reconcile_run_id=row.reconcile_run_id,
        loaded_counts=dict(row.loaded_counts),
        reconciled_counts=dict(row.reconciled_counts),
        cleared_at=row.cleared_at,
        cleared_reason=row.cleared_reason,
        job=_job(row),
    )


def _values(batch: Batch) -> dict[str, object]:
    return {
        "mapping": dict(batch.mapping),
        "status": batch.status,
        "error_rows": batch.error_rows,
        "file_problems": _plain(batch.file_problems),
        "estimate": dict(batch.estimate),
        "loaded_counts": dict(batch.loaded_counts),
        "reconciled_counts": dict(batch.reconciled_counts),
        "validated_run_id": batch.validated_run_id,
        "load_run_id": batch.load_run_id,
        "reconcile_run_id": batch.reconcile_run_id,
        "updated_at": batch.updated_at,
        "keep_until": batch.keep_until,
        "cleared_at": batch.cleared_at,
        "cleared_reason": batch.cleared_reason,
        **_job_values(batch.job),
    }


class SqlBatchStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _seal(self, batch_id: UUID, line: int, cells: Sequence[str]) -> bytes:
        cipher = await field_cipher(self._session)
        return cipher.seal(json.dumps(list(cells)), _where(batch_id, line))

    async def add_batch(self, batch: Batch, rows: Sequence[StagedRow]) -> None:
        self._session.add(
            BatchModel(
                id=batch.id,
                tenant_id=batch.tenant_id,
                kind=batch.kind,
                file_name=batch.file_name,
                source=batch.source,
                source_bucket=batch.source_bucket,
                source_key=batch.source_key,
                header=list(batch.header),
                dropped=list(batch.dropped),
                row_count=batch.row_count,
                created_by=batch.created_by,
                created_at=batch.created_at,
                **_values(batch),
            )
        )
        await self._session.flush()
        cipher = await field_cipher(self._session)
        for start in range(0, len(rows), _CHUNK):
            await self._session.execute(
                insert(BatchRowModel).values(
                    [
                        {
                            "tenant_id": batch.tenant_id,
                            "batch_id": batch.id,
                            "line": row.line,
                            "cells": cipher.seal(
                                json.dumps(list(row.cells)), _where(batch.id, row.line)
                            ),
                            "problems": [],
                            "has_problems": False,
                            "edited": False,
                        }
                        for row in rows[start : start + _CHUNK]
                    ]
                )
            )

    async def save_batch(self, batch: Batch) -> None:
        await self._session.execute(
            update(BatchModel)
            .where(BatchModel.tenant_id == batch.tenant_id, BatchModel.id == batch.id)
            .values(**_values(batch))
        )

    async def get_batch(self, tenant_id: UUID, batch_id: UUID) -> Batch | None:
        row = await self._session.scalar(
            select(BatchModel)
            .where(BatchModel.tenant_id == tenant_id, BatchModel.id == batch_id)
            .execution_options(populate_existing=True)
        )
        return _batch(row) if row is not None else None

    async def batches(self, tenant_id: UUID, *, limit: int, offset: int) -> builtins.list[Batch]:
        rows = await self._session.scalars(
            select(BatchModel)
            .where(BatchModel.tenant_id == tenant_id)
            .order_by(BatchModel.created_at.desc(), BatchModel.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [_batch(r) for r in rows]

    async def rows(
        self,
        tenant_id: UUID,
        batch_id: UUID,
        *,
        lines: Sequence[int] | None = None,
        only_problems: bool = False,
        limit: int | None = None,
        offset: int = 0,
    ) -> builtins.list[StagedRow]:
        query = select(BatchRowModel).where(
            BatchRowModel.tenant_id == tenant_id, BatchRowModel.batch_id == batch_id
        )
        if lines is not None:
            query = query.where(BatchRowModel.line.in_(list(lines)))
        if only_problems:
            query = query.where(BatchRowModel.has_problems.is_(True))
        query = query.order_by(BatchRowModel.line).offset(offset)
        if limit is not None:
            query = query.limit(limit)
        found = await self._session.scalars(query.execution_options(populate_existing=True))
        cipher = await field_cipher(self._session)
        return [
            StagedRow(
                line=r.line,
                cells=tuple(json.loads(cipher.open(r.cells, _where(batch_id, r.line)))),
                problems=_issues(r.problems),
                edited=r.edited,
            )
            for r in found
        ]

    async def count_rows(
        self, tenant_id: UUID, batch_id: UUID, *, only_problems: bool = False
    ) -> int:
        query = select(func.count()).where(
            BatchRowModel.tenant_id == tenant_id, BatchRowModel.batch_id == batch_id
        )
        if only_problems:
            query = query.where(BatchRowModel.has_problems.is_(True))
        return int(await self._session.scalar(query) or 0)

    async def put_cells(
        self, tenant_id: UUID, batch_id: UUID, line: int, cells: Sequence[str]
    ) -> None:
        await self._session.execute(
            update(BatchRowModel)
            .where(
                BatchRowModel.tenant_id == tenant_id,
                BatchRowModel.batch_id == batch_id,
                BatchRowModel.line == line,
            )
            .values(cells=await self._seal(batch_id, line, cells), edited=True)
        )

    async def set_problems(
        self,
        tenant_id: UUID,
        batch_id: UUID,
        problems: Mapping[int, Sequence[RowIssue]],
        *,
        all_rows: bool,
    ) -> None:
        mine = (BatchRowModel.tenant_id == tenant_id, BatchRowModel.batch_id == batch_id)
        if all_rows:
            await self._session.execute(
                update(BatchRowModel)
                .where(*mine, BatchRowModel.has_problems.is_(True))
                .values(problems=[], has_problems=False)
            )
        for line, issues in problems.items():
            if all_rows and not issues:
                continue
            await self._session.execute(
                update(BatchRowModel)
                .where(*mine, BatchRowModel.line == line)
                .values(problems=_plain(issues), has_problems=bool(issues))
            )

    async def delete_rows(self, tenant_id: UUID, batch_id: UUID) -> None:
        await self._session.execute(
            delete(BatchRowModel).where(
                BatchRowModel.tenant_id == tenant_id, BatchRowModel.batch_id == batch_id
            )
        )

    async def due(self, tenant_id: UUID, now: datetime) -> builtins.list[Batch]:
        rows = await self._session.scalars(
            select(BatchModel)
            .where(
                BatchModel.tenant_id == tenant_id,
                BatchModel.status != "cleared",
                BatchModel.keep_until < now,
            )
            .order_by(BatchModel.keep_until)
            .limit(500)
        )
        return [_batch(r) for r in rows]

    async def queued(self, tenant_id: UUID) -> builtins.list[Batch]:
        rows = await self._session.scalars(
            select(BatchModel)
            .where(BatchModel.tenant_id == tenant_id, BatchModel.job_state == "queued")
            .order_by(BatchModel.updated_at, BatchModel.id)
            .limit(50)
            .execution_options(populate_existing=True)
        )
        return [_batch(r) for r in rows]

    async def claim(self, tenant_id: UUID, batch_id: UUID, now: datetime) -> bool:
        found = await self.get_batch(tenant_id, batch_id)
        if found is None or found.job is None or found.job.state != "queued":
            return False
        running = replace(found.job, state="running", started_at=now, heartbeat_at=now)
        taken = await self._session.execute(
            update(BatchModel)
            .where(
                BatchModel.tenant_id == tenant_id,
                BatchModel.id == batch_id,
                BatchModel.job_state == "queued",
            )
            .values(**_job_values(running))
        )
        return bool(getattr(taken, "rowcount", 0))

    async def stalled(self, tenant_id: UUID, before: datetime) -> builtins.list[Batch]:
        rows = await self._session.scalars(
            select(BatchModel)
            .where(
                BatchModel.tenant_id == tenant_id,
                BatchModel.job_state == "running",
                BatchModel.job_heartbeat_at < before,
            )
            .limit(50)
            .execution_options(populate_existing=True)
        )
        return [_batch(r) for r in rows]

    async def commit(self) -> None:
        await self._session.commit()

    async def rollback(self) -> None:
        await self._session.rollback()


class SqlProgressSink:
    """How far a running job is, written on a session of its own and committed at once,
    so the batch page sees it while the job's own work is not committed yet."""

    def __init__(self, session: AsyncSession, now: Callable[[], datetime]) -> None:
        self._session = session
        self._now = now

    async def progress(
        self, tenant_id: UUID, batch_id: UUID, phase: str, done: int, total: int
    ) -> None:
        await self._session.execute(
            update(BatchModel)
            .where(
                BatchModel.tenant_id == tenant_id,
                BatchModel.id == batch_id,
                BatchModel.job_state == "running",
            )
            .values(
                job_phase=phase[:20],
                job_done=max(0, done),
                job_total=max(0, total),
                job_heartbeat_at=self._now(),
            )
        )
        await self._session.commit()


def _mapping(row: SavedMappingModel) -> SavedMapping:
    return SavedMapping(
        id=row.id,
        kind=row.kind,
        name=row.name,
        mapping=dict(row.mapping),
        created_by=row.created_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class SqlMappingStore:
    """On a platform session; the caller commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def mappings(self, kind: str | None) -> builtins.list[SavedMapping]:
        query = select(SavedMappingModel).order_by(SavedMappingModel.kind, SavedMappingModel.name)
        if kind is not None:
            query = query.where(SavedMappingModel.kind == kind)
        return [_mapping(r) for r in await self._session.scalars(query.limit(500))]

    async def get(self, mapping_id: UUID) -> SavedMapping | None:
        row = await self._session.get(SavedMappingModel, mapping_id)
        return _mapping(row) if row is not None else None

    async def save(self, mapping: SavedMapping) -> SavedMapping:
        statement = insert(SavedMappingModel).values(
            id=mapping.id,
            kind=mapping.kind,
            name=mapping.name,
            mapping=dict(mapping.mapping),
            created_by=mapping.created_by,
            created_at=mapping.created_at,
            updated_at=mapping.updated_at,
        )
        row = await self._session.scalar(
            statement.on_conflict_do_update(
                index_elements=[SavedMappingModel.kind, SavedMappingModel.name],
                set_={"mapping": dict(mapping.mapping), "updated_at": mapping.updated_at},
            )
            .returning(SavedMappingModel)
            .execution_options(populate_existing=True)
        )
        assert row is not None
        return _mapping(row)

    async def delete(self, mapping_id: UUID) -> bool:
        found = await self._session.execute(
            delete(SavedMappingModel).where(SavedMappingModel.id == mapping_id)
        )
        return bool(getattr(found, "rowcount", 0))
