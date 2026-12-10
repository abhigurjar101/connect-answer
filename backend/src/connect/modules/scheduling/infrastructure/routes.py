"""Routes, their stops and the technicians' last positions in the tenant's database.

The database refuses a second open route for one resource on one day and an appointment
on two live stops; both are answered as a `ConflictError`. A position is sealed and one row
per resource: saving one replaces the last, and finishing a route or the job deletes it.
"""

from __future__ import annotations

import builtins
from collections.abc import Collection, Sequence
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.scheduling.domain.routes import (
    Position,
    PushDevice,
    Route,
    RouteStatus,
    Stop,
    push_platform_of,
    route_status_of,
    stop_status_of,
)
from connect.modules.scheduling.infrastructure.models import (
    PositionRow,
    PushDeviceRow,
    RouteRow,
    RouteStopRow,
)
from connect.platform.common.errors import ConflictError
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place

SEALED_AT = "scheduling_positions"


def _route(row: RouteRow) -> Route:
    return Route(
        id=row.id,
        tenant_id=row.tenant_id,
        day=row.day,
        resource_id=row.resource_id,
        branch_id=row.branch_id,
        status=route_status_of(row.status),
        source="feed" if row.source == "feed" else "person",
        feed_ref=row.feed_ref,
        created_at=row.created_at,
        created_by=row.created_by,
        updated_at=row.updated_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
        optimized_at=row.optimized_at,
    )


def _route_values(route: Route) -> dict[str, Any]:
    return {
        "tenant_id": route.tenant_id,
        "day": route.day,
        "resource_id": route.resource_id,
        "branch_id": route.branch_id,
        "status": route.status,
        "source": route.source,
        "feed_ref": route.feed_ref,
        "created_at": route.created_at,
        "created_by": route.created_by,
        "updated_at": route.updated_at,
        "started_at": route.started_at,
        "finished_at": route.finished_at,
        "optimized_at": route.optimized_at,
    }


def _stop(row: RouteStopRow) -> Stop:
    return Stop(
        id=row.id,
        tenant_id=row.tenant_id,
        route_id=row.route_id,
        appointment_id=row.appointment_id,
        transfer_id=row.transfer_id,
        leg="pickup" if row.leg == "pickup" else "drop" if row.leg == "drop" else None,
        position=row.position,
        status=stop_status_of(row.status),
        drive_minutes=row.drive_minutes,
        arrive_by=row.arrive_by,
        arrived_at=row.arrived_at,
        finished_at=row.finished_at,
        reason_code=row.reason_code,
        note=row.note,
        proof_document_id=row.proof_document_id,
        photo_document_id=row.photo_document_id,
        by_user=row.by_user,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _stop_values(stop: Stop) -> dict[str, Any]:
    return {
        "tenant_id": stop.tenant_id,
        "route_id": stop.route_id,
        "appointment_id": stop.appointment_id,
        "transfer_id": stop.transfer_id,
        "leg": stop.leg,
        "position": stop.position,
        "status": stop.status,
        "drive_minutes": stop.drive_minutes,
        "arrive_by": stop.arrive_by,
        "arrived_at": stop.arrived_at,
        "finished_at": stop.finished_at,
        "reason_code": stop.reason_code,
        "note": stop.note,
        "proof_document_id": stop.proof_document_id,
        "photo_document_id": stop.photo_document_id,
        "by_user": stop.by_user,
        "created_at": stop.created_at,
        "updated_at": stop.updated_at,
    }


class SqlRouteStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _guarded(self, row: Any, said: str) -> None:
        await self._session.flush()
        try:
            async with self._session.begin_nested():
                self._session.add(row)
                await self._session.flush()
        except IntegrityError as error:
            raise ConflictError(said) from error

    async def add_route(self, route: Route) -> None:
        await self._guarded(
            RouteRow(id=route.id, **_route_values(route)),
            "that resource already has a route that day",
        )

    async def get_route(self, tenant_id: UUID, route_id: UUID) -> Route | None:
        row = await self._session.scalar(
            select(RouteRow)
            .where(RouteRow.id == route_id, RouteRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _route(row) if row is not None else None

    async def lock_route(self, tenant_id: UUID, route_id: UUID) -> Route | None:
        row = await self._session.scalar(
            select(RouteRow)
            .where(RouteRow.id == route_id, RouteRow.tenant_id == tenant_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _route(row) if row is not None else None

    async def save_route(self, route: Route) -> None:
        await self._session.execute(
            update(RouteRow)
            .where(RouteRow.id == route.id, RouteRow.tenant_id == route.tenant_id)
            .values(**_route_values(route))
        )

    async def routes(
        self,
        tenant_id: UUID,
        *,
        day: date | None,
        resource_ids: Sequence[UUID] | None,
        statuses: Collection[RouteStatus],
    ) -> builtins.list[Route]:
        where: list[Any] = [RouteRow.tenant_id == tenant_id, RouteRow.status.in_(list(statuses))]
        if day is not None:
            where.append(RouteRow.day == day)
        if resource_ids is not None:
            where.append(RouteRow.resource_id.in_(list(resource_ids)))
        rows = await self._session.scalars(
            select(RouteRow)
            .where(*where)
            .order_by(RouteRow.day, RouteRow.created_at, RouteRow.id)
            .execution_options(populate_existing=True)
        )
        return [_route(row) for row in rows]

    async def stops(self, tenant_id: UUID, route_id: UUID) -> builtins.list[Stop]:
        rows = await self._session.scalars(
            select(RouteStopRow)
            .where(RouteStopRow.tenant_id == tenant_id, RouteStopRow.route_id == route_id)
            .order_by(RouteStopRow.position, RouteStopRow.created_at)
            .execution_options(populate_existing=True)
        )
        return [_stop(row) for row in rows]

    async def get_stop(self, tenant_id: UUID, stop_id: UUID) -> Stop | None:
        row = await self._session.scalar(
            select(RouteStopRow)
            .where(RouteStopRow.id == stop_id, RouteStopRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _stop(row) if row is not None else None

    async def add_stop(self, stop: Stop) -> None:
        await self._guarded(
            RouteStopRow(id=stop.id, **_stop_values(stop)),
            "that transfer is already on a route"
            if stop.transfer_id is not None
            else "that appointment is already on a route",
        )

    async def save_stop(self, stop: Stop) -> None:
        await self._session.execute(
            update(RouteStopRow)
            .where(RouteStopRow.id == stop.id, RouteStopRow.tenant_id == stop.tenant_id)
            .values(**_stop_values(stop))
        )

    async def live_stops_of(
        self, tenant_id: UUID, appointment_ids: Sequence[UUID]
    ) -> builtins.list[Stop]:
        if not appointment_ids:
            return []
        rows = await self._session.scalars(
            select(RouteStopRow)
            .where(
                RouteStopRow.tenant_id == tenant_id,
                RouteStopRow.appointment_id.in_(list(appointment_ids)),
                RouteStopRow.status != "removed",
            )
            .execution_options(populate_existing=True)
        )
        return [_stop(row) for row in rows]

    async def transfer_stops_of(
        self, tenant_id: UUID, transfer_ids: Sequence[UUID]
    ) -> builtins.list[Stop]:
        if not transfer_ids:
            return []
        rows = await self._session.scalars(
            select(RouteStopRow)
            .where(
                RouteStopRow.tenant_id == tenant_id,
                RouteStopRow.transfer_id.in_(list(transfer_ids)),
                RouteStopRow.status != "removed",
            )
            .execution_options(populate_existing=True)
        )
        return [_stop(row) for row in rows]

    async def _position(self, row: PositionRow) -> Position:
        cipher = await field_cipher(self._session)
        said = cipher.open(bytes(row.place_sealed), place(SEALED_AT, "place", row.resource_id))
        latitude, longitude, accuracy = said.split(",")
        return Position(
            tenant_id=row.tenant_id,
            resource_id=row.resource_id,
            user_id=row.user_id,
            route_id=row.route_id,
            latitude=float(latitude),
            longitude=float(longitude),
            accuracy_m=int(accuracy) if accuracy else None,
            reported_at=row.reported_at,
        )

    async def position(self, tenant_id: UUID, resource_id: UUID) -> Position | None:
        row = await self._session.get(PositionRow, (tenant_id, resource_id), populate_existing=True)
        return await self._position(row) if row is not None else None

    async def positions(self, tenant_id: UUID) -> builtins.list[Position]:
        rows = await self._session.scalars(
            select(PositionRow)
            .where(PositionRow.tenant_id == tenant_id)
            .order_by(PositionRow.reported_at.desc())
            .execution_options(populate_existing=True)
        )
        return [await self._position(row) for row in rows]

    async def save_position(self, position: Position) -> None:
        cipher = await field_cipher(self._session)
        accuracy = "" if position.accuracy_m is None else str(position.accuracy_m)
        sealed = cipher.seal(
            f"{position.latitude:.6f},{position.longitude:.6f},{accuracy}",
            place(SEALED_AT, "place", position.resource_id),
        )
        values = {
            "user_id": position.user_id,
            "route_id": position.route_id,
            "place_sealed": sealed,
            "reported_at": position.reported_at,
        }
        await self._session.execute(
            insert(PositionRow)
            .values(tenant_id=position.tenant_id, resource_id=position.resource_id, **values)
            .on_conflict_do_update(index_elements=["tenant_id", "resource_id"], set_=values)
        )

    async def forget_position(self, tenant_id: UUID, resource_id: UUID) -> None:
        await self._session.execute(
            delete(PositionRow).where(
                PositionRow.tenant_id == tenant_id, PositionRow.resource_id == resource_id
            )
        )

    async def forget_positions_before(self, tenant_id: UUID, before: datetime) -> int:
        result = await self._session.execute(
            delete(PositionRow)
            .where(PositionRow.tenant_id == tenant_id, PositionRow.reported_at < before)
            .returning(PositionRow.resource_id)
        )
        return len(result.all())


def _device(row: PushDeviceRow) -> PushDevice:
    return PushDevice(
        id=row.id,
        tenant_id=row.tenant_id,
        user_id=row.user_id,
        token=row.token,
        platform=push_platform_of(row.platform),
        created_at=row.created_at,
        last_seen_at=row.last_seen_at,
    )


class SqlPushDevices:
    """Phones that take push notices. One row per token in an organization: a token that
    comes again from another person is theirs now (the phone changed hands)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def register(self, device: PushDevice, *, keep: int) -> PushDevice:
        values = {
            "user_id": device.user_id,
            "platform": device.platform,
            "last_seen_at": device.last_seen_at,
        }
        await self._session.execute(
            insert(PushDeviceRow)
            .values(
                id=device.id,
                tenant_id=device.tenant_id,
                token=device.token,
                created_at=device.created_at,
                **values,
            )
            .on_conflict_do_update(index_elements=["tenant_id", "token"], set_=values)
        )
        mine = await self.devices(device.tenant_id, device.user_id)
        for old in mine[keep:]:
            await self._session.execute(
                delete(PushDeviceRow).where(
                    PushDeviceRow.tenant_id == device.tenant_id, PushDeviceRow.id == old.id
                )
            )
        return next(d for d in mine if d.token == device.token)

    async def devices(self, tenant_id: UUID, user_id: UUID) -> builtins.list[PushDevice]:
        rows = await self._session.scalars(
            select(PushDeviceRow)
            .where(PushDeviceRow.tenant_id == tenant_id, PushDeviceRow.user_id == user_id)
            .order_by(PushDeviceRow.last_seen_at.desc(), PushDeviceRow.id)
            .execution_options(populate_existing=True)
        )
        return [_device(row) for row in rows]

    async def forget(self, tenant_id: UUID, token: str, *, user_id: UUID | None = None) -> bool:
        where: list[Any] = [PushDeviceRow.tenant_id == tenant_id, PushDeviceRow.token == token]
        if user_id is not None:
            where.append(PushDeviceRow.user_id == user_id)
        result = await self._session.execute(
            delete(PushDeviceRow).where(*where).returning(PushDeviceRow.id)
        )
        return bool(result.all())
