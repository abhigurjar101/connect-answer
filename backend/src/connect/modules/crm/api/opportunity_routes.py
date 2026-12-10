"""Opportunities, their stages and approval, comments on an account's tasks, visit
check-ins and the accounts map over HTTP.

Looking needs `crm.see`; working opportunities, comments, check-ins and placing an account
on the map need `crm.change`; the stage list needs `crm.settings.change`; approving or
rejecting needs `crm.opportunities.approve`. Team scope (C9) holds as on the accounts.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.crm.api.dependencies import CrmClient, get_crm
from connect.modules.crm.api.permissions import APPROVE, CHANGE, SEE, SETTINGS
from connect.modules.crm.application.opportunities import (
    MapPoint,
    OpportunityInput,
    StageTotal,
)
from connect.modules.crm.domain.opportunities import (
    Approval,
    BusinessType,
    CheckIn,
    LeadSource,
    Opportunity,
    OpportunityChange,
    Place,
    Stage,
    StageOutcome,
    TaskComment,
)

router = APIRouter(prefix="/tenants/{tenant_id}/crm", tags=["crm"])

Client = Annotated[CrmClient, Depends(get_crm)]


class CrmStageModel(BaseModel):
    key: str = Field(max_length=40)
    label: str = Field(max_length=60)
    outcome: StageOutcome
    probability: int = Field(ge=0, le=100)


class CrmStagesBody(BaseModel):
    stages: list[CrmStageModel] = Field(min_length=3, max_length=20)


class CrmStagesResponse(BaseModel):
    stages: list[CrmStageModel]


class CrmOpportunityModel(BaseModel):
    id: UUID
    account_id: UUID
    name: str
    stage: str
    owner_user_id: UUID | None
    lead_source: LeadSource
    business_type: BusinessType
    probability: int
    amount: Decimal
    expected_close: date | None
    next_step: str
    competitors: list[str]
    products: list[str]
    approval: Approval
    submitted_by: UUID | None
    submitted_at: datetime | None
    decided_by: UUID | None
    decided_at: datetime | None
    decision_reason: str
    closed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    created_by: UUID | None = None


class CrmOpportunityPage(BaseModel):
    opportunities: list[CrmOpportunityModel]
    total: int


class CrmOpportunityBody(BaseModel):
    name: str = Field(max_length=160)
    stage: str = Field(default="", max_length=40)
    owner_user_id: UUID | None = None
    lead_source: LeadSource = "other"
    business_type: BusinessType = "new"
    probability: int | None = Field(default=None, ge=0, le=100)
    amount: Decimal = Field(default=Decimal(0), ge=0)
    expected_close: date | None = None
    next_step: str = Field(default="", max_length=500)
    competitors: list[str] = Field(default_factory=list, max_length=20)
    products: list[str] = Field(default_factory=list, max_length=20)


class CrmOpportunityMoveBody(BaseModel):
    stage: str = Field(max_length=40)
    reason: str = Field(default="", max_length=500)


class CrmOpportunityDecisionBody(BaseModel):
    approve: bool
    reason: str = Field(default="", max_length=500)


class CrmOpportunityChangeModel(BaseModel):
    id: UUID
    at: datetime
    by: UUID | None
    action: str
    fields: list[str]
    from_stage: str
    to_stage: str
    reason: str


class CrmOpportunityHistory(BaseModel):
    changes: list[CrmOpportunityChangeModel]


class CrmStageTotalModel(BaseModel):
    key: str
    label: str
    outcome: StageOutcome
    count: int
    amount: Decimal
    weighted: Decimal


class CrmPipelineResponse(BaseModel):
    stages: list[CrmStageTotalModel]


class CrmTaskCommentModel(BaseModel):
    id: UUID
    task_id: UUID
    text: str
    by: UUID
    at: datetime


class CrmTaskCommentsResponse(BaseModel):
    comments: list[CrmTaskCommentModel]


class CrmTaskCommentBody(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class CrmCheckInBody(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    accuracy_m: int = Field(default=0, ge=0, le=100000)


class CrmCheckInModel(BaseModel):
    id: UUID
    stop_id: UUID
    latitude: float
    longitude: float
    accuracy_m: int
    at: datetime
    by: UUID


class CrmCheckInsResponse(BaseModel):
    check_ins: list[CrmCheckInModel]


class CrmPlaceModel(BaseModel):
    account_id: UUID
    latitude: float
    longitude: float
    label: str
    at: datetime


class CrmMapPointModel(BaseModel):
    account_id: UUID
    name: str
    status: str
    owner_user_id: UUID | None
    latitude: float
    longitude: float
    label: str


class CrmMapResponse(BaseModel):
    points: list[CrmMapPointModel]
    not_placed: int
    """Accounts the person may see that have no map position yet."""


def _stage(stage: Stage) -> CrmStageModel:
    return CrmStageModel(
        key=stage.key, label=stage.label, outcome=stage.outcome, probability=stage.probability
    )


def _opportunity(found: Opportunity) -> CrmOpportunityModel:
    return CrmOpportunityModel(
        id=found.id,
        account_id=found.account_id,
        name=found.name,
        stage=found.stage,
        owner_user_id=found.owner_user_id,
        lead_source=found.lead_source,
        business_type=found.business_type,
        probability=found.probability,
        amount=found.amount,
        expected_close=found.expected_close,
        next_step=found.next_step,
        competitors=list(found.competitors),
        products=list(found.products),
        approval=found.approval,
        submitted_by=found.submitted_by,
        submitted_at=found.submitted_at,
        decided_by=found.decided_by,
        decided_at=found.decided_at,
        decision_reason=found.decision_reason,
        closed_at=found.closed_at,
        created_at=found.created_at,
        updated_at=found.updated_at,
        created_by=found.created_by,
    )


def _form(body: CrmOpportunityBody) -> OpportunityInput:
    return OpportunityInput(
        name=body.name,
        stage=body.stage,
        owner_user_id=body.owner_user_id,
        lead_source=body.lead_source,
        business_type=body.business_type,
        probability=body.probability,
        amount=body.amount,
        expected_close=body.expected_close,
        next_step=body.next_step,
        competitors=body.competitors,
        products=body.products,
    )


def _change(change: OpportunityChange) -> CrmOpportunityChangeModel:
    return CrmOpportunityChangeModel(
        id=change.id,
        at=change.at,
        by=change.by,
        action=change.action,
        fields=list(change.fields),
        from_stage=change.from_stage,
        to_stage=change.to_stage,
        reason=change.reason,
    )


def _total(total: StageTotal) -> CrmStageTotalModel:
    return CrmStageTotalModel(
        key=total.stage.key,
        label=total.stage.label,
        outcome=total.stage.outcome,
        count=total.count,
        amount=total.amount,
        weighted=total.weighted,
    )


def _comment(comment: TaskComment) -> CrmTaskCommentModel:
    return CrmTaskCommentModel(
        id=comment.id, task_id=comment.task_id, text=comment.text, by=comment.by, at=comment.at
    )


def _check_in(found: CheckIn) -> CrmCheckInModel:
    return CrmCheckInModel(
        id=found.id,
        stop_id=found.stop_id,
        latitude=found.latitude,
        longitude=found.longitude,
        accuracy_m=found.accuracy_m,
        at=found.at,
        by=found.by,
    )


def _place(found: Place) -> CrmPlaceModel:
    return CrmPlaceModel(
        account_id=found.account_id,
        latitude=found.latitude,
        longitude=found.longitude,
        label=found.label,
        at=found.at,
    )


def _point(point: MapPoint) -> CrmMapPointModel:
    return CrmMapPointModel(
        account_id=point.account_id,
        name=point.name,
        status=point.status,
        owner_user_id=point.owner_user_id,
        latitude=point.latitude,
        longitude=point.longitude,
        label=point.label,
    )


# ---- stages ---------------------------------------------------------------------------


@router.get("/opportunity-stages", **SEE)
async def list_crm_opportunity_stages(client: Client) -> CrmStagesResponse:
    """The organization's stages in order; the usual ones until it sets its own."""
    return CrmStagesResponse(
        stages=[_stage(s) for s in await client.deals.stages(client.tenant_id)]
    )


@router.put("/opportunity-stages", **SETTINGS)
async def save_crm_opportunity_stages(body: CrmStagesBody, client: Client) -> CrmStagesResponse:
    """Replace the stage list. Keep one open, one won and one lost stage; a stage that
    opportunities are at stays until they move."""
    saved = await client.deals.save_stages(
        client.tenant_id,
        [Stage(s.key, s.label, s.outcome, s.probability, i) for i, s in enumerate(body.stages)],
    )
    return CrmStagesResponse(stages=[_stage(s) for s in saved])


# ---- opportunities --------------------------------------------------------------------


@router.get("/opportunities", **SEE)
async def list_crm_opportunities(
    client: Client,
    account_id: UUID | None = None,
    stage: Annotated[str, Query(max_length=40)] = "",
    approval: Approval | None = None,
    open_only: bool = False,
    q: Annotated[str, Query(max_length=80)] = "",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CrmOpportunityPage:
    found, total = await client.deals.opportunities(
        client.tenant_id,
        account_id=account_id,
        stage=stage,
        approval=approval,
        open_only=open_only,
        q=q,
        limit=limit,
        offset=offset,
    )
    return CrmOpportunityPage(opportunities=[_opportunity(o) for o in found], total=total)


@router.get("/opportunities/pipeline", **SEE)
async def crm_opportunity_pipeline(client: Client) -> CrmPipelineResponse:
    """Per stage: how many, their amount and the amount weighted by each one's chance."""
    return CrmPipelineResponse(
        stages=[_total(t) for t in await client.deals.pipeline(client.tenant_id)]
    )


@router.post("/accounts/{account_id}/opportunities", **CHANGE)
async def add_crm_opportunity(
    account_id: UUID, body: CrmOpportunityBody, client: Client
) -> CrmOpportunityModel:
    return _opportunity(
        await client.deals.add(client.tenant_id, client.user_id, account_id, _form(body))
    )


@router.get("/opportunities/{opportunity_id}", **SEE)
async def get_crm_opportunity(opportunity_id: UUID, client: Client) -> CrmOpportunityModel:
    return _opportunity(await client.deals.opportunity(client.tenant_id, opportunity_id))


@router.put("/opportunities/{opportunity_id}", **CHANGE)
async def change_crm_opportunity(
    opportunity_id: UUID, body: CrmOpportunityBody, client: Client
) -> CrmOpportunityModel:
    """Change the details. A change of the amount or products of an approved or pending
    opportunity takes it back to not submitted."""
    return _opportunity(
        await client.deals.change(client.tenant_id, client.user_id, opportunity_id, _form(body))
    )


@router.post("/opportunities/{opportunity_id}/stage", **CHANGE)
async def move_crm_opportunity(
    opportunity_id: UUID, body: CrmOpportunityMoveBody, client: Client
) -> CrmOpportunityModel:
    return _opportunity(
        await client.deals.move(
            client.tenant_id, client.user_id, opportunity_id, body.stage, body.reason
        )
    )


@router.post("/opportunities/{opportunity_id}/submit", **CHANGE)
async def submit_crm_opportunity(opportunity_id: UUID, client: Client) -> CrmOpportunityModel:
    """Ask for approval."""
    return _opportunity(await client.deals.submit(client.tenant_id, client.user_id, opportunity_id))


@router.post("/opportunities/{opportunity_id}/decision", **APPROVE)
async def decide_crm_opportunity(
    opportunity_id: UUID, body: CrmOpportunityDecisionBody, client: Client
) -> CrmOpportunityModel:
    """Approve or reject. Never the person who submitted it; a rejection says why."""
    return _opportunity(
        await client.deals.decide(
            client.tenant_id,
            client.user_id,
            opportunity_id,
            approve=body.approve,
            reason=body.reason,
        )
    )


@router.get("/opportunities/{opportunity_id}/history", **SEE)
async def crm_opportunity_history(opportunity_id: UUID, client: Client) -> CrmOpportunityHistory:
    return CrmOpportunityHistory(
        changes=[_change(c) for c in await client.deals.history(client.tenant_id, opportunity_id)]
    )


# ---- task comments --------------------------------------------------------------------


@router.get("/accounts/{account_id}/tasks/{task_id}/comments", **SEE)
async def list_crm_task_comments(
    account_id: UUID, task_id: UUID, client: Client
) -> CrmTaskCommentsResponse:
    found = await client.deals.comments(client.tenant_id, client.user_id, account_id, task_id)
    return CrmTaskCommentsResponse(comments=[_comment(c) for c in found])


@router.post("/accounts/{account_id}/tasks/{task_id}/comments", **CHANGE)
async def add_crm_task_comment(
    account_id: UUID, task_id: UUID, body: CrmTaskCommentBody, client: Client
) -> CrmTaskCommentModel:
    return _comment(
        await client.deals.comment(client.tenant_id, client.user_id, account_id, task_id, body.text)
    )


# ---- check-ins and the map ------------------------------------------------------------


@router.post("/visit-plans/{plan_id}/stops/{stop_id}/check-in", **CHANGE)
async def check_in_crm_stop(
    plan_id: UUID, stop_id: UUID, body: CrmCheckInBody, client: Client
) -> CrmCheckInModel:
    """Where the rep was, sent by their browser after they pressed Check in."""
    return _check_in(
        await client.deals.check_in(
            client.tenant_id,
            client.user_id,
            plan_id,
            stop_id,
            latitude=body.latitude,
            longitude=body.longitude,
            accuracy_m=body.accuracy_m,
        )
    )


@router.get("/visit-plans/{plan_id}/check-ins", **SEE)
async def list_crm_check_ins(plan_id: UUID, client: Client) -> CrmCheckInsResponse:
    found = await client.deals.check_ins(client.tenant_id, plan_id)
    return CrmCheckInsResponse(check_ins=[_check_in(c) for c in found])


@router.post("/accounts/{account_id}/place", **CHANGE)
async def place_crm_account(account_id: UUID, client: Client) -> CrmPlaceModel:
    """Find the account's directory address on the map (sent to the maps provider)."""
    return _place(await client.deals.locate(client.tenant_id, account_id))


@router.get("/map", **SEE)
async def crm_accounts_map(
    client: Client,
    status: Literal["", "prospect", "active", "dormant", "lost"] = "",
) -> CrmMapResponse:
    points, missing = await client.deals.map(client.tenant_id, status=status)
    return CrmMapResponse(points=[_point(p) for p in points], not_placed=missing)
