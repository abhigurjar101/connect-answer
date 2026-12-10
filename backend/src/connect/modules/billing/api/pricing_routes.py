"""Billing pricing over HTTP: fee schedules and their versions, an order's prices, and the
patient share estimates.

Looking needs `billing.see`; adding or changing a schedule, saving its next version and
making a share estimate need `billing.pricing.change`. Intake's fee schedule screen keeps
its own routes (`/intake/fee-lines`), which reach the same service. Every route names the
organization in the path, the signed-in person must belong to it, and a record of another
organization is answered as not found. `legacy_id` is never returned; nothing is deleted.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.billing.api.dependencies import BillingClient, get_billing
from connect.modules.billing.api.permissions import PRICING, SEE
from connect.modules.billing.domain.pricing import (
    SCHEDULE_KIND_LABEL,
    FeeLine,
    FeeSchedule,
    FeeVersion,
    Quote,
    ShareEstimate,
)
from connect.modules.billing.domain.pricing_extras import (
    LINE_COLUMNS,
    FeePackage,
    ImportPreview,
    MedicareAnswer,
    MedicarePeriod,
    PackageItem,
    PackageQuote,
)

ScheduleKindName = Literal["standard", "medicare", "va"]

router = APIRouter(prefix="/tenants/{tenant_id}/billing/pricing", tags=["billing-pricing"])

Client = Annotated[BillingClient, Depends(get_billing)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]


class BillingFeeScheduleModel(BaseModel):
    id: UUID
    name: str
    payer_id: str
    """Empty for the client's default schedule (self pay and every code a payer has none
    for)."""
    branch_id: UUID | None
    region: str
    currency: str
    active: bool
    created_at: datetime
    updated_at: datetime
    source: str
    kind: str
    """standard, medicare (lines may take Medicare allowed amounts) or va."""
    comments: str = ""
    plan_id: str = ""
    """The payer's plan (its code) the schedule is for; empty: every plan."""
    billing_entity_id: str = ""
    """The billing entity the schedule is for; empty: every entity."""

    @classmethod
    def of(cls, schedule: FeeSchedule) -> BillingFeeScheduleModel:
        return cls(
            id=schedule.id,
            name=schedule.name,
            payer_id=schedule.payer_id,
            branch_id=schedule.branch_id,
            region=schedule.region,
            currency=schedule.currency,
            active=schedule.active,
            created_at=schedule.created_at,
            updated_at=schedule.updated_at,
            source=schedule.source,
            kind=schedule.kind,
            comments=schedule.comments,
            plan_id=schedule.plan_id,
            billing_entity_id=schedule.billing_entity_id,
        )


class BillingFeeSchedulesResponse(BaseModel):
    schedules: list[BillingFeeScheduleModel]
    total: int
    kinds: dict[str, str] = Field(
        default_factory=lambda: {str(k): v for k, v in SCHEDULE_KIND_LABEL.items()}
    )


class BillingFeeScheduleBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    payer_id: str = Field(default="", max_length=40)
    branch_id: UUID | None = None
    region: str = Field(default="", max_length=2)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    kind: ScheduleKindName = "standard"
    comments: str = Field(default="", max_length=2000)
    plan_id: str = Field(default="", max_length=45)
    """Optional: the payer's plan (its code, as policies write the plan number). Empty: every
    plan, as before."""
    billing_entity_id: str = Field(default="", max_length=45)
    """Optional: the billing entity. Empty: every entity, as before."""


class BillingFeeScheduleChangeBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    active: bool = True
    kind: ScheduleKindName | None = None
    comments: str | None = Field(default=None, max_length=2000)
    """Left out: the comments stay as they are."""


class BillingFeeLineDetailsModel(BaseModel):
    """The old Fee Schedule Detail's other fields, kept as written; pricing does not read
    them. Amounts are whole cents."""

    allowed_frequency: str = Field(default="", max_length=200)
    """A code of billing's `allowed_frequency` list."""
    billing_period: str = Field(default="", max_length=200)
    """A code of billing's `billing_period` list."""
    interval: str = Field(default="", max_length=200)
    dor_narrative: str = Field(default="", max_length=200)
    notes: str = Field(default="", max_length=200)
    billing_uom: str = Field(default="", max_length=200)
    """A code of billing's `billing_uom` list."""
    billing_qty: int | None = Field(default=None, ge=0, le=99999)
    calculate_buom: bool = False
    span_flag: bool = False
    taxable: bool = False
    alert_on_zero: bool = False
    convert_to_purchase: bool = False
    period_name: str = Field(default="", max_length=200)
    """A code of billing's `period_name` list."""
    cost_name: str = Field(default="", max_length=200)
    order_type: str = Field(default="", max_length=200)
    package_legacy_id: str = Field(default="", max_length=200)
    cba: str = Field(default="", max_length=200)
    """A Medicare line's competitive bidding area."""
    cba_name: str = Field(default="", max_length=200)
    cba_allowed_cents: int | None = Field(default=None, ge=0, le=10_000_000_000)
    rural_charge_cents: int | None = Field(default=None, ge=0, le=10_000_000_000)
    rural_allowed_cents: int | None = Field(default=None, ge=0, le=10_000_000_000)
    non_rural_charge_cents: int | None = Field(default=None, ge=0, le=10_000_000_000)
    non_rural_allowed_cents: int | None = Field(default=None, ge=0, le=10_000_000_000)


class BillingFeeLineModel(BaseModel):
    id: UUID | None = None
    """Given back for a saved line; ignored when lines are saved (each version's lines are
    new)."""
    code: str = Field(min_length=1, max_length=20)
    price_type: str = Field(default="", max_length=20)
    """A code of the client's `price_type` list (PUR, RENT, MS), or empty."""
    charge_cents: int = Field(ge=0, le=10_000_000_000)
    allowed_cents: int | None = Field(default=None, ge=0, le=10_000_000_000)
    authorization_required: bool = False
    max_units: int = Field(default=0, ge=0, le=99999)
    modifiers: list[str] = Field(default_factory=list[str], max_length=4)
    rental_month_from: int | None = Field(default=None, ge=1, le=99)
    rental_month_to: int | None = Field(default=None, ge=1, le=99)
    starts_on: date | None = None
    ends_on: date | None = None
    cost_cents: int | None = Field(default=None, ge=0, le=10_000_000_000)
    alert: str = Field(default="", max_length=200)
    narrative: str = Field(default="", max_length=80)
    """Carried to the claim line as its note."""
    preferred: bool = False
    """This line's price type is the code's default when an item names none."""
    medicare_allowed: bool = False
    """On a Medicare schedule: the allowed amount comes from the Medicare fee schedule for
    the patient's state and ZIP."""
    details: BillingFeeLineDetailsModel = Field(default_factory=BillingFeeLineDetailsModel)

    @classmethod
    def of(cls, line: FeeLine) -> BillingFeeLineModel:
        return cls(
            id=line.id,
            details=BillingFeeLineDetailsModel.model_validate(dict(line.details)),
            cost_cents=line.cost_cents,
            alert=line.alert,
            narrative=line.narrative,
            preferred=line.preferred,
            medicare_allowed=line.medicare_allowed,
            code=line.code,
            price_type=line.price_type,
            charge_cents=line.charge_cents,
            allowed_cents=line.allowed_cents,
            authorization_required=line.authorization_required,
            max_units=line.max_units,
            modifiers=list(line.modifiers),
            rental_month_from=line.rental_month_from,
            rental_month_to=line.rental_month_to,
            starts_on=line.starts_on,
            ends_on=line.ends_on,
        )

    def line(self) -> FeeLine:
        return FeeLine(
            id=uuid4(),
            code=self.code,
            charge_cents=self.charge_cents,
            price_type=self.price_type,
            authorization_required=self.authorization_required,
            allowed_cents=self.allowed_cents,
            max_units=self.max_units,
            modifiers=tuple(self.modifiers),
            rental_month_from=self.rental_month_from,
            rental_month_to=self.rental_month_to,
            starts_on=self.starts_on,
            ends_on=self.ends_on,
            cost_cents=self.cost_cents,
            alert=self.alert,
            narrative=self.narrative,
            preferred=self.preferred,
            medicare_allowed=self.medicare_allowed,
            details=self.details.model_dump(exclude_defaults=True),
        )


class BillingFeeVersionModel(BaseModel):
    id: UUID
    number: int
    effective_from: date | None
    """None: from the beginning."""
    note: str
    created_at: datetime
    by_module: str
    state: str = "in_use"
    """in_use, waiting (for a second person's approval) or rejected (t_0107)."""
    needs_approval: bool = False
    created_by: UUID | None = None
    decided_by: UUID | None = None
    decided_at: datetime | None = None
    decision_note: str = ""

    @classmethod
    def of(cls, version: FeeVersion) -> BillingFeeVersionModel:
        return cls(
            id=version.id,
            number=version.number,
            effective_from=version.effective_from,
            note=version.note,
            created_at=version.created_at,
            by_module=version.by_module,
            state=version.state,
            needs_approval=version.needs_approval,
            created_by=version.created_by,
            decided_by=version.decided_by,
            decided_at=version.decided_at,
            decision_note=version.decision_note,
        )


class BillingFeeVersionsResponse(BaseModel):
    versions: list[BillingFeeVersionModel]
    """Newest first."""


class BillingFeeVersionResponse(BaseModel):
    version: BillingFeeVersionModel
    lines: list[BillingFeeLineModel]


class BillingFeeVersionBody(BaseModel):
    effective_from: date | None = None
    note: str = Field(default="", max_length=500)
    lines: list[BillingFeeLineModel] = Field(max_length=5000)


@router.get("/schedules", **SEE)
async def list_billing_fee_schedules(
    client: Client,
    payer_id: Annotated[str | None, Query(max_length=40)] = None,
    include_inactive: bool = False,
    limit: Limit = 50,
    offset: Offset = 0,
) -> BillingFeeSchedulesResponse:
    found, total = await client.pricing.schedules(
        client.tenant_id,
        payer_id=payer_id,
        active_only=not include_inactive,
        limit=limit,
        offset=offset,
    )
    return BillingFeeSchedulesResponse(
        schedules=[BillingFeeScheduleModel.of(s) for s in found], total=total
    )


@router.post("/schedules", **PRICING)
async def add_billing_fee_schedule(
    body: BillingFeeScheduleBody, client: Client
) -> BillingFeeScheduleModel:
    schedule = await client.pricing.add_schedule(
        client.tenant_id,
        client.user_id,
        name=body.name,
        payer_id=body.payer_id,
        branch_id=body.branch_id,
        region=body.region,
        currency=body.currency,
        kind=body.kind,
        comments=body.comments,
        plan_id=body.plan_id,
        billing_entity_id=body.billing_entity_id,
    )
    return BillingFeeScheduleModel.of(schedule)


@router.get("/schedules/{schedule_id}", **SEE)
async def get_billing_fee_schedule(schedule_id: UUID, client: Client) -> BillingFeeScheduleModel:
    return BillingFeeScheduleModel.of(await client.pricing.schedule(client.tenant_id, schedule_id))


@router.put("/schedules/{schedule_id}", **PRICING)
async def change_billing_fee_schedule(
    schedule_id: UUID, body: BillingFeeScheduleChangeBody, client: Client
) -> BillingFeeScheduleModel:
    schedule = await client.pricing.change_schedule(
        client.tenant_id,
        client.user_id,
        schedule_id,
        name=body.name,
        active=body.active,
        kind=body.kind,
        comments=body.comments,
    )

    return BillingFeeScheduleModel.of(schedule)


@router.get("/schedules/{schedule_id}/versions", **SEE)
async def list_billing_fee_versions(
    schedule_id: UUID, client: Client
) -> BillingFeeVersionsResponse:
    found = await client.pricing.versions(client.tenant_id, schedule_id)
    return BillingFeeVersionsResponse(versions=[BillingFeeVersionModel.of(v) for v in found])


@router.get("/schedules/{schedule_id}/versions/{number}", **SEE)
async def get_billing_fee_version(
    schedule_id: UUID, number: int, client: Client
) -> BillingFeeVersionResponse:
    version, lines = await client.pricing.version(client.tenant_id, schedule_id, number)
    return BillingFeeVersionResponse(
        version=BillingFeeVersionModel.of(version),
        lines=[BillingFeeLineModel.of(line) for line in lines],
    )


@router.post("/schedules/{schedule_id}/versions", **PRICING)
async def add_billing_fee_version(
    schedule_id: UUID, body: BillingFeeVersionBody, client: Client
) -> BillingFeeVersionResponse:
    version, lines = await client.pricing.add_version(
        client.tenant_id,
        client.user_id,
        schedule_id,
        [line.line() for line in body.lines],
        effective_from=body.effective_from,
        note=body.note,
    )
    return BillingFeeVersionResponse(
        version=BillingFeeVersionModel.of(version),
        lines=[BillingFeeLineModel.of(line) for line in lines],
    )


# ---- prices -------------------------------------------------------------------------------


class BillingQuoteModel(BaseModel):
    code: str
    price_type: str
    modifiers: list[str]
    quantity: int
    rental_month: int | None
    day: date
    charge_cents: int | None
    """Per unit. None when no schedule has a line for the code."""
    allowed_cents: int | None
    total_cents: int | None
    currency: str
    max_units: int
    authorization_required: bool | None
    reason: str
    """payer_branch, payer_region, payer, default_branch, default_region, default or none."""
    why: str
    schedule_id: UUID | None
    version: int | None
    cost_cents: int | None = None
    margin_cents: int | None = None
    """Per unit: the allowed amount (else the charge) less the cost."""
    alert: str = ""
    narrative: str = ""
    allowed_from: str = ""
    """medicare when the allowed amount came from the Medicare fee schedule."""

    @classmethod
    def of(cls, found: Quote) -> BillingQuoteModel:
        return cls(
            cost_cents=found.cost_cents,
            margin_cents=found.margin_cents,
            alert=found.alert,
            narrative=found.narrative,
            allowed_from=found.allowed_from,
            code=found.code,
            price_type=found.price_type,
            modifiers=list(found.modifiers),
            quantity=found.quantity,
            rental_month=found.rental_month,
            day=found.day,
            charge_cents=found.charge_cents,
            allowed_cents=found.allowed_cents,
            total_cents=found.total_cents,
            currency=found.currency,
            max_units=found.max_units,
            authorization_required=found.authorization_required,
            reason=found.reason,
            why=found.why,
            schedule_id=found.schedule_id,
            version=found.version,
        )


class BillingOrderPriceModel(BaseModel):
    item_id: UUID
    quote: BillingQuoteModel


class BillingOrderPricesResponse(BaseModel):
    order_id: UUID
    payer_id: str
    """The payer the prices were chosen for; empty for self pay or no policy."""
    items: list[BillingOrderPriceModel]


@router.get("/orders/{order_id}", **SEE)
async def price_billing_order(
    order_id: UUID,
    client: Client,
    day: date | None = None,
    rental_month: Annotated[int | None, Query(ge=1, le=99)] = None,
) -> BillingOrderPricesResponse:
    order, payer, priced = await client.pricing.quote_order(
        client.tenant_id, order_id, day=day, rental_month=rental_month
    )
    return BillingOrderPricesResponse(
        order_id=order.id,
        payer_id=payer,
        items=[
            BillingOrderPriceModel(item_id=p.item.id, quote=BillingQuoteModel.of(p.quote))
            for p in priced
        ],
    )


# ---- working with lines ---------------------------------------------------------------------


class BillingFeeCloneBody(BaseModel):
    target_schedule_id: UUID
    effective_from: date | None = None
    note: str = Field(default="", max_length=500)


@router.post("/schedules/{schedule_id}/versions/{number}/clone", **PRICING)
async def clone_billing_fee_version(
    schedule_id: UUID, number: int, body: BillingFeeCloneBody, client: Client
) -> BillingFeeVersionResponse:
    version, lines = await client.pricing.clone_version(
        client.tenant_id,
        client.user_id,
        schedule_id,
        number,
        target_schedule_id=body.target_schedule_id,
        effective_from=body.effective_from,
        note=body.note,
    )
    return BillingFeeVersionResponse(
        version=BillingFeeVersionModel.of(version),
        lines=[BillingFeeLineModel.of(line) for line in lines],
    )


class BillingFeeLinesChosenBody(BaseModel):
    line_ids: list[UUID] = Field(min_length=1, max_length=5000)


class BillingFeeInactivateBody(BillingFeeLinesChosenBody):
    effective_from: date | None = None
    note: str = Field(default="", max_length=500)


class BillingAffectedOrderModel(BaseModel):
    order_id: UUID
    number: str
    codes: list[str]


class BillingFeeInactivationResponse(BaseModel):
    lines: list[BillingFeeLineModel]
    orders: list[BillingAffectedOrderModel]
    """Open orders with an item of one of the lines' codes (at most 500)."""


@router.post("/schedules/{schedule_id}/inactivation-preview", **PRICING)
async def preview_billing_fee_inactivation(
    schedule_id: UUID, body: BillingFeeLinesChosenBody, client: Client
) -> BillingFeeInactivationResponse:
    found = await client.pricing.inactivation_preview(client.tenant_id, schedule_id, body.line_ids)
    return BillingFeeInactivationResponse(
        lines=[BillingFeeLineModel.of(line) for line in found.lines],
        orders=[
            BillingAffectedOrderModel(order_id=o, number=n, codes=list(c))
            for o, n, c in found.orders
        ],
    )


@router.post("/schedules/{schedule_id}/inactivate", **PRICING)
async def inactivate_billing_fee_lines(
    schedule_id: UUID, body: BillingFeeInactivateBody, client: Client
) -> BillingFeeVersionResponse:
    version, lines = await client.pricing.inactivate_lines(
        client.tenant_id,
        client.user_id,
        schedule_id,
        body.line_ids,
        effective_from=body.effective_from,
        note=body.note,
    )
    return BillingFeeVersionResponse(
        version=BillingFeeVersionModel.of(version),
        lines=[BillingFeeLineModel.of(line) for line in lines],
    )


class BillingFeeImportBody(BaseModel):
    text: str = Field(min_length=1, max_length=5_000_000)
    """The spreadsheet saved as CSV, with a header row."""
    merge: bool = True
    """True: rows replace or add to the newest version's lines. False: the file is the
    whole list."""
    effective_from: date | None = None
    note: str = Field(default="", max_length=500)
    map_id: UUID | None = None
    """A saved column map (t_0107) that renames the file's own columns first."""


class BillingRowErrorModel(BaseModel):
    row: int
    """The file's row number (the header is row 1); 0 for the file as a whole."""
    problem: str


class BillingFeeImportPreviewResponse(BaseModel):
    lines: list[BillingFeeLineModel]
    errors: list[BillingRowErrorModel]
    added: list[str]
    changed: list[str]
    removed: list[str]
    columns: list[str] = Field(default_factory=lambda: list(LINE_COLUMNS))

    @classmethod
    def of(cls, found: ImportPreview) -> BillingFeeImportPreviewResponse:
        return cls(
            lines=[BillingFeeLineModel.of(line) for line in found.lines],
            errors=[BillingRowErrorModel(row=e.row, problem=e.problem) for e in found.errors],
            added=list(found.added),
            changed=list(found.changed),
            removed=list(found.removed),
        )


@router.post("/schedules/{schedule_id}/import-preview", **PRICING)
async def preview_billing_fee_import(
    schedule_id: UUID, body: BillingFeeImportBody, client: Client
) -> BillingFeeImportPreviewResponse:
    found = await client.pricing.import_preview(
        client.tenant_id, schedule_id, body.text, merge=body.merge, map_id=body.map_id
    )
    return BillingFeeImportPreviewResponse.of(found)


@router.post("/schedules/{schedule_id}/import", **PRICING)
async def import_billing_fee_lines(
    schedule_id: UUID, body: BillingFeeImportBody, client: Client
) -> BillingFeeVersionResponse:
    version, lines = await client.pricing.import_lines(
        client.tenant_id,
        client.user_id,
        schedule_id,
        body.text,
        merge=body.merge,
        effective_from=body.effective_from,
        note=body.note,
        map_id=body.map_id,
    )
    return BillingFeeVersionResponse(
        version=BillingFeeVersionModel.of(version),
        lines=[BillingFeeLineModel.of(line) for line in lines],
    )


# ---- packages --------------------------------------------------------------------------------


class BillingPackageItemModel(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    quantity: int = Field(default=1, ge=1, le=999)
    price_type: str = Field(default="", max_length=20)
    modifiers: list[str] = Field(default_factory=list[str], max_length=4)


class BillingPackageBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    order_type: str = Field(default="", max_length=20)
    price_cents: int | None = Field(default=None, ge=0, le=10_000_000_000)
    """The price of the whole set; empty: the sum of its items' prices."""
    active: bool = True
    note: str = Field(default="", max_length=500)
    items: list[BillingPackageItemModel] = Field(min_length=1, max_length=50)


class BillingPackageModel(BillingPackageBody):
    id: UUID
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, package: FeePackage) -> BillingPackageModel:
        return cls(
            id=package.id,
            name=package.name,
            order_type=package.order_type,
            price_cents=package.price_cents,
            active=package.active,
            note=package.note,
            items=[
                BillingPackageItemModel(
                    code=i.code,
                    quantity=i.quantity,
                    price_type=i.price_type,
                    modifiers=list(i.modifiers),
                )
                for i in package.items
            ],
            created_at=package.created_at,
            updated_at=package.updated_at,
        )


class BillingPackagesResponse(BaseModel):
    packages: list[BillingPackageModel]


class BillingPackageQuoteModel(BaseModel):
    package: BillingPackageModel
    quotes: list[BillingQuoteModel]
    items_cents: int
    price_cents: int
    difference_cents: int
    """The package price less the items' own prices: negative is a discount."""
    unpriced: list[str]

    @classmethod
    def of(cls, found: PackageQuote) -> BillingPackageQuoteModel:
        return cls(
            package=BillingPackageModel.of(found.package),
            quotes=[BillingQuoteModel.of(q) for q in found.quotes],
            items_cents=found.items_cents,
            price_cents=found.price_cents,
            difference_cents=found.difference_cents,
            unpriced=list(found.unpriced),
        )


class BillingOrderPackagesResponse(BaseModel):
    packages: list[BillingPackageQuoteModel]


def _items(body: BillingPackageBody) -> list[PackageItem]:
    return [
        PackageItem(
            code=i.code, quantity=i.quantity, price_type=i.price_type, modifiers=tuple(i.modifiers)
        )
        for i in body.items
    ]


@router.get("/packages", **SEE)
async def list_billing_packages(
    client: Client, include_inactive: bool = False
) -> BillingPackagesResponse:
    found = await client.pricing.packages(client.tenant_id, active_only=not include_inactive)
    return BillingPackagesResponse(packages=[BillingPackageModel.of(p) for p in found])


@router.post("/packages", **PRICING)
async def add_billing_package(body: BillingPackageBody, client: Client) -> BillingPackageModel:
    saved = await client.pricing.save_package(
        client.tenant_id,
        client.user_id,
        package_id=None,
        name=body.name,
        items=_items(body),
        order_type=body.order_type,
        price_cents=body.price_cents,
        active=body.active,
        note=body.note,
    )
    return BillingPackageModel.of(saved)


@router.put("/packages/{package_id}", **PRICING)
async def change_billing_package(
    package_id: UUID, body: BillingPackageBody, client: Client
) -> BillingPackageModel:
    saved = await client.pricing.save_package(
        client.tenant_id,
        client.user_id,
        package_id=package_id,
        name=body.name,
        items=_items(body),
        order_type=body.order_type,
        price_cents=body.price_cents,
        active=body.active,
        note=body.note,
    )
    return BillingPackageModel.of(saved)


@router.get("/packages/{package_id}/quote", **SEE)
async def quote_billing_package(
    package_id: UUID,
    client: Client,
    payer_id: Annotated[str, Query(max_length=40)] = "",
    day: date | None = None,
) -> BillingPackageQuoteModel:
    found = await client.pricing.quote_package(
        client.tenant_id, package_id, payer_id=payer_id, day=day
    )
    return BillingPackageQuoteModel.of(found)


@router.get("/orders/{order_id}/packages", **SEE)
async def billing_order_packages(order_id: UUID, client: Client) -> BillingOrderPackagesResponse:
    found = await client.pricing.order_packages(client.tenant_id, order_id)
    return BillingOrderPackagesResponse(packages=[BillingPackageQuoteModel.of(p) for p in found])


# ---- the Medicare fee schedule -------------------------------------------------------------------


class BillingMedicarePeriodModel(BaseModel):
    id: UUID
    starts_on: date
    name: str
    rates: int
    rural_zips: int
    rates_file: str
    zips_file: str
    created_at: datetime
    updated_at: datetime | None

    @classmethod
    def of(cls, period: MedicarePeriod) -> BillingMedicarePeriodModel:
        return cls(
            id=period.id,
            starts_on=period.starts_on,
            name=period.name,
            rates=period.rates,
            rural_zips=period.rural_zips,
            rates_file=period.rates_file,
            zips_file=period.zips_file,
            created_at=period.created_at,
            updated_at=period.updated_at,
        )


class BillingMedicarePeriodsResponse(BaseModel):
    periods: list[BillingMedicarePeriodModel]
    """Newest first."""


class BillingMedicareLoadBody(BaseModel):
    starts_on: date
    part: Literal["rates", "rural_zips"]
    text: str = Field(min_length=1, max_length=20_000_000)
    """The public file saved as CSV."""
    file_name: str = Field(default="", max_length=200)
    name: str = Field(default="", max_length=120)


class BillingMedicareLoadResponse(BaseModel):
    period: BillingMedicarePeriodModel
    problems: list[str]
    """Rows skipped, with why."""


class BillingMedicareRateResponse(BaseModel):
    code: str
    modifiers: str
    state: str
    zip: str
    rural: bool
    day: date
    cents: int | None
    period_starts: date | None
    why: str

    @classmethod
    def of(cls, found: MedicareAnswer) -> BillingMedicareRateResponse:
        return cls(
            code=found.code,
            modifiers=found.modifiers,
            state=found.state,
            zip=found.zip,
            rural=found.rural,
            day=found.day,
            cents=found.cents,
            period_starts=found.period_starts,
            why=found.why,
        )


@router.get("/medicare/periods", **SEE)
async def list_billing_medicare_periods(client: Client) -> BillingMedicarePeriodsResponse:
    found = await client.pricing.medicare_periods(client.tenant_id)
    return BillingMedicarePeriodsResponse(periods=[BillingMedicarePeriodModel.of(p) for p in found])


@router.post("/medicare/periods", **PRICING)
async def load_billing_medicare_file(
    body: BillingMedicareLoadBody, client: Client
) -> BillingMedicareLoadResponse:
    period, problems = await client.pricing.load_medicare(
        client.tenant_id,
        client.user_id,
        starts_on=body.starts_on,
        part=body.part,
        text=body.text,
        file_name=body.file_name,
        name=body.name,
    )
    return BillingMedicareLoadResponse(
        period=BillingMedicarePeriodModel.of(period), problems=problems[:200]
    )


@router.get("/medicare/rate", **SEE)
async def billing_medicare_rate(
    client: Client,
    code: Annotated[str, Query(min_length=1, max_length=20)],
    state: Annotated[str, Query(min_length=2, max_length=2)],
    zip: Annotated[str, Query(min_length=5, max_length=10)],
    modifiers: Annotated[list[str] | None, Query(max_length=4)] = None,
    day: date | None = None,
) -> BillingMedicareRateResponse:
    found = await client.pricing.medicare_rate(
        client.tenant_id,
        code=code,
        modifiers=modifiers or [],
        state=state,
        zip_code=zip,
        day=day,
    )
    return BillingMedicareRateResponse.of(found)


# ---- share estimates ----------------------------------------------------------------------


class BillingShareStepModel(BaseModel):
    what: str
    cents: int
    detail: str


class BillingLineShareModel(BaseModel):
    """One order line's part of the estimate."""

    code: str
    allowed_cents: int
    deductible_cents: int
    coinsurance_cents: int
    copay_cents: int
    patient_cents: int
    payer_cents: int


class BillingShareEstimateModel(BaseModel):
    id: UUID
    contact_id: UUID
    order_id: UUID | None
    policy_id: UUID | None
    eligibility_result_id: UUID | None
    payer_id: str
    currency: str
    allowed_cents: int
    patient_cents: int | None
    """None when the share is unknown (see `unknown`): never shown as zero."""
    payer_cents: int | None
    unknown: str = ""
    """Why the share has no figure (the `deductible_unknown` switch), or empty."""
    deductible_remaining_cents: int | None
    coinsurance_percent: float | None
    copay_cents: int | None
    out_of_pocket_remaining_cents: int | None
    rule: dict[str, bool | str]
    rule_set_id: UUID | None
    rule_version: int | None
    steps: list[BillingShareStepModel]
    lines: list[BillingQuoteModel]
    line_shares: list[BillingLineShareModel]
    """The estimate split by line, in the lines' order; empty when an amount was given."""
    created_at: datetime

    @classmethod
    def of(cls, estimate: ShareEstimate) -> BillingShareEstimateModel:
        inputs = estimate.inputs
        points = inputs.coinsurance_points
        return cls(
            id=estimate.id,
            contact_id=estimate.contact_id,
            order_id=estimate.order_id,
            policy_id=estimate.policy_id,
            eligibility_result_id=estimate.eligibility_result_id,
            payer_id=estimate.payer_id,
            currency=inputs.currency,
            allowed_cents=inputs.allowed_cents,
            patient_cents=None if estimate.result.unknown else estimate.result.patient_cents,
            payer_cents=None if estimate.result.unknown else estimate.result.payer_cents,
            unknown=estimate.result.unknown,
            deductible_remaining_cents=inputs.deductible_remaining_cents,
            coinsurance_percent=None if points is None else points / 100,
            copay_cents=inputs.copay_cents,
            out_of_pocket_remaining_cents=inputs.out_of_pocket_remaining_cents,
            rule=estimate.rule.body(),
            rule_set_id=estimate.rule.rule_set_id,
            rule_version=estimate.rule.rule_version,
            steps=[
                BillingShareStepModel(what=s.what, cents=s.cents, detail=s.detail)
                for s in estimate.result.steps
            ],
            lines=[BillingQuoteModel.of(q) for q in estimate.lines],
            line_shares=[
                BillingLineShareModel(
                    code=s.code,
                    allowed_cents=s.allowed_cents,
                    deductible_cents=s.deductible_cents,
                    coinsurance_cents=s.coinsurance_cents,
                    copay_cents=s.copay_cents,
                    patient_cents=s.patient_cents,
                    payer_cents=s.payer_cents,
                )
                for s in estimate.line_shares
            ],
            created_at=estimate.created_at,
        )


class BillingShareEstimatesResponse(BaseModel):
    estimates: list[BillingShareEstimateModel]
    """Newest first."""
    total: int


class BillingShareEstimateBody(BaseModel):
    contact_id: UUID
    order_id: UUID | None = None
    """The order whose priced items give the allowed amount."""
    policy_id: UUID | None = None
    eligibility_result_id: UUID | None = None
    """The payer's answer to use; else the newest one for the contact (and the policy)."""
    allowed_cents: int | None = Field(default=None, ge=0, le=10_000_000_000)
    """The allowed amount, when no order is named or to use another amount."""


@router.post("/share-estimates", **PRICING)
async def add_billing_share_estimate(
    body: BillingShareEstimateBody, client: Client
) -> BillingShareEstimateModel:
    estimate = await client.pricing.estimate_share(
        client.tenant_id,
        client.user_id,
        contact_id=body.contact_id,
        order_id=body.order_id,
        eligibility_result_id=body.eligibility_result_id,
        policy_id=body.policy_id,
        allowed_cents=body.allowed_cents,
    )
    return BillingShareEstimateModel.of(estimate)


@router.get("/share-estimates", **SEE)
async def list_billing_share_estimates(
    client: Client,
    contact_id: UUID | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> BillingShareEstimatesResponse:
    found, total = await client.pricing.estimates(
        client.tenant_id, contact_id=contact_id, limit=limit, offset=offset
    )
    return BillingShareEstimatesResponse(
        estimates=[BillingShareEstimateModel.of(e) for e in found], total=total
    )


@router.get("/share-estimates/{estimate_id}", **SEE)
async def get_billing_share_estimate(
    estimate_id: UUID, client: Client
) -> BillingShareEstimateModel:
    return BillingShareEstimateModel.of(
        await client.pricing.estimate(client.tenant_id, estimate_id)
    )
