"""The organization's own Medicare ZIP codes over HTTP (the old "Medicare State Zip Code"
tab). Looking needs `billing.see`; adding and changing need `billing.pricing.change`. A
row is switched off, never deleted; an active row's rural answer wins over the public rural
ZIP file when a Medicare allowed amount is looked up."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.billing.api.permissions import PRICING, SEE
from connect.modules.billing.application.medicare_zips import MedicareZipService, ZipSearch
from connect.modules.billing.domain.medicare_zips import MedicareZip
from connect.modules.billing.infrastructure.medicare_zips_repository import SqlMedicareZipStore
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access

router = APIRouter(
    prefix="/tenants/{tenant_id}/billing/pricing/medicare/zip-codes", tags=["billing-pricing"]
)


class _Zips:
    def __init__(self, tenant_id: UUID, user_id: UUID, service: MedicareZipService) -> None:
        self.tenant_id = tenant_id
        self.user_id = user_id
        self.service = service


async def get_zips(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AsyncIterator[_Zips]:
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use billing")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield _Zips(
                tenant_id, principal.user_id, MedicareZipService(SqlMedicareZipStore(session))
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Zips = Annotated[_Zips, Depends(get_zips)]


class BillingMedicareZipBody(BaseModel):
    state: str = Field(min_length=2, max_length=2)
    zip: str = Field(min_length=5, max_length=10)
    region: str = Field(default="", max_length=120)
    cba: str = Field(default="", max_length=120)
    cba_name: str = Field(default="", max_length=120)
    rural: bool = False
    schedule_id: UUID | None = None
    """The fee schedule the row is for. Empty: every Medicare schedule."""
    active: bool = True

    def row(self) -> MedicareZip:
        now = utcnow()
        return MedicareZip(
            id=uuid4(),
            tenant_id=uuid4(),
            state=self.state,
            zip=self.zip,
            created_at=now,
            updated_at=now,
            region=self.region,
            cba=self.cba,
            cba_name=self.cba_name,
            rural=self.rural,
            schedule_id=self.schedule_id,
            active=self.active,
        )


class BillingMedicareZipModel(BaseModel):
    id: UUID
    state: str
    zip: str
    region: str
    cba: str
    cba_name: str
    rural: bool
    schedule_id: UUID | None
    active: bool
    updated_at: datetime

    @classmethod
    def of(cls, row: MedicareZip) -> BillingMedicareZipModel:
        return cls(
            id=row.id,
            state=row.state,
            zip=row.zip,
            region=row.region,
            cba=row.cba,
            cba_name=row.cba_name,
            rural=row.rural,
            schedule_id=row.schedule_id,
            active=row.active,
            updated_at=row.updated_at,
        )


class BillingMedicareZipsResponse(BaseModel):
    zip_codes: list[BillingMedicareZipModel]
    total: int


@router.get("", **SEE)
async def list_billing_medicare_zips(
    zips: Zips,
    state: Annotated[str, Query(max_length=2)] = "",
    q: Annotated[str, Query(max_length=60)] = "",
    schedule_id: UUID | None = None,
    inactive: bool = True,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=100000)] = 0,
) -> BillingMedicareZipsResponse:
    """With a schedule, its rows and the rows for every schedule."""
    rows, total = await zips.service.search(
        zips.tenant_id,
        ZipSearch(
            state=state,
            text=q,
            schedule_id=schedule_id,
            include_inactive=inactive,
            limit=limit,
            offset=offset,
        ),
    )
    return BillingMedicareZipsResponse(
        zip_codes=[BillingMedicareZipModel.of(r) for r in rows], total=total
    )


@router.post("", **PRICING)
async def add_billing_medicare_zip(
    body: BillingMedicareZipBody, zips: Zips
) -> BillingMedicareZipModel:
    return BillingMedicareZipModel.of(
        await zips.service.add(zips.tenant_id, zips.user_id, body.row())
    )


@router.put("/{zip_id}", **PRICING)
async def change_billing_medicare_zip(
    zip_id: UUID, body: BillingMedicareZipBody, zips: Zips
) -> BillingMedicareZipModel:
    return BillingMedicareZipModel.of(
        await zips.service.change(zips.tenant_id, zips.user_id, zip_id, body.row())
    )
