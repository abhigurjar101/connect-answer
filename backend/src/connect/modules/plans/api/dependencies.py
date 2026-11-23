"""Composition root for the billing routes.

The host builds one `PlansRuntime` per process. It carries what billing needs from other
modules (the tenant catalog, the audit log, a person's role in a tenant) and the payment
provider, so this module imports none of them.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.integrations.ports import Payments
from connect.modules.plans.application.billing import BillingActor, BillingDesk, TenantBilling
from connect.modules.plans.application.charging import Charger
from connect.modules.plans.application.hiring import EmployeeDesk
from connect.modules.plans.application.ports import AuditRecorder
from connect.modules.plans.infrastructure.repository import (
    SqlCardStore,
    SqlInvoiceStore,
    SqlPlanStore,
    SqlSubscriptionStore,
)
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.engine import get_sessionmaker
from connect.platform.security.permissions import permissions_of
from connect.platform.security.policies import require_staff, require_tenant_access
from connect.platform.tenancy.context import apply_session_context, role_enforces_rls
from connect.platform.tenancy.directory import TenantCatalog, TenantLabel


@dataclass(frozen=True, slots=True)
class PlansRuntime:
    payments: Payments
    # FluidPay's public key and address for the card form in the browser. Not secrets.
    card_form_key: str
    card_form_url: str
    tenants: Callable[[AsyncSession], TenantCatalog]
    audit: Callable[[AsyncSession], AuditRecorder]
    # A person's role in a tenant ("owner", "admin", "member"), or None.
    member_role: Callable[[AsyncSession, UUID, UUID], Awaitable[str | None]]
    # Whether the organization has finished its own setup steps.
    setup_complete: Callable[[AsyncSession, UUID], Awaitable[bool]]
    # Sign-in emails, in lowercase, that hire an AI employee at no charge.
    free_hire_emails: frozenset[str] = frozenset()


def get_plans_runtime(request: Request) -> PlansRuntime:
    runtime = getattr(request.app.state, "plans", None)
    if not isinstance(runtime, PlansRuntime):
        raise ServiceUnavailableError("billing is not configured")
    return runtime


@dataclass(frozen=True, slots=True)
class StaffBilling:
    actor: BillingActor
    desk: BillingDesk


@dataclass(frozen=True, slots=True)
class ClientBilling:
    tenant_id: UUID
    user_id: UUID
    email: str
    administrator: bool
    organization: str
    billing: TenantBilling
    plans: SqlPlanStore
    runtime: PlansRuntime


async def _open(settings: Settings) -> AsyncSession:
    session = get_sessionmaker(settings)()
    if not await role_enforces_rls(session):
        await session.close()
        raise ServiceUnavailableError("database role bypasses row-level security")
    return session


async def get_staff_billing(
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[PlansRuntime, Depends(get_plans_runtime)],
) -> AsyncIterator[StaffBilling]:
    require_staff(principal)
    session = await _open(settings)
    try:
        await apply_session_context(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        yield StaffBilling(
            actor=BillingActor(
                user_id=principal.user_id,
                email=principal.email,
                permissions=frozenset(permissions_of(principal)),
            ),
            desk=BillingDesk(
                plans=SqlPlanStore(session),
                subscriptions=SqlSubscriptionStore(session),
                cards=SqlCardStore(session),
                invoices=SqlInvoiceStore(session),
                tenants=runtime.tenants(session),
                audit=runtime.audit(session),
            ),
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()


@dataclass(frozen=True, slots=True)
class ClientEmployees:
    tenant_id: UUID
    administrator: bool
    setup_complete: bool
    # Whether this person hires at no charge. Decided here, from their verified
    # sign-in email, never from anything the browser sends.
    complimentary: bool
    desk: EmployeeDesk
    runtime: PlansRuntime


async def employee_desk(
    session: AsyncSession, payments: Payments, checkpoint: Callable[[], Awaitable[None]]
) -> EmployeeDesk:
    subscriptions = SqlSubscriptionStore(session)
    cards = SqlCardStore(session)
    invoices = SqlInvoiceStore(session)
    return EmployeeDesk(
        plans=SqlPlanStore(session),
        subscriptions=subscriptions,
        cards=cards,
        invoices=invoices,
        charger=Charger(
            subscriptions=subscriptions,
            cards=cards,
            invoices=invoices,
            # Hiring charges one subscription directly and never lists organizations.
            tenants=_NoTenants(),
            payments=payments,
            checkpoint=checkpoint,
        ),
    )


class _NoTenants:
    async def describe(self, tenant_ids: list[UUID]) -> dict[UUID, TenantLabel]:
        return {}

    async def page(self, *, query: str, limit: int, offset: int) -> tuple[list[TenantLabel], int]:
        return [], 0


async def get_client_employees(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[PlansRuntime, Depends(get_plans_runtime)],
) -> AsyncIterator[ClientEmployees]:
    """The AI employees an organization can hire, for its own people.

    Who the person is and what they may do is settled first, as that person, under
    row-level security. The billing rows themselves are then written the way the charge
    run writes them: a tenant's own people can read their subscriptions and invoices but
    not write them, so a browser can never mark something paid.
    """
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to hire an AI employee")
    require_tenant_access(principal, tenant_id)
    session = await _open(settings)
    try:
        await apply_session_context(
            session,
            principal_kind="client",
            tenant_id=tenant_id,
            tenant_ids=principal.tenant_ids,
        )
        role = await runtime.member_role(session, tenant_id, principal.user_id)
        if role is None:
            raise PermissionDeniedError("tenant access denied")
        setup_complete = await runtime.setup_complete(session, tenant_id)
        await session.commit()

        async def as_billing() -> None:
            await apply_session_context(
                session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
            )

        async def checkpoint() -> None:
            await session.commit()
            # The row-level security settings last one transaction. Set them again.
            await as_billing()

        await as_billing()
        yield ClientEmployees(
            tenant_id=tenant_id,
            administrator=role in ("owner", "admin"),
            setup_complete=setup_complete,
            complimentary=principal.email.strip().lower() in runtime.free_hire_emails,
            desk=await employee_desk(session, runtime.payments, checkpoint),
            runtime=runtime,
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()


async def get_client_billing(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[PlansRuntime, Depends(get_plans_runtime)],
) -> AsyncIterator[ClientBilling]:
    """For a tenant's own people. Staff use the admin routes instead."""
    if principal.kind != "client":
        raise PermissionDeniedError("use the staff billing page")
    require_tenant_access(principal, tenant_id)
    session = await _open(settings)
    try:
        await apply_session_context(
            session,
            principal_kind="client",
            tenant_id=tenant_id,
            tenant_ids=principal.tenant_ids,
        )
        role = await runtime.member_role(session, tenant_id, principal.user_id)
        if role is None:
            raise PermissionDeniedError("tenant access denied")
        label = (await runtime.tenants(session).describe([tenant_id])).get(tenant_id)
        yield ClientBilling(
            tenant_id=tenant_id,
            user_id=principal.user_id,
            email=principal.email,
            administrator=role in ("owner", "admin"),
            organization=label.name if label else "",
            billing=TenantBilling(
                subscriptions=SqlSubscriptionStore(session),
                cards=SqlCardStore(session),
                invoices=SqlInvoiceStore(session),
                payments=runtime.payments,
            ),
            plans=SqlPlanStore(session),
            runtime=runtime,
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()
