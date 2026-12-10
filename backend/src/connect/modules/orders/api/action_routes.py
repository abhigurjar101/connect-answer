"""An order's forms, its insurance, and the actions on whole orders over HTTP.

Forms: the wording per order type (`orders.see` to look, `orders.change` to change),
printing a form from an order, signing it on screen and voiding it (`orders.change`). The
printed PDF is a document of the order: it is downloaded through the documents routes,
which need `documents.see`.

Insurance: the policies the order bills and what it was completed with (`orders.see`),
choosing them or taking the contact's again (`orders.change`).

Actions: copy, split, pickup or exchange, assign, and the same status move or assignment
for many orders at once (`orders.change`); approving or rejecting an order that needs an
approval (`orders.approve`), and which order types need one (`orders.see`,
`orders.change`).

This router is included before the order routes, so its fixed paths (`/bulk/...`,
`/form-templates`, `/type-settings`) are not read as an order id.
"""

from __future__ import annotations

import base64
import binascii
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.orders.api.dependencies import OrdersClient, get_orders
from connect.modules.orders.api.permissions import APPROVE, CHANGE, SEE
from connect.modules.orders.api.routes import StoredOrderModel
from connect.modules.orders.application.actions import BulkResult
from connect.modules.orders.application.forms import FormNeed
from connect.modules.orders.application.insurance import OrderInsurance
from connect.modules.orders.domain.actions import decision_of, pickup_kind
from connect.modules.orders.domain.forms import (
    DEFAULT_WORDING,
    DOCUMENT_KIND,
    FORM_KINDS,
    FORM_LABEL,
    UNSIGNED,
    FormTemplate,
    OrderForm,
    kind_of,
)
from connect.modules.orders.domain.insurance import RANK_LABEL, Completion, OrderPolicy
from connect.modules.orders.domain.orders import status_of
from connect.platform.common.errors import ValidationError
from connect.platform.common.time import utcnow

router = APIRouter(prefix="/tenants/{tenant_id}/orders", tags=["orders"])

Client = Annotated[OrdersClient, Depends(get_orders)]


# ---- forms ------------------------------------------------------------------------------------


class OrderFormKindModel(BaseModel):
    kind: str
    label: str
    wording: str
    """The built-in wording. {organization} and {organization_phone} are filled in."""
    document_kind: str
    signature: bool
    """False for a kind that is never signed (the barcode label)."""


class OrderFormTemplateModel(BaseModel):
    order_type: str
    """Empty for every order type without wording of its own."""
    kind: str
    title: str
    wording: str
    required: bool
    signature: bool
    document_kind: str
    updated_at: datetime | None
    updated_by: UUID | None

    @classmethod
    def of(cls, template: FormTemplate) -> OrderFormTemplateModel:
        return cls(
            order_type=template.order_type,
            kind=template.kind,
            title=template.title,
            wording=template.wording,
            required=template.required,
            signature=template.signature,
            document_kind=template.document_kind,
            updated_at=template.updated_at,
            updated_by=template.updated_by,
        )


class OrderFormTemplatesResponse(BaseModel):
    kinds: list[OrderFormKindModel]
    templates: list[OrderFormTemplateModel]


class OrderFormTemplateBody(BaseModel):
    order_type: str = Field(default="", max_length=20)
    title: str = Field(default="", max_length=120)
    wording: str = Field(default="", max_length=6000)
    required: bool = False
    signature: bool = True
    document_kind: str = Field(default="", max_length=20)


class OrderFormModel(BaseModel):
    id: UUID
    order_id: UUID
    kind: str
    title: str
    status: str
    """printed, signed or void."""
    document_id: UUID
    """The form as printed."""
    signed_document_id: UUID | None
    current_document_id: UUID
    """What to open: the signed copy once signed."""
    printed_sha256: str
    printed_at: datetime
    printed_by: UUID | None
    signed_at: datetime | None
    signer_name: str
    signer_relation: str
    witnessed_by: UUID | None
    drawn: bool
    voided_at: datetime | None
    voided_by: UUID | None
    void_reason: str

    @classmethod
    def of(cls, form: OrderForm) -> OrderFormModel:
        return cls(
            id=form.id,
            order_id=form.order_id,
            kind=form.kind,
            title=form.title,
            status=form.status,
            document_id=form.document_id,
            signed_document_id=form.signed_document_id,
            current_document_id=form.current_document_id,
            printed_sha256=form.printed_sha256,
            printed_at=form.printed_at,
            printed_by=form.printed_by,
            signed_at=form.signed_at,
            signer_name=form.signer_name,
            signer_relation=form.signer_relation,
            witnessed_by=form.witnessed_by,
            drawn=form.drawn,
            voided_at=form.voided_at,
            voided_by=form.voided_by,
            void_reason=form.void_reason,
        )


class OrderFormNeedModel(BaseModel):
    kind: str
    title: str
    required: bool
    signature: bool
    done: bool
    """Printed, and signed when it takes a signature."""
    custom: bool
    """The client wrote its own wording for it."""
    forms: list[OrderFormModel]

    @classmethod
    def of(cls, need: FormNeed) -> OrderFormNeedModel:
        return cls(
            kind=need.template.kind,
            title=need.template.title,
            required=need.template.required,
            signature=need.template.signature,
            done=need.done,
            custom=need.template.updated_at is not None,
            forms=[OrderFormModel.of(form) for form in need.forms],
        )


class OrderFormsResponse(BaseModel):
    needs: list[OrderFormNeedModel]


class OrderPrintFormBody(BaseModel):
    kind: str = Field(max_length=40)


class OrderSignFormBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    relation: str = Field(default="Self", max_length=60)
    drawing: str = Field(default="", max_length=420_000)
    """The drawn signature as a PNG, base64, or empty when only the name is typed."""


class OrderVoidFormBody(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


@router.get("/form-templates", **SEE)
async def get_order_form_templates(client: Client) -> OrderFormTemplatesResponse:
    """Every kind of order form with its built-in wording, and the client's own wording per
    order type."""
    extras = client.need_extras()
    return OrderFormTemplatesResponse(
        kinds=[
            OrderFormKindModel(
                kind=kind,
                label=FORM_LABEL[kind],
                wording=DEFAULT_WORDING[kind],
                document_kind=DOCUMENT_KIND[kind],
                signature=kind not in UNSIGNED,
            )
            for kind in FORM_KINDS
        ],
        templates=[
            OrderFormTemplateModel.of(t) for t in await extras.forms.templates(client.tenant_id)
        ],
    )


@router.put("/form-templates/{kind}", **CHANGE)
async def save_order_form_template(
    kind: str, body: OrderFormTemplateBody, client: Client
) -> OrderFormTemplateModel:
    """The client's wording for one kind of form, for an order type or (empty) every type."""
    template = await client.need_extras().forms.save_template(
        client.tenant_id,
        client.user_id,
        body.order_type,
        kind_of(kind),
        title=body.title,
        wording=body.wording,
        required=body.required,
        signature=body.signature,
        document_kind=body.document_kind,
    )
    return OrderFormTemplateModel.of(template)


@router.delete("/form-templates/{kind}", **CHANGE)
async def remove_order_form_template(
    kind: str, client: Client, order_type: Annotated[str, Query(max_length=20)] = ""
) -> OrderFormTemplatesResponse:
    """The order type uses the wording for every type again, else the built-in."""
    await client.need_extras().forms.remove_template(client.tenant_id, order_type, kind_of(kind))
    return await get_order_form_templates(client)


@router.get("/{order_id}/forms", **SEE)
async def list_order_forms(order_id: UUID, client: Client) -> OrderFormsResponse:
    """Each kind of form that fits the order, whether it is required and done, and the
    forms printed of it, oldest first."""
    needs = await client.need_extras().forms.needs(client.tenant_id, order_id)
    return OrderFormsResponse(needs=[OrderFormNeedModel.of(need) for need in needs])


@router.post("/{order_id}/forms", **CHANGE)
async def print_order_form(
    order_id: UUID, body: OrderPrintFormBody, client: Client
) -> OrderFormModel:
    """Print a form from the order as it is now, and file it on the order."""
    form = await client.need_extras().forms.print_form(
        client.tenant_id, client.user_id, order_id, kind_of(body.kind)
    )
    return OrderFormModel.of(form)


@router.post("/{order_id}/forms/{form_id}/sign", **CHANGE)
async def sign_order_form(
    order_id: UUID, form_id: UUID, body: OrderSignFormBody, client: Client
) -> OrderFormModel:
    """The contact, or someone for them, signs a printed form on this screen."""
    try:
        drawing = base64.b64decode(body.drawing, validate=True) if body.drawing else b""
    except binascii.Error, ValueError:
        raise ValidationError("the drawn signature is not base64") from None
    form = await client.need_extras().forms.sign(
        client.tenant_id,
        client.user_id,
        order_id,
        form_id,
        name=body.name,
        relation=body.relation,
        drawing=drawing,
        witness=client.user_email,
    )
    return OrderFormModel.of(form)


@router.post("/{order_id}/forms/{form_id}/void", **CHANGE)
async def void_order_form(
    order_id: UUID, form_id: UUID, body: OrderVoidFormBody, client: Client
) -> OrderFormModel:
    form = await client.need_extras().forms.void(
        client.tenant_id, client.user_id, order_id, form_id, body.reason
    )
    return OrderFormModel.of(form)


# ---- insurance ----------------------------------------------------------------------------------


class OrderPolicyModel(BaseModel):
    rank: int
    """1 primary, 2 secondary, 3 tertiary."""
    rank_label: str
    policy_id: UUID
    payer_id: str
    payer_name: str
    plan_name: str
    defaulted: bool
    chosen_at: datetime
    chosen_by: UUID | None

    @classmethod
    def of(cls, policy: OrderPolicy) -> OrderPolicyModel:
        return cls(
            rank=policy.rank,
            rank_label=RANK_LABEL.get(policy.rank, str(policy.rank)),
            policy_id=policy.policy_id,
            payer_id=policy.payer_id,
            payer_name=policy.payer_name,
            plan_name=policy.plan_name,
            defaulted=policy.defaulted,
            chosen_at=policy.chosen_at,
            chosen_by=policy.chosen_by,
        )


class OrderPolicyOptionModel(BaseModel):
    policy_id: UUID
    level: str
    payer_id: str
    payer_name: str
    plan_name: str
    starts: str
    ends: str


class OrderFrozenLineModel(BaseModel):
    code: str
    quantity: int
    charge_cents: int | None
    price_type: str
    modifiers: list[str]


class OrderCompletionModel(BaseModel):
    id: UUID
    completed_at: datetime
    completed_by: UUID | None
    self_pay: bool
    policies: list[OrderPolicyModel]
    lines: list[OrderFrozenLineModel]
    total_cents: int
    delivery_address: str
    """Where the order went, as it was at completion ("" when none was known)."""

    @classmethod
    def of(cls, completion: Completion) -> OrderCompletionModel:
        return cls(
            id=completion.id,
            completed_at=completion.completed_at,
            completed_by=completion.completed_by,
            self_pay=completion.self_pay,
            delivery_address=completion.delivery_address,
            policies=[OrderPolicyModel.of(p) for p in completion.policies],
            lines=[
                OrderFrozenLineModel(
                    code=line.code,
                    quantity=line.quantity,
                    charge_cents=line.charge_cents,
                    price_type=line.price_type,
                    modifiers=list(line.modifiers),
                )
                for line in completion.lines
            ],
            total_cents=completion.total_cents,
        )


class OrderInsuranceResponse(BaseModel):
    self_pay: bool
    policies: list[OrderPolicyModel]
    options: list[OrderPolicyOptionModel]
    """The contact's policies in force on the order's date, to choose from."""
    completions: list[OrderCompletionModel]
    """What the order was completed with, newest first."""

    @classmethod
    def of(cls, found: OrderInsurance) -> OrderInsuranceResponse:
        return cls(
            self_pay=found.order.self_pay,
            policies=[OrderPolicyModel.of(p) for p in found.policies],
            options=[
                OrderPolicyOptionModel(
                    policy_id=o.policy_id,
                    level=o.level,
                    payer_id=o.payer_id,
                    payer_name=o.payer_name,
                    plan_name=o.plan_name,
                    starts=o.starts,
                    ends=o.ends,
                )
                for o in found.options
            ],
            completions=[OrderCompletionModel.of(c) for c in found.completions],
        )


class OrderInsuranceBody(BaseModel):
    policy_ids: list[UUID | None] = Field(default_factory=list[UUID | None], max_length=3)
    """Primary, secondary, tertiary. A null leaves the rank empty; nothing may follow it."""


@router.get("/{order_id}/insurance", **SEE)
async def get_order_insurance(order_id: UUID, client: Client) -> OrderInsuranceResponse:
    found = await client.need_extras().insurance.of_order(client.tenant_id, order_id)
    return OrderInsuranceResponse.of(found)


@router.put("/{order_id}/insurance", **CHANGE)
async def choose_order_insurance(
    order_id: UUID, body: OrderInsuranceBody, client: Client
) -> OrderInsuranceResponse:
    """Choose the contact's policies the order bills, primary first."""
    found = await client.need_extras().insurance.choose(
        client.tenant_id, client.user_id, order_id, body.policy_ids
    )
    return OrderInsuranceResponse.of(found)


@router.post("/{order_id}/insurance/reset", **CHANGE)
async def reset_order_insurance(order_id: UUID, client: Client) -> OrderInsuranceResponse:
    """The order bills the contact's policies in force again, in benefit order."""
    found = await client.need_extras().insurance.reset(client.tenant_id, client.user_id, order_id)
    return OrderInsuranceResponse.of(found)


# ---- actions ----------------------------------------------------------------------------------


class CopyOrderBody(BaseModel):
    status: str = Field(default="open", max_length=20)
    """open or on_hold."""
    with_items: bool = True
    reason: str = Field(default="", max_length=500)


class SplitOrderBody(BaseModel):
    item_ids: list[UUID] = Field(min_length=1, max_length=60)


class SplitOrderResponse(BaseModel):
    order: StoredOrderModel
    child: StoredOrderModel


class PickupOrderBody(BaseModel):
    kind: str = Field(max_length=20)
    """pickup or exchange."""
    item_ids: list[UUID] = Field(default_factory=list[UUID], max_length=60)
    """Empty: every item."""
    reason: str = Field(default="", max_length=500)


class AssignOrderBody(BaseModel):
    assignee_id: UUID | None = None
    """None: nobody works it."""


class OrderApprovalBody(BaseModel):
    decision: str = Field(max_length=20)
    """approve or reject."""
    note: str = Field(default="", max_length=500)


class OrderBulkStatusBody(BaseModel):
    order_ids: list[UUID] = Field(min_length=1, max_length=100)
    to: str = Field(max_length=20)
    reason: str = Field(default="", max_length=500)


class OrderBulkAssignBody(BaseModel):
    order_ids: list[UUID] = Field(min_length=1, max_length=100)
    assignee_id: UUID | None = None


class OrderBulkResultModel(BaseModel):
    order_id: UUID
    number: str
    done: bool
    message: str

    @classmethod
    def of(cls, result: BulkResult) -> OrderBulkResultModel:
        return cls(
            order_id=result.order_id, number=result.number, done=result.done, message=result.message
        )


class OrderBulkResponse(BaseModel):
    results: list[OrderBulkResultModel]
    done: int
    refused: int

    @classmethod
    def of(cls, results: list[BulkResult]) -> OrderBulkResponse:
        done = sum(1 for r in results if r.done)
        return cls(
            results=[OrderBulkResultModel.of(r) for r in results],
            done=done,
            refused=len(results) - done,
        )


class OrderTypeSettingModel(BaseModel):
    order_type: str
    approval_required: bool


class OrderTypeSettingsResponse(BaseModel):
    approval_types: list[str]
    """The order types whose orders need an approval before they are completed."""


@router.post("/bulk/status", **CHANGE)
async def bulk_move_order_status(body: OrderBulkStatusBody, client: Client) -> OrderBulkResponse:
    """Move each chosen order to the same status, with the same reason. Each runs the
    checks of one move; an order refused is left as it was and named with the reason."""
    results = await client.need_extras().actions.bulk_move(
        client.tenant_id, client.user_id, body.order_ids, status_of(body.to), body.reason
    )
    return OrderBulkResponse.of(results)


@router.post("/bulk/assign", **CHANGE)
async def bulk_assign_orders(body: OrderBulkAssignBody, client: Client) -> OrderBulkResponse:
    """Give each chosen order to one person of the organization, or to nobody."""
    results = await client.need_extras().actions.bulk_assign(
        client.tenant_id, client.user_id, body.order_ids, body.assignee_id
    )
    return OrderBulkResponse.of(results)


@router.get("/type-settings", **SEE)
async def get_order_type_settings(client: Client) -> OrderTypeSettingsResponse:
    found = await client.need_extras().approvals.approval_types(client.tenant_id)
    return OrderTypeSettingsResponse(approval_types=sorted(found))


@router.put("/type-settings", **CHANGE)
async def save_order_type_setting(
    body: OrderTypeSettingModel, client: Client
) -> OrderTypeSettingsResponse:
    """Whether orders of a type need an approval before they are completed. Orders already
    made keep theirs; new ones of the type start pending."""
    code = body.order_type.strip()
    if not code:
        raise ValidationError("choose the order type")
    if not await client.orders.order_type_known(client.tenant_id, code):
        raise ValidationError("choose the order type from the list")
    extras = client.need_extras()
    await extras.approvals.save_approval(
        client.tenant_id, code, body.approval_required, by=client.user_id, at=utcnow()
    )
    return await get_order_type_settings(client)


@router.post("/{order_id}/copy", **CHANGE)
async def copy_order(order_id: UUID, body: CopyOrderBody, client: Client) -> StoredOrderModel:
    """A new order like this one, with the next number."""
    order = await client.need_extras().actions.copy(
        client.tenant_id,
        client.user_id,
        order_id,
        status=status_of(body.status),
        with_items=body.with_items,
        reason=body.reason,
    )
    return StoredOrderModel.of(order)


@router.post("/{order_id}/split", **CHANGE)
async def split_order(order_id: UUID, body: SplitOrderBody, client: Client) -> SplitOrderResponse:
    """The chosen items leave the order for a child order numbered from the first order of
    the family."""
    kept, child = await client.need_extras().actions.split(
        client.tenant_id, client.user_id, order_id, body.item_ids
    )
    return SplitOrderResponse(order=StoredOrderModel.of(kept), child=StoredOrderModel.of(child))


@router.post("/{order_id}/pickup", **CHANGE)
async def pickup_order(order_id: UUID, body: PickupOrderBody, client: Client) -> StoredOrderModel:
    """A pickup or exchange order for items of this completed order."""
    order = await client.need_extras().actions.pickup(
        client.tenant_id,
        client.user_id,
        order_id,
        pickup_kind(body.kind),
        body.item_ids,
        body.reason,
    )
    return StoredOrderModel.of(order)


@router.put("/{order_id}/assignee", **CHANGE)
async def assign_order(order_id: UUID, body: AssignOrderBody, client: Client) -> StoredOrderModel:
    order = await client.orders.assign(client.tenant_id, client.user_id, order_id, body.assignee_id)
    return StoredOrderModel.of(order)


@router.post("/{order_id}/approval", **APPROVE)
async def decide_order_approval(
    order_id: UUID, body: OrderApprovalBody, client: Client
) -> StoredOrderModel:
    """Approve or reject an order that waits for an approval. A rejection needs a note."""
    order = await client.need_extras().actions.decide(
        client.tenant_id, client.user_id, order_id, decision_of(body.decision), body.note
    )
    return StoredOrderModel.of(order)
