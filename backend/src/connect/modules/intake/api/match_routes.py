"""Split review, matches and decisions, the item catalogue and the document filing map over
HTTP: `/tenants/{id}/intake/cases/{case_id}/split|decisions|catalogue` and
`/tenants/{id}/intake/filing`.

Looking needs Intake's orders read permission; changing a split, a decision or a line's
catalogue item needs the orders write permission. The filing map is a setting: reading and
saving it need Intake's settings permissions.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.intake.api.dependencies import (
    ClientIntake,
    get_client_intake,
    get_paid_intake,
)
from connect.modules.intake.api.permissions import (
    CHANGE_ORDERS,
    CHANGE_SETTINGS,
    SEE_ORDERS,
    SEE_SETTINGS,
)
from connect.modules.intake.application.matches import CatalogueView, DecisionsView, MatchDesk
from connect.modules.intake.application.splits import SplitDesk, SplitView, patient_words
from connect.modules.intake.domain.board import PatientMatch, patient_match
from connect.modules.intake.domain.branch_choice import METHOD_LABEL
from connect.modules.intake.domain.catalogue import LINE_STATE_LABEL, CatalogueItem, filed_under
from connect.modules.intake.domain.decisions import STATE_LABEL
from connect.modules.intake.domain.orders import DOCUMENT_KINDS, DOCUMENT_LABEL
from connect.modules.intake.domain.workflow import STAGE_LABEL
from connect.platform.common.errors import ServiceUnavailableError

router = APIRouter(prefix="/tenants/{tenant_id}/intake", tags=["intake-matches"])

Viewer = Annotated[ClientIntake, Depends(get_client_intake)]
Client = Annotated[ClientIntake, Depends(get_paid_intake)]


def _splits(client: ClientIntake) -> SplitDesk:
    if client.splits is None:
        raise ServiceUnavailableError("split review is not configured")
    return client.splits


def _matches(client: ClientIntake) -> MatchDesk:
    if client.matches is None:
        raise ServiceUnavailableError("matches and decisions are not configured")
    return client.matches


# ---- split review -------------------------------------------------------------------------


class SplitDocumentModel(BaseModel):
    index: int
    kind: str
    label: str
    pages: list[int]


class SplitPatientModel(BaseModel):
    case_id: UUID
    number: str
    part: int
    patient: str
    """The patient as the fax names them, or "Patient 2"."""
    stage: str
    stage_label: str
    state: str
    waiting: bool
    """It waits at "Check how the pages were sorted"."""
    documents: list[SplitDocumentModel]
    patient_match: PatientMatch = ""
    """existing, new, or empty before the patient step decided."""


class SplitResponse(BaseModel):
    fax_id: UUID
    page_count: int
    editable: bool
    why_not: str
    checking: bool
    patients: list[SplitPatientModel]
    kinds: dict[str, str]

    @classmethod
    def of(cls, view: SplitView) -> SplitResponse:
        return cls(
            fax_id=view.fax.id,
            page_count=view.fax.page_count,
            editable=view.editable,
            why_not=view.why_not,
            checking=view.checking,
            patients=[
                SplitPatientModel(
                    case_id=item.case.id,
                    number=item.case.number,
                    part=item.case.part,
                    patient=patient_words(item.case),
                    stage=item.case.stage,
                    stage_label=STAGE_LABEL[item.case.stage],
                    state=item.case.state,
                    waiting=item.waiting,
                    patient_match=patient_match(item.case),
                    documents=[
                        SplitDocumentModel(
                            index=index,
                            kind=document.kind,
                            label=DOCUMENT_LABEL[document.kind],
                            pages=list(document.pages),
                        )
                        for index, document in enumerate(item.documents)
                    ],
                )
                for item in view.cases
            ],
            kinds={str(kind): DOCUMENT_LABEL[kind] for kind in DOCUMENT_KINDS},
        )


class MovePageBody(BaseModel):
    page: int = Field(ge=1, le=10000)
    to_case: UUID
    to_document: int | None = Field(default=None, ge=0, le=1000)
    """The document's position on that order. None makes a new document."""
    kind: str = Field(default="", max_length=40)
    """For a new document: its type. Empty keeps the page's type."""


class AddPatientBody(BaseModel):
    pages: list[int] = Field(min_length=1, max_length=500)


class RetypeBody(BaseModel):
    document: int = Field(ge=0, le=1000)
    kind: str = Field(max_length=40)


class MergeBody(BaseModel):
    first: int = Field(ge=0, le=1000)
    second: int = Field(ge=0, le=1000)


class DivideBody(BaseModel):
    document: int = Field(ge=0, le=1000)
    at_page: int = Field(ge=1, le=10000)


class AddedPatientResponse(BaseModel):
    split: SplitResponse
    case_id: UUID
    number: str


@router.get("/cases/{case_id}/split", **SEE_ORDERS)
async def get_intake_split(case_id: UUID, client: Viewer) -> SplitResponse:
    """Every open order from this order's fax, each with its documents and pages."""
    return SplitResponse.of(await _splits(client).view(client.tenant_id, case_id))


@router.post("/cases/{case_id}/split/move", **CHANGE_ORDERS)
async def move_intake_split_page(
    case_id: UUID, body: MovePageBody, client: Client
) -> SplitResponse:
    """Move a page to another document or another patient's order from the same fax."""
    view = await _splits(client).move(
        client.tenant_id,
        client.actor.user_id,
        case_id,
        page=body.page,
        to_case=body.to_case,
        to_document=body.to_document,
        kind=body.kind,
    )
    return SplitResponse.of(view)


@router.post("/cases/{case_id}/split/patient", **CHANGE_ORDERS)
async def add_intake_split_patient(
    case_id: UUID, body: AddPatientBody, client: Client
) -> AddedPatientResponse:
    """Take these pages into a new order for another patient on the same fax."""
    view, created = await _splits(client).add_patient(
        client.tenant_id, client.actor.user_id, case_id, pages=body.pages
    )
    return AddedPatientResponse(
        split=SplitResponse.of(view), case_id=created.id, number=created.number
    )


@router.post("/cases/{case_id}/split/retype", **CHANGE_ORDERS)
async def retype_intake_split_document(
    case_id: UUID, body: RetypeBody, client: Client
) -> SplitResponse:
    view = await _splits(client).retype(
        client.tenant_id, client.actor.user_id, case_id, document=body.document, kind=body.kind
    )
    return SplitResponse.of(view)


@router.post("/cases/{case_id}/split/merge", **CHANGE_ORDERS)
async def merge_intake_split_documents(
    case_id: UUID, body: MergeBody, client: Client
) -> SplitResponse:
    view = await _splits(client).merge(
        client.tenant_id, client.actor.user_id, case_id, first=body.first, second=body.second
    )
    return SplitResponse.of(view)


@router.post("/cases/{case_id}/split/divide", **CHANGE_ORDERS)
async def divide_intake_split_document(
    case_id: UUID, body: DivideBody, client: Client
) -> SplitResponse:
    view = await _splits(client).divide(
        client.tenant_id,
        client.actor.user_id,
        case_id,
        document=body.document,
        at_page=body.at_page,
    )
    return SplitResponse.of(view)


@router.post("/cases/{case_id}/split/approve", **CHANGE_ORDERS)
async def approve_intake_split(case_id: UUID, client: Client) -> SplitResponse:
    """The split is right: the orders waiting for their sorting to be checked go on."""
    return SplitResponse.of(
        await _splits(client).approve(client.tenant_id, client.actor.user_id, case_id)
    )


# ---- matches and decisions ----------------------------------------------------------------


class DecisionModel(BaseModel):
    key: str
    label: str
    state: str
    state_label: str
    why: str
    from_fax: str
    in_system: str
    entry_id: str
    can_create: bool


class BranchModel(BaseModel):
    id: UUID
    name: str
    city: str
    state: str
    zip: str
    active: bool
    default: bool


class DecisionsResponse(BaseModel):
    headline: str
    needed: int
    auto: int
    person: int
    skipped: int
    pending: int
    blocking: str
    """Why the order cannot be approved yet. Empty when it can."""
    decisions: list[DecisionModel]
    branches: list[BranchModel]
    branch_method: str
    """How the branch was suggested: Nearest branch, Same zip code, Same zip area, Same
    state, Default branch. Empty when there are no branches."""

    @classmethod
    def of(cls, view: DecisionsView) -> DecisionsResponse:
        found = view.decisions
        return cls(
            headline=found.headline,
            needed=found.count("needed"),
            auto=found.count("auto"),
            person=found.count("person"),
            skipped=found.count("skipped"),
            pending=found.count("pending"),
            blocking=found.blocking_words,
            decisions=[
                DecisionModel(
                    key=item.key,
                    label=item.label,
                    state=item.state,
                    state_label=STATE_LABEL[item.state],
                    why=item.why,
                    from_fax=item.from_fax,
                    in_system=item.in_system,
                    entry_id=item.entry_id,
                    can_create=item.can_create,
                )
                for item in found.items
            ],
            branches=[
                BranchModel(
                    id=office.id,
                    name=office.name,
                    city=office.city,
                    state=office.state,
                    zip=office.zip,
                    active=office.active,
                    default=office.default,
                )
                for office in view.offices
            ],
            branch_method=METHOD_LABEL[view.suggestion.method] if view.suggestion else "",
        )


class DecideBody(BaseModel):
    action: str = Field(max_length=20)
    """choose, create, skip or reset."""
    entry_id: str = Field(default="", max_length=64)


@router.get("/cases/{case_id}/decisions", **SEE_ORDERS)
async def get_intake_decisions(case_id: UUID, client: Viewer) -> DecisionsResponse:
    """Every match decision on the order, with its state and why."""
    return DecisionsResponse.of(await _matches(client).view(client.tenant_id, case_id))


@router.post("/cases/{case_id}/decisions/{key}", **CHANGE_ORDERS)
async def decide_intake_match(
    case_id: UUID, key: str, body: DecideBody, client: Client
) -> DecisionsResponse:
    """A person's answer to one decision."""
    view = await _matches(client).decide(
        client.tenant_id,
        client.actor.user_id,
        case_id,
        key,
        action=body.action,
        entry_id=body.entry_id,
    )
    return DecisionsResponse.of(view)


# ---- the item catalogue -------------------------------------------------------------------


class CatalogueItemModel(BaseModel):
    id: UUID
    code: str
    name: str
    billing_code: str
    active: bool

    @classmethod
    def of(cls, item: CatalogueItem) -> CatalogueItemModel:
        return cls(
            id=item.id,
            code=item.code,
            name=item.name,
            billing_code=item.billing_code,
            active=item.active,
        )


class CatalogueLineModel(BaseModel):
    hcpcs: str
    units: int
    price_type: str
    state: str
    state_label: str
    reason: str
    item: CatalogueItemModel | None
    choices: list[CatalogueItemModel]


class CatalogueResponse(BaseModel):
    connected: bool
    has_order: bool
    lines: list[CatalogueLineModel]

    @classmethod
    def of(cls, view: CatalogueView) -> CatalogueResponse:
        items = view.order.items if view.order else ()
        return cls(
            connected=view.connected,
            has_order=view.order is not None,
            lines=[
                CatalogueLineModel(
                    hcpcs=line.hcpcs,
                    units=item.units,
                    price_type=item.price_type,
                    state=line.state,
                    state_label=LINE_STATE_LABEL[line.state],
                    reason=line.reason,
                    item=CatalogueItemModel.of(line.item) if line.item else None,
                    choices=[CatalogueItemModel.of(choice) for choice in line.choices],
                )
                for line, item in zip(view.lines, items, strict=True)
            ],
        )


class PickBody(BaseModel):
    hcpcs: str = Field(max_length=10)
    item_id: str = Field(default="", max_length=64)
    """An item id, `none` for no item, or empty to go back to the match."""


class CatalogueSearchResponse(BaseModel):
    items: list[CatalogueItemModel]


@router.get("/cases/{case_id}/catalogue", **SEE_ORDERS)
async def get_intake_catalogue(case_id: UUID, client: Viewer) -> CatalogueResponse:
    """Each order line and the item of the client's catalogue it is matched to."""
    return CatalogueResponse.of(await _matches(client).catalogue(client.tenant_id, case_id))


@router.post("/cases/{case_id}/catalogue", **CHANGE_ORDERS)
async def pick_intake_catalogue_item(
    case_id: UUID, body: PickBody, client: Client
) -> CatalogueResponse:
    view = await _matches(client).pick(
        client.tenant_id, client.actor.user_id, case_id, hcpcs=body.hcpcs, item_id=body.item_id
    )
    return CatalogueResponse.of(view)


@router.get("/catalogue", **SEE_ORDERS)
async def search_intake_catalogue(
    client: Viewer, q: Annotated[str, Query(max_length=100)] = ""
) -> CatalogueSearchResponse:
    found = await _matches(client).search_catalogue(client.tenant_id, q)
    return CatalogueSearchResponse(items=[CatalogueItemModel.of(item) for item in found])


# ---- the document filing map --------------------------------------------------------------


class FilingRowModel(BaseModel):
    kind: str
    label: str
    folder: str
    """The client's folder or label. Empty: filed under the type name."""
    filed_under: str


class FilingResponse(BaseModel):
    rows: list[FilingRowModel]


class FilingBody(BaseModel):
    folders: dict[str, str] = Field(default_factory=dict[str, str], max_length=40)


def _filing(pairs: tuple[tuple[str, str], ...]) -> FilingResponse:
    named = dict(pairs)
    return FilingResponse(
        rows=[
            FilingRowModel(
                kind=str(kind),
                label=DOCUMENT_LABEL[kind],
                folder=named.get(str(kind), ""),
                filed_under=filed_under(pairs, str(kind)),
            )
            for kind in DOCUMENT_KINDS
        ]
    )


@router.get("/filing", **SEE_SETTINGS)
async def get_intake_filing(client: Viewer) -> FilingResponse:
    """Where each kind of document is filed in the client's own system."""
    return _filing(await _matches(client).filing(client.tenant_id))


@router.put("/filing", **CHANGE_SETTINGS)
async def save_intake_filing(body: FilingBody, client: Client) -> FilingResponse:
    saved = await _matches(client).save_filing(
        client.tenant_id, client.actor.user_id, dict(body.folders)
    )
    return _filing(saved)
