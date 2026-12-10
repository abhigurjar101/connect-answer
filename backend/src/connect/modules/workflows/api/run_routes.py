"""Running workflows and stage messages over HTTP.

Runs: every record's workflow of every kind, running, paused or finished, with filters;
one run with its steps, current stage, waits (timed moves), problems, stage messages and
timeline; pausing (a freeze), resuming and cancelling, each with a reason and an entry in
the organization's audit log. Looking needs `workflows.see`; pausing, resuming and
cancelling need `workflows.move`. A record whose owner keeps its stage (an order) is
paused here but cancelled on its own screen.

Stage messages: the rules (looking needs `workflows.see`, writing `workflows.change`, and
"send automatically" also needs the person to hold `workflows.approve`), the prepared
messages, and sending or turning one down (`workflows.messages`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.workflows.api.dependencies import WorkflowsClient, get_workflows
from connect.modules.workflows.api.permissions import CHANGE, MESSAGES, MOVE, SEE
from connect.modules.workflows.api.routes import (
    WorkflowsDefinitionModel,
    WorkflowsInstanceLineModel,
    WorkflowsInstanceModel,
    WorkflowsReasonBody,
)
from connect.modules.workflows.domain.messages import (
    Problem,
    RuleLine,
    StageMessage,
    StageRule,
    status_of,
)
from connect.modules.workflows.domain.workflows import (
    Actor,
    finished_stages,
    run_status,
    run_status_of,
    steps_of,
    waits_of,
)

router = APIRouter(prefix="/tenants/{tenant_id}/workflows", tags=["workflows"])

Client = Annotated[WorkflowsClient, Depends(get_workflows)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]
Short = Annotated[str, Query(max_length=40)]
ChannelText = Literal["text", "email", "note"]
RunStatusText = Literal["running", "paused", "finished"]


class WorkflowsRunModel(BaseModel):
    instance: WorkflowsInstanceModel
    noun: str
    stage_label: str
    status: str
    """running, paused or finished."""


class WorkflowsRunsResponse(BaseModel):
    runs: list[WorkflowsRunModel]
    """Last changed first."""
    total: int


class WorkflowsStepModel(BaseModel):
    key: str
    label: str
    kind: str
    state: str
    """passed, current, ahead or off."""
    entered_at: datetime | None


class WorkflowsWaitModel(BaseModel):
    to_stage: str
    label: str
    due_at: datetime
    paused: bool


class WorkflowsProblemModel(BaseModel):
    at: datetime
    kind: str
    """timer_refused or message_not_sent."""
    detail: str

    @classmethod
    def of(cls, problem: Problem) -> WorkflowsProblemModel:
        return cls(at=problem.at, kind=problem.kind, detail=problem.detail)


class WorkflowsStageMessageModel(BaseModel):
    id: UUID
    rule_id: UUID
    instance_id: UUID
    record_type: str
    record_id: UUID
    from_stage: str | None
    to_stage: str
    channel: str
    body: str
    status: str
    """waiting, queued, sent, not_sent or turned_down."""
    automatic: bool
    prepared_at: datetime
    decided_by: UUID | None
    decided_at: datetime | None
    sent_at: datetime | None
    problem: str

    @classmethod
    def of(cls, message: StageMessage) -> WorkflowsStageMessageModel:
        return cls(
            id=message.id,
            rule_id=message.rule_id,
            instance_id=message.instance_id,
            record_type=message.record_type,
            record_id=message.record_id,
            from_stage=message.from_stage,
            to_stage=message.to_stage,
            channel=message.channel,
            body=message.body,
            status=message.status,
            automatic=message.automatic,
            prepared_at=message.prepared_at,
            decided_by=message.decided_by,
            decided_at=message.decided_at,
            sent_at=message.sent_at,
            problem=message.problem,
        )


class WorkflowsRunDetailResponse(BaseModel):
    instance: WorkflowsInstanceModel
    definition: WorkflowsDefinitionModel
    noun: str
    owner: str
    owner_moves: bool
    """The owner moves and cancels the record on its own screen."""
    status: str
    steps: list[WorkflowsStepModel]
    waits: list[WorkflowsWaitModel]
    problems: list[WorkflowsProblemModel]
    """Newest first."""
    messages: list[WorkflowsStageMessageModel]
    """Newest first."""
    lines: list[WorkflowsInstanceLineModel]
    """The timeline, oldest first."""
    can_cancel: bool
    cancel_to: str | None
    """The cancelled stage a cancel moves it to."""
    cancel_note: str
    """Why it cannot be cancelled here, when it cannot."""


class WorkflowsCancelledResponse(BaseModel):
    instance: WorkflowsInstanceModel
    line: WorkflowsInstanceLineModel


class WorkflowsStageRuleModel(BaseModel):
    id: UUID
    record_type: str
    stage: str
    channel: str
    name: str
    body: str
    """Empty: the organization's template for the channel."""
    send_automatically: bool
    active: bool
    automatic_by: UUID | None
    created_at: datetime
    created_by: UUID
    updated_at: datetime
    updated_by: UUID

    @classmethod
    def of(cls, rule: StageRule) -> WorkflowsStageRuleModel:
        return cls(
            id=rule.id,
            record_type=rule.record_type,
            stage=rule.stage,
            channel=rule.channel,
            name=rule.name,
            body=rule.body,
            send_automatically=rule.send_automatically,
            active=rule.active,
            automatic_by=rule.automatic_by,
            created_at=rule.created_at,
            created_by=rule.created_by,
            updated_at=rule.updated_at,
            updated_by=rule.updated_by,
        )


class WorkflowsStageRulesResponse(BaseModel):
    rules: list[WorkflowsStageRuleModel]
    may_automate: bool
    """The person may make a rule send automatically."""


class WorkflowsStageRuleLineModel(BaseModel):
    at: datetime
    action: str
    by_user: UUID
    note: str

    @classmethod
    def of(cls, line: RuleLine) -> WorkflowsStageRuleLineModel:
        return cls(at=line.at, action=line.action, by_user=line.by_user, note=line.note)


class WorkflowsStageRuleHistoryResponse(BaseModel):
    lines: list[WorkflowsStageRuleLineModel]


class WorkflowsStageRuleBody(BaseModel):
    record_type: str = Field(max_length=40)
    stage: str = Field(max_length=40)
    channel: ChannelText
    name: str = Field(default="", max_length=120)
    body: str = Field(default="", max_length=1500)
    send_automatically: bool = False
    active: bool = True


class WorkflowsStageRuleChangeBody(BaseModel):
    stage: str | None = Field(default=None, max_length=40)
    channel: ChannelText | None = None
    name: str | None = Field(default=None, max_length=120)
    body: str | None = Field(default=None, max_length=1500)
    send_automatically: bool | None = None
    active: bool | None = None


class WorkflowsStageMessagesResponse(BaseModel):
    messages: list[WorkflowsStageMessageModel]
    total: int


class WorkflowsSendBody(BaseModel):
    body: str | None = Field(default=None, max_length=1500)
    """The words to send instead of those prepared."""


# ---- runs ---------------------------------------------------------------------------------


@router.get("/runs", **SEE)
async def list_workflow_runs(
    client: Client,
    record_type: Short = "",
    status: Annotated[RunStatusText | None, Query()] = None,
    stage: Short = "",
    limit: Limit = 50,
    offset: Offset = 0,
) -> WorkflowsRunsResponse:
    """Running, paused and finished workflows of every kind, last changed first."""
    found, total = await client.workflows.browse(
        client.tenant_id,
        record_type=record_type,
        status=run_status_of(status) if status else None,
        stage=stage,
        limit=limit,
        offset=offset,
    )
    finished = await client.workflows.finished(client.tenant_id)
    labels: dict[str, dict[str, str]] = {}
    runs: list[WorkflowsRunModel] = []
    for instance in found:
        if instance.record_type not in labels:
            current = await client.workflows.current(client.tenant_id, instance.record_type)
            labels[instance.record_type] = {s.key: s.label for s in current.stages}
        runs.append(
            WorkflowsRunModel(
                instance=WorkflowsInstanceModel.of(instance),
                noun=client.workflows.kind(instance.record_type).noun,
                stage_label=labels[instance.record_type].get(instance.stage, instance.stage),
                status=run_status(instance, finished.get(instance.record_type, frozenset())),
            )
        )
    return WorkflowsRunsResponse(runs=runs, total=total)


async def _detail(client: WorkflowsClient, instance_id: UUID) -> WorkflowsRunDetailResponse:
    instance = await client.workflows.instance(client.tenant_id, instance_id)
    kind = client.workflows.kind(instance.record_type)
    definition = await client.workflows.definition_of(client.tenant_id, instance)
    lines = await client.workflows.moves(client.tenant_id, instance.id)
    status = run_status(instance, finished_stages(definition.stages))
    target = client.workflows.cancel_target(instance, definition)
    if kind.owner_moves:
        note = f"Cancel the {kind.noun} on its own screen."
    elif status == "finished":
        note = "This workflow is over."
    elif instance.frozen:
        note = "Resume it first: nothing moves a paused record."
    elif target is None:
        note = f"Its workflow has no way to cancel {kind.noun}s from this stage."
    else:
        note = ""
    problems = (
        await client.messages.problems(client.tenant_id, instance.id)
        if client.messages is not None
        else []
    )
    messages = (
        (
            await client.messages.messages(
                client.tenant_id, instance_id=instance.id, limit=MAX_MESSAGES
            )
        )[0]
        if client.messages is not None
        else []
    )
    return WorkflowsRunDetailResponse(
        instance=WorkflowsInstanceModel.of(instance),
        definition=WorkflowsDefinitionModel.of(definition),
        noun=kind.noun,
        owner=kind.owner,
        owner_moves=kind.owner_moves,
        status=status,
        steps=[
            WorkflowsStepModel(
                key=s.key, label=s.label, kind=s.kind, state=s.state, entered_at=s.entered_at
            )
            for s in steps_of(definition, instance, lines)
        ],
        waits=[
            WorkflowsWaitModel(to_stage=w.to_stage, label=w.label, due_at=w.due_at, paused=w.paused)
            for w in waits_of(definition, instance)
        ]
        if status != "finished"
        else [],
        problems=[WorkflowsProblemModel.of(p) for p in problems],
        messages=[WorkflowsStageMessageModel.of(m) for m in messages],
        lines=[WorkflowsInstanceLineModel.of(line) for line in lines],
        can_cancel=not note,
        cancel_to=target.to_stage if target is not None and not note else None,
        cancel_note=note,
    )


MAX_MESSAGES = 100


@router.get("/runs/{instance_id}", **SEE)
async def get_workflow_run(instance_id: UUID, client: Client) -> WorkflowsRunDetailResponse:
    """One run: its steps, current stage, waits, problems, stage messages and timeline."""
    return await _detail(client, instance_id)


@router.post("/runs/{instance_id}/pause", **MOVE)
async def pause_workflow_run(
    instance_id: UUID, body: WorkflowsReasonBody, client: Client
) -> WorkflowsRunDetailResponse:
    """Pause a run (a freeze): nothing moves it, not a person, an AI employee or a timer,
    until it is resumed. A reason is needed; the audit log keeps who and when."""
    await client.workflows.freeze(
        client.tenant_id, Actor.person(client.user_id), instance_id, reason=body.reason
    )
    return await _detail(client, instance_id)


@router.post("/runs/{instance_id}/resume", **MOVE)
async def resume_workflow_run(
    instance_id: UUID, body: WorkflowsReasonBody, client: Client
) -> WorkflowsRunDetailResponse:
    await client.workflows.unfreeze(
        client.tenant_id, Actor.person(client.user_id), instance_id, reason=body.reason
    )
    return await _detail(client, instance_id)


@router.post("/runs/{instance_id}/cancel", **MOVE)
async def cancel_workflow_run(
    instance_id: UUID, body: WorkflowsReasonBody, client: Client
) -> WorkflowsRunDetailResponse:
    """Cancel a run: move it to its cancelled stage with a reason. Refused (409) for a
    record whose owner keeps its stage, a paused run, or a stage with no way to cancel."""
    await client.workflows.cancel(
        client.tenant_id, Actor.person(client.user_id), instance_id, reason=body.reason
    )
    return await _detail(client, instance_id)


# ---- stage rules and messages -------------------------------------------------------------


@router.get("/stage-rules", **SEE)
async def list_workflow_stage_rules(
    client: Client, record_type: Short = ""
) -> WorkflowsStageRulesResponse:
    rules = await client.stage_messages.rules(client.tenant_id, record_type)
    return WorkflowsStageRulesResponse(
        rules=[WorkflowsStageRuleModel.of(r) for r in rules], may_automate=client.may_automate
    )


@router.post("/stage-rules", **CHANGE)
async def add_workflow_stage_rule(
    body: WorkflowsStageRuleBody, client: Client
) -> WorkflowsStageRuleModel:
    """A message to prepare when a record enters a stage. It waits for a person unless
    "send automatically" is on, which needs `workflows.approve`."""
    made = await client.stage_messages.add_rule(
        client.tenant_id,
        client.user_id,
        record_type=body.record_type,
        stage=body.stage,
        channel=body.channel,
        name=body.name,
        body=body.body,
        send_automatically=body.send_automatically,
        active=body.active,
        may_automate=client.may_automate,
    )
    return WorkflowsStageRuleModel.of(made)


@router.put("/stage-rules/{rule_id}", **CHANGE)
async def change_workflow_stage_rule(
    rule_id: UUID, body: WorkflowsStageRuleChangeBody, client: Client
) -> WorkflowsStageRuleModel:
    changed = await client.stage_messages.change_rule(
        client.tenant_id,
        client.user_id,
        rule_id,
        stage=body.stage,
        channel=body.channel,
        name=body.name,
        body=body.body,
        send_automatically=body.send_automatically,
        active=body.active,
        may_automate=client.may_automate,
    )
    return WorkflowsStageRuleModel.of(changed)


@router.get("/stage-rules/{rule_id}/history", **SEE)
async def get_workflow_stage_rule_history(
    rule_id: UUID, client: Client
) -> WorkflowsStageRuleHistoryResponse:
    lines = await client.stage_messages.rule_history(client.tenant_id, rule_id)
    return WorkflowsStageRuleHistoryResponse(
        lines=[WorkflowsStageRuleLineModel.of(line) for line in lines]
    )


@router.get("/stage-messages", **SEE)
async def list_workflow_stage_messages(
    client: Client,
    status: Short = "",
    record_type: Short = "",
    instance_id: UUID | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> WorkflowsStageMessagesResponse:
    """Prepared messages, newest first."""
    found, total = await client.stage_messages.messages(
        client.tenant_id,
        status=status_of(status) if status else None,
        record_type=record_type,
        instance_id=instance_id,
        limit=limit,
        offset=offset,
    )
    return WorkflowsStageMessagesResponse(
        messages=[WorkflowsStageMessageModel.of(m) for m in found], total=total
    )


@router.post("/stage-messages/{message_id}/send", **MESSAGES)
async def send_workflow_stage_message(
    message_id: UUID, body: WorkflowsSendBody, client: Client
) -> WorkflowsStageMessageModel:
    """Send a prepared message, with changed words if given. A text or an email goes
    through messaging, which asks the contact's consent; one that cannot go is kept as not
    sent with the reason. Sent once (409 after)."""
    sent = await client.stage_messages.send(
        client.tenant_id, client.user_id, message_id, body=body.body
    )
    return WorkflowsStageMessageModel.of(sent)


@router.post("/stage-messages/{message_id}/turn-down", **MESSAGES)
async def turn_down_workflow_stage_message(
    message_id: UUID, body: WorkflowsReasonBody, client: Client
) -> WorkflowsStageMessageModel:
    done = await client.stage_messages.turn_down(
        client.tenant_id, client.user_id, message_id, reason=body.reason
    )
    return WorkflowsStageMessageModel.of(done)
