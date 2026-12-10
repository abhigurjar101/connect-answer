"""The HCPCS and ICD-10 code tables over HTTP (the old Billing Setup's code pages): any
member of the organization looks; adding or changing a code needs
`reference.lists.change`. A code is switched off, never deleted."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel, Field

from connect.modules.reference.api.permissions import CHANGE_LISTS
from connect.modules.reference.application.code_tables import CodeSearch, CodeTables
from connect.modules.reference.domain.code_tables import HcpcsEntry, IcdEntry
from connect.modules.reference.infrastructure.code_tables_repository import SqlCodeTableStore
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access

router = APIRouter(prefix="/tenants/{tenant_id}/reference/codes", tags=["reference"])


class _Tables:
    def __init__(self, tenant_id: UUID, user_id: UUID, tables: CodeTables) -> None:
        self.tenant_id = tenant_id
        self.user_id = user_id
        self.tables = tables


async def get_code_tables(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AsyncIterator[_Tables]:
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to see the code tables")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield _Tables(tenant_id, principal.user_id, CodeTables(SqlCodeTableStore(session)))
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Tables = Annotated[_Tables, Depends(get_code_tables)]
StatusName = Literal["", "active", "inactive"]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=1_000_000)]


class ReferenceHcpcsEntryModel(BaseModel):
    code: str
    short_description: str
    long_description: str
    penalty: bool
    category: str
    kind: str
    """A code of the reference `hcpcs_type` list."""
    legacy_code: str
    active: bool
    by_hand: bool
    """Added by a person, not by a load of CMS's file."""
    pricing_indicator: str
    terminated_on: date | None
    created_at: datetime | None
    created_by: UUID | None

    @classmethod
    def of(cls, entry: HcpcsEntry) -> ReferenceHcpcsEntryModel:
        return cls(
            code=entry.code,
            short_description=entry.short_description,
            long_description=entry.long_description,
            penalty=entry.penalty,
            category=entry.category,
            kind=entry.kind,
            legacy_code=entry.legacy_code,
            active=entry.active,
            by_hand=entry.by_hand,
            pricing_indicator=entry.pricing_indicator,
            terminated_on=entry.terminated_on,
            created_at=entry.created_at,
            created_by=entry.created_by,
        )


class ReferenceHcpcsEntriesResponse(BaseModel):
    codes: list[ReferenceHcpcsEntryModel]
    total: int


class ReferenceHcpcsEntryBody(BaseModel):
    short_description: str = Field(min_length=1, max_length=400)
    long_description: str = Field(default="", max_length=2000)
    penalty: bool = False
    category: str = Field(default="", max_length=120)
    kind: str = Field(default="", max_length=120)
    legacy_code: str = Field(default="", max_length=120)
    active: bool = True


class ReferenceIcdEntryModel(BaseModel):
    code: str
    description: str
    billable: bool
    category: str
    user_description: str
    starts_on: date | None
    ends_on: date | None
    active: bool
    by_hand: bool
    created_at: datetime | None

    @classmethod
    def of(cls, entry: IcdEntry) -> ReferenceIcdEntryModel:
        return cls(
            code=entry.code,
            description=entry.description,
            billable=entry.billable,
            category=entry.category,
            user_description=entry.user_description,
            starts_on=entry.starts_on,
            ends_on=entry.ends_on,
            active=entry.active,
            by_hand=entry.by_hand,
            created_at=entry.created_at,
        )


class ReferenceIcdEntriesResponse(BaseModel):
    codes: list[ReferenceIcdEntryModel]
    total: int


class ReferenceIcdEntryBody(BaseModel):
    description: str = Field(min_length=1, max_length=400)
    billable: bool = True
    category: str = Field(default="", max_length=120)
    user_description: str = Field(default="", max_length=400)
    starts_on: date | None = None
    ends_on: date | None = None
    active: bool = True


@router.get("/hcpcs")
async def list_reference_hcpcs_codes(
    tables: Tables,
    code: Annotated[str, Query(max_length=10)] = "",
    q: Annotated[str, Query(max_length=80)] = "",
    status: StatusName = "",
    penalty: bool | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> ReferenceHcpcsEntriesResponse:
    """The organization's HCPCS / CPT codes: by the start of a code, words of a description,
    active or not, or the penalty codes only."""
    found, total = await tables.tables.hcpcs(
        tables.tenant_id,
        CodeSearch(code=code, text=q, status=status, penalty=penalty, limit=limit, offset=offset),
    )
    return ReferenceHcpcsEntriesResponse(
        codes=[ReferenceHcpcsEntryModel.of(e) for e in found], total=total
    )


@router.put("/hcpcs/{code}", **CHANGE_LISTS)
async def save_reference_hcpcs_code(
    code: Annotated[str, Path(min_length=1, max_length=10)],
    body: ReferenceHcpcsEntryBody,
    tables: Tables,
) -> ReferenceHcpcsEntryModel:
    """Add a code by hand, or change a kept code's wording and the organization's fields."""
    saved = await tables.tables.save_hcpcs(
        tables.tenant_id,
        tables.user_id,
        HcpcsEntry(
            code=code,
            short_description=body.short_description,
            long_description=body.long_description,
            penalty=body.penalty,
            category=body.category,
            kind=body.kind,
            legacy_code=body.legacy_code,
            active=body.active,
        ),
    )
    return ReferenceHcpcsEntryModel.of(saved)


@router.get("/icd")
async def list_reference_icd_codes(
    tables: Tables,
    code: Annotated[str, Query(max_length=10)] = "",
    q: Annotated[str, Query(max_length=80)] = "",
    status: StatusName = "",
    limit: Limit = 50,
    offset: Offset = 0,
) -> ReferenceIcdEntriesResponse:
    """The organization's ICD-10 codes, by the start of a code or words of a description."""
    found, total = await tables.tables.icd(
        tables.tenant_id,
        CodeSearch(code=code, text=q, status=status, limit=limit, offset=offset),
    )
    return ReferenceIcdEntriesResponse(
        codes=[ReferenceIcdEntryModel.of(e) for e in found], total=total
    )


@router.put("/icd/{code}", **CHANGE_LISTS)
async def save_reference_icd_code(
    code: Annotated[str, Path(min_length=1, max_length=10)],
    body: ReferenceIcdEntryBody,
    tables: Tables,
) -> ReferenceIcdEntryModel:
    saved = await tables.tables.save_icd(
        tables.tenant_id,
        tables.user_id,
        IcdEntry(
            code=code,
            description=body.description,
            billable=body.billable,
            category=body.category,
            user_description=body.user_description,
            starts_on=body.starts_on,
            ends_on=body.ends_on,
            active=body.active,
        ),
    )
    return ReferenceIcdEntryModel.of(saved)
