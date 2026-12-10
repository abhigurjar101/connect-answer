"""Staff work on the platform database (the AI usage meter, the job store), with every change
written to the staff audit log.

A staff route takes `StaffOps`: the caller's staff permissions, a session on the platform
database and the staff audit log on the control plane. Both commit together at the end of
the request, the platform first; when either fails, both roll back. The host sets
`app.state.staff_audit` to build the audit log on a control-plane session, so the platform
imports no module.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Protocol
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.permissions import Permission, permissions_of
from connect.platform.security.policies import require_staff
from connect.platform.tenancy.context import apply_session_context


class StaffAudit(Protocol):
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
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class StaffOps:
    user_id: UUID
    email: str
    permissions: frozenset[Permission]
    platform: AsyncSession
    audit: StaffAudit
    control: AsyncSession | None = None
    """The control-plane session (staff context applied), for staff records kept there."""

    def require(self, permission: Permission) -> None:
        if permission not in self.permissions:
            raise PermissionDeniedError("your staff role does not allow this")


async def get_staff_ops(
    request: Request,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AsyncIterator[StaffOps]:
    require_staff(principal)
    factory: Callable[[AsyncSession], StaffAudit] | None = getattr(
        request.app.state, "staff_audit", None
    )
    if factory is None:
        raise ServiceUnavailableError("the staff audit log is not configured")
    databases = get_databases(settings)
    control = databases.control_plane()
    platform = databases.platform()
    try:
        await apply_session_context(
            control, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        yield StaffOps(
            user_id=principal.user_id,
            email=principal.email,
            permissions=permissions_of(principal),
            platform=platform,
            audit=factory(control),
            control=control,
        )
        await platform.commit()
        await control.commit()
    except Exception:
        await platform.rollback()
        await control.rollback()
        raise
    finally:
        await platform.close()
        await control.close()
