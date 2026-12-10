"""A person's policies, eligibility results and authorizations in the tenant's database.

The authorizations and their log moved from Intake's store in wave 1, step 6. Their sealed
values are still bound to "intake_authorizations" and "intake_authorization_log", where
rows were first written, so every row written before the move opens as before. Policies
and results are new and are bound to their own tables.
"""

from __future__ import annotations

import builtins
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from datetime import date
from typing import Any, TypedDict, cast
from uuid import UUID

from sqlalchemy import ColumnElement, delete, func, insert, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.coverage.domain.authorizations import (
    AUTH_CHANNELS,
    AUTH_STATUSES,
    PERIODS,
    AuthChannel,
    AuthLine,
    AuthLogLine,
    AuthOrder,
    Authorization,
    AuthStatus,
    AuthUse,
    Period,
    auth_kind,
    auth_source,
    log_action,
    log_channel,
)
from connect.modules.coverage.domain.eligibility import (
    EligibilityResult,
    ResultSource,
    ResultStatus,
)
from connect.modules.coverage.domain.policies import (
    Benefits,
    Employer,
    Policy,
    PolicySource,
    Subscriber,
    identifier_key,
)
from connect.modules.coverage.infrastructure.models import (
    CoverageAuthLineRow,
    CoverageAuthLogRow,
    CoverageAuthOrderRow,
    CoverageAuthorizationRow,
    CoverageAuthUseRow,
    CoveragePolicyRow,
    CoverageResultRow,
)
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import FieldCipher, place

# Where the authorizations' sealed values were first written. Kept so that rows sealed
# before the tables were renamed still open.
_AUTH_SEALED_AT = "intake_authorizations"
_LOG_SEALED_AT = "intake_authorization_log"
_MEMBER = b"coverage.member"

_AUTH_STATUS: dict[str, AuthStatus] = {status: status for status in AUTH_STATUSES}
_AUTH_CHANNEL: dict[str, AuthChannel] = {channel: channel for channel in AUTH_CHANNELS}
_PERIOD: dict[str, Period] = {period: period for period in PERIODS}


def _policy_source(value: str) -> PolicySource:
    if value == "intake":
        return "intake"
    if value == "legacy":
        return "legacy"
    return "person"


def _result_source(value: str) -> ResultSource:
    if value == "phone":
        return "phone"
    if value == "legacy":
        return "legacy"
    if value == "manual":
        return "manual"
    return "payer"


def _result_status(value: str) -> ResultStatus:
    return "active" if value == "active" else "inactive"


class _Sealed:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _cipher(self) -> FieldCipher:
        return await field_cipher(self._session)


# ---- policies ----------------------------------------------------------------------------


def _policy(row: CoveragePolicyRow, data: Mapping[str, Any]) -> Policy:
    subscriber = cast(Mapping[str, Any], data.get("subscriber") or {})
    employer = cast(Mapping[str, Any], data.get("employer") or {})
    benefits = cast(Mapping[str, Any], data.get("benefits") or {})
    known = Benefits.__dataclass_fields__
    return Policy(
        id=row.id,
        tenant_id=row.tenant_id,
        contact_id=row.contact_id,
        level=row.level,
        created_at=row.created_at,
        updated_at=row.updated_at,
        payer_id=row.payer_id,
        payer_name=str(data.get("payer_name") or ""),
        member_id=str(data.get("member_id") or ""),
        group_number=str(data.get("group_number") or ""),
        plan_name=str(data.get("plan_name") or ""),
        plan_type=str(data.get("plan_type") or ""),
        plan_number=str(data.get("plan_number") or ""),
        relationship=row.relationship,
        subscriber_contact_id=row.subscriber_contact_id,
        subscriber=Subscriber(
            **{k: str(subscriber.get(k) or "") for k in Subscriber.__dataclass_fields__}
        ),
        employer=Employer(**{k: str(employer.get(k) or "") for k in Employer.__dataclass_fields__}),
        starts=row.starts,
        ends=row.ends,
        benefits=Benefits(**{k: v for k, v in benefits.items() if k in known}),
        notes=str(data.get("notes") or ""),
        active=row.active,
        source=_policy_source(row.source),
        legacy_id=row.legacy_id,
        created_by=row.created_by,
        updated_by=row.updated_by,
    )


def _policy_values(policy: Policy, cipher: FieldCipher) -> dict[str, Any]:
    details = {
        "payer_name": policy.payer_name,
        "member_id": policy.member_id,
        "group_number": policy.group_number,
        "plan_name": policy.plan_name,
        "plan_type": policy.plan_type,
        "plan_number": policy.plan_number,
        "subscriber": asdict(policy.subscriber),
        "employer": asdict(policy.employer),
        "benefits": asdict(policy.benefits),
        "notes": policy.notes,
    }
    member = identifier_key(policy.member_id)
    return {
        "tenant_id": policy.tenant_id,
        "contact_id": policy.contact_id,
        "level": policy.level,
        "payer_id": policy.payer_id,
        "relationship": policy.relationship,
        "subscriber_contact_id": policy.subscriber_contact_id,
        "starts": policy.starts,
        "ends": policy.ends,
        "active": policy.active,
        "member_hash": cipher.lookup(member, _MEMBER) if member else None,
        "details_sealed": cipher.seal(
            json.dumps(details), place("coverage_policies", "details", policy.id)
        ),
        "source": policy.source,
        "legacy_id": policy.legacy_id,
        "updated_at": policy.updated_at,
        "updated_by": policy.updated_by,
    }


class SqlPolicyStore(_Sealed):
    async def _read(self, rows: Sequence[CoveragePolicyRow]) -> builtins.list[Policy]:
        cipher = await self._cipher()
        found: list[Policy] = []
        for row in rows:
            raw = cipher.open(
                bytes(row.details_sealed), place("coverage_policies", "details", row.id)
            )
            found.append(_policy(row, cast(Mapping[str, Any], json.loads(raw))))
        return found

    async def get(self, tenant_id: UUID, policy_id: UUID) -> Policy | None:
        row = await self._session.scalar(
            select(CoveragePolicyRow)
            .where(CoveragePolicyRow.id == policy_id, CoveragePolicyRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return (await self._read([row]))[0] if row is not None else None

    async def of_contact(
        self, tenant_id: UUID, contact_id: UUID, *, include_inactive: bool = False
    ) -> builtins.list[Policy]:
        where: list[ColumnElement[bool]] = [
            CoveragePolicyRow.tenant_id == tenant_id,
            CoveragePolicyRow.contact_id == contact_id,
        ]
        if not include_inactive:
            where.append(CoveragePolicyRow.active.is_(True))
        rows = await self._session.scalars(
            select(CoveragePolicyRow)
            .where(*where)
            .order_by(CoveragePolicyRow.created_at, CoveragePolicyRow.id)
            .execution_options(populate_existing=True)
        )
        return await self._read(list(rows))

    async def page(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID | None = None,
        member_id: str = "",
        payer_id: str = "",
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Policy], int]:
        where: list[ColumnElement[bool]] = [CoveragePolicyRow.tenant_id == tenant_id]
        if contact_id is not None:
            where.append(CoveragePolicyRow.contact_id == contact_id)
        if payer_id:
            where.append(CoveragePolicyRow.payer_id == payer_id)
        if member_id:
            cipher = await self._cipher()
            where.append(CoveragePolicyRow.member_hash.in_(cipher.lookups(member_id, _MEMBER)))
        if not include_inactive:
            where.append(CoveragePolicyRow.active.is_(True))
        total = await self._session.scalar(
            select(func.count()).select_from(CoveragePolicyRow).where(*where)
        )
        rows = await self._session.scalars(
            select(CoveragePolicyRow)
            .where(*where)
            .order_by(CoveragePolicyRow.created_at.desc(), CoveragePolicyRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return await self._read(list(rows)), int(total or 0)

    async def ending(
        self,
        tenant_id: UUID,
        *,
        since: str,
        until: str,
        payer_id: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Policy], int]:
        where: list[ColumnElement[bool]] = [
            CoveragePolicyRow.tenant_id == tenant_id,
            CoveragePolicyRow.active.is_(True),
            CoveragePolicyRow.ends != "",
            CoveragePolicyRow.ends >= since,
            CoveragePolicyRow.ends <= until,
        ]
        if payer_id:
            where.append(CoveragePolicyRow.payer_id == payer_id)
        total = await self._session.scalar(
            select(func.count()).select_from(CoveragePolicyRow).where(*where)
        )
        rows = await self._session.scalars(
            select(CoveragePolicyRow)
            .where(*where)
            .order_by(CoveragePolicyRow.ends, CoveragePolicyRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return await self._read(list(rows)), int(total or 0)

    async def with_member(self, tenant_id: UUID, member_id: str) -> builtins.list[UUID]:
        cipher = await self._cipher()
        found = await self._session.scalars(
            select(CoveragePolicyRow.contact_id)
            .where(
                CoveragePolicyRow.tenant_id == tenant_id,
                CoveragePolicyRow.active.is_(True),
                CoveragePolicyRow.member_hash.in_(cipher.lookups(member_id, _MEMBER)),
            )
            .distinct()
            .limit(25)
        )
        return list(found)

    async def add(self, policy: Policy) -> None:
        values = _policy_values(policy, await self._cipher())
        await self._session.execute(
            insert(CoveragePolicyRow).values(
                id=policy.id, created_at=policy.created_at, created_by=policy.created_by, **values
            )
        )

    async def save(self, policy: Policy) -> None:
        await self._session.execute(
            update(CoveragePolicyRow)
            .where(
                CoveragePolicyRow.id == policy.id, CoveragePolicyRow.tenant_id == policy.tenant_id
            )
            .values(**_policy_values(policy, await self._cipher()))
        )

    async def repoint(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        await self._session.execute(
            update(CoveragePolicyRow)
            .where(
                CoveragePolicyRow.tenant_id == tenant_id, CoveragePolicyRow.contact_id == from_id
            )
            .values(contact_id=to_id)
        )
        await self._session.execute(
            update(CoveragePolicyRow)
            .where(
                CoveragePolicyRow.tenant_id == tenant_id,
                CoveragePolicyRow.subscriber_contact_id == from_id,
            )
            .values(subscriber_contact_id=to_id)
        )


# ---- eligibility results -----------------------------------------------------------------


def _result(row: CoverageResultRow, data: Mapping[str, Any]) -> EligibilityResult:
    return EligibilityResult(
        id=row.id,
        tenant_id=row.tenant_id,
        payer_id=row.payer_id,
        checked_at=row.checked_at,
        source=_result_source(row.source),
        status=_result_status(row.status),
        contact_id=row.contact_id,
        policy_id=row.policy_id,
        asked_for_type=row.asked_for_type,
        asked_for_id=row.asked_for_id,
        covered=row.covered,
        in_network=row.in_network,
        copay_cents=row.copay_cents,
        coinsurance_percent=row.coinsurance_percent,
        deductible_remaining_cents=row.deductible_remaining_cents,
        out_of_pocket_remaining_cents=row.out_of_pocket_remaining_cents,
        plan_name=row.plan_name,
        reference=row.reference,
        raw=str(data.get("raw") or ""),
        recorded_by=row.recorded_by,
        recorded_at=row.recorded_at,
        spoke_to=str(data.get("spoke_to") or ""),
        call_reference=row.call_reference,
        call_date=row.call_date,
        voided=row.voided,
        legacy_id=row.legacy_id,
        check_id=row.check_id,
    )


class SqlResultStore(_Sealed):
    async def _read(self, rows: Sequence[CoverageResultRow]) -> builtins.list[EligibilityResult]:
        cipher = await self._cipher()
        found: list[EligibilityResult] = []
        for row in rows:
            data: Mapping[str, Any] = {}
            if row.details_sealed is not None:
                raw = cipher.open(
                    bytes(row.details_sealed),
                    place("coverage_eligibility_results", "details", row.id),
                )
                data = cast(Mapping[str, Any], json.loads(raw))
            found.append(_result(row, data))
        return found

    async def get(self, tenant_id: UUID, result_id: UUID) -> EligibilityResult | None:
        found = await self.get_many(tenant_id, [result_id])
        return found[0] if found else None

    async def get_many(
        self, tenant_id: UUID, result_ids: Sequence[UUID]
    ) -> builtins.list[EligibilityResult]:
        if not result_ids:
            return []
        rows = await self._session.scalars(
            select(CoverageResultRow)
            .where(CoverageResultRow.tenant_id == tenant_id, CoverageResultRow.id.in_(result_ids))
            .execution_options(populate_existing=True)
        )
        return await self._read(list(rows))

    async def page(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID | None = None,
        policy_id: UUID | None = None,
        include_voided: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[EligibilityResult], int]:
        where: list[ColumnElement[bool]] = [CoverageResultRow.tenant_id == tenant_id]
        if contact_id is not None:
            where.append(CoverageResultRow.contact_id == contact_id)
        if policy_id is not None:
            where.append(CoverageResultRow.policy_id == policy_id)
        if not include_voided:
            where.append(CoverageResultRow.voided.is_(False))
        total = await self._session.scalar(
            select(func.count()).select_from(CoverageResultRow).where(*where)
        )
        rows = await self._session.scalars(
            select(CoverageResultRow)
            .where(*where)
            .order_by(CoverageResultRow.checked_at.desc(), CoverageResultRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return await self._read(list(rows)), int(total or 0)

    async def add(self, result: EligibilityResult) -> None:
        sealed: bytes | None = None
        details = {k: v for k, v in (("raw", result.raw), ("spoke_to", result.spoke_to)) if v}
        if details:
            cipher = await self._cipher()
            sealed = cipher.seal(
                json.dumps(details), place("coverage_eligibility_results", "details", result.id)
            )
        await self._session.execute(
            insert(CoverageResultRow).values(
                id=result.id,
                tenant_id=result.tenant_id,
                payer_id=result.payer_id,
                checked_at=result.checked_at,
                source=result.source,
                status=result.status,
                contact_id=result.contact_id,
                policy_id=result.policy_id,
                asked_for_type=result.asked_for_type,
                asked_for_id=result.asked_for_id,
                covered=result.covered,
                in_network=result.in_network,
                copay_cents=result.copay_cents,
                coinsurance_percent=result.coinsurance_percent,
                deductible_remaining_cents=result.deductible_remaining_cents,
                out_of_pocket_remaining_cents=result.out_of_pocket_remaining_cents,
                plan_name=result.plan_name,
                reference=result.reference,
                call_reference=result.call_reference,
                call_date=result.call_date,
                recorded_by=result.recorded_by,
                recorded_at=result.recorded_at,
                details_sealed=sealed,
                voided=result.voided,
                legacy_id=result.legacy_id,
                check_id=result.check_id,
            )
        )

    async def void(self, tenant_id: UUID, result_id: UUID) -> None:
        await self._session.execute(
            update(CoverageResultRow)
            .where(CoverageResultRow.id == result_id, CoverageResultRow.tenant_id == tenant_id)
            .values(voided=True)
        )

    async def repoint(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        await self._session.execute(
            update(CoverageResultRow)
            .where(
                CoverageResultRow.tenant_id == tenant_id, CoverageResultRow.contact_id == from_id
            )
            .values(contact_id=to_id)
        )


# ---- authorizations -----------------------------------------------------------------------


def _line(row: CoverageAuthLineRow) -> AuthLine:
    return AuthLine(
        id=row.id,
        tenant_id=row.tenant_id,
        authorization_id=row.authorization_id,
        hcpcs=row.hcpcs,
        units_approved=row.units_approved,
        units_used=row.units_used,
        carried_from=row.carried_from,
        source=auth_source(row.source),
        legacy_id=row.legacy_id,
        period=_PERIOD.get(row.period, ""),
        units_per_period=row.units_per_period,
    )


def _uuid_or_none(value: object) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


class SqlAuthorizationStore(_Sealed):
    async def _authorization(self, row: CoverageAuthorizationRow) -> Authorization:
        words: dict[str, Any] = {}
        if row.words_sealed is not None:
            cipher = await self._cipher()
            words = json.loads(
                cipher.open(bytes(row.words_sealed), place(_AUTH_SEALED_AT, "words", row.id))
            )
        return Authorization(
            id=row.id,
            tenant_id=row.tenant_id,
            case_id=row.case_id,
            order_id=row.order_id,
            kind=auth_kind(row.kind),
            payer_id=row.payer_id,
            payer_name=row.payer_name,
            channel=_AUTH_CHANNEL.get(row.channel, "portal"),
            status=_AUTH_STATUS.get(row.status, "cancelled"),
            created_at=row.created_at,
            updated_at=row.updated_at,
            linked_to=row.linked_to,
            reference=row.reference,
            number=row.number,
            submitted_at=row.submitted_at,
            decided_on=row.decided_on,
            starts=row.starts,
            ends=row.ends,
            units=row.units,
            appeal_by=row.appeal_by,
            checks=row.checks,
            next_check=row.next_check,
            asked_doctor_at=row.asked_doctor_at,
            reply_filed=row.reply_filed,
            denial_reason=str(words.get("denial_reason", "")),
            asked_for=str(words.get("asked_for", "")),
            clinical=str(words.get("clinical", "")),
            source=auth_source(row.source),
            legacy_id=row.legacy_id,
            superseded_by=row.superseded_by,
            assignee_id=_uuid_or_none(words.get("assignee_id")),
            services=str(words.get("services", "")),
            authorized_by=str(words.get("authorized_by", "")),
            comments=str(words.get("comments", "")),
        )

    async def _many(self, where: Sequence[ColumnElement[bool]]) -> builtins.list[Authorization]:
        rows = await self._session.scalars(
            select(CoverageAuthorizationRow)
            .where(*where)
            .order_by(CoverageAuthorizationRow.created_at, CoverageAuthorizationRow.id)
            .execution_options(populate_existing=True)
        )
        return [await self._authorization(row) for row in rows]

    async def get(self, tenant_id: UUID, authorization_id: UUID) -> Authorization | None:
        found = await self._many(
            [
                CoverageAuthorizationRow.tenant_id == tenant_id,
                CoverageAuthorizationRow.id == authorization_id,
            ]
        )
        return found[0] if found else None

    async def for_case(self, tenant_id: UUID, case_id: UUID) -> builtins.list[Authorization]:
        return await self._many(
            [
                CoverageAuthorizationRow.tenant_id == tenant_id,
                CoverageAuthorizationRow.case_id == case_id,
            ]
        )

    async def page(
        self,
        tenant_id: UUID,
        *,
        order_id: UUID | None = None,
        status: str = "",
        number: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Authorization], int]:
        where: list[ColumnElement[bool]] = [CoverageAuthorizationRow.tenant_id == tenant_id]
        if order_id is not None:
            linked = select(CoverageAuthOrderRow.authorization_id).where(
                CoverageAuthOrderRow.tenant_id == tenant_id,
                CoverageAuthOrderRow.order_id == order_id,
            )
            where.append(
                or_(
                    CoverageAuthorizationRow.order_id == order_id,
                    CoverageAuthorizationRow.id.in_(linked),
                )
            )
        if status:
            where.append(CoverageAuthorizationRow.status == status)
        if number:
            where.append(
                or_(
                    CoverageAuthorizationRow.number == number,
                    CoverageAuthorizationRow.reference == number,
                )
            )
        total = await self._session.scalar(
            select(func.count()).select_from(CoverageAuthorizationRow).where(*where)
        )
        rows = await self._session.scalars(
            select(CoverageAuthorizationRow)
            .where(*where)
            .order_by(CoverageAuthorizationRow.created_at.desc(), CoverageAuthorizationRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [await self._authorization(row) for row in rows], int(total or 0)

    async def approved(self, tenant_id: UUID) -> builtins.list[Authorization]:
        return await self._many(
            [
                CoverageAuthorizationRow.tenant_id == tenant_id,
                CoverageAuthorizationRow.status == "approved",
                CoverageAuthorizationRow.ends != "",
            ]
        )

    async def save(self, authorization: Authorization) -> None:
        sealed: bytes | None = None
        words = {
            key: value
            for key, value in (
                ("denial_reason", authorization.denial_reason),
                ("asked_for", authorization.asked_for),
                ("clinical", authorization.clinical),
                ("assignee_id", str(authorization.assignee_id or "")),
                ("services", authorization.services),
                ("authorized_by", authorization.authorized_by),
                ("comments", authorization.comments),
            )
            if value
        }
        if words:
            cipher = await self._cipher()
            sealed = cipher.seal(
                json.dumps(words), place(_AUTH_SEALED_AT, "words", authorization.id)
            )
        values: dict[str, Any] = {
            "kind": authorization.kind,
            "linked_to": authorization.linked_to,
            "payer_id": authorization.payer_id,
            "payer_name": authorization.payer_name,
            "channel": authorization.channel,
            "status": authorization.status,
            "reference": authorization.reference,
            "number": authorization.number,
            "submitted_at": authorization.submitted_at,
            "decided_on": authorization.decided_on,
            "starts": authorization.starts,
            "ends": authorization.ends,
            "units": authorization.units,
            "appeal_by": authorization.appeal_by,
            "checks": authorization.checks,
            "next_check": authorization.next_check,
            "asked_doctor_at": authorization.asked_doctor_at,
            "reply_filed": authorization.reply_filed,
            "words_sealed": sealed,
            "updated_at": authorization.updated_at,
            "superseded_by": authorization.superseded_by,
        }
        await self._session.execute(
            pg_insert(CoverageAuthorizationRow)
            .values(
                id=authorization.id,
                tenant_id=authorization.tenant_id,
                case_id=authorization.case_id,
                order_id=authorization.order_id,
                created_at=authorization.created_at,
                source=authorization.source,
                legacy_id=authorization.legacy_id,
                **values,
            )
            .on_conflict_do_update(index_elements=["id"], set_=values)
        )

    async def lines(self, tenant_id: UUID, authorization_id: UUID) -> builtins.list[AuthLine]:
        rows = await self._session.scalars(
            select(CoverageAuthLineRow)
            .where(
                CoverageAuthLineRow.tenant_id == tenant_id,
                CoverageAuthLineRow.authorization_id == authorization_id,
            )
            .order_by(CoverageAuthLineRow.hcpcs)
            .execution_options(populate_existing=True)
        )
        return [_line(row) for row in rows]

    async def save_lines(
        self, tenant_id: UUID, authorization_id: UUID, lines: Sequence[AuthLine]
    ) -> None:
        keep = [line.id for line in lines]
        await self._session.execute(
            delete(CoverageAuthLineRow).where(
                CoverageAuthLineRow.tenant_id == tenant_id,
                CoverageAuthLineRow.authorization_id == authorization_id,
                CoverageAuthLineRow.id.not_in(keep) if keep else CoverageAuthLineRow.id.isnot(None),
            )
        )
        for line in lines:
            values = {
                "hcpcs": line.hcpcs,
                "units_approved": line.units_approved,
                "units_used": line.units_used,
                "carried_from": line.carried_from,
                "period": line.period,
                "units_per_period": line.units_per_period,
            }
            await self._session.execute(
                pg_insert(CoverageAuthLineRow)
                .values(
                    id=line.id,
                    tenant_id=tenant_id,
                    authorization_id=authorization_id,
                    source=line.source,
                    legacy_id=line.legacy_id,
                    **values,
                )
                .on_conflict_do_update(index_elements=["id"], set_=values)
            )

    async def lock_line(self, tenant_id: UUID, line_id: UUID) -> AuthLine | None:
        row = await self._session.scalar(
            select(CoverageAuthLineRow)
            .where(CoverageAuthLineRow.tenant_id == tenant_id, CoverageAuthLineRow.id == line_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _line(row) if row is not None else None

    async def save_line(self, line: AuthLine) -> None:
        await self._session.execute(
            update(CoverageAuthLineRow)
            .where(
                CoverageAuthLineRow.tenant_id == line.tenant_id, CoverageAuthLineRow.id == line.id
            )
            .values(units_approved=line.units_approved, units_used=line.units_used)
        )

    async def add_log(self, line: AuthLogLine) -> None:
        sealed: bytes | None = None
        if line.note:
            cipher = await self._cipher()
            sealed = cipher.seal(line.note, place(_LOG_SEALED_AT, "note", line.id))
        await self._session.execute(
            insert(CoverageAuthLogRow).values(
                id=line.id,
                tenant_id=line.tenant_id,
                case_id=line.case_id,
                authorization_id=line.authorization_id,
                at=line.at,
                channel=line.channel,
                action=line.action,
                result=line.result,
                status=line.status or "",
                reference=line.reference,
                contact=line.contact,
                by_user=line.by,
                note_sealed=sealed,
                source="person" if line.by is not None else "intake",
                details=_log_details(line),
            )
        )

    async def _log(self, where: Sequence[ColumnElement[bool]]) -> builtins.list[AuthLogLine]:
        rows = await self._session.scalars(
            select(CoverageAuthLogRow)
            .where(*where)
            .order_by(CoverageAuthLogRow.at.desc(), CoverageAuthLogRow.id)
            .limit(500)
            .execution_options(populate_existing=True)
        )
        found: list[AuthLogLine] = []
        for row in rows:
            note = ""
            if row.note_sealed is not None:
                cipher = await self._cipher()
                note = cipher.open(bytes(row.note_sealed), place(_LOG_SEALED_AT, "note", row.id))
            found.append(
                AuthLogLine(
                    id=row.id,
                    tenant_id=row.tenant_id,
                    case_id=row.case_id,
                    authorization_id=row.authorization_id,
                    at=row.at,
                    channel=log_channel(row.channel),
                    action=log_action(row.action),
                    result=row.result,
                    status=_AUTH_STATUS.get(row.status),
                    reference=row.reference,
                    contact=row.contact,
                    by=row.by_user,
                    note=note,
                    **_details_of(row.details),
                )
            )
        return found

    async def log_for_case(self, tenant_id: UUID, case_id: UUID) -> builtins.list[AuthLogLine]:
        return await self._log(
            [CoverageAuthLogRow.tenant_id == tenant_id, CoverageAuthLogRow.case_id == case_id]
        )

    async def log_of(self, tenant_id: UUID, authorization_id: UUID) -> builtins.list[AuthLogLine]:
        return await self._log(
            [
                CoverageAuthLogRow.tenant_id == tenant_id,
                CoverageAuthLogRow.authorization_id == authorization_id,
            ]
        )

    async def orders(self, tenant_id: UUID, authorization_id: UUID) -> builtins.list[AuthOrder]:
        rows = await self._session.scalars(
            select(CoverageAuthOrderRow)
            .where(
                CoverageAuthOrderRow.tenant_id == tenant_id,
                CoverageAuthOrderRow.authorization_id == authorization_id,
            )
            .order_by(CoverageAuthOrderRow.linked_at, CoverageAuthOrderRow.order_id)
            .execution_options(populate_existing=True)
        )
        return [
            AuthOrder(
                tenant_id=row.tenant_id,
                authorization_id=row.authorization_id,
                order_id=row.order_id,
                how="carried" if row.how == "carried" else "linked",
                linked_at=row.linked_at,
                linked_by=row.linked_by,
            )
            for row in rows
        ]

    async def link_order(self, link: AuthOrder) -> None:
        await self._session.execute(
            pg_insert(CoverageAuthOrderRow)
            .values(
                tenant_id=link.tenant_id,
                authorization_id=link.authorization_id,
                order_id=link.order_id,
                how=link.how,
                linked_at=link.linked_at,
                linked_by=link.linked_by,
            )
            .on_conflict_do_nothing()
        )

    async def unlink_order(self, tenant_id: UUID, authorization_id: UUID, order_id: UUID) -> None:
        await self._session.execute(
            delete(CoverageAuthOrderRow).where(
                CoverageAuthOrderRow.tenant_id == tenant_id,
                CoverageAuthOrderRow.authorization_id == authorization_id,
                CoverageAuthOrderRow.order_id == order_id,
            )
        )

    async def uses(self, tenant_id: UUID, authorization_id: UUID) -> builtins.list[AuthUse]:
        rows = await self._session.scalars(
            select(CoverageAuthUseRow)
            .where(
                CoverageAuthUseRow.tenant_id == tenant_id,
                CoverageAuthUseRow.authorization_id == authorization_id,
            )
            .order_by(CoverageAuthUseRow.at, CoverageAuthUseRow.id)
        )
        return [
            AuthUse(
                id=row.id,
                tenant_id=row.tenant_id,
                authorization_id=row.authorization_id,
                line_id=row.line_id,
                hcpcs=row.hcpcs,
                units=row.units,
                at=row.at,
                by=row.by_user,
                order_id=row.order_id,
                service_date=row.service_date.isoformat() if row.service_date else "",
            )
            for row in rows
        ]

    async def add_use(self, use: AuthUse) -> None:
        await self._session.execute(
            insert(CoverageAuthUseRow).values(
                id=use.id,
                tenant_id=use.tenant_id,
                authorization_id=use.authorization_id,
                line_id=use.line_id,
                hcpcs=use.hcpcs,
                units=use.units,
                order_id=use.order_id,
                service_date=date.fromisoformat(use.service_date) if use.service_date else None,
                at=use.at,
                by_user=use.by,
            )
        )


def _log_details(line: AuthLogLine) -> dict[str, object]:
    """The log line's details as stored: only the parts it has."""
    found: dict[str, object] = {}
    if line.portal:
        found["portal"] = line.portal
    if line.units_requested:
        found["units_requested"] = line.units_requested
    if line.documents:
        found["documents"] = list(line.documents)
    if line.document_pages and len(line.document_pages) == len(line.documents):
        found["document_pages"] = list(line.document_pages)
    if line.callback_on:
        found["callback_on"] = line.callback_on
    return found


class _Details(TypedDict, total=False):
    portal: str
    units_requested: str
    documents: tuple[str, ...]
    document_pages: tuple[int, ...]
    callback_on: str


def _details_of(raw: object) -> _Details:
    """A stored line's details, read back. Anything unexpected is left out."""
    found: _Details = {}
    if not isinstance(raw, dict):
        return found
    data = cast(dict[str, object], raw)
    portal, units, callback = (data.get(k) for k in ("portal", "units_requested", "callback_on"))
    if isinstance(portal, str) and portal:
        found["portal"] = portal
    if isinstance(units, str) and units:
        found["units_requested"] = units
    if isinstance(callback, str) and callback:
        found["callback_on"] = callback
    documents = data.get("documents")
    if isinstance(documents, list):
        found["documents"] = tuple(
            str(d) for d in cast(list[object], documents) if isinstance(d, str)
        )
    pages = data.get("document_pages")
    if isinstance(pages, list):
        counted = tuple(
            p for p in cast(list[object], pages) if isinstance(p, int) and not isinstance(p, bool)
        )
        if len(counted) == len(found.get("documents", ())):
            found["document_pages"] = counted
    return found
