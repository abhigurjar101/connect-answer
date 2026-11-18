"""Composition root for the routes under `/tenants/{tenant_id}/...`.

The tenant comes from the path. It is checked against the principal's own tenant list.
People, memberships and invitations are in the control plane; the business profile,
branches and onboarding choices are in the tenant's own database (ADR-002).
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from connect.modules.tenants.application.people import People
from connect.modules.tenants.application.setup import Actor, OrganizationSetup
from connect.modules.tenants.infrastructure.module_repository import SqlModuleStore
from connect.modules.tenants.infrastructure.setup_repository import (
    SqlBranchStore,
    SqlInvitationStore,
    SqlMemberStore,
    SqlProfileStore,
    SqlSkipStore,
    SqlTenantLifecycle,
)
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.messaging.outbox import SqlOutbox
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access
from connect.platform.tenancy.context import apply_session_context, role_enforces_rls
from connect.platform.tenancy.directory import ModuleAccess, PeopleDirectory

PeopleDirectoryFactory = Callable[[Session], PeopleDirectory]


@dataclass(frozen=True, slots=True)
class TenantRuntime:
    """Built once per process by the host."""

    people_directory: PeopleDirectoryFactory


@dataclass(frozen=True, slots=True)
class SetupHandlers:
    actor: Actor
    tenant_id: UUID
    setup: OrganizationSetup
    people: People
    modules: ModuleAccess


def build_setup_handlers(
    session: Session,
    *,
    tenant_session: Session,
    actor: Actor,
    tenant_id: UUID,
    directory: PeopleDirectory,
) -> SetupHandlers:
    members = SqlMemberStore(session)
    invitations = SqlInvitationStore(session)
    outbox = SqlOutbox(session)
    return SetupHandlers(
        actor=actor,
        tenant_id=tenant_id,
        setup=OrganizationSetup(
            tenants=SqlTenantLifecycle(session),
            profiles=SqlProfileStore(tenant_session),
            branches=SqlBranchStore(tenant_session),
            skips=SqlSkipStore(tenant_session),
            members=members,
            invitations=invitations,
            outbox=outbox,
        ),
        people=People(members=members, invitations=invitations, directory=directory, outbox=outbox),
        modules=SqlModuleStore(session),
    )


def get_tenant_runtime(request: Request) -> TenantRuntime:
    runtime = getattr(request.app.state, "tenants", None)
    if not isinstance(runtime, TenantRuntime):
        raise ServiceUnavailableError("tenant administration is not configured")
    return runtime


def get_setup_handlers(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[TenantRuntime, Depends(get_tenant_runtime)],
) -> Iterator[SetupHandlers]:
    require_tenant_access(principal, tenant_id)
    databases = get_databases(settings)
    session = databases.control_plane()
    try:
        if not role_enforces_rls(session):
            raise ServiceUnavailableError("database role bypasses row-level security")
        apply_session_context(
            session,
            principal_kind=principal.kind,
            tenant_id=tenant_id,
            tenant_ids=principal.tenant_ids,
        )
        if principal.kind == "staff":
            actor = Actor(user_id=principal.user_id, is_staff=True, role=None)
        else:
            membership = SqlMemberStore(session).get(tenant_id, principal.user_id)
            if membership is None:
                raise PermissionDeniedError("tenant access denied")
            actor = Actor(user_id=principal.user_id, is_staff=False, role=membership.role)
        with databases.tenant(tenant_id) as tenant_session:
            yield build_setup_handlers(
                session,
                tenant_session=tenant_session,
                actor=actor,
                tenant_id=tenant_id,
                directory=runtime.people_directory(session),
            )
            tenant_session.commit()
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
