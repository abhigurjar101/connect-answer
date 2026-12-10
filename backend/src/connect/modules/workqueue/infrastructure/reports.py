"""Read-only counts over the work queue, for the reports `reporting` runs. Nothing here
changes a record, and no item's summary or details is read."""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.workqueue.infrastructure.models import WorkItemRow
from connect.platform.persistence.report_sql import age_bucket


class SqlWorkReports:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def open_items(
        self, tenant_id: UUID, as_of: date, module: str | None = None
    ) -> list[dict[str, Any]]:
        """Open "Needs you" items by the module that raised them, their kind and age."""
        where: list[Any] = [WorkItemRow.tenant_id == tenant_id, WorkItemRow.state == "open"]
        if module:
            where.append(WorkItemRow.raised_by_module == module)
        inner = (
            select(
                WorkItemRow.raised_by_module.label("module"),
                WorkItemRow.kind.label("kind"),
                age_bucket(WorkItemRow.opened_at, as_of).label("age"),
            )
            .where(*where)
            .subquery()
        )
        rows = await self._session.execute(
            select(inner.c.module, inner.c.kind, inner.c.age, func.count())
            .group_by(inner.c.module, inner.c.kind, inner.c.age)
            .order_by(inner.c.module, inner.c.kind, inner.c.age)
        )
        return [{"module": m, "kind": k, "age": a, "items": int(n)} for m, k, a, n in rows]
