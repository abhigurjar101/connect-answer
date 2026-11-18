"""SQL storage for the staff portal: the tenant registry, the audit log, and invitations
to register. These run as the staff session kind, except the invitation desk, which
serves a person who is not signed in."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, Text, Uuid, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.elements import ColumnElement

from connect.modules.tenants.application.roles import MemberRecord
from connect.modules.tenants.domain.invitation import hash_invitation_token
from connect.modules.tenants.domain.lifecycle import AuditEntry, OrganizationInvitation
from connect.modules.tenants.domain.membership import MembershipRole, parse_role
from connect.modules.tenants.domain.tenant import LifecycleStatus, Tenant
from connect.modules.tenants.infrastructure.models import MembershipRow, TenantRow
from connect.modules.tenants.infrastructure.repository import to_tenant
from connect.platform.common.errors import ConflictError, TenantStateError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.persistence.base import Base
from connect.platform.persistence.databases import Databases
from connect.platform.tenancy.context import apply_session_context
from connect.platform.tenancy.directory import (
    OrganizationInvitationPreview,
    PersonSummary,
    TenantLabel,
)


class AuditRow(Base):
    __tablename__ = "staff_audit_log"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    actor_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    actor_email: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    tenant_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    subject: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    details: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False, default=dict)


class OrganizationInvitationRow(Base):
    __tablename__ = "organization_invitations"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    organization_name: Mapped[str] = mapped_column(Text, nullable=False)
    organization_type: Mapped[str] = mapped_column(Text, nullable=False)
    token_hash: Mapped[str | None] = mapped_column(Text, nullable=True, unique=True)
    invited_by: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


_TENANT_SORT_COLUMNS = {
    "name": TenantRow.name,
    "code": TenantRow.code,
    "created_at": TenantRow.created_at,
    "lifecycle_status": TenantRow.lifecycle_status,
}


def to_organization_invitation(row: OrganizationInvitationRow) -> OrganizationInvitation:
    return OrganizationInvitation(
        id=row.id,
        email=row.email,
        organization_name=row.organization_name,
        organization_type=row.organization_type,
        invited_by=row.invited_by,
        created_at=row.created_at,
        expires_at=row.expires_at,
        accepted_at=row.accepted_at,
        revoked_at=row.revoked_at,
    )


class SqlTenantRegistry:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, tenant_id: UUID) -> Tenant | None:
        row = await self._session.get(TenantRow, tenant_id)
        return None if row is None else to_tenant(row)

    async def search(
        self,
        *,
        status: str | None,
        query: str,
        limit: int,
        offset: int,
        sort: str = "created_at",
        descending: bool = True,
    ) -> list[Tenant]:
        column = _TENANT_SORT_COLUMNS.get(sort, TenantRow.created_at)
        order = column.desc() if descending else column.asc()
        statement = select(TenantRow).where(*self._filters(status, query))
        # The id breaks ties, so a row never appears on two pages.
        rows = await self._session.scalars(
            statement.order_by(order, TenantRow.id).limit(limit).offset(offset)
        )
        return [to_tenant(row) for row in rows]

    async def count(self, *, status: str | None, query: str) -> int:
        statement = select(func.count()).select_from(TenantRow).where(*self._filters(status, query))
        return int(await self._session.scalar(statement) or 0)

    @staticmethod
    def _filters(status: str | None, query: str) -> list[ColumnElement[bool]]:
        filters: list[ColumnElement[bool]] = []
        if status:
            filters.append(TenantRow.lifecycle_status == status)
        if query:
            # `%` and `_` in what staff type are matched as themselves.
            escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            filters.append(
                or_(
                    TenantRow.name.ilike(pattern, escape="\\"),
                    TenantRow.code.ilike(pattern, escape="\\"),
                )
            )
        return filters

    async def counts(self) -> dict[str, int]:
        rows = await self._session.execute(
            select(TenantRow.lifecycle_status, func.count()).group_by(TenantRow.lifecycle_status)
        )
        return {status: int(count) for status, count in rows}

    async def set_status(
        self, tenant_id: UUID, status: LifecycleStatus, *, approved_at: datetime | None
    ) -> None:
        values: dict[str, object] = {"lifecycle_status": status}
        if approved_at is not None:
            values["approved_at"] = approved_at
        await self._session.execute(
            update(TenantRow).where(TenantRow.id == tenant_id).values(**values)
        )
        self._session.expire_all()


class SqlMembershipRegister:
    """The members of one organization, read from its own database (D31). The caller opened
    that database and passes the organization's name and code for the rows."""

    def __init__(self, session: AsyncSession, *, tenant_name: str, tenant_code: str) -> None:
        self._session = session
        self._name = tenant_name
        self._code = tenant_code

    async def list(
        self, *, role: MembershipRole | None, limit: int, offset: int
    ) -> list[MemberRecord]:
        statement = select(MembershipRow)
        if role is not None:
            statement = statement.where(MembershipRow.role == role)
        rows = await self._session.scalars(
            statement.order_by(MembershipRow.created_at, MembershipRow.id)
            .limit(limit)
            .offset(offset)
        )
        return [
            MemberRecord(
                tenant_id=membership.tenant_id,
                tenant_name=self._name,
                tenant_code=self._code,
                user_id=membership.user_id,
                role=parse_role(membership.role),
                joined_at=membership.created_at,
            )
            for membership in rows
        ]

    async def count(self, *, role: MembershipRole | None) -> int:
        statement = select(func.count()).select_from(MembershipRow)
        if role is not None:
            statement = statement.where(MembershipRow.role == role)
        return int(await self._session.scalar(statement) or 0)


class DatabaseAdministrators:
    """Owners and administrators of an organization, from its own database. An organization
    without a database yet (or with one that is down) has nobody to tell."""

    def __init__(self, databases: Databases) -> None:
        self._databases = databases

    async def of(self, tenant_id: UUID) -> list[PersonSummary]:
        try:
            async with self._databases.tenant(tenant_id, require_serving=False) as session:
                rows = (
                    await session.execute(
                        text(
                            "SELECT u.id, u.email, u.full_name FROM user_role r"
                            " JOIN app_user u ON u.id = r.user_id"
                            " WHERE r.role IN ('owner', 'admin') AND u.status = 'active'"
                            " ORDER BY r.created_at"
                        )
                    )
                ).all()
                await session.rollback()
        except TenantStateError:
            return []
        return [
            PersonSummary(user_id=row.id, email=row.email, full_name=row.full_name) for row in rows
        ]


class SqlTenantCatalog:
    """Tenant names and states for other modules. This is `TenantCatalog`."""

    def __init__(self, session: AsyncSession) -> None:
        self._registry = SqlTenantRegistry(session)
        self._session = session

    @staticmethod
    def _label(tenant: Tenant) -> TenantLabel:
        return TenantLabel(
            tenant_id=tenant.id.value,
            name=tenant.name,
            code=tenant.code,
            lifecycle_status=tenant.lifecycle_status,
        )

    async def describe(self, tenant_ids: list[UUID]) -> dict[UUID, TenantLabel]:
        if not tenant_ids:
            return {}
        rows = await self._session.scalars(select(TenantRow).where(TenantRow.id.in_(tenant_ids)))
        return {row.id: self._label(to_tenant(row)) for row in rows}

    async def page(self, *, query: str, limit: int, offset: int) -> tuple[list[TenantLabel], int]:
        found = await self._registry.search(
            status=None, query=query, limit=limit, offset=offset, sort="name", descending=False
        )
        return [self._label(item) for item in found], await self._registry.count(
            status=None, query=query
        )


class SqlAuditLog:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(self, entry: AuditEntry) -> None:
        self._session.add(
            AuditRow(
                id=entry.id,
                occurred_at=entry.occurred_at,
                actor_id=entry.actor_id,
                actor_email=entry.actor_email,
                action=entry.action,
                tenant_id=entry.tenant_id,
                subject=entry.subject,
                reason=entry.reason,
                details={},
            )
        )
        await self._session.flush()

    async def record_action(
        self,
        *,
        actor_id: UUID,
        actor_email: str,
        action: str,
        tenant_id: UUID | None,
        subject: str,
        reason: str,
        now: datetime,
    ) -> None:
        """For other modules, which do not know `AuditEntry`."""
        await self.record(
            AuditEntry(
                id=new_id(),
                occurred_at=now,
                actor_id=actor_id,
                actor_email=actor_email,
                action=action,
                tenant_id=tenant_id,
                subject=subject,
                reason=reason,
            )
        )

    async def count(self, *, tenant_id: UUID | None) -> int:
        statement = select(func.count()).select_from(AuditRow)
        if tenant_id is not None:
            statement = statement.where(AuditRow.tenant_id == tenant_id)
        return int(await self._session.scalar(statement) or 0)

    async def list(
        self, *, tenant_id: UUID | None, limit: int, offset: int = 0
    ) -> list[AuditEntry]:
        statement = select(AuditRow).order_by(AuditRow.occurred_at.desc(), AuditRow.id)
        if tenant_id is not None:
            statement = statement.where(AuditRow.tenant_id == tenant_id)
        return [
            AuditEntry(
                id=row.id,
                occurred_at=row.occurred_at,
                actor_id=row.actor_id,
                actor_email=row.actor_email,
                action=row.action,
                tenant_id=row.tenant_id,
                subject=row.subject,
                reason=row.reason,
            )
            for row in await self._session.scalars(statement.limit(limit).offset(offset))
        ]


class SqlOrganizationInvitationStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list(self, *, limit: int = 200, offset: int = 0) -> list[OrganizationInvitation]:
        rows = await self._session.scalars(
            select(OrganizationInvitationRow)
            .order_by(OrganizationInvitationRow.created_at.desc(), OrganizationInvitationRow.id)
            .limit(limit)
            .offset(offset)
        )
        return [to_organization_invitation(row) for row in rows]

    async def count(self) -> int:
        return int(
            await self._session.scalar(select(func.count()).select_from(OrganizationInvitationRow))
            or 0
        )

    async def has_open(self, email: str) -> bool:
        found = await self._session.scalar(
            select(OrganizationInvitationRow.id)
            .where(
                OrganizationInvitationRow.email == email,
                OrganizationInvitationRow.accepted_at.is_(None),
                OrganizationInvitationRow.revoked_at.is_(None),
            )
            .limit(1)
        )
        return found is not None

    async def get(self, invitation_id: UUID) -> OrganizationInvitation | None:
        row = await self._session.get(OrganizationInvitationRow, invitation_id)
        return None if row is None else to_organization_invitation(row)

    async def add(self, invitation: OrganizationInvitation) -> None:
        self._session.add(
            OrganizationInvitationRow(
                id=invitation.id,
                email=invitation.email,
                organization_name=invitation.organization_name,
                organization_type=invitation.organization_type,
                token_hash=None,
                invited_by=invitation.invited_by,
                created_at=invitation.created_at,
                expires_at=None,
                accepted_at=None,
                revoked_at=None,
            )
        )
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise ConflictError("an invitation is already open for this address") from exc

    async def revoke(self, invitation_id: UUID, *, now: datetime) -> None:
        await self._session.execute(
            update(OrganizationInvitationRow)
            .where(
                OrganizationInvitationRow.id == invitation_id,
                OrganizationInvitationRow.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )


class SqlOrganizationInvitationDesk:
    """Look up and close an invitation to register, for a person who is not signed in.

    Runs as the `registration` session kind with the token's hash, which is all the
    policies in migration 20261116_0008 let it see. It sets the session's row-level
    security context, so use it on a session that serves one registration.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def preview(self, token: str) -> OrganizationInvitationPreview | None:
        row = await self._open(token, now=utcnow())
        if row is None:
            return None
        return OrganizationInvitationPreview(
            email=row.email,
            organization_name=row.organization_name,
            organization_type=row.organization_type,
        )

    async def close(self, token: str, *, now: datetime) -> bool:
        row = await self._open(token, now=now)
        if row is None:
            return False
        closed = await self._session.execute(
            update(OrganizationInvitationRow)
            .where(
                OrganizationInvitationRow.id == row.id,
                OrganizationInvitationRow.accepted_at.is_(None),
            )
            .values(accepted_at=now)
        )
        return getattr(closed, "rowcount", 0) == 1

    async def _open(self, token: str, *, now: datetime) -> OrganizationInvitationRow | None:
        if not token:
            return None
        token_hash = hash_invitation_token(token)
        await apply_session_context(
            self._session,
            principal_kind="registration",
            tenant_id=None,
            tenant_ids=frozenset(),
            invitation_hash=token_hash,
        )
        row = await self._session.scalar(
            select(OrganizationInvitationRow).where(
                OrganizationInvitationRow.token_hash == token_hash
            )
        )
        if row is None or row.accepted_at is not None or row.revoked_at is not None:
            return None
        if row.expires_at is None or now >= row.expires_at:
            return None
        return row
