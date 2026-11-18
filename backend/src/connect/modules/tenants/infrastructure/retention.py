"""Remove organizations that were never set up."""

from uuid import UUID

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.tenants.infrastructure.models import TenantRow


async def remove_unverified_organizations(session: AsyncSession, tenant_ids: list[UUID]) -> int:
    """Delete these organizations if they are still waiting for verification. They have no
    database yet (D22); their pending registrations go with them (ON DELETE CASCADE)."""
    if not tenant_ids:
        return 0
    result = await session.execute(
        delete(TenantRow).where(
            TenantRow.id.in_(tenant_ids), TenantRow.lifecycle_status == "pending_verification"
        )
    )
    count = getattr(result, "rowcount", 0)
    return count if isinstance(count, int) else 0
