"""Load runs, their problems and the loader's entries in the tenant's database.

A fingerprint is keyed by the organization's own field key (`FieldCipher.lookup`), so a
row's fingerprint cannot be matched against a list of guesses without that key.
"""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.loader.domain.runs import (
    RUN_MODES,
    RUN_STATUSES,
    Entry,
    Problem,
    Run,
    RunMode,
    RunStatus,
)
from connect.modules.loader.infrastructure.models import EntryRow, ProblemRow, RunRow
from connect.platform.persistence.field_keys import field_cipher

_PURPOSE = b"loader:fingerprint"


def _mode(value: str) -> RunMode:
    for mode in RUN_MODES:
        if mode == value:
            return mode
    return "validate"


def _status(value: str) -> RunStatus:
    for status in RUN_STATUSES:
        if status == value:
            return status
    return "failed"


def _run(row: RunRow) -> Run:
    return Run(
        id=row.id,
        tenant_id=row.tenant_id,
        mode=_mode(row.mode),
        status=_status(row.status),
        folder=row.folder,
        created_at=row.created_at,
        updated_at=row.updated_at,
        source_system=row.source_system,
        manifest_sha256=row.manifest_sha256,
        counts={k: dict(v) for k, v in row.counts.items()},
        problem_count=row.problem_count,
        message=row.message,
        finished_at=row.finished_at,
        run_by=row.run_by,
    )


def _run_values(run: Run) -> dict[str, object]:
    return {
        "status": run.status,
        "source_system": run.source_system,
        "manifest_sha256": run.manifest_sha256,
        "counts": {k: dict(v) for k, v in run.counts.items()},
        "problem_count": run.problem_count,
        "message": run.message,
        "updated_at": run.updated_at,
        "finished_at": run.finished_at,
    }


class SqlLoaderStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_run(self, run: Run) -> None:
        self._session.add(
            RunRow(
                id=run.id,
                tenant_id=run.tenant_id,
                mode=run.mode,
                folder=run.folder,
                run_by=run.run_by,
                created_at=run.created_at,
                **_run_values(run),
            )
        )
        await self._session.flush()

    async def save_run(self, run: Run) -> None:
        await self._session.execute(
            update(RunRow)
            .where(RunRow.tenant_id == run.tenant_id, RunRow.id == run.id)
            .values(**_run_values(run))
        )

    async def get_run(self, tenant_id: UUID, run_id: UUID) -> Run | None:
        row = await self._session.scalar(
            select(RunRow)
            .where(RunRow.tenant_id == tenant_id, RunRow.id == run_id)
            .execution_options(populate_existing=True)
        )
        return _run(row) if row is not None else None

    async def runs(self, tenant_id: UUID, *, limit: int, offset: int) -> builtins.list[Run]:
        rows = await self._session.scalars(
            select(RunRow)
            .where(RunRow.tenant_id == tenant_id)
            .order_by(RunRow.created_at.desc(), RunRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [_run(r) for r in rows]

    async def add_problems(self, run: Run, problems: Sequence[Problem]) -> None:
        if not problems:
            return
        await self._session.execute(
            insert(ProblemRow).values(
                [
                    {
                        "id": uuid4(),
                        "tenant_id": run.tenant_id,
                        "run_id": run.id,
                        "kind": p.kind,
                        "row_number": p.row,
                        "field": p.field,
                        "reason": p.reason,
                    }
                    for p in problems
                ]
            )
        )

    async def problems(
        self, tenant_id: UUID, run_id: UUID, *, limit: int, offset: int
    ) -> builtins.list[Problem]:
        rows = await self._session.scalars(
            select(ProblemRow)
            .where(ProblemRow.tenant_id == tenant_id, ProblemRow.run_id == run_id)
            .order_by(ProblemRow.seq)
            .limit(limit)
            .offset(offset)
        )
        return [
            Problem(kind=r.kind, row=r.row_number, field=r.field, reason=r.reason) for r in rows
        ]

    async def entries(self, tenant_id: UUID, kind: str) -> dict[str, Entry]:
        rows = await self._session.scalars(
            select(EntryRow)
            .where(EntryRow.tenant_id == tenant_id, EntryRow.kind == kind)
            .execution_options(populate_existing=True)
        )
        return {
            r.legacy_id: Entry(
                tenant_id=r.tenant_id,
                kind=r.kind,
                legacy_id=r.legacy_id,
                record_id=r.record_id,
                row_hash=r.row_hash,
                record_stamp=r.record_stamp,
                run_id=r.run_id,
                loaded_at=r.loaded_at,
                updated_at=r.updated_at,
            )
            for r in rows
        }

    async def put_entry(self, entry: Entry) -> None:
        values = {
            "record_id": entry.record_id,
            "row_hash": entry.row_hash,
            "record_stamp": entry.record_stamp,
            "run_id": entry.run_id,
            "updated_at": entry.updated_at,
        }
        statement = insert(EntryRow).values(
            tenant_id=entry.tenant_id,
            kind=entry.kind,
            legacy_id=entry.legacy_id,
            loaded_at=entry.loaded_at,
            **values,
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[EntryRow.tenant_id, EntryRow.kind, EntryRow.legacy_id],
                set_=values,
            )
        )

    async def fingerprint(self, text: str) -> str:
        cipher = await field_cipher(self._session)
        return cipher.lookup(text, _PURPOSE).hex()

    def savepoint(self) -> AbstractAsyncContextManager[object]:
        return self._session.begin_nested()

    async def commit(self) -> None:
        await self._session.commit()
