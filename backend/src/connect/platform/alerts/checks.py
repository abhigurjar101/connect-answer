"""Checks on the platform itself: message delivery and database protection.

Each returns the findings that are true now. Run them as the staff session kind.
"""

from datetime import datetime

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.platform.alerts.alerts import Finding
from connect.platform.messaging.models import OutboxRow
from connect.platform.tenancy.context import role_enforces_rls


async def failed_deliveries(session: AsyncSession) -> list[Finding]:
    """Messages the worker gave up on after its last retry."""
    rows = await session.execute(
        select(OutboxRow.id, OutboxRow.tenant_id, OutboxRow.event_type, OutboxRow.attempts).where(
            OutboxRow.failed_at.is_not(None)
        )
    )
    return [
        Finding(
            rule="delivery.failed",
            key=str(row.id),
            severity="critical",
            title="A message could not be delivered",
            # The event type and count only. The payload can hold an address or a name.
            detail=f"{row.event_type} failed after {row.attempts} attempts and will not "
            "be retried.",
            tenant_id=row.tenant_id,
        )
        for row in rows
    ]


async def stalled_deliveries(session: AsyncSession, *, waiting_since: datetime) -> list[Finding]:
    """Messages no worker has tried, which means the worker is down or stuck."""
    waiting = int(
        await session.scalar(
            select(func.count())
            .select_from(OutboxRow)
            .where(
                OutboxRow.published_at.is_(None),
                OutboxRow.failed_at.is_(None),
                OutboxRow.attempts == 0,
                OutboxRow.occurred_at < waiting_since,
            )
        )
        or 0
    )
    if waiting == 0:
        return []
    return [
        Finding(
            rule="delivery.stalled",
            key="worker",
            severity="critical",
            title="The worker is not delivering messages",
            detail=f"{waiting} queued messages have not been tried. Emails are not going out. "
            "Check that the worker process is running.",
        )
    ]


_UNPROTECTED = text(
    """
    SELECT c.relname
    FROM pg_class c
    JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'tenant_id' AND NOT a.attisdropped
    WHERE c.relnamespace = 'public'::regnamespace
      AND c.relkind = 'r'
      AND NOT (c.relrowsecurity AND c.relforcerowsecurity)
    ORDER BY c.relname
    """
)


async def unprotected_tables(session: AsyncSession) -> list[Finding]:
    """A tenant-owned table without forced row-level security, or an application role
    that can bypass it. Either one means tenants are not kept apart by the database."""
    findings = [
        Finding(
            rule="database.unprotected",
            key=f"table:{name}",
            severity="critical",
            title="A tenant table is not protected",
            detail=f"Table {name} has a tenant_id column but row-level security is not "
            "enabled and forced on it.",
        )
        for name in await session.scalars(_UNPROTECTED)
    ]
    if not await role_enforces_rls(session):
        findings.append(
            Finding(
                rule="database.unprotected",
                key="role",
                severity="critical",
                title="The application database role can bypass tenant protection",
                detail="The role the application connects as is a superuser or has BYPASSRLS. "
                "Set CONNECT_DATABASE_URL to the connect_app role.",
            )
        )
    return findings
