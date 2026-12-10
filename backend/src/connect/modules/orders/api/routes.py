"""Orders over HTTP: a list with filters, one order, adding and changing an order and its
items, moving its status, its history, running its checks, the check settings, and the
sealed medical part.

Looking needs `orders.see`; adding, changing, moving and the check settings need
`orders.change`; the medical part needs `orders.medical.see` to look and
`orders.medical.change` to change. No route writes a status: a move goes through the one
service call that checks it against the table and keeps its history. Every route names the
organization in the path, the signed-in person must belong to it, and an order of another
organization is answered as not found. An order's `legacy_id` is never returned, and its
medical part only on the medical routes. Intake's old order routes keep their shapes and
reach the same records.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.orders.api.dependencies import OrdersClient, get_orders
from connect.modules.orders.api.permissions import CHANGE, MEDICAL_CHANGE, MEDICAL_SEE, SEE
from connect.modules.orders.application.ports import OrderFilter
from connect.modules.orders.application.service import ItemDraft, LineDraft, OrderDraft
from connect.modules.orders.domain.checks import REGISTRY, CheckSettings, Outcome
from connect.modules.orders.domain.orders import (
    Approval,
    Item,
    Order,
    OrderStatus,
    StatusMove,
    approval_of,
    purpose_of,
    status_of,
)
from connect.platform.common.errors import ValidationError

router = APIRouter(prefix="/tenants/{tenant_id}/orders", tags=["orders"])

Client = Annotated[OrdersClient, Depends(get_orders)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]
Status = Annotated[str, Query(max_length=20)]


class StoredOrderItemModel(BaseModel):
    id: UUID
    code: str
    quantity: int
    charge_cents: int | None
    authorization_required: bool | None
    price_type: str
    modifiers: list[str]

    @classmethod
    def of(cls, item: Item) -> StoredOrderItemModel:
        return cls(
            id=item.id,
            code=item.code,
            quantity=item.quantity,
            charge_cents=item.charge_cents,
            authorization_required=item.authorization_required,
            price_type=item.price_type,
            modifiers=list(item.modifiers),
        )


class StoredOrderModel(BaseModel):
    id: UUID
    contact_id: UUID
    number: str
    status: str
    order_type: str
    branch_id: UUID | None
    order_date: str
    needed_date: str
    self_pay: bool
    prescriber_name: str
    prescriber_npi: str
    external_id: str
    items: list[StoredOrderItemModel]
    created_at: datetime
    updated_at: datetime
    status_changed_at: datetime | None
    created_by: UUID | None
    updated_by: UUID | None
    source: str
    assignee_id: UUID | None
    purpose: str
    """delivery, pickup or exchange."""
    from_order_id: UUID | None
    made_from: str
    """copy, split, pickup or exchange: how it was made from `from_order_id`."""
    approval: str
    """Empty (none needed), pending, approved or rejected."""
    approval_by: UUID | None
    approval_at: datetime | None
    approval_note: str
    owner_id: UUID | None = None
    """The person answerable for the order (beside the assignee who works it)."""
    warehouse_id: UUID | None = None
    """The inventory location that fills the order."""
    deleted_at: datetime | None = None
    """Set on a draft a person deleted: it is cancelled and left out of the lists."""
    deleted_by: UUID | None = None
    delete_reason: str = ""
    referring_name: str = ""
    referring_npi: str = ""
    """The referring provider beside the prescriber (wave 3), carried to the claim."""
    pcp_name: str = ""
    pcp_npi: str = ""
    contract_id: UUID | None = None
    """The payer contract linked to the order (wave 3)."""

    @classmethod
    def of(cls, order: Order) -> StoredOrderModel:
        return cls(
            id=order.id,
            contact_id=order.contact_id,
            number=order.number,
            status=order.status,
            order_type=order.order_type,
            branch_id=order.branch_id,
            order_date=order.order_date,
            needed_date=order.needed_date,
            self_pay=order.self_pay,
            prescriber_name=order.prescriber_name,
            prescriber_npi=order.prescriber_npi,
            external_id=order.external_id,
            items=[StoredOrderItemModel.of(item) for item in order.items],
            created_at=order.created_at,
            updated_at=order.updated_at,
            status_changed_at=order.status_changed_at,
            created_by=order.created_by,
            updated_by=order.updated_by,
            source=order.source,
            assignee_id=order.assignee_id,
            purpose=order.purpose,
            from_order_id=order.from_order_id,
            made_from=order.made_from,
            approval=order.approval,
            approval_by=order.approval_by,
            approval_at=order.approval_at,
            approval_note=order.approval_note,
            owner_id=order.owner_id,
            warehouse_id=order.warehouse_id,
            deleted_at=order.deleted_at,
            deleted_by=order.deleted_by,
            delete_reason=order.delete_reason,
            referring_name=order.referring_name,
            referring_npi=order.referring_npi,
            pcp_name=order.pcp_name,
            pcp_npi=order.pcp_npi,
            contract_id=order.contract_id,
        )


class OrdersResponse(BaseModel):
    orders: list[StoredOrderModel]
    total: int


class OrderItemBody(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    quantity: int = Field(default=1, ge=1, le=999999)
    charge_cents: int | None = Field(default=None, ge=0)
    authorization_required: bool | None = None
    price_type: str = Field(default="", max_length=20)
    modifiers: list[str] = Field(default_factory=list[str], max_length=4)

    def draft(self) -> ItemDraft:
        return ItemDraft(
            code=self.code,
            quantity=self.quantity,
            charge_cents=self.charge_cents,
            authorization_required=self.authorization_required,
            price_type=self.price_type,
            modifiers=tuple(self.modifiers),
        )


class OrderBody(BaseModel):
    contact_id: UUID
    order_type: str = Field(default="", max_length=20)
    branch_id: UUID | None = None
    order_date: str = Field(default="", max_length=10)
    needed_date: str = Field(default="", max_length=10)
    self_pay: bool = False
    prescriber_name: str = Field(default="", max_length=120)
    prescriber_npi: str = Field(default="", max_length=10)
    external_id: str = Field(default="", max_length=60)
    referring_name: str | None = Field(default=None, max_length=120)
    """None (left out): kept as it is on a change."""
    referring_npi: str | None = Field(default=None, max_length=10)
    pcp_name: str | None = Field(default=None, max_length=120)
    pcp_npi: str | None = Field(default=None, max_length=10)

    def draft(self) -> OrderDraft:
        return OrderDraft(
            contact_id=self.contact_id,
            order_type=self.order_type,
            branch_id=self.branch_id,
            order_date=self.order_date,
            needed_date=self.needed_date,
            self_pay=self.self_pay,
            prescriber_name=self.prescriber_name,
            prescriber_npi=self.prescriber_npi,
            external_id=self.external_id,
            referring_name=self.referring_name,
            referring_npi=self.referring_npi,
            pcp_name=self.pcp_name,
            pcp_npi=self.pcp_npi,
        )


class OrderAddBody(OrderBody):
    items: list[OrderItemBody] = Field(default_factory=list[OrderItemBody], max_length=60)


class StatusMoveBody(BaseModel):
    to: str = Field(max_length=20)
    """open, on_hold, done or cancelled."""
    reason: str = Field(default="", max_length=500)


class CheckResultModel(BaseModel):
    key: str
    label: str
    severity: str
    state: str
    """passed, failed, skipped (a self-pay order) or not_available (needs a module that
    does not exist yet)."""
    detail: str


class CheckOutcomeModel(BaseModel):
    results: list[CheckResultModel]
    frozen: bool
    """The order is completed: no check runs."""
    blocked: bool
    """An error failed: the move is refused."""

    @classmethod
    def of(cls, outcome: Outcome) -> CheckOutcomeModel:
        return cls(
            results=[
                CheckResultModel(
                    key=r.key, label=r.label, severity=r.severity, state=r.state, detail=r.detail
                )
                for r in outcome.results
            ],
            frozen=outcome.frozen,
            blocked=outcome.blocked,
        )


class StatusMovedResponse(BaseModel):
    order: StoredOrderModel
    checks: CheckOutcomeModel


class StatusMoveModel(BaseModel):
    from_status: str | None
    to_status: str
    at: datetime
    by_user: UUID | None
    by_module: str
    reason: str

    @classmethod
    def of(cls, move: StatusMove) -> StatusMoveModel:
        return cls(
            from_status=move.from_status,
            to_status=move.to_status,
            at=move.at,
            by_user=move.by_user,
            by_module=move.by_module,
            reason=move.reason,
        )


class StatusHistoryResponse(BaseModel):
    moves: list[StatusMoveModel]
    """Oldest first."""


class CheckSettingModel(BaseModel):
    key: str = Field(max_length=40)
    severity: str = Field(max_length=20)
    """information, warning or error."""
    kinds: list[str] = Field(default_factory=list[str], max_length=40)
    """For documents_present: the document kinds the order needs."""


class CheckSettingsModel(BaseModel):
    order_type: str
    """Empty for every order type without settings of its own."""
    status: str
    checks: list[CheckSettingModel]
    updated_at: datetime
    updated_by: UUID | None

    @classmethod
    def of(cls, settings: CheckSettings) -> CheckSettingsModel:
        return cls(
            order_type=settings.order_type,
            status=settings.status,
            checks=[
                CheckSettingModel(key=c.key, severity=c.severity, kinds=list(c.kinds))
                for c in settings.checks
            ],
            updated_at=settings.updated_at,
            updated_by=settings.updated_by,
        )


class CheckModel(BaseModel):
    key: str
    label: str
    available: bool
    insurance: bool
    takes_kinds: bool


class CheckSettingsResponse(BaseModel):
    checks: list[CheckModel]
    """Every check there is."""
    settings: list[CheckSettingsModel]


class CheckSettingsBody(BaseModel):
    order_type: str = Field(default="", max_length=20)
    checks: list[CheckSettingModel] = Field(default_factory=list[CheckSettingModel], max_length=40)


class MedicalLineModel(BaseModel):
    item_id: UUID
    diagnoses: list[str] = Field(default_factory=list[str], max_length=12)
    notes: str = Field(default="", max_length=255)


class MedicalModel(BaseModel):
    lines: list[MedicalLineModel]
    necessity: str

    @classmethod
    def of(cls, order: Order) -> MedicalModel:
        return cls(
            lines=[
                MedicalLineModel(
                    item_id=line.item_id, diagnoses=list(line.diagnoses), notes=line.notes
                )
                for line in order.medical.lines
            ],
            necessity=order.medical.necessity,
        )


class MedicalBody(BaseModel):
    lines: list[MedicalLineModel] = Field(default_factory=list[MedicalLineModel], max_length=60)
    necessity: str = Field(default="", max_length=4000)


def _status(value: str) -> OrderStatus | None:
    return status_of(value) if value else None


def _approval(value: str) -> Approval | None:
    if not value:
        return None
    found = approval_of(value)
    if not found:
        raise ValidationError("the approval filter is pending, approved or rejected")
    return found


@router.get("", **SEE)
async def list_orders(
    client: Client,
    status: Status = "",
    order_type: Annotated[str, Query(max_length=20)] = "",
    contact_id: UUID | None = None,
    branch_id: UUID | None = None,
    number: Annotated[str, Query(max_length=40)] = "",
    assignee_id: UUID | None = None,
    unassigned: bool = False,
    approval: Annotated[str, Query(max_length=20)] = "",
    purpose: Annotated[str, Query(max_length=20)] = "",
    from_order_id: UUID | None = None,
    owner_id: UUID | None = None,
    warehouse_id: UUID | None = None,
    deleted: bool = False,
    prescriber: Annotated[str, Query(max_length=80)] = "",
    needed_from: Annotated[str, Query(pattern=r"^(\d{4}-\d{2}-\d{2})?$")] = "",
    needed_to: Annotated[str, Query(pattern=r"^(\d{4}-\d{2}-\d{2})?$")] = "",
    payer_id: Annotated[str, Query(max_length=40)] = "",
    limit: Limit = 50,
    offset: Offset = 0,
) -> OrdersResponse:
    """Orders that fit the filters, newest first, and how many fit in all. `approval` is
    pending, approved or rejected; `purpose` delivery, pickup or exchange. Deleted drafts
    are listed only with `deleted`. `prescriber` is part of the ordering doctor's name or
    their NPI; `needed_from` and `needed_to` bound the date needed; `payer_id` keeps the
    orders that bill that payer."""
    found, total = await client.orders.page(
        client.tenant_id,
        OrderFilter(
            status=_status(status),
            order_type=order_type,
            contact_id=contact_id,
            branch_id=branch_id,
            number=number,
            assignee_id=assignee_id,
            unassigned=unassigned,
            approval=_approval(approval),
            purpose=purpose_of(purpose) if purpose else None,
            from_order_id=from_order_id,
            owner_id=owner_id,
            warehouse_id=warehouse_id,
            deleted=deleted,
            prescriber=prescriber.strip(),
            needed_from=needed_from,
            needed_to=needed_to,
            payer_id=payer_id.strip(),
        ),
        limit=limit,
        offset=offset,
    )
    return OrdersResponse(orders=[StoredOrderModel.of(o) for o in found], total=total)


@router.get("/check-settings", **SEE)
async def get_order_check_settings(client: Client) -> CheckSettingsResponse:
    """Every check there is, and which apply per order type and status."""
    return CheckSettingsResponse(
        checks=[
            CheckModel(
                key=c.key,
                label=c.label,
                available=c.available,
                insurance=c.insurance,
                takes_kinds=c.takes_kinds,
            )
            for c in REGISTRY
        ],
        settings=[
            CheckSettingsModel.of(s) for s in await client.orders.check_settings(client.tenant_id)
        ],
    )


@router.put("/check-settings/{status}", **CHANGE)
async def save_order_check_settings(
    status: str, body: CheckSettingsBody, client: Client
) -> CheckSettingsModel:
    """Choose the checks for an order type when its orders move to this status."""
    settings = await client.orders.save_check_settings(
        client.tenant_id,
        client.user_id,
        body.order_type,
        status_of(status),
        [(c.key, c.severity, c.kinds) for c in body.checks],
    )
    return CheckSettingsModel.of(settings)


@router.post("", **CHANGE)
async def add_order(body: OrderAddBody, client: Client) -> StoredOrderModel:
    order = await client.orders.add(
        client.tenant_id, client.user_id, body.draft(), [item.draft() for item in body.items]
    )
    return StoredOrderModel.of(order)


@router.get("/{order_id}", **SEE)
async def get_order(order_id: UUID, client: Client) -> StoredOrderModel:
    return StoredOrderModel.of(await client.orders.existing(client.tenant_id, order_id))


@router.put("/{order_id}", **CHANGE)
async def change_order(order_id: UUID, body: OrderBody, client: Client) -> StoredOrderModel:
    order = await client.orders.change(client.tenant_id, client.user_id, order_id, body.draft())
    return StoredOrderModel.of(order)


@router.post("/{order_id}/items", **CHANGE)
async def add_order_item(order_id: UUID, body: OrderItemBody, client: Client) -> StoredOrderModel:
    order = await client.orders.add_item(client.tenant_id, client.user_id, order_id, body.draft())
    return StoredOrderModel.of(order)


@router.put("/{order_id}/items/{item_id}", **CHANGE)
async def change_order_item(
    order_id: UUID, item_id: UUID, body: OrderItemBody, client: Client
) -> StoredOrderModel:
    order = await client.orders.change_item(
        client.tenant_id, client.user_id, order_id, item_id, body.draft()
    )
    return StoredOrderModel.of(order)


@router.delete("/{order_id}/items/{item_id}", **CHANGE)
async def remove_order_item(order_id: UUID, item_id: UUID, client: Client) -> StoredOrderModel:
    order = await client.orders.remove_item(client.tenant_id, client.user_id, order_id, item_id)
    return StoredOrderModel.of(order)


@router.post("/{order_id}/status", **CHANGE)
async def move_order_status(
    order_id: UUID, body: StatusMoveBody, client: Client
) -> StatusMovedResponse:
    """Move the order to another status. The move must be allowed, the checks chosen for
    the new status must have no error, and a completed order is reopened only when nothing
    downstream forbids it."""
    moved = await client.orders.move(
        client.tenant_id,
        order_id,
        status_of(body.to),
        by=client.user_id,
        reason=body.reason,
    )
    return StatusMovedResponse(
        order=StoredOrderModel.of(moved.order), checks=CheckOutcomeModel.of(moved.outcome)
    )


@router.get("/{order_id}/history", **SEE)
async def get_order_history(order_id: UUID, client: Client) -> StatusHistoryResponse:
    moves = await client.orders.history(client.tenant_id, order_id)
    return StatusHistoryResponse(moves=[StatusMoveModel.of(m) for m in moves])


@router.get("/{order_id}/checks", **SEE)
async def run_order_checks(
    order_id: UUID, client: Client, status: Status = ""
) -> CheckOutcomeModel:
    """Every check on the order now, at the severity chosen for the order's type and the
    named status (its completion when none is named). Nothing is saved."""
    outcome = await client.orders.run_checks(client.tenant_id, order_id, status=_status(status))
    return CheckOutcomeModel.of(outcome)


@router.get("/{order_id}/medical", **MEDICAL_SEE)
async def get_order_medical(order_id: UUID, client: Client) -> MedicalModel:
    return MedicalModel.of(await client.orders.medical(client.tenant_id, order_id))


@router.put("/{order_id}/medical", **MEDICAL_CHANGE)
async def put_order_medical(order_id: UUID, body: MedicalBody, client: Client) -> MedicalModel:
    order = await client.orders.put_medical(
        client.tenant_id,
        client.user_id,
        order_id,
        [
            LineDraft(item_id=line.item_id, diagnoses=tuple(line.diagnoses), notes=line.notes)
            for line in body.lines
        ],
        body.necessity,
    )
    return MedicalModel.of(order)
