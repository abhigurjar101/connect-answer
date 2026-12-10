"""Workflows over HTTP: the record kinds each module registers, the definitions (a list,
the current one, one version, every version, its history, a new draft, changing a draft,
approving and retiring), and the instances (by record, one, its history, a list by stage,
moving, freezing and unfreezing).

Looking needs `workflows.see`; a draft and changing it need `workflows.change`; approving
and retiring need `workflows.approve`; moving, freezing and unfreezing need
`workflows.move`. The signed-in person is the one who acts: an AI employee never comes
through these routes. A record whose owner keeps its stage (an order) is moved on its
owner's routes, never here. Every route names the organization in the path, the signed-in
person must belong to it, and a workflow of another organization is answered as not found.
`legacy_id` is never returned. Nothing is deleted. Listing the definitions installs a
record kind's default the first time, so a tenant always sees the workflow in use.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.workflows.api.dependencies import WorkflowsClient, get_workflows
from connect.modules.workflows.api.permissions import APPROVE, CHANGE, MOVE, SEE
from connect.modules.workflows.domain.workflows import (
    MAX_CHECKS,
    Actor,
    Applied,
    Definition,
    DefinitionLine,
    Instance,
    InstanceLine,
    Move,
    RecordKind,
    Stage,
    State,
    Timer,
    state_of,
)

router = APIRouter(prefix="/tenants/{tenant_id}/workflows", tags=["workflows"])

Client = Annotated[WorkflowsClient, Depends(get_workflows)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]
Short = Annotated[str, Query(max_length=40)]
StageKindText = Literal["start", "working", "waiting", "done", "cancelled"]
OriginText = Literal["person", "employee", "timer"]
UnitText = Literal["hours", "days"]


class WorkflowsStageModel(BaseModel):
    key: str = Field(max_length=40)
    label: str = Field(max_length=80)
    order: int = Field(default=0, ge=0, le=9999)
    kind: StageKindText = "working"
    """start (exactly one), working, waiting, done or cancelled."""
    active: bool = True

    @classmethod
    def of(cls, stage: Stage) -> WorkflowsStageModel:
        return cls(
            key=stage.key,
            label=stage.label,
            order=stage.order,
            kind=stage.kind,
            active=stage.active,
        )

    def stage(self) -> Stage:
        return Stage(self.key, self.label, self.order, self.kind, self.active)


class WorkflowsMoveModel(BaseModel):
    from_stage: str = Field(max_length=40)
    to_stage: str = Field(max_length=40)
    by: list[OriginText] = Field(default_factory=lambda: ["person"], max_length=3)
    """Who may make it. A timer makes it only when it carries `after_amount`."""
    reason_required: bool = False
    checks: list[str] = Field(default_factory=list[str], max_length=MAX_CHECKS)
    """The owner's named checks that must pass first."""
    after_amount: int | None = Field(default=None, ge=1, le=8760)
    after_unit: UnitText | None = None
    """With `after_amount`: after that many hours or days in the stage, a timer moves it."""

    @classmethod
    def of(cls, move: Move) -> WorkflowsMoveModel:
        return cls(
            from_stage=move.from_stage,
            to_stage=move.to_stage,
            by=sorted(move.by),
            reason_required=move.reason_required,
            checks=list(move.checks),
            after_amount=move.after.amount if move.after else None,
            after_unit=move.after.unit if move.after else None,
        )

    def move(self) -> Move:
        after = (
            Timer(self.after_amount, self.after_unit or "days")
            if self.after_amount is not None
            else None
        )
        return Move(
            from_stage=self.from_stage,
            to_stage=self.to_stage,
            by=frozenset(self.by),
            reason_required=self.reason_required,
            checks=tuple(self.checks),
            after=after,
        )


class WorkflowsKindModel(BaseModel):
    owner: str
    record_type: str
    noun: str
    checks: list[str]
    """The named checks a move of this kind may name."""
    fixed_stages: bool
    """The owner knows each stage by its key: a version keeps the default's stage keys."""
    owner_moves: bool
    """The owner moves its records itself, on its own routes."""
    default_stages: list[WorkflowsStageModel]
    default_moves: list[WorkflowsMoveModel]

    @classmethod
    def of(cls, kind: RecordKind) -> WorkflowsKindModel:
        return cls(
            owner=kind.owner,
            record_type=kind.record_type,
            noun=kind.noun,
            checks=sorted(kind.checks),
            fixed_stages=kind.fixed_stages,
            owner_moves=kind.owner_moves,
            default_stages=[WorkflowsStageModel.of(s) for s in kind.default.stages],
            default_moves=[WorkflowsMoveModel.of(m) for m in kind.default.moves],
        )


class WorkflowsKindsResponse(BaseModel):
    kinds: list[WorkflowsKindModel]


class WorkflowsDefinitionModel(BaseModel):
    id: UUID
    owner: str
    record_type: str
    name: str
    version: int
    state: str
    """draft, approved or retired."""
    stages: list[WorkflowsStageModel]
    moves: list[WorkflowsMoveModel]
    origin: str
    """person, employee (an AI employee proposed it) or system (the owner's default)."""
    proposed_by: str
    created_at: datetime
    created_by: UUID | None
    updated_at: datetime
    updated_by: UUID | None
    approved_at: datetime | None
    approved_by: UUID | None
    retired_at: datetime | None
    retired_by: UUID | None
    retire_reason: str
    note: str
    source: str

    @classmethod
    def of(cls, definition: Definition) -> WorkflowsDefinitionModel:
        return cls(
            id=definition.id,
            owner=definition.owner,
            record_type=definition.record_type,
            name=definition.name,
            version=definition.version,
            state=definition.state,
            stages=[WorkflowsStageModel.of(s) for s in definition.stages],
            moves=[WorkflowsMoveModel.of(m) for m in definition.moves],
            origin=definition.origin,
            proposed_by=definition.proposed_by,
            created_at=definition.created_at,
            created_by=definition.created_by,
            updated_at=definition.updated_at,
            updated_by=definition.updated_by,
            approved_at=definition.approved_at,
            approved_by=definition.approved_by,
            retired_at=definition.retired_at,
            retired_by=definition.retired_by,
            retire_reason=definition.retire_reason,
            note=definition.note,
            source=definition.source,
        )


class WorkflowsDefinitionsResponse(BaseModel):
    definitions: list[WorkflowsDefinitionModel]
    total: int


class WorkflowsVersionsResponse(BaseModel):
    versions: list[WorkflowsDefinitionModel]
    """Oldest first."""


class WorkflowsDefinitionLineModel(BaseModel):
    at: datetime
    action: str
    state: str
    by_user: UUID | None
    by_employee: str
    note: str

    @classmethod
    def of(cls, line: DefinitionLine) -> WorkflowsDefinitionLineModel:
        return cls(
            at=line.at,
            action=line.action,
            state=line.state,
            by_user=line.by_user,
            by_employee=line.by_employee,
            note=line.note,
        )


class WorkflowsDefinitionHistoryResponse(BaseModel):
    lines: list[WorkflowsDefinitionLineModel]
    """Oldest first."""


class WorkflowsDraftBody(BaseModel):
    record_type: str = Field(max_length=40)
    name: str = Field(default="", max_length=120)
    stages: list[WorkflowsStageModel] = Field(default_factory=list[WorkflowsStageModel])
    """Empty: a copy of the approved version."""
    moves: list[WorkflowsMoveModel] = Field(default_factory=list[WorkflowsMoveModel])
    note: str = Field(default="", max_length=1000)


class WorkflowsChangeBody(BaseModel):
    name: str = Field(default="", max_length=120)
    stages: list[WorkflowsStageModel] = Field(default_factory=list[WorkflowsStageModel])
    """Empty: the stages and moves stay as they are."""
    moves: list[WorkflowsMoveModel] = Field(default_factory=list[WorkflowsMoveModel])
    note: str = Field(default="", max_length=1000)


class WorkflowsApproveBody(BaseModel):
    note: str = Field(default="", max_length=1000)


class WorkflowsReasonBody(BaseModel):
    reason: str = Field(default="", max_length=500)


class WorkflowsMoveBody(BaseModel):
    to: str = Field(max_length=40)
    reason: str = Field(default="", max_length=500)


class WorkflowsInstanceModel(BaseModel):
    id: UUID
    owner: str
    record_type: str
    record_id: UUID
    definition_id: UUID
    definition_version: int
    stage: str
    entered_at: datetime
    frozen: bool
    frozen_reason: str
    frozen_by: UUID | None
    frozen_at: datetime | None
    created_at: datetime
    updated_at: datetime
    source: str

    @classmethod
    def of(cls, instance: Instance) -> WorkflowsInstanceModel:
        return cls(
            id=instance.id,
            owner=instance.owner,
            record_type=instance.record_type,
            record_id=instance.record_id,
            definition_id=instance.definition_id,
            definition_version=instance.definition_version,
            stage=instance.stage,
            entered_at=instance.entered_at,
            frozen=instance.frozen,
            frozen_reason=instance.frozen_reason,
            frozen_by=instance.frozen_by,
            frozen_at=instance.frozen_at,
            created_at=instance.created_at,
            updated_at=instance.updated_at,
            source=instance.source,
        )


class WorkflowsInstancesResponse(BaseModel):
    instances: list[WorkflowsInstanceModel]
    """Longest in their stage first."""
    total: int


class WorkflowsInstanceLineModel(BaseModel):
    action: str
    """started, moved, synced, frozen or unfrozen."""
    from_stage: str | None
    to_stage: str
    at: datetime
    origin: str
    """person, employee, timer or system."""
    by_user: UUID | None
    by_employee: str
    reason: str

    @classmethod
    def of(cls, line: InstanceLine) -> WorkflowsInstanceLineModel:
        return cls(
            action=line.action,
            from_stage=line.from_stage,
            to_stage=line.to_stage,
            at=line.at,
            origin=line.origin,
            by_user=line.by_user,
            by_employee=line.by_employee,
            reason=line.reason,
        )


class WorkflowsInstanceHistoryResponse(BaseModel):
    lines: list[WorkflowsInstanceLineModel]
    """Oldest first."""


class WorkflowsMovedResponse(BaseModel):
    instance: WorkflowsInstanceModel
    line: WorkflowsInstanceLineModel

    @classmethod
    def of(cls, applied: Applied) -> WorkflowsMovedResponse:
        return cls(
            instance=WorkflowsInstanceModel.of(applied.instance),
            line=WorkflowsInstanceLineModel.of(applied.line),
        )


def _state(value: str) -> State | None:
    return state_of(value) if value else None


def _person(client: WorkflowsClient) -> Actor:
    return Actor.person(client.user_id)


@router.get("/kinds", **SEE)
async def list_workflow_kinds(client: Client) -> WorkflowsKindsResponse:
    """Every kind of record a module registered a workflow for."""
    kinds = client.workflows.kinds()
    return WorkflowsKindsResponse(kinds=[WorkflowsKindModel.of(k) for k in kinds])


@router.get("/definitions", **SEE)
async def list_workflow_definitions(
    client: Client,
    owner: Short = "",
    record_type: Short = "",
    state: Short = "",
    limit: Limit = 50,
    offset: Offset = 0,
) -> WorkflowsDefinitionsResponse:
    """Definitions that fit the filters, last changed first, and how many fit in all."""
    found, total = await client.workflows.page(
        client.tenant_id,
        owner=owner,
        record_type=record_type,
        state=_state(state),
        limit=limit,
        offset=offset,
    )
    return WorkflowsDefinitionsResponse(
        definitions=[WorkflowsDefinitionModel.of(d) for d in found], total=total
    )


@router.get("/definitions/current", **SEE)
async def get_current_workflow(client: Client, record_type: Short) -> WorkflowsDefinitionModel:
    """The approved version of a record type's workflow."""
    found = await client.workflows.current(client.tenant_id, record_type)
    return WorkflowsDefinitionModel.of(found)


@router.post("/definitions", **CHANGE)
async def add_workflow_draft(body: WorkflowsDraftBody, client: Client) -> WorkflowsDefinitionModel:
    """A new draft, the next version. With no stages it copies the approved version.
    Nothing uses it until it is approved."""
    made = await client.workflows.draft(
        client.tenant_id,
        _person(client),
        body.record_type,
        name=body.name,
        stages=[s.stage() for s in body.stages],
        moves=[m.move() for m in body.moves],
        note=body.note,
    )
    return WorkflowsDefinitionModel.of(made)


@router.get("/definitions/{definition_id}", **SEE)
async def get_workflow_definition(definition_id: UUID, client: Client) -> WorkflowsDefinitionModel:
    found = await client.workflows.existing(client.tenant_id, definition_id)
    return WorkflowsDefinitionModel.of(found)


@router.put("/definitions/{definition_id}", **CHANGE)
async def change_workflow_draft(
    definition_id: UUID, body: WorkflowsChangeBody, client: Client
) -> WorkflowsDefinitionModel:
    """Change a draft. An approved or retired version never changes."""
    changed = await client.workflows.change(
        client.tenant_id,
        _person(client),
        definition_id,
        name=body.name,
        stages=[s.stage() for s in body.stages],
        moves=[m.move() for m in body.moves],
        note=body.note,
    )
    return WorkflowsDefinitionModel.of(changed)


@router.get("/definitions/{definition_id}/versions", **SEE)
async def list_workflow_versions(definition_id: UUID, client: Client) -> WorkflowsVersionsResponse:
    versions = await client.workflows.versions(client.tenant_id, definition_id)
    return WorkflowsVersionsResponse(versions=[WorkflowsDefinitionModel.of(v) for v in versions])


@router.get("/definitions/{definition_id}/history", **SEE)
async def get_workflow_definition_history(
    definition_id: UUID, client: Client
) -> WorkflowsDefinitionHistoryResponse:
    lines = await client.workflows.history(client.tenant_id, definition_id)
    return WorkflowsDefinitionHistoryResponse(
        lines=[WorkflowsDefinitionLineModel.of(line) for line in lines]
    )


@router.post("/definitions/{definition_id}/approve", **APPROVE)
async def approve_workflow(
    definition_id: UUID, body: WorkflowsApproveBody, client: Client
) -> WorkflowsDefinitionModel:
    """Approve a draft. The version it replaces is retired and its records follow the new
    one. A stage that still holds records is not removed or switched off (409)."""
    approved = await client.workflows.approve(
        client.tenant_id, _person(client), definition_id, note=body.note
    )
    return WorkflowsDefinitionModel.of(approved)


@router.post("/definitions/{definition_id}/retire", **APPROVE)
async def retire_workflow(
    definition_id: UUID, body: WorkflowsReasonBody, client: Client
) -> WorkflowsDefinitionModel:
    """Retire a draft. The approved version is replaced by approving another; while records
    sit in it, it is never retired (409)."""
    retired = await client.workflows.retire(
        client.tenant_id, _person(client), definition_id, reason=body.reason
    )
    return WorkflowsDefinitionModel.of(retired)


@router.post("/definitions/{definition_id}/restore", **CHANGE)
async def restore_workflow_version(
    definition_id: UUID, body: WorkflowsApproveBody, client: Client
) -> WorkflowsDefinitionModel:
    """A new draft with the stages and moves of this earlier version, for the approver.
    The approved version keeps applying until then (wave 3)."""
    made = await client.workflows.restore(
        client.tenant_id, _person(client), definition_id, note=body.note
    )
    return WorkflowsDefinitionModel.of(made)


@router.post("/definitions/{definition_id}/rollback", **CHANGE)
async def roll_back_workflow(
    definition_id: UUID, body: WorkflowsApproveBody, client: Client
) -> WorkflowsDefinitionModel:
    """One step back for this version's record type: a draft of the version approved before
    the one in force, for the approver (wave 3)."""
    found = await client.workflows.existing(client.tenant_id, definition_id)
    made = await client.workflows.rollback(
        client.tenant_id, _person(client), found.record_type, note=body.note
    )
    return WorkflowsDefinitionModel.of(made)


@router.get("/instances", **SEE)
async def list_workflow_instances(
    client: Client,
    record_type: Short,
    stage: Short = "",
    frozen: bool | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> WorkflowsInstancesResponse:
    """The records of a type, in one stage when one is named, longest in it first."""
    found, total = await client.workflows.page_instances(
        client.tenant_id, record_type, stage=stage, frozen=frozen, limit=limit, offset=offset
    )
    return WorkflowsInstancesResponse(
        instances=[WorkflowsInstanceModel.of(i) for i in found], total=total
    )


@router.get("/instances/by-record", **SEE)
async def get_workflow_instance_of_record(
    client: Client, record_type: Short, record_id: UUID
) -> WorkflowsInstanceModel:
    found = await client.workflows.instance_of(client.tenant_id, record_type, record_id)
    return WorkflowsInstanceModel.of(found)


@router.get("/instances/{instance_id}", **SEE)
async def get_workflow_instance(instance_id: UUID, client: Client) -> WorkflowsInstanceModel:
    found = await client.workflows.instance(client.tenant_id, instance_id)
    return WorkflowsInstanceModel.of(found)


@router.get("/instances/{instance_id}/history", **SEE)
async def get_workflow_instance_history(
    instance_id: UUID, client: Client
) -> WorkflowsInstanceHistoryResponse:
    lines = await client.workflows.moves(client.tenant_id, instance_id)
    return WorkflowsInstanceHistoryResponse(
        lines=[WorkflowsInstanceLineModel.of(line) for line in lines]
    )


@router.post("/instances/{instance_id}/move", **MOVE)
async def move_workflow_instance(
    instance_id: UUID, body: WorkflowsMoveBody, client: Client
) -> WorkflowsMovedResponse:
    """Move a record to another stage. The move must be allowed, the record not frozen, the
    reason given when the move needs one, and the owner's named checks must pass. A record
    whose owner keeps its stage (an order) is refused here (409): it moves on its own
    routes."""
    applied = await client.workflows.move(
        client.tenant_id, _person(client), instance_id, body.to, reason=body.reason
    )
    return WorkflowsMovedResponse.of(applied)


@router.post("/instances/{instance_id}/freeze", **MOVE)
async def freeze_workflow_instance(
    instance_id: UUID, body: WorkflowsReasonBody, client: Client
) -> WorkflowsInstanceModel:
    """Freeze a record: nothing moves it, not a person, an AI employee or a timer, until it
    is unfrozen. A reason is needed."""
    frozen = await client.workflows.freeze(
        client.tenant_id, _person(client), instance_id, reason=body.reason
    )
    return WorkflowsInstanceModel.of(frozen)


@router.post("/instances/{instance_id}/unfreeze", **MOVE)
async def unfreeze_workflow_instance(
    instance_id: UUID, body: WorkflowsReasonBody, client: Client
) -> WorkflowsInstanceModel:
    thawed = await client.workflows.unfreeze(
        client.tenant_id, _person(client), instance_id, reason=body.reason
    )
    return WorkflowsInstanceModel.of(thawed)
