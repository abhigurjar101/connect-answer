"""The order grid's extra columns for a page of orders (the old workflow bucket grid).

Looking needs `orders.see`. Asked with POST because a page names up to 200 orders.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.orders.api.desk_dependencies import OrderDeskClient, get_order_desk
from connect.modules.orders.api.permissions import SEE
from connect.modules.orders.domain.grid import MAX_GRID_ORDERS, GridFacts

router = APIRouter(prefix="/tenants/{tenant_id}/orders", tags=["orders"])

Client = Annotated[OrderDeskClient, Depends(get_order_desk)]


class OrderGridFactsBody(BaseModel):
    order_ids: list[UUID] = Field(max_length=MAX_GRID_ORDERS)


class OrderGridFactsModel(BaseModel):
    order_id: UUID
    primary_insurance: str
    secondary_insurance: str
    referral_source: str
    last_comment: str
    last_comment_at: datetime | None

    @classmethod
    def of(cls, facts: GridFacts) -> OrderGridFactsModel:
        return cls(
            order_id=facts.order_id,
            primary_insurance=facts.primary_insurance,
            secondary_insurance=facts.secondary_insurance,
            referral_source=facts.referral_source,
            last_comment=facts.last_comment,
            last_comment_at=facts.last_comment_at,
        )


class OrderGridFactsResponse(BaseModel):
    facts: list[OrderGridFactsModel]


@router.post("/grid-facts", **SEE)
async def list_order_grid_facts(body: OrderGridFactsBody, client: Client) -> OrderGridFactsResponse:
    """For each order: the insurance it bills first and second, its referral source and
    its newest note, cut short. An order not in your records comes back empty."""
    found = await client.desk.grid_facts(client.tenant_id, body.order_ids)
    return OrderGridFactsResponse(facts=[OrderGridFactsModel.of(f) for f in found])
