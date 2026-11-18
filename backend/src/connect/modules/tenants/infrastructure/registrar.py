"""Create the tenant for a new sign-up, and move it on once the email is verified.

Both run before anyone is signed in, so they use the `registration` session kind. The
policies for that kind are in migration 20261116_0006.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.tenants.domain.tenant import (
    TenantId,
    is_medical,
    new_tenant_code,
    parse_organization_type,
    slug_from_name,
    validate_name,
)
from connect.modules.tenants.infrastructure.fleet import new_tenant_key, queue_provisioning
from connect.modules.tenants.infrastructure.models import MembershipRow, TenantRow
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.tenancy.context import apply_session_context
from connect.platform.tenancy.directory import RegisteredOrganization


class SqlOrganizationRegistrar:
    """Sets the session's row-level security context. Use it on a session that serves
    one sign-up and nobody else."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def check(self, *, name: str, organization_type: str) -> None:
        validate_name(name)
        parse_organization_type(organization_type)

    async def open(
        self,
        *,
        name: str,
        organization_type: str,
        owner_user_id: UUID,
        now: datetime,
    ) -> RegisteredOrganization:
        cleaned = validate_name(name)
        kind = parse_organization_type(organization_type)
        tenant_id = TenantId.new().value
        code = new_tenant_code()
        # No tenant list: only the registration policies can pass, and they allow this
        # one tenant and this one owner.
        await apply_session_context(
            self._session,
            principal_kind="registration",
            tenant_id=tenant_id,
            tenant_ids=frozenset(),
            user_id=owner_user_id,
        )
        self._session.add(
            TenantRow(
                id=tenant_id,
                name=cleaned,
                slug=slug_from_name(cleaned),
                healthcare_enabled=is_medical(kind),
                created_at=now,
                updated_at=now,
                code=code,
                organization_type=kind,
                lifecycle_status="pending_verification",
                key=new_tenant_key(slug_from_name(cleaned)),
                status="provisioning",
            )
        )
        await self._session.flush()
        self._session.add(
            MembershipRow(
                id=new_id(),
                tenant_id=tenant_id,
                user_id=owner_user_id,
                role="owner",
                created_at=now,
            )
        )
        await self._session.flush()
        return RegisteredOrganization(tenant_id=tenant_id, code=code, name=cleaned)

    async def start_onboarding(self, owner_user_id: UUID) -> int:
        await apply_session_context(
            self._session,
            principal_kind="registration",
            tenant_id=None,
            tenant_ids=frozenset(),
            user_id=owner_user_id,
        )
        owned = (
            await self._session.scalars(
                select(MembershipRow.tenant_id).where(
                    MembershipRow.user_id == owner_user_id, MembershipRow.role == "owner"
                )
            )
        ).all()
        moved = 0
        for tenant_id in owned:
            # The update policy needs the row to be readable, so name the tenant here.
            await apply_session_context(
                self._session,
                principal_kind="registration",
                tenant_id=tenant_id,
                tenant_ids=frozenset({tenant_id}),
                user_id=owner_user_id,
            )
            result = await self._session.execute(
                update(TenantRow)
                .where(
                    TenantRow.id == tenant_id,
                    TenantRow.lifecycle_status == "pending_verification",
                )
                .values(lifecycle_status="onboarding")
            )
            count = getattr(result, "rowcount", 0)
            if isinstance(count, int) and count:
                moved += count
                # Verified: now the organization gets its own database.
                await queue_provisioning(self._session, tenant_id, now=utcnow())
        await apply_session_context(
            self._session,
            principal_kind="registration",
            tenant_id=None,
            tenant_ids=frozenset(),
        )
        return moved
