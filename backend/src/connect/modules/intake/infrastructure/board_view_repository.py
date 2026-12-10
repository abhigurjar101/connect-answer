"""Saved views of the order board in the tenant's database (`intake_board_views`, t_0058)."""

from __future__ import annotations

import builtins
from typing import Any
from uuid import UUID

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.intake.domain.board_views import MANY_KEYS, BoardView
from connect.modules.intake.infrastructure.models import IntakeBoardViewRow


def _filters(data: dict[str, Any]) -> dict[str, str | tuple[str, ...]]:
    found: dict[str, str | tuple[str, ...]] = {}
    for key, value in data.items():
        if key in MANY_KEYS and isinstance(value, list):
            found[key] = tuple(str(item) for item in value)  # pyright: ignore[reportUnknownVariableType]
        elif isinstance(value, str):
            found[key] = value
    return found


def _view(row: IntakeBoardViewRow) -> BoardView:
    return BoardView(
        id=row.id,
        tenant_id=row.tenant_id,
        owner_id=row.owner_id,
        name=row.name,
        filters=_filters(row.filters),
        shared=row.shared,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _json(view: BoardView) -> dict[str, Any]:
    return {
        key: list(value) if isinstance(value, tuple) else value
        for key, value in view.filters.items()
    }


class SqlBoardViews:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def visible(self, tenant_id: UUID, user_id: UUID) -> builtins.list[BoardView]:
        rows = await self._session.scalars(
            select(IntakeBoardViewRow).where(
                IntakeBoardViewRow.tenant_id == tenant_id,
                or_(IntakeBoardViewRow.owner_id == user_id, IntakeBoardViewRow.shared),
            )
        )
        return [_view(row) for row in rows]

    async def get(self, tenant_id: UUID, view_id: UUID) -> BoardView | None:
        row = await self._session.get(IntakeBoardViewRow, view_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        return _view(row)

    async def add(self, view: BoardView) -> None:
        self._session.add(
            IntakeBoardViewRow(
                id=view.id,
                tenant_id=view.tenant_id,
                owner_id=view.owner_id,
                name=view.name,
                filters=_json(view),
                shared=view.shared,
                created_at=view.created_at,
                updated_at=view.updated_at,
            )
        )
        await self._session.flush()

    async def save(self, view: BoardView) -> None:
        row = await self._session.get(IntakeBoardViewRow, view.id)
        if row is None or row.tenant_id != view.tenant_id:
            return
        row.name = view.name
        row.filters = _json(view)
        row.shared = view.shared
        row.updated_at = view.updated_at
        await self._session.flush()

    async def delete(self, tenant_id: UUID, view_id: UUID) -> None:
        await self._session.execute(
            delete(IntakeBoardViewRow).where(
                IntakeBoardViewRow.tenant_id == tenant_id, IntakeBoardViewRow.id == view_id
            )
        )
        await self._session.flush()
