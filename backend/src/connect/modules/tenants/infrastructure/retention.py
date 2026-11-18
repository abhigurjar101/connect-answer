"""Remove organizations whose owner never verified their email."""

from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from connect.modules.tenants.infrastructure.models import MembershipRow, TenantRow


def remove_unverified_organizations(session: Session, owner_user_ids: list[UUID]) -> int:
    """Delete tenants still pending verification that these people own, and all of these
    people's memberships. Needs the staff session kind. Returns the tenants removed."""
    if not owner_user_ids:
        return 0
    pending = list(
        session.scalars(
            select(TenantRow.id)
            .join(MembershipRow, MembershipRow.tenant_id == TenantRow.id)
            .where(
                MembershipRow.user_id.in_(owner_user_ids),
                MembershipRow.role == "owner",
                TenantRow.lifecycle_status == "pending_verification",
            )
        )
    )
    session.execute(delete(MembershipRow).where(MembershipRow.user_id.in_(owner_user_ids)))
    if not pending:
        return 0
    session.execute(delete(MembershipRow).where(MembershipRow.tenant_id.in_(pending)))
    result = session.execute(delete(TenantRow).where(TenantRow.id.in_(pending)))
    count = getattr(result, "rowcount", 0)
    return count if isinstance(count, int) else 0
