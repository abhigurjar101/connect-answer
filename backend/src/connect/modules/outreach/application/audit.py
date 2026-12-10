"""Sam's entries in the organization's audit log (`connect.platform.audit`).

What is recorded: hiring Sam, settings changes (which fields, never their values),
starting and pausing sending by itself, a run started by hand, saved emails and
follow-ups, lead imports (counts only), do not contact set by hand, and hot-lead
decisions. Detail holds ids, counts and short labels only: never a lead's name or address,
and never an email's text.
"""

from __future__ import annotations

from uuid import UUID

from connect.platform.audit import AuditLog, AuditRecord, DetailValue


class SamAudit:
    """Writes Sam's audit entries in the caller's transaction. Does nothing without a log,
    so tests and background jobs that do not audit need not pass one."""

    def __init__(self, log: AuditLog | None) -> None:
        self._log = log

    async def __call__(
        self,
        action: str,
        /,
        *,
        by: UUID | None,
        tenant_id: UUID,
        target_type: str = "sales_agent",
        target_id: str = "",
        **detail: DetailValue,
    ) -> None:
        if self._log is None:
            return
        await self._log.record(
            AuditRecord(
                actor_kind="user" if by is not None else "system",
                actor_id=by,
                action=f"outreach.{action}",
                target_type=target_type,
                target_id=target_id or str(tenant_id),
                detail=detail,
            )
        )
