"""Composition root for the routes under `/tenants/{tenant_id}/...`.

The tenant comes from the path. It is checked against the principal's own tenant list.
People, memberships and invitations are in the control plane; the business profile,
branches and onboarding choices are in the tenant's own database (ADR-002).
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.tenants.application.custom_roles import Roles
from connect.modules.tenants.application.people import People
from connect.modules.tenants.application.permissions import PersonPermissions
from connect.modules.tenants.application.setup import Actor, OrganizationSetup
from connect.modules.tenants.application.setup_ports import HealthcareSetupSource
from connect.modules.tenants.application.staff_profiles import StaffProfiles
from connect.modules.tenants.infrastructure.module_repository import SqlModuleStore
from connect.modules.tenants.infrastructure.permission_repository import SqlPermissionStore
from connect.modules.tenants.infrastructure.role_repository import SqlRoleStore
from connect.modules.tenants.infrastructure.setup_repository import (
    SqlBranchStore,
    SqlInvitationStore,
    SqlMemberStore,
    SqlProfileStore,
    SqlSkipStore,
    SqlTenantLifecycle,
)
from connect.modules.tenants.infrastructure.staff_profile_repository import SqlStaffProfileStore
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.messaging.outbox import SqlOutbox
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access
from connect.platform.tenancy.context import apply_session_context, role_enforces_rls
from connect.platform.tenancy.directory import ModuleAccess, PeopleDirectory

PeopleDirectoryFactory = Callable[[AsyncSession], PeopleDirectory]
HealthcareSetupFactory = Callable[[AsyncSession], HealthcareSetupSource]


@dataclass(frozen=True, slots=True)
class TenantRuntime:
    """Built once per process by the host."""

    people_directory: PeopleDirectoryFactory
    # What the other modules hold of a medical organization's setup (order types,
    # doctors, payers, fee schedules, code catalogs), on the tenant's session. None:
    # Healthcare Core readiness shows nothing set up.
    healthcare_setup: HealthcareSetupFactory | None = None


@dataclass(frozen=True, slots=True)
class SetupHandlers:
    actor: Actor
    tenant_id: UUID
    setup: OrganizationSetup
    people: People
    permissions: PersonPermissions
    modules: ModuleAccess
    roles: Roles
    staff_profiles: StaffProfiles


def build_setup_handlers(
    session: AsyncSession,
    *,
    tenant_session: AsyncSession,
    actor: Actor,
    tenant_id: UUID,
    directory: PeopleDirectory,
    healthcare: HealthcareSetupFactory | None = None,
) -> SetupHandlers:
    # People and their invitations live in the organization's own database (D30); so do
    # the invitation emails it queues. Setup's notices to staff stay on the control plane.
    members = SqlMemberStore(tenant_session)
    invitations = SqlInvitationStore(tenant_session)
    outbox = SqlOutbox(session)
    # Changes to who belongs and what they may do go in the organization's audit log.
    audit = SqlAuditLog(tenant_session)
    roles = SqlRoleStore(tenant_session)
    branches = SqlBranchStore(tenant_session)
    return SetupHandlers(
        actor=actor,
        tenant_id=tenant_id,
        setup=OrganizationSetup(
            tenants=SqlTenantLifecycle(session),
            profiles=SqlProfileStore(tenant_session),
            branches=branches,
            skips=SqlSkipStore(tenant_session),
            members=members,
            invitations=invitations,
            outbox=outbox,
            links=branches,
            healthcare=healthcare(tenant_session) if healthcare else None,
        ),
        people=People(
            members=members,
            invitations=invitations,
            directory=directory,
            outbox=SqlOutbox(tenant_session),
            audit=audit,
            roles=roles,
        ),
        permissions=PersonPermissions(
            members=members, permissions=SqlPermissionStore(tenant_session), audit=audit
        ),
        modules=SqlModuleStore(session),
        roles=Roles(roles=roles, audit=audit),
        staff_profiles=StaffProfiles(
            profiles=SqlStaffProfileStore(tenant_session), members=members, directory=directory
        ),
    )


def get_tenant_runtime(request: Request) -> TenantRuntime:
    runtime = getattr(request.app.state, "tenants", None)
    if not isinstance(runtime, TenantRuntime):
        raise ServiceUnavailableError("tenant administration is not configured")
    return runtime


async def get_setup_handlers(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[TenantRuntime, Depends(get_tenant_runtime)],
) -> AsyncIterator[SetupHandlers]:
    require_tenant_access(principal, tenant_id)
    databases = get_databases(settings)
    session = databases.control_plane()
    try:
        if not await role_enforces_rls(session):
            raise ServiceUnavailableError("database role bypasses row-level security")
        await apply_session_context(
            session,
            principal_kind=principal.kind,
            tenant_id=tenant_id,
            tenant_ids=principal.tenant_ids,
        )
        async with databases.tenant(tenant_id) as tenant_session:
            if principal.kind == "staff":
                actor = Actor(user_id=principal.user_id, is_staff=True, role=None)
            else:
                membership = await SqlMemberStore(tenant_session).get(tenant_id, principal.user_id)
                if membership is None:
                    raise PermissionDeniedError("tenant access denied")
                actor = Actor(user_id=principal.user_id, is_staff=False, role=membership.role)
            yield build_setup_handlers(
                session,
                tenant_session=tenant_session,
                actor=actor,
                tenant_id=tenant_id,
                directory=runtime.people_directory(tenant_session),
                healthcare=runtime.healthcare_setup,
            )
            await tenant_session.commit()
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()
