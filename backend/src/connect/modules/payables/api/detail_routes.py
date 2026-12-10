"""Payables over HTTP, the old Inventory screens' extra fields: a vendor's details (company
type, website, contact name, fax), a purchase order's details (branch, shipping terms and
cost, ship-to warehouse, billing address, returned and cancelled quantities, each tracking
number's carrier and note), their change history, and notes on purchase orders and
purchases.

Looking needs `payables.see`; changing and adding notes need `payables.change`. Every
route names the organization; a record of another organization is not found.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.payables.api.dependencies import PayablesClient, get_payables
from connect.modules.payables.api.permissions import CHANGE, SEE
from connect.modules.payables.application.details import DetailService
from connect.modules.payables.domain.details import (
    BillingAddress,
    DetailChange,
    LineCounts,
    PoDetails,
    TrackingNote,
    VendorDetails,
)
from connect.modules.payables.domain.invoices import Note
from connect.platform.common.errors import ServiceUnavailableError

router = APIRouter(prefix="/tenants/{tenant_id}/payables", tags=["payables"])

Client = Annotated[PayablesClient, Depends(get_payables)]


def _details(client: PayablesClient) -> DetailService:
    if client.details is None:
        raise ServiceUnavailableError("payables details are not configured")
    return client.details


class PayablesVendorDetailsModel(BaseModel):
    company_type: str = Field(default="", max_length=40)
    """A code of the client's `company_type` list."""
    website: str = Field(default="", max_length=200)
    contact_name: str = Field(default="", max_length=120)
    fax: str = Field(default="", max_length=25)

    @classmethod
    def of(cls, details: VendorDetails) -> PayablesVendorDetailsModel:
        return cls(
            company_type=details.company_type,
            website=details.website,
            contact_name=details.contact_name,
            fax=details.fax,
        )

    def value(self) -> VendorDetails:
        return VendorDetails(
            company_type=self.company_type,
            website=self.website,
            contact_name=self.contact_name,
            fax=self.fax,
        )


class PayablesVendorDetailsEntry(BaseModel):
    vendor_id: UUID
    details: PayablesVendorDetailsModel


class PayablesVendorDetailsResponse(BaseModel):
    details: list[PayablesVendorDetailsEntry]
    """Only the vendors that have details."""


class PayablesBillingAddressModel(BaseModel):
    line1: str = Field(default="", max_length=120)
    line2: str = Field(default="", max_length=120)
    city: str = Field(default="", max_length=60)
    region: str = Field(default="", max_length=60)
    postal_code: str = Field(default="", max_length=20)


class PayablesLineCountsModel(BaseModel):
    po_line_id: UUID
    returned: int = Field(default=0, ge=0, le=100000)
    """Units sent back to the vendor after they were received."""
    cancelled: int = Field(default=0, ge=0, le=100000)
    """Units the vendor will not send."""


class PayablesTrackingNoteModel(BaseModel):
    number: str = Field(min_length=1, max_length=60)
    carrier: str = Field(default="", max_length=10)
    """ups, usps, fedex or other; blank: worked out from the number when tracked."""
    notes: str = Field(default="", max_length=1000)
    added_at: datetime | None = None
    """When the number was first seen; set by the server."""


class PayablesPoDetailsModel(BaseModel):
    branch_id: UUID | None = None
    shipping_terms: str = Field(default="", max_length=40)
    """A code of the client's `shipping_terms` list."""
    shipping_cost: int | None = Field(default=None, ge=0, le=10**11)
    """Minor units of the order's currency."""
    location_id: UUID | None = None
    """The inventory location it is shipped to and received into by default."""
    warehouse_notes: str = Field(default="", max_length=500)
    billing: PayablesBillingAddressModel = Field(default_factory=PayablesBillingAddressModel)
    same_as_billing: bool = False
    lines: list[PayablesLineCountsModel] = Field(
        default_factory=list[PayablesLineCountsModel], max_length=200
    )
    tracking: list[PayablesTrackingNoteModel] = Field(
        default_factory=list[PayablesTrackingNoteModel], max_length=50
    )

    @classmethod
    def of(cls, details: PoDetails) -> PayablesPoDetailsModel:
        billing = details.billing
        return cls(
            branch_id=details.branch_id,
            shipping_terms=details.shipping_terms,
            shipping_cost=details.shipping_cost,
            location_id=details.location_id,
            warehouse_notes=details.warehouse_notes,
            billing=PayablesBillingAddressModel(
                line1=billing.line1,
                line2=billing.line2,
                city=billing.city,
                region=billing.region,
                postal_code=billing.postal_code,
            ),
            same_as_billing=details.same_as_billing,
            lines=[
                PayablesLineCountsModel(
                    po_line_id=x.po_line_id, returned=x.returned, cancelled=x.cancelled
                )
                for x in details.lines
            ],
            tracking=[
                PayablesTrackingNoteModel(
                    number=x.number, carrier=x.carrier, notes=x.notes, added_at=x.added_at
                )
                for x in details.tracking
            ],
        )

    def value(self) -> PoDetails:
        billing = self.billing
        return PoDetails(
            branch_id=self.branch_id,
            shipping_terms=self.shipping_terms,
            shipping_cost=self.shipping_cost,
            location_id=self.location_id,
            warehouse_notes=self.warehouse_notes,
            billing=BillingAddress(
                line1=billing.line1,
                line2=billing.line2,
                city=billing.city,
                region=billing.region,
                postal_code=billing.postal_code,
            ),
            same_as_billing=self.same_as_billing,
            lines=tuple(
                LineCounts(po_line_id=x.po_line_id, returned=x.returned, cancelled=x.cancelled)
                for x in self.lines
            ),
            tracking=tuple(
                TrackingNote(number=x.number, carrier=x.carrier, notes=x.notes)
                for x in self.tracking
            ),
        )


class PayablesPoDetailsEntry(BaseModel):
    po_id: UUID
    details: PayablesPoDetailsModel


class PayablesPoDetailsResponse(BaseModel):
    details: list[PayablesPoDetailsEntry]
    """Only the orders that have details."""


class PayablesDetailFieldModel(BaseModel):
    field: str
    before: str
    after: str


class PayablesDetailChangeModel(BaseModel):
    id: UUID
    at: datetime
    action: str
    """added or changed."""
    fields: list[PayablesDetailFieldModel]
    by_user: UUID | None

    @classmethod
    def of(cls, change: DetailChange) -> PayablesDetailChangeModel:
        return cls(
            id=change.id,
            at=change.at,
            action=change.action,
            fields=[
                PayablesDetailFieldModel(field=name, before=pair[0], after=pair[1])
                for name, pair in change.fields.items()
            ],
            by_user=change.by_user,
        )


class PayablesRecordNoteModel(BaseModel):
    id: UUID
    text: str
    at: datetime
    by_user: UUID | None

    @classmethod
    def of(cls, note: Note) -> PayablesRecordNoteModel:
        return cls(id=note.id, text=note.text, at=note.at, by_user=note.by_user)


class PayablesRecordNoteBody(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


# ---- vendors ------------------------------------------------------------------------------


@router.get("/vendors/{vendor_id}/details", **SEE)
async def get_payables_vendor_details(
    vendor_id: UUID, client: Client
) -> PayablesVendorDetailsModel:
    found = await _details(client).vendor_details(client.tenant_id, vendor_id)
    return PayablesVendorDetailsModel.of(found)


@router.put("/vendors/{vendor_id}/details", **CHANGE)
async def save_payables_vendor_details(
    vendor_id: UUID, body: PayablesVendorDetailsModel, client: Client
) -> PayablesVendorDetailsModel:
    saved = await _details(client).save_vendor_details(
        client.tenant_id, client.user_id, vendor_id, body.value()
    )
    return PayablesVendorDetailsModel.of(saved)


@router.get("/vendor-details", **SEE)
async def list_payables_vendor_details(
    client: Client, vendor_id: Annotated[list[UUID], Query(max_length=200)]
) -> PayablesVendorDetailsResponse:
    """The details of many vendors at once, for a list."""
    found = await _details(client).many_vendor_details(client.tenant_id, vendor_id)
    return PayablesVendorDetailsResponse(
        details=[
            PayablesVendorDetailsEntry(vendor_id=key, details=PayablesVendorDetailsModel.of(value))
            for key, value in found.items()
        ]
    )


# ---- purchase orders ----------------------------------------------------------------------


@router.get("/po-details", **SEE)
async def list_payables_po_details(
    client: Client, po_id: Annotated[list[UUID], Query(max_length=200)]
) -> PayablesPoDetailsResponse:
    """The details of many orders at once, for a list."""
    found = await _details(client).many_po_details(client.tenant_id, po_id)
    return PayablesPoDetailsResponse(
        details=[
            PayablesPoDetailsEntry(po_id=key, details=PayablesPoDetailsModel.of(value))
            for key, value in found.items()
        ]
    )


@router.get("/purchase-orders/{po_id}/details", **SEE)
async def get_payables_po_details(po_id: UUID, client: Client) -> PayablesPoDetailsModel:
    return PayablesPoDetailsModel.of(await _details(client).po_details(client.tenant_id, po_id))


@router.put("/purchase-orders/{po_id}/details", **CHANGE)
async def save_payables_po_details(
    po_id: UUID, body: PayablesPoDetailsModel, client: Client
) -> PayablesPoDetailsModel:
    """Replaces the details whole. Returned is at most what was received on a line,
    cancelled at most what is still to come; a tracking note is for a number the order
    has."""
    saved = await _details(client).save_po_details(
        client.tenant_id, client.user_id, po_id, body.value()
    )
    return PayablesPoDetailsModel.of(saved)


@router.get("/purchase-orders/{po_id}/details/history", **SEE)
async def list_payables_po_detail_history(
    po_id: UUID, client: Client
) -> list[PayablesDetailChangeModel]:
    found = await _details(client).changes(client.tenant_id, po_id)
    return [PayablesDetailChangeModel.of(c) for c in found]


@router.get("/purchase-orders/{po_id}/notes", **SEE)
async def list_payables_po_notes(po_id: UUID, client: Client) -> list[PayablesRecordNoteModel]:
    found = await _details(client).notes(client.tenant_id, "po", po_id)
    return [PayablesRecordNoteModel.of(n) for n in found]


@router.post("/purchase-orders/{po_id}/notes", **CHANGE)
async def add_payables_po_note(
    po_id: UUID, body: PayablesRecordNoteBody, client: Client
) -> PayablesRecordNoteModel:
    note = await _details(client).add_note(client.tenant_id, client.user_id, "po", po_id, body.text)
    return PayablesRecordNoteModel.of(note)


# ---- purchases ----------------------------------------------------------------------------


@router.get("/purchases/{purchase_id}/notes", **SEE)
async def list_payables_purchase_notes(
    purchase_id: UUID, client: Client
) -> list[PayablesRecordNoteModel]:
    found = await _details(client).notes(client.tenant_id, "purchase", purchase_id)
    return [PayablesRecordNoteModel.of(n) for n in found]


@router.post("/purchases/{purchase_id}/notes", **CHANGE)
async def add_payables_purchase_note(
    purchase_id: UUID, body: PayablesRecordNoteBody, client: Client
) -> PayablesRecordNoteModel:
    note = await _details(client).add_note(
        client.tenant_id, client.user_id, "purchase", purchase_id, body.text
    )
    return PayablesRecordNoteModel.of(note)
