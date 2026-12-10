"""The professionals' portal tables on a tenant's session. Rate limits and fingerprints are
the patient portal's own (`portal_sign_in_events`), so a phone or email has one count."""

from __future__ import annotations

import builtins
import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.portal.domain.pros import (
    Activity,
    ChallengePurpose,
    Member,
    ProChallenge,
    ProfileRequest,
    ProKind,
    ProRequestStatus,
    ProSession,
    ProSettings,
    Share,
    SignRequest,
    SignStatus,
)
from connect.modules.portal.domain.sign_in import Counts, Outcome
from connect.modules.portal.infrastructure.pro_models import (
    ProActivityRow,
    ProChallengeRow,
    ProMemberRow,
    ProProfileRequestRow,
    ProSessionRow,
    ProSettingsRow,
    ProShareRow,
    ProSignRequestRow,
)
from connect.modules.portal.infrastructure.repository import SqlPortalStore
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place

_MEMBERS = "pro_members"
_PROFILE = "pro_profile_requests"


def _copy(row: Any, values: dict[str, Any]) -> None:
    for name, value in values.items():
        setattr(row, name, value)


def _challenge(row: ProChallengeRow) -> ProChallenge:
    return ProChallenge(
        id=row.id,
        tenant_id=row.tenant_id,
        purpose=cast(ChallengePurpose, row.purpose),
        address_kind=row.address_kind,
        address_lookup=bytes(row.address_lookup),
        code_hash=bytes(row.code_hash),
        created_at=row.created_at,
        expires_at=row.expires_at,
        sent_at=row.sent_at,
        member_id=row.member_id,
        send_count=row.send_count,
        tries=row.tries,
        used_at=row.used_at,
        link_id=row.link_id,
    )


def _session_of(row: ProSessionRow) -> ProSession:
    return ProSession(
        id=row.id,
        tenant_id=row.tenant_id,
        member_id=row.member_id,
        token_hash=bytes(row.token_hash),
        created_at=row.created_at,
        last_seen_at=row.last_seen_at,
        expires_at=row.expires_at,
        directory_key=row.directory_key,
        ended_at=row.ended_at,
    )


def _sign_values(request: SignRequest) -> dict[str, Any]:
    return {
        "tenant_id": request.tenant_id,
        "doctor_id": request.doctor_id,
        "order_id": request.order_id,
        "paper_id": request.paper_id,
        "document_id": request.document_id,
        "status": request.status,
        "sent_at": request.sent_at,
        "sent_by": request.sent_by,
        "note": request.note,
        "decided_at": request.decided_at,
        "signed_by_member": request.signed_by_member,
        "signed_document_id": request.signed_document_id,
        "reason": request.reason,
        "work_item_id": request.work_item_id,
    }


def _sign(row: ProSignRequestRow) -> SignRequest:
    return SignRequest(
        id=row.id,
        tenant_id=row.tenant_id,
        doctor_id=row.doctor_id,
        order_id=row.order_id,
        paper_id=row.paper_id,
        document_id=row.document_id,
        status=cast(SignStatus, row.status),
        sent_at=row.sent_at,
        sent_by=row.sent_by,
        note=row.note,
        decided_at=row.decided_at,
        signed_by_member=row.signed_by_member,
        signed_document_id=row.signed_document_id,
        reason=row.reason,
        work_item_id=row.work_item_id,
    )


def _share(row: ProShareRow) -> Share:
    return Share(
        id=row.id,
        tenant_id=row.tenant_id,
        place_id=row.place_id,
        order_id=row.order_id,
        shared_at=row.shared_at,
        shared_by=row.shared_by,
        note=row.note,
        withdrawn_at=row.withdrawn_at,
        withdrawn_by=row.withdrawn_by,
    )


class SqlProStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._portal = SqlPortalStore(session)

    # ---- shared with the patient portal --------------------------------------------------

    async def fingerprint(self, tenant_id: UUID, kind: str, value: str) -> bytes:
        return await self._portal.fingerprint(tenant_id, kind, value)

    async def counts(self, tenant_id: UUID, address: bytes, caller: bytes, now: datetime) -> Counts:
        return await self._portal.counts(tenant_id, address, caller, now)

    async def add_event(
        self,
        tenant_id: UUID,
        *,
        address: bytes | None,
        caller: bytes,
        outcome: Outcome,
        at: datetime,
    ) -> None:
        await self._portal.add_event(
            tenant_id, address=address, caller=caller, outcome=outcome, at=at
        )

    # ---- members -----------------------------------------------------------------------

    async def _member(self, row: ProMemberRow) -> Member:
        cipher = await field_cipher(self._session)
        email = (
            cipher.open(bytes(row.email_sealed), place(_MEMBERS, "email", row.id))
            if row.email_sealed
            else ""
        )
        mobile = (
            cipher.open(bytes(row.mobile_sealed), place(_MEMBERS, "mobile", row.id))
            if row.mobile_sealed
            else ""
        )
        return Member(
            id=row.id,
            tenant_id=row.tenant_id,
            kind=cast(ProKind, row.kind),
            directory_id=row.directory_id,
            name=row.name,
            created_at=row.created_at,
            updated_at=row.updated_at,
            email=email,
            mobile=mobile,
            npi=row.npi,
            enabled=row.enabled,
            pin_hash=row.pin_hash,
            pin_set_at=row.pin_set_at,
            pin_failures=row.pin_failures,
            pin_locked_until=row.pin_locked_until,
            last_sign_in_at=row.last_sign_in_at,
            created_by=row.created_by,
            updated_by=row.updated_by,
        )

    async def _write_member(self, row: ProMemberRow, member: Member) -> None:
        cipher = await field_cipher(self._session)
        lookup = self._portal.fingerprint
        _copy(
            row,
            {
                "tenant_id": member.tenant_id,
                "kind": member.kind,
                "directory_id": member.directory_id,
                "name": member.name,
                "email_sealed": (
                    cipher.seal(member.email, place(_MEMBERS, "email", member.id))
                    if member.email
                    else None
                ),
                "email_lookup": (
                    await lookup(member.tenant_id, "email", member.email) if member.email else None
                ),
                "mobile_sealed": (
                    cipher.seal(member.mobile, place(_MEMBERS, "mobile", member.id))
                    if member.mobile
                    else None
                ),
                "mobile_lookup": (
                    await lookup(member.tenant_id, "text", member.mobile) if member.mobile else None
                ),
                "npi": member.npi,
                "enabled": member.enabled,
                "pin_hash": member.pin_hash,
                "pin_set_at": member.pin_set_at,
                "pin_failures": member.pin_failures,
                "pin_locked_until": member.pin_locked_until,
                "last_sign_in_at": member.last_sign_in_at,
                "created_at": member.created_at,
                "updated_at": member.updated_at,
                "created_by": member.created_by,
                "updated_by": member.updated_by,
            },
        )

    async def add_member(self, member: Member) -> None:
        row = ProMemberRow(id=member.id)
        await self._write_member(row, member)
        self._session.add(row)
        await self._session.flush()

    async def save_member(self, member: Member) -> None:
        row = await self._session.get(ProMemberRow, member.id)
        if row is None:
            await self.add_member(member)
            return
        await self._write_member(row, member)
        await self._session.flush()

    async def get_member(self, tenant_id: UUID, member_id: UUID) -> Member | None:
        row = await self._session.scalar(
            select(ProMemberRow).where(
                ProMemberRow.tenant_id == tenant_id, ProMemberRow.id == member_id
            )
        )
        return await self._member(row) if row is not None else None

    async def members_by_address(
        self, tenant_id: UUID, kind: str, lookup: bytes
    ) -> builtins.list[Member]:
        column = ProMemberRow.mobile_lookup if kind == "text" else ProMemberRow.email_lookup
        rows = await self._session.scalars(
            select(ProMemberRow)
            .where(ProMemberRow.tenant_id == tenant_id, column == lookup)
            .order_by(ProMemberRow.created_at)
        )
        return [await self._member(row) for row in rows]

    async def members(
        self,
        tenant_id: UUID,
        *,
        kind: ProKind | None,
        directory_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Member], int]:
        where = [ProMemberRow.tenant_id == tenant_id]
        if kind is not None:
            where.append(ProMemberRow.kind == kind)
        if directory_id is not None:
            where.append(ProMemberRow.directory_id == directory_id)
        total = await self._session.scalar(
            select(func.count()).select_from(ProMemberRow).where(*where)
        )
        rows = await self._session.scalars(
            select(ProMemberRow)
            .where(*where)
            .order_by(ProMemberRow.name, ProMemberRow.id)
            .limit(limit)
            .offset(offset)
        )
        return [await self._member(row) for row in rows], int(total or 0)

    # ---- codes and sessions --------------------------------------------------------------

    async def add_challenge(self, challenge: ProChallenge) -> None:
        self._session.add(
            ProChallengeRow(
                id=challenge.id,
                tenant_id=challenge.tenant_id,
                purpose=challenge.purpose,
                address_kind=challenge.address_kind,
                address_lookup=challenge.address_lookup,
                code_hash=challenge.code_hash,
                member_id=challenge.member_id,
                created_at=challenge.created_at,
                expires_at=challenge.expires_at,
                sent_at=challenge.sent_at,
                send_count=challenge.send_count,
                tries=challenge.tries,
                used_at=challenge.used_at,
                link_id=challenge.link_id,
            )
        )
        await self._session.flush()

    async def get_challenge(self, tenant_id: UUID, challenge_id: UUID) -> ProChallenge | None:
        row = await self._session.scalar(
            select(ProChallengeRow)
            .where(ProChallengeRow.tenant_id == tenant_id, ProChallengeRow.id == challenge_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _challenge(row) if row is not None else None

    async def save_challenge(self, challenge: ProChallenge) -> None:
        row = await self._session.get(ProChallengeRow, challenge.id)
        if row is None:
            await self.add_challenge(challenge)
            return
        _copy(
            row,
            {
                "code_hash": challenge.code_hash,
                "expires_at": challenge.expires_at,
                "sent_at": challenge.sent_at,
                "send_count": challenge.send_count,
                "tries": challenge.tries,
                "used_at": challenge.used_at,
            },
        )
        await self._session.flush()

    async def add_session(self, session: ProSession) -> None:
        self._session.add(
            ProSessionRow(
                id=session.id,
                tenant_id=session.tenant_id,
                member_id=session.member_id,
                token_hash=session.token_hash,
                directory_key=session.directory_key,
                created_at=session.created_at,
                last_seen_at=session.last_seen_at,
                expires_at=session.expires_at,
                ended_at=session.ended_at,
            )
        )
        await self._session.flush()

    async def session_by_token(self, tenant_id: UUID, token_hash: bytes) -> ProSession | None:
        row = await self._session.scalar(
            select(ProSessionRow).where(
                ProSessionRow.tenant_id == tenant_id, ProSessionRow.token_hash == token_hash
            )
        )
        return _session_of(row) if row is not None else None

    async def save_session(self, session: ProSession) -> None:
        row = await self._session.get(ProSessionRow, session.id)
        if row is None:
            await self.add_session(session)
            return
        row.last_seen_at = session.last_seen_at
        row.ended_at = session.ended_at
        await self._session.flush()

    # ---- signatures ----------------------------------------------------------------------

    async def add_sign_request(self, request: SignRequest) -> None:
        self._session.add(ProSignRequestRow(id=request.id, **_sign_values(request)))
        await self._session.flush()

    async def save_sign_request(self, request: SignRequest) -> None:
        row = await self._session.get(ProSignRequestRow, request.id)
        if row is None:
            await self.add_sign_request(request)
            return
        _copy(row, _sign_values(request))
        await self._session.flush()

    async def get_sign_request(self, tenant_id: UUID, request_id: UUID) -> SignRequest | None:
        row = await self._session.scalar(
            select(ProSignRequestRow)
            .where(ProSignRequestRow.tenant_id == tenant_id, ProSignRequestRow.id == request_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _sign(row) if row is not None else None

    async def sign_requests(
        self,
        tenant_id: UUID,
        *,
        doctor_id: UUID | None = None,
        order_id: UUID | None = None,
        statuses: Sequence[SignStatus] = (),
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[builtins.list[SignRequest], int]:
        rows_ = ProSignRequestRow
        where = [rows_.tenant_id == tenant_id]
        if doctor_id is not None:
            where.append(rows_.doctor_id == doctor_id)
        if order_id is not None:
            where.append(rows_.order_id == order_id)
        if statuses:
            where.append(rows_.status.in_(list(statuses)))
        total = await self._session.scalar(select(func.count()).select_from(rows_).where(*where))
        rows = await self._session.scalars(
            select(rows_)
            .where(*where)
            .order_by(rows_.sent_at.desc(), rows_.id)
            .limit(limit)
            .offset(offset)
        )
        return [_sign(row) for row in rows], int(total or 0)

    # ---- shares --------------------------------------------------------------------------

    async def add_share(self, share: Share) -> None:
        self._session.add(
            ProShareRow(
                id=share.id,
                tenant_id=share.tenant_id,
                place_id=share.place_id,
                order_id=share.order_id,
                shared_at=share.shared_at,
                shared_by=share.shared_by,
                note=share.note,
                withdrawn_at=share.withdrawn_at,
                withdrawn_by=share.withdrawn_by,
            )
        )
        await self._session.flush()

    async def save_share(self, share: Share) -> None:
        row = await self._session.get(ProShareRow, share.id)
        if row is None:
            await self.add_share(share)
            return
        row.withdrawn_at = share.withdrawn_at
        row.withdrawn_by = share.withdrawn_by
        await self._session.flush()

    async def get_share(self, tenant_id: UUID, share_id: UUID) -> Share | None:
        row = await self._session.scalar(
            select(ProShareRow).where(
                ProShareRow.tenant_id == tenant_id, ProShareRow.id == share_id
            )
        )
        return _share(row) if row is not None else None

    async def shares(
        self,
        tenant_id: UUID,
        *,
        place_id: UUID | None = None,
        order_id: UUID | None = None,
        live_only: bool = True,
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[builtins.list[Share], int]:
        where = [ProShareRow.tenant_id == tenant_id]
        if place_id is not None:
            where.append(ProShareRow.place_id == place_id)
        if order_id is not None:
            where.append(ProShareRow.order_id == order_id)
        if live_only:
            where.append(ProShareRow.withdrawn_at.is_(None))
        total = await self._session.scalar(
            select(func.count()).select_from(ProShareRow).where(*where)
        )
        rows = await self._session.scalars(
            select(ProShareRow)
            .where(*where)
            .order_by(ProShareRow.shared_at.desc(), ProShareRow.id)
            .limit(limit)
            .offset(offset)
        )
        return [_share(row) for row in rows], int(total or 0)

    # ---- a doctor's asked-for changes ----------------------------------------------------

    async def _profile(self, row: ProProfileRequestRow) -> ProfileRequest:
        cipher = await field_cipher(self._session)
        values = json.loads(
            cipher.open(bytes(row.values_sealed), place(_PROFILE, "values", row.id))
        )
        return ProfileRequest(
            id=row.id,
            tenant_id=row.tenant_id,
            member_id=row.member_id,
            doctor_id=row.doctor_id,
            values={str(k): str(v) for k, v in dict(values).items()},
            status=cast(ProRequestStatus, row.status),
            created_at=row.created_at,
            decided_at=row.decided_at,
            decided_by=row.decided_by,
            reason=row.reason,
            work_item_id=row.work_item_id,
        )

    async def add_profile_request(self, request: ProfileRequest) -> None:
        cipher = await field_cipher(self._session)
        self._session.add(
            ProProfileRequestRow(
                id=request.id,
                tenant_id=request.tenant_id,
                member_id=request.member_id,
                doctor_id=request.doctor_id,
                values_sealed=cipher.seal(
                    json.dumps(request.values, sort_keys=True),
                    place(_PROFILE, "values", request.id),
                ),
                status=request.status,
                created_at=request.created_at,
                decided_at=request.decided_at,
                decided_by=request.decided_by,
                reason=request.reason,
                work_item_id=request.work_item_id,
            )
        )
        await self._session.flush()

    async def save_profile_request(self, request: ProfileRequest) -> None:
        row = await self._session.get(ProProfileRequestRow, request.id)
        if row is None:
            await self.add_profile_request(request)
            return
        _copy(
            row,
            {
                "status": request.status,
                "decided_at": request.decided_at,
                "decided_by": request.decided_by,
                "reason": request.reason,
                "work_item_id": request.work_item_id,
            },
        )
        await self._session.flush()

    async def get_profile_request(self, tenant_id: UUID, request_id: UUID) -> ProfileRequest | None:
        row = await self._session.scalar(
            select(ProProfileRequestRow)
            .where(
                ProProfileRequestRow.tenant_id == tenant_id, ProProfileRequestRow.id == request_id
            )
            .with_for_update()
        )
        return await self._profile(row) if row is not None else None

    async def profile_requests(
        self,
        tenant_id: UUID,
        *,
        member_id: UUID | None,
        status: ProRequestStatus | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[ProfileRequest], int]:
        rows_ = ProProfileRequestRow
        where = [rows_.tenant_id == tenant_id]
        if member_id is not None:
            where.append(rows_.member_id == member_id)
        if status is not None:
            where.append(rows_.status == status)
        total = await self._session.scalar(select(func.count()).select_from(rows_).where(*where))
        rows = await self._session.scalars(
            select(rows_)
            .where(*where)
            .order_by(rows_.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return [await self._profile(row) for row in rows], int(total or 0)

    # ---- settings and activity -----------------------------------------------------------

    async def pro_settings(self, tenant_id: UUID) -> ProSettings:
        row = await self._session.get(ProSettingsRow, tenant_id)
        if row is None:
            return ProSettings(tenant_id=tenant_id)
        return ProSettings(
            tenant_id=tenant_id,
            doctor_document_kinds=tuple(row.doctor_document_kinds or ()),
            facility_document_kinds=tuple(row.facility_document_kinds or ()),
            result_kind=row.result_kind,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_pro_settings(self, settings: ProSettings) -> None:
        row = await self._session.get(ProSettingsRow, settings.tenant_id)
        if row is None:
            row = ProSettingsRow(tenant_id=settings.tenant_id)
            self._session.add(row)
        row.doctor_document_kinds = list(settings.doctor_document_kinds)
        row.facility_document_kinds = list(settings.facility_document_kinds)
        row.result_kind = settings.result_kind
        row.updated_at = settings.updated_at
        row.updated_by = settings.updated_by
        await self._session.flush()

    async def add_activity(self, activity: Activity) -> None:
        self._session.add(
            ProActivityRow(
                tenant_id=activity.tenant_id,
                member_id=activity.member_id,
                action=activity.action,
                record_type=activity.record_type,
                record_id=activity.record_id,
                at=activity.at,
            )
        )
        await self._session.flush()

    async def activity(
        self, tenant_id: UUID, member_id: UUID, limit: int
    ) -> builtins.list[Activity]:
        rows = await self._session.scalars(
            select(ProActivityRow)
            .where(ProActivityRow.tenant_id == tenant_id, ProActivityRow.member_id == member_id)
            .order_by(ProActivityRow.at.desc(), ProActivityRow.id.desc())
            .limit(limit)
        )
        return [
            Activity(
                tenant_id=row.tenant_id,
                member_id=row.member_id,
                action=row.action,
                at=row.at,
                record_type=row.record_type,
                record_id=row.record_id,
            )
            for row in rows
        ]
