"""Intake's lists, read and counted by the tenant's database: Intake's `CaseIndex` port.

The board, the work list, Live, My work, Needs you, the report's open orders and the
Numbers tiles read an order's plain columns here, never its sealed values: Intake's own
tables (`intake_cases`, `intake_faxes`, `intake_order_facts`) joined with the shared
modules' tables that keep the rest of the story, the order (`orders`) and the "Needs you"
items (`workqueue`). A module reads no other module's tables, so these joins sit with the
host, as `intake_figures.py` does.

Every count is exact: nothing is capped. What a list shows is paged by the caller, which
opens only the orders on its page.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from datetime import datetime
from typing import Any, cast, get_args
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.contacts.domain.people import Search
from connect.modules.intake.application.lists import CaseRow, FaxDay, NumberCounts
from connect.modules.intake.domain.case import FieldTally, NeedsYou
from connect.modules.intake.domain.confidence import LEVELS, Confidence
from connect.modules.intake.domain.orders import OrderItem
from connect.modules.intake.domain.workflow import AFTER_THE_FACT, CaseState, NeedsReason, Stage
from connect.modules.intake.infrastructure.repository import (
    INTAKE,
    needs_you,
    search_prints,
)
from connect.modules.workqueue.infrastructure.repository import SqlWorkStore
from connect.platform.persistence.field_keys import field_cipher

_FINISHED = ("done", "closed")
_WORKED = tuple(state for state in get_args(CaseState) if state not in _FINISHED)
"""Named, not negated, so the state index is used (volume test, 1 December 2026)."""
_LEVEL_OF: dict[str, Confidence] = {str(level): level for level in LEVELS}

_CASE_COLUMNS = (
    "id, tenant_id, fax_id, number, kind, stage, state, reason, waiting_for, shadow, marks, "
    "board, assigned_to, filed_on, patient_id, order_id, payer_id, reference, form_reference, "
    "created_at, updated_at, step_since, confidence, name_prints"
)


def _in(name: str, values: Sequence[str]) -> tuple[str, dict[str, Any]]:
    """`name IN (...)` with a parameter for each value."""
    keys = {f"{name}_{n}": value for n, value in enumerate(values)}
    return ", ".join(f":{key}" for key in keys), keys


class SqlCaseIndex:
    """Intake's `CaseIndex` on a tenant's session."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _rows(self, sql: str, params: dict[str, Any]) -> list[Any]:
        return list((await self._session.execute(text(sql), params)).all())

    async def rows(
        self,
        tenant_id: UUID,
        *,
        finished_limit: int,
        search: Search | None = None,
        assigned_to: UUID | None = None,
    ) -> list[CaseRow]:
        worked, params = _in("worked", _WORKED)
        params |= {"tenant": tenant_id, "finished_limit": max(0, finished_limit)}
        mine = ""
        if assigned_to is not None:
            mine = " AND assigned_to = :me"
            params["me"] = assigned_to
        picked = (
            f"(SELECT {_CASE_COLUMNS} FROM intake_cases "
            f"WHERE tenant_id = :tenant AND state IN ({worked}){mine})"
        )
        if finished_limit > 0 and assigned_to is None:
            done, more = _in("finished", _FINISHED)
            params |= more
            picked += (
                f" UNION ALL (SELECT {_CASE_COLUMNS} FROM intake_cases "
                f"WHERE tenant_id = :tenant AND state IN ({done}) "
                "ORDER BY created_at DESC LIMIT :finished_limit)"
            )
        hit = "NULL"
        if search is not None and (search.names or search.dob):
            cipher = await field_cipher(self._session)
            parts: list[str] = []
            for n, prints in enumerate(search_prints(cipher, search.names, search.dob)):
                parts.append(f"c.name_prints && CAST(:print_{n} AS text[])")
                params[f"print_{n}"] = prints
            hit = f"CASE WHEN c.name_prints IS NULL THEN NULL ELSE ({' AND '.join(parts)}) END"
        found = await self._rows(
            f"WITH c AS ({picked}) "
            "SELECT c.id, c.tenant_id, c.fax_id, c.number, c.kind, c.stage, c.state, c.reason, "
            "c.waiting_for, c.shadow, c.marks, c.board, c.assigned_to, c.filed_on, "
            "c.patient_id, c.order_id, c.payer_id, c.reference, c.form_reference, "
            "c.created_at, c.updated_at, c.step_since, c.confidence, "
            "f.received_at, f.tag, o.id IS NOT NULL, COALESCE(x.payer_id, ''), "
            "COALESCE(o.number, ''), COALESCE(o.order_type, ''), "
            "COALESCE(o.prescriber_npi, ''), COALESCE(o.prescriber_name, ''), "
            f"{hit} "
            "FROM c "
            "LEFT JOIN intake_faxes f ON f.tenant_id = c.tenant_id AND f.id = c.fax_id "
            "LEFT JOIN orders_orders o ON o.tenant_id = c.tenant_id AND o.id = c.order_id "
            "LEFT JOIN intake_order_facts x ON x.tenant_id = c.tenant_id "
            "AND x.order_id = c.order_id "
            "ORDER BY c.created_at DESC, c.id DESC",
            params,
        )
        return [_row(found_row) for found_row in found]

    async def open_items(
        self,
        tenant_id: UUID,
        *,
        offset: int,
        limit: int,
        assigned_to: UUID | None = None,
        case_ids: Sequence[UUID] | None = None,
        reasons: Collection[str] | None = None,
    ) -> tuple[list[NeedsYou], int]:
        store = SqlWorkStore(self._session)
        if assigned_to is None and case_ids is None and reasons is None:
            page, every = await store.items(
                tenant_id,
                open_only=True,
                module=INTAKE,
                record_type=None,
                record_id=None,
                kind="",
                severity="",
                newest_first=False,
                limit=limit,
                offset=offset,
            )
            return [needs_you(item) for item in page], every
        where = "tenant_id = :tenant AND raised_by_module = :module AND state = 'open'"
        params: dict[str, Any] = {"tenant": tenant_id, "module": INTAKE}
        if assigned_to is not None:
            where += " AND assigned_to = :me"
            params["me"] = assigned_to
        if case_ids is not None:
            if not case_ids:
                return [], 0
            where += " AND record_id = ANY(:cases)"
            params["cases"] = list(dict.fromkeys(case_ids))
        if reasons is not None:
            # GF14: the reasons of the categories asked for.
            if not reasons:
                return [], 0
            where += " AND kind = ANY(:kinds)"
            params["kinds"] = sorted(set(reasons))
        total = (await self._rows(f"SELECT count(*) FROM workqueue_items WHERE {where}", params))[
            0
        ][0]
        ids = await self._rows(
            f"SELECT id FROM workqueue_items WHERE {where} "
            "ORDER BY opened_at, id LIMIT :limit OFFSET :offset",
            {**params, "limit": limit, "offset": offset},
        )
        items: list[NeedsYou] = []
        for (item_id,) in ids:
            found = await store.get_item(tenant_id, item_id)
            if found is not None:
                items.append(needs_you(found))
        return items, int(total or 0)

    async def open_by_sub(self, tenant_id: UUID) -> dict[str, int]:
        found = await self._rows(
            "SELECT raised_by, count(*) FROM workqueue_items WHERE tenant_id = :tenant "
            "AND raised_by_module = :module AND state = 'open' GROUP BY raised_by",
            {"tenant": tenant_id, "module": INTAKE},
        )
        return {str(row[0]): int(row[1]) for row in found}

    async def open_by_reason(self, tenant_id: UUID) -> dict[str, int]:
        found = await self._rows(
            "SELECT kind, count(*) FROM workqueue_items WHERE tenant_id = :tenant "
            "AND raised_by_module = :module AND state = 'open' GROUP BY kind",
            {"tenant": tenant_id, "module": INTAKE},
        )
        return {str(row[0]): int(row[1]) for row in found}

    async def untouched(self, tenant_id: UUID, *, finished_limit: int) -> tuple[int, int]:
        done, params = _in("finished", _FINISHED)
        mine = "state = 'done' AND NOT shadow"
        found = await self._rows(
            f"WITH f AS (SELECT id, state, shadow FROM intake_cases WHERE tenant_id = :tenant "
            f"AND state IN ({done}) ORDER BY created_at DESC LIMIT :finished_limit) "
            f"SELECT count(*) FILTER (WHERE {mine}), "
            f"count(*) FILTER (WHERE {mine} AND NOT EXISTS (SELECT 1 FROM workqueue_items w "
            "WHERE w.tenant_id = :tenant AND w.record_type = 'intake_case' "
            "AND w.record_id = f.id AND w.raised_by_module = :module)) FROM f",
            {
                **params,
                "tenant": tenant_id,
                "finished_limit": max(0, finished_limit),
                "module": INTAKE,
            },
        )
        return int(found[0][0] or 0), int(found[0][1] or 0)

    async def faxes_between(self, tenant_id: UUID, start: datetime, end: datetime) -> FaxDay:
        found = await self._rows(
            "SELECT count(*), count(*) FILTER (WHERE state = 'sorted') FROM intake_faxes "
            "WHERE tenant_id = :tenant AND received_at >= :start AND received_at < :end",
            {"tenant": tenant_id, "start": start, "end": end},
        )
        return FaxDay(int(found[0][0] or 0), int(found[0][1] or 0))

    async def unsorted_faxes(self, tenant_id: UUID) -> int:
        found = await self._rows(
            "SELECT count(*) FROM intake_faxes WHERE tenant_id = :tenant AND state = 'received'",
            {"tenant": tenant_id},
        )
        return int(found[0][0] or 0)

    async def numbers(self, tenant_id: UUID, *, since: datetime) -> NumberCounts:
        params: dict[str, Any] = {"tenant": tenant_id, "since": since, "module": INTAKE}
        faxes = (
            await self._rows(
                "SELECT count(*), count(*) FILTER (WHERE source = 'email'), "
                "count(*) FILTER (WHERE source = 'upload') FROM intake_faxes "
                "WHERE tenant_id = :tenant AND received_at >= :since",
                params,
            )
        )[0]
        tally = ", ".join(
            f"COALESCE(sum((field_counts -> '{part}' ->> {at})::int), 0)"
            for part in ("fields", "changed")
            for at in range(3)
        )
        cases = (
            await self._rows(
                "SELECT count(*), "
                "count(*) FILTER (WHERE marks @> '[\"patient:new\"]'::jsonb), "
                "count(*) FILTER (WHERE marks @> '[\"patient:existing\"]'::jsonb), "
                "count(*) FILTER (WHERE state = 'done' AND NOT shadow), "
                f"{tally}, COALESCE(sum((field_counts ->> 'person')::int), 0) "
                "FROM intake_cases WHERE tenant_id = :tenant AND created_at >= :since",
                params,
            )
        )[0]
        unknown = await self._rows(
            "SELECT id FROM intake_cases WHERE tenant_id = :tenant AND created_at >= :since "
            "AND field_counts IS NULL",
            params,
        )
        days = await self._rows(
            "SELECT ((created_at AT TIME ZONE 'UTC')::date)::text, count(*) FROM intake_cases "
            "WHERE tenant_id = :tenant AND created_at >= :since GROUP BY 1 ORDER BY 1",
            params,
        )
        # The organization is named in the join, so the items' record index is used.
        items = (
            await self._rows(
                "SELECT count(DISTINCT w.record_id) FILTER (WHERE w.kind <> ALL(:after)), "
                "count(*) FILTER (WHERE w.kind = 'confirm_field'), "
                "count(*) FILTER (WHERE w.state = 'open') "
                "FROM workqueue_items w JOIN intake_cases c ON c.tenant_id = w.tenant_id "
                "AND c.id = w.record_id "
                "WHERE w.tenant_id = :tenant AND w.raised_by_module = :module "
                "AND c.created_at >= :since",
                {**params, "after": sorted(AFTER_THE_FACT)},
            )
        )[0]
        # GF14: the period's items by reason, for the counts by category and cause.
        reasons = await self._rows(
            "SELECT w.kind, count(*) FROM workqueue_items w JOIN intake_cases c "
            "ON c.tenant_id = w.tenant_id AND c.id = w.record_id "
            "WHERE w.tenant_id = :tenant AND w.raised_by_module = :module "
            "AND c.created_at >= :since AND w.kind <> ALL(:after) GROUP BY w.kind ORDER BY 1",
            {**params, "after": sorted(AFTER_THE_FACT)},
        )
        counts = [int(value or 0) for value in cases]
        return NumberCounts(
            faxes=int(faxes[0] or 0),
            faxes_by_email=int(faxes[1] or 0),
            faxes_uploaded=int(faxes[2] or 0),
            cases=counts[0],
            new_patients=counts[1],
            existing_patients=counts[2],
            finished=counts[3],
            needed_a_person=int(items[0] or 0),
            fields_corrected=int(items[1] or 0),
            waiting_now=int(items[2] or 0),
            by_day=tuple((str(row[0]), int(row[1])) for row in days),
            tally=FieldTally(
                (counts[4], counts[5], counts[6]), (counts[7], counts[8], counts[9]), counts[10]
            ),
            unknown=tuple(row[0] for row in unknown),
            items_by_reason=tuple((str(row[0]), int(row[1])) for row in reasons),
        )

    async def order_lines(
        self, tenant_id: UUID, order_ids: Sequence[UUID]
    ) -> dict[UUID, tuple[OrderItem, ...]]:
        if not order_ids:
            return {}
        found = await self._rows(
            "SELECT order_id, code, quantity, charge_cents, authorization_required, "
            "price_type, modifiers FROM orders_items "
            "WHERE tenant_id = :tenant AND order_id = ANY(:orders) ORDER BY order_id, position",
            {"tenant": tenant_id, "orders": list(dict.fromkeys(order_ids))},
        )
        lines: dict[UUID, list[OrderItem]] = {}
        for row in found:
            lines.setdefault(row[0], []).append(
                OrderItem(
                    hcpcs=str(row[1]),
                    units=int(row[2]),
                    charge_cents=row[3],
                    authorization_required=row[4],
                    price_type=str(row[5] or ""),
                    modifiers=tuple(str(m) for m in cast(list[Any], row[6] or [])),
                )
            )
        # An order with no items still has a line: an empty one.
        return {order_id: tuple(lines.get(order_id, ())) for order_id in order_ids}


def _row(row: Any) -> CaseRow:
    return CaseRow(
        id=row[0],
        tenant_id=row[1],
        fax_id=row[2],
        number=str(row[3]),
        kind=str(row[4]),
        stage=cast(Stage, row[5]),
        state=cast(CaseState, row[6]),
        reason=cast(NeedsReason | None, row[7]),
        waiting_for=str(row[8] or ""),
        shadow=bool(row[9]),
        marks=frozenset(str(mark) for mark in cast(list[Any], row[10] or [])),
        board=str(row[11] or ""),
        assigned_to=row[12],
        filed_on=row[13],
        patient_id=row[14],
        order_id=row[15],
        payer_id=str(row[16] or ""),
        reference=str(row[17] or ""),
        form_reference=str(row[18] or ""),
        created_at=row[19],
        updated_at=row[20],
        step_since=row[21],
        level=_LEVEL_OF.get(str(row[22])) if row[22] is not None else None,
        received_at=row[23] if row[23] is not None else row[19],
        tag=str(row[24] or ""),
        has_order=bool(row[25]),
        order_payer=str(row[26] or "") if row[25] else "",
        order_number=str(row[27] or ""),
        order_type=str(row[28] or ""),
        order_source=str(row[29] or row[30] or ""),
        order_doctor=str(row[30] or row[29] or ""),
        name_hit=None if row[31] is None else bool(row[31]),
    )


def intake_index(session: AsyncSession) -> SqlCaseIndex:
    """Intake's lists on a tenant's session."""
    return SqlCaseIndex(session)
