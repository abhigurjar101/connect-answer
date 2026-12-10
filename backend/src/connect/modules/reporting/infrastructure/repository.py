"""Saved views and dashboards in the tenant's database. The database refuses a second
view of one name for one person, answered as a `ConflictError`."""

from __future__ import annotations

import builtins
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.reporting.application.ports import ViewQuery
from connect.modules.reporting.domain.reports import Dashboard, SavedView, Tile
from connect.modules.reporting.infrastructure.models import DashboardRow, ViewRow
from connect.platform.common.errors import ConflictError


def _like(q: str) -> str:
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _start(day: date) -> datetime:
    return datetime.combine(day, time(0), UTC)


def _view(row: ViewRow) -> SavedView:
    return SavedView(
        id=row.id,
        tenant_id=row.tenant_id,
        user_id=row.user_id,
        report_id=row.report_id,
        name=row.name,
        created_at=row.created_at,
        updated_at=row.updated_at,
        params={str(k): str(v) for k, v in row.params.items()},
        columns=tuple(str(c) for c in row.columns),
        sort=row.sort,
        descending=row.descending,
    )


def _dashboard(row: DashboardRow) -> Dashboard:
    return Dashboard(
        id=row.id,
        tenant_id=row.tenant_id,
        owner_user_id=row.owner_user_id,
        name=row.name,
        created_at=row.created_at,
        updated_at=row.updated_at,
        tiles=tuple(
            Tile(
                report_id=str(t.get("report_id", "")),
                title=str(t.get("title", "")),
                params={str(k): str(v) for k, v in dict(t.get("params") or {}).items()},
            )
            for t in row.tiles
        ),
        shared=row.shared,
    )


def _tiles(dashboard: Dashboard) -> list[dict[str, Any]]:
    return [
        {"report_id": t.report_id, "title": t.title, "params": dict(t.params)}
        for t in dashboard.tiles
    ]


def _order(sort: str, name: Any, updated: Any) -> Any:
    column = name if sort.lstrip("-") == "name" else updated
    return column.desc() if sort.startswith("-") else column.asc()


class SqlReportingStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_view(self, view: SavedView) -> None:
        await self._session.flush()
        try:
            async with self._session.begin_nested():
                self._session.add(
                    ViewRow(
                        id=view.id,
                        tenant_id=view.tenant_id,
                        user_id=view.user_id,
                        report_id=view.report_id,
                        name=view.name,
                        params=dict(view.params),
                        columns=list(view.columns),
                        sort=view.sort,
                        descending=view.descending,
                        created_at=view.created_at,
                        updated_at=view.updated_at,
                        source="person",
                    )
                )
                await self._session.flush()
        except IntegrityError as error:
            if "reporting_saved_views_one_name" in str(error.orig):
                raise ConflictError("you already have a view of that name") from error
            raise

    async def get_view(self, tenant_id: UUID, view_id: UUID) -> SavedView | None:
        row = await self._session.scalar(
            select(ViewRow)
            .where(ViewRow.id == view_id, ViewRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _view(row) if row is not None else None

    async def save_view(self, view: SavedView) -> None:
        try:
            async with self._session.begin_nested():
                await self._session.execute(
                    update(ViewRow)
                    .where(ViewRow.id == view.id, ViewRow.tenant_id == view.tenant_id)
                    .values(
                        name=view.name,
                        params=dict(view.params),
                        columns=list(view.columns),
                        sort=view.sort,
                        descending=view.descending,
                        updated_at=view.updated_at,
                    )
                )
        except IntegrityError as error:
            if "reporting_saved_views_one_name" in str(error.orig):
                raise ConflictError("you already have a view of that name") from error
            raise

    async def remove_view(self, tenant_id: UUID, view_id: UUID) -> None:
        await self._session.execute(
            delete(ViewRow).where(ViewRow.id == view_id, ViewRow.tenant_id == tenant_id)
        )

    async def views(
        self, tenant_id: UUID, user_id: UUID, query: ViewQuery
    ) -> tuple[builtins.list[SavedView], int]:
        where: list[Any] = [ViewRow.tenant_id == tenant_id, ViewRow.user_id == user_id]
        if query.report_id:
            where.append(ViewRow.report_id == query.report_id)
        if query.updated_from is not None:
            where.append(ViewRow.updated_at >= _start(query.updated_from))
        if query.updated_to is not None:
            where.append(ViewRow.updated_at < _start(query.updated_to + timedelta(days=1)))
        if query.q:
            where.append(ViewRow.name.ilike(_like(query.q), escape="\\"))
        total = await self._session.scalar(select(func.count()).select_from(ViewRow).where(*where))
        rows = await self._session.scalars(
            select(ViewRow)
            .where(*where)
            .order_by(_order(query.sort, ViewRow.name, ViewRow.updated_at), ViewRow.id)
            .limit(query.limit)
            .offset(query.offset)
        )
        return [_view(r) for r in rows], int(total or 0)

    async def add_dashboard(self, dashboard: Dashboard) -> None:
        self._session.add(
            DashboardRow(
                id=dashboard.id,
                tenant_id=dashboard.tenant_id,
                owner_user_id=dashboard.owner_user_id,
                name=dashboard.name,
                shared=dashboard.shared,
                tiles=_tiles(dashboard),
                created_at=dashboard.created_at,
                updated_at=dashboard.updated_at,
                source="person",
            )
        )
        await self._session.flush()

    async def get_dashboard(self, tenant_id: UUID, dashboard_id: UUID) -> Dashboard | None:
        row = await self._session.scalar(
            select(DashboardRow)
            .where(DashboardRow.id == dashboard_id, DashboardRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _dashboard(row) if row is not None else None

    async def save_dashboard(self, dashboard: Dashboard) -> None:
        await self._session.execute(
            update(DashboardRow)
            .where(DashboardRow.id == dashboard.id, DashboardRow.tenant_id == dashboard.tenant_id)
            .values(
                name=dashboard.name,
                shared=dashboard.shared,
                tiles=_tiles(dashboard),
                updated_at=dashboard.updated_at,
            )
        )

    async def remove_dashboard(self, tenant_id: UUID, dashboard_id: UUID) -> None:
        await self._session.execute(
            delete(DashboardRow).where(
                DashboardRow.id == dashboard_id, DashboardRow.tenant_id == tenant_id
            )
        )

    async def dashboards(
        self, tenant_id: UUID, user_id: UUID, query: ViewQuery
    ) -> tuple[builtins.list[Dashboard], int]:
        where: list[Any] = [
            DashboardRow.tenant_id == tenant_id,
            or_(DashboardRow.owner_user_id == user_id, DashboardRow.shared.is_(True)),
        ]
        if query.updated_from is not None:
            where.append(DashboardRow.updated_at >= _start(query.updated_from))
        if query.updated_to is not None:
            where.append(DashboardRow.updated_at < _start(query.updated_to + timedelta(days=1)))
        if query.q:
            where.append(DashboardRow.name.ilike(_like(query.q), escape="\\"))
        total = await self._session.scalar(
            select(func.count()).select_from(DashboardRow).where(*where)
        )
        rows = await self._session.scalars(
            select(DashboardRow)
            .where(*where)
            .order_by(
                _order(query.sort, DashboardRow.name, DashboardRow.updated_at), DashboardRow.id
            )
            .limit(query.limit)
            .offset(query.offset)
        )
        return [_dashboard(r) for r in rows], int(total or 0)
