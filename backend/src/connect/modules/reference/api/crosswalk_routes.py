"""The billing code crosswalk over HTTP (t_0095): an old HCPCS or CPT code replaced by a new
one from a date of service, and the "code changed for this date" warning.

Looking and asking for the warning need `billing.see`; adding and changing a row need
`reference.lists.change`. A row is switched off, never deleted. The code lookups, prices
and claims do not read the crosswalk.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.reference.api.permissions import CHANGE_LISTS
from connect.modules.reference.application.crosswalk import Crosswalk
from connect.modules.reference.domain.crosswalk import CodeChange, CodeWarning
from connect.modules.reference.infrastructure.crosswalk_repository import SqlCrosswalkStore
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.permissions import needs
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import BILLING_SEE, Level
from connect.platform.security.policies import require_tenant_access

router = APIRouter(prefix="/tenants/{tenant_id}/reference/codes", tags=["reference"])

SEE = needs(BILLING_SEE, Level.READ)


class _Client:
    def __init__(self, tenant_id: UUID, user_id: UUID, crosswalk: Crosswalk) -> None:
        self.tenant_id = tenant_id
        self.user_id = user_id
        self.crosswalk = crosswalk


async def get_crosswalk(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AsyncIterator[_Client]:
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to see the code crosswalk")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield _Client(tenant_id, principal.user_id, Crosswalk(SqlCrosswalkStore(session)))
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Client = Annotated[_Client, Depends(get_crosswalk)]


class ReferenceCodeChangeBody(BaseModel):
    old_code: str = Field(min_length=5, max_length=8)
    new_code: str = Field(min_length=5, max_length=8)
    effective_from: date
    """The first date of service the new code is billed for."""
    effective_to: date | None = None
    note: str = Field(default="", max_length=500)
    active: bool = True

    def change(self, tenant_id: UUID) -> CodeChange:
        now = utcnow()
        return CodeChange(
            id=UUID(int=0),
            tenant_id=tenant_id,
            old_code=self.old_code,
            new_code=self.new_code,
            effective_from=self.effective_from,
            created_at=now,
            updated_at=now,
            effective_to=self.effective_to,
            note=self.note,
            active=self.active,
        )


class ReferenceCodeChangeModel(BaseModel):
    id: UUID
    old_code: str
    new_code: str
    effective_from: date
    effective_to: date | None
    note: str
    source: str
    active: bool
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, change: CodeChange) -> ReferenceCodeChangeModel:
        return cls(
            id=change.id,
            old_code=change.old_code,
            new_code=change.new_code,
            effective_from=change.effective_from,
            effective_to=change.effective_to,
            note=change.note,
            source=change.source,
            active=change.active,
            created_at=change.created_at,
            updated_at=change.updated_at,
        )


class ReferenceCodeChangesResponse(BaseModel):
    changes: list[ReferenceCodeChangeModel]


class ReferenceCodeWarningModel(BaseModel):
    kind: str
    """replaced (the old code on a date the new one applies) or not_yet (the new code before
    it applies)."""
    code: str
    use_code: str
    effective_from: date
    effective_to: date | None
    words: str

    @classmethod
    def of(cls, warning: CodeWarning) -> ReferenceCodeWarningModel:
        return cls(
            kind=warning.kind,
            code=warning.code,
            use_code=warning.use_code,
            effective_from=warning.effective_from,
            effective_to=warning.effective_to,
            words=warning.words,
        )


class ReferenceCodeWarningsResponse(BaseModel):
    day: date
    warnings: list[ReferenceCodeWarningModel]


@router.get("/crosswalk", **SEE)
async def list_reference_code_changes(
    client: Client, code: Annotated[str, Query(max_length=8)] = ""
) -> ReferenceCodeChangesResponse:
    """Every row of the crosswalk, or those naming a code as old or new."""
    found = await client.crosswalk.changes(client.tenant_id, code=code)
    return ReferenceCodeChangesResponse(changes=[ReferenceCodeChangeModel.of(c) for c in found])


@router.post("/crosswalk", status_code=201, **CHANGE_LISTS)
async def add_reference_code_change(
    body: ReferenceCodeChangeBody, client: Client
) -> ReferenceCodeChangeModel:
    added = await client.crosswalk.add(
        client.tenant_id, client.user_id, body.change(client.tenant_id)
    )
    return ReferenceCodeChangeModel.of(added)


@router.put("/crosswalk/{change_id}", **CHANGE_LISTS)
async def change_reference_code_change(
    change_id: UUID, body: ReferenceCodeChangeBody, client: Client
) -> ReferenceCodeChangeModel:
    changed = await client.crosswalk.change(
        client.tenant_id, client.user_id, change_id, body.change(client.tenant_id)
    )
    return ReferenceCodeChangeModel.of(changed)


@router.get("/crosswalk/warnings", **SEE)
async def get_reference_code_warnings(
    client: Client,
    day: Annotated[date, Query()],
    codes: Annotated[list[str], Query(max_length=50)],
) -> ReferenceCodeWarningsResponse:
    """The "code changed for this date" warnings for codes billed on a date of service."""
    found = await client.crosswalk.warnings(client.tenant_id, codes, day)
    return ReferenceCodeWarningsResponse(
        day=day, warnings=[ReferenceCodeWarningModel.of(w) for w in found]
    )
