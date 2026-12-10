"""The Check Studio's own records in the tenant's database (t_0089): the organization's
safety switches and starter pack review, its checks chosen by item code, and the history of
every Studio change (only added)."""

from __future__ import annotations

import builtins
import json
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.rules.domain.studio import (
    ChoiceState,
    CodeChoice,
    StarterState,
    StudioAction,
    StudioLine,
    Switches,
    severity_of,
)
from connect.modules.rules.infrastructure.models import (
    CheckChoiceRow,
    CheckHistoryRow,
    CheckLevelRow,
    CheckSwitchesRow,
)
from connect.platform.common.time import utcnow

_ACTIONS: tuple[StudioAction, ...] = (
    "set",
    "cloned",
    "restored",
    "switched",
    "starter_reviewed",
    "starter_applied",
    "custom",
    "template",
    "reevaluated",
)


def _action(value: str) -> StudioAction:
    for action in _ACTIONS:
        if action == value:
            return action
    return "set"


def _starter(value: str) -> StarterState:
    return "reviewed" if value == "reviewed" else "needs_review"


def _state(value: str) -> ChoiceState:
    return "restored" if value == "restored" else "active"


def _choice(row: CheckChoiceRow) -> CodeChoice:
    return CodeChoice(
        id=row.id,
        tenant_id=row.tenant_id,
        check_key=row.check_key,
        order_check=row.order_check,
        hcpcs=row.hcpcs,
        status=row.status,
        severity=severity_of(row.severity),
        state=_state(row.state),
        created_at=row.created_at,
        updated_at=row.updated_at,
        created_by=row.created_by,
        updated_by=row.updated_by,
        cloned_from=row.cloned_from,
        note=row.note,
    )


class SqlStudioStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def switches(self, tenant_id: UUID) -> Switches | None:
        row = await self._session.get(CheckSwitchesRow, tenant_id, populate_existing=True)
        if row is None:
            return None
        return Switches(
            tenant_id=row.tenant_id,
            mandatory_lock=row.mandatory_lock,
            payer_adds=row.payer_adds,
            starter=_starter(row.starter),
            reviewed_by=row.reviewed_by,
            reviewed_at=row.reviewed_at,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
            kept=True,
        )

    async def save_switches(self, switches: Switches) -> None:
        values: dict[str, Any] = {
            "mandatory_lock": switches.mandatory_lock,
            "payer_adds": switches.payer_adds,
            "starter": switches.starter,
            "reviewed_by": switches.reviewed_by,
            "reviewed_at": switches.reviewed_at,
            "updated_at": switches.updated_at or utcnow(),
            "updated_by": switches.updated_by,
        }
        await self._session.execute(
            insert(CheckSwitchesRow)
            .values(tenant_id=switches.tenant_id, **values)
            .on_conflict_do_update(index_elements=[CheckSwitchesRow.tenant_id], set_=values)
        )

    async def choices(
        self, tenant_id: UUID, *, active_only: bool = True
    ) -> builtins.list[CodeChoice]:
        query = select(CheckChoiceRow).where(CheckChoiceRow.tenant_id == tenant_id)
        if active_only:
            query = query.where(CheckChoiceRow.state == "active")
        rows = await self._session.scalars(
            query.order_by(CheckChoiceRow.check_key, CheckChoiceRow.hcpcs).execution_options(
                populate_existing=True
            )
        )
        return [_choice(row) for row in rows]

    async def get_choice(self, tenant_id: UUID, choice_id: UUID) -> CodeChoice | None:
        row = await self._session.get(CheckChoiceRow, choice_id, populate_existing=True)
        return _choice(row) if row is not None and row.tenant_id == tenant_id else None

    async def save_choice(self, choice: CodeChoice) -> None:
        values: dict[str, Any] = {
            "tenant_id": choice.tenant_id,
            "check_key": choice.check_key,
            "order_check": choice.order_check,
            "hcpcs": choice.hcpcs,
            "status": choice.status,
            "severity": choice.severity,
            "state": choice.state,
            "created_at": choice.created_at,
            "updated_at": choice.updated_at,
            "created_by": choice.created_by,
            "updated_by": choice.updated_by,
            "cloned_from": choice.cloned_from,
            "note": choice.note,
        }
        update = {k: v for k, v in values.items() if k not in ("tenant_id", "created_at")}
        await self._session.execute(
            insert(CheckChoiceRow)
            .values(id=choice.id, **values)
            .on_conflict_do_update(index_elements=[CheckChoiceRow.id], set_=update)
        )

    async def levels(self, tenant_id: UUID) -> dict[str, str]:
        rows = await self._session.scalars(
            select(CheckLevelRow)
            .where(CheckLevelRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return {row.check_key: row.severity for row in rows}

    async def save_level(
        self, tenant_id: UUID, key: str, severity: str, by: UUID | None, at: datetime
    ) -> None:
        values: dict[str, Any] = {"severity": severity, "updated_at": at, "updated_by": by}
        await self._session.execute(
            insert(CheckLevelRow)
            .values(tenant_id=tenant_id, check_key=key, **values)
            .on_conflict_do_update(
                index_elements=[CheckLevelRow.tenant_id, CheckLevelRow.check_key], set_=values
            )
        )

    async def add_line(self, line: StudioLine) -> None:
        self._session.add(
            CheckHistoryRow(
                id=line.id,
                tenant_id=line.tenant_id,
                at=line.at,
                action=line.action,
                check_key=line.check_key,
                by_user=line.by_user,
                detail=json.loads(json.dumps(dict(line.detail), default=str)),
            )
        )
        await self._session.flush()

    async def lines(
        self, tenant_id: UUID, *, check_key: str = "", limit: int = 100
    ) -> builtins.list[StudioLine]:
        query = select(CheckHistoryRow).where(CheckHistoryRow.tenant_id == tenant_id)
        if check_key:
            query = query.where(CheckHistoryRow.check_key == check_key)
        rows = await self._session.scalars(
            query.order_by(CheckHistoryRow.at.desc(), CheckHistoryRow.seq.desc()).limit(
                min(limit, 500)
            )
        )
        return [
            StudioLine(
                id=row.id,
                tenant_id=row.tenant_id,
                at=row.at,
                action=_action(row.action),
                check_key=row.check_key,
                by_user=row.by_user,
                detail=dict(row.detail or {}),
            )
            for row in rows
        ]
