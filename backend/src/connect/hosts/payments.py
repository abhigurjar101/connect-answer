"""Builds the payment provider, and the pieces of other modules that billing needs.

The plans module does not import the tenants module. The hosts join them here.
"""

from uuid import UUID

from sqlalchemy.orm import Session

from connect.integrations.payments.fluidpay.client import FluidPayPayments
from connect.modules.identity.infrastructure.people import SqlPeopleDirectory
from connect.modules.plans.application.ports import AuditRecorder
from connect.modules.plans.infrastructure.repository import SqlSubscriptionStore
from connect.modules.tenants.api.setup_dependencies import build_setup_handlers
from connect.modules.tenants.application.setup import Actor
from connect.modules.tenants.infrastructure.setup_repository import SqlMemberStore
from connect.modules.tenants.infrastructure.staff_repository import SqlAuditLog
from connect.platform.config.settings import Settings


def build_payments(settings: Settings) -> FluidPayPayments:
    return FluidPayPayments(api_key=settings.fluidpay_api_key, base_url=settings.fluidpay_base_url)


class _Audit:
    def __init__(self, session: Session) -> None:
        self.record = SqlAuditLog(session).record_action


def audit_recorder(session: Session) -> AuditRecorder:
    return _Audit(session)


def member_role(session: Session, tenant_id: UUID, user_id: UUID) -> str | None:
    membership = SqlMemberStore(session).get(tenant_id, user_id)
    return None if membership is None else membership.role


def setup_complete(session: Session, tenant_id: UUID) -> bool:
    """Whether the organization has finished every setup step of its own: each one is
    completed or, where that is allowed, skipped."""
    handlers = build_setup_handlers(
        session,
        # Read-only, and the caller has already checked who is asking.
        actor=Actor(user_id=UUID(int=0), is_staff=True, role=None),
        tenant_id=tenant_id,
        directory=SqlPeopleDirectory(session),
    )
    _tenant, checklist = handlers.setup.checklist(handlers.actor, tenant_id)
    return checklist.completed == checklist.total


def has_employee(session: Session, tenant_id: UUID, key: str) -> bool:
    """Whether the organization is paying for this AI employee and may use it."""
    subscription = SqlSubscriptionStore(session).get(tenant_id, key)
    return subscription is not None and subscription.gives_access
