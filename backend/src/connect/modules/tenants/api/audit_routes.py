"""The organization's change trail and audit log (`organization.audit`), final parity.

Reading needs read; the keep-days setting needs write. The log is checked end to end on
request. Nothing here shows a field's value: the trail never kept one.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.tenants.application.audit_trail import (
    KEEP_CHOICES,
    AuditTrail,
    LogQuery,
    LogRow,
    TrailQuery,
    TrailRow,
)
from connect.modules.tenants.infrastructure.audit_trail_repository import SqlAuditTrailStore
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.permissions import needs
from connect.platform.auth.principal import Principal
from connect.platform.config.settings import Settings
from connect.platform.persistence.audit_log import verify_chain
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import ORGANIZATION_AUDIT, Level
from connect.platform.security.policies import require_tenant_access

router = APIRouter(prefix="/tenants/{tenant_id}/audit", tags=["audit trail"])

SEE = needs(ORGANIZATION_AUDIT, Level.READ, staff=True)
CHANGE = needs(ORGANIZATION_AUDIT, Level.WRITE, staff=True)


@dataclass(frozen=True, slots=True)
class TrailClient:
    tenant_id: UUID
    user_id: UUID
    trail: AuditTrail
    session: AsyncSession


async def get_trail(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AsyncIterator[TrailClient]:
    if principal.kind != "staff":
        require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield TrailClient(
                tenant_id, principal.user_id, AuditTrail(SqlAuditTrailStore(session)), session
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Client = Annotated[TrailClient, Depends(get_trail)]
Page = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=1_000_000)]


class AuditChangeModel(BaseModel):
    id: UUID
    occurred_at: datetime
    actor_kind: str
    actor_id: UUID | None
    record_type: str
    record_id: str
    action: str
    fields: list[str]
    archived: bool

    @classmethod
    def of(cls, row: TrailRow) -> AuditChangeModel:
        return cls(
            id=row.id,
            occurred_at=row.occurred_at,
            actor_kind=row.actor_kind,
            actor_id=row.actor_id,
            record_type=row.record_type,
            record_id=row.record_id,
            action=row.action,
            fields=list(row.fields),
            archived=row.archived,
        )


class AuditChangesModel(BaseModel):
    changes: list[AuditChangeModel]
    total: int
    record_types: list[str]


class AuditLogEntryModel(BaseModel):
    seq: int
    occurred_at: datetime
    actor_kind: str
    actor_id: UUID | None
    action: str
    target_type: str
    target_id: str
    detail: dict[str, Any]

    @classmethod
    def of(cls, row: LogRow) -> AuditLogEntryModel:
        return cls(
            seq=row.seq,
            occurred_at=row.occurred_at,
            actor_kind=row.actor_kind,
            actor_id=row.actor_id,
            action=row.action,
            target_type=row.target_type,
            target_id=row.target_id,
            detail=dict(row.detail),
        )


class AuditLogModel(BaseModel):
    entries: list[AuditLogEntryModel]
    total: int


class AuditChainModel(BaseModel):
    intact: bool
    entries: int
    broken_at: int | None
    reason: str


class AuditSettingsModel(BaseModel):
    keep_days: int | None
    """Trail rows older than this move to the archive; None keeps every row."""
    choices: list[int]


class AuditSettingsBody(BaseModel):
    keep_days: int | None = Field(default=None)


@router.get("/changes", **SEE)
async def list_audit_changes(
    client: Client,
    record_type: Annotated[str, Query(max_length=80)] = "",
    record_id: Annotated[str, Query(max_length=200)] = "",
    actor_id: UUID | None = None,
    field_name: Annotated[str, Query(max_length=80)] = "",
    since: date | None = None,
    until: date | None = None,
    archived: bool = False,
    limit: Page = 50,
    offset: Offset = 0,
) -> AuditChangesModel:
    rows, total = await client.trail.trail(
        TrailQuery(
            record_type=record_type,
            record_id=record_id,
            actor_id=actor_id,
            field_name=field_name,
            since=since,
            until=until,
            archived=archived,
            limit=limit,
            offset=offset,
        )
    )
    return AuditChangesModel(
        changes=[AuditChangeModel.of(r) for r in rows],
        total=total,
        record_types=await client.trail.record_types(),
    )


@router.get("/log", **SEE)
async def list_audit_log(
    client: Client,
    action: Annotated[str, Query(max_length=96)] = "",
    actor_id: UUID | None = None,
    target_type: Annotated[str, Query(max_length=64)] = "",
    target_id: Annotated[str, Query(max_length=128)] = "",
    since: date | None = None,
    until: date | None = None,
    limit: Page = 50,
    offset: Offset = 0,
) -> AuditLogModel:
    rows, total = await client.trail.log(
        LogQuery(
            action=action,
            actor_id=actor_id,
            target_type=target_type,
            target_id=target_id,
            since=since,
            until=until,
            limit=limit,
            offset=offset,
        )
    )
    return AuditLogModel(entries=[AuditLogEntryModel.of(r) for r in rows], total=total)


@router.post("/log/verify", **SEE)
async def verify_audit_log(client: Client) -> AuditChainModel:
    """Recompute every link of the hash chain of entries made before t_0116: a changed or
    removed one shows. Later entries are not chained; sealing them is audit step 2."""
    report = await verify_chain(client.session)
    return AuditChainModel(
        intact=report.intact,
        entries=report.entries,
        broken_at=report.broken_at,
        reason=report.reason,
    )


@router.get("/settings", **SEE)
async def get_audit_settings(client: Client) -> AuditSettingsModel:
    return AuditSettingsModel(
        keep_days=await client.trail.keep_days(client.tenant_id), choices=list(KEEP_CHOICES)
    )


@router.put("/settings", **CHANGE)
async def save_audit_settings(body: AuditSettingsBody, client: Client) -> AuditSettingsModel:
    saved = await client.trail.save_keep_days(client.tenant_id, client.user_id, body.keep_days)
    return AuditSettingsModel(keep_days=saved, choices=list(KEEP_CHOICES))
