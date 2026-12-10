"""An order's paperwork, its history and the client's paperwork settings in the tenant's
database (t_0029). What a paper says is sealed in the order's medical part, not here."""

from __future__ import annotations

import builtins
from datetime import date
from typing import Any, cast
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.orders.domain.paperwork import (
    Paper,
    PaperMove,
    PaperSource,
    PaperworkSettings,
    action_of,
    paper_state_of,
    purpose_of,
    requested_how_of,
)
from connect.modules.orders.infrastructure.models import (
    OrderRow,
    PaperMoveRow,
    PaperRow,
    PaperworkSettingsRow,
)


def _source(value: str) -> PaperSource:
    for source in ("person", "intake", "orders", "legacy"):
        if source == value:
            return source
    return "person"


def paper_of(row: PaperRow) -> Paper:
    return Paper(
        id=row.id,
        tenant_id=row.tenant_id,
        order_id=row.order_id,
        kind=row.kind,
        state=paper_state_of(row.state),
        created_at=row.created_at,
        updated_at=row.updated_at,
        item_id=row.item_id,
        purpose=purpose_of(row.purpose),
        requested_from=row.requested_from,
        requested_how=requested_how_of(row.requested_how) if row.requested_how else None,
        requested_at=row.requested_at,
        reask_count=row.reask_count,
        next_reask_on=row.next_reask_on,
        document_id=row.document_id,
        received_at=row.received_at,
        signed_on=row.signed_on,
        valid_from=row.valid_from,
        valid_until=row.valid_until,
        length_of_need_months=row.length_of_need_months,
        replaces_id=row.replaces_id,
        replaced_by_id=row.replaced_by_id,
        rejected_reason=row.rejected_reason,
        warned_on=row.warned_on,
        created_by=row.created_by,
        updated_by=row.updated_by,
        source=_source(row.source),
        legacy_id=row.legacy_id,
    )


def _values(paper: Paper) -> dict[str, Any]:
    return {
        "tenant_id": paper.tenant_id,
        "order_id": paper.order_id,
        "item_id": paper.item_id,
        "kind": paper.kind,
        "state": paper.state,
        "purpose": paper.purpose,
        "requested_from": paper.requested_from,
        "requested_how": paper.requested_how,
        "requested_at": paper.requested_at,
        "reask_count": paper.reask_count,
        "next_reask_on": paper.next_reask_on,
        "document_id": paper.document_id,
        "received_at": paper.received_at,
        "signed_on": paper.signed_on,
        "valid_from": paper.valid_from,
        "valid_until": paper.valid_until,
        "length_of_need_months": paper.length_of_need_months,
        "replaces_id": paper.replaces_id,
        "replaced_by_id": paper.replaced_by_id,
        "rejected_reason": paper.rejected_reason,
        "warned_on": paper.warned_on,
        "created_at": paper.created_at,
        "updated_at": paper.updated_at,
        "created_by": paper.created_by,
        "updated_by": paper.updated_by,
        "source": paper.source,
        "legacy_id": paper.legacy_id,
    }


def _move(row: PaperMoveRow) -> PaperMove:
    return PaperMove(
        id=row.id,
        tenant_id=row.tenant_id,
        order_id=row.order_id,
        paper_id=row.paper_id,
        action=action_of(row.action),
        from_state=paper_state_of(row.from_state) if row.from_state else None,
        to_state=paper_state_of(row.to_state),
        at=row.at,
        by_user=row.by_user,
        by_module=row.by_module,
        note=row.note,
    )


def _kinds(value: Any) -> dict[str, tuple[str, ...]]:
    found = cast(dict[str, list[str]], value or {})
    return {str(key): tuple(str(k) for k in kinds) for key, kinds in found.items()}


class SqlPaperworkStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def of_order(self, tenant_id: UUID, order_id: UUID) -> builtins.list[Paper]:
        rows = await self._session.scalars(
            select(PaperRow)
            .where(PaperRow.tenant_id == tenant_id, PaperRow.order_id == order_id)
            .order_by(PaperRow.created_at, PaperRow.id)
            .execution_options(populate_existing=True)
        )
        return [paper_of(row) for row in rows]

    async def get(self, tenant_id: UUID, paper_id: UUID) -> Paper | None:
        row = await self._session.scalar(
            select(PaperRow)
            .where(PaperRow.id == paper_id, PaperRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return paper_of(row) if row is not None else None

    async def lock(self, tenant_id: UUID, paper_id: UUID) -> Paper | None:
        row = await self._session.scalar(
            select(PaperRow)
            .where(PaperRow.id == paper_id, PaperRow.tenant_id == tenant_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return paper_of(row) if row is not None else None

    async def add(self, paper: Paper) -> None:
        self._session.add(PaperRow(id=paper.id, **_values(paper)))
        await self._session.flush()

    async def save(self, paper: Paper) -> None:
        await self._session.execute(
            update(PaperRow)
            .where(PaperRow.id == paper.id, PaperRow.tenant_id == paper.tenant_id)
            .values(**_values(paper))
        )

    async def add_move(self, move: PaperMove) -> None:
        self._session.add(
            PaperMoveRow(
                id=move.id,
                tenant_id=move.tenant_id,
                order_id=move.order_id,
                paper_id=move.paper_id,
                action=move.action,
                from_state=move.from_state,
                to_state=move.to_state,
                at=move.at,
                by_user=move.by_user,
                by_module=move.by_module,
                note=move.note,
            )
        )
        await self._session.flush()

    async def moves(self, tenant_id: UUID, paper_id: UUID) -> builtins.list[PaperMove]:
        rows = await self._session.scalars(
            select(PaperMoveRow)
            .where(PaperMoveRow.tenant_id == tenant_id, PaperMoveRow.paper_id == paper_id)
            .order_by(PaperMoveRow.at, PaperMoveRow.seq)
        )
        return [_move(row) for row in rows]

    async def expiring(
        self,
        tenant_id: UUID,
        *,
        day: date,
        until: date,
        limit: int,
        offset: int,
        unwarned: bool = False,
    ) -> tuple[builtins.list[Paper], int]:
        where: list[Any] = [
            PaperRow.tenant_id == tenant_id,
            PaperRow.state == "valid",
            PaperRow.replaced_by_id.is_(None),
            PaperRow.valid_until.is_not(None),
            PaperRow.valid_until >= day,
            PaperRow.valid_until <= until,
            OrderRow.status != "cancelled",
        ]
        if unwarned:
            where.append(PaperRow.warned_on.is_(None))
        joined = (OrderRow.id == PaperRow.order_id) & (OrderRow.tenant_id == PaperRow.tenant_id)
        total = await self._session.scalar(
            select(func.count()).select_from(PaperRow).join(OrderRow, joined).where(*where)
        )
        rows = await self._session.scalars(
            select(PaperRow)
            .join(OrderRow, joined)
            .where(*where)
            .order_by(PaperRow.valid_until, PaperRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [paper_of(row) for row in rows], int(total or 0)

    async def past_due(self, tenant_id: UUID, day: date) -> builtins.list[Paper]:
        rows = await self._session.scalars(
            select(PaperRow)
            .where(
                PaperRow.tenant_id == tenant_id,
                PaperRow.state == "valid",
                PaperRow.valid_until.is_not(None),
                PaperRow.valid_until < day,
            )
            .order_by(PaperRow.valid_until, PaperRow.id)
            .limit(500)
            .execution_options(populate_existing=True)
        )
        return [paper_of(row) for row in rows]

    async def settings(self, tenant_id: UUID) -> PaperworkSettings | None:
        row = await self._session.get(PaperworkSettingsRow, tenant_id, populate_existing=True)
        if row is None:
            return None
        return PaperworkSettings(
            tenant_id=row.tenant_id,
            by_type=_kinds(row.by_type),
            by_item=_kinds(row.by_item),
            signed_window_days=row.signed_window_days,
            reask_limit=row.reask_limit,
            reask_days=row.reask_days,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_settings(self, settings: PaperworkSettings) -> None:
        values = {
            "by_type": {key: list(kinds) for key, kinds in settings.by_type.items()},
            "by_item": {key: list(kinds) for key, kinds in settings.by_item.items()},
            "signed_window_days": settings.signed_window_days,
            "reask_limit": settings.reask_limit,
            "reask_days": settings.reask_days,
            "updated_at": settings.updated_at,
            "updated_by": settings.updated_by,
        }
        await self._session.execute(
            insert(PaperworkSettingsRow)
            .values(tenant_id=settings.tenant_id, **values)
            .on_conflict_do_update(index_elements=["tenant_id"], set_=values)
        )
