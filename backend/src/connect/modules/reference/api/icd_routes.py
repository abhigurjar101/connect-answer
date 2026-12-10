"""The ICD-10-CM lookup over HTTP: any member of the organization searches; loading CMS's
code file needs `reference.lists.change`."""

from __future__ import annotations

import base64
import binascii
from collections.abc import AsyncIterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.reference.api.permissions import CHANGE_LISTS
from connect.modules.reference.application.icd import IcdLookup
from connect.modules.reference.domain.icd import IcdCode
from connect.modules.reference.infrastructure.icd_file import read_order_file
from connect.modules.reference.infrastructure.icd_repository import SqlIcdStore
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ValidationError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access

router = APIRouter(prefix="/tenants/{tenant_id}/reference/icd", tags=["reference"])


async def get_icd_lookup(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AsyncIterator[IcdLookup]:
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to look up codes")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield IcdLookup(SqlIcdStore(session))
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Lookup = Annotated[IcdLookup, Depends(get_icd_lookup)]


class ReferenceIcdCodeModel(BaseModel):
    code: str
    description: str
    billable: bool

    @classmethod
    def of(cls, code: IcdCode) -> ReferenceIcdCodeModel:
        return cls(code=code.code, description=code.description, billable=code.billable)


class ReferenceIcdSearchResponse(BaseModel):
    codes: list[ReferenceIcdCodeModel]
    loaded: int
    """Codes kept from CMS's file; 0 when the starting list answered."""


class ReferenceIcdLoadBody(BaseModel):
    data: str = Field(max_length=30_000_000)
    """CMS's ICD-10-CM order file, or its zip, as base64."""
    source: str = Field(default="", max_length=200)
    """Where the file came from, such as its name."""


class ReferenceIcdLoadResponse(BaseModel):
    kept: int


@router.get("")
async def search_icd_codes(
    tenant_id: UUID,
    lookup: Lookup,
    q: Annotated[str, Query(max_length=80)] = "",
    codes: Annotated[str, Query(max_length=2000)] = "",
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> ReferenceIcdSearchResponse:
    """Codes that fit the words or the start of a code; or, with `codes` (comma
    separated), those codes as the lookup knows them."""
    if codes.strip():
        found = await lookup.codes(tenant_id, [c for c in codes.split(",") if c.strip()])
        rows = list(found.values())
    else:
        rows = await lookup.search(tenant_id, q, limit)
    return ReferenceIcdSearchResponse(
        codes=[ReferenceIcdCodeModel.of(c) for c in rows], loaded=await lookup.loaded(tenant_id)
    )


@router.post("/load", **CHANGE_LISTS)
async def load_icd_codes(
    tenant_id: UUID, body: ReferenceIcdLoadBody, lookup: Lookup
) -> ReferenceIcdLoadResponse:
    """Keep exactly the codes of CMS's ICD-10-CM order file (the `.txt` or its zip)."""
    try:
        data = base64.b64decode(body.data, validate=True)
        codes = read_order_file(data)
    except binascii.Error, ValueError:
        raise ValidationError("the file could not be read as CMS's ICD-10-CM order file") from None
    kept = await lookup.load(tenant_id, codes, source=body.source or "upload")
    return ReferenceIcdLoadResponse(kept=kept)
