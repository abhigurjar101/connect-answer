"""Staff portal routes, under `/admin`. Staff sign in with Entra; a client session is refused.

Each use case checks the caller's permission. What a role may do is defined once, in
`connect.platform.security.permissions`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.tenants.api.setup_dependencies import (
    SetupHandlers,
    TenantRuntime,
    build_setup_handlers,
    get_tenant_runtime,
)
from connect.modules.tenants.api.setup_schemas import (
    BranchResponse,
    InvitationResponse,
    MemberResponse,
    ProfileResponse,
    SectionResponse,
)
from connect.modules.tenants.application.modules import ModuleDesk, TenantModules
from connect.modules.tenants.application.roles import MemberRow, RoleDirectory
from connect.modules.tenants.application.setup import Actor
from connect.modules.tenants.application.staff import StaffActor, StaffDesk
from connect.modules.tenants.domain.lifecycle import AuditEntry, OrganizationInvitation
from connect.modules.tenants.domain.modules import CATALOG
from connect.modules.tenants.domain.roles import (
    CAPABILITIES,
    ROLE_DESCRIPTIONS,
    TENANT_ROLES,
    capabilities_of,
    role_label,
)
from connect.modules.tenants.domain.tenant import ORGANIZATION_TYPE_LABELS, Tenant
from connect.modules.tenants.infrastructure.module_repository import SqlModuleStore
from connect.modules.tenants.infrastructure.staff_repository import (
    DatabaseAdministrators,
    SqlAuditLog,
    SqlMembershipRegister,
    SqlOrganizationInvitationStore,
    SqlTenantRegistry,
)
from connect.platform.alerts.alerts import RULES, Alert
from connect.platform.alerts.store import ALERT_STATES, SqlAlertStore
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    TenantStateError,
    ValidationError,
)
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.messaging.outbox import SqlOutbox
from connect.platform.persistence.databases import Databases, get_databases
from connect.platform.security.permissions import (
    PERMISSION_LABELS,
    ROLE_LABELS,
    ROLE_PERMISSIONS,
    permissions_of,
)
from connect.platform.security.policies import require_staff
from connect.platform.tenancy.context import apply_session_context, role_enforces_rls
from connect.platform.tenancy.directory import PeopleDirectory

router = APIRouter(prefix="/admin", tags=["staff"])


@dataclass(frozen=True, slots=True)
class StaffHandlers:
    actor: StaffActor
    desk: StaffDesk
    modules: ModuleDesk
    alerts: SqlAlertStore
    session: AsyncSession
    people: PeopleDirectory
    # Each organization's own setup (profile, branches) is in its own database.
    databases: Databases


def build_staff_desk(session: AsyncSession, databases: Databases) -> StaffDesk:
    return StaffDesk(
        tenants=SqlTenantRegistry(session),
        administrators=DatabaseAdministrators(databases),
        audit=SqlAuditLog(session),
        invitations=SqlOrganizationInvitationStore(session),
        outbox=SqlOutbox(session),
    )


async def get_staff_handlers(
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[TenantRuntime, Depends(get_tenant_runtime)],
) -> AsyncIterator[StaffHandlers]:
    require_staff(principal)
    databases = get_databases(settings)
    session = databases.control_plane()
    try:
        if not await role_enforces_rls(session):
            raise ServiceUnavailableError("database role bypasses row-level security")
        await apply_session_context(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        people = runtime.people_directory(session)
        yield StaffHandlers(
            actor=StaffActor(
                user_id=principal.user_id,
                email=principal.email,
                permissions=frozenset(permissions_of(principal)),
            ),
            desk=build_staff_desk(session, databases),
            modules=ModuleDesk(
                tenants=SqlTenantRegistry(session),
                modules=SqlModuleStore(session),
                audit=SqlAuditLog(session),
            ),
            alerts=SqlAlertStore(session),
            session=session,
            people=people,
            databases=databases,
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()


Handlers = Annotated[StaffHandlers, Depends(get_staff_handlers)]


class StaffMeResponse(BaseModel):
    email: str
    roles: list[str]
    permissions: list[str]


class TenantSummary(BaseModel):
    id: UUID
    name: str
    code: str
    organization_type: str
    organization_type_label: str
    medical: bool
    lifecycle_status: str
    created_at: datetime
    approved_at: datetime | None

    @classmethod
    def of(cls, tenant: Tenant) -> TenantSummary:
        return cls(
            id=tenant.id.value,
            name=tenant.name,
            code=tenant.code,
            organization_type=tenant.organization_type,
            organization_type_label=ORGANIZATION_TYPE_LABELS[tenant.organization_type],
            medical=tenant.healthcare_enabled,
            lifecycle_status=tenant.lifecycle_status,
            created_at=tenant.created_at,
            approved_at=tenant.approved_at,
        )


class TenantListResponse(BaseModel):
    items: list[TenantSummary]
    total: int
    counts: dict[str, int]


class AuditResponse(BaseModel):
    id: UUID
    occurred_at: datetime
    actor_email: str
    action: str
    tenant_id: UUID | None
    subject: str
    reason: str

    @classmethod
    def of(cls, entry: AuditEntry) -> AuditResponse:
        return cls(
            id=entry.id,
            occurred_at=entry.occurred_at,
            actor_email=entry.actor_email,
            action=entry.action,
            tenant_id=entry.tenant_id,
            subject=entry.subject,
            reason=entry.reason,
        )


class TenantDetailResponse(BaseModel):
    tenant: TenantSummary
    percent: int
    can_request_go_live: bool
    sections: list[SectionResponse]
    profile: ProfileResponse
    branches: list[BranchResponse]
    members: list[MemberResponse]
    invitations: list[InvitationResponse]
    history: list[AuditResponse]


class ActionBody(BaseModel):
    action: str = Field(max_length=40)
    reason: str = Field(max_length=600)


class OrganizationInviteBody(BaseModel):
    email: str = Field(max_length=254)
    organization_name: str = Field(max_length=300)
    organization_type: str = Field(max_length=60)
    reason: str = Field(max_length=600)


class ReasonBody(BaseModel):
    reason: str = Field(max_length=600)


class OrganizationInvitationResponse(BaseModel):
    id: UUID
    email: str
    organization_name: str
    organization_type: str
    state: str
    created_at: datetime
    expires_at: datetime | None

    @classmethod
    def of(cls, item: OrganizationInvitation, *, now: datetime) -> OrganizationInvitationResponse:
        return cls(
            id=item.id,
            email=item.email,
            organization_name=item.organization_name,
            organization_type=item.organization_type,
            state=item.state(now=now),
            created_at=item.created_at,
            expires_at=item.expires_at,
        )


class AuditPageResponse(BaseModel):
    items: list[AuditResponse]
    total: int


class OrganizationInvitationPageResponse(BaseModel):
    items: list[OrganizationInvitationResponse]
    total: int


class AlertResponse(BaseModel):
    id: UUID
    rule: str
    rule_label: str
    severity: str
    title: str
    detail: str
    tenant_id: UUID | None
    state: str
    first_seen_at: datetime
    last_seen_at: datetime
    resolved_at: datetime | None
    acknowledged_at: datetime | None
    acknowledged_email: str

    @classmethod
    def of(cls, alert: Alert) -> AlertResponse:
        return cls(
            id=alert.id,
            rule=alert.rule,
            rule_label=RULES.get(alert.rule, alert.rule),
            severity=alert.severity,
            title=alert.title,
            detail=alert.detail,
            tenant_id=alert.tenant_id,
            state=alert.state,
            first_seen_at=alert.first_seen_at,
            last_seen_at=alert.last_seen_at,
            resolved_at=alert.resolved_at,
            acknowledged_at=alert.acknowledged_at,
            acknowledged_email=alert.acknowledged_email,
        )


class AlertPageResponse(BaseModel):
    items: list[AlertResponse]
    total: int
    # Open alerts by severity, whatever the filter.
    open: dict[str, int]


class LabelledItem(BaseModel):
    key: str
    label: str


class RoleInfo(BaseModel):
    key: str
    label: str
    description: str
    # Keys of what the role may do, from the list beside it.
    grants: list[str]


class RolesResponse(BaseModel):
    staff_permissions: list[LabelledItem]
    staff_roles: list[RoleInfo]
    tenant_capabilities: list[LabelledItem]
    tenant_roles: list[RoleInfo]


class MemberRoleResponse(BaseModel):
    tenant_id: UUID
    tenant_name: str
    tenant_code: str
    user_id: UUID
    full_name: str
    email: str
    role: str
    role_label: str
    joined_at: datetime

    @classmethod
    def of(cls, item: MemberRow) -> MemberRoleResponse:
        return cls(
            tenant_id=item.record.tenant_id,
            tenant_name=item.record.tenant_name,
            tenant_code=item.record.tenant_code,
            user_id=item.record.user_id,
            full_name=item.full_name,
            email=item.email,
            role=item.record.role,
            role_label=role_label(item.record.role),
            joined_at=item.record.joined_at,
        )


class MemberRolePageResponse(BaseModel):
    items: list[MemberRoleResponse]
    total: int


class ModuleInfo(BaseModel):
    key: str
    name: str
    description: str


class TenantModulesResponse(BaseModel):
    tenant: TenantSummary
    enabled: list[str]

    @classmethod
    def of(cls, item: TenantModules) -> TenantModulesResponse:
        return cls(tenant=TenantSummary.of(item.tenant), enabled=sorted(item.enabled))


class ModuleAccessResponse(BaseModel):
    modules: list[ModuleInfo]
    items: list[TenantModulesResponse]
    total: int


class ModuleChangeBody(BaseModel):
    enabled: bool
    reason: str = Field(max_length=600)


async def _detail(handlers: StaffHandlers, tenant_id: UUID) -> TenantDetailResponse:
    tenant = await handlers.desk.tenant(handlers.actor, tenant_id)
    # Staff read a tenant's setup through the same use cases its own people use.
    reader = Actor(user_id=handlers.actor.user_id, is_staff=True, role=None)
    try:
        async with handlers.databases.tenant(tenant_id, require_serving=False) as tenant_session:
            setup = build_setup_handlers(
                handlers.session,
                tenant_session=tenant_session,
                actor=reader,
                tenant_id=tenant_id,
                directory=handlers.people,
            )
            return await _detail_of(handlers, setup, reader, tenant, tenant_id)
    except TenantStateError as error:
        raise ConflictError(
            "This organization's workspace is still being set up. Try again in a minute."
        ) from error


async def _detail_of(
    handlers: StaffHandlers,
    setup: SetupHandlers,
    reader: Actor,
    tenant: Tenant,
    tenant_id: UUID,
) -> TenantDetailResponse:
    _tenant, checklist = await setup.setup.checklist(reader, tenant_id)
    now = utcnow()
    return TenantDetailResponse(
        tenant=TenantSummary.of(tenant),
        percent=checklist.percent,
        can_request_go_live=checklist.can_request_go_live,
        sections=[
            SectionResponse(
                key=item.key,
                title=item.title,
                description=item.description,
                status=item.status,
                required=item.required,
                skippable=item.skippable,
            )
            for item in checklist.sections
        ],
        profile=ProfileResponse.of(await setup.setup.profile(reader, tenant_id)),
        branches=[
            BranchResponse.of(item) for item in await setup.setup.branches(reader, tenant_id)
        ],
        members=[
            MemberResponse.of(item, you=handlers.actor.user_id)
            for item in await setup.people.members(reader, tenant_id)
        ],
        invitations=[
            InvitationResponse.of(item, now=now)
            for item in await setup.people.invitations(reader, tenant_id)
            if item.is_open
        ],
        history=[
            AuditResponse.of(item)
            for item in await handlers.desk.tenant_history(handlers.actor, tenant_id)
        ],
    )


async def _invitations(
    handlers: StaffHandlers, *, limit: int = 25, offset: int = 0
) -> OrganizationInvitationPageResponse:
    now = utcnow()
    items, total = await handlers.desk.invitations(handlers.actor, limit=limit, offset=offset)
    return OrganizationInvitationPageResponse(
        items=[OrganizationInvitationResponse.of(item, now=now) for item in items],
        total=total,
    )


@router.get("/me")
def me(principal: Annotated[Principal, Depends(get_principal)]) -> StaffMeResponse:
    """Who is signed in as staff, and what their roles allow. The screens use it to
    hide what the person cannot do. The API checks every action again."""
    require_staff(principal)
    return StaffMeResponse(
        email=principal.email,
        roles=sorted(principal.roles),
        permissions=sorted(permissions_of(principal)),
    )


@router.get("/tenants")
async def list_tenants(
    handlers: Handlers,
    status: Annotated[str | None, Query(max_length=40)] = None,
    q: Annotated[str, Query(max_length=100)] = "",
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
    sort: Annotated[str, Query(max_length=40)] = "created_at",
    direction: Annotated[str, Query(pattern="^(asc|desc)$")] = "desc",
) -> TenantListResponse:
    """One page. `total` is how many match the filter; `counts` is per status, unfiltered."""
    page = await handlers.desk.tenants(
        handlers.actor,
        status=status or None,
        query=q,
        limit=limit,
        offset=offset,
        sort=sort,
        descending=direction == "desc",
    )
    return TenantListResponse(
        items=[TenantSummary.of(item) for item in page.items],
        total=page.total,
        counts=page.counts,
    )


@router.get("/tenants/{tenant_id}")
async def tenant_detail(tenant_id: UUID, handlers: Handlers) -> TenantDetailResponse:
    return await _detail(handlers, tenant_id)


@router.post("/tenants/{tenant_id}/actions")
async def tenant_action(
    tenant_id: UUID, body: ActionBody, handlers: Handlers
) -> TenantDetailResponse:
    """Approve, return for changes, suspend, reactivate, or archive. A reason is required
    and is written to the audit log."""
    await handlers.desk.act(handlers.actor, tenant_id, action=body.action, reason=body.reason)
    return await _detail(handlers, tenant_id)


@router.get("/audit")
async def audit(
    handlers: Handlers,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AuditPageResponse:
    entries = await handlers.desk.audit(handlers.actor, limit=limit, offset=offset)
    return AuditPageResponse(
        items=[AuditResponse.of(item) for item in entries],
        total=await handlers.desk.audit_total(handlers.actor),
    )


@router.get("/organization-invitations")
async def organization_invitations(
    handlers: Handlers,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OrganizationInvitationPageResponse:
    return await _invitations(handlers, limit=limit, offset=offset)


@router.post("/organization-invitations", status_code=201)
async def invite_organization(
    body: OrganizationInviteBody, handlers: Handlers
) -> OrganizationInvitationPageResponse:
    await handlers.desk.invite(
        handlers.actor,
        email=body.email,
        organization_name=body.organization_name,
        organization_type=body.organization_type,
        reason=body.reason,
    )
    return await _invitations(handlers)


@router.post("/organization-invitations/{invitation_id}/resend")
async def resend_organization_invitation(
    invitation_id: UUID, handlers: Handlers
) -> OrganizationInvitationPageResponse:
    await handlers.desk.resend_invitation(handlers.actor, invitation_id)
    return await _invitations(handlers)


@router.post("/organization-invitations/{invitation_id}/revoke")
async def revoke_organization_invitation(
    invitation_id: UUID, body: ReasonBody, handlers: Handlers
) -> OrganizationInvitationPageResponse:
    await handlers.desk.revoke_invitation(handlers.actor, invitation_id, reason=body.reason)
    return await _invitations(handlers)


@router.get("/module-access")
async def module_access(
    handlers: Handlers,
    status: Annotated[str | None, Query(max_length=40)] = None,
    q: Annotated[str, Query(max_length=100)] = "",
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
    sort: Annotated[str, Query(max_length=40)] = "name",
    direction: Annotated[str, Query(pattern="^(asc|desc)$")] = "asc",
) -> ModuleAccessResponse:
    """One page of tenants with the modules each has, and the module catalog."""
    page = await handlers.modules.page(
        handlers.actor,
        status=status or None,
        query=q,
        limit=limit,
        offset=offset,
        sort=sort,
        descending=direction == "desc",
    )
    return ModuleAccessResponse(
        modules=[
            ModuleInfo(key=item.key, name=item.name, description=item.description)
            for item in CATALOG
        ],
        items=[TenantModulesResponse.of(item) for item in page.items],
        total=page.total,
    )


@router.put("/tenants/{tenant_id}/modules/{module_key}")
async def set_module(
    tenant_id: UUID,
    module_key: Annotated[str, Path(max_length=40)],
    body: ModuleChangeBody,
    handlers: Handlers,
) -> TenantModulesResponse:
    """Turn one module on or off for one tenant. A reason is required and is written
    to the audit log."""
    return TenantModulesResponse.of(
        await handlers.modules.set(
            handlers.actor,
            tenant_id,
            module=module_key,
            enabled=body.enabled,
            reason=body.reason,
        )
    )


@router.get("/alerts")
async def alerts(
    handlers: Handlers,
    state: Annotated[str, Query(max_length=20)] = "open",
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AlertPageResponse:
    """Things that are broken or overdue, most serious first. The scheduler finds them
    and closes each one when it is no longer true."""
    handlers.actor.require("alerts.read")
    if state not in ALERT_STATES:
        raise ValidationError("unknown alert state")
    return AlertPageResponse(
        items=[
            AlertResponse.of(item)
            for item in await handlers.alerts.list(state=state, limit=limit, offset=offset)
        ],
        total=await handlers.alerts.count(state=state),
        open=await handlers.alerts.open_by_severity(),
    )


@router.post("/alerts/{alert_id}/acknowledge")
async def acknowledge_alert(alert_id: UUID, handlers: Handlers) -> AlertResponse:
    """Say that someone is looking into an open alert. It stays open until the problem
    is gone."""
    handlers.actor.require("alerts.manage")
    await handlers.alerts.acknowledge(
        alert_id, by=handlers.actor.user_id, email=handlers.actor.email, now=utcnow()
    )
    alert = await handlers.alerts.get(alert_id)
    if alert is None:
        raise NotFoundError("alert not found")
    return AlertResponse.of(alert)


@router.get("/roles")
def roles(handlers: Handlers) -> RolesResponse:
    """Every staff role and tenant role, and what each may do. Staff roles are assigned
    in Entra; this shows what the code grants each one."""
    handlers.actor.require("tenants.read")
    return RolesResponse(
        staff_permissions=[
            LabelledItem(key=key, label=label) for key, label in PERMISSION_LABELS.items()
        ],
        staff_roles=[
            RoleInfo(
                key=key,
                label=ROLE_LABELS[key][0],
                description=ROLE_LABELS[key][1],
                grants=sorted(granted),
            )
            for key, granted in ROLE_PERMISSIONS.items()
        ],
        tenant_capabilities=[LabelledItem(key=item.key, label=item.label) for item in CAPABILITIES],
        tenant_roles=[
            RoleInfo(
                key=role,
                label=role_label(role),
                description=ROLE_DESCRIPTIONS[role],
                grants=sorted(capabilities_of(role)),
            )
            for role in TENANT_ROLES
        ],
    )


@router.get("/members")
async def members(
    handlers: Handlers,
    tenant_id: UUID,
    runtime: Annotated[TenantRuntime, Depends(get_tenant_runtime)],
    role: Annotated[str | None, Query(max_length=20)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> MemberRolePageResponse:
    """Everyone who belongs to one organization and the role they hold there (D31: one
    organization's database at a time)."""
    handlers.actor.require("tenants.read")
    record = await handlers.databases.registry.by_id(tenant_id)
    async with handlers.databases.tenant(tenant_id, require_serving=False) as session:
        directory = RoleDirectory(
            memberships=SqlMembershipRegister(
                session, tenant_name=record.name, tenant_code=record.code
            ),
            people=runtime.people_directory(session),
        )
        page = await directory.members(
            handlers.actor, role=role or None, limit=limit, offset=offset
        )
        await session.rollback()
    return MemberRolePageResponse(
        items=[MemberRoleResponse.of(item) for item in page.items], total=page.total
    )
