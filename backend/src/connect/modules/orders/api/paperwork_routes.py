"""An order's paperwork over HTTP: the papers on file, the ones the order needs, adding one,
making the missing ones, asking for a paper, receiving it with a document, signing it,
rejecting and recertifying it, its history, what it says (sealed), the papers about to
expire, and the client's paperwork settings.

Looking needs `orders.see`; every change needs `orders.change`; what a paper says needs
`orders.medical.see` to look and `orders.medical.change` to change. Every route names the
organization in the path, the signed-in person must belong to it, and an order or a paper
of another organization is answered as not found. A paper's `legacy_id` is never returned.
Nothing is deleted.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.orders.api.dependencies import OrdersClient, get_orders
from connect.modules.orders.api.permissions import CHANGE, MEDICAL_CHANGE, MEDICAL_SEE, SEE
from connect.modules.orders.application.paperwork import NeedState
from connect.modules.orders.domain.paperwork import (
    Paper,
    PaperMedical,
    PaperMove,
    PaperworkSettings,
    purpose_of,
    requested_how_of,
)
from connect.platform.auth.digital_pin import digital_pin_confirmed

router = APIRouter(prefix="/tenants/{tenant_id}/orders", tags=["orders"])

Client = Annotated[OrdersClient, Depends(get_orders)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]


class OrderPaperModel(BaseModel):
    id: UUID
    order_id: UUID
    item_id: UUID | None
    kind: str
    state: str
    """needed, requested, received, valid or expired, as of today."""
    purpose: str
    requested_from: UUID | None
    requested_how: str | None
    requested_at: datetime | None
    reask_count: int
    next_reask_on: date | None
    document_id: UUID | None
    received_at: datetime | None
    signed_on: date | None
    valid_from: date | None
    valid_until: date | None
    length_of_need_months: int | None
    replaces_id: UUID | None
    replaced_by_id: UUID | None
    rejected_reason: str
    warned_on: date | None
    valid_today: bool
    created_at: datetime
    updated_at: datetime
    created_by: UUID | None
    updated_by: UUID | None
    source: str

    @classmethod
    def of(cls, paper: Paper, today: date) -> OrderPaperModel:
        return cls(
            id=paper.id,
            order_id=paper.order_id,
            item_id=paper.item_id,
            kind=paper.kind,
            state=paper.state_on(today),
            purpose=paper.purpose,
            requested_from=paper.requested_from,
            requested_how=paper.requested_how,
            requested_at=paper.requested_at,
            reask_count=paper.reask_count,
            next_reask_on=paper.next_reask_on,
            document_id=paper.document_id,
            received_at=paper.received_at,
            signed_on=paper.signed_on,
            valid_from=paper.valid_from,
            valid_until=paper.valid_until,
            length_of_need_months=paper.length_of_need_months,
            replaces_id=paper.replaces_id,
            replaced_by_id=paper.replaced_by_id,
            rejected_reason=paper.rejected_reason,
            warned_on=paper.warned_on,
            valid_today=paper.valid_on(today),
            created_at=paper.created_at,
            updated_at=paper.updated_at,
            created_by=paper.created_by,
            updated_by=paper.updated_by,
            source=paper.source,
        )


class OrderPapersResponse(BaseModel):
    papers: list[OrderPaperModel]
    """Oldest first, replaced ones included."""


class OrderPapersPageResponse(BaseModel):
    papers: list[OrderPaperModel]
    total: int


class OrderPaperNeedModel(BaseModel):
    kind: str
    item_id: UUID | None
    item_code: str
    origin: str
    """type, item or payer: which setting asks for it."""
    paper: OrderPaperModel | None
    """The paper on file for it, not replaced."""
    valid: bool
    """A paper of it is valid today (a replaced one included while it lasts)."""
    expiring: bool
    """The paper on file expires within 30 days."""


class OrderPaperNeedsResponse(BaseModel):
    needs: list[OrderPaperNeedModel]


class OrderPaperAddBody(BaseModel):
    kind: str = Field(max_length=20)
    item_id: UUID | None = None
    purpose: str = Field(default="initial", max_length=20)
    """initial or revision. A recertification is made from the paper on file."""


class OrderPaperRequestBody(BaseModel):
    how: str = Field(max_length=10)
    """fax, portal or hand."""
    requested_from: UUID | None = None
    """The person asked, from the directory."""


class OrderPaperReceiveBody(BaseModel):
    document_id: UUID


class OrderPaperSignBody(BaseModel):
    signed_on: date
    valid_from: date | None = None
    """The first day it is valid: the signed date when none is given."""
    valid_until: date | None = None
    length_of_need_months: int | None = Field(default=None, ge=1, le=99)
    """99 is for life. Give this or a last valid day, not both."""


class OrderPaperRejectBody(BaseModel):
    reason: str = Field(max_length=500)


class OrderPaperMoveModel(BaseModel):
    action: str
    from_state: str | None
    to_state: str
    at: datetime
    by_user: UUID | None
    by_module: str
    note: str

    @classmethod
    def of(cls, move: PaperMove) -> OrderPaperMoveModel:
        return cls(
            action=move.action,
            from_state=move.from_state,
            to_state=move.to_state,
            at=move.at,
            by_user=move.by_user,
            by_module=move.by_module,
            note=move.note,
        )


class OrderPaperHistoryResponse(BaseModel):
    moves: list[OrderPaperMoveModel]
    """Oldest first."""


class OrderPaperMedicalModel(BaseModel):
    diagnoses: list[str] = Field(default_factory=list[str], max_length=12)
    answers: dict[str, str] = Field(default_factory=dict[str, str], max_length=50)

    @classmethod
    def of(cls, medical: PaperMedical) -> OrderPaperMedicalModel:
        return cls(diagnoses=list(medical.diagnoses), answers=dict(medical.answers))


class OrderPaperworkSettingsModel(BaseModel):
    by_type: dict[str, list[str]]
    """Per order type, the paperwork kinds an order needs for the whole order."""
    by_item: dict[str, list[str]]
    """Per item code, the paperwork kinds each such item needs."""
    signed_window_days: int
    reask_limit: int
    reask_days: int
    updated_at: datetime | None
    updated_by: UUID | None

    @classmethod
    def of(cls, settings: PaperworkSettings) -> OrderPaperworkSettingsModel:
        return cls(
            by_type={k: list(v) for k, v in settings.by_type.items()},
            by_item={k: list(v) for k, v in settings.by_item.items()},
            signed_window_days=settings.signed_window_days,
            reask_limit=settings.reask_limit,
            reask_days=settings.reask_days,
            updated_at=settings.updated_at,
            updated_by=settings.updated_by,
        )


class OrderPaperworkSettingsBody(BaseModel):
    by_type: dict[str, list[str]] = Field(default_factory=dict[str, list[str]], max_length=100)
    by_item: dict[str, list[str]] = Field(default_factory=dict[str, list[str]], max_length=500)
    signed_window_days: int = Field(default=90, ge=0, le=3650)
    reask_limit: int = Field(default=2, ge=0, le=10)
    reask_days: int = Field(default=3, ge=1, le=30)


def _need(state: NeedState, today: date) -> OrderPaperNeedModel:
    return OrderPaperNeedModel(
        kind=state.need.kind,
        item_id=state.need.item_id,
        item_code=state.need.item_code,
        origin=state.need.origin,
        paper=OrderPaperModel.of(state.paper, today) if state.paper is not None else None,
        valid=state.valid,
        expiring=state.expiring,
    )


@router.get("/paperwork/expiring", **SEE)
async def list_expiring_order_paperwork(
    client: Client,
    within: Annotated[int, Query(ge=0, le=365)] = 30,
    limit: Limit = 50,
    offset: Offset = 0,
) -> OrderPapersPageResponse:
    """Signed papers whose last day is within `within` days (30 by default), not yet
    replaced, of orders that are not cancelled; the soonest first."""
    papers = client.paperwork
    found, total = await papers.expiring_page(
        client.tenant_id, within=within, limit=limit, offset=offset
    )
    today = papers.today()
    return OrderPapersPageResponse(
        papers=[OrderPaperModel.of(p, today) for p in found], total=total
    )


@router.get("/paperwork/settings", **SEE)
async def get_order_paperwork_settings(client: Client) -> OrderPaperworkSettingsModel:
    return OrderPaperworkSettingsModel.of(await client.paperwork.settings(client.tenant_id))


@router.put("/paperwork/settings", **CHANGE)
async def save_order_paperwork_settings(
    body: OrderPaperworkSettingsBody, client: Client
) -> OrderPaperworkSettingsModel:
    """The papers an order needs per order type and per item code, the window for a
    signed date, and how often and how far apart a paper is asked for again."""
    saved = await client.paperwork.save_settings(
        client.tenant_id,
        client.user_id,
        by_type=body.by_type,
        by_item=body.by_item,
        signed_window_days=body.signed_window_days,
        reask_limit=body.reask_limit,
        reask_days=body.reask_days,
    )
    return OrderPaperworkSettingsModel.of(saved)


@router.get("/{order_id}/paperwork", **SEE)
async def list_order_paperwork(order_id: UUID, client: Client) -> OrderPapersResponse:
    papers = client.paperwork
    found = await papers.of_order(client.tenant_id, order_id)
    today = papers.today()
    return OrderPapersResponse(papers=[OrderPaperModel.of(p, today) for p in found])


@router.get("/{order_id}/paperwork/required", **SEE)
async def list_required_order_paperwork(order_id: UUID, client: Client) -> OrderPaperNeedsResponse:
    """The papers the order needs, as the settings and the primary payer's own paperwork
    decide, each with the paper on file and whether it is valid today."""
    papers = client.paperwork
    needs = await papers.required(client.tenant_id, order_id)
    today = papers.today()
    return OrderPaperNeedsResponse(needs=[_need(n, today) for n in needs])


@router.post("/{order_id}/paperwork", **CHANGE)
async def add_order_paper(
    order_id: UUID, body: OrderPaperAddBody, client: Client
) -> OrderPaperModel:
    papers = client.paperwork
    made = await papers.add(
        client.tenant_id,
        client.user_id,
        order_id,
        body.kind,
        item_id=body.item_id,
        purpose=purpose_of(body.purpose),
    )
    return OrderPaperModel.of(made, papers.today())


@router.post("/{order_id}/paperwork/sync", **CHANGE)
async def sync_order_paperwork(order_id: UUID, client: Client) -> OrderPapersResponse:
    """Add a needed paper for each one the order needs that has none on file."""
    papers = client.paperwork
    made = await papers.sync(client.tenant_id, order_id, by=client.user_id)
    today = papers.today()
    return OrderPapersResponse(papers=[OrderPaperModel.of(p, today) for p in made])


@router.get("/{order_id}/paperwork/{paper_id}", **SEE)
async def get_order_paper(order_id: UUID, paper_id: UUID, client: Client) -> OrderPaperModel:
    papers = client.paperwork
    found = await papers.existing(client.tenant_id, order_id, paper_id)
    return OrderPaperModel.of(found, papers.today())


@router.post("/{order_id}/paperwork/{paper_id}/request", **CHANGE)
async def request_order_paper(
    order_id: UUID, paper_id: UUID, body: OrderPaperRequestBody, client: Client
) -> OrderPaperModel:
    """Ask for the paper, or ask again, up to the client's limit."""
    papers = client.paperwork
    asked = await papers.request(
        client.tenant_id,
        order_id,
        paper_id,
        how=requested_how_of(body.how),
        requested_from=body.requested_from,
        by=client.user_id,
    )
    return OrderPaperModel.of(asked, papers.today())


@router.post("/{order_id}/paperwork/{paper_id}/receive", **CHANGE)
async def receive_order_paper(
    order_id: UUID, paper_id: UUID, body: OrderPaperReceiveBody, client: Client
) -> OrderPaperModel:
    """The paper came back as a document of the organization."""
    papers = client.paperwork
    got = await papers.receive(
        client.tenant_id, order_id, paper_id, body.document_id, by=client.user_id
    )
    return OrderPaperModel.of(got, papers.today())


@router.post("/{order_id}/paperwork/{paper_id}/sign", **CHANGE)
async def sign_order_paper(
    order_id: UUID,
    paper_id: UUID,
    body: OrderPaperSignBody,
    client: Client,
    _pin: Annotated[None, Depends(digital_pin_confirmed("orders.paperwork.sign"))],
) -> OrderPaperModel:
    """The received paper is signed: its signed date and validity."""
    papers = client.paperwork
    done = await papers.sign(
        client.tenant_id,
        order_id,
        paper_id,
        signed_on=body.signed_on,
        valid_from=body.valid_from,
        valid_until=body.valid_until,
        length_of_need=body.length_of_need_months,
        by=client.user_id,
    )
    return OrderPaperModel.of(done, papers.today())


@router.post("/{order_id}/paperwork/{paper_id}/reject", **CHANGE)
async def reject_order_paper(
    order_id: UUID, paper_id: UUID, body: OrderPaperRejectBody, client: Client
) -> OrderPaperModel:
    """The paper will not do: it is needed again, with the reason kept."""
    papers = client.paperwork
    back = await papers.reject(client.tenant_id, order_id, paper_id, body.reason, by=client.user_id)
    return OrderPaperModel.of(back, papers.today())


@router.post("/{order_id}/paperwork/{paper_id}/recertify", **CHANGE)
async def recertify_order_paper(order_id: UUID, paper_id: UUID, client: Client) -> OrderPaperModel:
    """A new paper that replaces this one; this one stays as history."""
    papers = client.paperwork
    made = await papers.recertify(client.tenant_id, order_id, paper_id, by=client.user_id)
    return OrderPaperModel.of(made, papers.today())


@router.get("/{order_id}/paperwork/{paper_id}/history", **SEE)
async def get_order_paper_history(
    order_id: UUID, paper_id: UUID, client: Client
) -> OrderPaperHistoryResponse:
    moves = await client.paperwork.history(client.tenant_id, order_id, paper_id)
    return OrderPaperHistoryResponse(moves=[OrderPaperMoveModel.of(m) for m in moves])


@router.get("/{order_id}/paperwork/{paper_id}/medical", **MEDICAL_SEE)
async def get_order_paper_medical(
    order_id: UUID, paper_id: UUID, client: Client
) -> OrderPaperMedicalModel:
    found = await client.paperwork.medical(client.tenant_id, order_id, paper_id)
    return OrderPaperMedicalModel.of(found)


@router.put("/{order_id}/paperwork/{paper_id}/medical", **MEDICAL_CHANGE)
async def put_order_paper_medical(
    order_id: UUID, paper_id: UUID, body: OrderPaperMedicalModel, client: Client
) -> OrderPaperMedicalModel:
    saved = await client.paperwork.put_medical(
        client.tenant_id,
        client.user_id,
        order_id,
        paper_id,
        diagnoses=body.diagnoses,
        answers=body.answers,
    )
    return OrderPaperMedicalModel.of(saved)
