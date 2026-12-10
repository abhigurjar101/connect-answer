"""Time-limited support access over HTTP.

Staff (`/admin/support-access`): ask an organization for access for some hours with a
reason, see the requests, cancel one still waiting, end one early, and read its events.
An organization's people (`/tenants/{tenant_id}/support-access`): see the requests and their
history (`organization.support_access` read), approve, deny or end one, and keep standing
approvals (`organization.support_access` write). Both run on the control plane under
row-level security: staff as staff, the organization's people as that organization.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.tenants.api.staff_routes import Handlers as StaffHandlersDep
from connect.modules.tenants.api.staff_routes import StaffHandlers
from connect.modules.tenants.application.support_access import ClientActor, SupportAccessDesk
from connect.modules.tenants.domain.support_access import (
    MAX_HOURS,
    MAX_PREAPPROVAL_DAYS,
    STATE_LABELS,
    Event,
    Grant,
    GrantState,
    Preapproval,
)
from connect.modules.tenants.infrastructure.staff_repository import (
    DatabaseAdministrators,
    SqlAuditLog,
    SqlTenantCatalog,
    SqlTenantRegistry,
)
from connect.modules.tenants.infrastructure.support_access_repository import (
    SqlSupportAccessStore,
)
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.permissions import needs
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.messaging.outbox import SqlOutbox
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import ORGANIZATION_SUPPORT_ACCESS, Level
from connect.platform.security.policies import require_tenant_access
from connect.platform.tenancy.context import apply_session_context, role_enforces_rls

staff_router = APIRouter(prefix="/admin/support-access", tags=["staff"])
router = APIRouter(prefix="/tenants/{tenant_id}/support-access", tags=["support-access"])

READ = needs(ORGANIZATION_SUPPORT_ACCESS, Level.READ)
WRITE = needs(ORGANIZATION_SUPPORT_ACCESS, Level.WRITE)


class SupportGrantModel(BaseModel):
    id: UUID
    tenant_id: UUID
    tenant_name: str
    staff_email: str
    reason: str
    hours: int
    state: GrantState
    state_label: str
    active: bool
    requested_at: datetime
    approved_ahead: bool
    decided_email: str
    decided_at: datetime | None
    decision_note: str
    starts_at: datetime | None
    expires_at: datetime | None
    ended_at: datetime | None
    ended_by_email: str

    @classmethod
    def of(cls, grant: Grant, *, now: datetime, tenant_name: str = "") -> SupportGrantModel:
        state = grant.shown_state(now)
        return cls(
            id=grant.id,
            tenant_id=grant.tenant_id,
            tenant_name=tenant_name,
            staff_email=grant.staff_email,
            reason=grant.reason,
            hours=grant.hours,
            state=state,
            state_label=STATE_LABELS[state],
            active=grant.active(now),
            requested_at=grant.requested_at,
            approved_ahead=grant.preapproval_id is not None,
            decided_email=grant.decided_email,
            decided_at=grant.decided_at,
            decision_note=grant.decision_note,
            starts_at=grant.starts_at,
            expires_at=grant.expires_at,
            ended_at=grant.ended_at,
            ended_by_email=grant.ended_by_email,
        )


class SupportGrantPage(BaseModel):
    items: list[SupportGrantModel]
    total: int
    max_hours: int = MAX_HOURS


class SupportEventModel(BaseModel):
    id: UUID
    at: datetime
    actor_kind: Literal["staff", "client", "system"]
    actor_email: str
    action: str
    detail: str

    @classmethod
    def of(cls, event: Event) -> SupportEventModel:
        return cls(
            id=event.id,
            at=event.at,
            actor_kind=event.actor_kind,
            actor_email=event.actor_email,
            action=event.action,
            detail=event.detail,
        )


class SupportPreapprovalModel(BaseModel):
    id: UUID
    max_hours: int
    staff_email: str
    note: str
    valid_until: datetime
    created_email: str
    created_at: datetime
    revoked_at: datetime | None
    open: bool

    @classmethod
    def of(cls, item: Preapproval, *, now: datetime) -> SupportPreapprovalModel:
        return cls(
            id=item.id,
            max_hours=item.max_hours,
            staff_email=item.staff_email,
            note=item.note,
            valid_until=item.valid_until,
            created_email=item.created_email,
            created_at=item.created_at,
            revoked_at=item.revoked_at,
            open=item.open(now),
        )


class SupportAccessOverview(BaseModel):
    grants: list[SupportGrantModel]
    total: int
    waiting: int
    active: int
    preapprovals: list[SupportPreapprovalModel]
    max_hours: int = MAX_HOURS
    max_preapproval_days: int = MAX_PREAPPROVAL_DAYS


class SupportAccessAsk(BaseModel):
    tenant_id: UUID
    hours: int = Field(ge=1, le=MAX_HOURS)
    reason: str = Field(min_length=5, max_length=500)


class SupportAccessNote(BaseModel):
    note: str = Field(default="", max_length=500)


class SupportPreapprovalBody(BaseModel):
    max_hours: int = Field(ge=1, le=MAX_HOURS)
    valid_days: int = Field(ge=1, le=MAX_PREAPPROVAL_DAYS)
    staff_email: str = Field(default="", max_length=320)
    note: str = Field(default="", max_length=500)


# ---- staff -----------------------------------------------------------------------------------


def staff_desk(handlers: StaffHandlers) -> SupportAccessDesk:
    return SupportAccessDesk(
        SqlSupportAccessStore(handlers.session),
        tenants=SqlTenantRegistry(handlers.session),
        audit=SqlAuditLog(handlers.session),
        administrators=DatabaseAdministrators(handlers.databases),
        outbox=SqlOutbox(handlers.session),
    )


async def _named(handlers: StaffHandlers, grants: list[Grant]) -> list[SupportGrantModel]:
    labels = await SqlTenantCatalog(handlers.session).describe(
        sorted({grant.tenant_id for grant in grants})
    )
    now = utcnow()
    return [
        SupportGrantModel.of(
            grant,
            now=now,
            tenant_name=labels[grant.tenant_id].name if grant.tenant_id in labels else "",
        )
        for grant in grants
    ]


@staff_router.get("", response_model=SupportGrantPage)
async def list_support_access(
    handlers: StaffHandlersDep,
    tenant_id: UUID | None = None,
    mine: bool = False,
    state: GrantState | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SupportGrantPage:
    grants, total = await staff_desk(handlers).staff_list(
        handlers.actor,
        tenant_id=tenant_id,
        mine=mine,
        states=(state,) if state else (),
        limit=limit,
        offset=offset,
    )
    return SupportGrantPage(items=await _named(handlers, grants), total=total)


@staff_router.post("", response_model=SupportGrantModel)
async def ask_support_access(
    body: SupportAccessAsk, handlers: StaffHandlersDep
) -> SupportGrantModel:
    """Ask an organization for access. It starts at once only under the organization's own
    standing approval; otherwise its administrators are told and decide."""
    grant = await staff_desk(handlers).ask(
        handlers.actor, body.tenant_id, hours=body.hours, reason=body.reason
    )
    (named,) = await _named(handlers, [grant])
    return named


@staff_router.post("/{grant_id}/cancel", response_model=SupportGrantModel)
async def cancel_support_access(grant_id: UUID, handlers: StaffHandlersDep) -> SupportGrantModel:
    grant = await staff_desk(handlers).staff_cancel(handlers.actor, grant_id)
    (named,) = await _named(handlers, [grant])
    return named


@staff_router.post("/{grant_id}/end", response_model=SupportGrantModel)
async def end_support_access(grant_id: UUID, handlers: StaffHandlersDep) -> SupportGrantModel:
    grant = await staff_desk(handlers).staff_end(handlers.actor, grant_id)
    (named,) = await _named(handlers, [grant])
    return named


@staff_router.get("/{grant_id}/events", response_model=list[SupportEventModel])
async def list_support_access_events(
    grant_id: UUID, handlers: StaffHandlersDep
) -> list[SupportEventModel]:
    handlers.actor.require("tenants.read")
    return [SupportEventModel.of(e) for e in await staff_desk(handlers).events(grant_id)]


# ---- the organization -----------------------------------------------------------------------


class SupportAccessClient:
    def __init__(self, desk: SupportAccessDesk, actor: ClientActor) -> None:
        self.desk = desk
        self.actor = actor


async def get_support_access_client(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AsyncIterator[SupportAccessClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the route's permission is checked in the organization's database."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to manage support access")
    require_tenant_access(principal, tenant_id)
    session = get_databases(settings).control_plane()
    try:
        if not await role_enforces_rls(session):
            raise ServiceUnavailableError("database role bypasses row-level security")
        await apply_session_context(
            session, principal_kind="client", tenant_id=tenant_id, tenant_ids=principal.tenant_ids
        )
        yield SupportAccessClient(
            SupportAccessDesk(SqlSupportAccessStore(session)),
            ClientActor(user_id=principal.user_id, email=principal.email, tenant_id=tenant_id),
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()


Client = Annotated[SupportAccessClient, Depends(get_support_access_client)]


@router.get("", response_model=SupportAccessOverview, **READ)
async def get_support_access(
    client: Client,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SupportAccessOverview:
    grants, total, preapprovals = await client.desk.client_list(
        client.actor, limit=limit, offset=offset
    )
    now = utcnow()
    shown = [SupportGrantModel.of(g, now=now) for g in grants]
    return SupportAccessOverview(
        grants=shown,
        total=total,
        waiting=sum(1 for g in shown if g.state == "requested"),
        active=sum(1 for g in shown if g.active),
        preapprovals=[SupportPreapprovalModel.of(p, now=now) for p in preapprovals],
    )


@router.post("/{grant_id}/approve", response_model=SupportGrantModel, **WRITE)
async def approve_support_access(
    grant_id: UUID, body: SupportAccessNote, client: Client
) -> SupportGrantModel:
    """Access starts now and ends on its own after the hours asked for."""
    grant = await client.desk.client_approve(client.actor, grant_id, body.note)
    return SupportGrantModel.of(grant, now=utcnow())


@router.post("/{grant_id}/deny", response_model=SupportGrantModel, **WRITE)
async def deny_support_access(
    grant_id: UUID, body: SupportAccessNote, client: Client
) -> SupportGrantModel:
    grant = await client.desk.client_deny(client.actor, grant_id, body.note)
    return SupportGrantModel.of(grant, now=utcnow())


@router.post("/{grant_id}/end", response_model=SupportGrantModel, **WRITE)
async def end_client_support_access(
    grant_id: UUID, body: SupportAccessNote, client: Client
) -> SupportGrantModel:
    grant = await client.desk.client_end(client.actor, grant_id, body.note)
    return SupportGrantModel.of(grant, now=utcnow())


@router.get("/{grant_id}/events", response_model=list[SupportEventModel], **READ)
async def list_client_support_access_events(
    grant_id: UUID, client: Client
) -> list[SupportEventModel]:
    """Every step of the request and every action staff took under it."""
    events = await client.desk.events(grant_id, tenant_id=client.actor.tenant_id)
    return [SupportEventModel.of(e) for e in events]


@router.post("/preapprovals", response_model=SupportPreapprovalModel, **WRITE)
async def add_support_preapproval(
    body: SupportPreapprovalBody, client: Client
) -> SupportPreapprovalModel:
    """A standing yes: staff requests up to these hours start at once until it ends."""
    made = await client.desk.add_preapproval(
        client.actor,
        max_hours=body.max_hours,
        valid_days=body.valid_days,
        staff_email=body.staff_email,
        note=body.note,
    )
    return SupportPreapprovalModel.of(made, now=utcnow())


@router.post(
    "/preapprovals/{preapproval_id}/revoke", response_model=SupportPreapprovalModel, **WRITE
)
async def revoke_support_preapproval(
    preapproval_id: UUID, client: Client
) -> SupportPreapprovalModel:
    revoked = await client.desk.revoke_preapproval(client.actor, preapproval_id)
    return SupportPreapprovalModel.of(revoked, now=utcnow())
