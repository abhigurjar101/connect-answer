"""An order's safety checklist over HTTP (wave 2): home safety checked, equipment set up
and working, and the patient taught, with the topics covered. The home safety, setup and
education order checks read it.

Looking needs `orders.see`; confirming needs `orders.change`. Every route names the
organization in the path, the signed-in person must belong to it, and an order of another
organization is answered as not found.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.orders.api.dependencies import OrdersClient, get_orders
from connect.modules.orders.api.permissions import CHANGE, SEE
from connect.modules.orders.application.safety import SafetyChecklistService
from connect.modules.orders.domain.safety import TOPICS_REVIEWED, SafetyChecklist
from connect.platform.common.errors import ServiceUnavailableError

router = APIRouter(prefix="/tenants/{tenant_id}/orders", tags=["orders"])

Client = Annotated[OrdersClient, Depends(get_orders)]


def _safety(client: OrdersClient) -> SafetyChecklistService:
    if client.safety is None:
        raise ServiceUnavailableError("the safety checklist is not configured")
    return client.safety


class OrderSafetyTopicModel(BaseModel):
    code: str
    label: str


class OrderSafetyChecklistModel(BaseModel):
    order_id: UUID
    home_safety_checked: bool
    setup_completed: bool
    education_given: bool
    education_topics: list[str]
    note: str
    updated_at: datetime | None
    updated_by: UUID | None
    home_safety_by: UUID | None
    home_safety_at: datetime | None
    setup_by: UUID | None
    setup_at: datetime | None
    education_by: UUID | None
    education_at: datetime | None
    starter_topics: list[OrderSafetyTopicModel]
    """The starter education topics: a draft until the organization reviews them."""
    topics_need_review: bool

    @classmethod
    def of(
        cls, order_id: UUID, kept: SafetyChecklist | None, topics: dict[str, str]
    ) -> OrderSafetyChecklistModel:
        starter = [OrderSafetyTopicModel(code=c, label=label) for c, label in topics.items()]
        if kept is None:
            return cls(
                order_id=order_id,
                home_safety_checked=False,
                setup_completed=False,
                education_given=False,
                education_topics=[],
                note="",
                updated_at=None,
                updated_by=None,
                home_safety_by=None,
                home_safety_at=None,
                setup_by=None,
                setup_at=None,
                education_by=None,
                education_at=None,
                starter_topics=starter,
                topics_need_review=not TOPICS_REVIEWED,
            )
        return cls(
            order_id=order_id,
            home_safety_checked=kept.home_safety_checked,
            setup_completed=kept.setup_completed,
            education_given=kept.education_given,
            education_topics=list(kept.education_topics),
            note=kept.note,
            updated_at=kept.updated_at,
            updated_by=kept.updated_by,
            home_safety_by=kept.home_safety_by,
            home_safety_at=kept.home_safety_at,
            setup_by=kept.setup_by,
            setup_at=kept.setup_at,
            education_by=kept.education_by,
            education_at=kept.education_at,
            starter_topics=starter,
            topics_need_review=not TOPICS_REVIEWED,
        )


class OrderSafetyChecklistBody(BaseModel):
    home_safety_checked: bool = False
    setup_completed: bool = False
    education_given: bool = False
    education_topics: list[Annotated[str, Field(max_length=40)]] = Field(
        default_factory=list[str], max_length=12
    )
    note: str = Field(default="", max_length=500)


@router.get("/{order_id}/safety-checklist", **SEE)
async def get_order_safety_checklist(order_id: UUID, client: Client) -> OrderSafetyChecklistModel:
    """What was confirmed at delivery or setup. Nothing confirmed yet: every part false."""
    safety = _safety(client)
    kept = await safety.checklist(client.tenant_id, order_id)
    return OrderSafetyChecklistModel.of(order_id, kept, safety.topics())


@router.put("/{order_id}/safety-checklist", **CHANGE)
async def save_order_safety_checklist(
    order_id: UUID, body: OrderSafetyChecklistBody, client: Client
) -> OrderSafetyChecklistModel:
    """Confirm (or take back) home safety, setup and education. Each part that changes is
    stamped with who and when. A closed order's checklist is read only."""
    safety = _safety(client)
    saved = await safety.save(
        client.tenant_id,
        order_id,
        client.user_id,
        home_safety_checked=body.home_safety_checked,
        setup_completed=body.setup_completed,
        education_given=body.education_given,
        education_topics=body.education_topics,
        note=body.note,
    )
    return OrderSafetyChecklistModel.of(order_id, saved, safety.topics())
