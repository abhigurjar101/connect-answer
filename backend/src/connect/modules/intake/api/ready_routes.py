"""The case header, the indexing draft, the clean order check, "Send reminder now" and the
message preview, over HTTP (client wireframes, pages 3 and 10):
`/tenants/{id}/intake/cases/{case_id}/...`.

Nothing here is a percentage or a model's score (decision P11). The preview sends nothing
and keeps nothing.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.intake.api.dependencies import ClientIntake, get_client_intake, get_paid_intake
from connect.modules.intake.api.permissions import CHANGE_REVIEW, SEE_ORDERS
from connect.modules.intake.application.ready import ReadyDesk
from connect.modules.intake.application.steps import PatientSteps
from connect.modules.intake.domain.drafts import IndexDraft
from connect.modules.intake.domain.templates import FIELD_LABEL
from connect.platform.common.errors import ServiceUnavailableError

router = APIRouter(prefix="/tenants/{tenant_id}/intake", tags=["intake"])

Viewer = Annotated[ClientIntake, Depends(get_client_intake)]
Client = Annotated[ClientIntake, Depends(get_paid_intake)]


def _ready(client: ClientIntake) -> ReadyDesk:
    if client.ready is None:
        raise ServiceUnavailableError("the case header is not configured")
    return client.ready


def _steps(client: ClientIntake) -> PatientSteps:
    if client.steps is None:
        raise ServiceUnavailableError("the patient steps are not configured")
    return client.steps


class AckModel(BaseModel):
    state: str
    """sent, waiting (outside the contact hours), not_sent or off."""
    words: str
    """In words: Sent, or Not sent with the reason."""
    at: datetime | None
    """When it went, or when it will go."""
    opened: bool


class CaseHeaderResponse(BaseModel):
    sender: str
    """The fax's sender as the inbox shows it."""
    fax_number: str
    """The 10-digit number the fax came from, when the fax service gave it."""
    page_count: int
    received_at: datetime | None
    ack: AckModel


@router.get("/cases/{case_id}/header", **SEE_ORDERS)
async def get_intake_case_header(case_id: UUID, client: Viewer) -> CaseHeaderResponse:
    """The fax's sender number, page count and time, and the acknowledgement text."""
    found = await _ready(client).header(client.tenant_id, case_id)
    return CaseHeaderResponse(
        sender=found.sender,
        fax_number=found.fax_number,
        page_count=found.page_count,
        received_at=found.received_at,
        ack=AckModel(
            state=found.ack.state, words=found.ack.words, at=found.ack.at, opened=found.ack.opened
        ),
    )


class CleanLineModel(BaseModel):
    key: str
    label: str
    state: str
    """ok, problem, or open (not known yet)."""
    words: str


class CleanOrderResponse(BaseModel):
    lines: list[CleanLineModel]
    clean: bool
    """True when every line is ok."""


@router.get("/cases/{case_id}/clean-order", **SEE_ORDERS)
async def get_intake_clean_order(case_id: UUID, client: Viewer) -> CleanOrderResponse:
    """The clean order check: documents, rules, Rx, Same or Similar, eligibility, prior
    authorization, from what the order already holds."""
    lines = await _ready(client).clean_order(client.tenant_id, case_id)
    return CleanOrderResponse(
        lines=[
            CleanLineModel(key=line.key, label=line.label, state=line.state, words=line.words)
            for line in lines
        ],
        clean=all(line.state == "ok" for line in lines),
    )


class IndexDraftBody(BaseModel):
    values: dict[str, str] = Field(default_factory=dict[str, str], max_length=60)


class IndexDraftResponse(BaseModel):
    item_id: UUID
    values: dict[str, str]
    """The fields typed so far. Empty when there is no draft."""
    saved_at: datetime | None
    by_me: bool


def _draft(item_id: UUID, draft: IndexDraft | None, me: UUID) -> IndexDraftResponse:
    return IndexDraftResponse(
        item_id=item_id,
        values=dict(draft.values) if draft else {},
        saved_at=draft.at if draft else None,
        by_me=draft is not None and draft.by == me,
    )


@router.get("/cases/{case_id}/drafts/{item_id}", **SEE_ORDERS)
async def get_intake_index_draft(
    case_id: UUID, item_id: UUID, client: Viewer
) -> IndexDraftResponse:
    draft = await _ready(client).draft(client.tenant_id, case_id, item_id)
    return _draft(item_id, draft, client.actor.user_id)


@router.put("/cases/{case_id}/drafts/{item_id}", **CHANGE_REVIEW)
async def save_intake_index_draft(
    case_id: UUID, item_id: UUID, body: IndexDraftBody, client: Client
) -> IndexDraftResponse:
    """Save draft: keep the fields typed so far. The item stays open; the order does not
    move."""
    draft = await _ready(client).save_draft(
        client.tenant_id, client.actor, case_id, item_id, body.values
    )
    return _draft(item_id, draft, client.actor.user_id)


class RemindResponse(BaseModel):
    done: bool = True


@router.post("/cases/{case_id}/patient-steps/remind", **CHANGE_REVIEW)
async def remind_intake_patient_now(case_id: UUID, client: Client) -> RemindResponse:
    """Send reminder now: the next reminder for the patient's steps still to do. Consent,
    the level and the contact hours apply; refused within the client's reminder gap."""
    await _steps(client).remind_now(client.tenant_id, case_id, by=client.actor.user_id)
    return RemindResponse()


class PreviewFieldModel(BaseModel):
    name: str
    label: str
    value: str


class MessagePreviewResponse(BaseModel):
    kind: str
    channel: str
    body: str
    """The words as they would go now. The patient's link shows as "[secure link]"."""
    characters: int
    segments: int
    """Text messages the words go as. 0 for an email."""
    unicode: bool
    stop_line: bool
    """True when the words say how to stop (Reply STOP)."""
    fields: list[PreviewFieldModel]


@router.get("/cases/{case_id}/messages/preview", **SEE_ORDERS)
async def preview_intake_message(
    case_id: UUID, kind: str, channel: str, client: Viewer
) -> MessagePreviewResponse:
    """A patient message as it would go now, with this order's merge fields. Nothing is
    sent and nothing is kept."""
    found = await _ready(client).preview(client.tenant_id, case_id, kind[:40], channel[:10])
    return MessagePreviewResponse(
        kind=found.kind,
        channel=found.channel,
        body=found.body,
        characters=found.characters,
        segments=found.segments,
        unicode=found.unicode,
        stop_line=found.stop_line,
        fields=[
            PreviewFieldModel(name=name, label=FIELD_LABEL.get(name, name), value=value)
            for name, value in found.fields
        ],
    )
