"""The referral portal's tables on a tenant's session."""

from __future__ import annotations

import builtins
import json
from collections.abc import Sequence
from datetime import datetime
from typing import cast
from uuid import UUID

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.intake.domain.referral_portal import (
    DAY,
    FAILURES,
    HOUR,
    LOCK_WINDOW,
    CaseState,
    Challenge,
    Counts,
    FileKind,
    ListedLocation,
    Outcome,
    PortalSettings,
    ReferralUser,
    Session,
    Submission,
    SubmissionFile,
    SubmissionStatus,
    UserStatus,
    patient_from,
)
from connect.modules.intake.infrastructure.models import IntakeCaseRow
from connect.modules.intake.infrastructure.referral_portal_models import (
    ReferralChallengeRow,
    ReferralPortalLocationRow,
    ReferralPortalSettingsRow,
    ReferralSessionRow,
    ReferralSignInEventRow,
    ReferralSubmissionFileRow,
    ReferralSubmissionRow,
    ReferralUserRow,
)
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place

_PURPOSE = b"intake.referral_portal.address"
_SUBMISSIONS = "referral_submissions"


def _user(row: ReferralUserRow) -> ReferralUser:
    return ReferralUser(
        id=row.id,
        tenant_id=row.tenant_id,
        place_id=row.place_id,
        first_name=row.first_name,
        last_name=row.last_name,
        email=row.email,
        created_at=row.created_at,
        status=cast(UserStatus, row.status),
        phone=row.phone,
        title=row.title,
        created_by=row.created_by,
        invited_at=row.invited_at,
        invite_sent=row.invite_sent,
        last_sign_in_at=row.last_sign_in_at,
        disabled_at=row.disabled_at,
        disabled_by=row.disabled_by,
    )


def _write_user(row: ReferralUserRow, user: ReferralUser) -> None:
    row.place_id = user.place_id
    row.first_name = user.first_name
    row.last_name = user.last_name
    row.email = user.email
    row.phone = user.phone
    row.title = user.title
    row.status = user.status
    row.invited_at = user.invited_at
    row.invite_sent = user.invite_sent
    row.last_sign_in_at = user.last_sign_in_at
    row.disabled_at = user.disabled_at
    row.disabled_by = user.disabled_by


def _challenge(row: ReferralChallengeRow) -> Challenge:
    return Challenge(
        id=row.id,
        tenant_id=row.tenant_id,
        address_lookup=bytes(row.address_lookup),
        code_hash=bytes(row.code_hash),
        created_at=row.created_at,
        expires_at=row.expires_at,
        sent_at=row.sent_at,
        user_id=row.user_id,
        send_count=row.send_count,
        tries=row.tries,
        used_at=row.used_at,
    )


def _session(row: ReferralSessionRow) -> Session:
    return Session(
        id=row.id,
        tenant_id=row.tenant_id,
        user_id=row.user_id,
        token_hash=bytes(row.token_hash),
        created_at=row.created_at,
        last_seen_at=row.last_seen_at,
        expires_at=row.expires_at,
        ended_at=row.ended_at,
    )


class SqlReferralStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def fingerprint(self, tenant_id: UUID, kind: str, value: str) -> bytes:
        cipher = await field_cipher(self._session)
        return cipher.lookup(f"{kind}:{value}", _PURPOSE)

    # ---- rate limits ---------------------------------------------------------------------

    async def counts(self, tenant_id: UUID, address: bytes, caller: bytes, now: datetime) -> Counts:
        events = ReferralSignInEventRow
        failure = events.outcome.in_(FAILURES)

        async def count(*where: ColumnElement[bool]) -> int:
            found = await self._session.scalar(
                select(func.count())
                .select_from(events)
                .where(events.tenant_id == tenant_id, *where)
            )
            return int(found or 0)

        last = await self._session.scalar(
            select(func.max(events.at)).where(
                events.tenant_id == tenant_id, events.address_lookup == address, failure
            )
        )
        return Counts(
            sends_hour=await count(
                events.address_lookup == address, events.outcome == "sent", events.at > now - HOUR
            ),
            failures_window=await count(
                events.address_lookup == address, failure, events.at > now - LOCK_WINDOW
            ),
            failures_day=await count(
                events.address_lookup == address, failure, events.at > now - DAY
            ),
            last_failure=last,
            caller_sends_hour=await count(
                events.caller_lookup == caller, events.outcome == "sent", events.at > now - HOUR
            ),
            caller_failures_hour=await count(
                events.caller_lookup == caller,
                events.outcome.in_((*FAILURES, "captcha_failed")),
                events.at > now - HOUR,
            ),
        )

    async def add_event(
        self,
        tenant_id: UUID,
        *,
        address: bytes | None,
        caller: bytes,
        outcome: Outcome,
        at: datetime,
    ) -> None:
        self._session.add(
            ReferralSignInEventRow(
                tenant_id=tenant_id,
                address_lookup=address,
                caller_lookup=caller,
                outcome=outcome,
                at=at,
            )
        )
        await self._session.flush()

    # ---- codes and sessions --------------------------------------------------------------

    async def add_challenge(self, challenge: Challenge) -> None:
        self._session.add(
            ReferralChallengeRow(
                id=challenge.id,
                tenant_id=challenge.tenant_id,
                address_lookup=challenge.address_lookup,
                user_id=challenge.user_id,
                code_hash=challenge.code_hash,
                created_at=challenge.created_at,
                expires_at=challenge.expires_at,
                sent_at=challenge.sent_at,
                send_count=challenge.send_count,
                tries=challenge.tries,
                used_at=challenge.used_at,
            )
        )
        await self._session.flush()

    async def get_challenge(self, tenant_id: UUID, challenge_id: UUID) -> Challenge | None:
        row = await self._session.scalar(
            select(ReferralChallengeRow)
            .where(
                ReferralChallengeRow.tenant_id == tenant_id,
                ReferralChallengeRow.id == challenge_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _challenge(row) if row is not None else None

    async def save_challenge(self, challenge: Challenge) -> None:
        row = await self._session.get(ReferralChallengeRow, challenge.id)
        if row is None:
            await self.add_challenge(challenge)
            return
        row.code_hash = challenge.code_hash
        row.expires_at = challenge.expires_at
        row.sent_at = challenge.sent_at
        row.send_count = challenge.send_count
        row.tries = challenge.tries
        row.used_at = challenge.used_at
        await self._session.flush()

    async def add_session(self, session: Session) -> None:
        self._session.add(
            ReferralSessionRow(
                id=session.id,
                tenant_id=session.tenant_id,
                user_id=session.user_id,
                token_hash=session.token_hash,
                created_at=session.created_at,
                last_seen_at=session.last_seen_at,
                expires_at=session.expires_at,
                ended_at=session.ended_at,
            )
        )
        await self._session.flush()

    async def session_by_token(self, tenant_id: UUID, token_hash: bytes) -> Session | None:
        row = await self._session.scalar(
            select(ReferralSessionRow).where(
                ReferralSessionRow.tenant_id == tenant_id,
                ReferralSessionRow.token_hash == token_hash,
            )
        )
        return _session(row) if row is not None else None

    async def save_session(self, session: Session) -> None:
        row = await self._session.get(ReferralSessionRow, session.id)
        if row is None:
            await self.add_session(session)
            return
        row.last_seen_at = session.last_seen_at
        row.ended_at = session.ended_at
        await self._session.flush()

    # ---- settings and locations ----------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> PortalSettings:
        row = await self._session.get(ReferralPortalSettingsRow, tenant_id)
        if row is None:
            return PortalSettings(tenant_id)
        return PortalSettings(
            tenant_id=tenant_id,
            enabled=row.enabled,
            welcome=row.welcome,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_settings(self, settings: PortalSettings) -> None:
        row = await self._session.get(ReferralPortalSettingsRow, settings.tenant_id)
        if row is None:
            row = ReferralPortalSettingsRow(tenant_id=settings.tenant_id)
            self._session.add(row)
        row.enabled = settings.enabled
        row.welcome = settings.welcome
        row.updated_at = settings.updated_at
        row.updated_by = settings.updated_by
        await self._session.flush()

    async def locations(self, tenant_id: UUID) -> dict[UUID, ListedLocation]:
        rows = (
            await self._session.scalars(
                select(ReferralPortalLocationRow).where(
                    ReferralPortalLocationRow.tenant_id == tenant_id
                )
            )
        ).all()
        return {
            row.branch_id: ListedLocation(
                tenant_id=row.tenant_id,
                branch_id=row.branch_id,
                listed=row.listed,
                services=tuple(row.services),
                note=row.note,
                updated_at=row.updated_at,
                updated_by=row.updated_by,
            )
            for row in rows
        }

    async def save_location(self, location: ListedLocation) -> None:
        row = await self._session.get(
            ReferralPortalLocationRow, (location.tenant_id, location.branch_id)
        )
        if row is None:
            row = ReferralPortalLocationRow(
                tenant_id=location.tenant_id, branch_id=location.branch_id
            )
            self._session.add(row)
        row.listed = location.listed
        row.services = list(location.services)
        row.note = location.note
        row.updated_at = location.updated_at
        row.updated_by = location.updated_by
        await self._session.flush()

    # ---- referral sources ----------------------------------------------------------------

    async def user(self, tenant_id: UUID, user_id: UUID) -> ReferralUser | None:
        row = await self._session.get(ReferralUserRow, user_id)
        return _user(row) if row is not None and row.tenant_id == tenant_id else None

    async def user_by_email(self, tenant_id: UUID, email: str) -> ReferralUser | None:
        row = await self._session.scalar(
            select(ReferralUserRow).where(
                ReferralUserRow.tenant_id == tenant_id, ReferralUserRow.email == email.lower()
            )
        )
        return _user(row) if row is not None else None

    async def users(
        self, tenant_id: UUID, *, place_id: UUID | None = None
    ) -> builtins.list[ReferralUser]:
        query = select(ReferralUserRow).where(ReferralUserRow.tenant_id == tenant_id)
        if place_id is not None:
            query = query.where(ReferralUserRow.place_id == place_id)
        rows = (
            await self._session.scalars(
                query.order_by(ReferralUserRow.last_name, ReferralUserRow.first_name)
            )
        ).all()
        return [_user(row) for row in rows]

    async def add_user(self, user: ReferralUser) -> None:
        row = ReferralUserRow(
            id=user.id,
            tenant_id=user.tenant_id,
            created_at=user.created_at,
            created_by=user.created_by,
        )
        _write_user(row, user)
        self._session.add(row)
        await self._session.flush()

    async def save_user(self, user: ReferralUser) -> None:
        row = await self._session.get(ReferralUserRow, user.id)
        if row is None:
            await self.add_user(user)
            return
        _write_user(row, user)
        await self._session.flush()

    # ---- registrations -------------------------------------------------------------------

    async def _submission(self, row: ReferralSubmissionRow) -> Submission:
        cipher = await field_cipher(self._session)
        sealed = json.loads(
            cipher.open(bytes(row.details_sealed), place(_SUBMISSIONS, "details", row.id))
        )
        names = {str(k): str(v) for k, v in dict(sealed.get("files", {})).items()}
        file_rows = (
            await self._session.scalars(
                select(ReferralSubmissionFileRow)
                .where(ReferralSubmissionFileRow.submission_id == row.id)
                .order_by(ReferralSubmissionFileRow.position)
            )
        ).all()
        files = tuple(
            SubmissionFile(
                id=item.id,
                tenant_id=item.tenant_id,
                submission_id=item.submission_id,
                kind=cast(FileKind, item.kind),
                content_type=item.content_type,
                size_bytes=item.size_bytes,
                sha256=item.sha256,
                storage_key=item.storage_key,
                created_at=item.created_at,
                name=names.get(str(item.id), ""),
            )
            for item in file_rows
        )
        return Submission(
            id=row.id,
            tenant_id=row.tenant_id,
            number=row.number,
            user_id=row.user_id,
            place_id=row.place_id,
            patient=patient_from(dict(sealed.get("patient", {}))),
            created_at=row.created_at,
            status=cast(SubmissionStatus, row.status),
            branch_id=row.branch_id,
            service=row.service,
            files=files,
            handed_over_at=row.handed_over_at,
            fax_ids=tuple(row.fax_ids),
            case_ids=tuple(row.case_ids),
            declined_at=row.declined_at,
            declined_by=row.declined_by,
            decline_reason=row.decline_reason,
            problem=row.problem,
        )

    async def add_submission(self, submission: Submission) -> None:
        cipher = await field_cipher(self._session)
        sealed = json.dumps(
            {
                "patient": submission.patient.as_dict(),
                "files": {str(item.id): item.name for item in submission.files},
            },
            sort_keys=True,
        )
        self._session.add(
            ReferralSubmissionRow(
                id=submission.id,
                tenant_id=submission.tenant_id,
                number=submission.number,
                user_id=submission.user_id,
                place_id=submission.place_id,
                branch_id=submission.branch_id,
                details_sealed=cipher.seal(sealed, place(_SUBMISSIONS, "details", submission.id)),
                service=submission.service,
                status=submission.status,
                created_at=submission.created_at,
                handed_over_at=submission.handed_over_at,
                fax_ids=list(submission.fax_ids),
                case_ids=list(submission.case_ids),
                problem=submission.problem,
                declined_at=submission.declined_at,
                declined_by=submission.declined_by,
                decline_reason=submission.decline_reason,
            )
        )
        await self._session.flush()
        for position, item in enumerate(submission.files):
            self._session.add(
                ReferralSubmissionFileRow(
                    id=item.id,
                    tenant_id=item.tenant_id,
                    submission_id=submission.id,
                    position=position,
                    kind=item.kind,
                    content_type=item.content_type,
                    size_bytes=item.size_bytes,
                    sha256=item.sha256,
                    storage_key=item.storage_key,
                    created_at=item.created_at,
                )
            )
        await self._session.flush()

    async def get_submission(self, tenant_id: UUID, submission_id: UUID) -> Submission | None:
        row = await self._session.scalar(
            select(ReferralSubmissionRow)
            .where(
                ReferralSubmissionRow.tenant_id == tenant_id,
                ReferralSubmissionRow.id == submission_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return await self._submission(row) if row is not None else None

    async def save_submission(self, submission: Submission) -> None:
        """What changes after a registration is kept: where it stands. The registration
        itself is never changed."""
        row = await self._session.get(ReferralSubmissionRow, submission.id)
        if row is None:
            await self.add_submission(submission)
            return
        row.status = submission.status
        row.handed_over_at = submission.handed_over_at
        row.fax_ids = list(submission.fax_ids)
        row.case_ids = list(submission.case_ids)
        row.problem = submission.problem
        row.declined_at = submission.declined_at
        row.declined_by = submission.declined_by
        row.decline_reason = submission.decline_reason
        await self._session.flush()

    async def submissions(
        self,
        tenant_id: UUID,
        *,
        user_id: UUID | None = None,
        place_id: UUID | None = None,
        status: SubmissionStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Submission], int]:
        table = ReferralSubmissionRow
        where: list[ColumnElement[bool]] = [table.tenant_id == tenant_id]
        if user_id is not None:
            where.append(table.user_id == user_id)
        if place_id is not None:
            where.append(table.place_id == place_id)
        if status is not None:
            where.append(table.status == status)
        total = await self._session.scalar(select(func.count()).select_from(table).where(*where))
        rows = (
            await self._session.scalars(
                select(table)
                .where(*where)
                .order_by(table.created_at.desc(), table.id)
                .limit(limit)
                .offset(offset)
            )
        ).all()
        return [await self._submission(row) for row in rows], int(total or 0)

    async def waiting(self, tenant_id: UUID, limit: int) -> builtins.list[Submission]:
        rows = (
            await self._session.scalars(
                select(ReferralSubmissionRow)
                .where(
                    ReferralSubmissionRow.tenant_id == tenant_id,
                    ReferralSubmissionRow.status == "received",
                )
                .order_by(ReferralSubmissionRow.created_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).all()
        return [await self._submission(row) for row in rows]

    async def sent_since(self, tenant_id: UUID, user_id: UUID, since: datetime) -> int:
        found = await self._session.scalar(
            select(func.count())
            .select_from(ReferralSubmissionRow)
            .where(
                ReferralSubmissionRow.tenant_id == tenant_id,
                ReferralSubmissionRow.user_id == user_id,
                ReferralSubmissionRow.created_at >= since,
            )
        )
        return int(found or 0)

    async def case_states(self, tenant_id: UUID, case_ids: Sequence[UUID]) -> dict[UUID, CaseState]:
        if not case_ids:
            return {}
        rows = (
            await self._session.execute(
                select(IntakeCaseRow.id, IntakeCaseRow.state, IntakeCaseRow.stage).where(
                    IntakeCaseRow.tenant_id == tenant_id, IntakeCaseRow.id.in_(list(case_ids))
                )
            )
        ).all()
        return {row.id: CaseState(state=row.state, stage=row.stage) for row in rows}
