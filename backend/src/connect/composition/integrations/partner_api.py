"""The partner API: routes another system calls with a token from `POST /partner/token`
(an organization's integration account). Each route needs its own scope; the work is the
owner module's own use case, marked as the partner API's.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.composition.inventory.wiring import inventory_service
from connect.modules.identity.api.api_account_routes import PartnerCaller, partner_caller
from connect.modules.inventory.domain.stock import Actor, Item

router = APIRouter(prefix="/partner/products", tags=["partner api"])

Reader = Annotated[PartnerCaller, Depends(partner_caller("products.read"))]
Writer = Annotated[PartnerCaller, Depends(partner_caller("products.write"))]


class PartnerProductModel(BaseModel):
    code: str
    name: str
    billing_code: str
    manufacturer: str
    unit: str
    active: bool

    @classmethod
    def of(cls, item: Item) -> PartnerProductModel:
        return cls(
            code=item.code,
            name=item.name,
            billing_code=item.billing_code,
            manufacturer=item.manufacturer,
            unit=item.unit,
            active=item.active,
        )


class PartnerProductsModel(BaseModel):
    products: list[PartnerProductModel]
    total: int


class PartnerProductBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    billing_code: str = Field(default="", max_length=20)
    manufacturer: str = Field(default="", max_length=120)
    unit: str = Field(default="each", max_length=20)
    active: bool = True


@router.get("")
async def list_partner_products(
    caller: Reader,
    search: Annotated[str, Query(max_length=60)] = "",
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> PartnerProductsModel:
    items, total = await inventory_service(caller.session).items(
        caller.tenant_id, search=search, active_only=False, limit=limit, offset=offset
    )
    return PartnerProductsModel(products=[PartnerProductModel.of(i) for i in items], total=total)


@router.put("/{code}")
async def put_partner_product(
    code: str, body: PartnerProductBody, caller: Writer
) -> PartnerProductModel:
    """Adds the product, or changes the one with this code (a product master feed)."""
    service = inventory_service(caller.session)
    actor = Actor(module="partner_api")
    items, _ = await service.items(caller.tenant_id, search=code[:60], active_only=False)
    found = next((i for i in items if i.code.lower() == code.strip().lower()), None)
    if found is None:
        made = await service.add_item(
            caller.tenant_id,
            code=code[:40],
            name=body.name,
            billing_code=body.billing_code,
            manufacturer=body.manufacturer,
            unit=body.unit,
            by=actor,
        )
        return PartnerProductModel.of(made)
    changed = await service.change_item(
        caller.tenant_id,
        found.id,
        name=body.name,
        billing_code=body.billing_code,
        manufacturer=body.manufacturer,
        unit=body.unit,
        reorder_point=found.reorder_point,
        active=body.active,
        by=actor,
    )
    return PartnerProductModel.of(changed)
