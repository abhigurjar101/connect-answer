"""Payables over HTTP: vendors, purchase orders and receiving, bills and the match,
approval, payments, credits, the ledger, balances, aging and the settings.

Looking needs `payables.see`; vendors, purchase orders, receiving, entering and matching
bills and recording credits need `payables.change`; approving an order or a bill, taking
a bill that does not match and voiding a bill need `payables.approve`; scheduling and
recording payments and applying credits need `payables.pay`; the settings need
`payables.settings.change`. Every route names the organization in the path, the signed-in
person must belong to it, and a record of another organization is answered as not found.
Money is in the currency's minor unit (cents). No bank detail is ever taken or returned;
`legacy_id` is never returned and nothing is deleted.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.payables.api.dependencies import PayablesClient, get_payables
from connect.modules.payables.api.permissions import APPROVE, CHANGE, PAY, SEE, SETTINGS
from connect.modules.payables.application.ports import (
    BillSort,
    CreditSort,
    PaymentSort,
    PoSort,
    VendorSort,
)
from connect.modules.payables.application.service import (
    AgingRow,
    BillLineDraft,
    PoLineDraft,
    ReceiveDraft,
    VendorBalance,
    VendorDraft,
    VendorItemDraft,
)
from connect.modules.payables.domain.records import (
    Address,
    AddressKind,
    Bill,
    BillPatient,
    BillStatus,
    Credit,
    Gender,
    LedgerKind,
    LedgerRow,
    Payment,
    PaymentMethod,
    PoStatus,
    PurchaseOrder,
    Receipt,
    SentVia,
    Settings,
    StatusMove,
    Vendor,
    VendorItem,
)

router = APIRouter(prefix="/tenants/{tenant_id}/payables", tags=["payables"])

Client = Annotated[PayablesClient, Depends(get_payables)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]
Search = Annotated[str, Query(max_length=80)]
Money = Annotated[int, Field(ge=0, le=10**13)]
Quantity = Annotated[int, Field(ge=1, le=1_000_000)]


class PayablesAddressModel(BaseModel):
    kind: AddressKind = "remit_to"
    line1: str = Field(max_length=120)
    line2: str = Field(default="", max_length=120)
    city: str = Field(default="", max_length=60)
    region: str = Field(default="", max_length=60)
    postal_code: str = Field(default="", max_length=20)
    country: str = Field(default="", max_length=60)


class PayablesVendorModel(BaseModel):
    id: UUID
    name: str
    code: str
    email: str
    phone: str
    addresses: list[PayablesAddressModel]
    terms_days: int
    currency: str
    tax_form_received: bool
    has_remittance_note: bool
    remittance_secret_ref: str
    """The name of the secret-store entry where the bank details are kept, never them."""
    active: bool
    created_at: datetime
    updated_at: datetime
    source: str

    @classmethod
    def of(cls, vendor: Vendor) -> PayablesVendorModel:
        return cls(
            id=vendor.id,
            name=vendor.name,
            code=vendor.code,
            email=vendor.email,
            phone=vendor.phone,
            addresses=[
                PayablesAddressModel(
                    kind=a.kind,
                    line1=a.line1,
                    line2=a.line2,
                    city=a.city,
                    region=a.region,
                    postal_code=a.postal_code,
                    country=a.country,
                )
                for a in vendor.addresses
            ],
            terms_days=vendor.terms_days,
            currency=vendor.currency,
            tax_form_received=vendor.tax_form_received,
            has_remittance_note=bool(vendor.remittance_note),
            remittance_secret_ref=vendor.remittance_secret_ref,
            active=vendor.active,
            created_at=vendor.created_at,
            updated_at=vendor.updated_at,
            source=vendor.source,
        )


class PayablesVendorDetailModel(PayablesVendorModel):
    remittance_note: str
    """How the vendor wants to be paid, in words. Never bank account numbers."""


class PayablesVendorsResponse(BaseModel):
    vendors: list[PayablesVendorModel]
    total: int


class PayablesVendorBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    code: str = Field(default="", max_length=40)
    email: str = Field(default="", max_length=254)
    phone: str = Field(default="", max_length=25)
    addresses: list[PayablesAddressModel] = Field(default_factory=list, max_length=5)
    terms_days: int = Field(default=30, ge=0, le=365)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    tax_form_received: bool = False
    remittance_note: str = Field(default="", max_length=2000)
    remittance_secret_ref: str = Field(default="", max_length=127)
    active: bool = True

    def draft(self) -> VendorDraft:
        return VendorDraft(
            name=self.name,
            code=self.code,
            email=self.email,
            phone=self.phone,
            addresses=tuple(
                Address(
                    kind=a.kind,
                    line1=a.line1,
                    line2=a.line2,
                    city=a.city,
                    region=a.region,
                    postal_code=a.postal_code,
                    country=a.country,
                )
                for a in self.addresses
            ),
            terms_days=self.terms_days,
            currency=self.currency,
            tax_form_received=self.tax_form_received,
            remittance_note=self.remittance_note,
            remittance_secret_ref=self.remittance_secret_ref,
            active=self.active,
        )


class PayablesPoLineModel(BaseModel):
    id: UUID
    line_no: int
    item_id: UUID | None
    description: str
    quantity: int
    unit_cost: int
    amount: int
    received: int
    vendor_part_number: str
    purchase_unit: str
    """What the quantity counts (a case); blank: the item's own unit."""
    units_per: int
    """Stock units in one of the quantity; the cost is per purchase unit."""


class PayablesPoModel(BaseModel):
    id: UUID
    number: str
    vendor_id: UUID
    status: PoStatus
    status_reason: str
    currency: str
    total: int
    expected_on: date | None
    notes: str
    lines: list[PayablesPoLineModel]
    approved_by: UUID | None
    approved_at: datetime | None
    created_by: UUID | None
    sent_via: str | None
    """email, edi, portal or other; None until sent."""
    sent_to: str
    sent_reference: str
    tracking: list[str]
    copied_from: UUID | None
    created_at: datetime
    updated_at: datetime
    source: str

    @classmethod
    def of(cls, po: PurchaseOrder) -> PayablesPoModel:
        return cls(
            id=po.id,
            number=po.number,
            vendor_id=po.vendor_id,
            status=po.status,
            status_reason=po.status_reason,
            currency=po.currency,
            total=po.total,
            expected_on=po.expected_on,
            notes=po.notes,
            lines=[
                PayablesPoLineModel(
                    id=line.id,
                    line_no=line.line_no,
                    item_id=line.item_id,
                    description=line.description,
                    quantity=line.quantity,
                    unit_cost=line.unit_cost,
                    amount=line.amount,
                    received=line.received,
                    vendor_part_number=line.vendor_part_number,
                    purchase_unit=line.purchase_unit,
                    units_per=line.units_per,
                )
                for line in po.lines
            ],
            approved_by=po.approved_by,
            approved_at=po.approved_at,
            created_by=po.created_by,
            sent_via=po.sent_via,
            sent_to=po.sent_to,
            sent_reference=po.sent_reference,
            tracking=list(po.tracking),
            copied_from=po.copied_from,
            created_at=po.created_at,
            updated_at=po.updated_at,
            source=po.source,
        )


class PayablesPosResponse(BaseModel):
    purchase_orders: list[PayablesPoModel]
    total: int


class PayablesPoLineBody(BaseModel):
    quantity: Quantity
    """In purchase units."""
    unit_cost: Money
    """Per purchase unit."""
    item_id: UUID | None = None
    description: str = Field(default="", max_length=200)
    units_per: int | None = Field(default=None, ge=1, le=100000)
    """Stock units in one purchase unit; None: the vendor's catalog, else the item's own."""
    purchase_unit: str | None = Field(default=None, max_length=20)


class PayablesPoBody(BaseModel):
    vendor_id: UUID
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    expected_on: date | None = None
    notes: str = Field(default="", max_length=1000)
    lines: list[PayablesPoLineBody] = Field(min_length=1, max_length=200)


class PayablesPoChangeBody(BaseModel):
    expected_on: date | None = None
    notes: str = Field(default="", max_length=1000)
    lines: list[PayablesPoLineBody] = Field(min_length=1, max_length=200)


class PayablesPoMoveBody(BaseModel):
    to: Literal["sent", "closed", "cancelled"]
    reason: str = Field(default="", max_length=500)


class PayablesPoSendBody(BaseModel):
    via: SentVia
    """email, edi or portal go through the vendor ordering connection; other is a person
    saying they sent it (phone, paper)."""
    to: str = Field(default="", max_length=254)
    """For email, the address (the vendor's by default); else where it went."""
    reference: str = Field(default="", max_length=120)


class PayablesPoTrackingBody(BaseModel):
    numbers: list[str] = Field(default_factory=list[str], max_length=20)


class PayablesOnOrderModel(BaseModel):
    item_id: UUID
    on_order: int


class PayablesVendorItemModel(BaseModel):
    id: UUID
    vendor_id: UUID
    item_id: UUID
    vendor_part_number: str
    unit_cost: int
    currency: str
    minimum_order: int
    preferred: bool
    active: bool
    notes: str
    purchase_unit: str
    units_per_purchase: int | None
    """Stock units in one purchase unit from this vendor; None: the item's own."""
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, item: VendorItem) -> PayablesVendorItemModel:
        return cls(
            id=item.id,
            vendor_id=item.vendor_id,
            item_id=item.item_id,
            vendor_part_number=item.vendor_part_number,
            unit_cost=item.unit_cost,
            currency=item.currency,
            minimum_order=item.minimum_order,
            preferred=item.preferred,
            active=item.active,
            notes=item.notes,
            purchase_unit=item.purchase_unit,
            units_per_purchase=item.units_per_purchase,
            created_at=item.created_at,
            updated_at=item.updated_at,
        )


class PayablesVendorItemsResponse(BaseModel):
    vendor_items: list[PayablesVendorItemModel]
    """The preferred first, then by the vendor's part number."""


class PayablesVendorItemBody(BaseModel):
    item_id: UUID
    unit_cost: Money
    currency: str = Field(default="", max_length=3)
    """Empty: the vendor's currency."""
    vendor_part_number: str = Field(default="", max_length=60)
    minimum_order: Quantity = 1
    preferred: bool = False
    active: bool = True
    notes: str = Field(default="", max_length=500)
    purchase_unit: str = Field(default="", max_length=20)
    units_per_purchase: int | None = Field(default=None, ge=1, le=100000)
    """None: the item's own purchase unit."""

    def draft(self) -> VendorItemDraft:
        return VendorItemDraft(
            item_id=self.item_id,
            unit_cost=self.unit_cost,
            currency=self.currency,
            vendor_part_number=self.vendor_part_number,
            minimum_order=self.minimum_order,
            preferred=self.preferred,
            active=self.active,
            notes=self.notes,
            purchase_unit=self.purchase_unit,
            units_per_purchase=self.units_per_purchase,
        )


class PayablesMoveModel(BaseModel):
    from_status: str | None
    to_status: str
    at: datetime
    origin: str
    by_user: UUID | None
    reason: str

    @classmethod
    def of(cls, move: StatusMove) -> PayablesMoveModel:
        return cls(
            from_status=move.from_status,
            to_status=move.to_status,
            at=move.at,
            origin=move.origin,
            by_user=move.by_user,
            reason=move.reason,
        )


class PayablesReceiveLineBody(BaseModel):
    po_line_id: UUID
    quantity: Quantity
    lot: str = Field(default="", max_length=60)
    expires_on: date | None = None
    serials: list[str] = Field(default_factory=list, max_length=500)


class PayablesReceiveBody(BaseModel):
    key: str = Field(min_length=8, max_length=100)
    """The same key twice gives back the first receipt and changes nothing."""
    location_id: UUID | None = None
    """Where the stock was put; needed when a line is an inventory item."""
    received_on: date | None = None
    lines: list[PayablesReceiveLineBody] = Field(min_length=1, max_length=200)


class PayablesReceiptLineModel(BaseModel):
    po_line_id: UUID
    quantity: int
    lot: str
    expires_on: date | None
    movement_ids: list[UUID]


class PayablesReceiptModel(BaseModel):
    id: UUID
    po_id: UUID
    received_on: date
    location_id: UUID | None
    by_user: UUID | None
    created_at: datetime
    lines: list[PayablesReceiptLineModel]

    @classmethod
    def of(cls, receipt: Receipt) -> PayablesReceiptModel:
        return cls(
            id=receipt.id,
            po_id=receipt.po_id,
            received_on=receipt.received_on,
            location_id=receipt.location_id,
            by_user=receipt.by_user,
            created_at=receipt.created_at,
            lines=[
                PayablesReceiptLineModel(
                    po_line_id=line.po_line_id,
                    quantity=line.quantity,
                    lot=line.lot,
                    expires_on=line.expires_on,
                    movement_ids=list(line.movement_ids),
                )
                for line in receipt.lines
            ],
        )


class PayablesBillLineModel(BaseModel):
    id: UUID
    line_no: int
    po_line_id: UUID | None
    description: str
    quantity: int
    unit_cost: int
    amount: int
    modifiers: list[str] = Field(default_factory=list)
    """Billing modifiers, as the invoice gives them."""


class PayablesBillPatientModel(BaseModel):
    """Whom an outside provider's invoice is for, as typed from it."""

    first_name: str = Field(default="", max_length=100)
    last_name: str = Field(default="", max_length=100)
    gender: Gender = ""
    dob: date | None = None
    policy_number: str = Field(default="", max_length=60)

    @classmethod
    def of(cls, patient: BillPatient | None) -> PayablesBillPatientModel | None:
        if patient is None:
            return None
        return cls(
            first_name=patient.first_name,
            last_name=patient.last_name,
            gender=patient.gender,
            dob=patient.dob,
            policy_number=patient.policy_number,
        )

    def patient(self) -> BillPatient:
        return BillPatient(
            first_name=self.first_name,
            last_name=self.last_name,
            gender=self.gender,
            dob=self.dob,
            policy_number=self.policy_number,
        )


class PayablesBillModel(BaseModel):
    id: UUID
    vendor_id: UUID
    invoice_number: str
    bill_date: date
    due_date: date
    currency: str
    total: int
    """What is owed: the lines less the adjustments."""
    gross: int
    """What the lines add up to."""
    adjusted: int
    """What adjustments by reason took off."""
    status: BillStatus
    status_reason: str
    po_id: UUID | None
    notes: str
    issues: list[str]
    """What the last match found wrong."""
    scheduled_on: date | None
    entered_by: UUID | None
    approved_by: UUID | None
    approved_at: datetime | None
    lines: list[PayablesBillLineModel]
    created_at: datetime
    updated_at: datetime
    source: str
    patient: PayablesBillPatientModel | None = None
    """Whom an outside provider's invoice is for, as typed from it."""

    @classmethod
    def of(cls, bill: Bill) -> PayablesBillModel:
        return cls(
            id=bill.id,
            vendor_id=bill.vendor_id,
            invoice_number=bill.invoice_number,
            bill_date=bill.bill_date,
            due_date=bill.due_date,
            currency=bill.currency,
            total=bill.total,
            gross=bill.gross,
            adjusted=bill.adjusted,
            status=bill.status,
            status_reason=bill.status_reason,
            po_id=bill.po_id,
            notes=bill.notes,
            issues=list(bill.issues),
            scheduled_on=bill.scheduled_on,
            entered_by=bill.entered_by,
            approved_by=bill.approved_by,
            approved_at=bill.approved_at,
            lines=[
                PayablesBillLineModel(
                    id=line.id,
                    line_no=line.line_no,
                    po_line_id=line.po_line_id,
                    description=line.description,
                    quantity=line.quantity,
                    unit_cost=line.unit_cost,
                    amount=line.amount,
                    modifiers=list(line.modifiers),
                )
                for line in bill.lines
            ],
            created_at=bill.created_at,
            updated_at=bill.updated_at,
            source=bill.source,
            patient=PayablesBillPatientModel.of(bill.patient),
        )


class PayablesBillsResponse(BaseModel):
    bills: list[PayablesBillModel]
    total: int


class PayablesBillLineBody(BaseModel):
    quantity: Quantity
    unit_cost: Money
    description: str = Field(default="", max_length=200)
    po_line_id: UUID | None = None
    modifiers: list[Annotated[str, Field(max_length=2)]] = Field(default_factory=list, max_length=4)
    """Billing modifiers, two letters or digits each."""


class PayablesBillBody(BaseModel):
    vendor_id: UUID
    invoice_number: str = Field(min_length=1, max_length=60)
    bill_date: date
    due_date: date | None = None
    """The bill date plus the vendor's terms when left out."""
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    po_id: UUID | None = None
    notes: str = Field(default="", max_length=1000)
    lines: list[PayablesBillLineBody] = Field(min_length=1, max_length=200)
    patient: PayablesBillPatientModel | None = None
    """Whom an outside provider's invoice is for, as typed from it."""


class PayablesReasonBody(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class PayablesScheduleBody(BaseModel):
    pay_on: date


class PayablesBalanceModel(BaseModel):
    balance: int


class PayablesPaymentLineBody(BaseModel):
    bill_id: UUID
    amount: Annotated[int, Field(ge=1, le=10**13)]


class PayablesPaymentBody(BaseModel):
    vendor_id: UUID
    paid_on: date
    method: PaymentMethod
    reference: str = Field(default="", max_length=125)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    lines: list[PayablesPaymentLineBody] = Field(min_length=1, max_length=200)
    comments: str = Field(default="", max_length=1000)


class PayablesPaymentLineModel(BaseModel):
    bill_id: UUID
    amount: int


class PayablesPaymentModel(BaseModel):
    id: UUID
    vendor_id: UUID
    paid_on: date
    method: PaymentMethod
    reference: str
    currency: str
    total: int
    lines: list[PayablesPaymentLineModel]
    comments: str = ""
    recorded_by: UUID | None
    voided_at: datetime | None
    void_reason: str
    created_at: datetime
    source: str

    @classmethod
    def of(cls, payment: Payment) -> PayablesPaymentModel:
        return cls(
            id=payment.id,
            vendor_id=payment.vendor_id,
            paid_on=payment.paid_on,
            method=payment.method,
            reference=payment.reference,
            currency=payment.currency,
            total=payment.total,
            lines=[
                PayablesPaymentLineModel(bill_id=x.bill_id, amount=x.amount) for x in payment.lines
            ],
            comments=payment.comments,
            recorded_by=payment.recorded_by,
            voided_at=payment.voided_at,
            void_reason=payment.void_reason,
            created_at=payment.created_at,
            source=payment.source,
        )


class PayablesPaymentsResponse(BaseModel):
    payments: list[PayablesPaymentModel]
    total: int


class PayablesCreditBody(BaseModel):
    vendor_id: UUID
    number: str = Field(min_length=1, max_length=60)
    credit_date: date
    amount: Annotated[int, Field(ge=1, le=10**13)]
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    reason: str = Field(default="", max_length=500)


class PayablesApplyBody(BaseModel):
    bill_id: UUID
    amount: Annotated[int, Field(ge=1, le=10**13)]


class PayablesCreditModel(BaseModel):
    id: UUID
    vendor_id: UUID
    number: str
    credit_date: date
    currency: str
    amount: int
    left: int
    """What is left of the credit to apply."""
    reason: str
    recorded_by: UUID | None
    created_at: datetime
    source: str

    @classmethod
    def of(cls, credit: Credit, left: int) -> PayablesCreditModel:
        return cls(
            id=credit.id,
            vendor_id=credit.vendor_id,
            number=credit.number,
            credit_date=credit.credit_date,
            currency=credit.currency,
            amount=credit.amount,
            left=left,
            reason=credit.reason,
            recorded_by=credit.recorded_by,
            created_at=credit.created_at,
            source=credit.source,
        )


class PayablesCreditsResponse(BaseModel):
    credits: list[PayablesCreditModel]
    total: int


class PayablesLedgerRowModel(BaseModel):
    id: UUID
    posting_id: UUID
    at: datetime
    kind: LedgerKind
    vendor_id: UUID
    amount: int
    """Positive is owed to the vendor."""
    currency: str
    bill_id: UUID | None
    payment_id: UUID | None
    credit_id: UUID | None
    reverses_id: UUID | None
    note: str
    by_user: UUID | None

    @classmethod
    def of(cls, row: LedgerRow) -> PayablesLedgerRowModel:
        return cls(
            id=row.id,
            posting_id=row.posting_id,
            at=row.at,
            kind=row.kind,
            vendor_id=row.vendor_id,
            amount=row.amount,
            currency=row.currency,
            bill_id=row.bill_id,
            payment_id=row.payment_id,
            credit_id=row.credit_id,
            reverses_id=row.reverses_id,
            note=row.note,
            by_user=row.by_user,
        )


class PayablesLedgerResponse(BaseModel):
    rows: list[PayablesLedgerRowModel]
    total: int


class PayablesBucketsModel(BaseModel):
    current: int
    days_1_30: int
    days_31_60: int
    days_61_90: int
    days_over_90: int


class PayablesVendorBalanceModel(BaseModel):
    vendor_id: UUID
    owed: int
    unapplied_credits: int
    buckets: PayablesBucketsModel

    @classmethod
    def of(cls, found: VendorBalance) -> PayablesVendorBalanceModel:
        return cls(
            vendor_id=found.vendor_id,
            owed=found.owed,
            unapplied_credits=found.unapplied_credits,
            buckets=PayablesBucketsModel(**found.buckets),
        )


class PayablesAgingRowModel(BaseModel):
    vendor_id: UUID
    vendor_name: str
    buckets: PayablesBucketsModel
    total: int
    unapplied_credits: int

    @classmethod
    def of(cls, row: AgingRow) -> PayablesAgingRowModel:
        return cls(
            vendor_id=row.vendor.id,
            vendor_name=row.vendor.name,
            buckets=PayablesBucketsModel(**row.buckets),
            total=row.total,
            unapplied_credits=row.unapplied_credits,
        )


class PayablesAgingResponse(BaseModel):
    as_of: date
    rows: list[PayablesAgingRowModel]
    total: int


class PayablesSettingsModel(BaseModel):
    currency: str
    approval_limits: dict[str, int | None]
    """The most each role may approve, in minor units; null is no limit; a role not named
    approves nothing."""
    same_person_limit: int
    """Above this a bill is approved by someone other than the person who entered it."""
    quantity_tolerance_percent: int
    price_tolerance_percent: int
    price_tolerance_amount: int
    alerts: bool

    @classmethod
    def of(cls, settings: Settings) -> PayablesSettingsModel:
        return cls(
            currency=settings.currency,
            approval_limits=dict(settings.approval_limits),
            same_person_limit=settings.same_person_limit,
            quantity_tolerance_percent=settings.quantity_tolerance_percent,
            price_tolerance_percent=settings.price_tolerance_percent,
            price_tolerance_amount=settings.price_tolerance_amount,
            alerts=settings.alerts,
        )


class PayablesSettingsBody(BaseModel):
    currency: str = Field(default="USD", min_length=3, max_length=3)
    approval_limits: dict[str, Annotated[int, Field(ge=0, le=10**13)] | None] = Field(
        default_factory=lambda: {"owner": None, "admin": None}, max_length=20
    )
    same_person_limit: Money = 0
    quantity_tolerance_percent: int = Field(default=0, ge=0, le=100)
    price_tolerance_percent: int = Field(default=0, ge=0, le=100)
    price_tolerance_amount: Money = 0
    alerts: bool = True


# ---- vendors ----------------------------------------------------------------------------


@router.get("/vendors", **SEE)
async def list_payables_vendors(
    client: Client,
    q: Search = "",
    active: bool | None = None,
    created_from: date | None = None,
    created_to: date | None = None,
    sort: VendorSort = "name",
    limit: Limit = 50,
    offset: Offset = 0,
) -> PayablesVendorsResponse:
    """`q` matches the name, code or email; `active` is the status filter."""
    found, total = await client.payables.vendors(
        client.tenant_id,
        q=q,
        active=active,
        created_from=created_from,
        created_to=created_to,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return PayablesVendorsResponse(vendors=[PayablesVendorModel.of(v) for v in found], total=total)


def _detail(vendor: Vendor) -> PayablesVendorDetailModel:
    return PayablesVendorDetailModel(
        **PayablesVendorModel.of(vendor).model_dump(), remittance_note=vendor.remittance_note
    )


@router.post("/vendors", **CHANGE)
async def add_payables_vendor(
    body: PayablesVendorBody, client: Client
) -> PayablesVendorDetailModel:
    return _detail(await client.payables.add_vendor(client.tenant_id, client.user_id, body.draft()))


@router.get("/vendors/{vendor_id}", **SEE)
async def get_payables_vendor(vendor_id: UUID, client: Client) -> PayablesVendorDetailModel:
    return _detail(await client.payables.vendor(client.tenant_id, vendor_id))


@router.put("/vendors/{vendor_id}", **CHANGE)
async def change_payables_vendor(
    vendor_id: UUID, body: PayablesVendorBody, client: Client
) -> PayablesVendorDetailModel:
    """A vendor is never deleted: `active` false switches it off."""
    return _detail(
        await client.payables.change_vendor(
            client.tenant_id, vendor_id, body.draft(), by=client.user_id
        )
    )


@router.get("/vendors/{vendor_id}/history", **SEE)
async def list_payables_vendor_history(vendor_id: UUID, client: Client) -> list[PayablesMoveModel]:
    """The vendor's audit: added, which details changed (never their values), switched off
    or on, with who and when."""
    found = await client.payables.history(client.tenant_id, "vendor", vendor_id)
    return [PayablesMoveModel.of(m) for m in found]


@router.get("/vendors/{vendor_id}/balance", **SEE)
async def get_payables_vendor_balance(
    vendor_id: UUID, client: Client, as_of: date | None = None
) -> PayablesVendorBalanceModel:
    return PayablesVendorBalanceModel.of(
        await client.payables.balance(client.tenant_id, vendor_id, as_of)
    )


# ---- purchase orders --------------------------------------------------------------------


def _po_lines(lines: list[PayablesPoLineBody]) -> list[PoLineDraft]:
    return [
        PoLineDraft(
            quantity=x.quantity,
            unit_cost=x.unit_cost,
            item_id=x.item_id,
            description=x.description,
            units_per=x.units_per,
            purchase_unit=x.purchase_unit,
        )
        for x in lines
    ]


@router.get("/purchase-orders", **SEE)
async def list_payables_purchase_orders(
    client: Client,
    q: Search = "",
    status: Annotated[list[PoStatus] | None, Query()] = None,
    vendor_id: UUID | None = None,
    created_from: date | None = None,
    created_to: date | None = None,
    sort: PoSort = "-created_at",
    limit: Limit = 50,
    offset: Offset = 0,
    item_id: UUID | None = None,
) -> PayablesPosResponse:
    """`q` matches the number or the notes; `item_id` gives an item's purchase history."""
    found, total = await client.payables.pos(
        client.tenant_id,
        q=q,
        statuses=status or (),
        vendor_id=vendor_id,
        created_from=created_from,
        created_to=created_to,
        sort=sort,
        limit=limit,
        offset=offset,
        item_id=item_id,
    )
    return PayablesPosResponse(purchase_orders=[PayablesPoModel.of(p) for p in found], total=total)


@router.get("/on-order", **SEE)
async def list_payables_on_order(
    client: Client, item_id: Annotated[list[UUID] | None, Query(max_length=200)] = None
) -> list[PayablesOnOrderModel]:
    """Of each item named: ordered on approved, sent or partly received orders, less what
    was received."""
    found = await client.payables.on_order(client.tenant_id, item_id or [])
    return [PayablesOnOrderModel(item_id=k, on_order=v) for k, v in found.items()]


@router.get("/vendor-items", **SEE)
async def list_payables_vendor_items(
    client: Client,
    vendor_id: UUID | None = None,
    item_id: UUID | None = None,
    active_only: bool = False,
) -> PayablesVendorItemsResponse:
    """A vendor's catalog, or the vendors that sell an item."""
    found = await client.payables.vendor_items(
        client.tenant_id, vendor_id=vendor_id, item_id=item_id, active_only=active_only
    )
    return PayablesVendorItemsResponse(vendor_items=[PayablesVendorItemModel.of(v) for v in found])


@router.post("/vendors/{vendor_id}/items", **CHANGE)
async def add_payables_vendor_item(
    vendor_id: UUID, body: PayablesVendorItemBody, client: Client
) -> PayablesVendorItemModel:
    found = await client.payables.add_vendor_item(
        client.tenant_id, client.user_id, vendor_id, body.draft()
    )
    return PayablesVendorItemModel.of(found)


@router.put("/vendor-items/{vendor_item_id}", **CHANGE)
async def change_payables_vendor_item(
    vendor_item_id: UUID, body: PayablesVendorItemBody, client: Client
) -> PayablesVendorItemModel:
    found = await client.payables.change_vendor_item(client.tenant_id, vendor_item_id, body.draft())
    return PayablesVendorItemModel.of(found)


@router.post("/purchase-orders", **CHANGE)
async def add_payables_purchase_order(body: PayablesPoBody, client: Client) -> PayablesPoModel:
    return PayablesPoModel.of(
        await client.payables.add_po(
            client.tenant_id,
            client.user_id,
            vendor_id=body.vendor_id,
            lines=_po_lines(body.lines),
            currency=body.currency,
            expected_on=body.expected_on,
            notes=body.notes,
        )
    )


@router.get("/purchase-orders/{po_id}", **SEE)
async def get_payables_purchase_order(po_id: UUID, client: Client) -> PayablesPoModel:
    return PayablesPoModel.of(await client.payables.po(client.tenant_id, po_id))


@router.put("/purchase-orders/{po_id}", **CHANGE)
async def change_payables_purchase_order(
    po_id: UUID, body: PayablesPoChangeBody, client: Client
) -> PayablesPoModel:
    """Only while a draft."""
    return PayablesPoModel.of(
        await client.payables.change_po(
            client.tenant_id,
            po_id,
            lines=_po_lines(body.lines),
            expected_on=body.expected_on,
            notes=body.notes,
        )
    )


@router.post("/purchase-orders/{po_id}/approve", **APPROVE)
async def approve_payables_purchase_order(po_id: UUID, client: Client) -> PayablesPoModel:
    """Approve a draft order within the role's limit. An order above it is refused with 409
    `approval_refused`, never as a missing permission."""
    return PayablesPoModel.of(
        await client.payables.approve_po(client.tenant_id, client.user_id, po_id)
    )


@router.post("/purchase-orders/{po_id}/status", **CHANGE)
async def move_payables_purchase_order(
    po_id: UUID, body: PayablesPoMoveBody, client: Client
) -> PayablesPoModel:
    """Sent (it went to the vendor by whatever means), closed or cancelled."""
    return PayablesPoModel.of(
        await client.payables.move_po(client.tenant_id, client.user_id, po_id, body.to, body.reason)
    )


@router.post("/purchase-orders/{po_id}/send", **CHANGE)
async def send_payables_purchase_order(
    po_id: UUID, body: PayablesPoSendBody, client: Client
) -> PayablesPoModel:
    """Send an approved order to its vendor; it becomes sent. Sending twice sends once."""
    return PayablesPoModel.of(
        await client.payables.send_po(
            client.tenant_id,
            client.user_id,
            po_id,
            via=body.via,
            to=body.to,
            reference=body.reference,
        )
    )


@router.post("/purchase-orders/{po_id}/copy", **CHANGE)
async def copy_payables_purchase_order(po_id: UUID, client: Client) -> PayablesPoModel:
    """Order again: a new draft with the same vendor and lines."""
    return PayablesPoModel.of(
        await client.payables.copy_po(client.tenant_id, client.user_id, po_id)
    )


@router.put("/purchase-orders/{po_id}/tracking", **CHANGE)
async def set_payables_purchase_order_tracking(
    po_id: UUID, body: PayablesPoTrackingBody, client: Client
) -> PayablesPoModel:
    return PayablesPoModel.of(
        await client.payables.set_tracking(client.tenant_id, po_id, body.numbers)
    )


@router.get("/purchase-orders/{po_id}/history", **SEE)
async def list_payables_purchase_order_history(
    po_id: UUID, client: Client
) -> list[PayablesMoveModel]:
    found = await client.payables.history(client.tenant_id, "purchase_order", po_id)
    return [PayablesMoveModel.of(m) for m in found]


@router.get("/purchase-orders/{po_id}/receipts", **SEE)
async def list_payables_receipts(po_id: UUID, client: Client) -> list[PayablesReceiptModel]:
    found = await client.payables.receipts(client.tenant_id, po_id)
    return [PayablesReceiptModel.of(r) for r in found]


@router.post("/purchase-orders/{po_id}/receipts", **CHANGE)
async def add_payables_receipt(
    po_id: UUID, body: PayablesReceiveBody, client: Client
) -> PayablesReceiptModel:
    """Stock lines come into inventory through its own service, once per key."""
    return PayablesReceiptModel.of(
        await client.payables.receive(
            client.tenant_id,
            client.user_id,
            po_id,
            key=body.key,
            location_id=body.location_id,
            received_on=body.received_on,
            lines=[
                ReceiveDraft(
                    po_line_id=x.po_line_id,
                    quantity=x.quantity,
                    lot=x.lot,
                    expires_on=x.expires_on,
                    serials=tuple(x.serials),
                )
                for x in body.lines
            ],
        )
    )


# ---- bills ------------------------------------------------------------------------------


@router.get("/bills", **SEE)
async def list_payables_bills(
    client: Client,
    q: Search = "",
    status: Annotated[list[BillStatus] | None, Query()] = None,
    vendor_id: UUID | None = None,
    po_id: UUID | None = None,
    bill_from: date | None = None,
    bill_to: date | None = None,
    due_from: date | None = None,
    due_to: date | None = None,
    sort: BillSort = "-bill_date",
    limit: Limit = 50,
    offset: Offset = 0,
) -> PayablesBillsResponse:
    """`q` matches the vendor's bill number or the notes."""
    found, total = await client.payables.bills(
        client.tenant_id,
        q=q,
        statuses=status or (),
        vendor_id=vendor_id,
        po_id=po_id,
        bill_from=bill_from,
        bill_to=bill_to,
        due_from=due_from,
        due_to=due_to,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return PayablesBillsResponse(bills=[PayablesBillModel.of(b) for b in found], total=total)


@router.post("/bills", **CHANGE)
async def add_payables_bill(body: PayablesBillBody, client: Client) -> PayablesBillModel:
    return PayablesBillModel.of(
        await client.payables.enter_bill(
            client.tenant_id,
            client.user_id,
            vendor_id=body.vendor_id,
            invoice_number=body.invoice_number,
            bill_date=body.bill_date,
            due_date=body.due_date,
            currency=body.currency,
            po_id=body.po_id,
            notes=body.notes,
            lines=[
                BillLineDraft(
                    quantity=x.quantity,
                    unit_cost=x.unit_cost,
                    description=x.description,
                    po_line_id=x.po_line_id,
                    modifiers=tuple(x.modifiers),
                )
                for x in body.lines
            ],
            patient=body.patient.patient() if body.patient else None,
        )
    )


@router.get("/bills/{bill_id}", **SEE)
async def get_payables_bill(bill_id: UUID, client: Client) -> PayablesBillModel:
    return PayablesBillModel.of(await client.payables.bill(client.tenant_id, bill_id))


@router.get("/bills/{bill_id}/balance", **SEE)
async def get_payables_bill_balance(bill_id: UUID, client: Client) -> PayablesBalanceModel:
    return PayablesBalanceModel(
        balance=await client.payables.bill_balance(client.tenant_id, bill_id)
    )


@router.get("/bills/{bill_id}/history", **SEE)
async def list_payables_bill_history(bill_id: UUID, client: Client) -> list[PayablesMoveModel]:
    found = await client.payables.history(client.tenant_id, "bill", bill_id)
    return [PayablesMoveModel.of(m) for m in found]


@router.post("/bills/{bill_id}/match", **CHANGE)
async def match_payables_bill(bill_id: UUID, client: Client) -> PayablesBillModel:
    """The three-way match; what is wrong is kept on the bill and raised once."""
    return PayablesBillModel.of(
        await client.payables.match_bill(client.tenant_id, client.user_id, bill_id)
    )


@router.post("/bills/{bill_id}/accept", **APPROVE)
async def accept_payables_bill(
    bill_id: UUID, body: PayablesReasonBody, client: Client
) -> PayablesBillModel:
    """Take a bill that does not match, or names no purchase order, as it is."""
    return PayablesBillModel.of(
        await client.payables.accept_bill(client.tenant_id, client.user_id, bill_id, body.reason)
    )


@router.post("/bills/{bill_id}/approve", **APPROVE)
async def approve_payables_bill(bill_id: UUID, client: Client) -> PayablesBillModel:
    """Approve a matched bill. The person who entered it (above the settings' amount), or an
    amount above the role's limit, is refused with 409 `approval_refused`."""
    return PayablesBillModel.of(
        await client.payables.approve_bill(client.tenant_id, client.user_id, bill_id)
    )


@router.post("/bills/{bill_id}/schedule", **PAY)
async def schedule_payables_bill(
    bill_id: UUID, body: PayablesScheduleBody, client: Client
) -> PayablesBillModel:
    return PayablesBillModel.of(
        await client.payables.schedule_bill(client.tenant_id, client.user_id, bill_id, body.pay_on)
    )


@router.post("/bills/{bill_id}/void", **APPROVE)
async def void_payables_bill(
    bill_id: UUID, body: PayablesReasonBody, client: Client
) -> PayablesBillModel:
    return PayablesBillModel.of(
        await client.payables.void_bill(client.tenant_id, client.user_id, bill_id, body.reason)
    )


# ---- payments and credits ---------------------------------------------------------------


@router.get("/payments", **SEE)
async def list_payables_payments(
    client: Client,
    q: Search = "",
    method: Annotated[list[PaymentMethod] | None, Query()] = None,
    vendor_id: UUID | None = None,
    paid_from: date | None = None,
    paid_to: date | None = None,
    voided: bool | None = None,
    sort: PaymentSort = "-paid_on",
    limit: Limit = 50,
    offset: Offset = 0,
) -> PayablesPaymentsResponse:
    """`q` matches the reference; `voided` is the status filter."""
    found, total = await client.payables.payments(
        client.tenant_id,
        q=q,
        methods=method or (),
        vendor_id=vendor_id,
        paid_from=paid_from,
        paid_to=paid_to,
        voided=voided,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return PayablesPaymentsResponse(
        payments=[PayablesPaymentModel.of(p) for p in found], total=total
    )


@router.post("/payments", **PAY)
async def add_payables_payment(body: PayablesPaymentBody, client: Client) -> PayablesPaymentModel:
    """What a person paid outside this system. Nothing is sent to a bank."""
    return PayablesPaymentModel.of(
        await client.payables.record_payment(
            client.tenant_id,
            client.user_id,
            vendor_id=body.vendor_id,
            paid_on=body.paid_on,
            method=body.method,
            reference=body.reference,
            currency=body.currency,
            lines=[(x.bill_id, x.amount) for x in body.lines],
            comments=body.comments,
        )
    )


@router.get("/payments/{payment_id}", **SEE)
async def get_payables_payment(payment_id: UUID, client: Client) -> PayablesPaymentModel:
    return PayablesPaymentModel.of(await client.payables.payment(client.tenant_id, payment_id))


@router.post("/payments/{payment_id}/void", **PAY)
async def void_payables_payment(
    payment_id: UUID, body: PayablesReasonBody, client: Client
) -> PayablesPaymentModel:
    return PayablesPaymentModel.of(
        await client.payables.void_payment(
            client.tenant_id, client.user_id, payment_id, body.reason
        )
    )


@router.get("/credits", **SEE)
async def list_payables_credits(
    client: Client,
    q: Search = "",
    vendor_id: UUID | None = None,
    credit_from: date | None = None,
    credit_to: date | None = None,
    sort: CreditSort = "-credit_date",
    limit: Limit = 50,
    offset: Offset = 0,
) -> PayablesCreditsResponse:
    """`q` matches the number or the reason."""
    found, total = await client.payables.credits(
        client.tenant_id,
        q=q,
        vendor_id=vendor_id,
        credit_from=credit_from,
        credit_to=credit_to,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return PayablesCreditsResponse(
        credits=[PayablesCreditModel.of(c, left) for c, left in found], total=total
    )


@router.post("/credits", **CHANGE)
async def add_payables_credit(body: PayablesCreditBody, client: Client) -> PayablesCreditModel:
    credit = await client.payables.record_credit(
        client.tenant_id,
        client.user_id,
        vendor_id=body.vendor_id,
        number=body.number,
        credit_date=body.credit_date,
        amount=body.amount,
        currency=body.currency,
        reason=body.reason,
    )
    return PayablesCreditModel.of(credit, credit.amount)


@router.post("/credits/{credit_id}/apply", **PAY)
async def apply_payables_credit(
    credit_id: UUID, body: PayablesApplyBody, client: Client
) -> PayablesBillModel:
    return PayablesBillModel.of(
        await client.payables.apply_credit(
            client.tenant_id, client.user_id, credit_id, body.bill_id, body.amount
        )
    )


# ---- ledger, aging and settings ---------------------------------------------------------


@router.get("/ledger", **SEE)
async def list_payables_ledger(
    client: Client,
    vendor_id: UUID | None = None,
    bill_id: UUID | None = None,
    kind: Annotated[list[LedgerKind] | None, Query()] = None,
    at_from: date | None = None,
    at_to: date | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> PayablesLedgerResponse:
    """Oldest first."""
    found, total = await client.payables.ledger(
        client.tenant_id,
        vendor_id=vendor_id,
        bill_id=bill_id,
        kinds=kind or (),
        at_from=at_from,
        at_to=at_to,
        limit=limit,
        offset=offset,
    )
    return PayablesLedgerResponse(rows=[PayablesLedgerRowModel.of(r) for r in found], total=total)


@router.get("/aging", **SEE)
async def list_payables_aging(
    client: Client,
    as_of: date | None = None,
    sort: Literal["total", "-total"] = "-total",
    limit: Limit = 50,
    offset: Offset = 0,
) -> PayablesAgingResponse:
    """Each vendor with something open, by days past due."""
    day = as_of or client.payables.today()
    found, total = await client.payables.aging(
        client.tenant_id, as_of=day, descending=sort.startswith("-"), limit=limit, offset=offset
    )
    return PayablesAgingResponse(
        as_of=day, rows=[PayablesAgingRowModel.of(r) for r in found], total=total
    )


@router.get("/settings", **SEE)
async def get_payables_settings(client: Client) -> PayablesSettingsModel:
    return PayablesSettingsModel.of(await client.payables.settings(client.tenant_id))


@router.put("/settings", **SETTINGS)
async def put_payables_settings(
    body: PayablesSettingsBody, client: Client
) -> PayablesSettingsModel:
    saved = await client.payables.save_settings(
        client.tenant_id,
        client.user_id,
        Settings(
            tenant_id=client.tenant_id,
            currency=body.currency,
            approval_limits=dict(body.approval_limits),
            same_person_limit=body.same_person_limit,
            quantity_tolerance_percent=body.quantity_tolerance_percent,
            price_tolerance_percent=body.price_tolerance_percent,
            price_tolerance_amount=body.price_tolerance_amount,
            alerts=body.alerts,
        ),
    )
    return PayablesSettingsModel.of(saved)
