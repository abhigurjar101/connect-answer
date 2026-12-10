"""Invoice files and the work on a bill beyond the match, over HTTP.

Looking needs `payables.see`. Uploading an invoice file, rejecting its pages, reading them
into a draft, entering the bill they hold, notes, adjustments by reason and links from
bill lines to orders need `payables.change`. Closing a bill without a payable needs
`payables.approve`. The invoice rules need `payables.settings.change`. A file's content is
sent and returned in base64 inside JSON; reading proposes values a person checks, it never
enters a bill.
"""

from __future__ import annotations

import base64
import binascii
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.payables.api.dependencies import PayablesClient, get_payables
from connect.modules.payables.api.permissions import APPROVE, CHANGE, SEE, SETTINGS
from connect.modules.payables.api.routes import (
    Limit,
    Money,
    Offset,
    PayablesBillLineBody,
    PayablesBillModel,
    PayablesBillPatientModel,
    PayablesReasonBody,
)
from connect.modules.payables.application.invoices import (
    LinkView,
    OrderFacts,
    Statement,
    reasons,
)
from connect.modules.payables.application.service import BillLineDraft
from connect.modules.payables.domain.invoices import (
    MAX_NOTE,
    REQUIRED_FIELDS,
    Adjustment,
    FileStatus,
    InvoiceDraft,
    InvoiceFile,
    InvoicePage,
    InvoiceRules,
    Note,
    NoteKind,
    OrderLink,
    PageStatus,
)
from connect.platform.common.errors import ValidationError

router = APIRouter(prefix="/tenants/{tenant_id}/payables", tags=["payables"])

Client = Annotated[PayablesClient, Depends(get_payables)]
Pages = Annotated[list[Annotated[int, Field(ge=1, le=500)]], Field(min_length=1, max_length=500)]


# ---- models ------------------------------------------------------------------------------


class PayablesInvoicePageModel(BaseModel):
    number: int
    status: PageStatus
    bill_id: UUID | None
    reason: str
    by_user: UUID | None
    updated_at: datetime | None

    @classmethod
    def of(cls, page: InvoicePage) -> PayablesInvoicePageModel:
        return cls(
            number=page.number,
            status=page.status,
            bill_id=page.bill_id,
            reason=page.reason,
            by_user=page.by_user,
            updated_at=page.updated_at,
        )


class PayablesInvoiceFileModel(BaseModel):
    id: UUID
    name: str
    content_type: str
    size: int
    page_count: int
    status: FileStatus
    vendor_id: UUID | None
    by_user: UUID | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, file: InvoiceFile) -> PayablesInvoiceFileModel:
        return cls(
            id=file.id,
            name=file.name,
            content_type=file.content_type,
            size=file.size,
            page_count=file.page_count,
            status=file.status,
            vendor_id=file.vendor_id,
            by_user=file.by_user,
            created_at=file.created_at,
            updated_at=file.updated_at,
        )


class PayablesInvoiceFilesResponse(BaseModel):
    files: list[PayablesInvoiceFileModel]
    total: int


class PayablesInvoiceFileDetail(BaseModel):
    file: PayablesInvoiceFileModel
    pages: list[PayablesInvoicePageModel]


class PayablesInvoiceContentResponse(BaseModel):
    name: str
    content_type: str
    data_base64: str


class PayablesInvoiceUploadBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    content_type: Literal["application/pdf", "image/tiff", "image/png", "image/jpeg"]
    data_base64: str = Field(min_length=1, max_length=28_000_000)
    vendor_id: UUID | None = None


class PayablesPagesRejectBody(BaseModel):
    pages: Pages
    reason: str = Field(min_length=1, max_length=500)


class PayablesPagesBody(BaseModel):
    pages: Pages


class PayablesDraftLineModel(BaseModel):
    description: str
    quantity: int
    unit_cost: int


class PayablesFoundValueModel(BaseModel):
    field: str
    quote: str
    page: int


class PayablesInvoiceDraftModel(BaseModel):
    invoice_number: str
    bill_date: date | None
    vendor_name: str
    total: int | None
    lines: list[PayablesDraftLineModel]
    pages: list[int]
    found: list[PayablesFoundValueModel]

    @classmethod
    def of(cls, draft: InvoiceDraft) -> PayablesInvoiceDraftModel:
        return cls(
            invoice_number=draft.invoice_number,
            bill_date=draft.bill_date,
            vendor_name=draft.vendor_name,
            total=draft.total,
            lines=[
                PayablesDraftLineModel(
                    description=x.description, quantity=x.quantity, unit_cost=x.unit_cost
                )
                for x in draft.lines
            ],
            pages=list(draft.pages),
            found=[PayablesFoundValueModel(field=f, quote=q, page=p) for f, q, p in draft.found],
        )


class PayablesBillEntryBody(BaseModel):
    vendor_id: UUID
    invoice_number: str = Field(min_length=1, max_length=60)
    bill_date: date
    due_date: date | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    po_id: UUID | None = None
    notes: str = Field(default="", max_length=1000)
    lines: list[PayablesBillLineBody] = Field(min_length=1, max_length=200)
    patient: PayablesBillPatientModel | None = None
    """Whom an outside provider's invoice is for, as typed from it."""
    not_duplicate: bool = False
    """A person says it is not a duplicate of a bill with the same date and amount."""


class PayablesBillFromPagesBody(PayablesBillEntryBody):
    pages: Pages


class PayablesNoteModel(BaseModel):
    id: UUID
    kind: NoteKind
    record_id: UUID
    text: str
    at: datetime
    by_user: UUID | None

    @classmethod
    def of(cls, note: Note) -> PayablesNoteModel:
        return cls(
            id=note.id,
            kind=note.kind,
            record_id=note.record_id,
            text=note.text,
            at=note.at,
            by_user=note.by_user,
        )


class PayablesNoteBody(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_NOTE)


class PayablesAdjustmentModel(BaseModel):
    id: UUID
    bill_id: UUID
    line_id: UUID | None
    amount: int
    reason: str
    note: str
    at: datetime
    by_user: UUID | None

    @classmethod
    def of(cls, adjustment: Adjustment) -> PayablesAdjustmentModel:
        return cls(
            id=adjustment.id,
            bill_id=adjustment.bill_id,
            line_id=adjustment.line_id,
            amount=adjustment.amount,
            reason=adjustment.reason,
            note=adjustment.note,
            at=adjustment.at,
            by_user=adjustment.by_user,
        )


class PayablesAdjustmentBody(BaseModel):
    amount: Annotated[Money, Field(ge=1)]
    reason: str = Field(min_length=1, max_length=30)
    line_id: UUID | None = None
    note: str = Field(default="", max_length=500)


class PayablesAdjustedResponse(BaseModel):
    bill: PayablesBillModel
    adjustment: PayablesAdjustmentModel


class PayablesReasonOption(BaseModel):
    code: str
    label: str


class PayablesOrderLinkModel(BaseModel):
    id: UUID
    bill_id: UUID
    bill_line_id: UUID
    order_id: UUID
    order_item_id: UUID | None
    order_number: str
    at: datetime
    by_user: UUID | None
    order_type: str = ""
    """What the order says now, read when asked: its type code, whom it is for and its
    claims that still bill (newest first)."""
    patient_name: str = ""
    claim_numbers: list[str] = Field(default_factory=list)

    @classmethod
    def view(cls, found: LinkView) -> PayablesOrderLinkModel:
        return cls.of(found.link).model_copy(
            update={
                "order_type": found.order_type,
                "patient_name": found.patient_name,
                "claim_numbers": list(found.claim_numbers),
            }
        )

    @classmethod
    def of(cls, link: OrderLink) -> PayablesOrderLinkModel:
        return cls(
            id=link.id,
            bill_id=link.bill_id,
            bill_line_id=link.bill_line_id,
            order_id=link.order_id,
            order_item_id=link.order_item_id,
            order_number=link.order_number,
            at=link.at,
            by_user=link.by_user,
        )


class PayablesOrderLinkBody(BaseModel):
    line_id: UUID
    order_id: UUID
    order_item_id: UUID | None = None


class PayablesOrderItemModel(BaseModel):
    id: UUID
    code: str
    quantity: int


class PayablesOrderMatchModel(BaseModel):
    id: UUID
    number: str
    items: list[PayablesOrderItemModel]

    @classmethod
    def of(cls, order: OrderFacts) -> PayablesOrderMatchModel:
        return cls(
            id=order.id,
            number=order.number,
            items=[PayablesOrderItemModel(id=i, code=c, quantity=q) for i, c, q in order.items],
        )


class PayablesInvoiceRulesModel(BaseModel):
    required: list[str]
    same_amount_check: bool
    updated_at: datetime | None
    updated_by: UUID | None
    choices: list[PayablesReasonOption]
    """Every rule an organization may require."""

    @classmethod
    def of(cls, rules: InvoiceRules) -> PayablesInvoiceRulesModel:
        return cls(
            required=sorted(rules.required),
            same_amount_check=rules.same_amount_check,
            updated_at=rules.updated_at,
            updated_by=rules.updated_by,
            choices=[PayablesReasonOption(code=k, label=v) for k, v in REQUIRED_FIELDS.items()],
        )


class PayablesInvoiceRulesBody(BaseModel):
    required: list[str] = Field(default_factory=list, max_length=10)
    same_amount_check: bool = True


class PayablesStatementLineModel(BaseModel):
    at: datetime
    kind: str
    amount: int
    balance: int
    note: str
    bill_id: UUID | None


class PayablesStatementResponse(BaseModel):
    vendor_id: UUID
    start: date
    end: date
    opening: int
    closing: int
    billed: int
    paid: int
    credited: int
    lines: list[PayablesStatementLineModel]

    @classmethod
    def of(cls, statement: Statement) -> PayablesStatementResponse:
        return cls(
            vendor_id=statement.vendor_id,
            start=statement.start,
            end=statement.end,
            opening=statement.opening,
            closing=statement.closing,
            billed=statement.billed,
            paid=statement.paid,
            credited=statement.credited,
            lines=[
                PayablesStatementLineModel(
                    at=x.at,
                    kind=x.kind,
                    amount=x.amount,
                    balance=x.balance,
                    note=x.note,
                    bill_id=x.bill_id,
                )
                for x in statement.lines
            ],
        )


def _drafts(lines: list[PayablesBillLineBody]) -> list[BillLineDraft]:
    return [
        BillLineDraft(
            quantity=x.quantity,
            unit_cost=x.unit_cost,
            description=x.description,
            po_line_id=x.po_line_id,
            modifiers=tuple(x.modifiers),
        )
        for x in lines
    ]


# ---- invoice files -----------------------------------------------------------------------


@router.get("/invoice-files", **SEE)
async def list_payables_invoice_files(
    client: Client,
    status: FileStatus | None = None,
    vendor_id: UUID | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> PayablesInvoiceFilesResponse:
    found, total = await client.invoice.files(
        client.tenant_id, status=status, vendor_id=vendor_id, limit=limit, offset=offset
    )
    return PayablesInvoiceFilesResponse(
        files=[PayablesInvoiceFileModel.of(f) for f in found], total=total
    )


@router.post("/invoice-files", **CHANGE)
async def upload_payables_invoice_file(
    body: PayablesInvoiceUploadBody, client: Client
) -> PayablesInvoiceFileDetail:
    """An outside provider's invoice (a PDF or scan, a claim form too): kept sealed, each
    page waiting for a person."""
    try:
        data = base64.b64decode(body.data_base64, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValidationError("the file did not arrive whole") from error
    file = await client.invoice.upload(
        client.tenant_id,
        client.user_id,
        name=body.name,
        content_type=body.content_type,
        data=data,
        vendor_id=body.vendor_id,
    )
    return await _detail(client, file.id)


async def _detail(client: PayablesClient, file_id: UUID) -> PayablesInvoiceFileDetail:
    file, pages = await client.invoice.file(client.tenant_id, file_id)
    return PayablesInvoiceFileDetail(
        file=PayablesInvoiceFileModel.of(file),
        pages=[PayablesInvoicePageModel.of(p) for p in pages],
    )


@router.get("/invoice-files/{file_id}", **SEE)
async def get_payables_invoice_file(file_id: UUID, client: Client) -> PayablesInvoiceFileDetail:
    return await _detail(client, file_id)


@router.get("/invoice-files/{file_id}/content", **SEE)
async def get_payables_invoice_file_content(
    file_id: UUID, client: Client
) -> PayablesInvoiceContentResponse:
    file, data = await client.invoice.content(client.tenant_id, file_id)
    return PayablesInvoiceContentResponse(
        name=file.name,
        content_type=file.content_type,
        data_base64=base64.b64encode(data).decode("ascii"),
    )


@router.post("/invoice-files/{file_id}/reject", **CHANGE)
async def reject_payables_invoice_pages(
    file_id: UUID, body: PayablesPagesRejectBody, client: Client
) -> PayablesInvoiceFileDetail:
    """Pages that are not an invoice, set aside with a reason. They stay in the file."""
    await client.invoice.reject_pages(
        client.tenant_id, client.user_id, file_id, body.pages, body.reason
    )
    return await _detail(client, file_id)


@router.post("/invoice-files/{file_id}/read", **CHANGE)
async def read_payables_invoice_pages(
    file_id: UUID, body: PayablesPagesBody, client: Client
) -> PayablesInvoiceDraftModel:
    """What reading proposes for a bill from these pages, each value with its quote and
    page. A draft for a person: nothing is entered."""
    return PayablesInvoiceDraftModel.of(
        await client.invoice.read(client.tenant_id, file_id, body.pages)
    )


@router.post("/invoice-files/{file_id}/bill", **CHANGE)
async def enter_payables_bill_from_pages(
    file_id: UUID, body: PayablesBillFromPagesBody, client: Client
) -> PayablesBillModel:
    """The bill those pages hold, as a person entered it; the pages become the bill's."""
    return PayablesBillModel.of(
        await client.invoice.bill_from_pages(
            client.tenant_id,
            client.user_id,
            file_id,
            body.pages,
            vendor_id=body.vendor_id,
            invoice_number=body.invoice_number,
            bill_date=body.bill_date,
            lines=_drafts(body.lines),
            due_date=body.due_date,
            currency=body.currency,
            po_id=body.po_id,
            notes=body.notes,
            not_duplicate=body.not_duplicate,
            patient=body.patient.patient() if body.patient else None,
        )
    )


@router.post("/bills/checked", **CHANGE)
async def enter_payables_bill_checked(
    body: PayablesBillEntryBody, client: Client
) -> PayablesBillModel:
    """A bill entered by hand after the organization's duplicate rule."""
    return PayablesBillModel.of(
        await client.invoice.enter_bill(
            client.tenant_id,
            client.user_id,
            vendor_id=body.vendor_id,
            invoice_number=body.invoice_number,
            bill_date=body.bill_date,
            lines=_drafts(body.lines),
            due_date=body.due_date,
            currency=body.currency,
            po_id=body.po_id,
            notes=body.notes,
            not_duplicate=body.not_duplicate,
            patient=body.patient.patient() if body.patient else None,
        )
    )


# ---- notes -------------------------------------------------------------------------------


@router.get("/vendors/{vendor_id}/notes", **SEE)
async def list_payables_vendor_notes(vendor_id: UUID, client: Client) -> list[PayablesNoteModel]:
    found = await client.invoice.notes(client.tenant_id, "vendor", vendor_id)
    return [PayablesNoteModel.of(n) for n in found]


@router.post("/vendors/{vendor_id}/notes", **CHANGE)
async def add_payables_vendor_note(
    vendor_id: UUID, body: PayablesNoteBody, client: Client
) -> PayablesNoteModel:
    return PayablesNoteModel.of(
        await client.invoice.add_note(
            client.tenant_id, client.user_id, "vendor", vendor_id, body.text
        )
    )


@router.get("/bills/{bill_id}/notes", **SEE)
async def list_payables_bill_notes(bill_id: UUID, client: Client) -> list[PayablesNoteModel]:
    found = await client.invoice.notes(client.tenant_id, "bill", bill_id)
    return [PayablesNoteModel.of(n) for n in found]


@router.post("/bills/{bill_id}/notes", **CHANGE)
async def add_payables_bill_note(
    bill_id: UUID, body: PayablesNoteBody, client: Client
) -> PayablesNoteModel:
    return PayablesNoteModel.of(
        await client.invoice.add_note(client.tenant_id, client.user_id, "bill", bill_id, body.text)
    )


# ---- adjustments, order links and closing --------------------------------------------------


@router.get("/adjustment-reasons", **SEE)
async def list_payables_adjustment_reasons(client: Client) -> list[PayablesReasonOption]:
    del client
    return [PayablesReasonOption(code=k, label=v) for k, v in reasons().items()]


@router.get("/bills/{bill_id}/adjustments", **SEE)
async def list_payables_bill_adjustments(
    bill_id: UUID, client: Client
) -> list[PayablesAdjustmentModel]:
    found = await client.invoice.adjustments(client.tenant_id, bill_id)
    return [PayablesAdjustmentModel.of(a) for a in found]


@router.post("/bills/{bill_id}/adjustments", **CHANGE)
async def adjust_payables_bill(
    bill_id: UUID, body: PayablesAdjustmentBody, client: Client
) -> PayablesAdjustedResponse:
    """Takes an amount off what is owed, with a reason from the list. Kept for good."""
    bill, adjustment = await client.invoice.adjust(
        client.tenant_id,
        client.user_id,
        bill_id,
        amount=body.amount,
        reason=body.reason,
        line_id=body.line_id,
        note=body.note,
    )
    return PayablesAdjustedResponse(
        bill=PayablesBillModel.of(bill), adjustment=PayablesAdjustmentModel.of(adjustment)
    )


@router.get("/bills/{bill_id}/order-links", **SEE)
async def list_payables_order_links(bill_id: UUID, client: Client) -> list[PayablesOrderLinkModel]:
    await client.payables.bill(client.tenant_id, bill_id)
    found = await client.invoice.link_views(client.tenant_id, [bill_id])
    return [PayablesOrderLinkModel.view(x) for x in found]


@router.get("/order-links", **SEE)
async def list_payables_order_links_of_bills(
    client: Client,
    bill_id: Annotated[list[UUID], Query(min_length=1, max_length=200)],
) -> list[PayablesOrderLinkModel]:
    """The order links of these bills, each with whom the order is for, its type and its
    claims, for a list of bill lines."""
    found = await client.invoice.link_views(client.tenant_id, bill_id)
    return [PayablesOrderLinkModel.view(x) for x in found]


@router.get("/bills/{bill_id}/invoice-files", **SEE)
async def list_payables_bill_invoice_files(
    bill_id: UUID, client: Client
) -> list[PayablesInvoiceFileModel]:
    """The invoice files whose pages became this bill."""
    found = await client.invoice.files_of_bill(client.tenant_id, bill_id)
    return [PayablesInvoiceFileModel.of(f) for f in found]


@router.post("/bills/{bill_id}/order-links", **CHANGE)
async def add_payables_order_link(
    bill_id: UUID, body: PayablesOrderLinkBody, client: Client
) -> PayablesOrderLinkModel:
    """A bill line linked to the order (and item) it was for."""
    return PayablesOrderLinkModel.of(
        await client.invoice.link_order(
            client.tenant_id,
            client.user_id,
            bill_id,
            line_id=body.line_id,
            order_id=body.order_id,
            order_item_id=body.order_item_id,
        )
    )


@router.delete("/bills/{bill_id}/order-links/{link_id}", **CHANGE)
async def remove_payables_order_link(bill_id: UUID, link_id: UUID, client: Client) -> None:
    await client.invoice.unlink_order(client.tenant_id, bill_id, link_id)


@router.get("/order-matches", **SEE)
async def find_payables_orders(
    client: Client, number: Annotated[str, Query(min_length=1, max_length=40)]
) -> list[PayablesOrderMatchModel]:
    """Orders whose number holds these characters, to link a bill line to."""
    found = await client.invoice.find_orders(client.tenant_id, number)
    return [PayablesOrderMatchModel.of(o) for o in found]


@router.post("/bills/{bill_id}/close", **APPROVE)
async def close_payables_bill(
    bill_id: UUID, body: PayablesReasonBody, client: Client
) -> PayablesBillModel:
    """An invoice reconciled to orders with nothing to pay. Every line must be linked to an
    order first; the bill never reaches the ledger."""
    return PayablesBillModel.of(
        await client.invoice.close_without_payable(
            client.tenant_id, client.user_id, bill_id, body.reason
        )
    )


# ---- invoice rules and a vendor's statement ------------------------------------------------


@router.get("/invoice-rules", **SEE)
async def get_payables_invoice_rules(client: Client) -> PayablesInvoiceRulesModel:
    return PayablesInvoiceRulesModel.of(await client.invoice.rules(client.tenant_id))


@router.put("/invoice-rules", **SETTINGS)
async def save_payables_invoice_rules(
    body: PayablesInvoiceRulesBody, client: Client
) -> PayablesInvoiceRulesModel:
    return PayablesInvoiceRulesModel.of(
        await client.invoice.save_rules(
            client.tenant_id,
            client.user_id,
            required=body.required,
            same_amount_check=body.same_amount_check,
        )
    )


@router.get("/vendors/{vendor_id}/statement", **SEE)
async def get_payables_vendor_statement(
    vendor_id: UUID, client: Client, start: date, end: date
) -> PayablesStatementResponse:
    return PayablesStatementResponse.of(
        await client.invoice.statement(client.tenant_id, vendor_id, start=start, end=end)
    )
