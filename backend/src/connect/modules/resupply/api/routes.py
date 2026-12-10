"""Resupply over HTTP: programs, enrolments and their dates, cycles, the contact's answer
and the history of each.

Looking needs `resupply.see`; enrolling, pausing, stopping, moving a date and recording
the contact's answer need `resupply.change`; the programs need `resupply.settings.change`.
Every route names the organization in the path, the signed-in person must belong to it,
and a record of another organization is answered as not found. `legacy_id` is never
returned and nothing is deleted. The new address and insurance note a contact gave are
shown only on one cycle, never in a list.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.resupply.api.dependencies import ResupplyClient, get_resupply
from connect.modules.resupply.api.permissions import BROADCAST, CHANGE, SEE, SETTINGS
from connect.modules.resupply.application.ports import CandidateFilter, EnrolmentFilter
from connect.modules.resupply.application.service import (
    MAX_AUDIENCE,
    Audience,
    BulkResult,
    CycleQuestions,
    DueView,
    EnrolAudience,
    ProgramDraft,
)
from connect.modules.resupply.domain.cycles import (
    Confirmation,
    Cycle,
    CycleItem,
    CycleMove,
    CycleStatus,
)
from connect.modules.resupply.domain.detail import (
    NETWORK_LABEL,
    Network,
    OrderDetail,
    PriceLine,
)
from connect.modules.resupply.domain.due import DueItem
from connect.modules.resupply.domain.enrolments import Enrolment, EnrolmentMove, EnrolmentStatus
from connect.modules.resupply.domain.primary import (
    PRIMARY_ROLE_LABEL,
    PrimaryChange,
    PrimaryLine,
    PrimaryRole,
)
from connect.modules.resupply.domain.programs import Program, ProgramItem, item_role_of
from connect.modules.resupply.domain.questions import Answer, Question, QuestionSet
from connect.modules.resupply.domain.release import (
    CHECK_COVERAGE,
    CHECK_COVERAGE_LABEL,
    RELEASE_LABEL,
    ReleaseCheck,
    ReleaseSettings,
    check_coverage_of,
)

router = APIRouter(prefix="/tenants/{tenant_id}/resupply", tags=["resupply"])

Client = Annotated[ResupplyClient, Depends(get_resupply)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]
Search = Annotated[str, Query(max_length=80)]


# ---- programs ----------------------------------------------------------------------------


class ResupplyProgramItemModel(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    label: str = Field(default="", max_length=120)
    every_days: int = Field(ge=1, le=730)
    quantity: int = Field(default=1, ge=1, le=999)
    max_quantity: int = Field(default=1, ge=1, le=999)
    bundle: str = Field(default="", max_length=40)
    """Items with the same bundle name share one date (the latest of their dates), such as
    a humidifier and its water chamber. Empty for none."""
    role: Literal["", "mask", "tubing"] = ""
    """A mask or the tubing: an enrolment's primary of the role chooses one of them."""

    @classmethod
    def of(cls, item: ProgramItem) -> ResupplyProgramItemModel:
        return cls(
            code=item.code,
            label=item.label,
            every_days=item.every_days,
            quantity=item.quantity,
            max_quantity=item.max_quantity,
            bundle=item.bundle,
            role=item.role,
        )

    def draft(self) -> ProgramItem:
        return ProgramItem(
            code=self.code,
            label=self.label,
            every_days=self.every_days,
            quantity=self.quantity,
            max_quantity=max(self.max_quantity, self.quantity),
            bundle=self.bundle,
            role=item_role_of(self.role),
        )


class ResupplyProgramModel(BaseModel):
    id: UUID
    name: str
    items: list[ResupplyProgramItemModel]
    order_type: str
    lead_days: int
    attempts: int
    attempt_gap_days: int
    not_now_days: int
    requires_policy: bool
    active: bool
    created_at: datetime
    updated_at: datetime
    source: str

    @classmethod
    def of(cls, program: Program) -> ResupplyProgramModel:
        return cls(
            id=program.id,
            name=program.name,
            items=[ResupplyProgramItemModel.of(i) for i in program.items],
            order_type=program.order_type,
            lead_days=program.lead_days,
            attempts=program.attempts,
            attempt_gap_days=program.attempt_gap_days,
            not_now_days=program.not_now_days,
            requires_policy=program.requires_policy,
            active=program.active,
            created_at=program.created_at,
            updated_at=program.updated_at,
            source=program.source,
        )


class ResupplyProgramsResponse(BaseModel):
    programs: list[ResupplyProgramModel]
    """By name."""
    total: int


class ResupplyProgramBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    items: list[ResupplyProgramItemModel] = Field(min_length=1, max_length=40)
    order_type: str = Field(default="", max_length=40)
    lead_days: int = Field(default=7, ge=0, le=60)
    attempts: int = Field(default=3, ge=1, le=10)
    attempt_gap_days: int = Field(default=2, ge=1, le=30)
    not_now_days: int = Field(default=14, ge=1, le=180)
    requires_policy: bool = False

    def draft(self) -> ProgramDraft:
        return ProgramDraft(
            name=self.name,
            items=tuple(i.draft() for i in self.items),
            order_type=self.order_type,
            lead_days=self.lead_days,
            attempts=self.attempts,
            attempt_gap_days=self.attempt_gap_days,
            not_now_days=self.not_now_days,
            requires_policy=self.requires_policy,
        )


@router.get("/programs", **SEE)
async def list_resupply_programs(
    client: Client,
    q: Search = "",
    include_inactive: bool = False,
    limit: Limit = 50,
    offset: Offset = 0,
) -> ResupplyProgramsResponse:
    found, total = await client.resupply.programs(
        client.tenant_id, q=q, active_only=not include_inactive, limit=limit, offset=offset
    )
    return ResupplyProgramsResponse(
        programs=[ResupplyProgramModel.of(p) for p in found], total=total
    )


@router.post("/programs", **SETTINGS)
async def add_resupply_program(body: ResupplyProgramBody, client: Client) -> ResupplyProgramModel:
    return ResupplyProgramModel.of(
        await client.resupply.add_program(client.tenant_id, client.user_id, body.draft())
    )


@router.get("/programs/{program_id}", **SEE)
async def get_resupply_program(program_id: UUID, client: Client) -> ResupplyProgramModel:
    return ResupplyProgramModel.of(await client.resupply.program(client.tenant_id, program_id))


@router.put("/programs/{program_id}", **SETTINGS)
async def change_resupply_program(
    program_id: UUID, body: ResupplyProgramBody, client: Client
) -> ResupplyProgramModel:
    return ResupplyProgramModel.of(
        await client.resupply.change_program(
            client.tenant_id, client.user_id, program_id, body.draft()
        )
    )


@router.post("/programs/{program_id}/deactivate", **SETTINGS)
async def deactivate_resupply_program(program_id: UUID, client: Client) -> ResupplyProgramModel:
    return ResupplyProgramModel.of(
        await client.resupply.set_program_active(
            client.tenant_id, client.user_id, program_id, False
        )
    )


@router.post("/programs/{program_id}/reactivate", **SETTINGS)
async def reactivate_resupply_program(program_id: UUID, client: Client) -> ResupplyProgramModel:
    return ResupplyProgramModel.of(
        await client.resupply.set_program_active(client.tenant_id, client.user_id, program_id, True)
    )


# ---- enrolments --------------------------------------------------------------------------


class ResupplyEnrolmentItemModel(BaseModel):
    code: str
    not_before: date | None


class ResupplyPrimaryModel(BaseModel):
    role: PrimaryRole
    role_label: str
    code: str
    product: str
    size: str
    set_at: datetime | None = None
    set_by: UUID | None = None

    @classmethod
    def of(cls, line: PrimaryLine) -> ResupplyPrimaryModel:
        return cls(
            role=line.role,
            role_label=PRIMARY_ROLE_LABEL[line.role],
            code=line.code,
            product=line.product,
            size=line.size,
            set_at=line.set_at,
            set_by=line.set_by,
        )


class ResupplyEnrolmentModel(BaseModel):
    id: UUID
    program_id: UUID
    contact_id: UUID
    order_id: UUID | None
    branch_id: UUID | None
    status: EnrolmentStatus
    status_reason: str
    started_on: date
    next_due_on: date | None
    items: list[ResupplyEnrolmentItemModel]
    created_at: datetime
    updated_at: datetime
    source: str
    primary: list[ResupplyPrimaryModel] = Field(default_factory=list)
    """The contact's current mask and tubing, when a person set them."""

    @classmethod
    def of(cls, enrolment: Enrolment) -> ResupplyEnrolmentModel:
        return cls(
            id=enrolment.id,
            program_id=enrolment.program_id,
            contact_id=enrolment.contact_id,
            order_id=enrolment.order_id,
            branch_id=enrolment.branch_id,
            status=enrolment.status,
            status_reason=enrolment.status_reason,
            started_on=enrolment.started_on,
            next_due_on=enrolment.next_due_on,
            items=[
                ResupplyEnrolmentItemModel(code=i.code, not_before=i.not_before)
                for i in enrolment.items
            ],
            created_at=enrolment.created_at,
            updated_at=enrolment.updated_at,
            source=enrolment.source,
            primary=[ResupplyPrimaryModel.of(p) for p in enrolment.primary],
        )


class ResupplyEnrolmentsResponse(BaseModel):
    enrolments: list[ResupplyEnrolmentModel]
    """Soonest next date first."""
    total: int


class ResupplyEnrolBody(BaseModel):
    program_id: UUID
    contact_id: UUID
    order_id: UUID | None = None
    """The order the equipment came on."""
    codes: list[str] = Field(default_factory=list[str], max_length=40)
    """The program's items to take; all of them when empty."""
    branch_id: UUID | None = None


class ResupplyReasonBody(BaseModel):
    reason: str = Field(default="", max_length=500)


class ResupplyNextDateBody(BaseModel):
    day: date


class ResupplyEnrolmentMoveModel(BaseModel):
    from_status: EnrolmentStatus | None
    to_status: EnrolmentStatus
    at: datetime
    origin: str
    by_user: UUID | None
    reason: str

    @classmethod
    def of(cls, move: EnrolmentMove) -> ResupplyEnrolmentMoveModel:
        return cls(
            from_status=move.from_status,
            to_status=move.to_status,
            at=move.at,
            origin=move.origin,
            by_user=move.by_user,
            reason=move.reason,
        )


class ResupplyDueItemModel(BaseModel):
    code: str
    label: str
    last_delivered: date | None
    every_days: int
    eligible_on: date | None
    due_on: date | None
    quantity: int
    max_quantity: int
    payer_rule: bool

    @classmethod
    def of(cls, item: DueItem) -> ResupplyDueItemModel:
        return cls(
            code=item.code,
            label=item.label,
            last_delivered=item.last_delivered,
            every_days=item.every_days,
            eligible_on=item.eligible_on,
            due_on=item.due_on,
            quantity=item.quantity,
            max_quantity=item.max_quantity,
            payer_rule=item.payer_rule,
        )


class ResupplyDueResponse(BaseModel):
    today: date
    policy_in_force: bool
    held: str
    """Why the contact would not be asked today, or empty."""
    items: list[ResupplyDueItemModel]

    @classmethod
    def of(cls, view: DueView) -> ResupplyDueResponse:
        return cls(
            today=view.today,
            policy_in_force=view.policy.in_force,
            held=view.held,
            items=[ResupplyDueItemModel.of(i) for i in view.items],
        )


@router.get("/enrolments", **SEE)
async def list_resupply_enrolments(
    client: Client,
    q: Search = "",
    status: Annotated[list[EnrolmentStatus] | None, Query()] = None,
    program_id: UUID | None = None,
    contact_id: UUID | None = None,
    due_from: date | None = None,
    due_to: date | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> ResupplyEnrolmentsResponse:
    found, total = await client.resupply.enrolments(
        client.tenant_id,
        q=q,
        statuses=status or (),
        program_id=program_id,
        contact_id=contact_id,
        due_from=due_from,
        due_to=due_to,
        limit=limit,
        offset=offset,
    )
    return ResupplyEnrolmentsResponse(
        enrolments=[ResupplyEnrolmentModel.of(e) for e in found], total=total
    )


@router.post("/enrolments", **CHANGE)
async def add_resupply_enrolment(body: ResupplyEnrolBody, client: Client) -> ResupplyEnrolmentModel:
    return ResupplyEnrolmentModel.of(
        await client.resupply.enrol(
            client.tenant_id,
            client.user_id,
            program_id=body.program_id,
            contact_id=body.contact_id,
            order_id=body.order_id,
            codes=body.codes,
            branch_id=body.branch_id,
        )
    )


@router.get("/enrolments/{enrolment_id}", **SEE)
async def get_resupply_enrolment(enrolment_id: UUID, client: Client) -> ResupplyEnrolmentModel:
    return ResupplyEnrolmentModel.of(
        await client.resupply.enrolment(client.tenant_id, enrolment_id)
    )


@router.get("/enrolments/{enrolment_id}/due", **SEE)
async def get_resupply_enrolment_due(enrolment_id: UUID, client: Client) -> ResupplyDueResponse:
    return ResupplyDueResponse.of(await client.resupply.due(client.tenant_id, enrolment_id))


@router.get("/enrolments/{enrolment_id}/history", **SEE)
async def list_resupply_enrolment_history(
    enrolment_id: UUID, client: Client
) -> list[ResupplyEnrolmentMoveModel]:
    moves = await client.resupply.enrolment_history(client.tenant_id, enrolment_id)
    return [ResupplyEnrolmentMoveModel.of(m) for m in moves]


async def _move(
    client: ResupplyClient, enrolment_id: UUID, to: EnrolmentStatus, reason: str
) -> ResupplyEnrolmentModel:
    return ResupplyEnrolmentModel.of(
        await client.resupply.move_enrolment(
            client.tenant_id, enrolment_id, to, by=client.user_id, reason=reason
        )
    )


@router.post("/enrolments/{enrolment_id}/pause", **CHANGE)
async def pause_resupply_enrolment(
    enrolment_id: UUID, body: ResupplyReasonBody, client: Client
) -> ResupplyEnrolmentModel:
    return await _move(client, enrolment_id, "paused", body.reason)


@router.post("/enrolments/{enrolment_id}/resume", **CHANGE)
async def resume_resupply_enrolment(
    enrolment_id: UUID, body: ResupplyReasonBody, client: Client
) -> ResupplyEnrolmentModel:
    return await _move(client, enrolment_id, "active", body.reason)


@router.post("/enrolments/{enrolment_id}/stop", **CHANGE)
async def stop_resupply_enrolment(
    enrolment_id: UUID, body: ResupplyReasonBody, client: Client
) -> ResupplyEnrolmentModel:
    return await _move(client, enrolment_id, "stopped", body.reason)


@router.put("/enrolments/{enrolment_id}/items/{code}/next-date", **CHANGE)
async def set_resupply_next_date(
    enrolment_id: UUID, code: str, body: ResupplyNextDateBody, client: Client
) -> ResupplyEnrolmentModel:
    return ResupplyEnrolmentModel.of(
        await client.resupply.set_next_date(
            client.tenant_id, client.user_id, enrolment_id, code, body.day
        )
    )


# ---- cycles ------------------------------------------------------------------------------


class ResupplyCycleItemModel(BaseModel):
    code: str
    label: str
    eligible_on: date
    due_on: date
    quantity: int
    max_quantity: int
    confirmed_quantity: int | None
    product: str = ""
    """The product and size of the contact's primary mask or tubing, for that item."""

    @classmethod
    def of(cls, item: CycleItem) -> ResupplyCycleItemModel:
        return cls(
            code=item.code,
            label=item.label,
            eligible_on=item.eligible_on,
            due_on=item.due_on,
            quantity=item.quantity,
            max_quantity=item.max_quantity,
            confirmed_quantity=item.confirmed_quantity,
            product=item.product,
        )


class ResupplyCycleModel(BaseModel):
    id: UUID
    enrolment_id: UUID
    program_id: UUID
    contact_id: UUID
    branch_id: UUID | None
    status: CycleStatus
    due_on: date
    items: list[ResupplyCycleItemModel]
    attempts: int
    last_attempt_at: datetime | None
    escalated_at: datetime | None
    confirmed_at: datetime | None
    confirmed_by: str | None
    confirmed_by_user: UUID | None
    address_changed: bool
    insurance_changed: bool
    order_id: UUID | None
    next_on: date | None
    outcome_reason: str
    created_at: datetime
    updated_at: datetime
    source: str
    review_reason: str = ""
    """Why a person must look before the order is made (an answer asked for it)."""
    owner_id: UUID | None = None
    """Who owns the resupply order; its draft order gets them."""
    assignee_id: UUID | None = None
    """Who it is assigned to; its draft order gets them."""

    @classmethod
    def of(cls, cycle: Cycle) -> ResupplyCycleModel:
        return cls(
            id=cycle.id,
            enrolment_id=cycle.enrolment_id,
            program_id=cycle.program_id,
            contact_id=cycle.contact_id,
            branch_id=cycle.branch_id,
            status=cycle.status,
            due_on=cycle.due_on,
            items=[ResupplyCycleItemModel.of(i) for i in cycle.items],
            attempts=cycle.attempts,
            last_attempt_at=cycle.last_attempt_at,
            escalated_at=cycle.escalated_at,
            confirmed_at=cycle.confirmed_at,
            confirmed_by=cycle.confirmed_by,
            confirmed_by_user=cycle.confirmed_by_user,
            address_changed=cycle.address_changed,
            insurance_changed=cycle.insurance_changed,
            order_id=cycle.order_id,
            next_on=cycle.next_on,
            outcome_reason=cycle.outcome_reason,
            created_at=cycle.created_at,
            updated_at=cycle.updated_at,
            source=cycle.source,
            review_reason=cycle.review_reason,
            owner_id=cycle.owner_id,
            assignee_id=cycle.assignee_id,
        )


class ResupplyPriceLineModel(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    manufacturer: str = Field(default="", max_length=120)
    charge_cents: int | None = Field(default=None, ge=0, le=100_000_000)
    allowed_cents: int | None = Field(default=None, ge=0, le=100_000_000)
    reference: str = Field(default="", max_length=60)
    special_price: bool = False
    self_pay: bool = False

    @classmethod
    def of(cls, line: PriceLine) -> ResupplyPriceLineModel:
        return cls(
            code=line.code,
            manufacturer=line.manufacturer,
            charge_cents=line.charge_cents,
            allowed_cents=line.allowed_cents,
            reference=line.reference,
            special_price=line.special_price,
            self_pay=line.self_pay,
        )

    def draft(self) -> PriceLine:
        return PriceLine(
            code=self.code.strip().upper(),
            manufacturer=self.manufacturer,
            charge_cents=self.charge_cents,
            allowed_cents=self.allowed_cents,
            reference=self.reference,
            special_price=self.special_price,
            self_pay=self.self_pay,
        )


class ResupplyOrderDetailModel(BaseModel):
    """What a person set for the order before it is made. Doctors and the facility are
    `directory` entries; the marketing people are members of the organization."""

    stat: bool = False
    billing_on: date | None = None
    prescriber_id: UUID | None = None
    prescriber_name: str = ""
    prescriber_npi: str = ""
    rendering_id: UUID | None = None
    facility_id: UUID | None = None
    marketing_id: UUID | None = None
    secondary_marketing_id: UUID | None = None
    place_of_service: str = ""
    diagnoses: list[str] = Field(default_factory=list)
    """ICD-10 codes, at most four."""
    patient_resp: str = ""
    network: Network = ""
    network_label: str = ""
    lines: list[ResupplyPriceLineModel] = Field(default_factory=list)
    self_pay: bool = False
    """Every priced line is self pay: the order is made self pay."""

    @classmethod
    def of(cls, detail: OrderDetail) -> ResupplyOrderDetailModel:
        return cls(
            stat=detail.stat,
            billing_on=detail.billing_on,
            prescriber_id=detail.prescriber_id,
            prescriber_name=detail.prescriber_name,
            prescriber_npi=detail.prescriber_npi,
            rendering_id=detail.rendering_id,
            facility_id=detail.facility_id,
            marketing_id=detail.marketing_id,
            secondary_marketing_id=detail.secondary_marketing_id,
            place_of_service=detail.place_of_service,
            diagnoses=list(detail.diagnoses),
            patient_resp=detail.patient_resp,
            network=detail.network,
            network_label=NETWORK_LABEL.get(detail.network, ""),
            lines=[ResupplyPriceLineModel.of(line) for line in detail.lines],
            self_pay=detail.self_pay,
        )


class ResupplyCycleDetailModel(ResupplyCycleModel):
    new_address: str
    insurance_note: str
    confirmed_reference: str
    order_detail: ResupplyOrderDetailModel = Field(default_factory=ResupplyOrderDetailModel)

    @classmethod
    def detail(cls, cycle: Cycle) -> ResupplyCycleDetailModel:
        return cls(
            **ResupplyCycleModel.of(cycle).model_dump(),
            new_address=cycle.new_address,
            insurance_note=cycle.insurance_note,
            confirmed_reference=cycle.confirmed_reference,
            order_detail=ResupplyOrderDetailModel.of(cycle.detail),
        )


class ResupplyOrderDetailBody(BaseModel):
    """The owner, the assignee and the order's detail, replaced whole."""

    owner_id: UUID | None = None
    assignee_id: UUID | None = None
    stat: bool = False
    billing_on: date | None = None
    prescriber_id: UUID | None = None
    prescriber_name: str = Field(default="", max_length=120)
    prescriber_npi: str = Field(default="", max_length=10)
    rendering_id: UUID | None = None
    facility_id: UUID | None = None
    marketing_id: UUID | None = None
    secondary_marketing_id: UUID | None = None
    place_of_service: str = Field(default="", max_length=2)
    diagnoses: list[str] = Field(default_factory=list, max_length=4)
    patient_resp: str = Field(default="", max_length=40)
    network: Network = ""
    lines: list[ResupplyPriceLineModel] = Field(default_factory=list, max_length=40)

    def draft(self) -> OrderDetail:
        return OrderDetail(
            stat=self.stat,
            billing_on=self.billing_on,
            prescriber_id=self.prescriber_id,
            prescriber_name=self.prescriber_name,
            prescriber_npi=self.prescriber_npi,
            rendering_id=self.rendering_id,
            facility_id=self.facility_id,
            marketing_id=self.marketing_id,
            secondary_marketing_id=self.secondary_marketing_id,
            place_of_service=self.place_of_service,
            diagnoses=tuple(self.diagnoses),
            patient_resp=self.patient_resp,
            network=self.network,
            lines=tuple(line.draft() for line in self.lines),
        )


class ResupplyAddItemBody(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    """The HCPCS code."""
    label: str = Field(default="", max_length=120)
    """The product."""
    quantity: int = Field(default=1, ge=1, le=999)


class ResupplyCyclesResponse(BaseModel):
    cycles: list[ResupplyCycleModel]
    """Soonest first."""
    total: int


class ResupplyQuantityModel(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    quantity: int = Field(ge=0, le=999)


class ResupplyAnswerBody(BaseModel):
    question_set_id: UUID
    key: str = Field(min_length=1, max_length=40)
    answer: str = Field(min_length=1, max_length=300)


class ResupplyConfirmBody(BaseModel):
    """What the contact said they need, as a staff member records it."""

    items: list[ResupplyQuantityModel] = Field(min_length=1, max_length=40)
    address_changed: bool = False
    new_address: str = Field(default="", max_length=300)
    insurance_changed: bool = False
    insurance_note: str = Field(default="", max_length=500)
    reference: str = Field(default="", max_length=200)
    """How the contact answered (a call, a reply)."""
    answers: list[ResupplyAnswerBody] = Field(default_factory=list, max_length=200)
    """Answers to the cycle's questions, given with the confirmation."""


class ResupplyNotNowBody(BaseModel):
    day: date | None = None
    reason: str = Field(default="", max_length=500)


class ResupplyCycleMoveModel(BaseModel):
    from_status: CycleStatus | None
    to_status: CycleStatus
    at: datetime
    origin: str
    by_user: UUID | None
    reason: str

    @classmethod
    def of(cls, move: CycleMove) -> ResupplyCycleMoveModel:
        return cls(
            from_status=move.from_status,
            to_status=move.to_status,
            at=move.at,
            origin=move.origin,
            by_user=move.by_user,
            reason=move.reason,
        )


@router.get("/cycles", **SEE)
async def list_resupply_cycles(
    client: Client,
    q: Search = "",
    status: Annotated[list[CycleStatus] | None, Query()] = None,
    enrolment_id: UUID | None = None,
    contact_id: UUID | None = None,
    due_from: date | None = None,
    due_to: date | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> ResupplyCyclesResponse:
    found, total = await client.resupply.cycles(
        client.tenant_id,
        q=q,
        statuses=status or (),
        enrolment_id=enrolment_id,
        contact_id=contact_id,
        due_from=due_from,
        due_to=due_to,
        limit=limit,
        offset=offset,
    )
    return ResupplyCyclesResponse(cycles=[ResupplyCycleModel.of(c) for c in found], total=total)


@router.get("/cycles/{cycle_id}", **SEE)
async def get_resupply_cycle(cycle_id: UUID, client: Client) -> ResupplyCycleDetailModel:
    return ResupplyCycleDetailModel.detail(await client.resupply.cycle(client.tenant_id, cycle_id))


@router.get("/cycles/{cycle_id}/history", **SEE)
async def list_resupply_cycle_history(
    cycle_id: UUID, client: Client
) -> list[ResupplyCycleMoveModel]:
    moves = await client.resupply.cycle_history(client.tenant_id, cycle_id)
    return [ResupplyCycleMoveModel.of(m) for m in moves]


@router.post("/cycles/{cycle_id}/confirm", **CHANGE)
async def confirm_resupply_cycle(
    cycle_id: UUID, body: ResupplyConfirmBody, client: Client
) -> ResupplyCycleDetailModel:
    """Record what the contact needs; the draft order is made once, at the same time."""
    cycle = await client.resupply.confirm(
        client.tenant_id,
        cycle_id,
        Confirmation(
            by="person",
            quantities=tuple((i.code, i.quantity) for i in body.items),
            address_changed=body.address_changed,
            new_address=body.new_address,
            insurance_changed=body.insurance_changed,
            insurance_note=body.insurance_note,
            reference=body.reference,
            answers=tuple((a.question_set_id, a.key, a.answer) for a in body.answers),
        ),
        by=client.user_id,
    )
    return ResupplyCycleDetailModel.detail(cycle)


@router.post("/cycles/{cycle_id}/decline", **CHANGE)
async def decline_resupply_cycle(
    cycle_id: UUID, body: ResupplyReasonBody, client: Client
) -> ResupplyCycleModel:
    return ResupplyCycleModel.of(
        await client.resupply.decline(
            client.tenant_id, cycle_id, by=client.user_id, reason=body.reason
        )
    )


@router.post("/cycles/{cycle_id}/not-now", **CHANGE)
async def not_now_resupply_cycle(
    cycle_id: UUID, body: ResupplyNotNowBody, client: Client
) -> ResupplyCycleModel:
    return ResupplyCycleModel.of(
        await client.resupply.not_now(
            client.tenant_id, cycle_id, by=client.user_id, day=body.day, reason=body.reason
        )
    )


@router.put("/cycles/{cycle_id}/detail", **CHANGE)
async def set_resupply_cycle_detail(
    cycle_id: UUID, body: ResupplyOrderDetailBody, client: Client
) -> ResupplyCycleDetailModel:
    """The owner, the assignee and the order's detail of a cycle still in hand; the draft
    order is made with the owner, the assignee, the ordering doctor and the charges."""
    cycle = await client.resupply.set_detail(
        client.tenant_id,
        cycle_id,
        owner_id=body.owner_id,
        assignee_id=body.assignee_id,
        detail=body.draft(),
    )
    return ResupplyCycleDetailModel.detail(cycle)


@router.post("/cycles/{cycle_id}/items", **CHANGE)
async def add_resupply_cycle_item(
    cycle_id: UUID, body: ResupplyAddItemBody, client: Client
) -> ResupplyCycleDetailModel:
    """Add a product to a cycle not yet answered (the old "Add Product")."""
    cycle = await client.resupply.add_item(
        client.tenant_id, cycle_id, code=body.code, label=body.label, quantity=body.quantity
    )
    return ResupplyCycleDetailModel.detail(cycle)


@router.post("/cycles/{cycle_id}/cancel", **CHANGE)
async def cancel_resupply_cycle(
    cycle_id: UUID, body: ResupplyReasonBody, client: Client
) -> ResupplyCycleModel:
    return ResupplyCycleModel.of(
        await client.resupply.cancel(
            client.tenant_id, cycle_id, by=client.user_id, reason=body.reason
        )
    )


# ---- coverage before the order (`domain/release.py`) -------------------------------------


class ResupplyChoiceModel(BaseModel):
    key: str
    label: str


class ResupplyReleaseSettingsModel(BaseModel):
    check_coverage: str
    """`default` (on when eligibility is connected), `on` or `off`."""
    label: str = ""
    on: bool = False
    """Whether coverage is checked now, with eligibility connected or not."""
    eligibility_connected: bool = False
    choices: list[ResupplyChoiceModel] = Field(default_factory=list)


class ResupplyReleaseSettingsBody(BaseModel):
    check_coverage: str = Field(max_length=10)


class ResupplyReleaseCheckModel(BaseModel):
    cycle_id: UUID
    checked_at: datetime
    outcome: str
    outcome_label: str
    coverage: str
    reason: str
    payer_id: str
    check_id: UUID | None = None
    by: UUID | None = None

    @classmethod
    def of(cls, check: ReleaseCheck) -> ResupplyReleaseCheckModel:
        return cls(
            cycle_id=check.cycle_id,
            checked_at=check.checked_at,
            outcome=check.outcome,
            outcome_label=RELEASE_LABEL[check.outcome],
            coverage=check.coverage,
            reason=check.reason,
            payer_id=check.payer_id,
            check_id=check.check_id,
            by=check.by,
        )


class ResupplyReleaseResponse(BaseModel):
    check: ResupplyReleaseCheckModel | None = None
    ordered: bool = False


class ResupplyReleaseBody(BaseModel):
    override_reason: str = Field(default="", max_length=500)
    """Empty: check the coverage again. Set: make the order without the check."""


def _release_settings(found: ReleaseSettings, connected: bool) -> ResupplyReleaseSettingsModel:
    return ResupplyReleaseSettingsModel(
        check_coverage=found.check_coverage,
        label=CHECK_COVERAGE_LABEL[found.check_coverage],
        on=found.on(connected),
        eligibility_connected=connected,
        choices=[ResupplyChoiceModel(key=k, label=CHECK_COVERAGE_LABEL[k]) for k in CHECK_COVERAGE],
    )


@router.get("/settings/release", **SEE)
async def get_resupply_release_settings(client: Client) -> ResupplyReleaseSettingsModel:
    """Whether coverage is checked before a confirmed cycle's order is made."""
    found, connected = await client.resupply.release_settings(client.tenant_id)
    return _release_settings(found, connected)


@router.put("/settings/release", **SETTINGS)
async def save_resupply_release_settings(
    body: ResupplyReleaseSettingsBody, client: Client
) -> ResupplyReleaseSettingsModel:
    found, connected = await client.resupply.save_release_settings(
        client.tenant_id, client.user_id, check_coverage_of(body.check_coverage)
    )
    return _release_settings(found, connected)


@router.get("/cycles/{cycle_id}/release", **SEE)
async def get_resupply_cycle_release(cycle_id: UUID, client: Client) -> ResupplyReleaseResponse:
    """The latest coverage check before this cycle's order, if there was one."""
    cycle = await client.resupply.cycle(client.tenant_id, cycle_id)
    found = await client.resupply.release_check(client.tenant_id, cycle_id)
    return ResupplyReleaseResponse(
        check=ResupplyReleaseCheckModel.of(found) if found else None,
        ordered=cycle.order_id is not None,
    )


@router.post("/cycles/{cycle_id}/release", **CHANGE)
async def release_resupply_cycle(
    cycle_id: UUID, body: ResupplyReleaseBody, client: Client
) -> ResupplyReleaseResponse:
    """Check the coverage again and make the order; with a reason, make it without."""
    cycle = await client.resupply.release(
        client.tenant_id, cycle_id, by=client.user_id, override_reason=body.override_reason
    )
    found = await client.resupply.release_check(client.tenant_id, cycle_id)
    return ResupplyReleaseResponse(
        check=ResupplyReleaseCheckModel.of(found) if found else None,
        ordered=cycle.order_id is not None,
    )


# ---- summary counts ------------------------------------------------------------------------


class ResupplySummaryResponse(BaseModel):
    cycles: dict[str, int]
    """Cycles in each status."""
    enrolments: dict[str, int]
    """Enrolments in each status."""
    due_week: int
    """Active enrolments with an item due within seven days, or overdue."""
    due_month: int
    """Active enrolments with an item due within thirty days, or overdue."""
    waiting_order: int
    """Confirmed cycles still without their order."""
    review: int
    """Confirmed cycles an answer asked a person to look at."""


@router.get("/summary", **SEE)
async def get_resupply_summary(client: Client) -> ResupplySummaryResponse:
    found = await client.resupply.summary(client.tenant_id)
    return ResupplySummaryResponse(
        cycles=dict(found.cycles),
        enrolments=dict(found.enrolments),
        due_week=found.due_week,
        due_month=found.due_month,
        waiting_order=found.waiting_order,
        review=found.review,
    )


# ---- question sets -------------------------------------------------------------------------


class ResupplyQuestionModel(BaseModel):
    key: str = Field(min_length=1, max_length=40)
    text: str = Field(min_length=1, max_length=300)
    kind: Literal["yes_no", "number", "choice", "text"] = "yes_no"
    choices: list[str] = Field(default_factory=list, max_length=6)
    required: bool = True
    item_code: str = Field(default="", max_length=20)
    """The item the question is about."""
    skip_on: str = Field(default="", max_length=60)
    """The answer that leaves `item_code` out of the order."""
    person_on: str = Field(default="", max_length=60)
    """The answer that holds the order until a person has looked."""

    @classmethod
    def of(cls, question: Question) -> ResupplyQuestionModel:
        return cls(
            key=question.key,
            text=question.text,
            kind=question.kind,
            choices=list(question.choices),
            required=question.required,
            item_code=question.item_code,
            skip_on=question.skip_on,
            person_on=question.person_on,
        )

    def draft(self) -> Question:
        return Question(
            key=self.key,
            text=self.text,
            kind=self.kind,
            choices=tuple(self.choices),
            required=self.required,
            item_code=self.item_code,
            skip_on=self.skip_on,
            person_on=self.person_on,
        )


class ResupplyQuestionSetModel(BaseModel):
    id: UUID
    name: str
    codes: list[str]
    """The items it is for; empty for every item."""
    payer_id: str
    """The payer it is for; empty for every payer."""
    order_types: list[str] = Field(default_factory=list)
    """The order types it is for; empty for every order type."""
    questions: list[ResupplyQuestionModel]
    active: bool
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, found: QuestionSet) -> ResupplyQuestionSetModel:
        return cls(
            id=found.id,
            name=found.name,
            codes=list(found.codes),
            payer_id=found.payer_id,
            order_types=list(found.order_types),
            questions=[ResupplyQuestionModel.of(q) for q in found.questions],
            active=found.active,
            created_at=found.created_at,
            updated_at=found.updated_at,
        )


class ResupplyQuestionSetsResponse(BaseModel):
    question_sets: list[ResupplyQuestionSetModel]
    """By name."""


class ResupplyQuestionSetBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    codes: list[str] = Field(default_factory=list, max_length=40)
    payer_id: str = Field(default="", max_length=80)
    order_types: list[str] = Field(default_factory=list, max_length=20)
    """The order types it is for (codes of the order type list); empty for every one."""
    questions: list[ResupplyQuestionModel] = Field(min_length=1, max_length=20)
    active: bool = True

    def draft(self) -> QuestionSet:
        now = datetime.now(UTC)
        return QuestionSet(
            id=uuid4(),
            tenant_id=uuid4(),
            name=self.name,
            questions=tuple(q.draft() for q in self.questions),
            created_at=now,
            updated_at=now,
            codes=tuple(self.codes),
            payer_id=self.payer_id,
            order_types=tuple(self.order_types),
            active=self.active,
        )


@router.get("/question-sets", **SEE)
async def list_resupply_question_sets(client: Client) -> ResupplyQuestionSetsResponse:
    found = await client.resupply.question_sets(client.tenant_id)
    return ResupplyQuestionSetsResponse(
        question_sets=[ResupplyQuestionSetModel.of(s) for s in found]
    )


@router.post("/question-sets", **SETTINGS)
async def add_resupply_question_set(
    body: ResupplyQuestionSetBody, client: Client
) -> ResupplyQuestionSetModel:
    return ResupplyQuestionSetModel.of(
        await client.resupply.save_question_set(client.tenant_id, client.user_id, body.draft())
    )


@router.get("/question-sets/{set_id}", **SEE)
async def get_resupply_question_set(set_id: UUID, client: Client) -> ResupplyQuestionSetModel:
    return ResupplyQuestionSetModel.of(await client.resupply.question_set(client.tenant_id, set_id))


@router.put("/question-sets/{set_id}", **SETTINGS)
async def change_resupply_question_set(
    set_id: UUID, body: ResupplyQuestionSetBody, client: Client
) -> ResupplyQuestionSetModel:
    """A change applies to the questions asked from now; answers already given keep the
    question as it was asked. Turn a set off with `active` false; nothing is deleted."""
    return ResupplyQuestionSetModel.of(
        await client.resupply.save_question_set(
            client.tenant_id, client.user_id, body.draft(), set_id=set_id
        )
    )


# ---- a cycle's questions and answers -------------------------------------------------------


class ResupplyAnswerModel(BaseModel):
    question_set_id: UUID
    key: str
    question: str
    """The question as it was asked."""
    answer: str
    effect: str
    """none, skip_item (the item is left out) or needs_person (the order waits for a
    person)."""
    item_code: str
    answered_by: str
    """person or contact."""
    by_user: UUID | None
    reference: str
    answered_at: datetime

    @classmethod
    def of(cls, answer: Answer) -> ResupplyAnswerModel:
        return cls(
            question_set_id=answer.question_set_id,
            key=answer.question_key,
            question=answer.question,
            answer=answer.answer,
            effect=answer.effect,
            item_code=answer.item_code,
            answered_by=answer.answered_by,
            by_user=answer.by_user,
            reference=answer.reference,
            answered_at=answer.answered_at,
        )


class ResupplyNextQuestionModel(BaseModel):
    question_set_id: UUID
    question: ResupplyQuestionModel


class ResupplyCycleQuestionsResponse(BaseModel):
    question_sets: list[ResupplyQuestionSetModel]
    """The sets asked of this cycle (its items and the contact's payer), in order."""
    answers: list[ResupplyAnswerModel]
    next: ResupplyNextQuestionModel | None
    """The next required question with no answer yet; None when all are answered."""

    @classmethod
    def of(cls, found: CycleQuestions) -> ResupplyCycleQuestionsResponse:
        return cls(
            question_sets=[ResupplyQuestionSetModel.of(s) for s in found.sets],
            answers=[ResupplyAnswerModel.of(a) for a in found.answers],
            next=ResupplyNextQuestionModel(
                question_set_id=found.next[0].id,
                question=ResupplyQuestionModel.of(found.next[1]),
            )
            if found.next is not None
            else None,
        )


@router.get("/cycles/{cycle_id}/questions", **SEE)
async def get_resupply_cycle_questions(
    cycle_id: UUID, client: Client
) -> ResupplyCycleQuestionsResponse:
    return ResupplyCycleQuestionsResponse.of(
        await client.resupply.cycle_questions(client.tenant_id, cycle_id)
    )


class ResupplyOneAnswerBody(ResupplyAnswerBody):
    reference: str = Field(default="", max_length=200)
    """How the contact answered (a call)."""


@router.post("/cycles/{cycle_id}/answers", **CHANGE)
async def answer_resupply_question(
    cycle_id: UUID, body: ResupplyOneAnswerBody, client: Client
) -> ResupplyCycleQuestionsResponse:
    """A staff member records the contact's answer to one question of an open cycle."""
    return ResupplyCycleQuestionsResponse.of(
        await client.resupply.answer(
            client.tenant_id,
            cycle_id,
            set_id=body.question_set_id,
            key=body.key,
            value=body.answer,
            by="person",
            by_user=client.user_id,
            reference=body.reference,
        )
    )


# ---- many at once --------------------------------------------------------------------------


class ResupplyBulkResultModel(BaseModel):
    target: UUID
    """The contact or enrolment it was for."""
    done: UUID | None
    """The enrolment made or moved; None when it was not done."""
    problem: str
    """Why it was not done."""

    @classmethod
    def of(cls, result: BulkResult) -> ResupplyBulkResultModel:
        return cls(target=result.target, done=result.done, problem=result.problem)


class ResupplyBulkResponse(BaseModel):
    results: list[ResupplyBulkResultModel]
    done: int
    not_done: int

    @classmethod
    def of(cls, results: list[BulkResult]) -> ResupplyBulkResponse:
        done = sum(1 for r in results if r.done is not None)
        return cls(
            results=[ResupplyBulkResultModel.of(r) for r in results],
            done=done,
            not_done=len(results) - done,
        )


class ResupplyBulkEnrolBody(BaseModel):
    program_id: UUID
    contact_ids: list[UUID] = Field(min_length=1, max_length=500)
    codes: list[str] = Field(default_factory=list, max_length=40)
    """The program's items each enrolment takes; empty for all of them."""


class ResupplyBulkStatusBody(BaseModel):
    enrolment_ids: list[UUID] = Field(min_length=1, max_length=500)
    to: Literal["active", "paused", "stopped"]
    reason: str = Field(default="", max_length=500)


@router.post("/enrolments/bulk", **CHANGE)
async def enrol_many_in_resupply(
    body: ResupplyBulkEnrolBody, client: Client
) -> ResupplyBulkResponse:
    """Enrol many contacts in one program. One that cannot be enrolled says why; the rest
    are enrolled."""
    return ResupplyBulkResponse.of(
        await client.resupply.enrol_many(
            client.tenant_id,
            client.user_id,
            program_id=body.program_id,
            contact_ids=body.contact_ids,
            codes=body.codes,
        )
    )


@router.post("/enrolments/bulk-status", **CHANGE)
async def move_many_resupply_enrolments(
    body: ResupplyBulkStatusBody, client: Client
) -> ResupplyBulkResponse:
    """Pause, stop or resume many enrolments with one reason (needed to pause or stop)."""
    return ResupplyBulkResponse.of(
        await client.resupply.move_many(
            client.tenant_id,
            client.user_id,
            enrolment_ids=body.enrolment_ids,
            to=body.to,
            reason=body.reason,
        )
    )


# ---- the primary mask and tubing -----------------------------------------------------------


class ResupplyPrimaryBody(BaseModel):
    code: str = Field(default="", max_length=20)
    """The item of the enrolment; empty clears the primary."""
    product: str = Field(default="", max_length=120)
    size: str = Field(default="", max_length=40)
    reason: str = Field(default="", max_length=500)


class ResupplyPrimaryChangeModel(BaseModel):
    role: PrimaryRole
    at: datetime
    before: ResupplyPrimaryModel | None
    after: ResupplyPrimaryModel | None
    by_user: UUID | None
    reason: str

    @classmethod
    def of(cls, change: PrimaryChange) -> ResupplyPrimaryChangeModel:
        return cls(
            role=change.role,
            at=change.at,
            before=ResupplyPrimaryModel.of(change.before) if change.before else None,
            after=ResupplyPrimaryModel.of(change.after) if change.after else None,
            by_user=change.by_user,
            reason=change.reason,
        )


@router.put("/enrolments/{enrolment_id}/primary/{role}", **CHANGE)
async def set_resupply_primary(
    enrolment_id: UUID, role: PrimaryRole, body: ResupplyPrimaryBody, client: Client
) -> ResupplyEnrolmentModel:
    """Set or clear the contact's current mask or tubing. From the next cycle only that
    item of the role is asked about and ordered, with its product and size."""
    return ResupplyEnrolmentModel.of(
        await client.resupply.set_primary(
            client.tenant_id,
            client.user_id,
            enrolment_id,
            role,
            code=body.code,
            product=body.product,
            size=body.size,
            reason=body.reason,
        )
    )


@router.get("/enrolments/{enrolment_id}/primary/history", **SEE)
async def list_resupply_primary_history(
    enrolment_id: UUID, client: Client
) -> list[ResupplyPrimaryChangeModel]:
    found = await client.resupply.primary_history(client.tenant_id, enrolment_id)
    return [ResupplyPrimaryChangeModel.of(c) for c in found]


# ---- an audience from a filter --------------------------------------------------------------


class ResupplyAudienceFilter(BaseModel):
    q: str = Field(default="", max_length=80)
    statuses: list[EnrolmentStatus] = Field(default_factory=list, max_length=3)
    program_id: UUID | None = None
    branch_id: UUID | None = None
    due_from: date | None = None
    due_to: date | None = None
    code: str = Field(default="", max_length=20)
    payer_id: str = Field(default="", max_length=80)

    def where(self) -> EnrolmentFilter:
        return EnrolmentFilter(
            q=self.q,
            statuses=tuple(self.statuses),
            program_id=self.program_id,
            branch_id=self.branch_id,
            due_from=self.due_from,
            due_to=self.due_to,
            code=self.code,
            payer_id=self.payer_id,
        )


class ResupplyAudienceResponse(BaseModel):
    count: int
    """Enrolments the filter matches now (at most the most)."""
    contacts: int
    """Different contacts among them."""
    too_many: bool
    """More than the most match: narrow the filter."""
    most: int
    sample: list[ResupplyEnrolmentModel]
    """The first few, soonest next date first."""

    @classmethod
    def of(cls, found: Audience) -> ResupplyAudienceResponse:
        return cls(
            count=found.count,
            contacts=len(found.contact_ids),
            too_many=found.too_many,
            most=MAX_AUDIENCE,
            sample=[ResupplyEnrolmentModel.of(e) for e in found.enrolments[:20]],
        )


class ResupplyAudienceStatusBody(BaseModel):
    filter: ResupplyAudienceFilter
    to: Literal["active", "paused", "stopped"]
    reason: str = Field(default="", max_length=500)
    expected: int = Field(ge=1, le=MAX_AUDIENCE)
    """The count the person saw; a different count now refuses."""


class ResupplyAudienceBroadcastBody(BaseModel):
    filter: ResupplyAudienceFilter
    name: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=1600)
    purpose: Literal["care", "marketing"] = "care"
    expected: int = Field(ge=1, le=MAX_AUDIENCE)


class ResupplyAudienceBroadcastResponse(BaseModel):
    broadcast_id: UUID
    """The draft in messaging; a second person approves it there."""
    contacts: int


@router.post("/enrolments/audience", **SEE)
async def preview_resupply_audience(
    body: ResupplyAudienceFilter, client: Client
) -> ResupplyAudienceResponse:
    """How many enrolments a filter matches now. Nothing is changed."""
    return ResupplyAudienceResponse.of(
        await client.resupply.audience(client.tenant_id, body.where())
    )


@router.post("/enrolments/audience/status", **CHANGE)
async def move_resupply_audience(
    body: ResupplyAudienceStatusBody, client: Client
) -> ResupplyBulkResponse:
    """Pause, stop or resume every enrolment the filter matches, once a person confirmed
    the count they saw."""
    return ResupplyBulkResponse.of(
        await client.resupply.move_audience(
            client.tenant_id,
            client.user_id,
            body.filter.where(),
            to=body.to,
            reason=body.reason,
            expected=body.expected,
        )
    )


@router.post("/enrolments/audience/broadcast", **BROADCAST)
async def broadcast_resupply_audience(
    body: ResupplyAudienceBroadcastBody, client: Client
) -> ResupplyAudienceBroadcastResponse:
    """A draft broadcast in messaging to the contacts the filter matches. Nothing goes until
    a second person approves it there."""
    made, contacts = await client.resupply.broadcast_audience(
        client.tenant_id,
        client.user_id,
        body.filter.where(),
        name=body.name,
        body=body.body,
        purpose=body.purpose,
        expected=body.expected,
    )
    return ResupplyAudienceBroadcastResponse(broadcast_id=made, contacts=contacts)


class ResupplyEnrolFilter(BaseModel):
    program_id: UUID
    order_type: str = Field(default="", max_length=40)
    code: str = Field(default="", max_length=20)
    branch_id: UUID | None = None
    ordered_from: date | None = None
    ordered_to: date | None = None
    payer_id: str = Field(default="", max_length=80)

    def where(self) -> CandidateFilter:
        return CandidateFilter(
            order_type=self.order_type,
            code=self.code,
            branch_id=self.branch_id,
            ordered_from=self.ordered_from,
            ordered_to=self.ordered_to,
            payer_id=self.payer_id,
        )


class ResupplyEnrolAudienceResponse(BaseModel):
    count: int
    """Contacts with a fitting order who are not in the program yet."""
    already: int
    """Contacts who fit but are already enrolled."""
    too_many: bool
    most: int

    @classmethod
    def of(cls, found: EnrolAudience) -> ResupplyEnrolAudienceResponse:
        return cls(
            count=found.count, already=found.already, too_many=found.too_many, most=MAX_AUDIENCE
        )


class ResupplyEnrolMatchingBody(BaseModel):
    filter: ResupplyEnrolFilter
    codes: list[str] = Field(default_factory=list, max_length=40)
    expected: int = Field(ge=1, le=MAX_AUDIENCE)


@router.post("/enrolments/audience/enrol-preview", **SEE)
async def preview_resupply_enrol_audience(
    body: ResupplyEnrolFilter, client: Client
) -> ResupplyEnrolAudienceResponse:
    """How many contacts with a fitting order would be enrolled. Nothing is changed."""
    return ResupplyEnrolAudienceResponse.of(
        await client.resupply.enrol_audience(client.tenant_id, body.program_id, body.where())
    )


@router.post("/enrolments/audience/enrol", **CHANGE)
async def enrol_resupply_audience(
    body: ResupplyEnrolMatchingBody, client: Client
) -> ResupplyBulkResponse:
    """Enrol every contact the filter matches, each with the order that fits, once a person
    confirmed the count they saw."""
    return ResupplyBulkResponse.of(
        await client.resupply.enrol_matching(
            client.tenant_id,
            client.user_id,
            body.filter.program_id,
            body.filter.where(),
            expected=body.expected,
            codes=body.codes,
        )
    )
