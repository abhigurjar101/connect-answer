"""An order type's version history and its links over HTTP (t_0107).

Looking needs `orders.see`; changing the links needs `orders.types.change`. Versions are
read-only: each change of the type's setup keeps one.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.orders.api.permissions import SEE
from connect.modules.orders.api.type_dependencies import OrderTypesClient, get_order_types
from connect.modules.orders.domain.type_versions import SECTION_LABEL, TypeLinks, TypeVersion
from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import ORDERS_TYPES_CHANGE, Level

TYPES_CHANGE = needs(ORDERS_TYPES_CHANGE, Level.WRITE)

router = APIRouter(prefix="/tenants/{tenant_id}/orders", tags=["orders"])

Client = Annotated[OrderTypesClient, Depends(get_order_types)]


class OrderTypeVersionModel(BaseModel):
    version: int
    at: datetime
    by: UUID | None
    changed: list[str]
    changed_labels: list[str]
    note: str

    @classmethod
    def of(cls, v: TypeVersion) -> OrderTypeVersionModel:
        return cls(
            version=v.version,
            at=v.at,
            by=v.by,
            changed=list(v.changed),
            changed_labels=[SECTION_LABEL.get(s, s) for s in v.changed],
            note=v.note,
        )


class OrderTypeVersionsResponse(BaseModel):
    versions: list[OrderTypeVersionModel]


class OrderTypeVersionDetail(OrderTypeVersionModel):
    snapshot: dict[str, Any]


class OrderTypeLinksModel(BaseModel):
    capabilities: list[str]
    product_ids: list[UUID]
    updated_at: datetime | None
    updated_by: UUID | None

    @classmethod
    def of(cls, links: TypeLinks) -> OrderTypeLinksModel:
        return cls(
            capabilities=list(links.capabilities),
            product_ids=list(links.product_ids),
            updated_at=links.updated_at,
            updated_by=links.updated_by,
        )


class OrderTypeLinksBody(BaseModel):
    capabilities: list[Annotated[str, Field(max_length=121)]] = Field(
        default_factory=list[str], max_length=40
    )
    product_ids: list[UUID] = Field(default_factory=list[UUID], max_length=200)


@router.get("/types/{code}/versions", **SEE)
async def list_order_type_versions(code: str, client: Client) -> OrderTypeVersionsResponse:
    """The type's versions, newest first: who changed it, when and which parts."""
    found = await client.types.type_versions(client.tenant_id, code)
    return OrderTypeVersionsResponse(versions=[OrderTypeVersionModel.of(v) for v in found])


@router.get("/types/{code}/versions/{number}", **SEE)
async def get_order_type_version(code: str, number: int, client: Client) -> OrderTypeVersionDetail:
    """One version with the whole setup as it then was. Read-only."""
    found = await client.types.type_version(client.tenant_id, code, number)
    base = OrderTypeVersionModel.of(found)
    return OrderTypeVersionDetail(**base.model_dump(), snapshot=dict(found.snapshot))


@router.get("/types/{code}/links", **SEE)
async def get_order_type_links(code: str, client: Client) -> OrderTypeLinksModel:
    return OrderTypeLinksModel.of(await client.types.links(client.tenant_id, code))


@router.put("/types/{code}/links", **TYPES_CHANGE)
async def save_order_type_links(
    code: str, body: OrderTypeLinksBody, client: Client
) -> OrderTypeLinksModel:
    """The AI employee capabilities that work the type's orders and the inventory items it
    uses. A change keeps a new version of the type."""
    links = await client.types.save_links(
        client.tenant_id,
        client.user_id,
        code,
        capabilities=body.capabilities,
        product_ids=body.product_ids,
    )
    return OrderTypeLinksModel.of(links)
