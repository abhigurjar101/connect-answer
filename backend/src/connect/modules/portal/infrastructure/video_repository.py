"""Video visits on the tenant's own database."""

from __future__ import annotations

from typing import cast
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.portal.domain.video import VideoVisit, VisitStatus
from connect.modules.portal.infrastructure.video_models import PortalVideoVisitRow


def _visit(row: PortalVideoVisitRow) -> VideoVisit:
    return VideoVisit(
        id=row.id,
        tenant_id=row.tenant_id,
        contact_id=row.contact_id,
        appointment_id=row.appointment_id,
        room_name=row.room_name,
        room_id=row.room_id,
        link_id=row.link_id,
        status=cast(VisitStatus, row.status),
        created_at=row.created_at,
        created_by=row.created_by,
        joined_at=row.joined_at,
        ended_at=row.ended_at,
        ended_by=row.ended_by,
    )


class SqlVideoVisitStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, visit: VideoVisit) -> None:
        self._session.add(
            PortalVideoVisitRow(
                id=visit.id,
                tenant_id=visit.tenant_id,
                contact_id=visit.contact_id,
                appointment_id=visit.appointment_id,
                room_name=visit.room_name,
                room_id=visit.room_id,
                link_id=visit.link_id,
                status=visit.status,
                created_at=visit.created_at,
                created_by=visit.created_by,
                joined_at=visit.joined_at,
                ended_at=visit.ended_at,
                ended_by=visit.ended_by,
            )
        )
        await self._session.flush()

    async def save(self, visit: VideoVisit) -> None:
        await self._session.execute(
            update(PortalVideoVisitRow)
            .where(PortalVideoVisitRow.id == visit.id)
            .values(
                room_id=visit.room_id,
                link_id=visit.link_id,
                status=visit.status,
                joined_at=visit.joined_at,
                ended_at=visit.ended_at,
                ended_by=visit.ended_by,
            )
        )

    async def get(self, tenant_id: UUID, visit_id: UUID) -> VideoVisit | None:
        row = await self._session.scalar(
            select(PortalVideoVisitRow).where(
                PortalVideoVisitRow.tenant_id == tenant_id, PortalVideoVisitRow.id == visit_id
            )
        )
        return _visit(row) if row is not None else None

    async def of_contact(
        self, tenant_id: UUID, contact_id: UUID, *, limit: int
    ) -> list[VideoVisit]:
        rows = await self._session.scalars(
            select(PortalVideoVisitRow)
            .where(
                PortalVideoVisitRow.tenant_id == tenant_id,
                PortalVideoVisitRow.contact_id == contact_id,
            )
            .order_by(PortalVideoVisitRow.created_at.desc())
            .limit(limit)
        )
        return [_visit(row) for row in rows]

    async def of_appointment(self, tenant_id: UUID, appointment_id: UUID) -> list[VideoVisit]:
        rows = await self._session.scalars(
            select(PortalVideoVisitRow)
            .where(
                PortalVideoVisitRow.tenant_id == tenant_id,
                PortalVideoVisitRow.appointment_id == appointment_id,
            )
            .order_by(PortalVideoVisitRow.created_at.desc())
        )
        return [_visit(row) for row in rows]
