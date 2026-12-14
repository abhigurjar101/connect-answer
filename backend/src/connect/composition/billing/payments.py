"""Builds the payment provider, and the pieces of other modules that billing needs.

The plans module does not import the tenants module. The hosts join them here.
"""

from collections.abc import Awaitable, Callable
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.integrations.payments.fluidpay.client import FluidPayPayments
from connect.modules.identity.infrastructure.people import SqlPeopleDirectory
from connect.modules.plans.application.ports import AuditRecorder
from connect.modules.plans.infrastructure.repository import SqlSubscriptionStore
from connect.modules.tenants.api.setup_dependencies import build_setup_handlers
from connect.modules.tenants.application.setup import Actor
from connect.modules.tenants.infrastructure.setup_repository import SqlMemberStore
from connect.modules.tenants.infrastructure.staff_repository import SqlAuditLog
from connect.platform.common.errors import TenantStateError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import Databases


def build_payments(settings: Settings) -> FluidPayPayments:
    return FluidPayPayments(api_key=settings.fluidpay_api_key, base_url=settings.fluidpay_base_url)


class _Audit:
    def __init__(self, session: AsyncSession) -> None:
        self.record = SqlAuditLog(session).record_action


def audit_recorder(session: AsyncSession) -> AuditRecorder:
    return _Audit(session)


def member_role_for(
    databases: Databases,
) -> Callable[[AsyncSession, UUID, UUID], Awaitable[str | None]]:
    """The person's role in the organization, read from its own database (D30). The
    control-plane session the callers pass is not needed for it."""

    async def member_role(_control: AsyncSession, tenant_id: UUID, user_id: UUID) -> str | None:
        try:
            async with databases.tenant(tenant_id, require_serving=False) as tenant_session:
                membership = await SqlMemberStore(tenant_session).get(tenant_id, user_id)
                await tenant_session.rollback()
        except TenantStateError:
            return None
        return None if membership is None else membership.role

    return member_role


def setup_check(databases: Databases) -> Callable[[AsyncSession, UUID], Awaitable[bool]]:
    """Whether the organization has finished every setup step of its own: each one is
    completed or, where that is allowed, skipped. `session` is the control plane; the
    profile and branches are read from the organization's own database."""

    async def setup_complete(session: AsyncSession, tenant_id: UUID) -> bool:
        try:
            async with databases.tenant(tenant_id, require_serving=False) as tenant_session:
                handlers = build_setup_handlers(
                    session,
                    tenant_session=tenant_session,
                    # Read-only, and the caller has already checked who is asking.
                    actor=Actor(user_id=UUID(int=0), is_staff=True, role=None),
                    tenant_id=tenant_id,
                    directory=SqlPeopleDirectory(tenant_session),
                )
                _tenant, checklist = await handlers.setup.checklist(handlers.actor, tenant_id)
                await tenant_session.rollback()
        except TenantStateError:
            return False
        return checklist.completed == checklist.total

    return setup_complete


async def has_employee(session: AsyncSession, tenant_id: UUID, key: str) -> bool:
    """Whether the organization is paying for this AI employee and may use it."""
    subscription = await SqlSubscriptionStore(session).get(tenant_id, key)
    return subscription is not None and subscription.gives_access
