"""Composition root for tenant HTTP routes."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.tenants.application.services import (
    AddMembership,
    CreateTenant,
    GetTenant,
    ListTenants,
)
from connect.modules.tenants.infrastructure.repository import (
    SqlMembershipRepository,
    SqlTenantRepository,
)
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.messaging.outbox import SqlOutbox
from connect.platform.persistence.engine import get_sessionmaker
from connect.platform.tenancy.context import apply_session_context, role_enforces_rls


@dataclass(frozen=True, slots=True)
class TenantHandlers:
    create_tenant: CreateTenant
    get_tenant: GetTenant
    list_tenants: ListTenants
    add_membership: AddMembership


def build_handlers(session: AsyncSession) -> TenantHandlers:
    tenants = SqlTenantRepository(session)
    memberships = SqlMembershipRepository(session)
    outbox = SqlOutbox(session)
    return TenantHandlers(
        create_tenant=CreateTenant(tenants, outbox),
        get_tenant=GetTenant(tenants),
        list_tenants=ListTenants(tenants),
        add_membership=AddMembership(tenants, memberships, outbox),
    )


async def get_handlers(
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AsyncIterator[TenantHandlers]:
    session = get_sessionmaker(settings)()
    try:
        if not await role_enforces_rls(session):
            raise ServiceUnavailableError("database role bypasses row-level security")
        active_tenant = next(iter(sorted(principal.tenant_ids)), None)
        await apply_session_context(
            session,
            principal_kind=principal.kind,
            tenant_id=active_tenant,
            tenant_ids=principal.tenant_ids,
        )
        yield build_handlers(session)
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()
