"""Checks on tenants for staff alerts. Run them as the staff session kind."""

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.tenants.infrastructure.models import TenantRow
from connect.modules.tenants.infrastructure.staff_repository import OrganizationInvitationRow
from connect.platform.alerts.alerts import Finding


async def waiting_approvals(session: AsyncSession, *, asked_before: datetime) -> list[Finding]:
    """Organizations that asked to go live before `asked_before` and still wait."""
    asked_at = func.coalesce(TenantRow.go_live_requested_at, TenantRow.updated_at)
    rows = await session.execute(
        select(TenantRow.id, TenantRow.name, TenantRow.code, asked_at.label("asked_at")).where(
            TenantRow.lifecycle_status == "pending_approval", asked_at < asked_before
        )
    )
    return [
        Finding(
            rule="approval.waiting",
            key=str(row.id),
            severity="warning",
            title=f"{row.name} is waiting for approval",
            detail=f"{row.name} ({row.code}) asked to go live on "
            f"{row.asked_at:%d %b %Y} and has not been approved or returned.",
            tenant_id=row.id,
        )
        for row in rows
    ]


async def expired_invitations(session: AsyncSession, *, now: datetime) -> list[Finding]:
    """Invitations to register that ran out before the organization used them."""
    rows = await session.execute(
        select(OrganizationInvitationRow.id, OrganizationInvitationRow.organization_name).where(
            OrganizationInvitationRow.accepted_at.is_(None),
            OrganizationInvitationRow.revoked_at.is_(None),
            OrganizationInvitationRow.expires_at.is_not(None),
            OrganizationInvitationRow.expires_at < now,
        )
    )
    return [
        Finding(
            rule="invitation.expired",
            key=str(row.id),
            severity="info",
            title=f"The invitation to {row.organization_name} expired",
            detail="They did not register in time. Resend the invitation or revoke it.",
        )
        for row in rows
    ]
