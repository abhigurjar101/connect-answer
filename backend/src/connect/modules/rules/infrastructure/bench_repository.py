"""Golden cases and saved bench runs in the tenant's database (t_0112)."""

from __future__ import annotations

import builtins
from collections.abc import Mapping
from typing import Any, cast
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.rules.domain.bench import (
    SOURCES,
    BenchRow,
    BenchRun,
    Fit,
    Judgement,
    Outcome,
    Source,
    Sources,
    TargetPin,
    Totals,
    UsedSet,
    outcome_of,
)
from connect.modules.rules.domain.bench_cases import GoldenCase, Origin, facts_json, facts_of
from connect.modules.rules.infrastructure.bench_models import BenchCaseRow, BenchRunRow


def _origin(value: str) -> Origin:
    return "order" if value == "order" else "invented"


def _source(value: object) -> Source:
    for source in SOURCES:
        if source == value:
            return source
    return "golden"


def _outcome(value: object) -> Outcome:
    return outcome_of(value) or "not_run"


def _strs(value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {str(k): str(v) for k, v in cast(dict[object, object], value).items()}


def _list(value: object) -> list[Any]:
    return cast(list[Any], value) if isinstance(value, list) else []


def _case(row: BenchCaseRow) -> GoldenCase:
    expected: dict[str, Outcome] = {}
    for key, value in (row.expected or {}).items():
        found = outcome_of(value)
        if found is not None:
            expected[str(key)] = found
    return GoldenCase(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        facts=facts_of(row.facts or {}),
        created_at=row.created_at,
        updated_at=row.updated_at,
        expected=expected,
        kinds=tuple(str(k) for k in row.kinds or []),
        origin=_origin(row.origin),
        source_order_id=row.source_order_id,
        active=row.active,
        note=row.note,
        created_by=row.created_by,
        updated_by=row.updated_by,
    )


def _case_values(case: GoldenCase) -> dict[str, Any]:
    return {
        "tenant_id": case.tenant_id,
        "name": case.name,
        "note": case.note,
        "kinds": list(case.kinds),
        "facts": facts_json(case.facts),
        "expected": dict(case.expected),
        "origin": case.origin,
        "source_order_id": case.source_order_id,
        "active": case.active,
        "created_at": case.created_at,
        "created_by": case.created_by,
        "updated_at": case.updated_at,
        "updated_by": case.updated_by,
    }


# ---- runs as JSON -----------------------------------------------------------------------


def _used_json(found: UsedSet) -> dict[str, Any]:
    return {
        "id": found.id,
        "owner": found.owner,
        "kind": found.kind,
        "version": found.version,
        "state": found.state,
        "scope": dict(found.scope),
    }


def _judgement_json(found: Judgement) -> dict[str, Any]:
    return {
        "outcome": found.outcome,
        "why": found.why,
        "evidence": list(found.evidence),
        "used": [_used_json(u) for u in found.used],
        "own": found.own,
        "digest": found.digest,
    }


def _judgement(data: Mapping[str, Any]) -> Judgement:
    return Judgement(
        outcome=_outcome(data.get("outcome")),
        why=str(data.get("why") or ""),
        evidence=tuple(str(v) for v in _list(data.get("evidence"))),
        used=tuple(
            UsedSet(
                id=str(u.get("id") or ""),
                owner=str(u.get("owner") or ""),
                kind=str(u.get("kind") or ""),
                version=int(u.get("version") or 0),
                state=str(u.get("state") or ""),
                scope=_strs(u.get("scope")),
            )
            for u in _list(data.get("used"))
            if isinstance(u, dict)
        ),
        own=str(data.get("own") or ""),
        digest=str(data.get("digest") or ""),
    )


def row_json(row: BenchRow) -> dict[str, Any]:
    return {
        "case_ref": row.case_ref,
        "source": row.source,
        "label": row.label,
        "target_id": row.target_id,
        "owner": row.owner,
        "kind": row.kind,
        "version": row.version,
        "alone": _judgement_json(row.alone),
        "before": _judgement_json(row.before),
        "after": _judgement_json(row.after),
        "fit": {
            "matched": dict(row.fit.matched),
            "unknown": list(row.fit.unknown),
            "differs": dict(row.fit.differs),
        },
        "expected": row.expected,
        "order_id": row.order_id,
    }


def _row(data: Mapping[str, Any]) -> BenchRow:
    fit = cast(Mapping[str, Any], data.get("fit") or {})
    return BenchRow(
        case_ref=str(data.get("case_ref") or ""),
        source=_source(data.get("source")),
        label=str(data.get("label") or ""),
        target_id=str(data.get("target_id") or ""),
        owner=str(data.get("owner") or ""),
        kind=str(data.get("kind") or ""),
        version=int(data.get("version") or 0),
        alone=_judgement(cast(Mapping[str, Any], data.get("alone") or {})),
        before=_judgement(cast(Mapping[str, Any], data.get("before") or {})),
        after=_judgement(cast(Mapping[str, Any], data.get("after") or {})),
        fit=Fit(
            matched=_strs(fit.get("matched")),
            unknown=tuple(str(v) for v in _list(fit.get("unknown"))),
            differs=_strs(fit.get("differs")),
        ),
        expected=outcome_of(data.get("expected")),
        order_id=str(data.get("order_id") or ""),
    )


def _pin_json(found: TargetPin) -> dict[str, Any]:
    return {
        "id": found.id,
        "owner": found.owner,
        "kind": found.kind,
        "label": found.label,
        "version": found.version,
        "state": found.state,
        "name": found.name,
        "scope": dict(found.scope),
        "digest": found.digest,
        "judged_by": found.judged_by,
    }


def _pin(data: Mapping[str, Any]) -> TargetPin:
    return TargetPin(
        id=str(data.get("id") or ""),
        owner=str(data.get("owner") or ""),
        kind=str(data.get("kind") or ""),
        label=str(data.get("label") or ""),
        version=int(data.get("version") or 0),
        state=str(data.get("state") or ""),
        name=str(data.get("name") or ""),
        scope=_strs(data.get("scope")),
        digest=str(data.get("digest") or ""),
        judged_by=str(data.get("judged_by") or ""),
    )


def _sources_json(found: Sources) -> dict[str, Any]:
    return {
        "golden": found.golden,
        "orders": found.orders,
        "statuses": list(found.statuses),
        "order_ids": list(found.order_ids),
        "case_ids": list(found.case_ids),
    }


def _sources(data: Mapping[str, Any]) -> Sources:
    return Sources(
        golden=data.get("golden") is True,
        orders=int(data.get("orders") or 0),
        statuses=tuple(str(v) for v in _list(data.get("statuses"))),
        order_ids=tuple(str(v) for v in _list(data.get("order_ids"))),
        case_ids=tuple(str(v) for v in _list(data.get("case_ids"))),
    )


def _totals_json(found: Totals) -> dict[str, Any]:
    return {
        "cases": found.cases,
        "rows": found.rows,
        "changed": found.changed,
        "after": dict(found.after),
        "expected_met": found.expected_met,
        "expected_missed": found.expected_missed,
    }


def _totals(data: Mapping[str, Any]) -> Totals:
    after = cast(Mapping[str, Any], data.get("after") or {})
    return Totals(
        cases=int(data.get("cases") or 0),
        rows=int(data.get("rows") or 0),
        changed=int(data.get("changed") or 0),
        after={str(k): int(v) for k, v in after.items()},
        expected_met=int(data.get("expected_met") or 0),
        expected_missed=int(data.get("expected_missed") or 0),
    )


def _run(row: BenchRunRow, *, with_rows: bool) -> BenchRun:
    return BenchRun(
        id=row.id,
        tenant_id=row.tenant_id,
        at=row.at,
        targets=tuple(_pin(p) for p in row.targets or []),
        sources=_sources(row.sources or {}),
        rows=tuple(_row(r) for r in row.rows or []) if with_rows else (),
        totals=_totals(row.totals or {}),
        notes=tuple(str(n) for n in row.notes or []),
        by_user=row.by_user,
        note=row.note,
        saved=True,
    )


class SqlBenchStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def cases(self, tenant_id: UUID, *, active_only: bool) -> builtins.list[GoldenCase]:
        query = select(BenchCaseRow).where(BenchCaseRow.tenant_id == tenant_id)
        if active_only:
            query = query.where(BenchCaseRow.active.is_(True))
        rows = await self._session.scalars(query.order_by(BenchCaseRow.name, BenchCaseRow.id))
        return [_case(row) for row in rows]

    async def case(self, tenant_id: UUID, case_id: UUID) -> GoldenCase | None:
        row = await self._session.scalar(
            select(BenchCaseRow).where(
                BenchCaseRow.tenant_id == tenant_id, BenchCaseRow.id == case_id
            )
        )
        return _case(row) if row is not None else None

    async def add_case(self, case: GoldenCase) -> None:
        self._session.add(BenchCaseRow(id=case.id, **_case_values(case)))
        await self._session.flush()

    async def save_case(self, case: GoldenCase) -> None:
        row = await self._session.scalar(
            select(BenchCaseRow).where(
                BenchCaseRow.tenant_id == case.tenant_id, BenchCaseRow.id == case.id
            )
        )
        if row is None:
            return
        for key, value in _case_values(case).items():
            setattr(row, key, value)
        await self._session.flush()

    async def add_run(self, run: BenchRun) -> None:
        self._session.add(
            BenchRunRow(
                id=run.id,
                tenant_id=run.tenant_id,
                at=run.at,
                by_user=run.by_user,
                note=run.note[:1000],
                targets=[_pin_json(p) for p in run.targets],
                sources=_sources_json(run.sources),
                totals=_totals_json(run.totals),
                rows=[row_json(r) for r in run.rows],
                notes=list(run.notes),
            )
        )
        await self._session.flush()

    async def runs(self, tenant_id: UUID, limit: int) -> builtins.list[BenchRun]:
        rows = await self._session.scalars(
            select(BenchRunRow)
            .where(BenchRunRow.tenant_id == tenant_id)
            .order_by(BenchRunRow.at.desc())
            .limit(max(1, min(limit, 200)))
        )
        return [_run(row, with_rows=False) for row in rows]

    async def run(self, tenant_id: UUID, run_id: UUID) -> BenchRun | None:
        row = await self._session.scalar(
            select(BenchRunRow).where(BenchRunRow.tenant_id == tenant_id, BenchRunRow.id == run_id)
        )
        return _run(row, with_rows=True) if row is not None else None
