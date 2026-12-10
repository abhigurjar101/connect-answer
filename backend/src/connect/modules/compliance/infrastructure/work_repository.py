"""Notes, follow-ups, reports, therapy detail and long-term checks in the tenant's database
(t_0078). A long-term check is never changed (the database refuses it); a therapy day
given again replaces the one kept."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.compliance.domain.work import (
    FollowUp,
    LongTermCheck,
    Note,
    ProposedDay,
    Report,
    Therapy,
    read_status_of,
)
from connect.modules.compliance.infrastructure.models import (
    DeviceRow,
    FollowUpRow,
    LongTermCheckRow,
    NoteRow,
    ReportRow,
    TherapyRow,
)

_STATUSES = ("monitoring", "at_risk", "met", "not_met", "error", "ended")


def _decimal(value: float | None) -> Decimal | None:
    return Decimal(str(value)) if value is not None else None


def _float(value: Decimal | None) -> float | None:
    return float(value) if value is not None else None


def _note(row: NoteRow) -> Note:
    return Note(
        id=row.id,
        tenant_id=row.tenant_id,
        device_id=row.device_id,
        body=row.body,
        created_at=row.created_at,
        created_by=row.created_by,
        closed_at=row.closed_at,
        closed_by=row.closed_by,
    )


def _follow_up(row: FollowUpRow) -> FollowUp:
    return FollowUp(
        id=row.id,
        tenant_id=row.tenant_id,
        device_id=row.device_id,
        due_on=row.due_on,
        created_at=row.created_at,
        origin="schedule" if row.origin == "schedule" else "person",
        bucket=row.bucket,
        note=row.note,
        assignee_id=row.assignee_id,
        created_by=row.created_by,
        done_at=row.done_at,
        done_by=row.done_by,
        done_note=row.done_note,
        raised_at=row.raised_at,
    )


def _proposed(value: Any) -> tuple[ProposedDay, ...]:
    found: list[ProposedDay] = []
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, dict):
            continue
        try:
            found.append(
                ProposedDay(
                    day=date.fromisoformat(str(item["day"])),
                    minutes=int(item["minutes"]),
                    page=int(item.get("page", 0)),
                    quote=str(item.get("quote", "")),
                )
            )
        except KeyError, ValueError, TypeError:
            continue
    return tuple(found)


def _report(row: ReportRow) -> Report:
    origin = row.origin if row.origin in ("maker", "upload") else "document"
    return Report(
        id=row.id,
        tenant_id=row.tenant_id,
        device_id=row.device_id,
        document_id=row.document_id,
        origin="maker" if origin == "maker" else "upload" if origin == "upload" else "document",
        created_at=row.created_at,
        created_by=row.created_by,
        start=row.period_start,
        end=row.period_end,
        read_status=read_status_of(row.read_status),
        attempts=row.attempts,
        next_try_at=row.next_try_at,
        problem=row.problem,
        proposed=_proposed(row.proposed),
        decided_at=row.decided_at,
        decided_by=row.decided_by,
        decision_note=row.decision_note,
    )


def _report_values(report: Report) -> dict[str, Any]:
    return {
        "read_status": report.read_status,
        "attempts": report.attempts,
        "next_try_at": report.next_try_at,
        "problem": report.problem,
        "proposed": [
            {"day": p.day.isoformat(), "minutes": p.minutes, "page": p.page, "quote": p.quote}
            for p in report.proposed
        ],
        "decided_at": report.decided_at,
        "decided_by": report.decided_by,
        "decision_note": report.decision_note,
    }


class SqlWorkRows:
    _session: AsyncSession

    async def add_note(self, note: Note) -> None:
        self._session.add(
            NoteRow(
                id=note.id,
                tenant_id=note.tenant_id,
                device_id=note.device_id,
                body=note.body,
                created_at=note.created_at,
                created_by=note.created_by,
                closed_at=note.closed_at,
                closed_by=note.closed_by,
            )
        )
        await self._session.flush()

    async def get_note(self, tenant_id: UUID, note_id: UUID) -> Note | None:
        row = await self._session.scalar(
            select(NoteRow)
            .where(NoteRow.id == note_id, NoteRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _note(row) if row is not None else None

    async def save_note(self, note: Note) -> None:
        await self._session.execute(
            update(NoteRow)
            .where(NoteRow.id == note.id, NoteRow.tenant_id == note.tenant_id)
            .values(closed_at=note.closed_at, closed_by=note.closed_by)
        )

    async def notes(self, tenant_id: UUID, device_id: UUID) -> builtins.list[Note]:
        rows = await self._session.scalars(
            select(NoteRow)
            .where(NoteRow.tenant_id == tenant_id, NoteRow.device_id == device_id)
            .order_by(NoteRow.created_at.desc(), NoteRow.id)
        )
        return [_note(r) for r in rows]

    async def add_follow_up(self, follow_up: FollowUp) -> None:
        self._session.add(
            FollowUpRow(
                id=follow_up.id,
                tenant_id=follow_up.tenant_id,
                device_id=follow_up.device_id,
                due_on=follow_up.due_on,
                origin=follow_up.origin,
                bucket=follow_up.bucket,
                note=follow_up.note,
                assignee_id=follow_up.assignee_id,
                created_at=follow_up.created_at,
                created_by=follow_up.created_by,
                done_at=follow_up.done_at,
                done_by=follow_up.done_by,
                done_note=follow_up.done_note,
                raised_at=follow_up.raised_at,
            )
        )
        await self._session.flush()

    async def get_follow_up(self, tenant_id: UUID, follow_up_id: UUID) -> FollowUp | None:
        row = await self._session.scalar(
            select(FollowUpRow)
            .where(FollowUpRow.id == follow_up_id, FollowUpRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _follow_up(row) if row is not None else None

    async def save_follow_up(self, follow_up: FollowUp) -> None:
        await self._session.execute(
            update(FollowUpRow)
            .where(FollowUpRow.id == follow_up.id, FollowUpRow.tenant_id == follow_up.tenant_id)
            .values(
                due_on=follow_up.due_on,
                note=follow_up.note,
                assignee_id=follow_up.assignee_id,
                done_at=follow_up.done_at,
                done_by=follow_up.done_by,
                done_note=follow_up.done_note,
                raised_at=follow_up.raised_at,
            )
        )

    async def follow_ups(
        self,
        tenant_id: UUID,
        *,
        device_id: UUID | None,
        open_only: bool,
        due_by: date | None,
        assignee_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[FollowUp], int]:
        where: list[Any] = [FollowUpRow.tenant_id == tenant_id]
        if device_id is not None:
            where.append(FollowUpRow.device_id == device_id)
        if open_only:
            where.append(FollowUpRow.done_at.is_(None))
        if due_by is not None:
            where.append(FollowUpRow.due_on <= due_by)
        if assignee_id is not None:
            where.append(FollowUpRow.assignee_id == assignee_id)
        total = await self._session.scalar(
            select(func.count()).select_from(FollowUpRow).where(*where)
        )
        rows = await self._session.scalars(
            select(FollowUpRow)
            .where(*where)
            .order_by(FollowUpRow.due_on, FollowUpRow.created_at, FollowUpRow.id)
            .limit(limit)
            .offset(offset)
        )
        return [_follow_up(r) for r in rows], int(total or 0)

    async def due_follow_ups(self, tenant_id: UUID, day: date) -> builtins.list[FollowUp]:
        rows = await self._session.scalars(
            select(FollowUpRow)
            .where(
                FollowUpRow.tenant_id == tenant_id,
                FollowUpRow.done_at.is_(None),
                FollowUpRow.raised_at.is_(None),
                FollowUpRow.due_on <= day,
            )
            .order_by(FollowUpRow.due_on, FollowUpRow.id)
            .limit(500)
        )
        return [_follow_up(r) for r in rows]

    async def add_report(self, report: Report) -> None:
        self._session.add(
            ReportRow(
                id=report.id,
                tenant_id=report.tenant_id,
                device_id=report.device_id,
                document_id=report.document_id,
                origin=report.origin,
                period_start=report.start,
                period_end=report.end,
                created_at=report.created_at,
                created_by=report.created_by,
                **_report_values(report),
            )
        )
        await self._session.flush()

    async def get_report(self, tenant_id: UUID, report_id: UUID) -> Report | None:
        row = await self._session.scalar(
            select(ReportRow)
            .where(ReportRow.id == report_id, ReportRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _report(row) if row is not None else None

    async def save_report(self, report: Report) -> None:
        await self._session.execute(
            update(ReportRow)
            .where(ReportRow.id == report.id, ReportRow.tenant_id == report.tenant_id)
            .values(**_report_values(report))
        )

    async def reports(self, tenant_id: UUID, device_id: UUID) -> builtins.list[Report]:
        rows = await self._session.scalars(
            select(ReportRow)
            .where(ReportRow.tenant_id == tenant_id, ReportRow.device_id == device_id)
            .order_by(ReportRow.created_at.desc(), ReportRow.id)
        )
        return [_report(r) for r in rows]

    async def reports_to_read(self, tenant_id: UUID, now: datetime) -> builtins.list[Report]:
        rows = await self._session.scalars(
            select(ReportRow)
            .where(
                ReportRow.tenant_id == tenant_id,
                ReportRow.read_status == "queued",
                ReportRow.next_try_at <= now,
            )
            .order_by(ReportRow.next_try_at, ReportRow.id)
            .limit(50)
        )
        return [_report(r) for r in rows]

    async def put_therapy(self, rows: Sequence[Therapy]) -> int:
        if not rows:
            return 0
        tenant = await self._session.scalar(
            select(DeviceRow.tenant_id).where(DeviceRow.id == rows[0].device_id)
        )
        statement = insert(TherapyRow).values(
            [
                {
                    "device_id": t.device_id,
                    "day": t.day,
                    "tenant_id": tenant,
                    "minutes": t.minutes,
                    "ahi": _decimal(t.ahi),
                    "leak_median": _decimal(t.leak_median),
                    "leak_95": _decimal(t.leak_95),
                    "pressure_median": _decimal(t.pressure_median),
                    "pressure_95": _decimal(t.pressure_95),
                    "pressure_max": _decimal(t.pressure_max),
                    "hourly": list(t.hourly),
                    "settings": dict(t.settings),
                    "received_at": t.received_at,
                    "central_ai": _decimal(t.central_ai),
                    "obstructive_ai": _decimal(t.obstructive_ai),
                    "unknown_ai": _decimal(t.unknown_ai),
                    "rera_index": _decimal(t.rera_index),
                }
                for t in rows
            ]
        )
        excluded = statement.excluded
        statement = statement.on_conflict_do_update(
            index_elements=[TherapyRow.device_id, TherapyRow.day],
            set_={
                key: getattr(excluded, key)
                for key in (
                    "minutes",
                    "ahi",
                    "leak_median",
                    "leak_95",
                    "pressure_median",
                    "pressure_95",
                    "pressure_max",
                    "hourly",
                    "settings",
                    "received_at",
                    "central_ai",
                    "obstructive_ai",
                    "unknown_ai",
                    "rera_index",
                )
            },
        )
        result = await self._session.execute(statement)
        return int(getattr(result, "rowcount", 0) or 0)

    async def therapy(
        self, tenant_id: UUID, device_id: UUID, start: date | None, end: date | None
    ) -> builtins.list[Therapy]:
        where: list[Any] = [TherapyRow.tenant_id == tenant_id, TherapyRow.device_id == device_id]
        if start is not None:
            where.append(TherapyRow.day >= start)
        if end is not None:
            where.append(TherapyRow.day <= end)
        rows = await self._session.scalars(
            select(TherapyRow).where(*where).order_by(TherapyRow.day).limit(400)
        )
        return [
            Therapy(
                device_id=r.device_id,
                day=r.day,
                minutes=r.minutes,
                received_at=r.received_at,
                ahi=_float(r.ahi),
                leak_median=_float(r.leak_median),
                leak_95=_float(r.leak_95),
                pressure_median=_float(r.pressure_median),
                pressure_95=_float(r.pressure_95),
                pressure_max=_float(r.pressure_max),
                hourly=tuple(r.hourly or ()),
                settings={str(k): str(v) for k, v in (r.settings or {}).items()},
                central_ai=_float(r.central_ai),
                obstructive_ai=_float(r.obstructive_ai),
                unknown_ai=_float(r.unknown_ai),
                rera_index=_float(r.rera_index),
            )
            for r in rows
        ]

    async def add_check(self, check: LongTermCheck) -> None:
        self._session.add(
            LongTermCheckRow(
                id=check.id,
                tenant_id=check.tenant_id,
                device_id=check.device_id,
                period_start=check.period_start,
                period_end=check.period_end,
                checked_at=check.checked_at,
                result=check.result,
                days_known=check.days_known,
                days_counting=check.days_counting,
                days_required=check.days_required,
                min_minutes=check.min_minutes,
                rule_set_id=check.rule_set_id,
                rule_version=check.rule_version,
                order_id=check.order_id,
            )
        )
        await self._session.flush()

    async def checks(self, tenant_id: UUID, device_id: UUID) -> builtins.list[LongTermCheck]:
        rows = await self._session.scalars(
            select(LongTermCheckRow)
            .where(LongTermCheckRow.tenant_id == tenant_id, LongTermCheckRow.device_id == device_id)
            .order_by(LongTermCheckRow.checked_at.desc(), LongTermCheckRow.id)
        )
        return [
            LongTermCheck(
                id=r.id,
                tenant_id=r.tenant_id,
                device_id=r.device_id,
                period_start=r.period_start,
                period_end=r.period_end,
                checked_at=r.checked_at,
                result="met" if r.result == "met" else "low" if r.result == "low" else "no_data",
                days_known=r.days_known,
                days_counting=r.days_counting,
                days_required=r.days_required,
                min_minutes=r.min_minutes,
                rule_set_id=r.rule_set_id,
                rule_version=r.rule_version,
                order_id=r.order_id,
            )
            for r in rows
        ]

    async def counts(self, tenant_id: UUID, branch_id: UUID | None) -> dict[str, int]:
        where: list[Any] = [DeviceRow.tenant_id == tenant_id]
        if branch_id is not None:
            where.append(DeviceRow.branch_id == branch_id)
        found: dict[str, int] = dict.fromkeys(_STATUSES, 0)
        found["removed"] = 0
        rows = await self._session.execute(
            select(
                DeviceRow.status,
                func.count(),
                func.count().filter(DeviceRow.removed_reason != ""),
            )
            .where(*where)
            .group_by(DeviceRow.status)
        )
        for status, count, removed in rows:
            taken_out = 0 if status == "ended" else int(removed)
            found["removed"] += taken_out
            found[str(status)] = found.get(str(status), 0) + int(count) - taken_out
        waiting = (
            select(func.count())
            .select_from(ReportRow)
            .where(
                ReportRow.tenant_id == tenant_id, ReportRow.read_status.in_(["proposed", "failed"])
            )
        )
        if branch_id is not None:
            waiting = waiting.join(DeviceRow, DeviceRow.id == ReportRow.device_id).where(
                DeviceRow.branch_id == branch_id
            )
        found["reports_to_review"] = int(await self._session.scalar(waiting) or 0)
        return found
