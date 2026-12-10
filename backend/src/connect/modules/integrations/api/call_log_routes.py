"""The integration log over HTTP.

For an organization (`/tenants/{tenant_id}/integrations/log`): its own calls, newest
first, filtered and paged, which needs `integrations.log.see`; the keep-days setting is
read with the same and changed with `integrations.settings.change`. For staff
(`/admin/integration-log`): every organization's calls, or one's, with the staff
permission `integration_log.read`. The rows hold no payload, address or name.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from connect.modules.integrations.api.permissions import LOG_SEE, SETTINGS
from connect.modules.integrations.application.call_log import CallLogService, CallPage
from connect.modules.integrations.domain.call_log import (
    KEEP_DAYS_CHOICES,
    OUTCOMES,
    VENDORS,
    CallFilter,
    LoggedCall,
    LogSettings,
)
from connect.modules.integrations.infrastructure.call_log import SqlCallLog
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access
from connect.platform.staff_ops import StaffOps, get_staff_ops

router = APIRouter(prefix="/tenants/{tenant_id}/integrations/log", tags=["integrations"])
staff_router = APIRouter(prefix="/admin/integration-log", tags=["integrations"])


@dataclass(frozen=True, slots=True)
class CallLogClient:
    tenant_id: UUID
    user_id: UUID
    log: CallLogService


async def get_call_log(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AsyncIterator[CallLogClient]:
    """The organization's own rows, on the platform database."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to see the log")
    require_tenant_access(principal, tenant_id)
    session = get_databases(settings).platform()
    try:
        yield CallLogClient(tenant_id, principal.user_id, CallLogService(SqlCallLog(session)))
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()


Client = Annotated[CallLogClient, Depends(get_call_log)]
Staff = Annotated[StaffOps, Depends(get_staff_ops)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=1_000_000)]
Text = Annotated[str, Query(max_length=100)]


class IntegrationsLoggedCallModel(BaseModel):
    id: UUID
    called_at: datetime
    tenant_id: UUID | None
    vendor: str
    vendor_label: str
    operation: str
    outcome: str
    outcome_label: str
    duration_ms: int
    correlation_id: str
    status_code: int | None
    error_kind: str

    @classmethod
    def of(cls, call: LoggedCall) -> IntegrationsLoggedCallModel:
        return cls(
            id=call.id,
            called_at=call.called_at,
            tenant_id=call.tenant_id,
            vendor=call.vendor,
            vendor_label=VENDORS.get(call.vendor, call.vendor),
            operation=call.operation,
            outcome=call.outcome,
            outcome_label=OUTCOMES.get(call.outcome, call.outcome),
            duration_ms=call.duration_ms,
            correlation_id=call.correlation_id,
            status_code=call.status_code,
            error_kind=call.error_kind,
        )


class IntegrationsCallLogResponse(BaseModel):
    calls: list[IntegrationsLoggedCallModel]
    total: int
    vendors: dict[str, str]
    """The services in the log, with their names, for the filter."""
    outcomes: dict[str, str]

    @classmethod
    def of(cls, page: CallPage) -> IntegrationsCallLogResponse:
        return cls(
            calls=[IntegrationsLoggedCallModel.of(c) for c in page.rows],
            total=page.total,
            vendors={v: VENDORS.get(v, v) for v in page.vendors},
            outcomes=dict(OUTCOMES),
        )


class IntegrationsLogSettingsModel(BaseModel):
    keep_days: int
    choices: list[int]
    updated_at: datetime | None

    @classmethod
    def of(cls, settings: LogSettings) -> IntegrationsLogSettingsModel:
        return cls(
            keep_days=settings.keep_days,
            choices=list(KEEP_DAYS_CHOICES),
            updated_at=settings.updated_at,
        )


class IntegrationsLogSettingsBody(BaseModel):
    keep_days: int


def _filter(
    vendor: str,
    outcome: str,
    operation: str,
    since: datetime | None,
    until: datetime | None,
    correlation_id: str,
) -> CallFilter:
    return CallFilter(
        vendor=vendor,
        outcome=outcome,
        operation=operation,
        since=since,
        until=until,
        correlation_id=correlation_id,
    )


@router.get("", **LOG_SEE)
async def list_integrations_calls(
    client: Client,
    vendor: Text = "",
    outcome: Text = "",
    operation: Text = "",
    correlation_id: Text = "",
    since: datetime | None = None,
    until: datetime | None = None,
    offset: Offset = 0,
    limit: Limit = 50,
) -> IntegrationsCallLogResponse:
    page = await client.log.page(
        client.tenant_id,
        _filter(vendor, outcome, operation, since, until, correlation_id),
        offset=offset,
        limit=limit,
    )
    return IntegrationsCallLogResponse.of(page)


@router.get("/settings", **LOG_SEE)
async def get_integrations_log_settings(client: Client) -> IntegrationsLogSettingsModel:
    return IntegrationsLogSettingsModel.of(await client.log.settings(client.tenant_id))


@router.put("/settings", **SETTINGS)
async def save_integrations_log_settings(
    body: IntegrationsLogSettingsBody, client: Client
) -> IntegrationsLogSettingsModel:
    saved = await client.log.save_settings(client.tenant_id, body.keep_days, by=client.user_id)
    return IntegrationsLogSettingsModel.of(saved)


@staff_router.get("")
async def list_integration_calls_for_staff(
    staff: Staff,
    tenant_id: UUID | None = None,
    vendor: Text = "",
    outcome: Text = "",
    operation: Text = "",
    correlation_id: Text = "",
    since: datetime | None = None,
    until: datetime | None = None,
    offset: Offset = 0,
    limit: Limit = 50,
) -> IntegrationsCallLogResponse:
    """Every organization's calls (or one's), newest first."""
    staff.require("integration_log.read")
    page = await CallLogService(SqlCallLog(staff.platform)).every_page(
        tenant_id,
        _filter(vendor, outcome, operation, since, until, correlation_id),
        offset=offset,
        limit=limit,
    )
    return IntegrationsCallLogResponse.of(page)
