"""GF15: where the AI stops, over HTTP (Intake settings).

- `GET /tenants/{id}/intake/endpoint`: the organization's endpoint, whether it is on (off
  for every organization until then), its words and warnings. Settings read.
- `PUT .../endpoint`: set it (step, hand-over scope, the person's task). Does not switch it
  on. Settings write, payment, owner or administrator; while it is on, needs `previewed`.
- `POST .../endpoint/preview?last=20`: what an endpoint (the body's, else the saved one)
  would change for the last N orders. Writes nothing. Settings read.
- `PUT .../endpoint/switch`: on or off. Settings write, payment, owner or administrator; on
  needs `previewed`. Audited.

What happened on one order is part of the case (`CaseResponse.endpoint`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, get_args
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.intake.api.dependencies import ClientIntake, get_client_intake, get_paid_intake
from connect.modules.intake.api.permissions import CHANGE_SETTINGS, SEE_SETTINGS
from connect.modules.intake.application.endpoint import EndpointDesk, EndpointView
from connect.modules.intake.domain.endpoint import (
    MAX_DUE_HOURS,
    MAX_INSTRUCTIONS,
    MAX_LABEL,
    PREVIEW_DEFAULT,
    PREVIEW_MAX,
    EndpointRun,
    Preview,
    PreviewCase,
)
from connect.modules.intake.domain.workflow import (
    ENDPOINT_STAGES,
    SCOPE_LABEL,
    STAGE_LABEL,
    Endpoint,
    EndpointTask,
    HandoverScope,
)
from connect.platform.common.errors import ServiceUnavailableError

router = APIRouter(prefix="/tenants/{tenant_id}/intake", tags=["intake"])

Viewer = Annotated[ClientIntake, Depends(get_client_intake)]
Client = Annotated[ClientIntake, Depends(get_paid_intake)]

EndpointStage = Literal[
    "order",
    "documents",
    "eligibility",
    "same_similar",
    "authorization",
    "registration",
    "review",
    "schedule",
    "handover",
]
assert get_args(EndpointStage) == ENDPOINT_STAGES


def _desk(client: ClientIntake) -> EndpointDesk:
    if client.endpoint is None:
        raise ServiceUnavailableError("where the AI stops is not set up here")
    return client.endpoint


class EndpointTaskModel(BaseModel):
    label: str = Field(max_length=MAX_LABEL)
    role: str = Field(default="", max_length=60)
    """owner, admin, member or one of the organization's own roles. Empty: anyone."""
    instructions: str = Field(default="", max_length=MAX_INSTRUCTIONS)
    due_hours: int | None = Field(default=None, ge=1, le=MAX_DUE_HOURS)


class EndpointModel(BaseModel):
    stop_after: EndpointStage = "handover"
    stop_after_label: str = ""
    scope: HandoverScope = "order"
    scope_label: str = ""
    task: EndpointTaskModel | None = None

    @classmethod
    def of(cls, endpoint: Endpoint) -> EndpointModel:
        task = endpoint.task
        return cls(
            stop_after=endpoint.stop_after,  # pyright: ignore[reportArgumentType]
            stop_after_label=STAGE_LABEL[endpoint.stop_after],
            scope=endpoint.scope,
            scope_label=SCOPE_LABEL[endpoint.scope],
            task=EndpointTaskModel(
                label=task.label,
                role=task.role,
                instructions=task.instructions,
                due_hours=task.due_hours,
            )
            if task is not None
            else None,
        )

    def endpoint(self) -> Endpoint:
        task = self.task
        return Endpoint(
            stop_after=self.stop_after,
            scope=self.scope,
            task=EndpointTask(task.label, task.role, task.instructions, task.due_hours)
            if task is not None
            else None,
        )


class StepChoiceModel(BaseModel):
    key: str
    label: str


class EndpointResponse(BaseModel):
    on: bool
    """Off for every organization until an owner or administrator switches it on."""
    endpoint: EndpointModel | None
    words: str
    warnings: list[str]
    processes: int
    """Approved processes that name an endpoint of their own."""
    steps: list[StepChoiceModel]
    """The steps the AI may stop after, in order."""
    scopes: list[StepChoiceModel]

    @classmethod
    def of(cls, view: EndpointView) -> EndpointResponse:
        return cls(
            on=view.on,
            endpoint=EndpointModel.of(view.endpoint) if view.endpoint is not None else None,
            words=view.words,
            warnings=list(view.warnings),
            processes=view.processes,
            steps=[StepChoiceModel(key=s, label=STAGE_LABEL[s]) for s in ENDPOINT_STAGES],
            scopes=[StepChoiceModel(key=k, label=v) for k, v in SCOPE_LABEL.items()],
        )


class EndpointSaveBody(BaseModel):
    endpoint: EndpointModel
    previewed: bool = False


class EndpointSwitchBody(BaseModel):
    on: bool
    previewed: bool = False


class EndpointPreviewBody(BaseModel):
    endpoint: EndpointModel | None = None
    """The endpoint to try; the saved one when absent."""


class EndpointPreviewCaseModel(BaseModel):
    case_id: UUID
    case_number: str
    stage: str
    stage_label: str
    act: Literal["will_stop", "past", "finished"]
    skipped: list[str]
    """The steps it would no longer run, by name."""

    @classmethod
    def of(cls, found: PreviewCase) -> EndpointPreviewCaseModel:
        return cls(
            case_id=found.case_id,
            case_number=found.case_number,
            stage=found.stage,
            stage_label=STAGE_LABEL[found.stage],
            act=found.act,
            skipped=[STAGE_LABEL[s] for s in found.skipped],
        )


class EndpointPreviewResponse(BaseModel):
    endpoint: EndpointModel
    words: str
    warnings: list[str]
    cases: list[EndpointPreviewCaseModel]
    will_stop: int
    past: int
    finished: int
    processes: int

    @classmethod
    def of(cls, preview: Preview) -> EndpointPreviewResponse:
        cases = [EndpointPreviewCaseModel.of(c) for c in preview.cases]
        return cls(
            endpoint=EndpointModel.of(preview.endpoint),
            words=preview.words,
            warnings=list(preview.warnings),
            cases=cases,
            will_stop=sum(1 for c in cases if c.act == "will_stop"),
            past=sum(1 for c in cases if c.act == "past"),
            finished=sum(1 for c in cases if c.act == "finished"),
            processes=preview.processes,
        )


class EndpointRunModel(BaseModel):
    """GF15: where the AI's part of this order stopped, and the person's task after it."""

    stopped_at: str
    stopped_at_label: str
    scope: HandoverScope
    scope_label: str
    at: datetime
    words: str
    """"Stopped at: Hand over; waiting on: Create the sales order (intake role)"."""
    task_label: str = ""
    task_role: str = ""
    task_state: Literal["none", "open", "done"] = "none"
    task_item_id: UUID | None = None
    task_done_at: datetime | None = None
    patient_in_system: bool = False
    """Hand over found or added the patient in the client's order system."""
    patient_created: bool = False
    files: int = 0

    @classmethod
    def of(cls, run: EndpointRun) -> EndpointRunModel:
        return cls(
            stopped_at=run.stopped_at,
            stopped_at_label=STAGE_LABEL[run.stopped_at],
            scope=run.scope,
            scope_label=SCOPE_LABEL[run.scope],
            at=run.at,
            words=run.words,
            task_label=run.task_label,
            task_role=run.task_role,
            task_state=run.task_state,
            task_item_id=run.task_item,
            task_done_at=run.task_done_at,
            patient_in_system=bool(run.patient_ref),
            patient_created=run.patient_created,
            files=run.files,
        )


@router.get("/endpoint", **SEE_SETTINGS)
async def get_intake_endpoint(client: Viewer) -> EndpointResponse:
    """Where the AI stops for this organization, and whether it is on."""
    return EndpointResponse.of(await _desk(client).view(client.tenant_id))


@router.put("/endpoint", **CHANGE_SETTINGS)
async def save_intake_endpoint(body: EndpointSaveBody, client: Client) -> EndpointResponse:
    """Set where the AI stops. Saving does not switch it on."""
    return EndpointResponse.of(
        await _desk(client).save(
            client.tenant_id, client.actor, body.endpoint.endpoint(), previewed=body.previewed
        )
    )


@router.post("/endpoint/preview", **SEE_SETTINGS)
async def preview_intake_endpoint(
    client: Viewer,
    body: EndpointPreviewBody,
    last: Annotated[int, Query(ge=1, le=PREVIEW_MAX)] = PREVIEW_DEFAULT,
) -> EndpointPreviewResponse:
    """What the endpoint would change for the last N orders. Writes nothing."""
    endpoint = body.endpoint.endpoint() if body.endpoint is not None else None
    return EndpointPreviewResponse.of(await _desk(client).preview(client.tenant_id, last, endpoint))


@router.put("/endpoint/switch", **CHANGE_SETTINGS)
async def switch_intake_endpoint(body: EndpointSwitchBody, client: Client) -> EndpointResponse:
    """Switch where the AI stops on (after the preview) or off."""
    return EndpointResponse.of(
        await _desk(client).switch(
            client.tenant_id, client.actor, body.on, previewed=body.previewed
        )
    )
