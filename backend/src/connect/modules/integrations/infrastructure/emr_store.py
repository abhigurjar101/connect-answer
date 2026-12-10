"""The order-system switches, external ids and operation history in the tenant's database
(t_0113). A link is kept once per system, kind and record (`ON CONFLICT DO NOTHING`, then
the kept one is read back); history rows are added, and a pending one finished once."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.integrations.domain.emr import (
    LINK_KINDS,
    OPERATION_STATES,
    ExternalLink,
    FieldRule,
    LinkKind,
    Operation,
    OperationRecord,
    OperationState,
    SystemSettings,
    format_of,
    operation_of,
)
from connect.modules.integrations.domain.records import one_of
from connect.modules.integrations.infrastructure.models import (
    EmrLinkRow,
    EmrOperationRow,
    EmrSettingsRow,
)


def _rules(rows: list[dict[str, Any]]) -> tuple[FieldRule, ...]:
    return tuple(
        FieldRule(
            source=str(row.get("source", "")),
            target=str(row.get("target", "")),
            required=bool(row.get("required", False)),
            format=format_of(row.get("format", "as_is")),
        )
        for row in rows
    )


def _settings(row: EmrSettingsRow) -> SystemSettings:
    return SystemSettings(
        tenant_id=row.tenant_id,
        system=row.system,
        enabled=tuple(operation_of(op) for op in row.enabled),
        field_map=_rules(row.field_map),
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


def _operation(row: EmrOperationRow) -> OperationRecord:
    state: OperationState = one_of(row.state, OPERATION_STATES, "an operation state")
    return OperationRecord(
        id=row.id,
        tenant_id=row.tenant_id,
        system=row.system,
        operation=operation_of(row.operation),
        idempotency_key=row.idempotency_key,
        record_type=row.record_type,
        record_id=row.record_id,
        state=state,
        started_at=row.started_at,
        attempt=row.attempt,
        by_user=row.by_user,
        by_module=row.by_module,
        external_id=row.external_id,
        patient_external_id=row.patient_external_id,
        already=row.already,
        problem=row.problem,
        work_item_id=row.work_item_id,
        finished_at=row.finished_at,
    )


def _link(row: EmrLinkRow) -> ExternalLink:
    kind: LinkKind = one_of(row.kind, LINK_KINDS, "a link kind")
    return ExternalLink(
        id=row.id,
        tenant_id=row.tenant_id,
        system=row.system,
        kind=kind,
        record_type=row.record_type,
        record_id=row.record_id,
        external_id=row.external_id,
        created_at=row.created_at,
        operation_id=row.operation_id,
        patient_external_id=row.patient_external_id,
    )


class SqlEmrStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def settings(self, tenant_id: UUID, system: str) -> SystemSettings | None:
        row = await self._session.get(EmrSettingsRow, (tenant_id, system))
        return _settings(row) if row is not None else None

    async def save_settings(self, settings: SystemSettings) -> None:
        values: dict[str, Any] = {
            "enabled": list(settings.enabled),
            "field_map": [
                {
                    "source": rule.source,
                    "target": rule.target,
                    "required": rule.required,
                    "format": rule.format,
                }
                for rule in settings.field_map
            ],
            "updated_at": settings.updated_at,
            "updated_by": settings.updated_by,
        }
        await self._session.execute(
            insert(EmrSettingsRow)
            .values(tenant_id=settings.tenant_id, system=settings.system, **values)
            .on_conflict_do_update(index_elements=["tenant_id", "system"], set_=values)
        )

    async def add_operation(self, record: OperationRecord) -> None:
        self._session.add(
            EmrOperationRow(
                id=record.id,
                tenant_id=record.tenant_id,
                system=record.system,
                operation=record.operation,
                idempotency_key=record.idempotency_key,
                record_type=record.record_type,
                record_id=record.record_id,
                state=record.state,
                attempt=record.attempt,
                by_user=record.by_user,
                by_module=record.by_module,
                external_id=record.external_id,
                patient_external_id=record.patient_external_id,
                already=record.already,
                problem=record.problem,
                work_item_id=record.work_item_id,
                started_at=record.started_at,
                finished_at=record.finished_at,
            )
        )
        await self._session.flush()

    async def finish_operation(self, record: OperationRecord) -> None:
        await self._session.execute(
            update(EmrOperationRow)
            .where(
                EmrOperationRow.tenant_id == record.tenant_id,
                EmrOperationRow.id == record.id,
                EmrOperationRow.state == "pending",
            )
            .values(
                state=record.state,
                external_id=record.external_id,
                patient_external_id=record.patient_external_id,
                already=record.already,
                problem=record.problem,
                work_item_id=record.work_item_id,
                finished_at=record.finished_at,
            )
            .execution_options(synchronize_session=False)
        )
        await self._session.flush()

    def _of_key(self, tenant_id: UUID, system: str, operation: Operation, key: str) -> Any:
        return select(EmrOperationRow).where(
            EmrOperationRow.tenant_id == tenant_id,
            EmrOperationRow.system == system,
            EmrOperationRow.operation == operation,
            EmrOperationRow.idempotency_key == key,
        )

    async def latest_operation(
        self,
        tenant_id: UUID,
        system: str,
        operation: Operation,
        key: str,
        *,
        state: OperationState | None = None,
    ) -> OperationRecord | None:
        query = self._of_key(tenant_id, system, operation, key)
        if state is not None:
            query = query.where(EmrOperationRow.state == state)
        row = await self._session.scalar(
            query.order_by(EmrOperationRow.attempt.desc(), EmrOperationRow.started_at.desc())
            .limit(1)
            .execution_options(populate_existing=True)
        )
        return _operation(row) if row is not None else None

    async def pending_operations(
        self, tenant_id: UUID, system: str, operation: Operation, key: str
    ) -> builtins.list[OperationRecord]:
        rows = await self._session.scalars(
            self._of_key(tenant_id, system, operation, key)
            .where(EmrOperationRow.state == "pending")
            .execution_options(populate_existing=True)
        )
        return [_operation(row) for row in rows]

    async def attempts(self, tenant_id: UUID, system: str, operation: Operation, key: str) -> int:
        found = await self._session.scalar(
            select(func.count()).where(
                EmrOperationRow.tenant_id == tenant_id,
                EmrOperationRow.system == system,
                EmrOperationRow.operation == operation,
                EmrOperationRow.idempotency_key == key,
            )
        )
        return int(found or 0)

    async def operations(
        self,
        tenant_id: UUID,
        *,
        system: str | None,
        record_type: str | None,
        record_id: UUID | None,
        states: Sequence[str],
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[OperationRecord], int]:
        conditions: list[Any] = [EmrOperationRow.tenant_id == tenant_id]
        if system is not None:
            conditions.append(EmrOperationRow.system == system)
        if record_type is not None:
            conditions.append(EmrOperationRow.record_type == record_type)
        if record_id is not None:
            conditions.append(EmrOperationRow.record_id == record_id)
        if states:
            conditions.append(EmrOperationRow.state.in_(list(states)))
        total = await self._session.scalar(select(func.count()).where(*conditions))
        rows = await self._session.scalars(
            select(EmrOperationRow)
            .where(*conditions)
            .order_by(EmrOperationRow.started_at.desc(), EmrOperationRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [_operation(row) for row in rows], int(total or 0)

    async def link(
        self, tenant_id: UUID, system: str, kind: LinkKind, record_type: str, record_id: UUID
    ) -> ExternalLink | None:
        row = await self._session.scalar(
            select(EmrLinkRow).where(
                EmrLinkRow.tenant_id == tenant_id,
                EmrLinkRow.system == system,
                EmrLinkRow.kind == kind,
                EmrLinkRow.record_type == record_type,
                EmrLinkRow.record_id == record_id,
            )
        )
        return _link(row) if row is not None else None

    async def add_link(self, link: ExternalLink) -> ExternalLink:
        await self._session.execute(
            insert(EmrLinkRow)
            .values(
                id=link.id,
                tenant_id=link.tenant_id,
                system=link.system,
                kind=link.kind,
                record_type=link.record_type,
                record_id=link.record_id,
                external_id=link.external_id,
                patient_external_id=link.patient_external_id,
                operation_id=link.operation_id,
                created_at=link.created_at,
            )
            .on_conflict_do_nothing()
        )
        kept = await self.link(
            link.tenant_id, link.system, link.kind, link.record_type, link.record_id
        )
        return kept or link

    async def links_of(
        self, tenant_id: UUID, record_type: str, record_id: UUID
    ) -> builtins.list[ExternalLink]:
        rows = await self._session.scalars(
            select(EmrLinkRow)
            .where(
                EmrLinkRow.tenant_id == tenant_id,
                EmrLinkRow.record_type == record_type,
                EmrLinkRow.record_id == record_id,
            )
            .order_by(EmrLinkRow.created_at, EmrLinkRow.kind)
        )
        return [_link(row) for row in rows]
