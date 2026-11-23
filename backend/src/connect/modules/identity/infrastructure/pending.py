"""Pending sign-ups in the control plane, and turning one into the owner's account (D34)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.identity.application.registration import new_owner
from connect.modules.identity.domain.registration import PendingRegistration
from connect.modules.identity.infrastructure.models import PendingRegistrationRow
from connect.modules.identity.infrastructure.repository import (
    SqlCredentialStore,
    SqlUserRepository,
)
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow


def _pending(row: PendingRegistrationRow) -> PendingRegistration:
    return PendingRegistration(
        id=row.id,
        tenant_id=row.tenant_id,
        email=row.email,
        full_name=row.full_name,
        phone=row.phone,
        password_hash=row.password_hash,
        terms_version=row.terms_version,
        terms_accepted_at=row.terms_accepted_at,
        created_at=row.created_at,
        verified_at=row.verified_at,
        verify_expires_at=row.verify_expires_at,
    )


class SqlPendingRegistrations:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, pending: PendingRegistration) -> None:
        self._session.add(
            PendingRegistrationRow(
                id=pending.id,
                tenant_id=pending.tenant_id,
                email=pending.email,
                full_name=pending.full_name,
                phone=pending.phone,
                password_hash=pending.password_hash,
                terms_version=pending.terms_version,
                terms_accepted_at=pending.terms_accepted_at,
                verified_at=pending.verified_at,
                created_at=pending.created_at,
            )
        )
        await self._session.flush()

    async def get(self, pending_id: UUID) -> PendingRegistration | None:
        row = await self._session.get(PendingRegistrationRow, pending_id)
        return None if row is None else _pending(row)

    async def for_tenant(self, tenant_id: UUID) -> PendingRegistration | None:
        row = await self._session.scalar(
            select(PendingRegistrationRow).where(PendingRegistrationRow.tenant_id == tenant_id)
        )
        return None if row is None else _pending(row)

    async def unverified_for_email(self, email: str) -> list[PendingRegistration]:
        rows = await self._session.scalars(
            select(PendingRegistrationRow)
            .where(
                PendingRegistrationRow.email == email,
                PendingRegistrationRow.verified_at.is_(None),
            )
            .order_by(PendingRegistrationRow.created_at)
        )
        return [_pending(row) for row in rows]

    async def by_token_hash(self, token_hash: str) -> PendingRegistration | None:
        row = await self._session.scalar(
            select(PendingRegistrationRow).where(
                PendingRegistrationRow.verify_token_hash == token_hash
            )
        )
        return None if row is None else _pending(row)

    async def set_token(self, pending_id: UUID, token_hash: str, *, expires_at: datetime) -> None:
        await self._session.execute(
            update(PendingRegistrationRow)
            .where(PendingRegistrationRow.id == pending_id)
            .values(verify_token_hash=token_hash, verify_expires_at=expires_at)
        )

    async def mark_verified(self, pending_id: UUID, *, now: datetime) -> None:
        await self._session.execute(
            update(PendingRegistrationRow)
            .where(PendingRegistrationRow.id == pending_id)
            .values(verified_at=now, verify_token_hash=None, verify_expires_at=None)
        )

    async def delete(self, pending_id: UUID) -> None:
        await self._session.execute(
            delete(PendingRegistrationRow).where(PendingRegistrationRow.id == pending_id)
        )

    async def expired_unverified(self, *, created_before: datetime) -> list[PendingRegistration]:
        rows = await self._session.scalars(
            select(PendingRegistrationRow).where(
                PendingRegistrationRow.verified_at.is_(None),
                PendingRegistrationRow.created_at < created_before,
            )
        )
        return [_pending(row) for row in rows]


async def seed_owner(
    control: AsyncSession, tenant: AsyncSession, tenant_id: UUID, *, now: datetime | None = None
) -> bool:
    """Create the owner's account in the organization's new database from its verified
    sign-up, then forget the sign-up. Commits the tenant session first: a crash between the
    two commits leaves a sign-up that is seeded again, which finds the account and stops."""
    pending_store = SqlPendingRegistrations(control)
    pending = await pending_store.for_tenant(tenant_id)
    if pending is None or not pending.is_verified:
        return False
    moment = now or utcnow()
    users = SqlUserRepository(tenant)
    if await users.get(pending.id) is None:
        await users.add(new_owner(pending, now=moment))
        await SqlCredentialStore(tenant).set_hash(pending.id, pending.password_hash, now=moment)
        # `user_role` belongs to the tenants module's model; identity does not import it.
        await tenant.execute(
            text(
                "INSERT INTO user_role (id, tenant_id, user_id, role, created_at)"
                " VALUES (:id, :tenant, :user, 'owner', :now)"
            ),
            {"id": new_id(), "tenant": tenant_id, "user": pending.id, "now": moment},
        )
        await tenant.commit()
    await pending_store.delete(pending.id)
    await control.commit()
    return True
