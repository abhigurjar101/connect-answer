"""The resupply employee over HTTP: its status, settings and outbound switch, the asks it
made or is waiting to make (with why each was allowed), approving or turning one down, what
it noted on each cycle, the funnel, and the confirmation questions (versioned rule sets).

Every route names the organization in the path and the signed-in person must belong to it;
the employee must be switched on for it by Connect Answer (the status route answers either
way). Seeing needs `resupply.see`; approving or turning down an ask needs `resupply.change`
and, to approve, `messaging.send`; the settings, the outbound switch and drafting questions
need `resupply.settings.change`; approving questions needs `rules.approve`. Nothing here
returns a patient's details: ids, codes and our own reason lines.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.resupply.api.employee_dependencies import (
    ResupplyEmployeeClient,
    get_resupply_employee,
    get_resupply_employee_status,
)
from connect.modules.resupply.api.permissions import BROADCAST, CHANGE, SEE, SETTINGS
from connect.modules.resupply.application.employee import QuestionnaireVersion
from connect.modules.resupply.domain.employee import (
    ATTEMPT_LABEL,
    ATTEMPT_STATES,
    AUTONOMY_LABEL,
    EVENT_LABEL,
    Activity,
    Attempt,
    AttemptState,
    EmployeeSettings,
    Funnel,
    autonomy_of,
    channels_of,
)
from connect.modules.resupply.domain.employee_questionnaire import QUESTIONNAIRE_SCHEMA
from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import RULES_APPROVE, Level

router = APIRouter(prefix="/tenants/{tenant_id}/resupply/employee", tags=["resupply"])

Client = Annotated[ResupplyEmployeeClient, Depends(get_resupply_employee)]
StatusClient = Annotated[ResupplyEmployeeClient, Depends(get_resupply_employee_status)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]
# A questionnaire is a rule set: the organization's own approver approves it.
APPROVE = needs(RULES_APPROVE, Level.WRITE)

AutonomyName = Literal["shadow", "suggest", "automatic"]
ChannelName = Literal["text", "email", "voice"]
AttemptStateName = Literal["shadow", "waiting_approval", "sent", "blocked", "rejected"]


# ---- status and settings -------------------------------------------------------------------


class ResupplyEmployeeSettingsModel(BaseModel):
    autonomy: AutonomyName
    autonomy_label: str
    channels: list[ChannelName]
    outbound_on: bool
    outbound_by: UUID | None
    outbound_at: datetime | None
    handoff_role: str
    questionnaire_version: int
    """The approved questions version the cycles ask; 0 before one is approved."""
    updated_at: datetime | None

    @classmethod
    def of(cls, settings: EmployeeSettings) -> ResupplyEmployeeSettingsModel:
        return cls(
            autonomy=settings.autonomy,
            autonomy_label=AUTONOMY_LABEL[settings.autonomy],
            channels=list(settings.channels),
            outbound_on=settings.outbound_on,
            outbound_by=settings.outbound_by,
            outbound_at=settings.outbound_at,
            handoff_role=settings.handoff_role,
            questionnaire_version=settings.questionnaire_version,
            updated_at=settings.updated_at,
        )


class ResupplyEmployeeStatusModel(BaseModel):
    on: bool
    """Whether Connect Answer switched the resupply employee on for the organization."""
    settings: ResupplyEmployeeSettingsModel
    voice_connected: bool
    can_change_settings: bool
    can_work: bool
    can_send: bool
    can_approve_rules: bool
    waiting: int
    """Asks waiting for a person."""


@router.get("/status", response_model=ResupplyEmployeeStatusModel, **SEE)
async def resupply_employee_status(client: StatusClient) -> ResupplyEmployeeStatusModel:
    settings = await client.employee.settings(client.tenant_id)
    waiting = 0
    if client.on:
        _, waiting = await client.employee.attempts(
            client.tenant_id, states=["waiting_approval"], limit=1
        )
    return ResupplyEmployeeStatusModel(
        on=client.on,
        settings=ResupplyEmployeeSettingsModel.of(settings),
        voice_connected=client.voice_connected,
        can_change_settings=client.can_change_settings,
        can_work=client.can_work,
        can_send=client.can_send,
        can_approve_rules=client.can_approve_rules,
        waiting=waiting,
    )


class ResupplyEmployeeSettingsRequest(BaseModel):
    autonomy: AutonomyName
    channels: list[ChannelName] = Field(min_length=1, max_length=3)
    handoff_role: str = Field(default="", max_length=60)


@router.get("/settings", response_model=ResupplyEmployeeSettingsModel, **SEE)
async def resupply_employee_settings(client: Client) -> ResupplyEmployeeSettingsModel:
    return ResupplyEmployeeSettingsModel.of(await client.employee.settings(client.tenant_id))


@router.put("/settings", response_model=ResupplyEmployeeSettingsModel, **SETTINGS)
async def save_resupply_employee_settings(
    body: ResupplyEmployeeSettingsRequest, client: Client
) -> ResupplyEmployeeSettingsModel:
    saved = await client.employee.save_settings(
        client.tenant_id,
        by=client.user_id,
        autonomy=autonomy_of(body.autonomy),
        channels=channels_of(body.channels),
        handoff_role=body.handoff_role,
    )
    return ResupplyEmployeeSettingsModel.of(saved)


class ResupplyEmployeeOutboundRequest(BaseModel):
    on: bool
    confirmed: bool = False
    """Turning it on: the person confirms the organization's own review of patient contact
    is done. Who and when are kept."""


@router.post("/settings/outbound", response_model=ResupplyEmployeeSettingsModel, **SETTINGS)
async def switch_resupply_employee_outbound(
    body: ResupplyEmployeeOutboundRequest, client: Client
) -> ResupplyEmployeeSettingsModel:
    saved = await client.employee.switch_outbound(
        client.tenant_id, on=body.on, confirmed=body.confirmed, by=client.user_id
    )
    return ResupplyEmployeeSettingsModel.of(saved)


# ---- the asks ---------------------------------------------------------------------------------


class ResupplyEmployeeAttemptModel(BaseModel):
    id: UUID
    cycle_id: UUID
    contact_id: UUID
    number: int
    state: AttemptStateName
    state_label: str
    autonomy: AutonomyName
    channel: ChannelName | None
    why: str
    """The contact permission's reason: why the ask was allowed, or why not."""
    consent_event_id: UUID | None
    note: str
    created_at: datetime
    decided_by: UUID | None
    decided_at: datetime | None

    @classmethod
    def of(cls, attempt: Attempt) -> ResupplyEmployeeAttemptModel:
        return cls(
            id=attempt.id,
            cycle_id=attempt.cycle_id,
            contact_id=attempt.contact_id,
            number=attempt.number,
            state=attempt.state,
            state_label=ATTEMPT_LABEL[attempt.state],
            autonomy=attempt.autonomy,
            channel=attempt.channel,
            why=attempt.why,
            consent_event_id=attempt.consent_event_id,
            note=attempt.note,
            created_at=attempt.created_at,
            decided_by=attempt.decided_by,
            decided_at=attempt.decided_at,
        )


class ResupplyEmployeeAttemptPage(BaseModel):
    items: list[ResupplyEmployeeAttemptModel]
    total: int


@router.get("/attempts", response_model=ResupplyEmployeeAttemptPage, **SEE)
async def resupply_employee_attempts(
    client: Client,
    state: Annotated[list[AttemptStateName] | None, Query()] = None,
    cycle_id: UUID | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> ResupplyEmployeeAttemptPage:
    states: list[AttemptState] = [s for s in ATTEMPT_STATES if s in (state or [])]
    found, total = await client.employee.attempts(
        client.tenant_id, states=states, cycle_id=cycle_id, limit=limit, offset=offset
    )
    return ResupplyEmployeeAttemptPage(
        items=[ResupplyEmployeeAttemptModel.of(a) for a in found], total=total
    )


@router.post(
    "/attempts/{attempt_id}/approve", response_model=ResupplyEmployeeAttemptModel, **BROADCAST
)
async def approve_resupply_employee_attempt(
    attempt_id: UUID, client: Client
) -> ResupplyEmployeeAttemptModel:
    """Send an ask waiting for a person. The contact permission is asked again first."""
    done = await client.employee.approve(
        client.tenant_id, attempt_id, by=client.user_id, resupply=client.resupply
    )
    return ResupplyEmployeeAttemptModel.of(done)


class ResupplyEmployeeRejectRequest(BaseModel):
    note: str = Field(default="", max_length=300)


@router.post("/attempts/{attempt_id}/reject", response_model=ResupplyEmployeeAttemptModel, **CHANGE)
async def reject_resupply_employee_attempt(
    attempt_id: UUID, body: ResupplyEmployeeRejectRequest, client: Client
) -> ResupplyEmployeeAttemptModel:
    done = await client.employee.reject(
        client.tenant_id, attempt_id, by=client.user_id, note=body.note
    )
    return ResupplyEmployeeAttemptModel.of(done)


class ResupplyEmployeeRunModel(BaseModel):
    handled: int


@router.post("/run", response_model=ResupplyEmployeeRunModel, **CHANGE)
async def run_resupply_employee(client: Client) -> ResupplyEmployeeRunModel:
    """One pass now, as the scheduler makes every few hours."""
    return ResupplyEmployeeRunModel(handled=await client.resupply.run(client.tenant_id))


# ---- activity and the funnel -------------------------------------------------------------


class ResupplyEmployeeActivityModel(BaseModel):
    id: UUID
    kind: str
    kind_label: str
    cycle_id: UUID
    contact_id: UUID
    at: datetime
    autonomy: AutonomyName
    code: str

    @classmethod
    def of(cls, found: Activity) -> ResupplyEmployeeActivityModel:
        return cls(
            id=found.id,
            kind=found.kind,
            kind_label=EVENT_LABEL[found.kind],
            cycle_id=found.cycle_id,
            contact_id=found.contact_id,
            at=found.at,
            autonomy=found.autonomy,
            code=found.code,
        )


class ResupplyEmployeeActivityPage(BaseModel):
    items: list[ResupplyEmployeeActivityModel]
    total: int


@router.get("/activity", response_model=ResupplyEmployeeActivityPage, **SEE)
async def resupply_employee_activity(
    client: Client, cycle_id: UUID | None = None, limit: Limit = 50, offset: Offset = 0
) -> ResupplyEmployeeActivityPage:
    found, total = await client.employee.activity(
        client.tenant_id, cycle_id=cycle_id, limit=limit, offset=offset
    )
    return ResupplyEmployeeActivityPage(
        items=[ResupplyEmployeeActivityModel.of(a) for a in found], total=total
    )


class ResupplyEmployeeFunnelModel(BaseModel):
    days: int
    due: int
    contacted: int
    confirmed: int
    ordered: int
    declined: int
    not_now: int
    no_answer: int
    handed_off: int
    duplicates: int
    waiting_approval: int
    blocked: int
    shadow: int
    contact_rate: float
    confirm_rate: float
    order_rate: float

    @classmethod
    def of(cls, days: int, found: Funnel) -> ResupplyEmployeeFunnelModel:
        return cls(
            days=days,
            due=found.due,
            contacted=found.contacted,
            confirmed=found.confirmed,
            ordered=found.ordered,
            declined=found.declined,
            not_now=found.not_now,
            no_answer=found.no_answer,
            handed_off=found.handed_off,
            duplicates=found.duplicates,
            waiting_approval=found.waiting_approval,
            blocked=found.blocked,
            shadow=found.shadow,
            contact_rate=found.contact_rate,
            confirm_rate=found.confirm_rate,
            order_rate=found.order_rate,
        )


@router.get("/funnel", response_model=ResupplyEmployeeFunnelModel, **SEE)
async def resupply_employee_funnel(
    client: Client, days: Annotated[int, Query(ge=1, le=365)] = 30
) -> ResupplyEmployeeFunnelModel:
    return ResupplyEmployeeFunnelModel.of(
        days, await client.employee.funnel(client.tenant_id, days)
    )


# ---- the confirmation questions ------------------------------------------------------------


class ResupplyQuestionnaireModel(BaseModel):
    id: UUID
    key: str
    version: int
    state: str
    name: str
    needs_review: bool
    body: dict[str, Any]
    proposed_by: str
    approved_at: datetime | None

    @classmethod
    def of(cls, found: QuestionnaireVersion) -> ResupplyQuestionnaireModel:
        return cls(
            id=found.id,
            key=found.key,
            version=found.version,
            state=found.state,
            name=found.name,
            needs_review=bool(found.body.get("needs_review", False)),
            body=dict(found.body),
            proposed_by=found.proposed_by,
            approved_at=found.approved_at,
        )


class ResupplyQuestionnaireList(BaseModel):
    items: list[ResupplyQuestionnaireModel]
    body_schema: dict[str, Any]


@router.get("/questionnaires", response_model=ResupplyQuestionnaireList, **SEE)
async def resupply_employee_questionnaires(client: Client) -> ResupplyQuestionnaireList:
    found = await client.employee.questionnaires(client.tenant_id)
    return ResupplyQuestionnaireList(
        items=[ResupplyQuestionnaireModel.of(v) for v in found], body_schema=QUESTIONNAIRE_SCHEMA
    )


class ResupplyQuestionnaireRequest(BaseModel):
    name: str = Field(default="", max_length=120)
    body: dict[str, Any]


@router.post("/questionnaires", response_model=ResupplyQuestionnaireModel, **SETTINGS)
async def draft_resupply_employee_questionnaire(
    body: ResupplyQuestionnaireRequest, client: Client
) -> ResupplyQuestionnaireModel:
    made = await client.employee.draft_questionnaire(
        client.tenant_id, body.body, by=client.user_id, name=body.name
    )
    return ResupplyQuestionnaireModel.of(made)


@router.post(
    "/questionnaires/{version_id}/approve", response_model=ResupplyQuestionnaireModel, **APPROVE
)
async def approve_resupply_employee_questionnaire(
    version_id: UUID, client: Client
) -> ResupplyQuestionnaireModel:
    done = await client.employee.approve_questionnaire(
        client.tenant_id, version_id, by=client.user_id
    )
    return ResupplyQuestionnaireModel.of(done)
