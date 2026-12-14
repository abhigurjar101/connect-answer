"""Intake's numbers, added up by the tenant's database: Intake's `Figures` port.

Each query joins Intake's own tables (`intake_faxes`, `intake_cases`) with the tables of
the shared modules that keep the rest of an order's story: the fax's file and its pages
(`documents`), the order and its ordering doctor (`orders`), the Needs you items
(`workqueue`), every stage move (`workflows`), the eligibility checks and prior
authorizations (`coverage`) and the messages (`messaging`). A module reads no other
module's tables, so these joins sit here, with the host, as `reporting.py` does.

Only counts, sums and percentiles leave the database. The payer's denial words are
sealed, so the few denied authorizations of a period are opened through coverage's own
service and sorted by Intake's keyword rules.

Indexes: every query filters on the time an order or fax arrived or moved, within one
organization's own database. The existing tables are small per organization; no index
was added (see `AIDocs/04-Modules/intake/build.md`).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.coverage.wiring import authorization_service
from connect.modules.intake.application.numbers import (
    Count,
    Denial,
    EligibilityWeek,
    FaxCounts,
    OrderCounts,
    PayerAuths,
    SourceCount,
    Spread,
    StageTime,
    UsageCount,
    Window,
)
from connect.platform.common.errors import NotFoundError

CASE = "intake_case"
"""How the shared modules name an Intake case as their record."""

_FINISHED = "c.kind = 'new_order' AND c.state = 'done' AND c.stage = 'done' AND NOT c.shadow"
"""An order Intake finished, not one stopped in Shadow and not an inbox document."""

_MOVES = (
    "SELECT i.record_id AS case_id, h.to_stage AS stage, h.at AS at, h.seq AS seq, "
    "h.instance_id AS instance_id "
    "FROM workflows_instance_history h JOIN workflows_instances i ON i.id = h.instance_id "
    "WHERE i.tenant_id = :tenant AND i.record_type = 'intake_case' "
    "AND h.action IN ('started', 'moved')"
)
"""Every stage an Intake case entered, and when, from the workflows mirror."""


def _filters(window: Window) -> tuple[str, dict[str, Any]]:
    """The person's filters on the case `c`: its payer, the person it is assigned to, and
    its ordering doctor (by NPI, or by name when there is no NPI)."""
    parts: list[str] = []
    params: dict[str, Any] = {}
    if window.payer_id:
        parts.append("c.payer_id = :payer_id")
        params["payer_id"] = window.payer_id
    if window.member is not None:
        parts.append("c.assigned_to = :member")
        params["member"] = window.member
    if window.source:
        parts.append(
            "EXISTS (SELECT 1 FROM orders_orders fo WHERE fo.id = c.order_id "
            "AND COALESCE(NULLIF(fo.prescriber_npi, ''), fo.prescriber_name) = :source)"
        )
        params["source"] = window.source
    return "".join(f" AND {part}" for part in parts), params


def _float(value: Any) -> float | None:
    return None if value is None else round(float(value), 2)


class IntakeFigures:
    """Intake's `Figures` on a tenant's session."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _rows(self, sql: str, params: dict[str, Any]) -> list[Any]:
        result = await self._session.execute(text(sql), params)
        return list(result.all())

    def _base(self, tenant_id: UUID, window: Window) -> tuple[str, dict[str, Any]]:
        where, params = _filters(window)
        return where, {"tenant": tenant_id, "start": window.start, "end": window.end, **params}

    async def faxes(self, tenant_id: UUID, window: Window) -> FaxCounts:
        # A fax split into parts counts once: the parts point at it with `split_from`.
        rows = await self._rows(
            "SELECT count(*), "
            "count(*) FILTER (WHERE f.source = 'email'), "
            "count(*) FILTER (WHERE f.source = 'upload'), "
            "count(*) FILTER (WHERE f.state IN ('sorted', 'merged')), "
            "count(*) FILTER (WHERE f.state = 'failed'), "
            "count(*) FILTER (WHERE f.state = 'rejected'), "
            "count(*) FILTER (WHERE f.state = 'copy'), "
            "COALESCE(sum(d.page_count), 0) "
            "FROM intake_faxes f LEFT JOIN documents_files d ON d.id = f.document_id "
            "WHERE f.tenant_id = :tenant AND f.split_from IS NULL "
            "AND f.received_at >= :start AND f.received_at < :end",
            {"tenant": tenant_id, "start": window.start, "end": window.end},
        )
        row = rows[0]
        return FaxCounts(*(int(value or 0) for value in row))

    async def fax_kinds(self, tenant_id: UUID, window: Window) -> list[Count]:
        where, params = self._base(tenant_id, window)
        rows = await self._rows(
            "SELECT c.kind, count(*) FROM intake_cases c WHERE c.tenant_id = :tenant "
            f"AND c.created_at >= :start AND c.created_at < :end{where} "
            "GROUP BY c.kind ORDER BY count(*) DESC, c.kind",
            params,
        )
        return [Count(str(row[0]), int(row[1])) for row in rows]

    async def document_kinds(self, tenant_id: UUID, window: Window) -> list[Count]:
        where, params = self._base(tenant_id, window)
        rows = await self._rows(
            "SELECT d.value ->> 0 AS kind, count(*) FROM intake_cases c "
            "CROSS JOIN LATERAL jsonb_array_elements("
            "CASE WHEN jsonb_typeof(c.documents) = 'array' THEN c.documents ELSE '[]'::jsonb END"
            ") AS d(value) "
            "WHERE c.tenant_id = :tenant "
            f"AND c.created_at >= :start AND c.created_at < :end{where} "
            "GROUP BY 1 ORDER BY count(*) DESC, 1",
            params,
        )
        return [Count(str(row[0] or "other"), int(row[1])) for row in rows]

    async def orders(self, tenant_id: UUID, window: Window) -> OrderCounts:
        where, params = self._base(tenant_id, window)
        opened = "c.kind = 'new_order' AND c.created_at >= :start AND c.created_at < :end"
        finished = (
            f"{_FINISHED} AND COALESCE(c.step_since, c.updated_at) >= :start "
            "AND COALESCE(c.step_since, c.updated_at) < :end"
        )
        rows = await self._rows(
            f"SELECT count(*) FILTER (WHERE {opened}), "
            f"count(*) FILTER (WHERE {opened} AND c.order_id IS NOT NULL), "
            f"count(*) FILTER (WHERE {finished}), "
            # The organization is named too, so the look-up uses the items' record index
            # (tenant, record type, record): without it each finished order scanned the
            # whole index, 45 s at 60,000 orders (volume test, 1 December 2026).
            f"count(*) FILTER (WHERE {finished} AND NOT EXISTS ("
            "SELECT 1 FROM workqueue_items w WHERE w.tenant_id = c.tenant_id "
            "AND w.record_type = 'intake_case' AND w.record_id = c.id)) "
            "FROM intake_cases c WHERE c.tenant_id = :tenant "
            "AND (c.created_at >= :start OR COALESCE(c.step_since, c.updated_at) >= :start)"
            f"{where}",
            params,
        )
        return OrderCounts(*(int(value or 0) for value in rows[0]))

    async def _spread(self, inner: str, params: dict[str, Any]) -> Spread:
        rows = await self._rows(
            "SELECT count(*), percentile_cont(0.5) WITHIN GROUP (ORDER BY t.v), "
            "percentile_cont(0.9) WITHIN GROUP (ORDER BY t.v), avg(t.v) "
            f"FROM ({inner}) t",
            params,
        )
        row = rows[0]
        return Spread(int(row[0] or 0), _float(row[1]), _float(row[2]), _float(row[3]))

    async def turnaround(self, tenant_id: UUID, window: Window) -> Spread:
        where, params = self._base(tenant_id, window)
        return await self._spread(
            "SELECT EXTRACT(EPOCH FROM (c.step_since - f.received_at)) / 3600.0 AS v "
            "FROM intake_cases c JOIN intake_faxes f ON f.id = c.fax_id "
            f"WHERE c.tenant_id = :tenant AND {_FINISHED} "
            f"AND c.step_since >= :start AND c.step_since < :end{where}",
            params,
        )

    async def ready_days(self, tenant_id: UUID, window: Window) -> Spread:
        where, params = self._base(tenant_id, window)
        return await self._spread(
            f"WITH moves AS ({_MOVES}), ready AS ("
            "SELECT case_id, min(at) AS at FROM moves "
            "WHERE stage IN ('schedule', 'handover', 'done') GROUP BY case_id) "
            "SELECT EXTRACT(EPOCH FROM (r.at - f.received_at)) / 86400.0 AS v "
            "FROM ready r JOIN intake_cases c ON c.id = r.case_id "
            "JOIN intake_faxes f ON f.id = c.fax_id "
            "WHERE c.kind = 'new_order' AND NOT c.shadow "
            f"AND r.at >= :start AND r.at < :end{where}",
            params,
        )

    async def stage_times(self, tenant_id: UUID, window: Window) -> list[StageTime]:
        where, params = self._base(tenant_id, window)
        rows = await self._rows(
            f"WITH moves AS ({_MOVES}), stays AS ("
            "SELECT case_id, stage, at AS entered, "
            "lead(at) OVER (PARTITION BY instance_id ORDER BY at, seq) AS left_at "
            "FROM moves) "
            "SELECT s.stage, count(*), "
            "percentile_cont(0.5) WITHIN GROUP "
            "(ORDER BY EXTRACT(EPOCH FROM (s.left_at - s.entered)) / 60.0), "
            "percentile_cont(0.9) WITHIN GROUP "
            "(ORDER BY EXTRACT(EPOCH FROM (s.left_at - s.entered)) / 60.0) "
            "FROM stays s JOIN intake_cases c ON c.id = s.case_id "
            "WHERE s.left_at IS NOT NULL AND s.stage <> 'done' "
            f"AND s.left_at >= :start AND s.left_at < :end{where} "
            "GROUP BY s.stage",
            params,
        )
        return [StageTime(str(r[0]), int(r[1]), _float(r[2]), _float(r[3])) for r in rows]

    async def first_history(self, tenant_id: UUID) -> datetime | None:
        rows = await self._rows(f"SELECT min(m.at) FROM ({_MOVES}) m", {"tenant": tenant_id})
        found = rows[0][0] if rows else None
        return found if isinstance(found, datetime) else None

    async def eligibility(self, tenant_id: UUID, window: Window) -> list[EligibilityWeek]:
        where, params = self._base(tenant_id, window)
        rows = await self._rows(
            "SELECT e.payer_id, "
            "(date_trunc('week', e.requested_at AT TIME ZONE :tz))::date AS week, count(*), "
            "count(*) FILTER (WHERE (e.state = 'complete' AND e.coverage <> 'active') "
            "OR e.state IN ('rejected', 'needs_person')) "
            "FROM coverage_eligibility_checks e "
            "LEFT JOIN intake_cases c ON c.id = e.asked_for_id "
            "WHERE e.tenant_id = :tenant AND e.reason = 'intake' "
            f"AND e.requested_at >= :start AND e.requested_at < :end{where} "
            "GROUP BY 1, 2",
            {**params, "tz": window.time_zone},
        )
        return [EligibilityWeek(str(r[0]), _day(r[1]), int(r[2]), int(r[3])) for r in rows]

    async def authorizations(self, tenant_id: UUID, window: Window) -> list[PayerAuths]:
        where, params = self._base(tenant_id, window)
        decided = "a.status IN ('approved', 'denied')"
        rows = await self._rows(
            "SELECT a.payer_id, max(a.payer_name), count(*), "
            "count(*) FILTER (WHERE a.status = 'approved'), "
            "count(*) FILTER (WHERE a.status = 'denied'), "
            "percentile_cont(0.5) WITHIN GROUP (ORDER BY ("
            f"CASE WHEN {decided} AND a.decided_on ~ '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}$' "
            "THEN (a.decided_on::date - (a.submitted_at AT TIME ZONE :tz)::date)::float8 "
            "END)), "
            f"count(*) FILTER (WHERE a.kind = 'first' AND {decided}), "
            "count(*) FILTER (WHERE a.kind = 'first' AND a.status = 'approved') "
            "FROM coverage_authorizations a JOIN intake_cases c ON c.id = a.case_id "
            "WHERE a.tenant_id = :tenant AND a.submitted_at >= :start "
            f"AND a.submitted_at < :end{where} "
            "GROUP BY a.payer_id",
            {**params, "tz": window.time_zone},
        )
        return [
            PayerAuths(
                payer_id=str(r[0]),
                payer_name=str(r[1] or ""),
                sent=int(r[2]),
                approved=int(r[3]),
                denied=int(r[4]),
                median_days=_float(r[5]),
                first_decided=int(r[6]),
                first_approved=int(r[7]),
            )
            for r in rows
        ]

    async def denials(self, tenant_id: UUID, window: Window, *, limit: int) -> list[Denial]:
        where, params = self._base(tenant_id, window)
        rows = await self._rows(
            "SELECT a.id, a.case_id, a.payer_id, a.payer_name "
            "FROM coverage_authorizations a JOIN intake_cases c ON c.id = a.case_id "
            "WHERE a.tenant_id = :tenant AND a.status = 'denied' "
            f"AND a.submitted_at >= :start AND a.submitted_at < :end{where} "
            "ORDER BY a.submitted_at DESC LIMIT :limit",
            {**params, "limit": limit},
        )
        service = authorization_service(self._session)
        found: list[Denial] = []
        for row in rows:
            try:
                reason = (await service.existing(tenant_id, row[0])).denial_reason
            except NotFoundError:
                reason = ""
            found.append(Denial(row[0], row[1], str(row[2]), str(row[3] or ""), reason))
        return found

    async def sources(self, tenant_id: UUID, window: Window) -> list[SourceCount]:
        where, params = self._base(tenant_id, window)
        rows = await self._rows(
            "SELECT COALESCE(NULLIF(o.prescriber_npi, ''), o.prescriber_name) AS source, "
            "max(o.prescriber_name), count(*), "
            "count(*) FILTER (WHERE c.stage = 'documents' OR EXISTS ("
            "SELECT 1 FROM workflows_instances i "
            "JOIN workflows_instance_history h ON h.tenant_id = i.tenant_id "
            "AND h.instance_id = i.id "
            "WHERE i.tenant_id = c.tenant_id AND i.record_type = 'intake_case' "
            "AND i.record_id = c.id AND h.to_stage = 'documents')) "
            "FROM intake_cases c JOIN orders_orders o ON o.id = c.order_id "
            "WHERE c.tenant_id = :tenant AND c.kind = 'new_order' "
            f"AND c.created_at >= :start AND c.created_at < :end{where} "
            "GROUP BY 1 ORDER BY 4 DESC, 3 DESC LIMIT 200",
            params,
        )
        return [SourceCount(str(r[0] or ""), str(r[1] or ""), int(r[2]), int(r[3])) for r in rows]

    async def payer_names(self, tenant_id: UUID) -> dict[str, str]:
        rows = await self._rows(
            "SELECT payer_id, name FROM coverage_payers WHERE tenant_id = :tenant",
            {"tenant": tenant_id},
        )
        return {str(r[0]): str(r[1]) for r in rows}

    async def usage(
        self, tenant_id: UUID, start: datetime, end: datetime, time_zone: str
    ) -> list[UsageCount]:
        """Each unit by the client's day, from the records themselves. Nothing is stored,
        so counting again gives the same answer and a record is never counted twice."""
        params: dict[str, Any] = {"tenant": tenant_id, "start": start, "end": end, "tz": time_zone}
        found: list[UsageCount] = []
        for unit, sql in _USAGE:
            for row in await self._rows(sql, params):
                found.append(UsageCount(_day(row[0]), unit, int(row[1] or 0)))
        return found


def _day(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _by_day(column: str, source: str, where: str, measure: str = "count(*)") -> str:
    return (
        f"SELECT ({column} AT TIME ZONE :tz)::date AS day, {measure} FROM {source} "
        f"WHERE {where} AND {column} >= :start AND {column} < :end GROUP BY 1"
    )


_FAXES = "intake_faxes f LEFT JOIN documents_files d ON d.id = f.document_id"
_INTAKE_OUT = (
    "m.tenant_id = :tenant AND m.module = 'intake' AND m.direction = 'out' "
    "AND m.sent_at IS NOT NULL"
)
_USAGE: tuple[tuple[str, str], ...] = (
    (
        "faxes_received",
        _by_day("f.received_at", _FAXES, "f.tenant_id = :tenant AND f.split_from IS NULL"),
    ),
    (
        "pages_read",
        _by_day(
            "f.received_at",
            _FAXES,
            "f.tenant_id = :tenant AND f.split_from IS NULL",
            "COALESCE(sum(d.page_count), 0)",
        ),
    ),
    (
        "orders_created",
        _by_day("o.created_at", "orders_orders o", "o.tenant_id = :tenant AND o.source = 'intake'"),
    ),
    (
        "eligibility_checks",
        _by_day(
            "e.requested_at",
            "coverage_eligibility_checks e",
            "e.tenant_id = :tenant AND e.reason = 'intake' AND NOT e.simulated",
        ),
    ),
    (
        "authorization_requests",
        _by_day(
            "a.submitted_at",
            "coverage_authorizations a",
            "a.tenant_id = :tenant AND a.source = 'intake' AND a.submitted_at IS NOT NULL",
        ),
    ),
    (
        "outgoing_faxes",
        _by_day("m.sent_at", "messaging_messages m", f"{_INTAKE_OUT} AND m.channel = 'fax'"),
    ),
    (
        "patient_messages",
        _by_day(
            "m.sent_at",
            "messaging_messages m",
            f"{_INTAKE_OUT} AND m.audience = 'patient' AND m.channel IN ('text', 'email')",
        ),
    ),
)
"""Each billable unit and the query that counts it. AI phone calls have no record yet:
they are zero until the voice employee exists."""


def intake_figures(session: AsyncSession) -> IntakeFigures:
    """Intake's numbers on a tenant's session."""
    return IntakeFigures(session)


async def intake_usage(
    session: AsyncSession, tenant_id: UUID, start: datetime, end: datetime, time_zone: str
) -> list[UsageCount]:
    """What Intake used for an organization, by its day: the read the plans and billing
    module may call later. It sets no price and bills nothing."""
    return await IntakeFigures(session).usage(tenant_id, start, end, time_zone)
