"""CMN question sets, a paper shared by several orders, and draft prescriptions over HTTP.

Question sets are setup: seeing them needs `orders.see`, changing them
`orders.types.change`. A paper's answers and a printed CMN are medical
(`orders.medical.see`, `orders.medical.change`). Linking a paper to another order needs
`orders.change`. Prescription drafts are medical too.

This router is included before the order routes, so `/question-sets` and `/rx-drafts` are
not read as an order id.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.orders.api.permissions import CHANGE, MEDICAL_CHANGE, MEDICAL_SEE, SEE
from connect.modules.orders.api.type_dependencies import OrderTypesClient, get_order_types
from connect.modules.orders.api.type_routes import TYPES_CHANGE
from connect.modules.orders.application.cmn import LinkedPaper, PaperAnswers
from connect.modules.orders.domain.cmn import (
    PaperLink,
    Question,
    QuestionSet,
    RxBody,
    RxDraft,
    RxLine,
    answer_kind_of,
)
from connect.platform.common.errors import ValidationError

router = APIRouter(prefix="/tenants/{tenant_id}/orders", tags=["orders"])

Client = Annotated[OrderTypesClient, Depends(get_order_types)]


# ---- models -----------------------------------------------------------------------------------


class OrderCmnQuestionModel(BaseModel):
    key: str = Field(max_length=40)
    text: str = Field(max_length=500)
    kind: str = Field(default="text", max_length=10)
    choices: list[str] = Field(default_factory=list, max_length=20)
    section: str = Field(default="", max_length=80)

    @classmethod
    def of(cls, q: Question) -> OrderCmnQuestionModel:
        return cls(key=q.key, text=q.text, kind=q.kind, choices=list(q.choices), section=q.section)


class OrderCmnQuestionSetModel(BaseModel):
    key: str
    title: str
    questions: list[OrderCmnQuestionModel]
    paper_kind: str
    built_in: bool
    active: bool
    updated_at: datetime | None

    @classmethod
    def of(cls, s: QuestionSet) -> OrderCmnQuestionSetModel:
        return cls(
            key=s.key,
            title=s.title,
            questions=[OrderCmnQuestionModel.of(q) for q in s.questions],
            paper_kind=s.paper_kind,
            built_in=s.built_in,
            active=s.active,
            updated_at=s.updated_at,
        )


class OrderCmnQuestionSetsResponse(BaseModel):
    sets: list[OrderCmnQuestionSetModel]


class OrderCmnQuestionSetBody(BaseModel):
    title: str = Field(max_length=120)
    questions: list[OrderCmnQuestionModel] = Field(max_length=45)
    paper_kind: str = Field(default="", max_length=20)
    active: bool = True


class OrderCmnAnswersModel(BaseModel):
    question_set: OrderCmnQuestionSetModel | None
    answers: dict[str, str]
    diagnoses: list[str]

    @classmethod
    def of(cls, found: PaperAnswers) -> OrderCmnAnswersModel:
        return cls(
            question_set=(
                OrderCmnQuestionSetModel.of(found.question_set) if found.question_set else None
            ),
            answers=dict(found.answers),
            diagnoses=list(found.diagnoses),
        )


class OrderCmnAnswersBody(BaseModel):
    question_set: str = Field(max_length=40)
    answers: dict[str, str] = Field(max_length=45)


class OrderCmnPrintedResponse(BaseModel):
    document_id: UUID


class OrderCmnLinkModel(BaseModel):
    id: UUID
    paper_id: UUID
    order_id: UUID
    order_number: str
    item_id: UUID | None
    linked_at: datetime
    linked_by: UUID | None
    unlinked_at: datetime | None
    unlinked_by: UUID | None

    @classmethod
    def of(cls, link: PaperLink, number: str) -> OrderCmnLinkModel:
        return cls(
            id=link.id,
            paper_id=link.paper_id,
            order_id=link.order_id,
            order_number=number,
            item_id=link.item_id,
            linked_at=link.linked_at,
            linked_by=link.linked_by,
            unlinked_at=link.unlinked_at,
            unlinked_by=link.unlinked_by,
        )


class OrderCmnLinksResponse(BaseModel):
    links: list[OrderCmnLinkModel]


class OrderCmnLinkBody(BaseModel):
    order_id: UUID
    """The other order, of the same contact."""
    item_id: UUID | None = None
    """An item of the other order, or None for the whole order."""


class OrderCmnLinkedPaperModel(BaseModel):
    link_id: UUID
    paper_id: UUID
    from_order_id: UUID
    from_order_number: str
    kind: str
    state: str
    item_id: UUID | None
    valid_until: str | None

    @classmethod
    def of(cls, found: LinkedPaper) -> OrderCmnLinkedPaperModel:
        paper = found.paper
        return cls(
            link_id=found.link.id,
            paper_id=paper.id,
            from_order_id=paper.order_id,
            from_order_number=found.from_number,
            kind=paper.kind,
            state=paper.state,
            item_id=found.link.item_id,
            valid_until=paper.valid_until.isoformat() if paper.valid_until else None,
        )


class OrderCmnLinkedPapersResponse(BaseModel):
    papers: list[OrderCmnLinkedPaperModel]


class OrderRxLineModel(BaseModel):
    item: str = Field(max_length=200)
    directions: str = Field(default="", max_length=500)
    quantity: str = Field(default="", max_length=40)
    refills: int = Field(default=0, ge=0, le=99)


class OrderRxBodyModel(BaseModel):
    lines: list[OrderRxLineModel] = Field(max_length=20)
    diagnoses: list[str] = Field(default_factory=list, max_length=12)
    settings: str = Field(default="", max_length=500)
    length_of_need_months: int | None = Field(default=None, ge=1, le=99)
    notes: str = Field(default="", max_length=1000)

    def body(self) -> RxBody:
        return RxBody(
            lines=tuple(RxLine(x.item, x.directions, x.quantity, x.refills) for x in self.lines),
            diagnoses=tuple(self.diagnoses),
            settings=self.settings,
            length_of_need_months=self.length_of_need_months,
            notes=self.notes,
        )


class OrderRxDraftModel(BaseModel):
    id: UUID
    contact_id: UUID
    order_id: UUID | None
    status: str
    body: OrderRxBodyModel
    prescriber_id: UUID | None
    prescriber_name: str
    prescriber_npi: str
    document_id: UUID | None
    handed_at: datetime | None
    closed_at: datetime | None
    closed_by: UUID | None
    close_note: str
    external_ref: str
    created_at: datetime
    created_by: UUID | None
    updated_at: datetime

    @classmethod
    def of(cls, d: RxDraft) -> OrderRxDraftModel:
        return cls(
            id=d.id,
            contact_id=d.contact_id,
            order_id=d.order_id,
            status=d.status,
            body=OrderRxBodyModel(
                lines=[
                    OrderRxLineModel(
                        item=x.item, directions=x.directions, quantity=x.quantity, refills=x.refills
                    )
                    for x in d.body.lines
                ],
                diagnoses=list(d.body.diagnoses),
                settings=d.body.settings,
                length_of_need_months=d.body.length_of_need_months,
                notes=d.body.notes,
            ),
            prescriber_id=d.prescriber_id,
            prescriber_name=d.prescriber_name,
            prescriber_npi=d.prescriber_npi,
            document_id=d.document_id,
            handed_at=d.handed_at,
            closed_at=d.closed_at,
            closed_by=d.closed_by,
            close_note=d.close_note,
            external_ref=d.external_ref,
            created_at=d.created_at,
            created_by=d.created_by,
            updated_at=d.updated_at,
        )


class OrderRxDraftsResponse(BaseModel):
    drafts: list[OrderRxDraftModel]


class OrderRxDraftAddBody(BaseModel):
    contact_id: UUID
    order_id: UUID | None = None
    body: OrderRxBodyModel
    prescriber_id: UUID | None = None
    prescriber_name: str = Field(default="", max_length=120)
    prescriber_npi: str = Field(default="", max_length=10)


class OrderRxDraftChangeBody(BaseModel):
    body: OrderRxBodyModel
    prescriber_id: UUID | None = None
    prescriber_name: str = Field(default="", max_length=120)
    prescriber_npi: str = Field(default="", max_length=10)


class OrderRxCloseBody(BaseModel):
    status: str
    """`prescribed` or `cancelled`."""
    note: str = Field(default="", max_length=500)
    external_ref: str = Field(default="", max_length=120)


class OrderRxPrescribingResponse(BaseModel):
    draft: OrderRxDraftModel
    vendor: str
    url: str
    expires_at: datetime | None


# ---- question sets -----------------------------------------------------------------------------


@router.get("/question-sets", **SEE)
async def list_order_question_sets(client: Client) -> OrderCmnQuestionSetsResponse:
    """The built-in sets (oxygen CMN, infusion pump information, CPAP guide sheet) and the
    organization's own."""
    found = await client.cmn.question_sets(client.tenant_id)
    return OrderCmnQuestionSetsResponse(sets=[OrderCmnQuestionSetModel.of(s) for s in found])


@router.put("/question-sets/{key}", **TYPES_CHANGE)
async def save_order_question_set(
    key: str, body: OrderCmnQuestionSetBody, client: Client
) -> OrderCmnQuestionSetModel:
    """Add or change one of the organization's own sets. Built-in sets cannot change."""
    found = await client.cmn.save_question_set(
        client.tenant_id,
        client.user_id,
        QuestionSet(
            key=key,
            title=body.title,
            questions=tuple(
                Question(q.key, q.text, answer_kind_of(q.kind), tuple(q.choices), q.section)
                for q in body.questions
            ),
            paper_kind=body.paper_kind,
            active=body.active,
        ),
    )
    return OrderCmnQuestionSetModel.of(found)


@router.delete("/question-sets/{key}", **TYPES_CHANGE)
async def remove_order_question_set(key: str, client: Client) -> OrderCmnQuestionSetsResponse:
    await client.cmn.remove_question_set(client.tenant_id, key)
    return await list_order_question_sets(client)


# ---- prescription drafts -----------------------------------------------------------------------


@router.get("/rx-drafts", **MEDICAL_SEE)
async def list_order_rx_drafts(
    client: Client,
    contact_id: Annotated[UUID | None, Query()] = None,
    order_id: Annotated[UUID | None, Query()] = None,
) -> OrderRxDraftsResponse:
    """A contact's or an order's prescription drafts, newest first."""
    found = await client.cmn.drafts(client.tenant_id, contact_id=contact_id, order_id=order_id)
    return OrderRxDraftsResponse(drafts=[OrderRxDraftModel.of(d) for d in found])


@router.post("/rx-drafts", **MEDICAL_CHANGE)
async def add_order_rx_draft(body: OrderRxDraftAddBody, client: Client) -> OrderRxDraftModel:
    found = await client.cmn.add_draft(
        client.tenant_id,
        client.user_id,
        contact_id=body.contact_id,
        order_id=body.order_id,
        body=body.body.body(),
        prescriber_id=body.prescriber_id,
        prescriber_name=body.prescriber_name,
        prescriber_npi=body.prescriber_npi,
    )
    return OrderRxDraftModel.of(found)


@router.get("/rx-drafts/{draft_id}", **MEDICAL_SEE)
async def get_order_rx_draft(draft_id: UUID, client: Client) -> OrderRxDraftModel:
    return OrderRxDraftModel.of(await client.cmn.draft(client.tenant_id, draft_id))


@router.put("/rx-drafts/{draft_id}", **MEDICAL_CHANGE)
async def change_order_rx_draft(
    draft_id: UUID, body: OrderRxDraftChangeBody, client: Client
) -> OrderRxDraftModel:
    found = await client.cmn.change_draft(
        client.tenant_id,
        client.user_id,
        draft_id,
        body=body.body.body(),
        prescriber_id=body.prescriber_id,
        prescriber_name=body.prescriber_name,
        prescriber_npi=body.prescriber_npi,
    )
    return OrderRxDraftModel.of(found)


@router.post("/rx-drafts/{draft_id}/print", **MEDICAL_CHANGE)
async def print_order_rx_draft(draft_id: UUID, client: Client) -> OrderRxDraftModel:
    """Print the draft for the prescriber to sign; the print is kept as a document."""
    found = await client.cmn.print_draft(client.tenant_id, client.user_id, draft_id)
    return OrderRxDraftModel.of(found)


@router.post("/rx-drafts/{draft_id}/open-prescribing", **MEDICAL_CHANGE)
async def open_order_rx_prescribing(draft_id: UUID, client: Client) -> OrderRxPrescribingResponse:
    """A link to the e-prescribing vendor's screen for the draft's contact. Prescribing
    happens there; then a person marks the draft prescribed."""
    found, screen = await client.cmn.open_prescribing(client.tenant_id, client.user_id, draft_id)
    return OrderRxPrescribingResponse(
        draft=OrderRxDraftModel.of(found),
        vendor=screen.vendor,
        url=screen.url,
        expires_at=screen.expires_at,
    )


@router.post("/rx-drafts/{draft_id}/close", **MEDICAL_CHANGE)
async def close_order_rx_draft(
    draft_id: UUID, body: OrderRxCloseBody, client: Client
) -> OrderRxDraftModel:
    if body.status not in ("prescribed", "cancelled"):
        raise ValidationError("mark the draft prescribed or cancelled")
    found = await client.cmn.close_draft(
        client.tenant_id,
        client.user_id,
        draft_id,
        "prescribed" if body.status == "prescribed" else "cancelled",
        note=body.note,
        external_ref=body.external_ref,
    )
    return OrderRxDraftModel.of(found)


# ---- on an order's paperwork -------------------------------------------------------------------


@router.get("/{order_id}/paperwork/{paper_id}/answers", **MEDICAL_SEE)
async def get_order_paper_answers(
    order_id: UUID, paper_id: UUID, client: Client
) -> OrderCmnAnswersModel:
    found = await client.cmn.answers(client.tenant_id, order_id, paper_id)
    return OrderCmnAnswersModel.of(found)


@router.put("/{order_id}/paperwork/{paper_id}/answers", **MEDICAL_CHANGE)
async def put_order_paper_answers(
    order_id: UUID, paper_id: UUID, body: OrderCmnAnswersBody, client: Client
) -> OrderCmnAnswersModel:
    """Answer a question set on the paper. Its diagnoses stay as they are."""
    found = await client.cmn.put_answers(
        client.tenant_id, client.user_id, order_id, paper_id, body.question_set, body.answers
    )
    return OrderCmnAnswersModel.of(found)


@router.post("/{order_id}/paperwork/{paper_id}/print", **MEDICAL_CHANGE)
async def print_order_paper(
    order_id: UUID, paper_id: UUID, client: Client
) -> OrderCmnPrintedResponse:
    """The paper with its answers, diagnoses and items and a block for the prescriber's
    signature, kept as a document of the order."""
    document_id = await client.cmn.print_paper(client.tenant_id, client.user_id, order_id, paper_id)
    return OrderCmnPrintedResponse(document_id=document_id)


@router.get("/{order_id}/paperwork/{paper_id}/links", **SEE)
async def list_order_paper_links(
    order_id: UUID, paper_id: UUID, client: Client
) -> OrderCmnLinksResponse:
    """The other orders that use this paper, now and before."""
    found = await client.cmn.links_of_paper(client.tenant_id, order_id, paper_id)
    return OrderCmnLinksResponse(links=[OrderCmnLinkModel.of(x, n) for x, n in found])


@router.post("/{order_id}/paperwork/{paper_id}/links", **CHANGE)
async def conjoin_order_paper(
    order_id: UUID, paper_id: UUID, body: OrderCmnLinkBody, client: Client
) -> OrderCmnLinksResponse:
    """Use this paper on another order of the same contact. When the paper is recertified
    or revised, the link moves to the new paper."""
    await client.cmn.conjoin(
        client.tenant_id, client.user_id, order_id, paper_id, body.order_id, body.item_id
    )
    return await list_order_paper_links(order_id, paper_id, client)


@router.delete("/{order_id}/paperwork/{paper_id}/links/{link_id}", **CHANGE)
async def unlink_order_paper(
    order_id: UUID, paper_id: UUID, link_id: UUID, client: Client
) -> OrderCmnLinksResponse:
    """The other order no longer uses this paper. The link is kept as history."""
    await client.cmn.unlink(client.tenant_id, client.user_id, order_id, paper_id, link_id)
    return await list_order_paper_links(order_id, paper_id, client)


@router.get("/{order_id}/linked-papers", **SEE)
async def list_order_linked_papers(order_id: UUID, client: Client) -> OrderCmnLinkedPapersResponse:
    """Papers of other orders this order uses."""
    found = await client.cmn.linked_into(client.tenant_id, order_id)
    return OrderCmnLinkedPapersResponse(papers=[OrderCmnLinkedPaperModel.of(x) for x in found])
