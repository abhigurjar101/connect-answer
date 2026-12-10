"""The client's own order system over HTTP (GF16): which operations it supports, which the
organization switched on, the field map, and the history of what was done.

Looking needs `integrations.see`; switching operations, the field map and the local "try
it" need `integrations.settings.change`. The organization in the path must be one the
signed-in person belongs to. Nothing here returns patient data: the history names records
by id.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.integrations.api.permissions import SEE, SETTINGS
from connect.modules.integrations.application.emr import (
    EmrService,
    OperationResult,
    RecordRef,
    SystemView,
)
from connect.modules.integrations.domain.emr import (
    BASE_OPERATIONS,
    FORMAT_LABELS,
    OPERATION_LABELS,
    OPERATIONS,
    SOURCE_FIELDS,
    FieldRule,
    Format,
    Operation,
    OperationRecord,
    OperationState,
)
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access

router = APIRouter(prefix="/tenants/{tenant_id}/integrations/order-system", tags=["integrations"])


@dataclass(frozen=True, slots=True)
class EmrRuntime:
    """Built once per process by the host: the order-system service on a tenant's session."""

    service: Callable[[AsyncSession], EmrService]


@dataclass(frozen=True, slots=True)
class EmrClient:
    tenant_id: UUID
    user_id: UUID
    emr: EmrService


def get_emr_runtime(request: Request) -> EmrRuntime:
    runtime = getattr(request.app.state, "emr", None)
    if not isinstance(runtime, EmrRuntime):
        raise ServiceUnavailableError("the order system is not configured")
    return runtime


async def get_emr(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[EmrRuntime, Depends(get_emr_runtime)],
) -> AsyncIterator[EmrClient]:
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use integrations")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield EmrClient(tenant_id, principal.user_id, runtime.service(session))
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Client = Annotated[EmrClient, Depends(get_emr)]


class EmrOperationModel(BaseModel):
    operation: Operation
    label: str
    base: bool
    """Part of every order system (enter an order, read it back): not switched here."""
    supported: bool
    enabled: bool


class EmrFieldRuleModel(BaseModel):
    source: str = Field(min_length=1, max_length=60)
    target: str = Field(min_length=1, max_length=80)
    required: bool = False
    format: Format = "as_is"


class EmrChoiceModel(BaseModel):
    value: str
    label: str


class EmrSystemModel(BaseModel):
    system: str
    """The connector's own short name (`bonafide`, `fake`), or `none`."""
    connected: bool
    try_it: bool
    """The local fake system: the "try it" run is offered."""
    operations: list[EmrOperationModel]
    field_map: list[EmrFieldRuleModel]
    sources: list[str]
    """Our fields a map may send."""
    formats: list[EmrChoiceModel]
    updated_at: datetime | None
    updated_by: UUID | None

    @classmethod
    def of(cls, view: SystemView) -> EmrSystemModel:
        return cls(
            system=view.system,
            connected=view.connected,
            try_it=view.try_it,
            operations=[
                EmrOperationModel(
                    operation=op,
                    label=OPERATION_LABELS[op],
                    base=op in BASE_OPERATIONS,
                    supported=op in view.offered,
                    enabled=(op in BASE_OPERATIONS and op in view.offered) or op in view.enabled,
                )
                for op in OPERATIONS
            ],
            field_map=[
                EmrFieldRuleModel(
                    source=rule.source,
                    target=rule.target,
                    required=rule.required,
                    format=rule.format,
                )
                for rule in view.field_map
            ],
            sources=list(SOURCE_FIELDS),
            formats=[EmrChoiceModel(value=k, label=v) for k, v in FORMAT_LABELS.items()],
            updated_at=view.updated_at,
            updated_by=view.updated_by,
        )


class EmrOperationsBody(BaseModel):
    enabled: list[str] = Field(default_factory=list[str], max_length=20)


class EmrFieldMapBody(BaseModel):
    rules: list[EmrFieldRuleModel] = Field(default_factory=list[EmrFieldRuleModel], max_length=60)


class EmrHistoryModel(BaseModel):
    id: UUID
    system: str
    operation: Operation
    label: str
    record_type: str
    record_id: UUID
    state: OperationState
    attempt: int
    by_user: UUID | None
    by_module: str
    external_id: str
    patient_external_id: str
    already: bool
    problem: str
    work_item_id: UUID | None
    started_at: datetime
    finished_at: datetime | None

    @classmethod
    def of(cls, record: OperationRecord) -> EmrHistoryModel:
        return cls(
            id=record.id,
            system=record.system,
            operation=record.operation,
            label=OPERATION_LABELS[record.operation],
            record_type=record.record_type,
            record_id=record.record_id,
            state=record.state,
            attempt=record.attempt,
            by_user=record.by_user,
            by_module=record.by_module,
            external_id=record.external_id,
            patient_external_id=record.patient_external_id,
            already=record.already,
            problem=record.problem,
            work_item_id=record.work_item_id,
            started_at=record.started_at,
            finished_at=record.finished_at,
        )


class EmrHistoryResponse(BaseModel):
    operations: list[EmrHistoryModel]
    total: int


class EmrResultModel(BaseModel):
    operation: Operation
    label: str
    state: OperationState
    external_id: str
    patient_external_id: str
    already: bool
    problem: str
    work_item_id: UUID | None

    @classmethod
    def of(cls, result: OperationResult) -> EmrResultModel:
        return cls(
            operation=result.operation,
            label=OPERATION_LABELS[result.operation],
            state=result.state,
            external_id=result.external_id,
            patient_external_id=result.patient_external_id,
            already=result.already,
            problem=result.problem,
            work_item_id=result.work_item_id,
        )


class EmrTryResponse(BaseModel):
    results: list[EmrResultModel]


@router.get("", **SEE)
async def get_order_system(client: Client) -> EmrSystemModel:
    return EmrSystemModel.of(await client.emr.describe(client.tenant_id))


@router.put("/operations", **SETTINGS)
async def set_order_system_operations(client: Client, body: EmrOperationsBody) -> EmrSystemModel:
    view = await client.emr.set_enabled(client.tenant_id, client.user_id, body.enabled)
    return EmrSystemModel.of(view)


@router.put("/field-map", **SETTINGS)
async def set_order_system_field_map(client: Client, body: EmrFieldMapBody) -> EmrSystemModel:
    rules = [FieldRule(r.source, r.target, r.required, r.format) for r in body.rules]
    view = await client.emr.set_field_map(client.tenant_id, client.user_id, rules)
    return EmrSystemModel.of(view)


@router.get("/history", **SEE)
async def list_order_system_history(
    client: Client,
    state: Annotated[list[OperationState] | None, Query()] = None,
    record_type: Annotated[str | None, Query(max_length=40)] = None,
    record_id: Annotated[UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=100000)] = 0,
) -> EmrHistoryResponse:
    record = RecordRef(record_type, record_id) if record_type and record_id is not None else None
    page = await client.emr.history(
        client.tenant_id, record=record, states=state or (), limit=limit, offset=offset
    )
    return EmrHistoryResponse(
        operations=[EmrHistoryModel.of(r) for r in page.records], total=page.total
    )


@router.post("/try", **SETTINGS)
async def try_order_system(client: Client) -> EmrTryResponse:
    """The local fake system only: a made-up patient through the switched-on operations."""
    results = await client.emr.try_it(client.tenant_id, client.user_id)
    return EmrTryResponse(results=[EmrResultModel.of(r) for r in results])
