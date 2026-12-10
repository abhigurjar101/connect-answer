"""A client's workflow definitions, the records' instances and their history in the
tenant's database (t_0030).

The database refuses two versions with one number for a record type, two approved versions
of one record type, and two instances for one record. An owner's default is installed with
"insert unless there", so two first uses at the same time install it once.
"""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import and_, false, func, not_, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.workflows.domain.workflows import (
    Definition,
    DefinitionLine,
    DefinitionSource,
    Instance,
    InstanceLine,
    InstanceSource,
    Move,
    RunStatus,
    Stage,
    State,
    Timer,
    definition_action_of,
    definition_origin_of,
    instance_action_of,
    line_origin_of,
    origin_of,
    stage_kind_of,
    state_of,
    unit_of,
)
from connect.modules.workflows.infrastructure.models import (
    DefinitionHistoryRow,
    DefinitionRow,
    InstanceHistoryRow,
    InstanceRow,
)


def _definition_source(value: str) -> DefinitionSource:
    return "default" if value == "default" else "legacy" if value == "legacy" else "person"


def _instance_source(value: str) -> InstanceSource:
    return "backfill" if value == "backfill" else "legacy" if value == "legacy" else "owner"


def stages_json(stages: Sequence[Stage]) -> list[dict[str, Any]]:
    return [
        {
            "key": stage.key,
            "label": stage.label,
            "order": stage.order,
            "kind": stage.kind,
            "active": stage.active,
        }
        for stage in stages
    ]


def moves_json(moves: Sequence[Move]) -> list[dict[str, Any]]:
    return [
        {
            "from": move.from_stage,
            "to": move.to_stage,
            "by": sorted(move.by),
            "reason_required": move.reason_required,
            "checks": list(move.checks),
            "after": {"amount": move.after.amount, "unit": move.after.unit}
            if move.after is not None
            else None,
        }
        for move in moves
    ]


def _stages(value: object) -> tuple[Stage, ...]:
    rows = cast(list[dict[str, Any]], value or [])
    return tuple(
        Stage(
            key=str(row["key"]),
            label=str(row["label"]),
            order=int(row.get("order", 0)),
            kind=stage_kind_of(row["kind"]),
            active=bool(row.get("active", True)),
        )
        for row in rows
    )


def _moves(value: object) -> tuple[Move, ...]:
    rows = cast(list[dict[str, Any]], value or [])
    found: list[Move] = []
    for row in rows:
        after = cast(dict[str, Any] | None, row.get("after"))
        found.append(
            Move(
                from_stage=str(row["from"]),
                to_stage=str(row["to"]),
                by=frozenset(origin_of(v) for v in cast(list[str], row.get("by") or [])),
                reason_required=bool(row.get("reason_required", False)),
                checks=tuple(str(v) for v in cast(list[str], row.get("checks") or [])),
                after=Timer(int(after["amount"]), unit_of(after["unit"])) if after else None,
            )
        )
    return tuple(found)


def definition_of(row: DefinitionRow) -> Definition:
    return Definition(
        id=row.id,
        tenant_id=row.tenant_id,
        owner=row.owner,
        record_type=row.record_type,
        name=row.name,
        version=row.version,
        state=state_of(row.state),
        stages=_stages(row.stages),
        moves=_moves(row.moves),
        created_at=row.created_at,
        updated_at=row.updated_at,
        origin=definition_origin_of(row.origin),
        proposed_by=row.proposed_by,
        created_by=row.created_by,
        updated_by=row.updated_by,
        approved_at=row.approved_at,
        approved_by=row.approved_by,
        retired_at=row.retired_at,
        retired_by=row.retired_by,
        retire_reason=row.retire_reason,
        note=row.note,
        source=_definition_source(row.source),
        legacy_id=row.legacy_id,
    )


def _definition_values(definition: Definition) -> dict[str, Any]:
    return {
        "tenant_id": definition.tenant_id,
        "owner": definition.owner,
        "record_type": definition.record_type,
        "name": definition.name,
        "version": definition.version,
        "state": definition.state,
        "stages": stages_json(definition.stages),
        "moves": moves_json(definition.moves),
        "origin": definition.origin,
        "proposed_by": definition.proposed_by,
        "note": definition.note,
        "created_at": definition.created_at,
        "updated_at": definition.updated_at,
        "created_by": definition.created_by,
        "updated_by": definition.updated_by,
        "approved_at": definition.approved_at,
        "approved_by": definition.approved_by,
        "retired_at": definition.retired_at,
        "retired_by": definition.retired_by,
        "retire_reason": definition.retire_reason,
        "source": definition.source,
        "legacy_id": definition.legacy_id,
    }


def instance_of_row(row: InstanceRow) -> Instance:
    return Instance(
        id=row.id,
        tenant_id=row.tenant_id,
        definition_id=row.definition_id,
        definition_version=row.definition_version,
        owner=row.owner,
        record_type=row.record_type,
        record_id=row.record_id,
        stage=row.stage,
        entered_at=row.entered_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
        frozen=row.frozen,
        frozen_reason=row.frozen_reason,
        frozen_by=row.frozen_by,
        frozen_at=row.frozen_at,
        source=_instance_source(row.source),
        legacy_id=row.legacy_id,
    )


def _instance_values(instance: Instance) -> dict[str, Any]:
    return {
        "tenant_id": instance.tenant_id,
        "definition_id": instance.definition_id,
        "definition_version": instance.definition_version,
        "owner": instance.owner,
        "record_type": instance.record_type,
        "record_id": instance.record_id,
        "stage": instance.stage,
        "entered_at": instance.entered_at,
        "frozen": instance.frozen,
        "frozen_reason": instance.frozen_reason,
        "frozen_by": instance.frozen_by,
        "frozen_at": instance.frozen_at,
        "created_at": instance.created_at,
        "updated_at": instance.updated_at,
        "source": instance.source,
        "legacy_id": instance.legacy_id,
    }


class SqlWorkflowStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ---- definitions ----------------------------------------------------------------------

    async def get(self, tenant_id: UUID, definition_id: UUID) -> Definition | None:
        row = await self._session.scalar(
            select(DefinitionRow)
            .where(DefinitionRow.id == definition_id, DefinitionRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return definition_of(row) if row is not None else None

    async def approved(self, tenant_id: UUID, record_type: str) -> Definition | None:
        row = await self._session.scalar(
            select(DefinitionRow)
            .where(
                DefinitionRow.tenant_id == tenant_id,
                DefinitionRow.record_type == record_type,
                DefinitionRow.state == "approved",
            )
            .execution_options(populate_existing=True)
        )
        return definition_of(row) if row is not None else None

    async def group(
        self, tenant_id: UUID, record_type: str, *, lock: bool = False
    ) -> builtins.list[Definition]:
        query = (
            select(DefinitionRow)
            .where(DefinitionRow.tenant_id == tenant_id, DefinitionRow.record_type == record_type)
            .order_by(DefinitionRow.version)
            .execution_options(populate_existing=True)
        )
        if lock:
            query = query.with_for_update()
        return [definition_of(row) for row in await self._session.scalars(query)]

    async def page(
        self,
        tenant_id: UUID,
        *,
        owner: str,
        record_type: str,
        state: State | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Definition], int]:
        where: list[Any] = [DefinitionRow.tenant_id == tenant_id]
        if owner:
            where.append(DefinitionRow.owner == owner)
        if record_type:
            where.append(DefinitionRow.record_type == record_type)
        if state is not None:
            where.append(DefinitionRow.state == state)
        total = await self._session.scalar(
            select(func.count()).select_from(DefinitionRow).where(*where)
        )
        rows = await self._session.scalars(
            select(DefinitionRow)
            .where(*where)
            .order_by(DefinitionRow.updated_at.desc(), DefinitionRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [definition_of(row) for row in rows], int(total or 0)

    async def install(self, definition: Definition) -> bool:
        result = await self._session.execute(
            insert(DefinitionRow)
            .values(id=definition.id, **_definition_values(definition))
            .on_conflict_do_nothing(index_elements=["tenant_id", "record_type", "version"])
            .returning(DefinitionRow.id)
        )
        return result.scalar_one_or_none() is not None

    async def add(self, definition: Definition) -> None:
        self._session.add(DefinitionRow(id=definition.id, **_definition_values(definition)))
        await self._session.flush()

    async def save(self, definition: Definition) -> None:
        await self._session.execute(
            update(DefinitionRow)
            .where(
                DefinitionRow.id == definition.id,
                DefinitionRow.tenant_id == definition.tenant_id,
            )
            .values(**_definition_values(definition))
        )

    async def add_line(self, line: DefinitionLine) -> None:
        self._session.add(
            DefinitionHistoryRow(
                id=line.id,
                tenant_id=line.tenant_id,
                definition_id=line.definition_id,
                at=line.at,
                action=line.action,
                state=line.state,
                by_user=line.by_user,
                by_employee=line.by_employee,
                note=line.note,
            )
        )
        await self._session.flush()

    async def lines(self, tenant_id: UUID, definition_id: UUID) -> builtins.list[DefinitionLine]:
        rows = await self._session.scalars(
            select(DefinitionHistoryRow)
            .where(
                DefinitionHistoryRow.tenant_id == tenant_id,
                DefinitionHistoryRow.definition_id == definition_id,
            )
            .order_by(DefinitionHistoryRow.at, DefinitionHistoryRow.seq)
        )
        return [
            DefinitionLine(
                id=row.id,
                tenant_id=row.tenant_id,
                definition_id=row.definition_id,
                at=row.at,
                action=definition_action_of(row.action),
                state=state_of(row.state),
                by_user=row.by_user,
                by_employee=row.by_employee,
                note=row.note,
            )
            for row in rows
        ]

    # ---- instances ------------------------------------------------------------------------

    async def instance(
        self, tenant_id: UUID, instance_id: UUID, *, lock: bool = False
    ) -> Instance | None:
        query = (
            select(InstanceRow)
            .where(InstanceRow.id == instance_id, InstanceRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        if lock:
            query = query.with_for_update()
        row = await self._session.scalar(query)
        return instance_of_row(row) if row is not None else None

    async def instance_of(
        self, tenant_id: UUID, record_type: str, record_id: UUID, *, lock: bool = False
    ) -> Instance | None:
        query = (
            select(InstanceRow)
            .where(
                InstanceRow.tenant_id == tenant_id,
                InstanceRow.record_type == record_type,
                InstanceRow.record_id == record_id,
            )
            .execution_options(populate_existing=True)
        )
        if lock:
            query = query.with_for_update()
        row = await self._session.scalar(query)
        return instance_of_row(row) if row is not None else None

    async def add_instance(self, instance: Instance) -> bool:
        result = await self._session.execute(
            insert(InstanceRow)
            .values(id=instance.id, **_instance_values(instance))
            .on_conflict_do_nothing(index_elements=["tenant_id", "record_type", "record_id"])
            .returning(InstanceRow.id)
        )
        return result.scalar_one_or_none() is not None

    async def save_instance(self, instance: Instance) -> None:
        await self._session.execute(
            update(InstanceRow)
            .where(InstanceRow.id == instance.id, InstanceRow.tenant_id == instance.tenant_id)
            .values(**_instance_values(instance))
        )

    async def add_move(self, line: InstanceLine) -> None:
        self._session.add(
            InstanceHistoryRow(
                id=line.id,
                tenant_id=line.tenant_id,
                instance_id=line.instance_id,
                action=line.action,
                from_stage=line.from_stage,
                to_stage=line.to_stage,
                at=line.at,
                origin=line.origin,
                by_user=line.by_user,
                by_employee=line.by_employee,
                reason=line.reason,
            )
        )
        await self._session.flush()

    async def moves(self, tenant_id: UUID, instance_id: UUID) -> builtins.list[InstanceLine]:
        rows = await self._session.scalars(
            select(InstanceHistoryRow)
            .where(
                InstanceHistoryRow.tenant_id == tenant_id,
                InstanceHistoryRow.instance_id == instance_id,
            )
            .order_by(InstanceHistoryRow.at, InstanceHistoryRow.seq)
        )
        return [
            InstanceLine(
                id=row.id,
                tenant_id=row.tenant_id,
                instance_id=row.instance_id,
                action=instance_action_of(row.action),
                to_stage=row.to_stage,
                at=row.at,
                origin=line_origin_of(row.origin),
                from_stage=row.from_stage,
                by_user=row.by_user,
                by_employee=row.by_employee,
                reason=row.reason,
            )
            for row in rows
        ]

    async def page_instances(
        self,
        tenant_id: UUID,
        *,
        record_type: str,
        stage: str,
        frozen: bool | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Instance], int]:
        where: list[Any] = [
            InstanceRow.tenant_id == tenant_id,
            InstanceRow.record_type == record_type,
        ]
        if stage:
            where.append(InstanceRow.stage == stage)
        if frozen is not None:
            where.append(InstanceRow.frozen == frozen)
        total = await self._session.scalar(
            select(func.count()).select_from(InstanceRow).where(*where)
        )
        rows = await self._session.scalars(
            select(InstanceRow)
            .where(*where)
            .order_by(InstanceRow.entered_at, InstanceRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [instance_of_row(row) for row in rows], int(total or 0)

    async def count_by_stage(self, tenant_id: UUID, definition_id: UUID) -> dict[str, int]:
        rows = await self._session.execute(
            select(InstanceRow.stage, func.count())
            .where(InstanceRow.tenant_id == tenant_id, InstanceRow.definition_id == definition_id)
            .group_by(InstanceRow.stage)
        )
        return {str(row[0]): int(row[1]) for row in rows}

    async def repoint(
        self, tenant_id: UUID, from_ids: Sequence[UUID], to: Definition, at: datetime
    ) -> int:
        if not from_ids:
            return 0
        result = await self._session.execute(
            update(InstanceRow)
            .where(InstanceRow.tenant_id == tenant_id, InstanceRow.definition_id.in_(from_ids))
            .values(definition_id=to.id, definition_version=to.version, updated_at=at)
        )
        return int(cast(Any, result).rowcount or 0)

    async def due(
        self,
        tenant_id: UUID,
        definition_id: UUID,
        stage: str,
        entered_before: datetime,
        limit: int,
    ) -> builtins.list[Instance]:
        rows = await self._session.scalars(
            select(InstanceRow)
            .where(
                InstanceRow.tenant_id == tenant_id,
                InstanceRow.definition_id == definition_id,
                InstanceRow.stage == stage,
                InstanceRow.frozen.is_(False),
                InstanceRow.entered_at <= entered_before,
            )
            .order_by(InstanceRow.entered_at, InstanceRow.id)
            .limit(max(0, limit))
            .execution_options(populate_existing=True)
        )
        return [instance_of_row(row) for row in rows]

    async def browse(
        self,
        tenant_id: UUID,
        *,
        finished: Mapping[str, frozenset[str]],
        record_type: str,
        status: RunStatus | None,
        stage: str,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Instance], int]:
        where: list[Any] = [InstanceRow.tenant_id == tenant_id]
        if record_type:
            where.append(InstanceRow.record_type == record_type)
        if stage:
            where.append(InstanceRow.stage == stage)
        over = or_(
            false(),
            *(
                and_(InstanceRow.record_type == kind, InstanceRow.stage.in_(sorted(keys)))
                for kind, keys in finished.items()
                if keys
            ),
        )
        if status == "finished":
            where.append(over)
        elif status == "paused":
            where.extend((InstanceRow.frozen.is_(True), not_(over)))
        elif status == "running":
            where.extend((InstanceRow.frozen.is_(False), not_(over)))
        total = await self._session.scalar(
            select(func.count()).select_from(InstanceRow).where(*where)
        )
        rows = await self._session.scalars(
            select(InstanceRow)
            .where(*where)
            .order_by(InstanceRow.updated_at.desc(), InstanceRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [instance_of_row(row) for row in rows], int(total or 0)
