"""Patient-record retention over HTTP (C0533).

- `GET /tenants/{id}/contacts/retention`: the policy (years per record kind, a starter
  draft marked "needs your review" until a person confirms it) and the job's switch (off for
  every organization).
- `POST .../retention/preview`: a dry run: the records past retention the job would mark.
  Changes nothing.
- `PUT .../retention/policy`: change the years; `reviewed` records who confirmed them.
- `PUT .../retention/switch`: switch the job on (needs the preview's count) or off.
- `GET .../retention/marks`: the records the job marked, by batch or state.
- `POST .../retention/batches/{batch_id}/decide`: a person archives the batch's records (or
  keeps them). Nothing is ever deleted.

Looking needs `contacts.settings.change` at read; every change needs it at write
(administrators by default). Every change is audited. Registered before the contacts routes
so that `/retention` is not read as a contact's id.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.contacts.api.dependencies import ContactsRuntime, get_contacts_runtime
from connect.modules.contacts.api.permissions import CHANGE_SETTINGS, SEE_SETTINGS
from connect.modules.contacts.application.retention import RetentionService
from connect.modules.contacts.domain.retention import (
    KIND_LABEL,
    RECORD_KINDS,
    REVIEW_NOTE,
    RetentionMark,
    RetentionPolicy,
    RetentionPreview,
)
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access

router = APIRouter(prefix="/tenants/{tenant_id}/contacts/retention", tags=["contacts-retention"])

Kind = Literal["patient", "document", "order", "message"]


@dataclass(frozen=True, slots=True)
class RetentionClient:
    tenant_id: UUID
    user_id: UUID
    retention: RetentionService


async def get_retention(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[ContactsRuntime, Depends(get_contacts_runtime)],
) -> AsyncIterator[RetentionClient]:
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use contacts")
    require_tenant_access(principal, tenant_id)
    if runtime.retention is None:
        raise ServiceUnavailableError("record retention is not set up here")
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield RetentionClient(tenant_id, principal.user_id, runtime.retention(session))
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Client = Annotated[RetentionClient, Depends(get_retention)]


class RetentionKindModel(BaseModel):
    key: Kind
    label: str
    years: int


class RetentionPolicyModel(BaseModel):
    job_on: bool
    """Off (every organization starts off): nothing is marked. On: each daily run marks the
    records past retention for a person to approve. Nothing is ever deleted."""
    kinds: list[RetentionKindModel]
    draft: bool
    """True until a person confirms the years: a starter draft, needs your review."""
    review_note: str
    reviewed_by: UUID | None
    reviewed_at: datetime | None
    updated_at: datetime | None

    @classmethod
    def of(cls, policy: RetentionPolicy) -> RetentionPolicyModel:
        return cls(
            job_on=policy.job_on,
            kinds=[
                RetentionKindModel(key=k, label=KIND_LABEL[k], years=policy.years_for(k))
                for k in RECORD_KINDS
            ],
            draft=policy.draft,
            review_note=REVIEW_NOTE if policy.draft else "",
            reviewed_by=policy.reviewed_by,
            reviewed_at=policy.reviewed_at,
            updated_at=policy.updated_at,
        )


class RetentionPolicyBody(BaseModel):
    years: dict[Kind, int] = Field(default_factory=dict[Kind, int])
    reviewed: bool = False
    """The person confirms these years for the organization (no longer a draft)."""


class RetentionSwitchBody(BaseModel):
    on: bool
    previewed: int | None = Field(default=None, ge=0)
    """How many records the preview said would be marked. Needed to switch on."""


class PastRecordModel(BaseModel):
    record_kind: Kind
    record_id: UUID
    last_activity: datetime


class RetentionCountModel(BaseModel):
    key: Kind
    label: str
    count: int
    cutoff: datetime


class RetentionPreviewModel(BaseModel):
    total: int
    kinds: list[RetentionCountModel]
    records: list[PastRecordModel]
    """Up to 50, oldest first."""
    words: str

    @classmethod
    def of(cls, found: RetentionPreview) -> RetentionPreviewModel:
        return cls(
            total=found.total,
            kinds=[
                RetentionCountModel(
                    key=k, label=KIND_LABEL[k], count=found.counts[k], cutoff=found.cutoffs[k]
                )
                for k in RECORD_KINDS
            ],
            records=[
                PastRecordModel(
                    record_kind=r.record_kind, record_id=r.record_id, last_activity=r.last_activity
                )
                for r in found.records
            ],
            words=found.words,
        )


class RetentionMarkModel(BaseModel):
    id: UUID
    batch_id: UUID
    record_kind: str
    record_id: UUID
    last_activity: datetime
    marked_at: datetime
    state: Literal["marked", "archived", "kept"]
    decided_by: UUID | None
    decided_at: datetime | None

    @classmethod
    def of(cls, mark: RetentionMark) -> RetentionMarkModel:
        return cls(
            id=mark.id,
            batch_id=mark.batch_id,
            record_kind=mark.record_kind,
            record_id=mark.record_id,
            last_activity=mark.last_activity,
            marked_at=mark.marked_at,
            state=mark.state,
            decided_by=mark.decided_by,
            decided_at=mark.decided_at,
        )


class RetentionMarksResponse(BaseModel):
    marks: list[RetentionMarkModel]


class RetentionDecideBody(BaseModel):
    action: Literal["archive", "keep"]
    record_ids: list[UUID] = Field(default_factory=list[UUID], max_length=5000)
    """Only these records of the batch; empty for all of it."""


@router.get("", **SEE_SETTINGS)
async def get_record_retention(client: Client) -> RetentionPolicyModel:
    return RetentionPolicyModel.of(await client.retention.policy(client.tenant_id))


@router.post("/preview", **SEE_SETTINGS)
async def preview_record_retention(client: Client) -> RetentionPreviewModel:
    """A dry run: what the job would mark now. Changes nothing."""
    return RetentionPreviewModel.of(await client.retention.preview(client.tenant_id))


@router.put("/policy", **CHANGE_SETTINGS)
async def save_record_retention_policy(
    body: RetentionPolicyBody, client: Client
) -> RetentionPolicyModel:
    saved = await client.retention.save_policy(
        client.tenant_id,
        client.user_id,
        years={str(k): v for k, v in body.years.items()},
        reviewed=body.reviewed,
    )
    return RetentionPolicyModel.of(saved)


@router.put("/switch", **CHANGE_SETTINGS)
async def switch_record_retention(
    body: RetentionSwitchBody, client: Client
) -> RetentionPolicyModel:
    saved = await client.retention.set_switch(
        client.tenant_id, client.user_id, on=body.on, previewed=body.previewed
    )
    return RetentionPolicyModel.of(saved)


@router.get("/marks", **SEE_SETTINGS)
async def list_record_retention_marks(
    client: Client,
    batch_id: UUID | None = None,
    state: Annotated[Literal["marked", "archived", "kept"] | None, Query()] = None,
) -> RetentionMarksResponse:
    found = await client.retention.marks(client.tenant_id, batch_id=batch_id, state=state)
    return RetentionMarksResponse(marks=[RetentionMarkModel.of(m) for m in found])


@router.post("/batches/{batch_id}/decide", **CHANGE_SETTINGS)
async def decide_record_retention_batch(
    batch_id: UUID, body: RetentionDecideBody, client: Client
) -> RetentionMarksResponse:
    """Archive (or keep) a batch's records. Nothing is deleted. Audited."""
    decided = await client.retention.decide(
        client.tenant_id, client.user_id, batch_id, action=body.action, record_ids=body.record_ids
    )
    return RetentionMarksResponse(marks=[RetentionMarkModel.of(m) for m in decided])
