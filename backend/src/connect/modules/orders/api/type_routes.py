"""Order type setup over HTTP, and what an order uses of its type.

Looking at the setup needs `orders.see`; changing it needs `orders.types.change`. On an
order: printing a type's template and sending its message need `orders.change`; the device
setting values are medical (`orders.medical.see`, `orders.medical.change`); the package
defaults a shipment starts with need `orders.see`. Running the automatic moves now needs
`orders.types.change`; the `run-order-auto-moves` job runs them every 15 minutes.

This router is included before the order routes, so its fixed paths (`/types`,
`/auto-moves`) are not read as an order id.
"""

from __future__ import annotations

import base64
import binascii
from datetime import datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.orders.api.permissions import CHANGE, MEDICAL_CHANGE, MEDICAL_SEE, SEE
from connect.modules.orders.api.type_dependencies import OrderTypesClient, get_order_types
from connect.modules.orders.application.order_types import LineDraft, TypeView
from connect.modules.orders.domain.order_types import (
    DELIVERY_LABEL,
    EVENT_LABEL,
    AiConfig,
    AutoMove,
    DefaultLine,
    DeviceField,
    OrderTypeRecord,
    TypeCode,
    TypeMessage,
    TypePackage,
    TypeSetup,
    TypeTemplate,
    ai_config_kind_of,
    delivery_type_of,
    diagnosis_rule_of,
    event_of,
    field_kind_of,
    ship_signature_of,
)
from connect.modules.orders.domain.orders import status_of
from connect.platform.auth.permissions import needs
from connect.platform.common.errors import ValidationError
from connect.platform.security.catalog import ORDERS_TYPES_CHANGE, Level

TYPES_CHANGE = needs(ORDERS_TYPES_CHANGE, Level.WRITE)

router = APIRouter(prefix="/tenants/{tenant_id}/orders", tags=["orders"])

Client = Annotated[OrderTypesClient, Depends(get_order_types)]


# ---- models -----------------------------------------------------------------------------------


class OrderTypePackageModel(BaseModel):
    weight_grams: int = Field(ge=1, le=70000)
    length_mm: int = Field(default=0, ge=0, le=3000)
    width_mm: int = Field(default=0, ge=0, le=3000)
    height_mm: int = Field(default=0, ge=0, le=3000)


class OrderTypeModel(BaseModel):
    code: str
    label: str
    active: bool
    description: str
    position: int
    parent_code: str
    sub_types: list[str]
    delivery_type: str
    delivery_label: str
    diagnosis_rule: str
    packages: list[OrderTypePackageModel]
    ship_signature: str
    approval_required: bool
    updated_at: datetime | None

    @classmethod
    def of(cls, view: TypeView) -> OrderTypeModel:
        r = view.record
        return cls(
            code=view.code,
            label=view.label,
            active=view.active,
            description=r.description,
            position=r.position,
            parent_code=r.parent_code,
            sub_types=list(view.sub_types),
            delivery_type=r.delivery_type,
            delivery_label=DELIVERY_LABEL[r.delivery_type],
            diagnosis_rule=r.diagnosis_rule,
            packages=[
                OrderTypePackageModel(
                    weight_grams=p.weight_grams,
                    length_mm=p.length_mm,
                    width_mm=p.width_mm,
                    height_mm=p.height_mm,
                )
                for p in r.packages
            ],
            ship_signature=r.ship_signature,
            approval_required=view.approval_required,
            updated_at=r.updated_at,
        )


class OrderTypesResponse(BaseModel):
    types: list[OrderTypeModel]


class OrderTypeBody(BaseModel):
    description: str = Field(default="", max_length=1000)
    position: int = Field(default=0, ge=-9999, le=9999)
    parent_code: str = Field(default="", max_length=40)
    delivery_type: str = Field(default="", max_length=20)
    diagnosis_rule: str = Field(default="any", max_length=10)
    packages: list[OrderTypePackageModel] = Field(default_factory=list, max_length=5)
    ship_signature: str = Field(default="", max_length=10)
    approval_required: bool | None = None
    """None keeps the approval setting as it is."""


class OrderTypeCloneBody(BaseModel):
    code: str = Field(max_length=20)
    label: str = Field(max_length=80)


class OrderTypeLineModel(BaseModel):
    code: str = Field(max_length=20)
    quantity: int = Field(default=1, ge=1, le=9999)
    branch_id: UUID | None = None
    """None: every branch. A branch: that branch's package."""
    price_type: str = Field(default="", max_length=40)
    modifiers: list[str] = Field(default_factory=list, max_length=4)
    setup_minutes: int | None = Field(default=None, ge=0, le=1440)
    """How long a visit takes to set the item up."""
    pickup_minutes: int | None = Field(default=None, ge=0, le=1440)
    exchange_minutes: int | None = Field(default=None, ge=0, le=1440)
    vendor_product_id: str = Field(default="", max_length=60)
    main: bool = False
    """The type's primary item; one line per branch at most."""
    paper_default: bool = False
    """The line the CMN or prescription is made out for by default."""

    @classmethod
    def of(cls, line: DefaultLine) -> OrderTypeLineModel:
        return cls(
            code=line.code,
            quantity=line.quantity,
            branch_id=line.branch_id,
            price_type=line.price_type,
            modifiers=list(line.modifiers),
            setup_minutes=line.setup_minutes,
            pickup_minutes=line.pickup_minutes,
            exchange_minutes=line.exchange_minutes,
            vendor_product_id=line.vendor_product_id,
            main=line.main,
            paper_default=line.paper_default,
        )


class OrderTypeLinesBody(BaseModel):
    lines: list[OrderTypeLineModel] = Field(max_length=40)


class OrderTypeLinesResponse(BaseModel):
    lines: list[OrderTypeLineModel]


class OrderTypeDiagnosesBody(BaseModel):
    codes: list[str] = Field(max_length=300)


class OrderTypeDiagnosesResponse(BaseModel):
    codes: list[str]
    rule: str


class OrderTypeTemplateModel(BaseModel):
    id: UUID
    order_type: str
    title: str
    document_id: UUID
    document_kind: str
    active: bool
    created_at: datetime | None

    @classmethod
    def of(cls, t: TypeTemplate) -> OrderTypeTemplateModel:
        return cls(
            id=t.id,
            order_type=t.order_type,
            title=t.title,
            document_id=t.document_id,
            document_kind=t.document_kind,
            active=t.active,
            created_at=t.created_at,
        )


class OrderTypeTemplatesResponse(BaseModel):
    templates: list[OrderTypeTemplateModel]


class OrderTypeTemplateBody(BaseModel):
    title: str = Field(max_length=120)
    document_kind: str = Field(default="OFRM", max_length=20)
    data: str = Field(max_length=14_000_000)
    """The PDF, as base64 (at most 10 MB)."""


class OrderTypeTemplateActiveBody(BaseModel):
    active: bool


class OrderTypePrintedResponse(BaseModel):
    document_id: UUID


class OrderTypeMessageModel(BaseModel):
    event: str
    event_label: str = ""
    template_key: str
    auto_send: bool = False

    @classmethod
    def of(cls, m: TypeMessage) -> OrderTypeMessageModel:
        return cls(
            event=m.event,
            event_label=EVENT_LABEL[m.event],
            template_key=m.template_key,
            auto_send=m.auto_send,
        )


class OrderTypeMessagesBody(BaseModel):
    messages: list[OrderTypeMessageModel] = Field(max_length=5)


class OrderTypeMessageTemplateModel(BaseModel):
    key: str
    label: str


class OrderTypeMessagesResponse(BaseModel):
    messages: list[OrderTypeMessageModel]
    templates: list[OrderTypeMessageTemplateModel]
    """The orders templates a message may use (their wording is changed on the templates
    screen of messaging)."""
    events: list[OrderTypeMessageTemplateModel]


class OrderTypeSentResponse(BaseModel):
    status: str


class OrderTypeCodeModel(BaseModel):
    system: str = Field(max_length=80)
    outside_code: str = Field(max_length=80)
    order_type: str = ""

    @classmethod
    def of(cls, c: TypeCode) -> OrderTypeCodeModel:
        return cls(system=c.system, outside_code=c.outside_code, order_type=c.order_type)


class OrderTypeCodesBody(BaseModel):
    codes: list[OrderTypeCodeModel] = Field(max_length=200)


class OrderTypeCodesResponse(BaseModel):
    codes: list[OrderTypeCodeModel]


class OrderDeviceFieldModel(BaseModel):
    key: str = Field(max_length=40)
    label: str = Field(max_length=80)
    kind: str = Field(default="text", max_length=10)
    unit: str = Field(default="", max_length=20)
    choices: list[str] = Field(default_factory=list, max_length=30)
    active: bool = True
    default_value: str = Field(default="", max_length=200)
    required_on_save: bool = False
    """The order's device settings are not saved without it."""
    required_on_sign: bool = False

    @classmethod
    def of(cls, f: DeviceField) -> OrderDeviceFieldModel:
        return cls(
            key=f.key,
            label=f.label,
            kind=f.kind,
            unit=f.unit,
            choices=list(f.choices),
            active=f.active,
            default_value=f.default_value,
            required_on_save=f.required_on_save,
            required_on_sign=f.required_on_sign,
        )


class OrderDeviceFieldsBody(BaseModel):
    fields: list[OrderDeviceFieldModel] = Field(max_length=40)


class OrderDeviceFieldsResponse(BaseModel):
    fields: list[OrderDeviceFieldModel]


class OrderDeviceSettingsModel(BaseModel):
    fields: list[OrderDeviceFieldModel]
    values: dict[str, str]
    updated_at: datetime | None
    updated_by: UUID | None


class OrderDeviceSettingsBody(BaseModel):
    values: dict[str, str] = Field(max_length=40)


class OrderAutoMoveModel(BaseModel):
    id: UUID
    order_type: str
    from_status: str
    to_status: str
    checks: list[str]
    note: str
    active: bool
    updated_at: datetime | None

    @classmethod
    def of(cls, m: AutoMove) -> OrderAutoMoveModel:
        return cls(
            id=m.id,
            order_type=m.order_type,
            from_status=m.from_status,
            to_status=m.to_status,
            checks=list(m.checks),
            note=m.note,
            active=m.active,
            updated_at=m.updated_at,
        )


class OrderAutoMoveBody(BaseModel):
    order_type: str = Field(default="", max_length=40)
    from_status: str
    to_status: str
    checks: list[str] = Field(max_length=20)
    note: str = Field(default="", max_length=200)
    active: bool = True


class OrderAutoMovesResponse(BaseModel):
    moves: list[OrderAutoMoveModel]


class OrderAutoMoveRunResponse(BaseModel):
    looked_at: int
    moved: int


class OrderTypeAiConfigModel(BaseModel):
    id: UUID | None = None
    """None for a new config."""
    name: str = Field(max_length=80)
    kind: str = Field(default="qualification", max_length=20)
    minimum_percent: int = Field(default=0, ge=0, le=100)
    rule_url: str = Field(default="", max_length=300)
    active: bool = True
    created_at: datetime | None = None
    created_by: UUID | None = None
    updated_at: datetime | None = None

    @classmethod
    def of(cls, c: AiConfig) -> OrderTypeAiConfigModel:
        return cls(
            id=c.id,
            name=c.name,
            kind=c.kind,
            minimum_percent=c.minimum_percent,
            rule_url=c.rule_url,
            active=c.active,
            created_at=c.created_at,
            created_by=c.created_by,
            updated_at=c.updated_at,
        )


class OrderTypeSetupBody(BaseModel):
    tags: list[str] = Field(default_factory=list, max_length=20)
    """Codes of the `order_tag` list."""
    legacy_id: str = Field(default="", max_length=40)
    skip_billing_validation: bool = False
    skip_insurance_claim: bool = False
    resupply_enabled: bool = False
    appointment_minutes: int | None = Field(default=None, ge=5, le=1440)
    declared_value_cents: int = Field(default=0, ge=0, le=10_000_000)
    """The value a shipment of the type declares to the carrier, in cents."""
    pap_enabled: bool = False
    ft_validation: bool = False
    bucket_type: str = Field(default="", max_length=40)
    """A code of the `order_bucket_type` list."""
    bucket_id: UUID | None = None
    """The order desk bucket the type's orders are worked in."""
    compliance_days: int | None = Field(default=None, ge=1, le=3650)
    ai_configs: list[OrderTypeAiConfigModel] = Field(default_factory=list, max_length=20)

    def to_domain(self) -> TypeSetup:
        return TypeSetup(
            tags=tuple(self.tags),
            legacy_id=self.legacy_id,
            skip_billing_validation=self.skip_billing_validation,
            skip_insurance_claim=self.skip_insurance_claim,
            resupply_enabled=self.resupply_enabled,
            appointment_minutes=self.appointment_minutes,
            declared_value_cents=self.declared_value_cents,
            pap_enabled=self.pap_enabled,
            ft_validation=self.ft_validation,
            bucket_type=self.bucket_type,
            bucket_id=self.bucket_id,
            compliance_days=self.compliance_days,
            ai_configs=tuple(
                AiConfig(
                    id=c.id or uuid4(),
                    name=c.name,
                    kind=ai_config_kind_of(c.kind),
                    minimum_percent=c.minimum_percent,
                    rule_url=c.rule_url,
                    active=c.active,
                )
                for c in self.ai_configs
            ),
        )


class OrderTypeSetupModel(OrderTypeSetupBody):
    updated_at: datetime | None
    updated_by: UUID | None

    @classmethod
    def of(cls, s: TypeSetup) -> OrderTypeSetupModel:
        return cls(
            tags=list(s.tags),
            legacy_id=s.legacy_id,
            skip_billing_validation=s.skip_billing_validation,
            skip_insurance_claim=s.skip_insurance_claim,
            resupply_enabled=s.resupply_enabled,
            appointment_minutes=s.appointment_minutes,
            declared_value_cents=s.declared_value_cents,
            pap_enabled=s.pap_enabled,
            ft_validation=s.ft_validation,
            bucket_type=s.bucket_type,
            bucket_id=s.bucket_id,
            compliance_days=s.compliance_days,
            ai_configs=[OrderTypeAiConfigModel.of(c) for c in s.ai_configs],
            updated_at=s.updated_at,
            updated_by=s.updated_by,
        )


class OrderPackageDefaultsResponse(BaseModel):
    packages: list[OrderTypePackageModel]
    ship_signature: str
    delivery_type: str


# ---- the types ---------------------------------------------------------------------------------


@router.get("/types", **SEE)
async def list_order_types(client: Client) -> OrderTypesResponse:
    """Every order type of the list, with its record, by position then name."""
    found = await client.types.types(client.tenant_id)
    return OrderTypesResponse(types=[OrderTypeModel.of(v) for v in found])


@router.put("/types/{code}", **TYPES_CHANGE)
async def save_order_type(code: str, body: OrderTypeBody, client: Client) -> OrderTypeModel:
    record = OrderTypeRecord(
        tenant_id=client.tenant_id,
        code=code,
        description=body.description,
        position=body.position,
        parent_code=body.parent_code,
        delivery_type=delivery_type_of(body.delivery_type),
        diagnosis_rule=diagnosis_rule_of(body.diagnosis_rule),
        packages=tuple(
            TypePackage(p.weight_grams, p.length_mm, p.width_mm, p.height_mm) for p in body.packages
        ),
        ship_signature=ship_signature_of(body.ship_signature),
    )
    view = await client.types.save_record(
        client.tenant_id, client.user_id, record, approval_required=body.approval_required
    )
    return OrderTypeModel.of(view)


@router.post("/types/{code}/clone", **TYPES_CHANGE)
async def clone_order_type(code: str, body: OrderTypeCloneBody, client: Client) -> OrderTypeModel:
    """A new order type with this one's setup; the new code is added to the list."""
    view = await client.types.clone(client.tenant_id, client.user_id, code, body.code, body.label)
    return OrderTypeModel.of(view)


@router.get("/types/{code}/setup", **SEE)
async def get_order_type_setup(code: str, client: Client) -> OrderTypeSetupModel:
    """The old order type screen's setup of the type: tags, legacy id, billing and claim
    switches, resupply, appointment length, declared value, integrations, bucket,
    compliance days and AI configs."""
    return OrderTypeSetupModel.of(await client.types.setup(client.tenant_id, code))


@router.put("/types/{code}/setup", **TYPES_CHANGE)
async def save_order_type_setup(
    code: str, body: OrderTypeSetupBody, client: Client
) -> OrderTypeSetupModel:
    saved = await client.types.save_setup(client.tenant_id, client.user_id, code, body.to_domain())
    return OrderTypeSetupModel.of(saved)


@router.get("/types/{code}/lines", **SEE)
async def get_order_type_lines(code: str, client: Client) -> OrderTypeLinesResponse:
    found = await client.types.lines(client.tenant_id, code)
    return OrderTypeLinesResponse(lines=[OrderTypeLineModel.of(x) for x in found])


@router.put("/types/{code}/lines", **TYPES_CHANGE)
async def save_order_type_lines(
    code: str, body: OrderTypeLinesBody, client: Client
) -> OrderTypeLinesResponse:
    """The lines a new order of the type gets: for every branch, and each branch's package."""
    found = await client.types.save_lines(
        client.tenant_id,
        client.user_id,
        code,
        [
            LineDraft(
                x.code,
                x.quantity,
                x.branch_id,
                x.price_type,
                tuple(x.modifiers),
                setup_minutes=x.setup_minutes,
                pickup_minutes=x.pickup_minutes,
                exchange_minutes=x.exchange_minutes,
                vendor_product_id=x.vendor_product_id,
                main=x.main,
                paper_default=x.paper_default,
            )
            for x in body.lines
        ],
    )
    return OrderTypeLinesResponse(lines=[OrderTypeLineModel.of(x) for x in found])


@router.get("/types/{code}/diagnoses", **SEE)
async def get_order_type_diagnoses(code: str, client: Client) -> OrderTypeDiagnosesResponse:
    codes = await client.types.diagnoses(client.tenant_id, code)
    record = await client.types.record(client.tenant_id, code)
    return OrderTypeDiagnosesResponse(codes=codes, rule=record.diagnosis_rule)


@router.put("/types/{code}/diagnoses", **TYPES_CHANGE)
async def save_order_type_diagnoses(
    code: str, body: OrderTypeDiagnosesBody, client: Client
) -> OrderTypeDiagnosesResponse:
    codes = await client.types.save_diagnoses(client.tenant_id, client.user_id, code, body.codes)
    record = await client.types.record(client.tenant_id, code)
    return OrderTypeDiagnosesResponse(codes=codes, rule=record.diagnosis_rule)


@router.get("/types/{code}/templates", **SEE)
async def get_order_type_templates(code: str, client: Client) -> OrderTypeTemplatesResponse:
    found = await client.types.templates(client.tenant_id, code)
    return OrderTypeTemplatesResponse(templates=[OrderTypeTemplateModel.of(t) for t in found])


@router.post("/types/{code}/templates", **TYPES_CHANGE)
async def add_order_type_template(
    code: str, body: OrderTypeTemplateBody, client: Client
) -> OrderTypeTemplateModel:
    """Upload a PDF that belongs to the type. It is kept as a document."""
    try:
        data = base64.b64decode(body.data, validate=True)
    except binascii.Error, ValueError:
        raise ValidationError("the file could not be read") from None
    template = await client.types.add_template(
        client.tenant_id,
        client.user_id,
        code,
        title=body.title,
        data=data,
        document_kind=body.document_kind,
    )
    return OrderTypeTemplateModel.of(template)


@router.put("/types/templates/{template_id}", **TYPES_CHANGE)
async def set_order_type_template_active(
    template_id: UUID, body: OrderTypeTemplateActiveBody, client: Client
) -> OrderTypeTemplateModel:
    """Stop offering a template, or offer it again. Prints already made stay."""
    found = await client.types.set_template_active(client.tenant_id, template_id, body.active)
    return OrderTypeTemplateModel.of(found)


def _message_templates(client: OrderTypesClient) -> list[OrderTypeMessageTemplateModel]:
    return [
        OrderTypeMessageTemplateModel(key=k, label=v)
        for k, v in client.types.template_keys().items()
    ]


def _events() -> list[OrderTypeMessageTemplateModel]:
    return [OrderTypeMessageTemplateModel(key=k, label=v) for k, v in EVENT_LABEL.items()]


@router.get("/types/{code}/messages", **SEE)
async def get_order_type_messages(code: str, client: Client) -> OrderTypeMessagesResponse:
    found = await client.types.messages(client.tenant_id, code)
    return OrderTypeMessagesResponse(
        messages=[OrderTypeMessageModel.of(m) for m in found],
        templates=_message_templates(client),
        events=_events(),
    )


@router.put("/types/{code}/messages", **TYPES_CHANGE)
async def save_order_type_messages(
    code: str, body: OrderTypeMessagesBody, client: Client
) -> OrderTypeMessagesResponse:
    found = await client.types.save_messages(
        client.tenant_id,
        client.user_id,
        code,
        [(event_of(m.event), m.template_key, m.auto_send) for m in body.messages],
    )
    return OrderTypeMessagesResponse(
        messages=[OrderTypeMessageModel.of(m) for m in found],
        templates=_message_templates(client),
        events=_events(),
    )


@router.get("/types/codes", **SEE)
async def get_order_type_codes(client: Client) -> OrderTypeCodesResponse:
    """Every outside system's code for every type."""
    found = await client.types.codes(client.tenant_id)
    return OrderTypeCodesResponse(codes=[OrderTypeCodeModel.of(c) for c in found])


@router.put("/types/{code}/codes", **TYPES_CHANGE)
async def save_order_type_codes(
    code: str, body: OrderTypeCodesBody, client: Client
) -> OrderTypeCodesResponse:
    """The codes outside systems use for this type. An order an outside system sends with
    one of these codes gets this type."""
    found = await client.types.save_codes(
        client.tenant_id, client.user_id, code, [(c.system, c.outside_code) for c in body.codes]
    )
    return OrderTypeCodesResponse(codes=[OrderTypeCodeModel.of(c) for c in found])


@router.get("/types/{code}/device-fields", **SEE)
async def get_order_type_device_fields(code: str, client: Client) -> OrderDeviceFieldsResponse:
    found = await client.types.fields(client.tenant_id, code)
    return OrderDeviceFieldsResponse(fields=[OrderDeviceFieldModel.of(f) for f in found])


@router.put("/types/{code}/device-fields", **TYPES_CHANGE)
async def save_order_type_device_fields(
    code: str, body: OrderDeviceFieldsBody, client: Client
) -> OrderDeviceFieldsResponse:
    """The device settings the type's orders keep. A setting left out is switched off, so
    values already saved still show."""
    found = await client.types.save_fields(
        client.tenant_id,
        client.user_id,
        code,
        [
            DeviceField(
                id=uuid4(),
                tenant_id=client.tenant_id,
                order_type=code,
                key=f.key,
                label=f.label,
                kind=field_kind_of(f.kind),
                unit=f.unit,
                choices=tuple(f.choices),
                active=f.active,
                default_value=f.default_value,
                required_on_save=f.required_on_save,
                required_on_sign=f.required_on_sign,
            )
            for f in body.fields
        ],
    )
    return OrderDeviceFieldsResponse(fields=[OrderDeviceFieldModel.of(f) for f in found])


# ---- automatic moves ---------------------------------------------------------------------------


@router.get("/auto-moves", **SEE)
async def list_order_auto_moves(client: Client) -> OrderAutoMovesResponse:
    found = await client.types.auto_moves(client.tenant_id)
    return OrderAutoMovesResponse(moves=[OrderAutoMoveModel.of(m) for m in found])


@router.put("/auto-moves/{move_id}", **TYPES_CHANGE)
async def save_order_auto_move(
    move_id: UUID, body: OrderAutoMoveBody, client: Client
) -> OrderAutoMoveModel:
    """Add or change an automatic move: orders of the type (empty: every type) in one
    status move to another once every named check passes."""
    move = await client.types.save_auto_move(
        client.tenant_id,
        client.user_id,
        AutoMove(
            id=move_id,
            tenant_id=client.tenant_id,
            from_status=status_of(body.from_status),
            to_status=status_of(body.to_status),
            checks=tuple(body.checks),
            order_type=body.order_type,
            note=body.note,
            active=body.active,
        ),
    )
    return OrderAutoMoveModel.of(move)


@router.delete("/auto-moves/{move_id}", **TYPES_CHANGE)
async def remove_order_auto_move(move_id: UUID, client: Client) -> OrderAutoMovesResponse:
    await client.types.remove_auto_move(client.tenant_id, move_id)
    return await list_order_auto_moves(client)


@router.post("/auto-moves/run", **TYPES_CHANGE)
async def run_order_auto_moves(client: Client) -> OrderAutoMoveRunResponse:
    """Run the automatic moves now, as the job does."""
    found = await client.types.run_auto_moves(client.tenant_id)
    return OrderAutoMoveRunResponse(looked_at=found.looked_at, moved=found.moved)


# ---- on an order -------------------------------------------------------------------------------


@router.get("/{order_id}/type-templates", **SEE)
async def list_order_type_templates(order_id: UUID, client: Client) -> OrderTypeTemplatesResponse:
    found = await client.types.order_templates(client.tenant_id, order_id)
    return OrderTypeTemplatesResponse(templates=[OrderTypeTemplateModel.of(t) for t in found])


@router.post("/{order_id}/type-templates/{template_id}/print", **CHANGE)
async def print_order_type_template(
    order_id: UUID, template_id: UUID, client: Client
) -> OrderTypePrintedResponse:
    """The template with a cover page naming the order, kept as a document of the order."""
    document_id = await client.types.print_template(
        client.tenant_id, client.user_id, order_id, template_id
    )
    return OrderTypePrintedResponse(document_id=document_id)


@router.get("/{order_id}/type-messages", **SEE)
async def list_order_type_messages(order_id: UUID, client: Client) -> OrderTypeMessagesResponse:
    found = await client.types.order_messages(client.tenant_id, order_id)
    return OrderTypeMessagesResponse(
        messages=[OrderTypeMessageModel.of(m) for m in found],
        templates=_message_templates(client),
        events=_events(),
    )


@router.post("/{order_id}/type-messages/{event}/send", **CHANGE)
async def send_order_type_message(
    order_id: UUID, event: str, client: Client
) -> OrderTypeSentResponse:
    """Send the type's message for the event to the order's contact. Messaging asks the
    contact's consent and keeps the quiet hours."""
    status = await client.types.send_message(
        client.tenant_id, client.user_id, order_id, event_of(event)
    )
    return OrderTypeSentResponse(status=status)


@router.get("/{order_id}/device-settings", **MEDICAL_SEE)
async def get_order_device_settings(order_id: UUID, client: Client) -> OrderDeviceSettingsModel:
    found = await client.types.device(client.tenant_id, order_id)
    return OrderDeviceSettingsModel(
        fields=[OrderDeviceFieldModel.of(f) for f in found.fields],
        values=dict(found.values.values),
        updated_at=found.values.updated_at,
        updated_by=found.values.updated_by,
    )


@router.put("/{order_id}/device-settings", **MEDICAL_CHANGE)
async def save_order_device_settings(
    order_id: UUID, body: OrderDeviceSettingsBody, client: Client
) -> OrderDeviceSettingsModel:
    found = await client.types.save_device(client.tenant_id, client.user_id, order_id, body.values)
    return OrderDeviceSettingsModel(
        fields=[OrderDeviceFieldModel.of(f) for f in found.fields],
        values=dict(found.values.values),
        updated_at=found.values.updated_at,
        updated_by=found.values.updated_by,
    )


@router.get("/{order_id}/package-defaults", **SEE)
async def get_order_package_defaults(
    order_id: UUID, client: Client
) -> OrderPackageDefaultsResponse:
    """The packages a shipment of this order starts with, from its type."""
    record = await client.types.order_record(client.tenant_id, order_id)
    return OrderPackageDefaultsResponse(
        packages=[
            OrderTypePackageModel(
                weight_grams=p.weight_grams,
                length_mm=p.length_mm,
                width_mm=p.width_mm,
                height_mm=p.height_mm,
            )
            for p in record.packages
        ],
        ship_signature=record.ship_signature,
        delivery_type=record.delivery_type,
    )
