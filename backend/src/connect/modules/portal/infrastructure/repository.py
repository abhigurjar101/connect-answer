"""The portal's tables on a tenant's session."""

from __future__ import annotations

import builtins
import json
from collections.abc import Sequence
from datetime import datetime
from typing import cast
from uuid import UUID

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.portal.domain.links import SecureLink
from connect.modules.portal.domain.requests import (
    Access,
    ChangeRequest,
    PortalSettings,
    RequestKind,
    RequestStatus,
)
from connect.modules.portal.domain.sign_in import (
    DAY,
    FAILURES,
    HOUR,
    LOCK_WINDOW,
    Account,
    AddressKind,
    Challenge,
    Counts,
    Outcome,
    Session,
)
from connect.modules.portal.infrastructure.models import (
    PortalAccessRow,
    PortalAccountRow,
    PortalChallengeRow,
    PortalChangeRequestRow,
    PortalSessionRow,
    PortalSettingsRow,
    PortalSignInEventRow,
    SecureLinkRow,
)
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place

_PURPOSE = b"portal.address"
_REQUESTS = "portal_change_requests"


def _link(row: SecureLinkRow) -> SecureLink:
    return SecureLink(
        id=row.id,
        tenant_id=row.tenant_id,
        purpose=row.purpose,
        contact_id=row.contact_id,
        record_type=row.record_type,
        record_id=row.record_id,
        token_hash=bytes(row.token_hash),
        created_at=row.created_at,
        expires_at=row.expires_at,
        single_use=row.single_use,
        created_by=row.created_by,
        created_by_module=row.created_by_module,
        opened_at=row.opened_at,
        open_count=row.open_count,
        used_at=row.used_at,
        withdrawn_at=row.withdrawn_at,
        withdrawn_by=row.withdrawn_by,
    )


def _write_link(row: SecureLinkRow, link: SecureLink) -> None:
    row.opened_at = link.opened_at
    row.open_count = link.open_count
    row.used_at = link.used_at
    row.withdrawn_at = link.withdrawn_at
    row.withdrawn_by = link.withdrawn_by


class SqlLinkStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_link(self, link: SecureLink) -> None:
        self._session.add(
            SecureLinkRow(
                id=link.id,
                tenant_id=link.tenant_id,
                purpose=link.purpose,
                contact_id=link.contact_id,
                record_type=link.record_type,
                record_id=link.record_id,
                token_hash=link.token_hash,
                created_at=link.created_at,
                expires_at=link.expires_at,
                single_use=link.single_use,
                created_by=link.created_by,
                created_by_module=link.created_by_module,
                opened_at=link.opened_at,
                open_count=link.open_count,
                used_at=link.used_at,
                withdrawn_at=link.withdrawn_at,
                withdrawn_by=link.withdrawn_by,
            )
        )
        await self._session.flush()

    async def link_by_token(self, tenant_id: UUID, token_hash: bytes) -> SecureLink | None:
        row = await self._session.scalar(
            select(SecureLinkRow)
            .where(SecureLinkRow.tenant_id == tenant_id, SecureLinkRow.token_hash == token_hash)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _link(row) if row is not None else None

    async def get_link(self, tenant_id: UUID, link_id: UUID) -> SecureLink | None:
        row = await self._session.scalar(
            select(SecureLinkRow)
            .where(SecureLinkRow.tenant_id == tenant_id, SecureLinkRow.id == link_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _link(row) if row is not None else None

    async def save_link(self, link: SecureLink) -> None:
        row = await self._session.get(SecureLinkRow, link.id)
        if row is None:
            await self.add_link(link)
            return
        _write_link(row, link)
        await self._session.flush()

    async def links_of(
        self, tenant_id: UUID, contact_id: UUID, *, purpose: str | None, limit: int
    ) -> builtins.list[SecureLink]:
        query = select(SecureLinkRow).where(
            SecureLinkRow.tenant_id == tenant_id, SecureLinkRow.contact_id == contact_id
        )
        if purpose is not None:
            query = query.where(SecureLinkRow.purpose == purpose)
        rows = await self._session.scalars(
            query.order_by(SecureLinkRow.created_at.desc(), SecureLinkRow.id).limit(limit)
        )
        return [_link(row) for row in rows]


def _challenge(row: PortalChallengeRow) -> Challenge:
    return Challenge(
        id=row.id,
        tenant_id=row.tenant_id,
        address_kind=cast(AddressKind, row.address_kind),
        address_lookup=bytes(row.address_lookup),
        code_hash=bytes(row.code_hash),
        contact_ids=tuple(row.contact_ids or ()),
        created_at=row.created_at,
        expires_at=row.expires_at,
        sent_at=row.sent_at,
        send_count=row.send_count,
        tries=row.tries,
        used_at=row.used_at,
        link_id=row.link_id,
    )


def _account(row: PortalAccountRow) -> Account:
    return Account(
        id=row.id,
        tenant_id=row.tenant_id,
        address_kind=cast(AddressKind, row.address_kind),
        address_lookup=bytes(row.address_lookup),
        created_at=row.created_at,
        last_sign_in_at=row.last_sign_in_at,
    )


def _session_of(row: PortalSessionRow) -> Session:
    return Session(
        id=row.id,
        tenant_id=row.tenant_id,
        account_id=row.account_id,
        token_hash=bytes(row.token_hash),
        contact_ids=tuple(row.contact_ids or ()),
        created_at=row.created_at,
        last_seen_at=row.last_seen_at,
        expires_at=row.expires_at,
        contact_id=row.contact_id,
        ended_at=row.ended_at,
    )


class SqlPortalStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def fingerprint(self, tenant_id: UUID, kind: str, value: str) -> bytes:
        cipher = await field_cipher(self._session)
        return cipher.lookup(f"{kind}:{value}", _PURPOSE)

    # ---- rate limits ---------------------------------------------------------------------

    async def counts(self, tenant_id: UUID, address: bytes, caller: bytes, now: datetime) -> Counts:
        events = PortalSignInEventRow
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
            PortalSignInEventRow(
                tenant_id=tenant_id,
                address_lookup=address,
                caller_lookup=caller,
                outcome=outcome,
                at=at,
            )
        )
        await self._session.flush()

    # ---- codes, accounts, sessions -------------------------------------------------------

    async def add_challenge(self, challenge: Challenge) -> None:
        self._session.add(
            PortalChallengeRow(
                id=challenge.id,
                tenant_id=challenge.tenant_id,
                address_kind=challenge.address_kind,
                address_lookup=challenge.address_lookup,
                code_hash=challenge.code_hash,
                contact_ids=list(challenge.contact_ids),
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

    async def get_challenge(self, tenant_id: UUID, challenge_id: UUID) -> Challenge | None:
        row = await self._session.scalar(
            select(PortalChallengeRow)
            .where(PortalChallengeRow.tenant_id == tenant_id, PortalChallengeRow.id == challenge_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _challenge(row) if row is not None else None

    async def save_challenge(self, challenge: Challenge) -> None:
        row = await self._session.get(PortalChallengeRow, challenge.id)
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

    async def account(self, tenant_id: UUID, kind: AddressKind, address: bytes) -> Account | None:
        row = await self._session.scalar(
            select(PortalAccountRow).where(
                PortalAccountRow.tenant_id == tenant_id,
                PortalAccountRow.address_kind == kind,
                PortalAccountRow.address_lookup == address,
            )
        )
        return _account(row) if row is not None else None

    async def get_account(self, tenant_id: UUID, account_id: UUID) -> Account | None:
        row = await self._session.get(PortalAccountRow, account_id)
        return _account(row) if row is not None and row.tenant_id == tenant_id else None

    async def save_account(self, account: Account) -> None:
        row = await self._session.get(PortalAccountRow, account.id)
        if row is None:
            self._session.add(
                PortalAccountRow(
                    id=account.id,
                    tenant_id=account.tenant_id,
                    address_kind=account.address_kind,
                    address_lookup=account.address_lookup,
                    created_at=account.created_at,
                    last_sign_in_at=account.last_sign_in_at,
                )
            )
        else:
            row.last_sign_in_at = account.last_sign_in_at
        await self._session.flush()

    async def add_session(self, session: Session) -> None:
        self._session.add(
            PortalSessionRow(
                id=session.id,
                tenant_id=session.tenant_id,
                account_id=session.account_id,
                token_hash=session.token_hash,
                contact_ids=list(session.contact_ids),
                contact_id=session.contact_id,
                created_at=session.created_at,
                last_seen_at=session.last_seen_at,
                expires_at=session.expires_at,
                ended_at=session.ended_at,
            )
        )
        await self._session.flush()

    async def session_by_token(self, tenant_id: UUID, token_hash: bytes) -> Session | None:
        row = await self._session.scalar(
            select(PortalSessionRow)
            .where(
                PortalSessionRow.tenant_id == tenant_id,
                PortalSessionRow.token_hash == token_hash,
            )
            .execution_options(populate_existing=True)
        )
        return _session_of(row) if row is not None else None

    async def save_session(self, session: Session) -> None:
        row = await self._session.get(PortalSessionRow, session.id)
        if row is None:
            await self.add_session(session)
            return
        row.contact_ids = list(session.contact_ids)
        row.contact_id = session.contact_id
        row.last_seen_at = session.last_seen_at
        row.ended_at = session.ended_at
        await self._session.flush()

    async def last_sign_in(self, tenant_id: UUID, contact_id: UUID) -> datetime | None:
        return await self._session.scalar(
            select(func.max(PortalSessionRow.created_at)).where(
                PortalSessionRow.tenant_id == tenant_id,
                PortalSessionRow.contact_ids.contains([contact_id]),
            )
        )

    # ---- settings and access -------------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> PortalSettings:
        row = await self._session.get(PortalSettingsRow, tenant_id)
        if row is None:
            return PortalSettings(tenant_id=tenant_id)
        return PortalSettings(
            tenant_id=tenant_id,
            everyone=row.everyone,
            document_kinds=tuple(row.document_kinds or ()),
            updated_at=row.updated_at,
            updated_by=row.updated_by,
            pay_minimum_cents=row.pay_minimum_cents,
            pay_fee_cents=row.pay_fee_cents,
            pay_fee_basis_points=row.pay_fee_basis_points,
        )

    async def save_settings(self, settings: PortalSettings) -> None:
        row = await self._session.get(PortalSettingsRow, settings.tenant_id)
        if row is None:
            row = PortalSettingsRow(tenant_id=settings.tenant_id)
            self._session.add(row)
        row.everyone = settings.everyone
        row.document_kinds = list(settings.document_kinds)
        row.updated_at = settings.updated_at
        row.updated_by = settings.updated_by
        row.pay_minimum_cents = settings.pay_minimum_cents
        row.pay_fee_cents = settings.pay_fee_cents
        row.pay_fee_basis_points = settings.pay_fee_basis_points
        await self._session.flush()

    async def access(self, tenant_id: UUID, contact_id: UUID) -> Access | None:
        row = await self._session.get(PortalAccessRow, (tenant_id, contact_id))
        if row is None:
            return None
        return Access(tenant_id, contact_id, row.enabled, row.changed_at, row.changed_by)

    async def accesses(self, tenant_id: UUID, contact_ids: Sequence[UUID]) -> dict[UUID, Access]:
        if not contact_ids:
            return {}
        rows = await self._session.scalars(
            select(PortalAccessRow).where(
                PortalAccessRow.tenant_id == tenant_id,
                PortalAccessRow.contact_id.in_(list(contact_ids)),
            )
        )
        return {
            row.contact_id: Access(
                tenant_id, row.contact_id, row.enabled, row.changed_at, row.changed_by
            )
            for row in rows
        }

    async def save_access(self, access: Access) -> None:
        row = await self._session.get(PortalAccessRow, (access.tenant_id, access.contact_id))
        if row is None:
            row = PortalAccessRow(tenant_id=access.tenant_id, contact_id=access.contact_id)
            self._session.add(row)
        row.enabled = access.enabled
        row.changed_at = access.changed_at
        row.changed_by = access.changed_by
        await self._session.flush()

    # ---- change requests -----------------------------------------------------------------

    async def _request(self, row: PortalChangeRequestRow) -> ChangeRequest:
        cipher = await field_cipher(self._session)
        values = json.loads(
            cipher.open(bytes(row.values_sealed), place(_REQUESTS, "values", row.id))
        )
        return ChangeRequest(
            id=row.id,
            tenant_id=row.tenant_id,
            contact_id=row.contact_id,
            kind=cast(RequestKind, row.kind),
            values={str(k): str(v) for k, v in dict(values).items()},
            status=cast(RequestStatus, row.status),
            created_at=row.created_at,
            account_id=row.account_id,
            decided_at=row.decided_at,
            decided_by=row.decided_by,
            reason=row.reason,
            work_item_id=row.work_item_id,
        )

    async def add_request(self, request: ChangeRequest) -> None:
        cipher = await field_cipher(self._session)
        self._session.add(
            PortalChangeRequestRow(
                id=request.id,
                tenant_id=request.tenant_id,
                contact_id=request.contact_id,
                kind=request.kind,
                values_sealed=cipher.seal(
                    json.dumps(dict(request.values), sort_keys=True),
                    place(_REQUESTS, "values", request.id),
                ),
                status=request.status,
                created_at=request.created_at,
                account_id=request.account_id,
                decided_at=request.decided_at,
                decided_by=request.decided_by,
                reason=request.reason,
                work_item_id=request.work_item_id,
            )
        )
        await self._session.flush()

    async def get_request(self, tenant_id: UUID, request_id: UUID) -> ChangeRequest | None:
        row = await self._session.scalar(
            select(PortalChangeRequestRow)
            .where(
                PortalChangeRequestRow.tenant_id == tenant_id,
                PortalChangeRequestRow.id == request_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return await self._request(row) if row is not None else None

    async def save_request(self, request: ChangeRequest) -> None:
        row = await self._session.get(PortalChangeRequestRow, request.id)
        if row is None:
            await self.add_request(request)
            return
        row.status = request.status
        row.decided_at = request.decided_at
        row.decided_by = request.decided_by
        row.reason = request.reason
        row.work_item_id = request.work_item_id
        await self._session.flush()

    async def requests(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID | None,
        status: RequestStatus | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[ChangeRequest], int]:
        where = [PortalChangeRequestRow.tenant_id == tenant_id]
        if contact_id is not None:
            where.append(PortalChangeRequestRow.contact_id == contact_id)
        if status is not None:
            where.append(PortalChangeRequestRow.status == status)
        total = await self._session.scalar(
            select(func.count()).select_from(PortalChangeRequestRow).where(*where)
        )
        rows = await self._session.scalars(
            select(PortalChangeRequestRow)
            .where(*where)
            .order_by(PortalChangeRequestRow.created_at.desc(), PortalChangeRequestRow.id)
            .limit(limit)
            .offset(offset)
        )
        return [await self._request(row) for row in rows], int(total or 0)
