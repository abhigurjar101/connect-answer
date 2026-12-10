"""The change trail (`record_changes`, `record_changes_archive`), the audit log
(`audit_entry`, read only) and the keep-days setting, in the organization's database."""

from __future__ import annotations

import json
from datetime import UTC, datetime, time, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.tenants.application.audit_trail import LogQuery, LogRow, TrailQuery, TrailRow


def _day_start(value: Any) -> datetime:
    return datetime.combine(value, time.min, tzinfo=UTC)


class SqlAuditTrailStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def trail(self, query: TrailQuery) -> tuple[list[TrailRow], int]:
        table = "record_changes_archive" if query.archived else "record_changes"
        where = ["true"]
        values: dict[str, Any] = {"limit": query.limit, "offset": query.offset}
        if query.record_type:
            where.append("record_type = :rt")
            values["rt"] = query.record_type
        if query.record_id:
            where.append("record_id = :rid")
            values["rid"] = query.record_id
        if query.actor_id:
            where.append("actor_id = :actor")
            values["actor"] = query.actor_id
        if query.field_name:
            where.append(":field = ANY(fields)")
            values["field"] = query.field_name
        if query.since:
            where.append("occurred_at >= :since")
            values["since"] = _day_start(query.since)
        if query.until:
            where.append("occurred_at < :until")
            values["until"] = _day_start(query.until + timedelta(days=1))
        clause = " AND ".join(where)
        total = (
            await self._session.execute(
                text(f"SELECT count(*) FROM {table} WHERE {clause}"), values
            )
        ).scalar_one()
        found = await self._session.execute(
            text(
                "SELECT id, occurred_at, actor_kind, actor_id, record_type, record_id, action, "
                f"fields FROM {table} WHERE {clause} ORDER BY occurred_at DESC, id "
                "LIMIT :limit OFFSET :offset"
            ),
            values,
        )
        rows = [
            TrailRow(
                id=row.id,
                occurred_at=row.occurred_at,
                actor_kind=row.actor_kind,
                actor_id=row.actor_id,
                record_type=row.record_type,
                record_id=row.record_id,
                action=row.action,
                fields=tuple(row.fields),
                archived=query.archived,
            )
            for row in found
        ]
        return rows, int(total)

    async def record_types(self) -> list[str]:
        found = await self._session.execute(
            text("SELECT DISTINCT record_type FROM record_changes ORDER BY record_type LIMIT 500")
        )
        return [row.record_type for row in found]

    async def log(self, query: LogQuery) -> tuple[list[LogRow], int]:
        where = ["true"]
        values: dict[str, Any] = {"limit": query.limit, "offset": query.offset}
        if query.action:
            where.append("action LIKE :action")
            values["action"] = query.action.replace("%", "").replace("_", "\\_") + "%"
        if query.actor_id:
            where.append("actor_id = :actor")
            values["actor"] = query.actor_id
        if query.target_type:
            where.append("target_type = :tt")
            values["tt"] = query.target_type
        if query.target_id:
            where.append("target_id = :tid")
            values["tid"] = query.target_id
        if query.since:
            where.append("occurred_at >= :since")
            values["since"] = _day_start(query.since)
        if query.until:
            where.append("occurred_at < :until")
            values["until"] = _day_start(query.until + timedelta(days=1))
        clause = " AND ".join(where)
        total = (
            await self._session.execute(
                text(f"SELECT count(*) FROM audit_entry WHERE {clause}"), values
            )
        ).scalar_one()
        found = await self._session.execute(
            text(
                "SELECT chain_seq, occurred_at, actor_kind, actor_id, action, target_type, "
                f"target_id, detail::text AS detail FROM audit_entry WHERE {clause} "
                "ORDER BY chain_seq DESC LIMIT :limit OFFSET :offset"
            ),
            values,
        )
        rows = [
            LogRow(
                seq=int(row.chain_seq),
                occurred_at=row.occurred_at,
                actor_kind=row.actor_kind,
                actor_id=row.actor_id,
                action=row.action,
                target_type=row.target_type,
                target_id=row.target_id,
                detail=json.loads(row.detail or "{}"),
            )
            for row in found
        ]
        return rows, int(total)

    async def keep_days(self, tenant_id: UUID) -> int | None:
        return (
            await self._session.execute(
                text("SELECT keep_days FROM audit_trail_settings WHERE tenant_id = :t"),
                {"t": tenant_id},
            )
        ).scalar_one_or_none()

    async def save_keep_days(
        self, tenant_id: UUID, days: int | None, *, by: UUID, now: datetime
    ) -> None:
        await self._session.execute(
            text(
                "INSERT INTO audit_trail_settings (tenant_id, keep_days, updated_at, updated_by) "
                "VALUES (:t, :d, :at, :by) ON CONFLICT (tenant_id) DO UPDATE SET "
                "keep_days = :d, updated_at = :at, updated_by = :by"
            ),
            {"t": tenant_id, "d": days, "at": now, "by": by},
        )

    async def archive_before(self, cutoff: datetime) -> int:
        moved = await self._session.execute(
            text(
                "WITH old AS (DELETE FROM record_changes WHERE occurred_at < :cutoff "
                "RETURNING *) INSERT INTO record_changes_archive SELECT * FROM old "
                "RETURNING id"
            ),
            {"cutoff": cutoff},
        )
        return len(moved.all())
