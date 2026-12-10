"""Intake accuracy over HTTP (master prompt v4, workstream 7, and approved safety change 3).

- `GET /tenants/{id}/intake/accuracy`: the organization's switches: the send permission per
  channel at Suggest, conflicting benefits warn or block, the wrong-patient hard stop,
  delivery review, the checks before a fax, NPI problems kept internal, the attempts
  policy, the delay notice to the patient (with its days) and overdue items on the
  built-in process (with each step's hours); those two are off until switched on.
  Looking needs Intake's settings read permission.
- `POST .../accuracy/preview`: what saving these switches would do to the open orders
  ("3 sends would now wait for a person"). Changes nothing. Settings read permission.
- `PUT .../accuracy`: save them, with the preview of what changed. Settings write
  permission, payment, and an owner or an administrator. Audited.
- `GET .../cases/{case_id}/accuracy`: an order's accuracy panel: the NPI's reason,
  conflicting benefits, the patient's name and date of birth across the documents,
  attempts 1 of 3, deliveries held for a person, and which sends wait for a person.
- `POST .../cases/{case_id}/attempts/cancel`: cancel the remaining attempts to the doctor
  or the patient, with a reason, when the organization's policy lets this person.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.intake.api.dependencies import ClientIntake, get_client_intake, get_paid_intake
from connect.modules.intake.api.permissions import (
    CHANGE_ORDERS,
    CHANGE_SETTINGS,
    SEE_ORDERS,
    SEE_SETTINGS,
)
from connect.modules.intake.application.accuracy import AccuracyDesk, AccuracyView
from connect.modules.intake.domain.accuracy import (
    BUILTIN_HOURS,
    DELAY_DAYS_MAX,
    DELAY_DAYS_MIN,
    SEND_CHANNEL_LABEL,
    SEND_CHANNELS,
    STEP_HOURS_MAX,
    TIMED_STAGES,
    AccuracySettings,
    Attempts,
    PreviewLine,
    SendChannel,
)
from connect.modules.intake.domain.workflow import STAGE_LABEL
from connect.platform.common.errors import ServiceUnavailableError, ValidationError
from connect.platform.common.time import utcnow

router = APIRouter(prefix="/tenants/{tenant_id}/intake", tags=["intake-accuracy"])

Viewer = Annotated[ClientIntake, Depends(get_client_intake)]
Client = Annotated[ClientIntake, Depends(get_paid_intake)]


def _desk(client: ClientIntake) -> AccuracyDesk:
    if client.accuracy is None:
        raise ServiceUnavailableError("Intake's accuracy switches are not set up here")
    return client.accuracy


class AccuracyBody(BaseModel):
    send_allowed: list[SendChannel] = Field(default_factory=list[SendChannel], max_length=4)
    """The channels Intake sends on by itself at Suggest. A channel not listed waits for a
    person's approval at Suggest."""
    conflicting_benefits: Literal["warn", "block"] = "warn"
    wrong_patient_stop: bool = False
    delivery_review: bool = False
    unknown_after_hours: int = Field(default=24, ge=1, le=72)
    fax_checks: bool = False
    internal_npi_no_fax: bool = False
    after_last_attempt: Literal["ask_person", "close_order"] = "ask_person"
    who_may_cancel: Literal["anyone", "admin"] = "anyone"
    payer_guess_review: bool = False
    """A payer matched below certainty sends the new order to a person at Review (wave 3)."""
    delay_notice: bool | None = None
    """With permission, tell the patient once when the order has waited at one step for
    `delay_notice_days`. Off for every organization until switched on. Left out: kept."""
    delay_notice_days: int | None = Field(default=None, ge=DELAY_DAYS_MIN, le=DELAY_DAYS_MAX)
    """Days at one step before the patient is told (starter 7). Left out: kept."""
    delivery_follow_up: bool | None = None
    """With permission, ask the patient once, some days after delivery, how it is going and
    for their feedback. Off for every organization until switched on. Left out: kept."""
    delivery_follow_up_days: int | None = Field(default=None, ge=DELAY_DAYS_MIN, le=DELAY_DAYS_MAX)
    """Days after delivery before the patient is asked (starter 3). Left out: kept."""
    builtin_overdue: bool | None = None
    """On the built-in process, an order past its step's hours raises one "Needs you" item.
    Off until switched on. Left out: kept."""
    builtin_hours: dict[str, Annotated[int, Field(ge=0, le=STEP_HOURS_MAX)]] | None = None
    """Hours per step of the built-in process (0: no limit). A step left out keeps its
    hours. Left out entirely: all kept."""

    def settings(self, kept: AccuracySettings) -> AccuracySettings:
        """The switches to save; the new ones left out keep what `kept` has."""
        hours = dict(kept.builtin_hours)
        for stage, value in (self.builtin_hours or {}).items():
            if stage not in TIMED_STAGES:
                raise ValidationError(f"{stage} is not a step that can have a time")
            hours[stage] = value
        return AccuracySettings(
            send_allowed=frozenset(self.send_allowed),
            conflicting_benefits=self.conflicting_benefits,
            wrong_patient_stop=self.wrong_patient_stop,
            delivery_review=self.delivery_review,
            unknown_after_hours=self.unknown_after_hours,
            fax_checks=self.fax_checks,
            internal_npi_no_fax=self.internal_npi_no_fax,
            after_last_attempt=self.after_last_attempt,
            who_may_cancel=self.who_may_cancel,
            payer_guess_review=self.payer_guess_review,
            delay_notice=kept.delay_notice if self.delay_notice is None else self.delay_notice,
            delay_notice_days=(
                kept.delay_notice_days if self.delay_notice_days is None else self.delay_notice_days
            ),
            delivery_follow_up=(
                kept.delivery_follow_up
                if self.delivery_follow_up is None
                else self.delivery_follow_up
            ),
            delivery_follow_up_days=(
                kept.delivery_follow_up_days
                if self.delivery_follow_up_days is None
                else self.delivery_follow_up_days
            ),
            builtin_overdue=(
                kept.builtin_overdue if self.builtin_overdue is None else self.builtin_overdue
            ),
            builtin_hours=tuple(hours.items()),
        )


class ChannelModel(BaseModel):
    key: SendChannel
    label: str
    allowed: bool


class BuiltinStepModel(BaseModel):
    key: str
    label: str
    hours: int
    """0: no limit for this step."""
    starter_hours: int
    """The starter hours (needs your review)."""


class AccuracyResponse(AccuracyBody):
    builtin_steps: list[BuiltinStepModel] = Field(default_factory=list[BuiltinStepModel])
    """Each step of the built-in process with its hours, in order."""
    origin: Literal["today", "saved"]
    """`today`: nothing saved, so today's behavior applies (organizations live before these
    switches). `saved`: the organization's own; new organizations start with the new
    defaults saved."""
    channels: list[ChannelModel]
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    @classmethod
    def of(cls, view: AccuracyView) -> AccuracyResponse:
        s = view.settings
        return cls(
            send_allowed=[c for c in SEND_CHANNELS if s.allows(c)],
            conflicting_benefits=s.conflicting_benefits,
            wrong_patient_stop=s.wrong_patient_stop,
            delivery_review=s.delivery_review,
            unknown_after_hours=s.unknown_after_hours,
            fax_checks=s.fax_checks,
            internal_npi_no_fax=s.internal_npi_no_fax,
            after_last_attempt=s.after_last_attempt,
            who_may_cancel=s.who_may_cancel,
            payer_guess_review=s.payer_guess_review,
            delay_notice=s.delay_notice,
            delay_notice_days=s.delay_notice_days,
            delivery_follow_up=s.delivery_follow_up,
            delivery_follow_up_days=s.delivery_follow_up_days,
            builtin_overdue=s.builtin_overdue,
            builtin_hours=dict(s.builtin_hours),
            builtin_steps=[
                BuiltinStepModel(
                    key=stage,
                    label=STAGE_LABEL[stage],
                    hours=s.step_hours(stage),
                    starter_hours=BUILTIN_HOURS[stage],
                )
                for stage in TIMED_STAGES
            ],
            origin=view.origin,
            channels=[
                ChannelModel(key=c, label=SEND_CHANNEL_LABEL[c], allowed=s.allows(c))
                for c in SEND_CHANNELS
            ],
            updated_at=s.updated_at,
            updated_by=s.updated_by,
        )


class PreviewLineModel(BaseModel):
    key: str
    label: str
    count: int
    numbers: list[str]
    words: str

    @classmethod
    def of(cls, line: PreviewLine) -> PreviewLineModel:
        return cls(
            key=line.key,
            label=line.label,
            count=line.count,
            numbers=list(line.numbers),
            words=line.words,
        )


class PreviewResponse(BaseModel):
    lines: list[PreviewLineModel]


class SavedResponse(BaseModel):
    settings: AccuracyResponse
    lines: list[PreviewLineModel]
    """What the change did to the open orders when it was saved."""


@router.get("/accuracy", **SEE_SETTINGS)
async def get_intake_accuracy(client: Viewer) -> AccuracyResponse:
    """The organization's accuracy switches and send permissions."""
    return AccuracyResponse.of(await _desk(client).view(client.tenant_id))


@router.post("/accuracy/preview", **SEE_SETTINGS)
async def preview_intake_accuracy(body: AccuracyBody, client: Viewer) -> PreviewResponse:
    """What saving these switches would do to the open orders. Nothing is changed."""
    desk = _desk(client)
    kept = (await desk.view(client.tenant_id)).settings
    lines = await desk.preview(client.tenant_id, body.settings(kept))
    return PreviewResponse(lines=[PreviewLineModel.of(line) for line in lines])


@router.put("/accuracy", **CHANGE_SETTINGS)
async def save_intake_accuracy(body: AccuracyBody, client: Client) -> SavedResponse:
    """Save the switches (owner or administrator). The change is audited."""
    desk = _desk(client)
    kept = (await desk.view(client.tenant_id)).settings
    view, lines = await desk.save(client.tenant_id, client.actor, body.settings(kept), now=utcnow())
    return SavedResponse(
        settings=AccuracyResponse.of(view), lines=[PreviewLineModel.of(line) for line in lines]
    )


class AttemptsModel(BaseModel):
    done: int
    total: int
    cancelled: bool
    words: str
    """ "Attempt 2 of 3", or "Not sent yet (up to 3 attempts)"."""

    @classmethod
    def of(cls, found: Attempts) -> AttemptsModel:
        return cls(done=found.done, total=found.total, cancelled=found.cancelled, words=found.words)


class PatientAttemptsModel(BaseModel):
    message: str
    attempts: AttemptsModel


class CaseAccuracyResponse(BaseModel):
    npi_reason: str
    """A reason code beside the NPI item's status (`ok`, `missing_on_document`,
    `registry_only`, `uncertain_read`, `not_in_physician_list`, `ambiguous_identity`,
    `internal_approval_pending`, ...). Empty before the checks ran."""
    npi_words: str
    npi_internal: bool
    """Ours to fix: never asked of the doctor."""
    benefit_conflicts: list[str]
    benefits_mode: Literal["warn", "block"]
    patient_problems: list[str]
    patient_stop: bool
    doctor_attempts: AttemptsModel | None
    patient_attempts: list[PatientAttemptsModel]
    delivery_holds: list[str]
    send_waiting: list[SendChannel]


@router.get("/cases/{case_id}/accuracy", **SEE_ORDERS)
async def get_intake_case_accuracy(case_id: UUID, client: Viewer) -> CaseAccuracyResponse:
    """An order's accuracy panel. Only reads."""
    found = await _desk(client).case(client.tenant_id, case_id)
    return CaseAccuracyResponse(
        npi_reason=found.npi_reason,
        npi_words=found.npi_words,
        npi_internal=found.npi_internal,
        benefit_conflicts=list(found.benefit_conflicts),
        benefits_mode=found.benefits_mode,
        patient_problems=list(found.patient_problems),
        patient_stop=found.patient_stop,
        doctor_attempts=AttemptsModel.of(found.doctor_attempts) if found.doctor_attempts else None,
        patient_attempts=[
            PatientAttemptsModel(message=message, attempts=AttemptsModel.of(tries))
            for message, tries in found.patient_attempts
        ],
        delivery_holds=list(found.delivery_holds),
        send_waiting=list(found.send_waiting),
    )


class CancelAttemptsBody(BaseModel):
    who: Literal["doctor", "patient"]
    reason: str = Field(min_length=1, max_length=1000)


class CancelAttemptsResponse(BaseModel):
    case_id: UUID
    state: str


@router.post("/cases/{case_id}/attempts/cancel", **CHANGE_ORDERS)
async def cancel_intake_attempts(
    case_id: UUID, body: CancelAttemptsBody, client: Client
) -> CancelAttemptsResponse:
    """Cancel the remaining attempts to the doctor or the patient, with a reason."""
    case = await _desk(client).cancel(
        client.tenant_id, case_id, client.actor, body.who, body.reason
    )
    return CancelAttemptsResponse(case_id=case.id, state=case.state)
