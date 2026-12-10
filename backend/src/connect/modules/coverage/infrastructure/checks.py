"""Eligibility checks, their moves, batches, settings and usage in the tenant's database.

What was sent about the person (and a manual check's details), the normalised answer with
what changed, and the provider's raw answer are sealed, each bound to its row and column.
A check is found by its request, by the member at the payer, and by the member id through
keyed fingerprints; none of those values is stored in plain.
"""

from __future__ import annotations

import builtins
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, replace
from datetime import date, datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import ColumnElement, and_, exists, func, insert, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.coverage.application.check_ports import (
    Batch,
    BatchSort,
    CheckSort,
    UsageKind,
    UsageRow,
)
from connect.modules.coverage.domain.answer import answer_json, answer_of
from connect.modules.coverage.domain.checks import (
    CHECK_STATES,
    DECISIONS,
    MANUAL_HOWS,
    OPEN_STATES,
    REASONS,
    SENDABLE,
    USABLE,
    Check,
    CheckMove,
    CheckState,
    ConfidenceReason,
    Decision,
    Difference,
    EligibilitySettings,
    LinePick,
    ManualCheck,
    ManualHow,
    MemberAsk,
    Missing,
    PlanOrder,
    Proposal,
    Reason,
    check_material,
    clean_service_types,
    identifier_key,
    member_material,
)
from connect.modules.coverage.domain.document import document_json, document_of
from connect.modules.coverage.domain.notes import NoteRule, note_flag
from connect.modules.coverage.domain.verdict import question_code
from connect.modules.coverage.domain.verdict_json import verdict_json, verdict_of
from connect.modules.coverage.infrastructure.models import (
    CoverageCheckBatchRow,
    CoverageCheckMoveRow,
    CoverageCheckRow,
    CoverageCheckSettingsRow,
    CoverageCheckUsageRow,
    CoveragePolicyRow,
)
from connect.platform.common.errors import ValidationError
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import FieldCipher, place

_TABLE = "coverage_eligibility_checks"
_REQUEST = b"coverage.check.request"
_MEMBER_AT_PAYER = b"coverage.check.member"
_MEMBER_ID = b"coverage.check.member_id"
_DIFFERENCES = (
    "coverage_ended",
    "coverage_started",
    "plan_changed",
    "deductible_reset",
    "authorization_now_required",
)


def _state(value: str) -> CheckState:
    for state in CHECK_STATES:
        if state == value:
            return state
    return "needs_person"


def _reason(value: str) -> Reason:
    for reason in REASONS:
        if reason == value:
            return reason
    return "asked"


def _decision(value: str) -> Decision:
    for decision in DECISIONS:
        if decision == value:
            return decision
    return ""


def _how(value: object) -> ManualHow:
    for how in MANUAL_HOWS:
        if how == value:
            return how
    return "other"


def _dt(value: object) -> datetime | None:
    return datetime.fromisoformat(str(value)) if value else None


def _uid(value: object) -> UUID | None:
    return UUID(str(value)) if value else None


def _picks(raw: object) -> tuple[LinePick, ...]:
    """The picks kept on a check. A malformed one is left out."""
    found: list[LinePick] = []
    for item in cast(list[object], raw) if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        data = cast(dict[str, object], item)
        try:
            found.append(
                LinePick(
                    line_key=str(data["line_key"]),
                    where=str(data["where"]),
                    by=UUID(str(data["by"])),
                    at=datetime.fromisoformat(str(data["at"])),
                )
            )
        except KeyError, ValueError:
            continue
    return tuple(found)


def _proposal_json(proposal: Proposal | None) -> dict[str, Any] | None:
    if proposal is None:
        return None
    return {
        "order": [asdict(o) for o in proposal.order],
        "confirmed_order": list(proposal.confirmed_order),
        "confirmed_by": str(proposal.confirmed_by) if proposal.confirmed_by else None,
        "confirmed_at": proposal.confirmed_at.isoformat() if proposal.confirmed_at else None,
    }


def _proposal_of(data: Mapping[str, Any] | None) -> Proposal | None:
    if not data:
        return None
    return Proposal(
        order=tuple(
            PlanOrder(
                position=int(o.get("position") or 0),
                payer=str(o.get("payer") or ""),
                payer_id=str(o.get("payer_id") or ""),
                why=str(o.get("why") or ""),
            )
            for o in cast(list[Mapping[str, Any]], data.get("order") or [])
        ),
        confirmed_order=tuple(str(x) for x in cast(list[Any], data.get("confirmed_order") or [])),
        confirmed_by=_uid(data.get("confirmed_by")),
        confirmed_at=_dt(data.get("confirmed_at")),
    )


def _difference(data: Mapping[str, Any]) -> Difference | None:
    code = str(data.get("code") or "")
    for known in _DIFFERENCES:
        if known == code:
            return Difference(known, str(data.get("before") or ""), str(data.get("after") or ""))
    return None


def _questions(value: object) -> tuple[Any, ...]:
    found: list[Any] = []
    for item in cast(list[Any], value) if isinstance(value, list) else []:
        try:
            found.append(question_code(item))
        except ValidationError:
            continue
    return tuple(found)


def _pairs(value: object) -> tuple[tuple[str, tuple[str, ...]], ...]:
    if not isinstance(value, Mapping):
        return ()
    return tuple(
        (str(k), tuple(str(x) for x in cast(list[Any], v)))
        for k, v in cast(Mapping[str, Any], value).items()
        if isinstance(v, list)
    )


def _note_rules(value: object) -> tuple[NoteRule, ...]:
    found: list[NoteRule] = []
    for row in cast(list[Any], value) if isinstance(value, list) else []:
        if not isinstance(row, Mapping):
            continue
        data = cast(Mapping[str, Any], row)
        try:
            found.append(
                NoteRule(note_flag(data.get("flag")), str(data.get("pattern") or ""), True)
            )
        except ValidationError:
            continue
    return tuple(found)


class SqlCheckStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _cipher(self) -> FieldCipher:
        return await field_cipher(self._session)

    # ---- rows ----------------------------------------------------------------------------

    async def _values(self, check: Check) -> dict[str, Any]:
        cipher = await self._cipher()
        details: dict[str, Any] = {
            "member": asdict(check.member),
            "provider_name": check.provider_name,
            "provider_expires_at": check.provider_expires_at.isoformat()
            if check.provider_expires_at
            else None,
        }
        if check.manual is not None:
            manual = check.manual
            details["manual"] = {
                "by": str(manual.by),
                "at": manual.at.isoformat(),
                "how": manual.how,
                "checked_on": manual.checked_on.isoformat(),
                "spoke_to": manual.spoke_to,
                "reference": manual.reference,
                "note": manual.note,
            }
        answer: bytes | None = None
        if check.answer is not None:
            answer = cipher.seal(
                json.dumps(
                    {
                        "answer": answer_json(check.answer),
                        "differences": [asdict(d) for d in check.differences],
                        "document": document_json(check.document) if check.document else None,
                        "verdict": verdict_json(check.verdict) if check.verdict else None,
                    }
                ),
                place(_TABLE, "answer", check.id),
            )
        member_id = identifier_key(check.member.member_id)
        return {
            "tenant_id": check.tenant_id,
            "state": check.state,
            "payer_id": check.payer_id,
            "source_payer_id": check.source_payer_id,
            "source": check.source,
            "service_types": list(check.service_types),
            "service_date": check.service_date,
            "requested_at": check.requested_at,
            "updated_at": check.updated_at,
            "provider_npi": check.provider_npi,
            "contact_id": check.contact_id,
            "policy_id": check.policy_id,
            "order_id": check.order_id,
            "branch_id": check.branch_id,
            "batch_id": check.batch_id,
            "asked_for_type": check.asked_for_type,
            "asked_for_id": check.asked_for_id,
            "reason": check.reason,
            "requested_by": check.requested_by,
            "forced": check.forced,
            "attempts": check.attempts,
            "polls": check.polls,
            "next_try_at": check.next_try_at,
            "reference": check.reference,
            "status_code": check.status_code,
            "missing": [asdict(m) for m in check.missing],
            "problems": list(check.problems),
            "coverage": check.answer.coverage if check.answer else "",
            "result_id": check.result_id,
            "confidence": check.confidence,
            "reasons": [asdict(r) for r in check.reasons],
            "decision": check.decision,
            "work_item_id": check.work_item_id,
            "manual": check.manual is not None,
            "previous_check_id": check.previous_check_id,
            "difference_codes": [d.code for d in check.differences],
            "proposal": _proposal_json(check.proposal),
            "share_estimate_id": check.share_estimate_id,
            "simulated": check.simulated,
            "completed_at": check.completed_at,
            "calls": check.calls,
            "note": check.note,
            "line_picks": [
                {"line_key": k.line_key, "where": k.where, "by": str(k.by), "at": k.at.isoformat()}
                for k in check.line_picks
            ],
            "request_hash": cipher.lookup(
                check_material(
                    check.source_payer_id,
                    check.member.member_id,
                    check.service_types,
                    check.service_date,
                ),
                _REQUEST,
            ),
            "member_hash": cipher.lookup(
                member_material(check.source_payer_id, check.member.member_id), _MEMBER_AT_PAYER
            ),
            "member_id_hash": cipher.lookup(member_id, _MEMBER_ID) if member_id else None,
            "details_sealed": cipher.seal(json.dumps(details), place(_TABLE, "details", check.id)),
            "answer_sealed": answer,
            "raw_sealed": cipher.seal(check.raw, place(_TABLE, "raw", check.id))
            if check.raw
            else None,
        }

    async def _read(self, rows: Sequence[CoverageCheckRow]) -> builtins.list[Check]:
        if not rows:
            return []
        cipher = await self._cipher()
        found: list[Check] = []
        for row in rows:
            details = cast(
                Mapping[str, Any],
                json.loads(
                    cipher.open(bytes(row.details_sealed), place(_TABLE, "details", row.id))
                ),
            )
            member_data = cast(Mapping[str, Any], details.get("member") or {})
            member = MemberAsk(
                **{
                    name: str(member_data.get(name) or "")
                    for name in MemberAsk.__dataclass_fields__
                }
            )
            manual: ManualCheck | None = None
            manual_data = details.get("manual")
            if isinstance(manual_data, Mapping):
                data = cast(Mapping[str, Any], manual_data)
                manual = ManualCheck(
                    by=UUID(str(data.get("by"))),
                    at=datetime.fromisoformat(str(data.get("at"))),
                    how=_how(data.get("how")),
                    checked_on=date.fromisoformat(str(data.get("checked_on"))),
                    spoke_to=str(data.get("spoke_to") or ""),
                    reference=str(data.get("reference") or ""),
                    note=str(data.get("note") or ""),
                )
            answer = None
            document = None
            verdict = None
            changed: tuple[Difference, ...] = ()
            if row.answer_sealed is not None:
                sealed = cast(
                    Mapping[str, Any],
                    json.loads(
                        cipher.open(bytes(row.answer_sealed), place(_TABLE, "answer", row.id))
                    ),
                )
                answer = answer_of(cast(Mapping[str, Any], sealed.get("answer") or {}))
                document = document_of(cast(Mapping[str, Any] | None, sealed.get("document")))
                verdict = verdict_of(cast(Mapping[str, Any] | None, sealed.get("verdict")))
                changed = tuple(
                    d
                    for d in (
                        _difference(x)
                        for x in cast(list[Mapping[str, Any]], sealed.get("differences") or [])
                    )
                    if d is not None
                )
            raw = (
                cipher.open(bytes(row.raw_sealed), place(_TABLE, "raw", row.id))
                if row.raw_sealed is not None
                else ""
            )
            found.append(
                Check(
                    id=row.id,
                    tenant_id=row.tenant_id,
                    state=_state(row.state),
                    payer_id=row.payer_id,
                    source_payer_id=row.source_payer_id,
                    source=row.source,
                    service_types=clean_service_types(row.service_types),
                    service_date=row.service_date,
                    requested_at=row.requested_at,
                    updated_at=row.updated_at,
                    member=member,
                    provider_npi=row.provider_npi,
                    provider_name=str(details.get("provider_name") or ""),
                    contact_id=row.contact_id,
                    policy_id=row.policy_id,
                    order_id=row.order_id,
                    branch_id=row.branch_id,
                    batch_id=row.batch_id,
                    asked_for_type=row.asked_for_type,
                    asked_for_id=row.asked_for_id,
                    reason=_reason(row.reason),
                    requested_by=row.requested_by,
                    forced=row.forced,
                    attempts=row.attempts,
                    polls=row.polls,
                    next_try_at=row.next_try_at,
                    reference=row.reference,
                    status_code=row.status_code,
                    missing=tuple(
                        Missing(
                            str(m.get("field") or ""),
                            str(m.get("label") or ""),
                            cast(Any, str(m.get("why") or "missing")),
                        )
                        for m in row.missing
                    ),
                    problems=tuple(row.problems),
                    answer=answer,
                    raw=raw,
                    result_id=row.result_id,
                    confidence=row.confidence,
                    reasons=tuple(
                        ConfidenceReason(
                            str(r.get("code") or ""),
                            bool(r.get("passed")),
                            int(cast(int, r.get("weight") or 0)),
                            str(r.get("words") or ""),
                        )
                        for r in row.reasons
                    ),
                    decision=_decision(row.decision),
                    work_item_id=row.work_item_id,
                    manual=manual,
                    previous_check_id=row.previous_check_id,
                    differences=changed,
                    proposal=_proposal_of(cast(Mapping[str, Any] | None, row.proposal)),
                    share_estimate_id=row.share_estimate_id,
                    simulated=row.simulated,
                    completed_at=row.completed_at,
                    calls=row.calls,
                    note=row.note,
                    document=document,
                    verdict=verdict,
                    provider_expires_at=_dt(details.get("provider_expires_at")),
                    line_picks=_picks(row.line_picks),
                )
            )
        return found

    async def _one(self, *where: ColumnElement[bool], lock: bool = False) -> Check | None:
        query = select(CoverageCheckRow).where(*where).execution_options(populate_existing=True)
        if lock:
            query = query.with_for_update(skip_locked=True)
        row = await self._session.scalar(query)
        found = await self._read([row]) if row is not None else []
        return found[0] if found else None

    async def _move(self, move: CheckMove) -> None:
        await self._session.execute(
            insert(CoverageCheckMoveRow).values(
                id=move.id,
                tenant_id=move.tenant_id,
                check_id=move.check_id,
                at=move.at,
                from_state=move.from_state,
                to_state=move.to_state,
                by_user=move.by,
                why=move.why,
            )
        )

    # ---- the port ------------------------------------------------------------------------

    async def add(self, check: Check, move: CheckMove) -> None:
        await self._session.execute(
            insert(CoverageCheckRow).values(id=check.id, **await self._values(check))
        )
        await self._move(move)

    async def save(self, check: Check, move: CheckMove | None = None) -> None:
        await self._session.execute(
            update(CoverageCheckRow)
            .where(CoverageCheckRow.tenant_id == check.tenant_id, CoverageCheckRow.id == check.id)
            .values(**await self._values(check))
        )
        if move is not None:
            await self._move(move)

    async def get(self, tenant_id: UUID, check_id: UUID) -> Check | None:
        return await self._one(
            CoverageCheckRow.tenant_id == tenant_id, CoverageCheckRow.id == check_id
        )

    async def lock(self, tenant_id: UUID, check_id: UUID) -> Check | None:
        return await self._one(
            CoverageCheckRow.tenant_id == tenant_id, CoverageCheckRow.id == check_id, lock=True
        )

    async def fresh(self, tenant_id: UUID, material: str, since: datetime) -> Check | None:
        cipher = await self._cipher()
        row = await self._session.scalar(
            select(CoverageCheckRow)
            .where(
                CoverageCheckRow.tenant_id == tenant_id,
                CoverageCheckRow.request_hash.in_(cipher.lookups(material, _REQUEST)),
                CoverageCheckRow.requested_at >= since,
                CoverageCheckRow.state.in_([*OPEN_STATES, "complete"]),
            )
            .order_by(CoverageCheckRow.requested_at.desc(), CoverageCheckRow.id)
            .limit(1)
            .execution_options(populate_existing=True)
        )
        found = await self._read([row]) if row is not None else []
        return found[0] if found else None

    async def previous(
        self, tenant_id: UUID, member_material: str, before: datetime, not_id: UUID
    ) -> Check | None:
        cipher = await self._cipher()
        row = await self._session.scalar(
            select(CoverageCheckRow)
            .where(
                CoverageCheckRow.tenant_id == tenant_id,
                CoverageCheckRow.member_hash.in_(cipher.lookups(member_material, _MEMBER_AT_PAYER)),
                CoverageCheckRow.state == "complete",
                CoverageCheckRow.completed_at < before,
                CoverageCheckRow.id != not_id,
            )
            .order_by(CoverageCheckRow.completed_at.desc(), CoverageCheckRow.id)
            .limit(1)
            .execution_options(populate_existing=True)
        )
        found = await self._read([row]) if row is not None else []
        return found[0] if found else None

    async def due(self, tenant_id: UUID, now: datetime, limit: int) -> builtins.list[UUID]:
        found = await self._session.scalars(
            select(CoverageCheckRow.id)
            .where(
                CoverageCheckRow.tenant_id == tenant_id,
                CoverageCheckRow.state.in_(list(SENDABLE)),
                or_(CoverageCheckRow.next_try_at.is_(None), CoverageCheckRow.next_try_at <= now),
            )
            .order_by(CoverageCheckRow.next_try_at.asc().nulls_first(), CoverageCheckRow.id)
            .limit(limit)
        )
        return list(found)

    async def soonest(self, tenant_id: UUID) -> datetime | None:
        return await self._session.scalar(
            select(func.min(CoverageCheckRow.next_try_at)).where(
                CoverageCheckRow.tenant_id == tenant_id,
                CoverageCheckRow.state == "in_progress",
            )
        )

    async def page(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        member_key: str = "",
        states: Sequence[CheckState] = (),
        payer_id: str = "",
        contact_id: UUID | None = None,
        policy_id: UUID | None = None,
        batch_id: UUID | None = None,
        order_id: UUID | None = None,
        decisions: Sequence[Decision] = (),
        since: datetime | None = None,
        until: datetime | None = None,
        service_from: date | None = None,
        service_to: date | None = None,
        sort: CheckSort = "-requested_at",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Check], int]:
        cipher = await self._cipher()
        where: list[ColumnElement[bool]] = [CoverageCheckRow.tenant_id == tenant_id]
        if q:
            escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            options: list[ColumnElement[bool]] = [
                CoverageCheckRow.payer_id.ilike(pattern, escape="\\"),
                CoverageCheckRow.source_payer_id.ilike(pattern, escape="\\"),
                CoverageCheckRow.reference.ilike(pattern, escape="\\"),
                CoverageCheckRow.reason.ilike(pattern, escape="\\"),
            ]
            key = identifier_key(q)
            if key:
                options.append(CoverageCheckRow.member_id_hash.in_(cipher.lookups(key, _MEMBER_ID)))
            where.append(or_(*options))
        if member_key:
            where.append(
                CoverageCheckRow.member_id_hash.in_(cipher.lookups(member_key, _MEMBER_ID))
            )
        if states:
            where.append(CoverageCheckRow.state.in_(list(states)))
        if payer_id:
            where.append(CoverageCheckRow.payer_id == payer_id)
        if contact_id is not None:
            where.append(CoverageCheckRow.contact_id == contact_id)
        if policy_id is not None:
            where.append(CoverageCheckRow.policy_id == policy_id)
        if batch_id is not None:
            where.append(CoverageCheckRow.batch_id == batch_id)
        if order_id is not None:
            where.append(CoverageCheckRow.order_id == order_id)
        if decisions:
            where.append(CoverageCheckRow.decision.in_(list(decisions)))
        if since is not None:
            where.append(CoverageCheckRow.requested_at >= since)
        if until is not None:
            where.append(CoverageCheckRow.requested_at < until)
        if service_from is not None:
            where.append(CoverageCheckRow.service_date >= service_from)
        if service_to is not None:
            where.append(CoverageCheckRow.service_date <= service_to)
        column = {
            "requested_at": CoverageCheckRow.requested_at,
            "service_date": CoverageCheckRow.service_date,
            "state": CoverageCheckRow.state,
            "payer_id": CoverageCheckRow.payer_id,
            "confidence": CoverageCheckRow.confidence,
        }[sort.lstrip("-")]
        order = column.desc().nulls_last() if sort.startswith("-") else column.asc().nulls_last()
        total = await self._session.scalar(
            select(func.count()).select_from(CoverageCheckRow).where(*where)
        )
        rows = await self._session.scalars(
            select(CoverageCheckRow)
            .where(*where)
            .order_by(order, CoverageCheckRow.requested_at.desc(), CoverageCheckRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return await self._read(list(rows)), int(total or 0)

    async def moves(self, tenant_id: UUID, check_id: UUID) -> builtins.list[CheckMove]:
        rows = await self._session.scalars(
            select(CoverageCheckMoveRow)
            .where(
                CoverageCheckMoveRow.tenant_id == tenant_id,
                CoverageCheckMoveRow.check_id == check_id,
            )
            .order_by(CoverageCheckMoveRow.at, CoverageCheckMoveRow.seq)
        )
        return [
            CheckMove(
                id=row.id,
                tenant_id=row.tenant_id,
                check_id=row.check_id,
                at=row.at,
                to_state=_state(row.to_state),
                from_state=_state(row.from_state) if row.from_state else None,
                by=row.by_user,
                why=row.why,
            )
            for row in rows
        ]

    async def known_on(self, tenant_id: UUID, policy_id: UUID, until: datetime) -> Check | None:
        row = await self._session.scalar(
            select(CoverageCheckRow)
            .where(
                CoverageCheckRow.tenant_id == tenant_id,
                CoverageCheckRow.policy_id == policy_id,
                CoverageCheckRow.state == "complete",
                CoverageCheckRow.completed_at < until,
            )
            .order_by(CoverageCheckRow.completed_at.desc(), CoverageCheckRow.id)
            .limit(1)
            .execution_options(populate_existing=True)
        )
        found = await self._read([row]) if row is not None else []
        return found[0] if found else None

    async def latest_complete(
        self, tenant_id: UUID, *, order_id: UUID | None = None, policy_id: UUID | None = None
    ) -> Check | None:
        where: list[ColumnElement[bool]] = [
            CoverageCheckRow.tenant_id == tenant_id,
            CoverageCheckRow.state == "complete",
        ]
        if order_id is not None:
            where.append(CoverageCheckRow.order_id == order_id)
        if policy_id is not None:
            where.append(CoverageCheckRow.policy_id == policy_id)
        row = await self._session.scalar(
            select(CoverageCheckRow)
            .where(*where)
            .order_by(CoverageCheckRow.completed_at.desc(), CoverageCheckRow.id)
            .limit(1)
            .execution_options(populate_existing=True)
        )
        found = await self._read([row]) if row is not None else []
        return found[0] if found else None

    async def latest_usable(
        self, tenant_id: UUID, policy_id: UUID, since: datetime
    ) -> Check | None:
        row = await self._session.scalar(
            select(CoverageCheckRow)
            .where(
                CoverageCheckRow.tenant_id == tenant_id,
                CoverageCheckRow.policy_id == policy_id,
                CoverageCheckRow.state == "complete",
                CoverageCheckRow.decision.in_(list(USABLE)),
                CoverageCheckRow.completed_at >= since,
            )
            .order_by(CoverageCheckRow.completed_at.desc(), CoverageCheckRow.id)
            .limit(1)
            .execution_options(populate_existing=True)
        )
        found = await self._read([row]) if row is not None else []
        return found[0] if found else None

    async def has_reason(
        self,
        tenant_id: UUID,
        policy_id: UUID,
        reasons: Sequence[Reason],
        *,
        since: datetime | None = None,
        service_date: date | None = None,
    ) -> bool:
        where: list[ColumnElement[bool]] = [
            CoverageCheckRow.tenant_id == tenant_id,
            CoverageCheckRow.policy_id == policy_id,
            CoverageCheckRow.reason.in_(list(reasons)),
        ]
        if since is not None:
            where.append(CoverageCheckRow.requested_at >= since)
        if service_date is not None:
            where.append(CoverageCheckRow.service_date == service_date)
        return bool(await self._session.scalar(select(exists().where(*where))))

    async def policies_changed(self, tenant_id: UUID, since: datetime) -> builtins.list[UUID]:
        checked = exists().where(
            CoverageCheckRow.tenant_id == tenant_id,
            CoverageCheckRow.policy_id == CoveragePolicyRow.id,
            CoverageCheckRow.requested_at >= CoveragePolicyRow.updated_at,
        )
        found = await self._session.scalars(
            select(CoveragePolicyRow.id)
            .where(
                CoveragePolicyRow.tenant_id == tenant_id,
                CoveragePolicyRow.active.is_(True),
                CoveragePolicyRow.updated_at >= since,
                and_(~checked),
            )
            .order_by(CoveragePolicyRow.updated_at)
            .limit(500)
        )
        return list(found)

    async def add_batch(self, batch: Batch) -> None:
        await self._session.execute(
            insert(CoverageCheckBatchRow).values(
                id=batch.id,
                tenant_id=batch.tenant_id,
                name=batch.name,
                reason=batch.reason,
                total=batch.total,
                created_at=batch.created_at,
                created_by=batch.created_by,
            )
        )

    async def get_batch(self, tenant_id: UUID, batch_id: UUID) -> Batch | None:
        row = await self._session.scalar(
            select(CoverageCheckBatchRow).where(
                CoverageCheckBatchRow.tenant_id == tenant_id, CoverageCheckBatchRow.id == batch_id
            )
        )
        if row is None:
            return None
        return Batch(
            id=row.id,
            tenant_id=row.tenant_id,
            name=row.name,
            created_at=row.created_at,
            created_by=row.created_by,
            total=row.total,
            reason=_reason(row.reason),
        )

    async def batches(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        since: datetime | None = None,
        until: datetime | None = None,
        sort: BatchSort = "-created_at",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Batch], int]:
        where: list[ColumnElement[bool]] = [CoverageCheckBatchRow.tenant_id == tenant_id]
        if q:
            escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            where.append(
                or_(
                    CoverageCheckBatchRow.name.ilike(pattern, escape="\\"),
                    CoverageCheckBatchRow.reason.ilike(pattern, escape="\\"),
                )
            )
        if since is not None:
            where.append(CoverageCheckBatchRow.created_at >= since)
        if until is not None:
            where.append(CoverageCheckBatchRow.created_at < until)
        column = {
            "created_at": CoverageCheckBatchRow.created_at,
            "name": CoverageCheckBatchRow.name,
            "total": CoverageCheckBatchRow.total,
        }[sort.lstrip("-")]
        order = column.desc() if sort.startswith("-") else column.asc()
        total = await self._session.scalar(
            select(func.count()).select_from(CoverageCheckBatchRow).where(*where)
        )
        rows = await self._session.scalars(
            select(CoverageCheckBatchRow)
            .where(*where)
            .order_by(order, CoverageCheckBatchRow.created_at.desc(), CoverageCheckBatchRow.id)
            .limit(limit)
            .offset(offset)
        )
        return [
            Batch(
                id=row.id,
                tenant_id=row.tenant_id,
                name=row.name,
                created_at=row.created_at,
                created_by=row.created_by,
                total=row.total,
                reason=_reason(row.reason),
            )
            for row in rows
        ], int(total or 0)

    async def batch_counts(self, tenant_id: UUID, batch_id: UUID) -> dict[str, int]:
        rows = await self._session.execute(
            select(CoverageCheckRow.state, func.count())
            .where(CoverageCheckRow.tenant_id == tenant_id, CoverageCheckRow.batch_id == batch_id)
            .group_by(CoverageCheckRow.state)
        )
        return {str(state): int(count) for state, count in rows.all()}

    async def settings(self, tenant_id: UUID) -> EligibilitySettings | None:
        row = await self._session.scalar(
            select(CoverageCheckSettingsRow).where(CoverageCheckSettingsRow.tenant_id == tenant_id)
        )
        if row is None:
            return None
        body = cast(Mapping[str, Any], row.body)
        default = EligibilitySettings(tenant_id=tenant_id)

        def number(key: str, fallback: int) -> int:
            value = body.get(key)
            return int(value) if isinstance(value, int) else fallback

        def flag(key: str, fallback: bool) -> bool:
            value = body.get(key)
            return value if isinstance(value, bool) else fallback

        return replace(
            default,
            threshold=number("threshold", default.threshold),
            freshness_hours=number("freshness_hours", default.freshness_hours),
            daily_cap=number("daily_cap", default.daily_cap),
            days_before=number("days_before", default.days_before),
            monthly=flag("monthly", default.monthly),
            on_policy_change=flag("on_policy_change", default.on_policy_change),
            check_other_policy=flag("check_other_policy", default.check_other_policy),
            service_types=clean_service_types(
                [str(x) for x in cast(list[Any], body.get("service_types") or [])]
            ),
            max_attempts=number("max_attempts", default.max_attempts),
            required_questions=_questions(body.get("required_questions"))
            or default.required_questions,
            service_type_map=_pairs(body.get("service_type_map")) or default.service_type_map,
            note_keywords=_pairs(body.get("note_keywords")) or default.note_keywords,
            code_categories=tuple(
                (str(k), str(v))
                for k, v in cast(Mapping[str, Any], body.get("code_categories") or {}).items()
            ),
            note_rules=_note_rules(body.get("note_rules")),
            submitter_id=str(body.get("submitter_id") or ""),
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_settings(self, settings: EligibilitySettings) -> None:
        body = {
            "threshold": settings.threshold,
            "freshness_hours": settings.freshness_hours,
            "daily_cap": settings.daily_cap,
            "days_before": settings.days_before,
            "monthly": settings.monthly,
            "on_policy_change": settings.on_policy_change,
            "check_other_policy": settings.check_other_policy,
            "service_types": list(settings.service_types),
            "max_attempts": settings.max_attempts,
            "required_questions": list(settings.required_questions),
            "service_type_map": {k: list(v) for k, v in settings.service_type_map},
            "note_keywords": {k: list(v) for k, v in settings.note_keywords},
            "code_categories": dict(settings.code_categories),
            "note_rules": [{"flag": r.flag, "pattern": r.pattern} for r in settings.note_rules],
            "submitter_id": settings.submitter_id,
        }
        statement = pg_insert(CoverageCheckSettingsRow).values(
            tenant_id=settings.tenant_id,
            body=body,
            updated_at=settings.updated_at,
            updated_by=settings.updated_by,
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[CoverageCheckSettingsRow.tenant_id],
                set_={
                    "body": statement.excluded.body,
                    "updated_at": statement.excluded.updated_at,
                    "updated_by": statement.excluded.updated_by,
                },
            )
        )

    async def count(
        self, tenant_id: UUID, day: date, payer_id: str, kind: UsageKind, outcome: str, n: int
    ) -> None:
        statement = pg_insert(CoverageCheckUsageRow).values(
            tenant_id=tenant_id, day=day, payer_id=payer_id, kind=kind, outcome=outcome, count=n
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[
                    CoverageCheckUsageRow.tenant_id,
                    CoverageCheckUsageRow.day,
                    CoverageCheckUsageRow.payer_id,
                    CoverageCheckUsageRow.kind,
                    CoverageCheckUsageRow.outcome,
                ],
                set_={"count": CoverageCheckUsageRow.count + statement.excluded.count},
            )
        )

    async def calls_on(self, tenant_id: UUID, day: date) -> int:
        total = await self._session.scalar(
            select(func.coalesce(func.sum(CoverageCheckUsageRow.count), 0)).where(
                CoverageCheckUsageRow.tenant_id == tenant_id,
                CoverageCheckUsageRow.day == day,
                CoverageCheckUsageRow.kind == "provider_call",
            )
        )
        return int(total or 0)

    async def usage(self, tenant_id: UUID, since: date, until: date) -> builtins.list[UsageRow]:
        rows = await self._session.scalars(
            select(CoverageCheckUsageRow)
            .where(
                CoverageCheckUsageRow.tenant_id == tenant_id,
                CoverageCheckUsageRow.day >= since,
                CoverageCheckUsageRow.day <= until,
            )
            .order_by(
                CoverageCheckUsageRow.day,
                CoverageCheckUsageRow.payer_id,
                CoverageCheckUsageRow.kind,
                CoverageCheckUsageRow.outcome,
            )
        )
        return [
            UsageRow(
                day=row.day,
                payer_id=row.payer_id,
                kind="check_started" if row.kind == "check_started" else "provider_call",
                outcome=row.outcome,
                count=row.count,
            )
            for row in rows
        ]
