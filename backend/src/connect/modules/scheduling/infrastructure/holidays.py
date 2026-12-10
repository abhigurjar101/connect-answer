"""Holiday rules in the tenant's database (t_0086). Removed, never deleted."""

from __future__ import annotations

import builtins
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.scheduling.domain.holidays import (
    OBSERVED_LABELS,
    HolidayKind,
    HolidayRule,
    ObservedRule,
)

_COLUMNS = (
    "id, tenant_id, title, kind, month, day, weekday, occurrence, observed, description,"
    " branch_id, active, created_at, created_by"
)


def _rule(row: Any) -> HolidayRule:
    (
        rule_id,
        tenant_id,
        title,
        kind,
        month,
        day,
        weekday,
        occurrence,
        observed,
        description,
        branch_id,
        active,
        created_at,
        created_by,
    ) = row
    found_kind: HolidayKind = "floating" if kind == "floating" else "fixed"
    found_observed: ObservedRule = observed if observed in OBSERVED_LABELS else "actual"
    return HolidayRule(
        id=rule_id,
        tenant_id=tenant_id,
        title=str(title),
        kind=found_kind,
        month=int(month),
        day=day,
        weekday=weekday,
        occurrence=occurrence,
        observed=found_observed,
        description=str(description),
        branch_id=branch_id,
        active=bool(active),
        created_at=created_at,
        created_by=created_by,
    )


class SqlHolidayStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list(self, tenant_id: UUID) -> builtins.list[HolidayRule]:
        rows = await self._session.execute(
            text(f"SELECT {_COLUMNS} FROM scheduling_holiday_rules WHERE tenant_id = :tenant"),
            {"tenant": tenant_id},
        )
        return [_rule(tuple(row)) for row in rows]

    async def get(self, tenant_id: UUID, rule_id: UUID) -> HolidayRule | None:
        row = (
            await self._session.execute(
                text(
                    f"SELECT {_COLUMNS} FROM scheduling_holiday_rules"
                    " WHERE tenant_id = :tenant AND id = :id"
                ),
                {"tenant": tenant_id, "id": rule_id},
            )
        ).first()
        return None if row is None else _rule(tuple(row))

    async def add(self, rule: HolidayRule) -> None:
        await self._session.execute(
            text(
                f"INSERT INTO scheduling_holiday_rules ({_COLUMNS}) VALUES (:id, :tenant, :title,"
                " :kind, :month, :day, :weekday, :occurrence, :observed, :description, :branch,"
                " :active, :created_at, :created_by)"
            ),
            {
                "id": rule.id,
                "tenant": rule.tenant_id,
                "title": rule.title,
                "kind": rule.kind,
                "month": rule.month,
                "day": rule.day,
                "weekday": rule.weekday,
                "occurrence": rule.occurrence,
                "observed": rule.observed,
                "description": rule.description,
                "branch": rule.branch_id,
                "active": rule.active,
                "created_at": rule.created_at,
                "created_by": rule.created_by,
            },
        )

    async def save(self, rule: HolidayRule) -> None:
        await self._session.execute(
            text(
                "UPDATE scheduling_holiday_rules SET active = :active"
                " WHERE tenant_id = :tenant AND id = :id"
            ),
            {"active": rule.active, "tenant": rule.tenant_id, "id": rule.id},
        )
