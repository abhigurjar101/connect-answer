"""People's queues, filing on an existing order, patient match details and order item
details over HTTP: `/tenants/{id}/intake/queues`, `/cases/{case_id}/take|give|item-details`
and `/needs/{item_id}/order-match|match-details`, and reopening a closed order:
`GET /cases/{case_id}/reopen`, `POST /orders/{order_id}/reopen`.

Looking needs Intake's orders read permission. Taking or giving an order needs the orders
write permission. Saving the queues needs Intake's settings write permission and an owner
or administrator. The match details hold patient data: shown, never logged. Reopening an
order needs the orders write permission and an owner or administrator (a manager), within
90 days of its closing, with a reason.
"""

from __future__ import annotations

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
from connect.modules.intake.api.permissions import CHANGE_ORDERS, CHANGE_SETTINGS, SEE_ORDERS
from connect.modules.intake.application.queues import QueueDesk, QueueSettings
from connect.modules.intake.domain.queue import case_status
from connect.modules.intake.domain.reopen import MAX_REASON, REOPEN_DAYS, ReopenRule
from connect.modules.intake.domain.work_queues import SYSTEM_LABEL, StaffQueue, queue_key
from connect.platform.common.errors import ServiceUnavailableError, ValidationError

router = APIRouter(prefix="/tenants/{tenant_id}/intake", tags=["intake-queues"])

Viewer = Annotated[ClientIntake, Depends(get_client_intake)]
Client = Annotated[ClientIntake, Depends(get_paid_intake)]


def _desk(client: ClientIntake) -> QueueDesk:
    if client.queues is None:
        raise ServiceUnavailableError("the queues are not set up here")
    return client.queues


# ---- queues ---------------------------------------------------------------------------


class StaffQueueModel(BaseModel):
    key: str
    name: str = Field(max_length=200)
    members: list[UUID] = Field(default_factory=list[UUID], max_length=200)


class QueueStatusModel(BaseModel):
    key: str
    label: str
    open: bool
    next_action: str
    queue: str
    """The queue key, or empty when Intake works it by itself ("System")."""


class QueueWorkerModel(BaseModel):
    user_id: UUID
    name: str


class QueuesResponse(BaseModel):
    queues: list[StaffQueueModel]
    statuses: list[QueueStatusModel]
    overlap_days: int
    workers: list[QueueWorkerModel]
    """People allowed to work intake orders. Empty when the host does not list them."""
    my_queues: list[str]
    system_label: str = SYSTEM_LABEL

    @classmethod
    def of(cls, found: QueueSettings, me: UUID) -> QueuesResponse:
        return cls(
            queues=[
                StaffQueueModel(key=queue.key, name=queue.name, members=list(queue.members))
                for queue in found.queues
            ],
            statuses=[
                QueueStatusModel(
                    key=status.key,
                    label=status.label,
                    open=status.open,
                    next_action=status.next_action,
                    queue=found.status_queues.get(status.key, ""),
                )
                for status in found.statuses
            ],
            overlap_days=found.overlap_days,
            workers=[QueueWorkerModel(user_id=w.user_id, name=w.name) for w in found.workers],
            my_queues=[queue.key for queue in found.queues if me in queue.members],
        )


@router.get("/queues", **SEE_ORDERS)
async def get_intake_queues(client: Viewer) -> QueuesResponse:
    """The people's queues, who works each, and the queue of every work status."""
    found = await _desk(client).settings(client.tenant_id)
    return QueuesResponse.of(found, client.actor.user_id)


class SaveQueuesBody(BaseModel):
    queues: list[StaffQueueModel] = Field(max_length=20)
    status_queues: dict[str, str] = Field(default_factory=dict[str, str])
    overlap_days: int = 30


@router.put("/queues", **CHANGE_SETTINGS)
async def save_intake_queues(body: SaveQueuesBody, client: Client) -> QueuesResponse:
    """Rename the queues, choose who works each, which queue each status goes to, and the
    days an open order counts as close in time to a fax. Owners and admins only."""
    queues: list[StaffQueue] = []
    for queue in body.queues:
        key = queue_key(queue.key)
        if key is None:
            raise ValidationError(f"unknown queue: {queue.key}")
        queues.append(StaffQueue(key, queue.name, tuple(queue.members)))
    found = await _desk(client).save(
        client.tenant_id,
        client.actor,
        queues=queues,
        status_queues=body.status_queues,
        overlap_days=body.overlap_days,
    )
    return QueuesResponse.of(found, client.actor.user_id)


class TakenModel(BaseModel):
    case_id: UUID
    assigned_to: UUID | None


@router.post("/cases/{case_id}/take", **CHANGE_ORDERS)
async def take_intake_case(case_id: UUID, client: Client) -> TakenModel:
    """Take an order from your queue."""
    case = await _desk(client).take(client.tenant_id, client.actor, case_id)
    return TakenModel(case_id=case.id, assigned_to=case.assigned_to)


class GiveBody(BaseModel):
    user_id: UUID


@router.post("/cases/{case_id}/give", **CHANGE_ORDERS)
async def give_intake_case(case_id: UUID, body: GiveBody, client: Client) -> TakenModel:
    """Give an order to someone in its queue. A manager's action."""
    case = await _desk(client).give(client.tenant_id, client.actor, case_id, body.user_id)
    return TakenModel(case_id=case.id, assigned_to=case.assigned_to)


# ---- filing on an existing order ------------------------------------------------------------


class ReopenRuleModel(BaseModel):
    closed: bool
    """Finished or closed: there is something to reopen."""
    allowed: bool
    """You may reopen it now: a manager, within the days below of its closing."""
    why: str
    closed_at: datetime | None = None
    until: datetime | None = None
    days: int = REOPEN_DAYS

    @classmethod
    def of(cls, rule: ReopenRule) -> ReopenRuleModel:
        return cls(
            closed=rule.closed,
            allowed=rule.allowed,
            why=rule.why,
            closed_at=rule.closed_at,
            until=rule.until,
        )


class OrderChoiceModel(BaseModel):
    order_id: UUID
    number: str
    state: str
    created_at: datetime
    items: list[str]
    doctor: str
    status: str
    status_label: str
    owner: str
    fileable: bool
    overlaps: bool
    same_codes: list[str]
    same_doctor: bool
    within: bool
    days_apart: int
    reason: str
    if_you_file: str
    alert: str
    reopen: ReopenRuleModel | None = None
    """For an order that cannot take documents: whether you may reopen it now."""


class OrderMatchResponse(BaseModel):
    case_id: UUID
    fax_id: UUID
    fax_number: str
    fax_pages: str
    fax_page_words: str
    overlap_days: int
    orders: list[OrderChoiceModel]


@router.get("/needs/{item_id}/order-match", **SEE_ORDERS)
async def get_intake_order_match(item_id: UUID, client: Viewer) -> OrderMatchResponse:
    """For a "which order" item: each order of the patient, why it overlaps the fax, what
    filing does and the alert its owner gets. Closed orders cannot be chosen."""
    view = await _desk(client).order_match(client.tenant_id, item_id, client.actor)
    return OrderMatchResponse(
        case_id=view.case.id,
        fax_id=view.case.fax_id,
        fax_number=view.case.number,
        fax_pages=view.fax_pages,
        fax_page_words=view.fax_page_words,
        overlap_days=view.overlap_days,
        orders=[
            OrderChoiceModel(
                order_id=choice.overlap.order.id,
                number=choice.overlap.order.number,
                state=choice.overlap.order.state,
                created_at=choice.overlap.order.created_at,
                items=[item.hcpcs for item in choice.overlap.order.items],
                doctor=choice.overlap.order.physician_name,
                status=choice.status.key if choice.status else "",
                status_label=choice.status.label if choice.status else "",
                owner=choice.owner,
                fileable=choice.overlap.fileable,
                overlaps=choice.overlap.overlaps,
                same_codes=list(choice.overlap.same_codes),
                same_doctor=choice.overlap.same_doctor,
                within=choice.overlap.within,
                days_apart=choice.overlap.days_apart,
                reason=choice.overlap.reason,
                if_you_file=choice.if_you_file,
                alert=choice.alert,
                reopen=ReopenRuleModel.of(choice.reopen) if choice.reopen else None,
            )
            for choice in view.choices
        ],
    )


# ---- reopening a closed order ------------------------------------------------------------


@router.get("/cases/{case_id}/reopen", **SEE_ORDERS)
async def get_intake_reopen_rule(case_id: UUID, client: Viewer) -> ReopenRuleModel:
    """Whether the order of this case is closed, and whether you may reopen it now."""
    rule = await _desk(client).reopen_rule(client.tenant_id, client.actor, case_id)
    return ReopenRuleModel.of(rule)


class ReopenBody(BaseModel):
    reason: str = Field(min_length=1, max_length=MAX_REASON)
    """Why the order is reopened. Kept sealed with the order; never in the audit log."""


class ReopenedModel(BaseModel):
    order_id: UUID
    number: str
    state: str
    case_id: UUID | None = None
    status: str = ""
    """The work status of the order's case after reopening."""


@router.post("/orders/{order_id}/reopen", **CHANGE_ORDERS)
async def reopen_intake_order(order_id: UUID, body: ReopenBody, client: Client) -> ReopenedModel:
    """Reopen a finished or closed order: a manager, within 90 days of its closing, with a
    reason. A cancelled order is never reopened. The order can take filed documents again
    and its checks run again."""
    done = await _desk(client).reopen(client.tenant_id, client.actor, order_id, reason=body.reason)
    return ReopenedModel(
        order_id=done.order.id,
        number=done.order.number,
        state=done.order.state,
        case_id=done.case.id if done.case else None,
        status=case_status(done.case).key if done.case else "",
    )


# ---- patient match details ------------------------------------------------------------------


class CandidateExtraModel(BaseModel):
    patient_id: UUID
    record_number: str
    record_number_kept: bool
    """False: the patient has no record number from your system; the number shown is the
    start of the patient's id in Connect Answer."""
    last_order: str
    name_fuzzy: bool
    """The names count as the same but are not written the same. A label only: it never
    links a patient."""


class NewPatientFormModel(BaseModel):
    first_name: str
    last_name: str
    dob: str
    gender: str
    mobile: str
    email: str
    contact: str
    language: str


class MatchDetailsResponse(BaseModel):
    fax_id: UUID
    pages: list[int]
    candidates: list[CandidateExtraModel]
    form: NewPatientFormModel


@router.get("/needs/{item_id}/match-details", **SEE_ORDERS)
async def get_intake_match_details(item_id: UUID, client: Viewer) -> MatchDetailsResponse:
    """For a "which patient" item: record number and last order of each patient on file,
    the fax pages, and the new patient form filled from the fax. It holds patient data."""
    found = await _desk(client).match_details(client.tenant_id, item_id)
    form = found.form
    return MatchDetailsResponse(
        fax_id=found.fax_id,
        pages=list(found.pages),
        candidates=[
            CandidateExtraModel(
                patient_id=extra.patient_id,
                record_number=extra.record_number,
                record_number_kept=extra.record_number_kept,
                last_order=extra.last_order,
                name_fuzzy=extra.name_fuzzy,
            )
            for extra in found.candidates
        ],
        form=NewPatientFormModel(
            first_name=form.first_name,
            last_name=form.last_name,
            dob=form.dob,
            gender=form.gender,
            mobile=form.mobile,
            email=form.email,
            contact=form.contact,
            language=form.language,
        ),
    )


# ---- order item details ---------------------------------------------------------------------


class LineDetailModel(BaseModel):
    hcpcs: str
    description: str
    description_source: str
    """`catalogue`, `fax`, `hcpcs` (CMS's short description) or `none`."""
    rental_months: int | None
    rental_words: str
    long_description: str = ""
    """CMS's long description of the code, when the HCPCS file is loaded."""
    rental_source: str = ""
    """`fee_schedule`, `hcpcs_file`, `fallback` or `none`; empty when not a rental."""
    rental_source_words: str = ""


class ItemDetailsResponse(BaseModel):
    lines: list[LineDetailModel]
    same_similar_route: str
    """`none`, `off`, `portal`, `state_needed`, `call`, `payer_unknown` or `done`."""
    same_similar_banner: str


@router.get("/cases/{case_id}/item-details", **SEE_ORDERS)
async def get_intake_item_details(case_id: UUID, client: Viewer) -> ItemDetailsResponse:
    """Each order line's description and rental months, and which way the Same or Similar
    check goes for this order."""
    found = await _desk(client).items(client.tenant_id, case_id)
    return ItemDetailsResponse(
        lines=[
            LineDetailModel(
                hcpcs=line.hcpcs,
                description=line.description,
                description_source=line.source,
                rental_months=line.rental_months,
                rental_words=line.rental_words,
                long_description=line.long_description,
                rental_source=line.rental_source,
                rental_source_words=line.rental_source_words,
            )
            for line in found.lines
        ],
        same_similar_route=found.same_similar.kind,
        same_similar_banner=found.same_similar.words,
    )
