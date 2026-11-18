"""SQL repositories for tenants and memberships."""

from uuid import UUID

from sqlalchemy import select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.tenants.domain.membership import Membership, MembershipRole
from connect.modules.tenants.domain.tenant import (
    OrganizationType,
    Tenant,
    TenantId,
    new_tenant_code,
    parse_lifecycle_status,
    parse_organization_type,
)
from connect.modules.tenants.infrastructure.fleet import new_tenant_key, queue_provisioning
from connect.modules.tenants.infrastructure.models import MembershipRow, TenantRow
from connect.platform.common.errors import ConflictError, ValidationError


def _role(value: str) -> MembershipRole:
    if value == "owner":
        return "owner"
    if value == "admin":
        return "admin"
    return "member"


def to_tenant(row: TenantRow) -> Tenant:
    return Tenant(
        id=TenantId(row.id),
        name=row.name,
        slug=row.slug,
        healthcare_enabled=row.healthcare_enabled,
        created_at=row.created_at,
        updated_at=row.updated_at,
        code=row.code,
        organization_type=_organization_type(row.organization_type),
        lifecycle_status=parse_lifecycle_status(row.lifecycle_status),
        approved_at=row.approved_at,
    )


def _organization_type(value: str) -> OrganizationType:
    try:
        return parse_organization_type(value)
    except ValidationError:
        return "business"


def to_membership(row: MembershipRow) -> Membership:
    return Membership(
        id=row.id,
        tenant_id=TenantId(row.tenant_id),
        user_id=row.user_id,
        role=_role(row.role),
        created_at=row.created_at,
    )


class SqlTenantRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, tenant: Tenant) -> None:
        self._session.add(
            TenantRow(
                id=tenant.id.value,
                name=tenant.name,
                slug=tenant.slug,
                healthcare_enabled=tenant.healthcare_enabled,
                created_at=tenant.created_at,
                updated_at=tenant.updated_at,
                code=tenant.code or new_tenant_code(),
                organization_type=tenant.organization_type,
                lifecycle_status=tenant.lifecycle_status,
                key=new_tenant_key(tenant.slug),
                status="provisioning",
            )
        )
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise ConflictError("slug already exists") from exc
        await queue_provisioning(self._session, tenant.id.value, now=tenant.created_at)

    async def get(self, tenant_id: TenantId) -> Tenant | None:
        row = await self._session.get(TenantRow, tenant_id.value)
        if row is None:
            return None
        return to_tenant(row)

    async def get_by_slug(self, slug: str) -> Tenant | None:
        row = await self._session.scalar(select(TenantRow).where(TenantRow.slug == slug))
        if row is None:
            return None
        return to_tenant(row)

    async def list_window(
        self,
        *,
        tenant_ids: frozenset[UUID] | None,
        limit: int,
        cursor: UUID | None,
    ) -> list[Tenant]:
        statement = select(TenantRow).order_by(TenantRow.created_at, TenantRow.id)
        if tenant_ids is not None:
            statement = statement.where(TenantRow.id.in_(tenant_ids))
        if cursor is not None:
            current = await self._session.get(TenantRow, cursor)
            if current is not None:
                statement = statement.where(
                    tuple_(TenantRow.created_at, TenantRow.id)
                    > tuple_(current.created_at, current.id)
                )
        rows = (await self._session.scalars(statement.limit(limit + 1))).all()
        return [to_tenant(row) for row in rows]


class SqlMembershipRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, membership: Membership) -> None:
        self._session.add(
            MembershipRow(
                id=membership.id,
                tenant_id=membership.tenant_id.value,
                user_id=membership.user_id,
                role=membership.role,
                created_at=membership.created_at,
            )
        )
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise ConflictError("membership already exists") from exc

    async def get_by_user(self, tenant_id: TenantId, user_id: UUID) -> Membership | None:
        row = await self._session.scalar(
            select(MembershipRow).where(
                MembershipRow.tenant_id == tenant_id.value,
                MembershipRow.user_id == user_id,
            )
        )
        if row is None:
            return None
        return to_membership(row)
