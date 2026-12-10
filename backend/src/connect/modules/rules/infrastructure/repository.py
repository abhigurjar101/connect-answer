"""A client's rule sets and their history in the tenant's database.

Moved from Intake's store in wave 2, step 2: Intake's rule sets are rows of the owner
"intake" (t_0028). A scope is kept as JSON and as one text of its keys and values
(`scope_key`), which the keys and indexes use; the database refuses two versions with one
number, and two approved versions of one scope that apply from the same day.
"""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.rules.domain.rules import (
    Action,
    HistoryLine,
    Origin,
    RuleSet,
    Source,
    State,
    origin_of,
    state_of,
)
from connect.modules.rules.infrastructure.models import RuleHistoryRow, RuleSetRow

_ACTIONS: tuple[Action, ...] = (
    "created",
    "proposed",
    "changed",
    "approved",
    "retired",
    "superseded",
    "moved",
    "restored",
    "ended",
)


def _source(value: str) -> Source:
    return "legacy" if value == "legacy" else "intake" if value == "intake" else "person"


def _action(value: str) -> Action:
    for action in _ACTIONS:
        if action == value:
            return action
    return "changed"


def rule_set_of(row: RuleSetRow) -> RuleSet:
    scope = row.scope or {}
    return RuleSet(
        id=row.id,
        tenant_id=row.tenant_id,
        owner=row.owner,
        kind=row.kind,
        scope={str(key): str(value) for key, value in scope.items()},
        version=row.version,
        state=state_of(row.state),
        body=dict(row.body or {}),
        created_at=row.created_at,
        updated_at=row.updated_at,
        name=row.name,
        effective_from=row.effective_from,
        origin=origin_of(row.origin),
        proposed_by=row.proposed_by,
        created_by=row.created_by,
        updated_by=row.updated_by,
        approved_at=row.approved_at,
        approved_by=row.approved_by,
        retired_at=row.retired_at,
        retired_by=row.retired_by,
        retire_reason=row.retire_reason,
        note=row.note,
        source=_source(row.source),
        legacy_id=row.legacy_id,
        effective_to=row.effective_to,
    )


def _values(rule_set: RuleSet) -> dict[str, Any]:
    return {
        "tenant_id": rule_set.tenant_id,
        "owner": rule_set.owner,
        "kind": rule_set.kind,
        "scope": dict(rule_set.scope),
        "scope_key": rule_set.scope_key,
        "version": rule_set.version,
        "name": rule_set.name,
        "body": dict(rule_set.body),
        "state": rule_set.state,
        "effective_from": rule_set.effective_from,
        "origin": rule_set.origin,
        "proposed_by": rule_set.proposed_by,
        "created_at": rule_set.created_at,
        "updated_at": rule_set.updated_at,
        "created_by": rule_set.created_by,
        "updated_by": rule_set.updated_by,
        "approved_at": rule_set.approved_at,
        "approved_by": rule_set.approved_by,
        "retired_at": rule_set.retired_at,
        "retired_by": rule_set.retired_by,
        "retire_reason": rule_set.retire_reason,
        "note": rule_set.note,
        "source": rule_set.source,
        "legacy_id": rule_set.legacy_id,
        "effective_to": rule_set.effective_to,
    }


def _line(row: RuleHistoryRow) -> HistoryLine:
    return HistoryLine(
        id=row.id,
        tenant_id=row.tenant_id,
        rule_set_id=row.rule_set_id,
        at=row.at,
        action=_action(row.action),
        state=state_of(row.state),
        by_user=row.by_user,
        by_employee=row.by_employee,
        note=row.note,
    )


class SqlRuleStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, tenant_id: UUID, rule_set_id: UUID) -> RuleSet | None:
        row = await self._session.scalar(
            select(RuleSetRow)
            .where(RuleSetRow.id == rule_set_id, RuleSetRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return rule_set_of(row) if row is not None else None

    async def group(
        self, tenant_id: UUID, owner: str, kind: str, scope_key: str, *, lock: bool = False
    ) -> builtins.list[RuleSet]:
        query = (
            select(RuleSetRow)
            .where(
                RuleSetRow.tenant_id == tenant_id,
                RuleSetRow.owner == owner,
                RuleSetRow.kind == kind,
                RuleSetRow.scope_key == scope_key,
            )
            .order_by(RuleSetRow.version)
            .execution_options(populate_existing=True)
        )
        if lock:
            query = query.with_for_update()
        return [rule_set_of(row) for row in await self._session.scalars(query)]

    async def of_kind(
        self, tenant_id: UUID, owner: str, kind: str, *, states: Sequence[State]
    ) -> builtins.list[RuleSet]:
        rows = await self._session.scalars(
            select(RuleSetRow)
            .where(
                RuleSetRow.tenant_id == tenant_id,
                RuleSetRow.owner == owner,
                RuleSetRow.kind == kind,
                RuleSetRow.state.in_(list(states)),
            )
            .order_by(RuleSetRow.scope_key, RuleSetRow.version)
            .execution_options(populate_existing=True)
        )
        return [rule_set_of(row) for row in rows]

    async def page(
        self,
        tenant_id: UUID,
        *,
        owner: str,
        kind: str,
        state: State | None,
        origin: Origin | None,
        scope: Mapping[str, str],
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[RuleSet], int]:
        where: list[Any] = [RuleSetRow.tenant_id == tenant_id]
        if owner:
            where.append(RuleSetRow.owner == owner)
        if kind:
            where.append(RuleSetRow.kind == kind)
        if state is not None:
            where.append(RuleSetRow.state == state)
        if origin is not None:
            where.append(RuleSetRow.origin == origin)
        if scope:
            where.append(RuleSetRow.scope.contains(dict(scope)))
        total = await self._session.scalar(
            select(func.count()).select_from(RuleSetRow).where(*where)
        )
        rows = await self._session.scalars(
            select(RuleSetRow)
            .where(*where)
            .order_by(RuleSetRow.updated_at.desc(), RuleSetRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [rule_set_of(row) for row in rows], int(total or 0)

    async def add(self, rule_set: RuleSet) -> None:
        self._session.add(RuleSetRow(id=rule_set.id, **_values(rule_set)))
        await self._session.flush()

    async def save(self, rule_set: RuleSet) -> None:
        await self._session.execute(
            update(RuleSetRow)
            .where(RuleSetRow.id == rule_set.id, RuleSetRow.tenant_id == rule_set.tenant_id)
            .values(**_values(rule_set))
        )

    async def add_history(self, line: HistoryLine) -> None:
        self._session.add(
            RuleHistoryRow(
                id=line.id,
                tenant_id=line.tenant_id,
                rule_set_id=line.rule_set_id,
                at=line.at,
                action=line.action,
                state=line.state,
                by_user=line.by_user,
                by_employee=line.by_employee,
                note=line.note,
            )
        )
        await self._session.flush()

    async def history(self, tenant_id: UUID, rule_set_id: UUID) -> builtins.list[HistoryLine]:
        rows = await self._session.scalars(
            select(RuleHistoryRow)
            .where(RuleHistoryRow.tenant_id == tenant_id, RuleHistoryRow.rule_set_id == rule_set_id)
            .order_by(RuleHistoryRow.at, RuleHistoryRow.seq)
        )
        return [_line(row) for row in rows]
