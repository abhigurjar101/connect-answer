"""Fee schedules, their versions and lines, and the share estimates in the tenant's
database. A second schedule for the same payer, branch and region is a `ConflictError`."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import asdict
from datetime import date
from typing import Any, cast
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.billing.domain.fee_governance import VersionDecision
from connect.modules.billing.domain.pricing import (
    COPAY_MODES,
    RECORD_SOURCES,
    SCHEDULE_KINDS,
    CopayMode,
    FeeLine,
    FeeSchedule,
    FeeVersion,
    LineShare,
    Quote,
    RecordSource,
    ScheduleKind,
    ShareEstimate,
    ShareInputs,
    ShareResult,
    ShareRule,
    ShareStep,
)
from connect.modules.billing.infrastructure.models import (
    ChargeRow,
    FeeLineRow,
    FeeScheduleRow,
    FeeVersionDecisionRow,
    FeeVersionRow,
    ShareEstimateRow,
)
from connect.platform.common.errors import ConflictError


def source_of(value: str) -> RecordSource:
    for source in RECORD_SOURCES:
        if source == value:
            return source
    return "person"


def kind_of(value: str) -> ScheduleKind:
    for kind in SCHEDULE_KINDS:
        if kind == value:
            return kind
    return "standard"


def _schedule(row: FeeScheduleRow) -> FeeSchedule:
    return FeeSchedule(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        created_at=row.created_at,
        updated_at=row.updated_at,
        payer_id=row.payer_id,
        branch_id=row.branch_id,
        region=row.region,
        currency=row.currency,
        active=row.active,
        created_by=row.created_by,
        updated_by=row.updated_by,
        source=source_of(row.source),
        legacy_id=row.legacy_id,
        kind=kind_of(row.kind),
        comments=row.comments or "",
        plan_id=row.plan_id or "",
        billing_entity_id=row.billing_entity_id or "",
    )


def _version(row: FeeVersionRow, decision: FeeVersionDecisionRow | None = None) -> FeeVersion:
    return FeeVersion(
        id=row.id,
        tenant_id=row.tenant_id,
        schedule_id=row.schedule_id,
        number=row.number,
        created_at=row.created_at,
        effective_from=row.effective_from,
        note=row.note,
        created_by=row.created_by,
        by_module=row.by_module,
        needs_approval=bool(row.needs_approval),
        decision=decision.decision if decision else "",
        decided_by=decision.decided_by if decision else None,
        decided_at=decision.decided_at if decision else None,
        decision_note=decision.note if decision else "",
    )


def _line(row: FeeLineRow) -> FeeLine:
    return FeeLine(
        id=row.id,
        code=row.code,
        charge_cents=row.charge_cents,
        price_type=row.price_type,
        authorization_required=row.authorization_required,
        allowed_cents=row.allowed_cents,
        max_units=row.max_units,
        modifiers=tuple(row.modifiers or ()),
        rental_month_from=row.rental_month_from,
        rental_month_to=row.rental_month_to,
        starts_on=row.starts_on,
        ends_on=row.ends_on,
        cost_cents=row.cost_cents,
        alert=row.alert,
        narrative=row.narrative,
        preferred=row.preferred,
        medicare_allowed=row.medicare_allowed,
        details=dict(row.details or {}),
    )


def _day(value: object) -> date | None:
    return date.fromisoformat(str(value)) if value else None


def quote_json(found: Quote) -> dict[str, Any]:
    return {
        "code": found.code,
        "reason": found.reason,
        "why": found.why,
        "day": found.day.isoformat(),
        "price_type": found.price_type,
        "modifiers": list(found.modifiers),
        "rental_month": found.rental_month,
        "quantity": found.quantity,
        "charge_cents": found.charge_cents,
        "allowed_cents": found.allowed_cents,
        "currency": found.currency,
        "max_units": found.max_units,
        "authorization_required": found.authorization_required,
        "schedule_id": str(found.schedule_id) if found.schedule_id else None,
        "version_id": str(found.version_id) if found.version_id else None,
        "version": found.version,
        "line_id": str(found.line_id) if found.line_id else None,
        "cost_cents": found.cost_cents,
        "alert": found.alert,
        "narrative": found.narrative,
        "allowed_from": found.allowed_from,
    }


def quote_of(data: dict[str, Any]) -> Quote:
    def uid(key: str) -> UUID | None:
        value = data.get(key)
        return UUID(str(value)) if value else None

    reason = str(data.get("reason") or "none")
    return Quote(
        code=str(data.get("code") or ""),
        reason=cast(Any, reason),
        why=str(data.get("why") or ""),
        day=_day(data.get("day")) or date.min,
        price_type=str(data.get("price_type") or ""),
        modifiers=tuple(str(m) for m in cast(list[Any], data.get("modifiers") or [])),
        rental_month=cast(int | None, data.get("rental_month")),
        quantity=int(data.get("quantity") or 1),
        charge_cents=cast(int | None, data.get("charge_cents")),
        allowed_cents=cast(int | None, data.get("allowed_cents")),
        currency=str(data.get("currency") or "USD"),
        max_units=int(data.get("max_units") or 0),
        authorization_required=cast(bool | None, data.get("authorization_required")),
        schedule_id=uid("schedule_id"),
        version_id=uid("version_id"),
        version=cast(int | None, data.get("version")),
        line_id=uid("line_id"),
        cost_cents=cast(int | None, data.get("cost_cents")),
        alert=str(data.get("alert") or ""),
        narrative=str(data.get("narrative") or ""),
        allowed_from=str(data.get("allowed_from") or ""),
    )


def _line_share(data: dict[str, Any]) -> LineShare:
    def cents(key: str) -> int:
        return int(data.get(key) or 0)

    return LineShare(
        code=str(data.get("code") or ""),
        allowed_cents=cents("allowed_cents"),
        deductible_cents=cents("deductible_cents"),
        coinsurance_cents=cents("coinsurance_cents"),
        copay_cents=cents("copay_cents"),
        patient_cents=cents("patient_cents"),
        payer_cents=cents("payer_cents"),
    )


def _estimate(row: ShareEstimateRow) -> ShareEstimate:
    inputs = row.inputs
    rule = row.rule
    copay: CopayMode = "added"
    for mode in COPAY_MODES:
        if mode == rule.get("copay"):
            copay = mode
    return ShareEstimate(
        id=row.id,
        tenant_id=row.tenant_id,
        contact_id=row.contact_id,
        inputs=ShareInputs(
            allowed_cents=row.allowed_cents,
            deductible_remaining_cents=inputs.get("deductible_remaining_cents"),
            coinsurance_points=inputs.get("coinsurance_points"),
            copay_cents=inputs.get("copay_cents"),
            out_of_pocket_remaining_cents=inputs.get("out_of_pocket_remaining_cents"),
            currency=row.currency,
        ),
        rule=ShareRule(
            deductible=bool(rule.get("deductible", True)),
            coinsurance=bool(rule.get("coinsurance", True)),
            copay=copay,
            out_of_pocket_cap=bool(rule.get("out_of_pocket_cap", True)),
            rule_set_id=row.rule_set_id,
            rule_version=row.rule_version,
        ),
        result=ShareResult(
            patient_cents=row.patient_cents,
            payer_cents=row.payer_cents,
            steps=tuple(
                ShareStep(str(s["what"]), int(s["cents"]), str(s.get("detail") or ""))
                for s in cast(list[dict[str, Any]], row.steps)
            ),
            unknown=row.unknown or "",
        ),
        created_at=row.created_at,
        order_id=row.order_id,
        policy_id=row.policy_id,
        eligibility_result_id=row.eligibility_result_id,
        payer_id=row.payer_id,
        created_by=row.created_by,
        by_module=row.by_module,
        lines=tuple(quote_of(q) for q in cast(list[dict[str, Any]], row.lines)),
        line_shares=tuple(
            _line_share(cast(dict[str, Any], q["share"]))
            for q in cast(list[dict[str, Any]], row.lines)
            if isinstance(q.get("share"), dict)
        ),
    )


class SqlPricingStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def schedules(
        self,
        tenant_id: UUID,
        *,
        payer_id: str | None,
        active_only: bool,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[FeeSchedule], int]:
        query = select(FeeScheduleRow).where(FeeScheduleRow.tenant_id == tenant_id)
        if payer_id is not None:
            query = query.where(FeeScheduleRow.payer_id == payer_id)
        if active_only:
            query = query.where(FeeScheduleRow.active)
        total = await self._session.scalar(select(func.count()).select_from(query.subquery()))
        rows = await self._session.scalars(
            query.order_by(
                FeeScheduleRow.payer_id,
                FeeScheduleRow.branch_id.nulls_first(),
                FeeScheduleRow.region,
                FeeScheduleRow.id,
            )
            .limit(limit)
            .offset(offset)
        )
        return [_schedule(row) for row in rows], int(total or 0)

    async def all_schedules(self, tenant_id: UUID) -> builtins.list[FeeSchedule]:
        rows = await self._session.scalars(
            select(FeeScheduleRow)
            .where(FeeScheduleRow.tenant_id == tenant_id)
            .order_by(FeeScheduleRow.payer_id, FeeScheduleRow.id)
        )
        return [_schedule(row) for row in rows]

    async def get_schedule(self, tenant_id: UUID, schedule_id: UUID) -> FeeSchedule | None:
        row = await self._session.scalar(
            select(FeeScheduleRow).where(
                FeeScheduleRow.tenant_id == tenant_id, FeeScheduleRow.id == schedule_id
            )
        )
        return _schedule(row) if row is not None else None

    async def lock_schedule(self, tenant_id: UUID, schedule_id: UUID) -> FeeSchedule | None:
        row = await self._session.scalar(
            select(FeeScheduleRow)
            .where(FeeScheduleRow.tenant_id == tenant_id, FeeScheduleRow.id == schedule_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _schedule(row) if row is not None else None

    async def add_schedule(self, schedule: FeeSchedule) -> None:
        try:
            async with self._session.begin_nested():
                self._session.add(
                    FeeScheduleRow(
                        id=schedule.id,
                        tenant_id=schedule.tenant_id,
                        name=schedule.name,
                        payer_id=schedule.payer_id,
                        branch_id=schedule.branch_id,
                        region=schedule.region,
                        currency=schedule.currency,
                        active=schedule.active,
                        created_at=schedule.created_at,
                        updated_at=schedule.updated_at,
                        created_by=schedule.created_by,
                        updated_by=schedule.updated_by,
                        source=schedule.source,
                        legacy_id=schedule.legacy_id,
                        kind=schedule.kind,
                        comments=schedule.comments,
                        plan_id=schedule.plan_id,
                        billing_entity_id=schedule.billing_entity_id,
                    )
                )
                await self._session.flush()
        except IntegrityError as error:
            raise ConflictError(
                "that payer already has a schedule for this branch and region"
            ) from error

    async def save_schedule(self, schedule: FeeSchedule) -> None:
        await self._session.execute(
            update(FeeScheduleRow)
            .where(FeeScheduleRow.tenant_id == schedule.tenant_id, FeeScheduleRow.id == schedule.id)
            .values(
                name=schedule.name,
                active=schedule.active,
                kind=schedule.kind,
                comments=schedule.comments,
                updated_at=schedule.updated_at,
                updated_by=schedule.updated_by,
            )
        )

    async def versions(self, tenant_id: UUID, schedule_id: UUID) -> builtins.list[FeeVersion]:
        rows = await self._session.scalars(
            select(FeeVersionRow)
            .where(FeeVersionRow.tenant_id == tenant_id, FeeVersionRow.schedule_id == schedule_id)
            .order_by(FeeVersionRow.number.desc())
        )
        return await self._decided(tenant_id, list(rows))

    async def _decided(
        self, tenant_id: UUID, rows: builtins.list[FeeVersionRow]
    ) -> builtins.list[FeeVersion]:
        waiting = [row.id for row in rows if row.needs_approval]
        decisions: dict[UUID, FeeVersionDecisionRow] = {}
        if waiting:
            found = await self._session.scalars(
                select(FeeVersionDecisionRow).where(
                    FeeVersionDecisionRow.tenant_id == tenant_id,
                    FeeVersionDecisionRow.version_id.in_(waiting),
                )
            )
            decisions = {d.version_id: d for d in found}
        return [_version(row, decisions.get(row.id)) for row in rows]

    async def add_decision(self, decision: VersionDecision) -> None:
        try:
            async with self._session.begin_nested():
                self._session.add(
                    FeeVersionDecisionRow(
                        version_id=decision.version_id,
                        tenant_id=decision.tenant_id,
                        decision=decision.decision,
                        decided_by=decision.decided_by,
                        decided_at=decision.decided_at,
                        note=decision.note,
                    )
                )
                await self._session.flush()
        except IntegrityError as error:
            raise ConflictError("this version was just decided") from error

    async def versions_of(
        self, tenant_id: UUID, schedule_ids: Sequence[UUID]
    ) -> builtins.list[FeeVersion]:
        if not schedule_ids:
            return []
        rows = await self._session.scalars(
            select(FeeVersionRow).where(
                FeeVersionRow.tenant_id == tenant_id,
                FeeVersionRow.schedule_id.in_(list(schedule_ids)),
            )
        )
        return await self._decided(tenant_id, list(rows))

    async def lines(self, tenant_id: UUID, version_id: UUID) -> builtins.list[FeeLine]:
        rows = await self._session.scalars(
            select(FeeLineRow)
            .where(FeeLineRow.tenant_id == tenant_id, FeeLineRow.version_id == version_id)
            .order_by(FeeLineRow.position, FeeLineRow.code)
        )
        return [_line(row) for row in rows]

    async def add_version(self, version: FeeVersion, lines: Sequence[FeeLine]) -> None:
        self._session.add(
            FeeVersionRow(
                id=version.id,
                tenant_id=version.tenant_id,
                schedule_id=version.schedule_id,
                number=version.number,
                effective_from=version.effective_from,
                note=version.note,
                created_at=version.created_at,
                created_by=version.created_by,
                by_module=version.by_module,
                needs_approval=version.needs_approval,
            )
        )
        await self._session.flush()
        self._session.add_all(
            FeeLineRow(
                id=line.id,
                tenant_id=version.tenant_id,
                version_id=version.id,
                position=position,
                code=line.code,
                price_type=line.price_type,
                charge_cents=line.charge_cents,
                allowed_cents=line.allowed_cents,
                authorization_required=line.authorization_required,
                max_units=line.max_units,
                modifiers=list(line.modifiers),
                rental_month_from=line.rental_month_from,
                rental_month_to=line.rental_month_to,
                starts_on=line.starts_on,
                ends_on=line.ends_on,
                cost_cents=line.cost_cents,
                alert=line.alert,
                narrative=line.narrative,
                preferred=line.preferred,
                medicare_allowed=line.medicare_allowed,
                details=dict(line.details),
            )
            for position, line in enumerate(lines)
        )
        await self._session.flush()

    async def narratives(self, tenant_id: UUID, charge_ids: Sequence[UUID]) -> dict[UUID, str]:
        """`Narratives`: the claim note of the fee line that priced each charge."""
        if not charge_ids:
            return {}
        rows = await self._session.execute(
            select(ChargeRow.id, FeeLineRow.narrative)
            .join(
                FeeLineRow,
                (FeeLineRow.id == ChargeRow.line_id)
                & (FeeLineRow.tenant_id == ChargeRow.tenant_id),
            )
            .where(
                ChargeRow.tenant_id == tenant_id,
                ChargeRow.id.in_(list(charge_ids)),
                FeeLineRow.narrative != "",
            )
        )
        return {charge_id: narrative for charge_id, narrative in rows.tuples()}

    async def add_estimate(self, estimate: ShareEstimate) -> None:
        inputs = estimate.inputs
        self._session.add(
            ShareEstimateRow(
                id=estimate.id,
                tenant_id=estimate.tenant_id,
                contact_id=estimate.contact_id,
                order_id=estimate.order_id,
                policy_id=estimate.policy_id,
                eligibility_result_id=estimate.eligibility_result_id,
                payer_id=estimate.payer_id,
                currency=inputs.currency,
                allowed_cents=inputs.allowed_cents,
                patient_cents=estimate.result.patient_cents,
                payer_cents=estimate.result.payer_cents,
                inputs={
                    "allowed_cents": inputs.allowed_cents,
                    "deductible_remaining_cents": inputs.deductible_remaining_cents,
                    "coinsurance_points": inputs.coinsurance_points,
                    "copay_cents": inputs.copay_cents,
                    "out_of_pocket_remaining_cents": inputs.out_of_pocket_remaining_cents,
                },
                rule=estimate.rule.body(),
                steps=[
                    {"what": s.what, "cents": s.cents, "detail": s.detail}
                    for s in estimate.result.steps
                ],
                lines=[
                    {**quote_json(q), **({"share": asdict(s)} if s is not None else {})}
                    for q, s in zip(
                        estimate.lines,
                        [
                            *estimate.line_shares,
                            *([None] * (len(estimate.lines) - len(estimate.line_shares))),
                        ],
                        strict=True,
                    )
                ],
                rule_set_id=estimate.rule.rule_set_id,
                rule_version=estimate.rule.rule_version,
                created_at=estimate.created_at,
                created_by=estimate.created_by,
                by_module=estimate.by_module,
                unknown=estimate.result.unknown,
            )
        )
        await self._session.flush()

    async def get_estimate(self, tenant_id: UUID, estimate_id: UUID) -> ShareEstimate | None:
        row = await self._session.scalar(
            select(ShareEstimateRow).where(
                ShareEstimateRow.tenant_id == tenant_id, ShareEstimateRow.id == estimate_id
            )
        )
        return _estimate(row) if row is not None else None

    async def estimates(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int, offset: int
    ) -> tuple[builtins.list[ShareEstimate], int]:
        query = select(ShareEstimateRow).where(ShareEstimateRow.tenant_id == tenant_id)
        if contact_id is not None:
            query = query.where(ShareEstimateRow.contact_id == contact_id)
        total = await self._session.scalar(select(func.count()).select_from(query.subquery()))
        rows = await self._session.scalars(
            query.order_by(ShareEstimateRow.created_at.desc(), ShareEstimateRow.id)
            .limit(limit)
            .offset(offset)
        )
        return [_estimate(row) for row in rows], int(total or 0)
