"""Resources, hours, blocks, types, appointments and their history in the tenant's
database.

An appointment's address is sealed. An appointment Intake booked (`source` "intake") is
sealed bound to "intake_appointments", where Intake first sealed them, so every row written
before the move opens unchanged; every other is bound to "scheduling_appointments". The
database refuses two holds on one seat of a resource at overlapping times; that refusal
is answered as a `ConflictError`.
"""

from __future__ import annotations

import builtins
from collections.abc import Collection, Sequence
from datetime import date, datetime, time
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import Date, Select, delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.scheduling.application.ports import Held
from connect.modules.scheduling.domain.appointments import (
    Appointment,
    Move,
    Source,
    Status,
    origin_of,
    status_of,
)
from connect.modules.scheduling.domain.calendar import (
    AppointmentType,
    Block,
    HoursException,
    HoursOwner,
    HoursRule,
    Interval,
    Mode,
    RecordSource,
    Resource,
    ResourceKind,
    Settings,
    Stretch,
    block_kind_of,
    clock,
    kind_of,
    mode_of,
)
from connect.modules.scheduling.infrastructure.models import (
    AppointmentMoveRow,
    AppointmentRow,
    BlockRow,
    HourExceptionRow,
    HourRuleRow,
    HoursRow,
    ResourceRow,
    SettingsRow,
    TypeRow,
)
from connect.platform.common.errors import ConflictError
from connect.platform.common.time import utcnow
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import FieldCipher, place

INTAKE_SEALED_AT = "intake_appointments"
"""Where Intake first sealed its setup addresses. Kept so every row written before the move
opens."""
SEALED_AT = "scheduling_appointments"

TAKEN = "that time is already taken; choose another"


def sealed_at(source: str) -> str:
    return INTAKE_SEALED_AT if source == "intake" else SEALED_AT


def _record_source(value: str) -> RecordSource:
    return "legacy" if value == "legacy" else "person"


def _source(value: str) -> Source:
    for source in ("intake", "legacy"):
        if source == value:
            return source
    return "person"


def _resource(row: ResourceRow) -> Resource:
    return Resource(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        kind=kind_of(row.kind),
        branch_id=row.branch_id,
        capacity=row.capacity,
        user_id=row.user_id,
        active=row.active,
        created_at=row.created_at,
        updated_at=row.updated_at,
        source=_record_source(row.source),
        legacy_id=row.legacy_id,
        feed_ref=row.feed_ref,
        vehicle_id=row.vehicle_id,
    )


def _owner(value: str) -> HoursOwner:
    return "branch" if value == "branch" else "resource"


def _clock_text(moment: time) -> str:
    return moment.strftime("%H:%M")


def _intervals_json(intervals: Sequence[Interval]) -> list[dict[str, Any]]:
    return [
        {"weekday": i.weekday, "starts": _clock_text(i.starts), "ends": _clock_text(i.ends)}
        for i in intervals
    ]


def _rule(row: HourRuleRow) -> HoursRule:
    intervals = tuple(
        Interval(int(entry["weekday"]), clock(str(entry["starts"])), clock(str(entry["ends"])))
        for entry in cast(list[dict[str, Any]], row.intervals)
    )
    return HoursRule(
        id=row.id,
        tenant_id=row.tenant_id,
        owner=_owner(row.owner_kind),
        owner_id=row.owner_id,
        starts_on=row.starts_on,
        ends_on=row.ends_on,
        every_weeks=row.every_weeks,
        intervals=intervals,
        note=row.note,
        split_from=row.split_from,
        active=row.active,
        created_at=row.created_at,
        created_by=row.created_by,
    )


def _exception(row: HourExceptionRow) -> HoursException:
    entries = cast(list[dict[str, Any]], row.stretches)
    stretches: tuple[Stretch, ...] = tuple(
        (clock(str(entry["starts"])), clock(str(entry["ends"]))) for entry in entries
    )
    first = entries[0] if entries else {}
    capacity = first.get("capacity")
    return HoursException(
        id=row.id,
        tenant_id=row.tenant_id,
        owner=_owner(row.owner_kind),
        owner_id=row.owner_id,
        day=row.day,
        stretches=stretches,
        reason=row.reason,
        active=row.active,
        created_at=row.created_at,
        created_by=row.created_by,
        capacity=int(capacity) if capacity else None,
        type_ids=tuple(UUID(str(v)) for v in first.get("type_ids") or ()),
    )


def _block(row: BlockRow) -> Block:
    return Block(
        id=row.id,
        tenant_id=row.tenant_id,
        kind=block_kind_of(row.kind),
        branch_id=row.branch_id,
        resource_id=row.resource_id,
        starts_at=row.starts_at,
        ends_at=row.ends_at,
        reason=row.reason,
        active=row.active,
        created_by=row.created_by,
        created_at=row.created_at,
        removed_at=row.removed_at,
        removed_by=row.removed_by,
        source=_record_source(row.source),
        legacy_id=row.legacy_id,
        yearly=row.yearly,
        series_id=row.series_id,
    )


def _type(row: TypeRow) -> AppointmentType:
    kinds: tuple[ResourceKind, ...] = tuple(kind_of(k) for k in row.resource_kinds)
    return AppointmentType(
        id=row.id,
        tenant_id=row.tenant_id,
        code=row.code,
        name=row.name,
        minutes=row.minutes,
        buffer_minutes=row.buffer_minutes,
        resource_kinds=kinds,
        mode=mode_of(row.mode),
        active=row.active,
        created_at=row.created_at,
        updated_at=row.updated_at,
        source=_record_source(row.source),
        legacy_id=row.legacy_id,
    )


def appointment_of(row: AppointmentRow, cipher: FieldCipher) -> Appointment:
    address = ""
    if row.address_sealed is not None:
        address = cipher.open(
            bytes(row.address_sealed), place(sealed_at(row.source), "address", row.id)
        )
    return Appointment(
        id=row.id,
        tenant_id=row.tenant_id,
        record_type=row.record_type,
        record_id=row.record_id,
        mode=mode_of(row.mode),
        starts_at=row.starts_at,
        ends_at=row.ends_at,
        time_zone=row.time_zone,
        status=status_of(row.status),
        created_at=row.created_at,
        updated_at=row.updated_at,
        order_id=row.order_id,
        contact_id=row.contact_id,
        type_id=row.type_id,
        purpose=row.purpose,
        branch_id=row.branch_id,
        resource_id=row.resource_id,
        seat=row.seat,
        held_until=row.held_until,
        address=address,
        reminder=row.reminder,
        notify=row.notify,
        booked_origin=origin_of(row.booked_origin),
        booked_by=row.booked_by,
        booked_by_module=row.booked_by_module,
        decided_at=row.decided_at,
        decided_by=row.decided_by,
        rescheduled_from=row.rescheduled_from,
        rescheduled_to=row.rescheduled_to,
        reminder_sent_at=row.reminder_sent_at,
        alerted_at=row.alerted_at,
        source=_source(row.source),
        legacy_id=row.legacy_id,
    )


def appointment_values(appointment: Appointment, cipher: FieldCipher) -> dict[str, Any]:
    sealed: bytes | None = None
    if appointment.address:
        sealed = cipher.seal(
            appointment.address, place(sealed_at(appointment.source), "address", appointment.id)
        )
    return {
        "tenant_id": appointment.tenant_id,
        "record_type": appointment.record_type,
        "record_id": appointment.record_id,
        "order_id": appointment.order_id,
        "contact_id": appointment.contact_id,
        "type_id": appointment.type_id,
        "mode": appointment.mode,
        "purpose": appointment.purpose,
        "branch_id": appointment.branch_id,
        "resource_id": appointment.resource_id,
        "seat": appointment.seat,
        "held_until": appointment.held_until,
        "starts_at": appointment.starts_at,
        "ends_at": appointment.ends_at,
        "time_zone": appointment.time_zone,
        "status": appointment.status,
        "reminder": appointment.reminder,
        "notify": appointment.notify,
        "address_sealed": sealed,
        "booked_origin": appointment.booked_origin,
        "booked_by": appointment.booked_by,
        "booked_by_module": appointment.booked_by_module,
        "decided_at": appointment.decided_at,
        "decided_by": appointment.decided_by,
        "rescheduled_from": appointment.rescheduled_from,
        "rescheduled_to": appointment.rescheduled_to,
        "reminder_sent_at": appointment.reminder_sent_at,
        "alerted_at": appointment.alerted_at,
        "created_at": appointment.created_at,
        "updated_at": appointment.updated_at,
        "source": appointment.source,
        "legacy_id": appointment.legacy_id,
    }


class SqlSchedulingStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _cipher(self) -> FieldCipher:
        return await field_cipher(self._session)

    async def _guarded(self, statement: Any = None, row: AppointmentRow | None = None) -> None:
        """Run the write in a savepoint; the database's refusal of a seat held twice is a
        conflict, and the transaction stays usable."""
        await self._session.flush()
        try:
            async with self._session.begin_nested():
                if row is not None:
                    self._session.add(row)
                if statement is not None:
                    await self._session.execute(statement)
                await self._session.flush()
        except IntegrityError as error:
            said = str(error.orig)
            if "no_double_booking" in said or "resource's capacity" in said:
                raise ConflictError(TAKEN) from error
            raise

    # ---- resources ----------------------------------------------------------------------

    async def add_resource(self, resource: Resource) -> None:
        self._session.add(
            ResourceRow(
                id=resource.id,
                tenant_id=resource.tenant_id,
                name=resource.name,
                kind=resource.kind,
                branch_id=resource.branch_id,
                capacity=resource.capacity,
                user_id=resource.user_id,
                active=resource.active,
                created_at=resource.created_at,
                updated_at=resource.updated_at,
                source=resource.source,
                legacy_id=resource.legacy_id,
                feed_ref=resource.feed_ref,
                vehicle_id=resource.vehicle_id,
            )
        )
        await self._session.flush()

    async def get_resource(self, tenant_id: UUID, resource_id: UUID) -> Resource | None:
        row = await self._session.scalar(
            select(ResourceRow)
            .where(ResourceRow.id == resource_id, ResourceRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _resource(row) if row is not None else None

    async def save_resource(self, resource: Resource) -> None:
        await self._session.execute(
            update(ResourceRow)
            .where(ResourceRow.id == resource.id, ResourceRow.tenant_id == resource.tenant_id)
            .values(
                name=resource.name,
                branch_id=resource.branch_id,
                capacity=resource.capacity,
                user_id=resource.user_id,
                active=resource.active,
                updated_at=resource.updated_at,
                feed_ref=resource.feed_ref,
                vehicle_id=resource.vehicle_id,
            )
        )

    async def resources(
        self,
        tenant_id: UUID,
        *,
        branch_id: UUID | None,
        kind: ResourceKind | None,
        active_only: bool,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Resource], int]:
        where: list[Any] = [ResourceRow.tenant_id == tenant_id]
        if branch_id is not None:
            where.append(ResourceRow.branch_id == branch_id)
        if kind is not None:
            where.append(ResourceRow.kind == kind)
        if active_only:
            where.append(ResourceRow.active.is_(True))
        total = await self._session.scalar(
            select(func.count()).select_from(ResourceRow).where(*where)
        )
        rows = await self._session.scalars(
            select(ResourceRow)
            .where(*where)
            .order_by(ResourceRow.name, ResourceRow.id)
            .limit(limit)
            .offset(offset)
        )
        return [_resource(row) for row in rows], int(total or 0)

    async def lock_resource(self, tenant_id: UUID, resource_id: UUID) -> None:
        await self._session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"scheduling-resource:{tenant_id}:{resource_id}"},
        )

    # ---- hours --------------------------------------------------------------------------

    async def week(
        self, tenant_id: UUID, owner: HoursOwner, owner_id: UUID
    ) -> builtins.list[Interval]:
        rows = await self._session.scalars(
            select(HoursRow)
            .where(
                HoursRow.tenant_id == tenant_id,
                HoursRow.owner_kind == owner,
                HoursRow.owner_id == owner_id,
            )
            .order_by(HoursRow.weekday, HoursRow.starts)
        )
        return [Interval(row.weekday, row.starts, row.ends) for row in rows]

    async def replace_week(
        self, tenant_id: UUID, owner: HoursOwner, owner_id: UUID, week: Sequence[Interval]
    ) -> None:
        await self._session.execute(
            delete(HoursRow).where(
                HoursRow.tenant_id == tenant_id,
                HoursRow.owner_kind == owner,
                HoursRow.owner_id == owner_id,
            )
        )
        for interval in week:
            self._session.add(
                HoursRow(
                    id=uuid4(),
                    tenant_id=tenant_id,
                    owner_kind=owner,
                    owner_id=owner_id,
                    weekday=interval.weekday,
                    starts=interval.starts,
                    ends=interval.ends,
                )
            )
        await self._session.flush()

    async def rules(
        self, tenant_id: UUID, owner: HoursOwner, owner_id: UUID
    ) -> builtins.list[HoursRule]:
        rows = await self._session.scalars(
            select(HourRuleRow)
            .where(
                HourRuleRow.tenant_id == tenant_id,
                HourRuleRow.owner_kind == owner,
                HourRuleRow.owner_id == owner_id,
            )
            .order_by(HourRuleRow.starts_on, HourRuleRow.created_at)
            .execution_options(populate_existing=True)
        )
        return [_rule(row) for row in rows]

    async def get_rule(self, tenant_id: UUID, rule_id: UUID) -> HoursRule | None:
        row = await self._session.scalar(
            select(HourRuleRow)
            .where(HourRuleRow.id == rule_id, HourRuleRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _rule(row) if row is not None else None

    async def add_rule(self, rule: HoursRule) -> None:
        self._session.add(
            HourRuleRow(
                id=rule.id,
                tenant_id=rule.tenant_id,
                owner_kind=rule.owner,
                owner_id=rule.owner_id,
                starts_on=rule.starts_on,
                ends_on=rule.ends_on,
                every_weeks=rule.every_weeks,
                intervals=_intervals_json(rule.intervals),
                note=rule.note,
                split_from=rule.split_from,
                active=rule.active,
                created_at=rule.created_at,
                created_by=rule.created_by,
            )
        )
        await self._session.flush()

    async def save_rule(self, rule: HoursRule) -> None:
        await self._session.execute(
            update(HourRuleRow)
            .where(HourRuleRow.id == rule.id, HourRuleRow.tenant_id == rule.tenant_id)
            .values(ends_on=rule.ends_on, active=rule.active)
        )

    async def exceptions(
        self, tenant_id: UUID, owner: HoursOwner, owner_id: UUID, first: date, last: date
    ) -> builtins.list[HoursException]:
        rows = await self._session.scalars(
            select(HourExceptionRow)
            .where(
                HourExceptionRow.tenant_id == tenant_id,
                HourExceptionRow.owner_kind == owner,
                HourExceptionRow.owner_id == owner_id,
                HourExceptionRow.day >= first,
                HourExceptionRow.day <= last,
            )
            .order_by(HourExceptionRow.day, HourExceptionRow.created_at)
            .execution_options(populate_existing=True)
        )
        return [_exception(row) for row in rows]

    async def get_exception(self, tenant_id: UUID, exception_id: UUID) -> HoursException | None:
        row = await self._session.scalar(
            select(HourExceptionRow)
            .where(HourExceptionRow.id == exception_id, HourExceptionRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _exception(row) if row is not None else None

    async def add_exception(self, exception: HoursException) -> None:
        self._session.add(
            HourExceptionRow(
                id=exception.id,
                tenant_id=exception.tenant_id,
                owner_kind=exception.owner,
                owner_id=exception.owner_id,
                day=exception.day,
                stretches=[
                    {
                        "starts": _clock_text(a),
                        "ends": _clock_text(b),
                        "capacity": exception.capacity,
                        "type_ids": [str(t) for t in exception.type_ids],
                    }
                    for a, b in exception.stretches
                ],
                reason=exception.reason,
                active=exception.active,
                created_at=exception.created_at,
                created_by=exception.created_by,
            )
        )
        await self._session.flush()

    async def save_exception(self, exception: HoursException) -> None:
        await self._session.execute(
            update(HourExceptionRow)
            .where(
                HourExceptionRow.id == exception.id,
                HourExceptionRow.tenant_id == exception.tenant_id,
            )
            .values(active=exception.active)
        )

    # ---- blocks -------------------------------------------------------------------------

    async def add_block(self, block: Block) -> None:
        self._session.add(
            BlockRow(
                id=block.id,
                tenant_id=block.tenant_id,
                kind=block.kind,
                branch_id=block.branch_id,
                resource_id=block.resource_id,
                starts_at=block.starts_at,
                ends_at=block.ends_at,
                reason=block.reason,
                active=block.active,
                created_by=block.created_by,
                created_at=block.created_at,
                source=block.source,
                legacy_id=block.legacy_id,
                yearly=block.yearly,
                series_id=block.series_id,
            )
        )
        await self._session.flush()

    async def get_block(self, tenant_id: UUID, block_id: UUID) -> Block | None:
        row = await self._session.scalar(
            select(BlockRow)
            .where(BlockRow.id == block_id, BlockRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _block(row) if row is not None else None

    async def save_block(self, block: Block) -> None:
        await self._session.execute(
            update(BlockRow)
            .where(BlockRow.id == block.id, BlockRow.tenant_id == block.tenant_id)
            .values(
                active=block.active,
                removed_at=block.removed_at,
                removed_by=block.removed_by,
                yearly=block.yearly,
            )
        )

    async def yearly(self, tenant_id: UUID) -> builtins.list[Block]:
        rows = await self._session.scalars(
            select(BlockRow)
            .where(BlockRow.tenant_id == tenant_id, BlockRow.series_id.is_not(None))
            .order_by(BlockRow.starts_at, BlockRow.id)
            .execution_options(populate_existing=True)
        )
        return [_block(row) for row in rows]

    async def blocks(
        self, tenant_id: UUID, starts: datetime, ends: datetime, *, active_only: bool
    ) -> builtins.list[Block]:
        where: list[Any] = [
            BlockRow.tenant_id == tenant_id,
            BlockRow.starts_at < ends,
            BlockRow.ends_at > starts,
        ]
        if active_only:
            where.append(BlockRow.active.is_(True))
        rows = await self._session.scalars(
            select(BlockRow).where(*where).order_by(BlockRow.starts_at, BlockRow.id)
        )
        return [_block(row) for row in rows]

    # ---- types --------------------------------------------------------------------------

    async def add_type(self, kind: AppointmentType) -> None:
        added = await self._session.execute(
            insert(TypeRow)
            .values(
                id=kind.id,
                tenant_id=kind.tenant_id,
                code=kind.code,
                name=kind.name,
                minutes=kind.minutes,
                buffer_minutes=kind.buffer_minutes,
                resource_kinds=list(kind.resource_kinds),
                mode=kind.mode,
                active=kind.active,
                created_at=kind.created_at,
                updated_at=kind.updated_at,
                source=kind.source,
                legacy_id=kind.legacy_id,
            )
            .on_conflict_do_nothing(constraint="scheduling_types_code_unique")
            .returning(TypeRow.id)
        )
        if added.scalar() is None:
            raise ConflictError(f"the code {kind.code} is already used")

    async def get_type(self, tenant_id: UUID, type_id: UUID) -> AppointmentType | None:
        row = await self._session.scalar(
            select(TypeRow)
            .where(TypeRow.id == type_id, TypeRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _type(row) if row is not None else None

    async def save_type(self, kind: AppointmentType) -> None:
        await self._session.execute(
            update(TypeRow)
            .where(TypeRow.id == kind.id, TypeRow.tenant_id == kind.tenant_id)
            .values(
                name=kind.name,
                minutes=kind.minutes,
                buffer_minutes=kind.buffer_minutes,
                resource_kinds=list(kind.resource_kinds),
                mode=kind.mode,
                active=kind.active,
                updated_at=kind.updated_at,
            )
        )

    async def types(self, tenant_id: UUID, *, active_only: bool) -> builtins.list[AppointmentType]:
        where: list[Any] = [TypeRow.tenant_id == tenant_id]
        if active_only:
            where.append(TypeRow.active.is_(True))
        rows = await self._session.scalars(select(TypeRow).where(*where).order_by(TypeRow.name))
        return [_type(row) for row in rows]

    # ---- appointments -------------------------------------------------------------------

    async def add_appointment(self, appointment: Appointment) -> None:
        values = appointment_values(appointment, await self._cipher())
        await self._guarded(row=AppointmentRow(id=appointment.id, **values))

    def _one(self, tenant_id: UUID, appointment_id: UUID) -> Select[AppointmentRow]:
        return (
            select(AppointmentRow)
            .where(AppointmentRow.id == appointment_id, AppointmentRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )

    async def get_appointment(self, tenant_id: UUID, appointment_id: UUID) -> Appointment | None:
        row = await self._session.scalar(self._one(tenant_id, appointment_id))
        return appointment_of(row, await self._cipher()) if row is not None else None

    async def lock_appointment(self, tenant_id: UUID, appointment_id: UUID) -> Appointment | None:
        row = await self._session.scalar(self._one(tenant_id, appointment_id).with_for_update())
        return appointment_of(row, await self._cipher()) if row is not None else None

    async def save_appointment(self, appointment: Appointment) -> None:
        values = appointment_values(appointment, await self._cipher())
        await self._guarded(
            update(AppointmentRow)
            .where(
                AppointmentRow.id == appointment.id,
                AppointmentRow.tenant_id == appointment.tenant_id,
            )
            .values(**values)
        )

    async def appointments(
        self,
        tenant_id: UUID,
        *,
        starts: datetime | None,
        ends: datetime | None,
        statuses: Collection[Status],
        resource_id: UUID | None,
        branch_id: UUID | None,
        record_type: str | None,
        record_id: UUID | None,
        order_id: UUID | None,
        contact_id: UUID | None,
        limit: int,
        offset: int,
        mode: Mode | None = None,
    ) -> tuple[builtins.list[Appointment], int]:
        where: list[Any] = [
            AppointmentRow.tenant_id == tenant_id,
            AppointmentRow.status.in_(list(statuses)),
        ]
        if mode is not None:
            where.append(AppointmentRow.mode == mode)
        if starts is not None:
            where.append(AppointmentRow.starts_at >= starts)
        if ends is not None:
            where.append(AppointmentRow.starts_at < ends)
        for column, value in (
            (AppointmentRow.resource_id, resource_id),
            (AppointmentRow.branch_id, branch_id),
            (AppointmentRow.record_type, record_type),
            (AppointmentRow.record_id, record_id),
            (AppointmentRow.order_id, order_id),
            (AppointmentRow.contact_id, contact_id),
        ):
            if value is not None:
                where.append(column == value)
        total = await self._session.scalar(
            select(func.count()).select_from(AppointmentRow).where(*where)
        )
        rows = await self._session.scalars(
            select(AppointmentRow)
            .where(*where)
            .order_by(AppointmentRow.starts_at, AppointmentRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        cipher = await self._cipher()
        return [appointment_of(row, cipher) for row in rows], int(total or 0)

    async def day_counts(
        self,
        tenant_id: UUID,
        *,
        starts: datetime,
        ends: datetime,
        time_zone: str,
        resource_id: UUID | None,
        branch_id: UUID | None,
    ) -> builtins.list[tuple[date, Status, int]]:
        local_day = func.cast(func.timezone(time_zone, AppointmentRow.starts_at), Date)
        where: list[Any] = [
            AppointmentRow.tenant_id == tenant_id,
            AppointmentRow.starts_at >= starts,
            AppointmentRow.starts_at < ends,
        ]
        if resource_id is not None:
            where.append(AppointmentRow.resource_id == resource_id)
        if branch_id is not None:
            where.append(AppointmentRow.branch_id == branch_id)
        rows = await self._session.execute(
            select(local_day, AppointmentRow.status, func.count())
            .where(*where)
            .group_by(local_day, AppointmentRow.status)
        )
        return [(day, status_of(status), int(count)) for day, status, count in rows]

    async def held(
        self, tenant_id: UUID, resource_ids: Sequence[UUID], starts: datetime, ends: datetime
    ) -> dict[UUID, builtins.list[Held]]:
        found: dict[UUID, builtins.list[Held]] = {}
        if not resource_ids:
            return found
        rows = await self._session.execute(
            select(
                AppointmentRow.resource_id,
                AppointmentRow.starts_at,
                AppointmentRow.held_until,
                AppointmentRow.seat,
            ).where(
                AppointmentRow.tenant_id == tenant_id,
                AppointmentRow.resource_id.in_(list(resource_ids)),
                AppointmentRow.held_until.is_not(None),
                AppointmentRow.starts_at < ends,
                AppointmentRow.held_until > starts,
            )
        )
        for resource_id, start, until, seat in rows:
            if resource_id is not None and until is not None and seat is not None:
                found.setdefault(resource_id, []).append((start, until, seat))
        return found

    async def starts_between(
        self, tenant_id: UUID, record_type: str, starts: datetime, ends: datetime
    ) -> builtins.list[datetime]:
        found = await self._session.scalars(
            select(AppointmentRow.starts_at).where(
                AppointmentRow.tenant_id == tenant_id,
                AppointmentRow.record_type == record_type,
                AppointmentRow.status.not_in(["cancelled", "no_show", "rescheduled"]),
                AppointmentRow.starts_at >= starts,
                AppointmentRow.starts_at < ends,
            )
        )
        return list(found)

    async def _due(self, *where: Any) -> builtins.list[Appointment]:
        rows = await self._session.scalars(
            select(AppointmentRow)
            .where(*where)
            .order_by(AppointmentRow.starts_at)
            .limit(500)
            .execution_options(populate_existing=True)
        )
        cipher = await self._cipher()
        return [appointment_of(row, cipher) for row in rows]

    async def due_reminders(
        self, tenant_id: UUID, now: datetime, until: datetime
    ) -> builtins.list[Appointment]:
        return await self._due(
            AppointmentRow.tenant_id == tenant_id,
            AppointmentRow.status.in_(["booked", "confirmed"]),
            AppointmentRow.notify.is_(True),
            AppointmentRow.contact_id.is_not(None),
            AppointmentRow.reminder_sent_at.is_(None),
            AppointmentRow.starts_at > now,
            AppointmentRow.starts_at <= until,
        )

    async def unconfirmed(
        self, tenant_id: UUID, now: datetime, until: datetime
    ) -> builtins.list[Appointment]:
        return await self._due(
            AppointmentRow.tenant_id == tenant_id,
            AppointmentRow.status.in_(["requested", "booked"]),
            AppointmentRow.alerted_at.is_(None),
            AppointmentRow.starts_at > now,
            AppointmentRow.starts_at <= until,
        )

    async def add_move(self, move: Move) -> None:
        self._session.add(
            AppointmentMoveRow(
                id=move.id,
                tenant_id=move.tenant_id,
                appointment_id=move.appointment_id,
                at=move.at,
                from_status=move.from_status,
                to_status=move.to_status,
                origin=move.origin,
                by_user=move.by_user,
                by_module=move.by_module,
                reason=move.reason,
            )
        )
        await self._session.flush()

    async def moves(self, tenant_id: UUID, appointment_id: UUID) -> builtins.list[Move]:
        rows = await self._session.scalars(
            select(AppointmentMoveRow)
            .where(
                AppointmentMoveRow.tenant_id == tenant_id,
                AppointmentMoveRow.appointment_id == appointment_id,
            )
            .order_by(AppointmentMoveRow.at, AppointmentMoveRow.seq)
        )
        return [
            Move(
                id=row.id,
                tenant_id=row.tenant_id,
                appointment_id=row.appointment_id,
                at=row.at,
                from_status=status_of(row.from_status) if row.from_status else None,
                to_status=status_of(row.to_status),
                origin=origin_of(row.origin),
                by_user=row.by_user,
                by_module=row.by_module,
                reason=row.reason,
            )
            for row in rows
        ]

    async def repoint_contact(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        await self._session.execute(
            update(AppointmentRow)
            .where(AppointmentRow.tenant_id == tenant_id, AppointmentRow.contact_id == from_id)
            .values(contact_id=to_id, updated_at=utcnow())
        )

    # ---- settings -----------------------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> Settings | None:
        row = await self._session.get(SettingsRow, tenant_id, populate_existing=True)
        if row is None:
            return None
        return Settings(
            tenant_id=row.tenant_id,
            reminder_hours=row.reminder_hours,
            confirm_alert_hours=row.confirm_alert_hours,
            send_confirmations=row.send_confirmations,
            order_moves={str(k): str(v) for k, v in (row.order_moves or {}).items()},
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_settings(self, settings: Settings) -> None:
        values = {
            "reminder_hours": settings.reminder_hours,
            "confirm_alert_hours": settings.confirm_alert_hours,
            "send_confirmations": settings.send_confirmations,
            "order_moves": dict(settings.order_moves),
            "updated_at": settings.updated_at or utcnow(),
            "updated_by": settings.updated_by,
        }
        await self._session.execute(
            insert(SettingsRow)
            .values(tenant_id=settings.tenant_id, **values)
            .on_conflict_do_update(index_elements=["tenant_id"], set_=values)
        )
