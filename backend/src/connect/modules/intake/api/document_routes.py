"""An order's Documents tab over HTTP: `/tenants/{id}/intake/cases/{case_id}/documents`.

Reading needs Intake's orders read permission. Attaching files and saying a late document
is not for an order need the orders write permission. Filing a suggested document uses the
"Needs you" answer (`/needs/{item_id}/resolve`, the order's id as the action).
"""

from __future__ import annotations

import base64
import binascii
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.intake.api.dependencies import (
    ClientIntake,
    get_client_intake,
    get_paid_intake,
)
from connect.modules.intake.api.permissions import CHANGE_ORDERS, SEE_ORDERS
from connect.modules.intake.application.case_documents import AttachOutcome, DocumentsView
from connect.modules.intake.application.desk import MAX_ATTACH
from connect.modules.intake.domain.case_documents import STATUS_LABEL
from connect.modules.intake.domain.orders import DOCUMENT_LABEL, Document
from connect.platform.common.errors import ValidationError

router = APIRouter(prefix="/tenants/{tenant_id}/intake", tags=["intake-documents"])

Viewer = Annotated[ClientIntake, Depends(get_client_intake)]
Client = Annotated[ClientIntake, Depends(get_paid_intake)]


class FileDocumentModel(BaseModel):
    kind: str
    label: str
    pages: list[int]


def _documents(documents: tuple[Document, ...]) -> list[FileDocumentModel]:
    return [
        FileDocumentModel(kind=d.kind, label=DOCUMENT_LABEL[d.kind], pages=list(d.pages))
        for d in documents
    ]


class OrderFileModel(BaseModel):
    fax_id: UUID
    own: bool
    """True for the order's own fax; False for a fax or file filed on it later."""
    received_at: datetime | None
    source: str
    """email, upload, fax or parachute."""
    added_by: str
    """Who attached it on the order. Empty for a fax that came in."""
    pictures: bool
    """True when the file has page pictures (a PDF or an image)."""
    state: str
    documents: list[FileDocumentModel]
    """Its documents on this order, with their page numbers on that fax."""


class PageRefModel(BaseModel):
    fax_id: UUID | None
    """None for the order's own fax."""
    page: int


class ChecklistLineModel(BaseModel):
    key: str
    label: str
    status: str
    """present, missing, asked or expired."""
    status_label: str
    pages: list[PageRefModel]
    received_at: datetime | None
    asked_at: datetime | None
    detail: str
    hcpcs: list[str]


class DocumentSuggestionModel(BaseModel):
    item_id: UUID
    """The "Which order" item. File here answers it with the order's id."""
    fax_case_id: UUID
    fax_case_number: str
    received_at: datetime | None
    documents: list[FileDocumentModel]
    order_id: UUID
    order_number: str
    order_case_id: UUID | None
    reason: str
    """Why it may belong to the order, in one sentence."""


class WaitLineModel(BaseModel):
    what: str
    waits_on: str
    since: datetime | None
    next_action: str
    next_at: datetime | None


class CaseDocumentsResponse(BaseModel):
    case_id: UUID
    case_number: str
    order_id: UUID | None
    order_number: str
    attach_problem: str
    """Why files cannot be attached now. Empty when they can."""
    files: list[OrderFileModel]
    checklist: list[ChecklistLineModel]
    """Empty before the order's documents are first checked."""
    suggestions: list[DocumentSuggestionModel]
    waiting: list[WaitLineModel]
    """One line per thing the order waits on. Empty when nothing waits."""

    @classmethod
    def of(cls, view: DocumentsView) -> CaseDocumentsResponse:
        case = view.case
        return cls(
            case_id=case.id,
            case_number=case.number,
            order_id=case.order_id,
            order_number=view.order_number,
            attach_problem=view.attach_problem,
            files=[
                OrderFileModel(
                    fax_id=f.fax_id,
                    own=f.own,
                    received_at=f.received_at,
                    source=f.source,
                    added_by=f.added_by,
                    pictures=f.pictures,
                    state=f.state,
                    documents=_documents(f.documents),
                )
                for f in view.files
            ],
            checklist=[
                ChecklistLineModel(
                    key=line.key,
                    label=line.label,
                    status=line.status,
                    status_label=STATUS_LABEL[line.status],
                    pages=[PageRefModel(fax_id=p.fax_id, page=p.page) for p in line.pages],
                    received_at=line.received_at,
                    asked_at=line.asked_at,
                    detail=line.detail,
                    hcpcs=list(line.hcpcs),
                )
                for line in view.checklist
            ],
            suggestions=[
                DocumentSuggestionModel(
                    item_id=s.item_id,
                    fax_case_id=s.fax_case_id,
                    fax_case_number=s.fax_case_number,
                    received_at=s.received_at,
                    documents=_documents(s.documents),
                    order_id=s.order_id,
                    order_number=s.order_number,
                    order_case_id=s.order_case_id,
                    reason=s.reason,
                )
                for s in view.suggestions
            ],
            waiting=[
                WaitLineModel(
                    what=w.what,
                    waits_on=w.waits_on,
                    since=w.since,
                    next_action=w.next_action,
                    next_at=w.next_at,
                )
                for w in view.waiting
            ],
        )


@router.get("/cases/{case_id}/documents", **SEE_ORDERS)
async def get_intake_case_documents(case_id: UUID, client: Viewer) -> CaseDocumentsResponse:
    """The order's files, its required-documents checklist, late documents that may be for
    it, and what it waits on."""
    return CaseDocumentsResponse.of(await client.desk.documents.view(client.tenant_id, case_id))


class AttachFileBody(BaseModel):
    name: str = Field(max_length=300)
    content_type: str = Field(max_length=100)
    # The file, base64 encoded. 25 MB of file is about 34 million characters.
    data: str = Field(max_length=35_000_000)


class AttachBody(BaseModel):
    files: list[AttachFileBody] = Field(min_length=1, max_length=MAX_ATTACH)


class AttachedModel(BaseModel):
    name: str
    filed: bool
    """True when it was read and filed on this order."""
    pages: int
    documents: list[FileDocumentModel]
    detail: str
    """What happened, in one or two sentences, as the timeline says it."""
    fax_id: UUID


class AttachResponse(BaseModel):
    attached: list[AttachedModel]
    documents: CaseDocumentsResponse


def _attached(outcome: AttachOutcome) -> AttachedModel:
    return AttachedModel(
        name=outcome.name,
        filed=outcome.filed,
        pages=outcome.pages,
        documents=_documents(outcome.documents),
        detail=outcome.detail,
        fax_id=outcome.fax_id,
    )


@router.post("/cases/{case_id}/documents", **CHANGE_ORDERS)
async def attach_intake_case_documents(
    case_id: UUID, body: AttachBody, client: Client
) -> AttachResponse:
    """Attach one or more files on this order. Each goes through the same sorter and readers
    as a fax, is filed on this order without matching, and the order checks its documents
    again. The timeline says who attached each file."""
    files: list[tuple[str, str, bytes]] = []
    for item in body.files:
        try:
            data = base64.b64decode(item.data, validate=True)
        except binascii.Error, ValueError:
            raise ValidationError(f"the file {item.name!r} could not be read") from None
        files.append((item.name, item.content_type, data))
    outcomes = await client.desk.attach(client.tenant_id, client.actor, case_id, files)
    view = await client.desk.documents.view(client.tenant_id, case_id)
    return AttachResponse(
        attached=[_attached(outcome) for outcome in outcomes],
        documents=CaseDocumentsResponse.of(view),
    )


class NotThisOrderBody(BaseModel):
    order_id: UUID
    """The order the document is not for."""
    case_id: UUID
    """The case whose Documents tab to answer with."""


@router.post("/needs/{item_id}/not-this-order", **CHANGE_ORDERS)
async def not_this_intake_order(
    item_id: UUID, body: NotThisOrderBody, client: Client
) -> CaseDocumentsResponse:
    """A person says a late document is not for this order. The order is taken off the
    document's choices; nothing is filed. The document still waits for a person."""
    await client.desk.documents.not_this_order(
        client.tenant_id, client.actor.user_id, item_id, body.order_id
    )
    view = await client.desk.documents.view(client.tenant_id, body.case_id)
    return CaseDocumentsResponse.of(view)
