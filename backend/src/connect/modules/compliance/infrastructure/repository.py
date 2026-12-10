"""Monitored devices, daily usage, evaluations, history and settings in the tenant's
database.

A device's serial and the device maker's references are sealed, bound to
"compliance_devices". Usage is kept once per device and day: a day given again replaces
the one kept. The database refuses a second live device for one order item code; that is
answered as a `ConflictError`.
"""

from __future__ import annotations

import builtins
from collections.abc import Collection, Sequence
from datetime import date, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.compliance.domain.devices import (
    AHI_LIMIT,
    CENTRAL_LIMIT,
    ISSUE_DAYS,
    LEAK_LIMIT,
    NO_DATA_DAYS,
    Device,
    DeviceIssue,
    DeviceMove,
    DeviceStatus,
    RecordSource,
    Settings,
    UsageDay,
    Window,
    device_status_of,
    usage_source_of,
)
from connect.modules.compliance.infrastructure.models import (
    DeviceMoveRow,
    DeviceRow,
    SettingsRow,
    TherapyRow,
    UsageRow,
    WindowRow,
)
from connect.modules.compliance.infrastructure.work_repository import SqlWorkRows
from connect.platform.common.errors import ConflictError
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import FieldCipher, place

SEALED_AT = "compliance_devices"
_LIVE = ["monitoring", "at_risk", "met", "not_met"]


def _source(value: str) -> RecordSource:
    return "legacy" if value == "legacy" else "person"


def _issue_where(issue: DeviceIssue, today: date) -> list[Any]:
    """The conditions of one of the old dashboard's other buckets (see `DeviceIssue`)."""
    live = [DeviceRow.status.in_(_LIVE), DeviceRow.removed_reason == ""]
    recent = exists().where(
        UsageRow.device_id == DeviceRow.id, UsageRow.day >= today - timedelta(days=NO_DATA_DAYS)
    )
    since = today - timedelta(days=ISSUE_DAYS)

    def averaged(column: Any, limit: float, *, above: bool = False) -> Any:
        mean = func.avg(column)
        return DeviceRow.id.in_(
            select(TherapyRow.device_id)
            .where(TherapyRow.day >= since)
            .group_by(TherapyRow.device_id)
            .having(mean > limit if above else mean >= limit)
        )

    leak = averaged(TherapyRow.leak_95, LEAK_LIMIT, above=True)
    ahi = averaged(TherapyRow.ahi, AHI_LIMIT)
    central = averaged(TherapyRow.central_ai, CENTRAL_LIMIT)
    if issue == "no_data":
        return [*live, ~recent]
    if issue == "ad_hoc":
        return [*live, DeviceRow.maker == "", DeviceRow.has_device_reference.is_(False)]
    if issue == "therapy":
        return [*live, leak]
    if issue == "ahi":
        return [*live, ahi]
    if issue == "central_apnea":
        return [*live, central]
    if issue == "initial":
        return [DeviceRow.status == "met", DeviceRow.long_term_since.is_(None)]
    if issue == "long_term":
        return [DeviceRow.status == "met", DeviceRow.long_term_since.is_not(None)]
    return [*live, recent, ~leak, ~ahi, ~central]


def _like(q: str) -> str:
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _open(cipher: FieldCipher, value: bytes | None, name: str, device_id: UUID) -> str:
    if value is None:
        return ""
    return cipher.open(bytes(value), place(SEALED_AT, name, device_id))


def _seal(cipher: FieldCipher, value: str, name: str, device_id: UUID) -> bytes | None:
    return cipher.seal(value, place(SEALED_AT, name, device_id)) if value else None


def _device(row: DeviceRow, cipher: FieldCipher) -> Device:
    return Device(
        id=row.id,
        tenant_id=row.tenant_id,
        contact_id=row.contact_id,
        order_id=row.order_id,
        item_code=row.item_code,
        setup_on=row.setup_on,
        status=device_status_of(row.status),
        created_at=row.created_at,
        updated_at=row.updated_at,
        branch_id=row.branch_id,
        serial=_open(cipher, row.serial_sealed, "serial", row.id),
        patient_reference=_open(cipher, row.patient_reference_sealed, "patient_reference", row.id),
        device_reference=_open(cipher, row.device_reference_sealed, "device_reference", row.id),
        status_reason=row.status_reason,
        fetched_through=row.fetched_through,
        met_on=row.met_on,
        alerted_status=row.alerted_status,
        coached_at=row.coached_at,
        created_by=row.created_by,
        source=_source(row.source),
        legacy_id=row.legacy_id,
        maker=row.maker,
        trial=row.trial,
        first_trial_id=row.first_trial_id,
        removed_reason=row.removed_reason,
        removed_at=row.removed_at,
        enrolled_at=row.enrolled_at,
        met_order_id=row.met_order_id,
        long_term_since=row.long_term_since,
        next_check_on=row.next_check_on,
    )


def _values(device: Device, cipher: FieldCipher) -> dict[str, Any]:
    return {
        "status": device.status,
        "status_reason": device.status_reason,
        "branch_id": device.branch_id,
        "contact_id": device.contact_id,
        "serial_sealed": _seal(cipher, device.serial, "serial", device.id),
        "patient_reference_sealed": _seal(
            cipher, device.patient_reference, "patient_reference", device.id
        ),
        "device_reference_sealed": _seal(
            cipher, device.device_reference, "device_reference", device.id
        ),
        "has_device_reference": bool(device.device_reference),
        "fetched_through": device.fetched_through,
        "met_on": device.met_on,
        "alerted_status": device.alerted_status,
        "coached_at": device.coached_at,
        "updated_at": device.updated_at,
        "maker": device.maker,
        "removed_reason": device.removed_reason,
        "removed_at": device.removed_at,
        "enrolled_at": device.enrolled_at,
        "met_order_id": device.met_order_id,
        "long_term_since": device.long_term_since,
        "next_check_on": device.next_check_on,
    }


class SqlComplianceStore(SqlWorkRows):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _cipher(self) -> FieldCipher:
        return await field_cipher(self._session)

    async def add_device(self, device: Device) -> None:
        cipher = await self._cipher()
        await self._session.flush()
        try:
            async with self._session.begin_nested():
                self._session.add(
                    DeviceRow(
                        id=device.id,
                        tenant_id=device.tenant_id,
                        order_id=device.order_id,
                        item_code=device.item_code,
                        setup_on=device.setup_on,
                        created_at=device.created_at,
                        created_by=device.created_by,
                        source=device.source,
                        legacy_id=device.legacy_id,
                        trial=device.trial,
                        first_trial_id=device.first_trial_id,
                        **_values(device, cipher),
                    )
                )
                await self._session.flush()
        except IntegrityError as error:
            if "compliance_devices_one_live" in str(error.orig):
                raise ConflictError("this item of the order is already monitored") from error
            raise

    async def _one(self, tenant_id: UUID, device_id: UUID, *, lock: bool) -> Device | None:
        query = select(DeviceRow).where(DeviceRow.id == device_id, DeviceRow.tenant_id == tenant_id)
        if lock:
            query = query.with_for_update()
        row = await self._session.scalar(query.execution_options(populate_existing=True))
        return _device(row, await self._cipher()) if row is not None else None

    async def get_device(self, tenant_id: UUID, device_id: UUID) -> Device | None:
        return await self._one(tenant_id, device_id, lock=False)

    async def lock_device(self, tenant_id: UUID, device_id: UUID) -> Device | None:
        return await self._one(tenant_id, device_id, lock=True)

    async def save_device(self, device: Device) -> None:
        await self._session.execute(
            update(DeviceRow)
            .where(DeviceRow.id == device.id, DeviceRow.tenant_id == device.tenant_id)
            .values(**_values(device, await self._cipher()))
        )

    async def devices(
        self,
        tenant_id: UUID,
        *,
        q: str,
        statuses: Collection[DeviceStatus],
        contact_id: UUID | None,
        order_id: UUID | None,
        setup_from: date | None,
        setup_to: date | None,
        limit: int,
        offset: int,
        removed: bool | None = None,
        issue: DeviceIssue | None = None,
        today: date | None = None,
        branch_id: UUID | None = None,
        maker: str | None = None,
    ) -> tuple[builtins.list[Device], int]:
        where: list[Any] = [DeviceRow.tenant_id == tenant_id]
        if issue is not None:
            where.extend(_issue_where(issue, today or date.today()))
        if branch_id is not None:
            where.append(DeviceRow.branch_id == branch_id)
        if maker is not None:
            where.append(DeviceRow.maker == maker)
        if removed is not None:
            where.append(
                DeviceRow.removed_reason != "" if removed else DeviceRow.removed_reason == ""
            )
        if statuses:
            where.append(DeviceRow.status.in_(list(statuses)))
        if contact_id is not None:
            where.append(DeviceRow.contact_id == contact_id)
        if order_id is not None:
            where.append(DeviceRow.order_id == order_id)
        if setup_from is not None:
            where.append(DeviceRow.setup_on >= setup_from)
        if setup_to is not None:
            where.append(DeviceRow.setup_on <= setup_to)
        if q:
            pattern = _like(q)
            where.append(
                or_(
                    DeviceRow.item_code.ilike(pattern, escape="\\"),
                    DeviceRow.status_reason.ilike(pattern, escape="\\"),
                )
            )
        total = await self._session.scalar(
            select(func.count()).select_from(DeviceRow).where(*where)
        )
        rows = await self._session.scalars(
            select(DeviceRow)
            .where(*where)
            .order_by(DeviceRow.setup_on.desc(), DeviceRow.created_at.desc(), DeviceRow.id)
            .limit(limit)
            .offset(offset)
        )
        cipher = await self._cipher()
        return [_device(row, cipher) for row in rows], int(total or 0)

    async def live_devices(self, tenant_id: UUID) -> builtins.list[Device]:
        rows = await self._session.scalars(
            select(DeviceRow)
            .where(DeviceRow.tenant_id == tenant_id, DeviceRow.status.in_(_LIVE))
            .order_by(DeviceRow.created_at, DeviceRow.id)
        )
        cipher = await self._cipher()
        return [_device(row, cipher) for row in rows]

    async def put_usage(self, days: Sequence[UsageDay]) -> int:
        if not days:
            return 0
        tenant = await self._session.scalar(
            select(DeviceRow.tenant_id).where(DeviceRow.id == days[0].device_id)
        )
        statement = insert(UsageRow).values(
            [
                {
                    "device_id": d.device_id,
                    "day": d.day,
                    "tenant_id": tenant,
                    "minutes": d.minutes,
                    "source": d.source,
                    "received_at": d.received_at,
                }
                for d in days
            ]
        )
        statement = statement.on_conflict_do_update(
            index_elements=[UsageRow.device_id, UsageRow.day],
            set_={
                "minutes": statement.excluded.minutes,
                "source": statement.excluded.source,
                "received_at": statement.excluded.received_at,
            },
            where=or_(
                UsageRow.minutes != statement.excluded.minutes,
                UsageRow.source != statement.excluded.source,
            ),
        )
        result = await self._session.execute(statement)
        return int(getattr(result, "rowcount", 0) or 0)

    async def usage(
        self, tenant_id: UUID, device_id: UUID, start: date | None, end: date | None
    ) -> builtins.list[UsageDay]:
        where: list[Any] = [UsageRow.tenant_id == tenant_id, UsageRow.device_id == device_id]
        if start is not None:
            where.append(UsageRow.day >= start)
        if end is not None:
            where.append(UsageRow.day <= end)
        rows = await self._session.scalars(select(UsageRow).where(*where).order_by(UsageRow.day))
        return [
            UsageDay(
                device_id=r.device_id,
                day=r.day,
                minutes=r.minutes,
                source=usage_source_of(r.source),
                received_at=r.received_at,
            )
            for r in rows
        ]

    async def add_window(self, window: Window) -> None:
        self._session.add(
            WindowRow(
                id=window.id,
                tenant_id=window.tenant_id,
                device_id=window.device_id,
                evaluated_at=window.evaluated_at,
                result=window.result,
                window_start=window.window_start,
                window_end=window.window_end,
                days_required=window.days_required,
                days_met=window.days_met,
                rule_set_id=window.rule_set_id,
                rule_version=window.rule_version,
                inputs=dict(window.inputs),
            )
        )
        await self._session.flush()

    async def windows(
        self, tenant_id: UUID, device_id: UUID, *, limit: int
    ) -> builtins.list[Window]:
        rows = await self._session.scalars(
            select(WindowRow)
            .where(WindowRow.tenant_id == tenant_id, WindowRow.device_id == device_id)
            .order_by(WindowRow.evaluated_at.desc(), WindowRow.seq.desc())
            .limit(limit)
        )
        return [
            Window(
                id=r.id,
                tenant_id=r.tenant_id,
                device_id=r.device_id,
                evaluated_at=r.evaluated_at,
                result=r.result,
                window_start=r.window_start,
                window_end=r.window_end,
                days_required=r.days_required,
                days_met=r.days_met,
                rule_set_id=r.rule_set_id,
                rule_version=r.rule_version,
                inputs=dict(r.inputs),
            )
            for r in rows
        ]

    async def latest_windows(
        self, tenant_id: UUID, device_ids: Collection[UUID]
    ) -> dict[UUID, Window]:
        if not device_ids:
            return {}
        newest = (
            select(
                WindowRow.id,
                func.row_number()
                .over(
                    partition_by=WindowRow.device_id,
                    order_by=(WindowRow.evaluated_at.desc(), WindowRow.seq.desc()),
                )
                .label("place"),
            )
            .where(WindowRow.tenant_id == tenant_id, WindowRow.device_id.in_(list(device_ids)))
            .subquery()
        )
        rows = await self._session.scalars(
            select(WindowRow).join(newest, newest.c.id == WindowRow.id).where(newest.c.place == 1)
        )
        return {
            r.device_id: Window(
                id=r.id,
                tenant_id=r.tenant_id,
                device_id=r.device_id,
                evaluated_at=r.evaluated_at,
                result=r.result,
                window_start=r.window_start,
                window_end=r.window_end,
                days_required=r.days_required,
                days_met=r.days_met,
                rule_set_id=r.rule_set_id,
                rule_version=r.rule_version,
                inputs=dict(r.inputs),
            )
            for r in rows
        }

    async def usage_days(self, tenant_id: UUID, device_ids: Collection[UUID]) -> dict[UUID, int]:
        if not device_ids:
            return {}
        rows = await self._session.execute(
            select(UsageRow.device_id, func.count())
            .where(UsageRow.tenant_id == tenant_id, UsageRow.device_id.in_(list(device_ids)))
            .group_by(UsageRow.device_id)
        )
        return {device_id: int(count) for device_id, count in rows}

    async def add_move(self, move: DeviceMove) -> None:
        self._session.add(
            DeviceMoveRow(
                id=move.id,
                tenant_id=move.tenant_id,
                device_id=move.device_id,
                at=move.at,
                from_status=move.from_status,
                to_status=move.to_status,
                origin=move.origin,
                by_user=move.by_user,
                reason=move.reason,
            )
        )
        await self._session.flush()

    async def moves(self, tenant_id: UUID, device_id: UUID) -> builtins.list[DeviceMove]:
        rows = await self._session.scalars(
            select(DeviceMoveRow)
            .where(DeviceMoveRow.tenant_id == tenant_id, DeviceMoveRow.device_id == device_id)
            .order_by(DeviceMoveRow.at, DeviceMoveRow.seq)
        )
        return [
            DeviceMove(
                id=r.id,
                tenant_id=r.tenant_id,
                device_id=r.device_id,
                from_status=device_status_of(r.from_status) if r.from_status else None,
                to_status=device_status_of(r.to_status),
                at=r.at,
                origin="person" if r.origin == "person" else "system",
                by_user=r.by_user,
                reason=r.reason,
            )
            for r in rows
        ]

    async def settings(self, tenant_id: UUID) -> Settings | None:
        row = await self._session.get(SettingsRow, tenant_id, populate_existing=True)
        if row is None:
            return None
        return Settings(
            tenant_id=row.tenant_id,
            coaching=row.coaching,
            alerts=row.alerts,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
            follow_up_days={
                str(k): int(v)
                for k, v in (row.follow_up_days or {}).items()
                if isinstance(v, int) and not isinstance(v, bool)
            },
            order_when_met=row.order_when_met,
            met_order_type=row.met_order_type,
            met_order_codes=tuple(row.met_order_codes or ()),
            long_term=row.long_term,
            long_term_every_days=row.long_term_every_days,
            long_term_orders=row.long_term_orders,
            report_every_days=row.report_every_days,
        )

    async def save_settings(self, settings: Settings) -> None:
        values = {
            "coaching": settings.coaching,
            "alerts": settings.alerts,
            "updated_at": settings.updated_at,
            "updated_by": settings.updated_by,
            "follow_up_days": dict(settings.follow_up_days),
            "order_when_met": settings.order_when_met,
            "met_order_type": settings.met_order_type,
            "met_order_codes": list(settings.met_order_codes),
            "long_term": settings.long_term,
            "long_term_every_days": settings.long_term_every_days,
            "long_term_orders": settings.long_term_orders,
            "report_every_days": settings.report_every_days,
        }
        statement = insert(SettingsRow).values(tenant_id=settings.tenant_id, **values)
        await self._session.execute(
            statement.on_conflict_do_update(index_elements=[SettingsRow.tenant_id], set_=values)
        )

    async def repoint_contact(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        await self._session.execute(
            update(DeviceRow)
            .where(DeviceRow.tenant_id == tenant_id, DeviceRow.contact_id == from_id)
            .values(contact_id=to_id)
        )
