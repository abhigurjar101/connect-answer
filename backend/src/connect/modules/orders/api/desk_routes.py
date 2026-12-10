"""The order desk over HTTP (t_0079), under `/tenants/{tenant_id}/orders`.

Looking needs `orders.see`; changing needs `orders.change`; deleting a draft needs
`orders.delete`; sending a confirmation to the contact needs `messaging.send` as well.
This router is included before the order routes, so its fixed paths (`/buckets`,
`/duplicates`, `/note-rules`, `/custom-fields`, `/desk-settings`, `/bulk/fields`) are not
read as an order id.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field

from connect.modules.orders.api.desk_dependencies import OrderDeskClient, get_order_desk
from connect.modules.orders.api.permissions import CHANGE, SEE
from connect.modules.orders.api.routes import StoredOrderModel
from connect.modules.orders.application.actions import BulkResult
from connect.modules.orders.application.desk import CountedBucket
from connect.modules.orders.application.desk_ports import OrderNote, ShareView
from connect.modules.orders.domain.desk import (
    FIELD_LABEL,
    KIND_LABEL,
    Bucket,
    BulkFields,
    Call,
    Confirmation,
    CustomField,
    DeskSettings,
    NoteRule,
    clean_filter,
)
from connect.modules.orders.domain.details import (
    ITEM_DETAILS,
    ORDER_DETAILS,
    DetailField,
    OrderDetails,
)
from connect.modules.orders.infrastructure.desk_pdf import confirmation_pdf
from connect.platform.auth.permissions import needs, require_permission
from connect.platform.security.catalog import MESSAGING_SEND, ORDERS_CHANGE, ORDERS_DELETE, Level

router = APIRouter(prefix="/tenants/{tenant_id}/orders", tags=["orders"])

Client = Annotated[OrderDeskClient, Depends(get_order_desk)]
DELETE = needs(ORDERS_DELETE, Level.WRITE)
_SEND = needs(MESSAGING_SEND, Level.WRITE)
SEND: dict[str, Any] = {
    "dependencies": [
        *_SEND["dependencies"],
        Depends(require_permission(ORDERS_CHANGE, Level.WRITE)),
    ],
    "openapi_extra": _SEND["openapi_extra"],
}


# ---- buckets ----------------------------------------------------------------------------------


class OrderBucketFilterModel(BaseModel):
    statuses: list[str] = Field(default_factory=list, max_length=4)
    order_types: list[str] = Field(default_factory=list, max_length=50)
    branch_id: UUID | None = None
    assignee_id: UUID | None = None
    unassigned: bool = False
    owner_id: UUID | None = None
    warehouse_id: UUID | None = None
    approval: str = Field(default="", max_length=20)
    purpose: str = Field(default="", max_length=20)


class OrderBucketModel(BaseModel):
    id: UUID
    name: str
    filters: OrderBucketFilterModel
    position: int
    count: int
    """How many orders are in the bucket now."""
    updated_at: datetime

    @classmethod
    def of(cls, bucket: Bucket, count: int) -> OrderBucketModel:
        where = bucket.filters
        return cls(
            id=bucket.id,
            name=bucket.name,
            filters=OrderBucketFilterModel(
                statuses=list(where.statuses),
                order_types=list(where.order_types),
                branch_id=where.branch_id,
                assignee_id=where.assignee_id,
                unassigned=where.unassigned,
                owner_id=where.owner_id,
                warehouse_id=where.warehouse_id,
                approval=where.approval or "",
                purpose=where.purpose or "",
            ),
            position=bucket.position,
            count=count,
            updated_at=bucket.updated_at,
        )


class OrderBucketsResponse(BaseModel):
    buckets: list[OrderBucketModel]


class OrderBucketBody(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    filters: OrderBucketFilterModel = Field(default_factory=OrderBucketFilterModel)
    position: int | None = Field(default=None, ge=0, le=999)


class OrderBucketOrdersResponse(BaseModel):
    bucket: OrderBucketModel
    orders: list[StoredOrderModel]
    total: int


def _filters(body: OrderBucketFilterModel):
    return clean_filter(
        statuses=body.statuses,
        order_types=body.order_types,
        branch_id=body.branch_id,
        assignee_id=body.assignee_id,
        unassigned=body.unassigned,
        owner_id=body.owner_id,
        warehouse_id=body.warehouse_id,
        approval=body.approval,
        purpose=body.purpose,
    )


def _buckets(found: list[CountedBucket]) -> OrderBucketsResponse:
    return OrderBucketsResponse(buckets=[OrderBucketModel.of(b.bucket, b.count) for b in found])


@router.get("/buckets", **SEE)
async def list_order_buckets(client: Client) -> OrderBucketsResponse:
    """The organization's buckets of orders, each with how many orders are in it now."""
    return _buckets(await client.desk.buckets(client.tenant_id))


@router.post("/buckets", **CHANGE)
async def add_order_bucket(body: OrderBucketBody, client: Client) -> OrderBucketsResponse:
    await client.desk.save_bucket(
        client.tenant_id,
        client.user_id,
        name=body.name,
        filters=_filters(body.filters),
        position=body.position,
    )
    return _buckets(await client.desk.buckets(client.tenant_id))


@router.put("/buckets/{bucket_id}", **CHANGE)
async def change_order_bucket(
    bucket_id: UUID, body: OrderBucketBody, client: Client
) -> OrderBucketsResponse:
    await client.desk.save_bucket(
        client.tenant_id,
        client.user_id,
        name=body.name,
        filters=_filters(body.filters),
        position=body.position,
        bucket_id=bucket_id,
    )
    return _buckets(await client.desk.buckets(client.tenant_id))


@router.delete("/buckets/{bucket_id}", **CHANGE)
async def remove_order_bucket(bucket_id: UUID, client: Client) -> OrderBucketsResponse:
    """Remove the bucket. No order changes: a bucket is a saved filter."""
    await client.desk.remove_bucket(client.tenant_id, bucket_id)
    return _buckets(await client.desk.buckets(client.tenant_id))


@router.get("/buckets/{bucket_id}/orders", **SEE)
async def list_order_bucket_orders(
    bucket_id: UUID,
    client: Client,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OrderBucketOrdersResponse:
    """The orders in the bucket, newest first."""
    bucket, rows, total = await client.desk.bucket_orders(
        client.tenant_id, bucket_id, limit=limit, offset=offset
    )
    return OrderBucketOrdersResponse(
        bucket=OrderBucketModel.of(bucket, total),
        orders=[StoredOrderModel.of(o) for o in rows],
        total=total,
    )


# ---- duplicates, owner, warehouse, bulk, delete ---------------------------------------------


class OrderDuplicatesResponse(BaseModel):
    orders: list[StoredOrderModel]
    """The contact's open or on-hold orders of the same type. Confirm before another."""


@router.get("/duplicates", **SEE)
async def list_order_duplicates(
    client: Client,
    contact_id: UUID,
    order_type: Annotated[str, Query(max_length=20)] = "",
    leave_out: UUID | None = None,
) -> OrderDuplicatesResponse:
    found = await client.desk.duplicates(
        client.tenant_id, contact_id, order_type, leave_out=leave_out
    )
    return OrderDuplicatesResponse(orders=[StoredOrderModel.of(o) for o in found])


class OrderOwnerBody(BaseModel):
    owner_id: UUID | None = None


class OrderWarehouseBody(BaseModel):
    warehouse_id: UUID | None = None


@router.put("/{order_id}/owner", **CHANGE)
async def set_order_owner(order_id: UUID, body: OrderOwnerBody, client: Client) -> StoredOrderModel:
    """Who answers for the order, or nobody."""
    return StoredOrderModel.of(
        await client.desk.set_owner(client.tenant_id, client.user_id, order_id, body.owner_id)
    )


@router.put("/{order_id}/warehouse", **CHANGE)
async def set_order_warehouse(
    order_id: UUID, body: OrderWarehouseBody, client: Client
) -> StoredOrderModel:
    """The stock location that fills the order; stock is held from it by default."""
    return StoredOrderModel.of(
        await client.desk.set_warehouse(
            client.tenant_id, client.user_id, order_id, body.warehouse_id
        )
    )


class OrderBulkFieldsBody(BaseModel):
    order_ids: list[UUID] = Field(min_length=1, max_length=100)
    set_fields: list[str] = Field(min_length=1, max_length=5)
    """Which of the fields below to set: assignee_id, owner_id, warehouse_id, branch_id,
    needed_date. A field named with no value is cleared."""
    assignee_id: UUID | None = None
    owner_id: UUID | None = None
    warehouse_id: UUID | None = None
    branch_id: UUID | None = None
    needed_date: str = Field(default="", max_length=10)


class OrderBulkFieldResultModel(BaseModel):
    order_id: UUID
    number: str
    done: bool
    message: str

    @classmethod
    def of(cls, result: BulkResult) -> OrderBulkFieldResultModel:
        return cls(
            order_id=result.order_id,
            number=result.number,
            done=result.done,
            message=result.message,
        )


class OrderBulkFieldsResponse(BaseModel):
    results: list[OrderBulkFieldResultModel]
    done: int
    refused: int


@router.post("/bulk/fields", **CHANGE)
async def bulk_change_order_fields(
    body: OrderBulkFieldsBody, client: Client
) -> OrderBulkFieldsResponse:
    """The same fields set on many orders; each order on its own. A refused order is named
    with the reason and left as it was."""
    results = await client.desk.bulk_fields(
        client.tenant_id,
        client.user_id,
        body.order_ids,
        BulkFields(
            assignee_id=body.assignee_id,
            owner_id=body.owner_id,
            warehouse_id=body.warehouse_id,
            branch_id=body.branch_id,
            needed_date=body.needed_date,
            set_fields=frozenset(body.set_fields),
        ),
    )
    return OrderBulkFieldsResponse(
        results=[OrderBulkFieldResultModel.of(r) for r in results],
        done=sum(1 for r in results if r.done),
        refused=sum(1 for r in results if not r.done),
    )


class OrderDeleteBody(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


@router.post("/{order_id}/delete", **DELETE)
async def delete_draft_order(
    order_id: UUID, body: OrderDeleteBody, client: Client
) -> StoredOrderModel:
    """Delete a draft order (open or on hold, made by a person, with no items, documents,
    paperwork, forms, stock or claims): it is cancelled with the reason and left out of
    the lists. Nothing is removed; any other order is cancelled instead."""
    return StoredOrderModel.of(
        await client.desk.delete(client.tenant_id, client.user_id, order_id, body.reason)
    )


# ---- prices -----------------------------------------------------------------------------------


class OrderPriceLinesBody(BaseModel):
    again: bool = False
    """Price every line again, not only those with no charge."""


@router.post("/{order_id}/lines/price", **CHANGE)
async def price_order_lines(
    order_id: UUID, body: OrderPriceLinesBody, client: Client
) -> StoredOrderModel:
    """Each line's charge from billing's fee schedule for the order's payer, branch and
    day. A line no schedule has keeps what it had."""
    return StoredOrderModel.of(
        await client.desk.price_lines(client.tenant_id, client.user_id, order_id, again=body.again)
    )


# ---- change history ---------------------------------------------------------------------------


class OrderFieldChangeModel(BaseModel):
    id: UUID
    at: datetime
    field: str
    label: str
    before: str
    after: str
    by_user: UUID | None
    by_module: str


class OrderFieldChangesResponse(BaseModel):
    changes: list[OrderFieldChangeModel]
    total: int


@router.get("/{order_id}/changes", **SEE)
async def list_order_field_changes(
    order_id: UUID,
    client: Client,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OrderFieldChangesResponse:
    """Every field a save changed, newest first, with the value before and after. The
    medical part is named, never its words."""
    found, total = await client.desk.changes(client.tenant_id, order_id, limit=limit, offset=offset)
    return OrderFieldChangesResponse(
        changes=[
            OrderFieldChangeModel(
                id=c.id,
                at=c.at,
                field=c.field,
                label=FIELD_LABEL.get(c.field, c.field),
                before=c.before,
                after=c.after,
                by_user=c.by_user,
                by_module=c.by_module,
            )
            for c in found
        ],
        total=total,
    )


# ---- calls ------------------------------------------------------------------------------------


class OrderCallModel(BaseModel):
    id: UUID
    order_id: UUID
    user_id: UUID
    started_at: datetime
    ended_at: datetime | None
    seconds: int | None
    direction: str
    note: str

    @classmethod
    def of(cls, call: Call) -> OrderCallModel:
        return cls(
            id=call.id,
            order_id=call.order_id,
            user_id=call.user_id,
            started_at=call.started_at,
            ended_at=call.ended_at,
            seconds=call.seconds,
            direction=call.direction,
            note=call.note,
        )


class OrderCallsResponse(BaseModel):
    calls: list[OrderCallModel]
    total_seconds: int
    running: OrderCallModel | None
    """Your own call still being timed, on this order or another."""


class OrderCallStartBody(BaseModel):
    direction: str = Field(default="out", pattern=r"^(in|out)$")
    note: str = Field(default="", max_length=500)


class OrderCallStopBody(BaseModel):
    note: str = Field(default="", max_length=500)


async def _calls(client: OrderDeskClient, order_id: UUID) -> OrderCallsResponse:
    log = await client.desk.calls(client.tenant_id, client.user_id, order_id)
    return OrderCallsResponse(
        calls=[OrderCallModel.of(c) for c in log.calls],
        total_seconds=log.total_seconds,
        running=OrderCallModel.of(log.running) if log.running else None,
    )


@router.get("/{order_id}/calls", **SEE)
async def list_order_calls(order_id: UUID, client: Client) -> OrderCallsResponse:
    """The calls timed on the order, newest first, and the time spent in all."""
    return await _calls(client, order_id)


@router.post("/{order_id}/calls/start", **CHANGE)
async def start_order_call(
    order_id: UUID, body: OrderCallStartBody, client: Client
) -> OrderCallsResponse:
    """Start timing a call. A call of yours still running on another order is stopped."""
    await client.desk.start_call(
        client.tenant_id, client.user_id, order_id, direction=body.direction, note=body.note
    )
    return await _calls(client, order_id)


@router.post("/{order_id}/calls/stop", **CHANGE)
async def stop_order_call(
    order_id: UUID, body: OrderCallStopBody, client: Client
) -> OrderCallsResponse:
    await client.desk.stop_call(client.tenant_id, client.user_id, order_id, body.note)
    return await _calls(client, order_id)


# ---- confirmations ----------------------------------------------------------------------------


class OrderConfirmationKindModel(BaseModel):
    kind: str
    label: str


class OrderConfirmationModel(BaseModel):
    id: UUID
    kind: str
    channel: str
    status: str
    """sent, delivered, scheduled (waiting for the quiet hours), blocked, failed or
    not_connected."""
    problem: str
    message_id: UUID | None
    sent_by: UUID | None
    sent_at: datetime

    @classmethod
    def of(cls, found: Confirmation) -> OrderConfirmationModel:
        return cls(
            id=found.id,
            kind=found.kind,
            channel=found.channel,
            status=found.status,
            problem=found.problem,
            message_id=found.message_id,
            sent_by=found.sent_by,
            sent_at=found.sent_at,
        )


class OrderConfirmationsResponse(BaseModel):
    kinds: list[OrderConfirmationKindModel]
    confirmations: list[OrderConfirmationModel]


class OrderConfirmationBody(BaseModel):
    kind: str = Field(min_length=1, max_length=40)
    channel: str = Field(default="", pattern=r"^(|text|email)$")
    """Empty: by text where the contact agreed to texts, else by email."""


async def _confirmations(client: OrderDeskClient, order_id: UUID) -> OrderConfirmationsResponse:
    return OrderConfirmationsResponse(
        kinds=[
            OrderConfirmationKindModel(kind=k, label=label)
            for k, label in client.desk.confirmation_kinds()
        ],
        confirmations=[
            OrderConfirmationModel.of(c)
            for c in await client.desk.confirmations(client.tenant_id, order_id)
        ],
    )


@router.get("/{order_id}/confirmations", **SEE)
async def list_order_confirmations(order_id: UUID, client: Client) -> OrderConfirmationsResponse:
    """The kinds of confirmation, and each one sent for the order, newest first."""
    return await _confirmations(client, order_id)


@router.post("/{order_id}/confirmations", **SEND)
async def send_order_confirmation(
    order_id: UUID, body: OrderConfirmationBody, client: Client
) -> OrderConfirmationsResponse:
    """Send the contact a confirmation from its template. It is logged on the order
    whatever happened; a refusal (no consent, quiet hours, not connected) is shown."""
    await client.desk.send_confirmation(
        client.tenant_id, client.user_id, order_id, body.kind, body.channel
    )
    return await _confirmations(client, order_id)


@router.get(
    "/{order_id}/confirmations/{confirmation_id}/download",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}},
    **SEE,
)
async def download_order_confirmation(
    order_id: UUID, confirmation_id: UUID, client: Client
) -> Response:
    """The confirmation as a PDF: what was sent, how, when, and its words."""
    found, words = await client.desk.confirmation_words(client.tenant_id, order_id, confirmation_id)
    labels = dict(client.desk.confirmation_kinds())
    pdf = confirmation_pdf(
        labels.get(found.kind, found.kind),
        [
            ("Sent", found.sent_at.strftime("%Y-%m-%d %H:%M UTC")),
            ("By", "text" if found.channel == "text" else "email"),
            ("Status", found.status.replace("_", " ")),
            *([("Why it did not go", found.problem)] if found.problem else []),
        ],
        words,
    )
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="order-confirmation.pdf"',
            "Cache-Control": "no-store",
        },
    )


# ---- notes ------------------------------------------------------------------------------------


class OrderNoteModel(BaseModel):
    id: UUID
    kind: str
    reason: str
    severity: str
    text: str
    state: str
    created_by: UUID
    created_at: datetime
    closed_at: datetime | None
    closed_by: UUID | None
    source: str
    """person, or orders for a note orders wrote itself."""

    @classmethod
    def of(cls, note: OrderNote) -> OrderNoteModel:
        return cls(
            id=note.id,
            kind=note.kind,
            reason=note.reason,
            severity=note.severity,
            text=note.text,
            state=note.state,
            created_by=note.created_by,
            created_at=note.created_at,
            closed_at=note.closed_at,
            closed_by=note.closed_by,
            source=note.source,
        )


class OrderNoteRuleModel(BaseModel):
    order_type: str
    note_type: str
    reasons: list[str]
    reason_required: bool

    @classmethod
    def of(cls, rule: NoteRule) -> OrderNoteRuleModel:
        return cls(
            order_type=rule.order_type,
            note_type=rule.note_type,
            reasons=list(rule.reasons),
            reason_required=rule.reason_required,
        )


class OrderNotesResponse(BaseModel):
    open: list[OrderNoteModel]
    closed: list[OrderNoteModel]
    rules: list[OrderNoteRuleModel]
    """The note types (and their reasons) this order's type allows. Empty: any."""


class OrderNoteBody(BaseModel):
    kind: str = Field(default="", max_length=20)
    reason: str = Field(default="", max_length=20)
    severity: str = Field(default="", max_length=20)
    text: str = Field(min_length=1, max_length=4000)


async def _notes(client: OrderDeskClient, order_id: UUID) -> OrderNotesResponse:
    found = await client.desk.notes(client.tenant_id, order_id)
    return OrderNotesResponse(
        open=[OrderNoteModel.of(n) for n in found.open],
        closed=[OrderNoteModel.of(n) for n in found.closed],
        rules=[OrderNoteRuleModel.of(r) for r in found.rules],
    )


@router.get("/{order_id}/notes", **SEE)
async def list_order_notes(order_id: UUID, client: Client) -> OrderNotesResponse:
    """The order's notes, open and closed, newest first, and the rules for its type."""
    return await _notes(client, order_id)


@router.post("/{order_id}/notes", **CHANGE)
async def add_order_note(order_id: UUID, body: OrderNoteBody, client: Client) -> OrderNotesResponse:
    """A note, of a type and with a reason the order's type allows."""
    await client.desk.add_note(
        client.tenant_id,
        client.user_id,
        order_id,
        kind=body.kind,
        reason=body.reason,
        text=body.text,
        severity=body.severity,
    )
    return await _notes(client, order_id)


@router.post("/{order_id}/notes/{note_id}/close", **CHANGE)
async def close_order_note(order_id: UUID, note_id: UUID, client: Client) -> OrderNotesResponse:
    await client.desk.close_note(client.tenant_id, client.user_id, order_id, note_id)
    return await _notes(client, order_id)


class OrderNoteRulesResponse(BaseModel):
    rules: list[OrderNoteRuleModel]


class OrderNoteRuleBody(BaseModel):
    note_type: str = Field(min_length=1, max_length=20)
    reasons: list[str] = Field(default_factory=list, max_length=50)
    reason_required: bool = False


class OrderNoteRulesBody(BaseModel):
    order_type: str = Field(default="", max_length=20)
    """Empty: every order type without rules of its own."""
    rules: list[OrderNoteRuleBody] = Field(default_factory=list, max_length=50)


@router.get("/note-rules", **SEE)
async def get_order_note_rules(client: Client) -> OrderNoteRulesResponse:
    return OrderNoteRulesResponse(
        rules=[OrderNoteRuleModel.of(r) for r in await client.desk.note_rules(client.tenant_id)]
    )


@router.put("/note-rules", **CHANGE)
async def save_order_note_rules(body: OrderNoteRulesBody, client: Client) -> OrderNoteRulesResponse:
    """The note types an order of the type allows, each with its reasons. An empty list
    leaves the type with the rules for every type."""
    found = await client.desk.save_note_rules(
        client.tenant_id,
        client.user_id,
        body.order_type,
        [(r.note_type, r.reasons, r.reason_required) for r in body.rules],
    )
    return OrderNoteRulesResponse(rules=[OrderNoteRuleModel.of(r) for r in found])


# ---- custom fields ----------------------------------------------------------------------------


class OrderCustomFieldModel(BaseModel):
    key: str
    label: str
    kind: str
    kind_label: str
    choices: list[str]
    order_type: str
    required: bool
    position: int
    active: bool

    @classmethod
    def of(cls, found: CustomField) -> OrderCustomFieldModel:
        return cls(
            key=found.key,
            label=found.label,
            kind=found.kind,
            kind_label=KIND_LABEL[found.kind],
            choices=list(found.choices),
            order_type=found.order_type,
            required=found.required,
            position=found.position,
            active=found.active,
        )


class OrderCustomFieldsResponse(BaseModel):
    fields: list[OrderCustomFieldModel]


class OrderCustomFieldBody(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    kind: str = Field(default="text", max_length=20)
    choices: list[str] = Field(default_factory=list, max_length=30)
    order_type: str = Field(default="", max_length=20)
    required: bool = False
    position: int = Field(default=0, ge=0, le=999)
    active: bool = True


class OrderCustomValuesResponse(BaseModel):
    fields: list[OrderCustomFieldModel]
    values: dict[str, str]
    missing: list[str]
    """The names of required fields with no value."""


class OrderCustomValuesBody(BaseModel):
    values: dict[str, str] = Field(default_factory=dict, max_length=40)


@router.get("/custom-fields", **SEE)
async def list_order_custom_fields(client: Client) -> OrderCustomFieldsResponse:
    return OrderCustomFieldsResponse(
        fields=[
            OrderCustomFieldModel.of(f) for f in await client.desk.custom_fields(client.tenant_id)
        ]
    )


@router.put("/custom-fields/{key}", **CHANGE)
async def save_order_custom_field(
    key: str, body: OrderCustomFieldBody, client: Client
) -> OrderCustomFieldsResponse:
    """Add a field with this key, or change it (its kind stays). Switch it off with
    `active` false; its values are kept."""
    await client.desk.save_custom_field(
        client.tenant_id,
        client.user_id,
        key=key,
        label=body.label,
        kind=body.kind,
        choices=body.choices,
        order_type=body.order_type,
        required=body.required,
        position=body.position,
        active=body.active,
    )
    return await list_order_custom_fields(client)


@router.get("/{order_id}/custom-fields", **SEE)
async def get_order_custom_values(order_id: UUID, client: Client) -> OrderCustomValuesResponse:
    found = await client.desk.custom_values(client.tenant_id, order_id)
    return OrderCustomValuesResponse(
        fields=[OrderCustomFieldModel.of(f) for f in found.fields],
        values=found.values,
        missing=list(found.missing),
    )


@router.put("/{order_id}/custom-fields", **CHANGE)
async def save_order_custom_values(
    order_id: UUID, body: OrderCustomValuesBody, client: Client
) -> OrderCustomValuesResponse:
    found = await client.desk.save_custom_values(
        client.tenant_id, client.user_id, order_id, body.values
    )
    return OrderCustomValuesResponse(
        fields=[OrderCustomFieldModel.of(f) for f in found.fields],
        values=found.values,
        missing=list(found.missing),
    )


# ---- working details ---------------------------------------------------------------------------


class OrderDetailFieldModel(BaseModel):
    key: str
    label: str
    kind: str
    choices: list[str]


class OrderDetailsResponse(BaseModel):
    values: dict[str, str]
    """The order's working details by name; a field with no value is left out."""
    items: dict[str, dict[str, str]]
    """Each item's details, by the item's id."""
    fields: list[OrderDetailFieldModel]
    item_fields: list[OrderDetailFieldModel]
    updated_at: datetime | None
    updated_by: UUID | None


class OrderDetailsBody(BaseModel):
    values: dict[str, str] = Field(default_factory=dict, max_length=60)
    """Only the fields named change; an empty value removes one."""
    items: dict[str, dict[str, str]] = Field(default_factory=dict, max_length=60)


def _detail_fields(specs: dict[str, DetailField]) -> list[OrderDetailFieldModel]:
    return [
        OrderDetailFieldModel(key=k, label=s.label, kind=s.kind, choices=list(s.choices))
        for k, s in specs.items()
    ]


def _details(found: OrderDetails) -> OrderDetailsResponse:
    return OrderDetailsResponse(
        values=dict(found.values),
        items={k: dict(v) for k, v in found.items.items()},
        fields=_detail_fields(ORDER_DETAILS),
        item_fields=_detail_fields(ITEM_DETAILS),
        updated_at=found.updated_at,
        updated_by=found.updated_by,
    )


@router.get("/{order_id}/details", **SEE)
async def get_order_details(order_id: UUID, client: Client) -> OrderDetailsResponse:
    """The order's working details (Billing/Setup date, technician, STAT, instructions,
    delivery and clinical details, the DIF guide sheet) and each item's details."""
    return _details(await client.desk.details(client.tenant_id, order_id))


@router.put("/{order_id}/details", **CHANGE)
async def save_order_details(
    order_id: UUID, body: OrderDetailsBody, client: Client
) -> OrderDetailsResponse:
    """Change some of the order's working details or its items' details. A completed or
    cancelled order is changed only after reopening."""
    found = await client.desk.save_details(
        client.tenant_id, client.user_id, order_id, body.values, body.items
    )
    return _details(found)


# ---- delivery address -------------------------------------------------------------------------


class OrderAddressOptionModel(BaseModel):
    key: str
    label: str
    text: str


class OrderDeliveryAddressResponse(BaseModel):
    options: list[OrderAddressOptionModel]
    """The contact's addresses in use, the main one first."""
    chosen_label: str
    chosen_address: str
    """Empty when none was chosen: the contact's main address is used."""
    chosen_by: UUID | None
    chosen_at: datetime | None


class OrderDeliveryAddressBody(BaseModel):
    key: str = Field(min_length=1, max_length=20)


async def _address(client: OrderDeskClient, order_id: UUID) -> OrderDeliveryAddressResponse:
    found = await client.desk.delivery_address(client.tenant_id, order_id)
    chosen = found.chosen
    return OrderDeliveryAddressResponse(
        options=[
            OrderAddressOptionModel(key=o.key, label=o.label, text=o.text) for o in found.options
        ],
        chosen_label=chosen.label if chosen else "",
        chosen_address=chosen.address if chosen else "",
        chosen_by=chosen.chosen_by if chosen else None,
        chosen_at=chosen.chosen_at if chosen else None,
    )


@router.get("/{order_id}/delivery-address", **SEE)
async def get_order_delivery_address(
    order_id: UUID, client: Client
) -> OrderDeliveryAddressResponse:
    return await _address(client, order_id)


@router.put("/{order_id}/delivery-address", **CHANGE)
async def choose_order_delivery_address(
    order_id: UUID, body: OrderDeliveryAddressBody, client: Client
) -> OrderDeliveryAddressResponse:
    """Where the order goes, picked from the contact's addresses. Completion freezes it."""
    await client.desk.choose_delivery_address(client.tenant_id, client.user_id, order_id, body.key)
    return await _address(client, order_id)


# ---- patient responsibility -------------------------------------------------------------------


class OrderShareLineModel(BaseModel):
    code: str
    allowed_cents: int | None
    patient_cents: int | None


class OrderShareEstimateModel(BaseModel):
    id: UUID
    made_at: datetime
    allowed_cents: int
    patient_cents: int
    payer_cents: int
    payer_id: str
    lines: list[OrderShareLineModel]
    steps: list[str]

    @classmethod
    def of(cls, found: ShareView) -> OrderShareEstimateModel:
        return cls(
            id=found.id,
            made_at=found.made_at,
            allowed_cents=found.allowed_cents,
            patient_cents=found.patient_cents,
            payer_cents=found.payer_cents,
            payer_id=found.payer_id,
            lines=[
                OrderShareLineModel(
                    code=line.code,
                    allowed_cents=line.allowed_cents,
                    patient_cents=line.patient_cents,
                )
                for line in found.lines
            ],
            steps=list(found.steps),
        )


class OrderShareEstimateResponse(BaseModel):
    estimate: OrderShareEstimateModel | None


@router.get("/{order_id}/estimate", **SEE)
async def get_order_share_estimate(order_id: UUID, client: Client) -> OrderShareEstimateResponse:
    """The latest patient responsibility estimate made for the order, if any."""
    found = await client.desk.estimate(client.tenant_id, order_id)
    return OrderShareEstimateResponse(estimate=OrderShareEstimateModel.of(found) if found else None)


@router.post("/{order_id}/estimate", **CHANGE)
async def make_order_share_estimate(order_id: UUID, client: Client) -> OrderShareEstimateResponse:
    """Estimate the patient's share now from the order's priced lines and the coverage the
    payer last gave (billing's share rules). It is an estimate, kept as it was made."""
    found = await client.desk.make_estimate(client.tenant_id, client.user_id, order_id)
    return OrderShareEstimateResponse(estimate=OrderShareEstimateModel.of(found))


# ---- AI summary -------------------------------------------------------------------------------


class OrderSummaryResponse(BaseModel):
    summary: str
    """Written by the AI from the order's facts, for a person to read. Not kept."""


@router.post("/{order_id}/summary", **SEE)
async def summarize_order(order_id: UUID, client: Client) -> OrderSummaryResponse:
    return OrderSummaryResponse(summary=await client.desk.summary(client.tenant_id, order_id))


# ---- settings ---------------------------------------------------------------------------------


class OrderDeskSettingsModel(BaseModel):
    start_claim_on_completion: bool
    price_new_lines: bool
    system_notes: bool
    updated_at: datetime | None = None

    @classmethod
    def of(cls, found: DeskSettings) -> OrderDeskSettingsModel:
        return cls(
            start_claim_on_completion=found.start_claim_on_completion,
            price_new_lines=found.price_new_lines,
            system_notes=found.system_notes,
            updated_at=found.updated_at,
        )


class OrderDeskSettingsBody(BaseModel):
    start_claim_on_completion: bool = True
    price_new_lines: bool = True
    system_notes: bool = True


@router.get("/desk-settings", **SEE)
async def get_order_desk_settings(client: Client) -> OrderDeskSettingsModel:
    return OrderDeskSettingsModel.of(await client.desk.settings(client.tenant_id))


@router.put("/desk-settings", **CHANGE)
async def save_order_desk_settings(
    body: OrderDeskSettingsBody, client: Client
) -> OrderDeskSettingsModel:
    """Whether completing an order starts its claim (draft claims; a person submits),
    whether a new line takes the fee schedule's price, and whether orders writes system
    notes."""
    return OrderDeskSettingsModel.of(
        await client.desk.save_settings(
            client.tenant_id,
            client.user_id,
            start_claim_on_completion=body.start_claim_on_completion,
            price_new_lines=body.price_new_lines,
            system_notes=body.system_notes,
        )
    )
