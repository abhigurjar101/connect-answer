"""Intake's Voice AI calls over HTTP: `/tenants/{id}/intake/cases/{case}/calls...` and
`/tenants/{id}/intake/call-settings`.

A call is asked for through its choice on a "Needs you" item (the item's resolve route).
Here a person sees each call, its transcript and the values code proved, and confirms,
corrects or discards the result. Every change is a person's click.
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
from connect.modules.intake.api.permissions import (
    CHANGE_ORDERS,
    CHANGE_SETTINGS,
    SEE_ORDERS,
    SEE_SETTINGS,
)
from connect.modules.intake.application.calls import IntakeCalls
from connect.modules.intake.domain.calls import (
    CALL_PURPOSES,
    PURPOSE_LABEL,
    REVIEW_LABEL,
    SCRIPTS,
    STATE_LABEL,
    CallSettings,
    VoiceCall,
)
from connect.platform.common.errors import NotFoundError, ServiceUnavailableError

router = APIRouter(prefix="/tenants/{tenant_id}/intake", tags=["intake"])

Viewer = Annotated[ClientIntake, Depends(get_client_intake)]
Client = Annotated[ClientIntake, Depends(get_paid_intake)]


def _calls(client: ClientIntake) -> IntakeCalls:
    if client.calls is None:
        raise ServiceUnavailableError("Voice AI calls are not set up here")
    return client.calls


async def _of_case(client: ClientIntake, case_id: UUID, call_id: UUID) -> IntakeCalls:
    """The calls service, once the call is known to belong to this order."""
    calls = _calls(client)
    if not any(c.id == call_id for c in await calls.for_case(client.tenant_id, case_id)):
        raise NotFoundError("call not found")
    return calls


class CallLineModel(BaseModel):
    speaker: str
    text: str


class CallValueModel(BaseModel):
    name: str
    label: str
    value: str
    quote: str
    proven: bool
    why: str


class CallOptionModel(BaseModel):
    starts_at: datetime
    words: str


class CallFieldModel(BaseModel):
    name: str
    label: str


class VoiceCallModel(BaseModel):
    id: UUID
    purpose: str
    purpose_label: str
    state: str
    state_label: str
    review: str
    review_label: str
    attempt: int
    to_label: str
    outcome: str
    script_version: str
    created_at: datetime
    due_at: datetime | None
    placed_at: datetime | None
    ended_at: datetime | None
    has_recording: bool
    lines: list[CallLineModel]
    values: list[CallValueModel]
    problems: list[str]
    corrected: dict[str, str]
    options: list[CallOptionModel]
    fields: list[CallFieldModel]


class CallsResponse(BaseModel):
    calls: list[VoiceCallModel]


def _model(call: VoiceCall) -> VoiceCallModel:
    return VoiceCallModel(
        id=call.id,
        purpose=call.purpose,
        purpose_label=PURPOSE_LABEL[call.purpose],
        state=call.state,
        state_label=STATE_LABEL[call.state],
        review=call.review,
        review_label=REVIEW_LABEL[call.review],
        attempt=call.attempt,
        to_label=call.to_label,
        outcome=call.outcome,
        script_version=call.script_version,
        created_at=call.created_at,
        due_at=call.due_at,
        placed_at=call.placed_at,
        ended_at=call.ended_at,
        has_recording=bool(call.recording),
        lines=[CallLineModel(speaker=t.speaker, text=t.text) for t in call.turns],
        values=[
            CallValueModel(
                name=c.name,
                label=c.label,
                value=c.value,
                quote=c.quote,
                proven=c.proven,
                why=c.why,
            )
            for c in call.result.values
        ],
        problems=list(call.result.problems),
        corrected=dict(call.corrected),
        options=[CallOptionModel(starts_at=o.starts_at, words=o.words) for o in call.options],
        fields=[CallFieldModel(name=f.name, label=f.label) for f in SCRIPTS[call.purpose].fields],
    )


@router.get("/cases/{case_id}/calls", **SEE_ORDERS)
async def list_intake_case_calls(case_id: UUID, client: Viewer) -> CallsResponse:
    """Every Voice AI call of an order, newest first, with its transcript and the values
    code proved."""
    found = await _calls(client).for_case(client.tenant_id, case_id)
    return CallsResponse(calls=[_model(call) for call in found])


class ConfirmCallModel(BaseModel):
    values: dict[str, str] = Field(default_factory=dict[str, str])
    """A person's corrections, by field name. Empty confirms the proven values as they are."""


@router.post("/cases/{case_id}/calls/{call_id}/confirm", **CHANGE_ORDERS)
async def confirm_intake_call(
    case_id: UUID, call_id: UUID, body: ConfirmCallModel, client: Client
) -> CallsResponse:
    calls = await _of_case(client, case_id, call_id)
    await calls.confirm(client.tenant_id, call_id, by=client.actor.user_id, values=body.values)
    return CallsResponse(calls=[_model(c) for c in await calls.for_case(client.tenant_id, case_id)])


@router.post("/cases/{case_id}/calls/{call_id}/discard", **CHANGE_ORDERS)
async def discard_intake_call(case_id: UUID, call_id: UUID, client: Client) -> CallsResponse:
    calls = await _of_case(client, case_id, call_id)
    await calls.discard(client.tenant_id, call_id, by=client.actor.user_id)
    return CallsResponse(calls=[_model(c) for c in await calls.for_case(client.tenant_id, case_id)])


@router.post("/cases/{case_id}/calls/{call_id}/cancel", **CHANGE_ORDERS)
async def cancel_intake_call(case_id: UUID, call_id: UUID, client: Client) -> CallsResponse:
    calls = await _of_case(client, case_id, call_id)
    await calls.cancel(client.tenant_id, call_id, by=client.actor.user_id)
    return CallsResponse(calls=[_model(c) for c in await calls.for_case(client.tenant_id, case_id)])


class CallSettingsModel(BaseModel):
    patient_schedule: bool = False
    payer_benefits: bool = False
    payer_auth_status: bool = False
    call_start: str = "09:00"
    call_end: str = "17:00"
    per_day: int = 2
    retries: int = 2
    retry_minutes: int = 60
    caller_number_id: str = ""


class CallPurposeModel(BaseModel):
    key: str
    label: str
    script_version: str


class CallSettingsResponse(CallSettingsModel):
    connected: bool
    """Whether a voice provider is connected here (or the simulator on a developer's
    machine)."""
    purposes: list[CallPurposeModel]


def _settings_response(settings: CallSettings, connected: bool) -> CallSettingsResponse:
    return CallSettingsResponse(
        patient_schedule=settings.patient_schedule,
        payer_benefits=settings.payer_benefits,
        payer_auth_status=settings.payer_auth_status,
        call_start=settings.call_start,
        call_end=settings.call_end,
        per_day=settings.per_day,
        retries=settings.retries,
        retry_minutes=settings.retry_minutes,
        caller_number_id=settings.caller_number_id,
        connected=connected,
        purposes=[
            CallPurposeModel(key=p, label=PURPOSE_LABEL[p], script_version=SCRIPTS[p].version)
            for p in CALL_PURPOSES
        ],
    )


@router.get("/call-settings", **SEE_SETTINGS)
async def get_intake_call_settings(client: Viewer) -> CallSettingsResponse:
    calls = _calls(client)
    return _settings_response(await calls.settings(client.tenant_id), calls.connected)


@router.put("/call-settings", **CHANGE_SETTINGS)
async def save_intake_call_settings(
    body: CallSettingsModel, client: Client
) -> CallSettingsResponse:
    calls = _calls(client)
    saved = await calls.save_settings(
        client.tenant_id,
        CallSettings(**body.model_dump()),
        by=client.actor.user_id,
        administrator=client.actor.administrator,
    )
    return _settings_response(saved, calls.connected)
