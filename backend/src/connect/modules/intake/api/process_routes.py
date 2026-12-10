"""A client's own intake process over HTTP: `/tenants/{id}/intake/process/...`.

What a process may name (the facts, the operators, the actions), the starting templates,
the client's processes with their plain words and warnings, checking a body without saving
it, and trying a version on past orders. Making, changing, approving and retiring a
process go through the `rules` routes (owner `intake`, kind `process`): only a person
approves one.

Looking needs Intake's settings read permission; trying needs what changing rules needs
(Intake's settings write permission, as an owner or an administrator). The tenant in the
path must be one the signed-in person belongs to, as on every Intake route.
"""

from __future__ import annotations

import base64
import binascii
from datetime import date, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.intake.api.dependencies import ClientIntake, get_client_intake
from connect.modules.intake.api.permissions import CHANGE_SETTINGS, SEE_SETTINGS
from connect.modules.intake.application.process_desk import (
    Checked,
    DryRun,
    ProcessDesk,
    ProcessView,
    check,
)
from connect.modules.intake.domain.process import (
    ACTION_KINDS,
    ACTION_LABEL,
    ACTION_NEEDS,
    AUTONOMY_LABEL,
    FACTS,
    FIXED_START,
    MAX_HOURS,
    MOMENT_LABEL,
    MOMENTS,
    MUST_FOLLOW,
    NO_VALUE,
    OPERATOR_LABEL,
    OPERATORS,
    OPERATORS_FOR,
    PRIORITIES,
    PROCESS_KIND,
    PROCESS_OWNER,
    PROCESS_SCOPE,
    PROCESS_TEMPLATES,
    ROLES,
    STEP_STAGES,
    TEMPLATES,
    TIMING_KEYS,
    TIMING_LABEL,
    plain_words,
    process_body,
)
from connect.modules.intake.domain.process_try import DEFAULT_TRIES, MAX_TRIES, TryResult
from connect.modules.intake.domain.templates import KIND_LABEL as MESSAGE_LABEL
from connect.modules.intake.domain.workflow import (
    AUTONOMY_LEVELS,
    NEW_CLIENT_LEVEL,
    OWNER,
    STAGE_LABEL,
    TEAM,
)
from connect.platform.common.errors import ServiceUnavailableError, ValidationError

router = APIRouter(prefix="/tenants/{tenant_id}/intake/process", tags=["intake-process"])

Viewer = Annotated[ClientIntake, Depends(get_client_intake)]
_NAMES = {member.key: member.name for member in TEAM}


def _desk(client: ClientIntake) -> ProcessDesk:
    if client.processes is None:
        raise ServiceUnavailableError("processes are not set up here")
    return client.processes


class KeyLabel(BaseModel):
    key: str
    label: str


class StepRuleModel(BaseModel):
    stage: str
    why: str


class ProcessStepInfo(BaseModel):
    stage: str
    label: str
    owner: str
    owner_name: str
    can_switch_off: bool
    after: list[StepRuleModel]
    """The steps that must come before it, and why."""
    team_level: str
    """The team member's level in the Intake settings: a step with no level of its own runs
    at it, and a browser agent block follows it (Shadow, Suggest or Automatic)."""


class FactModel(BaseModel):
    key: str
    type: str
    label: str
    values: list[str]
    known_after: str | None
    known_after_label: str
    operators: list[str]


class OperatorModel(BaseModel):
    key: str
    label: str
    needs_value: bool


class ActionModel(BaseModel):
    kind: str
    label: str
    needs: list[str]


class ProcessVocabularyResponse(BaseModel):
    owner: str
    kind: str
    scope_keys: list[str]
    fixed_start: list[KeyLabel]
    steps: list[ProcessStepInfo]
    facts: list[FactModel]
    operators: list[OperatorModel]
    actions: list[ActionModel]
    moments: list[KeyLabel]
    message_templates: list[KeyLabel]
    roles: list[str]
    priorities: list[str]
    autonomy_levels: list[KeyLabel]
    timings: list[KeyLabel]
    statuses: list[KeyLabel]
    """The client's board statuses, for "move to a board status"."""
    ceiling: str
    """The highest level a process may set, from the Intake settings."""
    max_hours: int
    max_tries: int


class ProcessTemplateModel(BaseModel):
    key: str
    name: str
    description: str
    body: dict[str, Any]
    words: list[str]


class ProcessTemplatesResponse(BaseModel):
    templates: list[ProcessTemplateModel]
    built_in: ProcessTemplateModel
    """What orders follow when none of the client's processes applies."""


class ProcessModel(BaseModel):
    id: UUID
    name: str
    scope: dict[str, str]
    version: int
    state: str
    effective_from: date | None
    origin: str
    proposed_by: str
    created_at: datetime
    created_by: UUID | None
    updated_at: datetime
    approved_at: datetime | None
    approved_by: UUID | None
    retired_at: datetime | None
    retire_reason: str
    note: str
    body: dict[str, Any]
    ok: bool
    """False when the kept body no longer reads: orders follow the built-in process."""
    error: str
    warnings: list[str]
    words: list[str]

    @classmethod
    def of(cls, view: ProcessView) -> ProcessModel:
        found = view.rule_set
        return cls(
            id=found.id,
            name=found.name,
            scope=dict(found.scope),
            version=found.version,
            state=found.state,
            effective_from=found.effective_from,
            origin=found.origin,
            proposed_by=found.proposed_by,
            created_at=found.created_at,
            created_by=found.created_by,
            updated_at=found.updated_at,
            approved_at=found.approved_at,
            approved_by=found.approved_by,
            retired_at=found.retired_at,
            retire_reason=found.retire_reason,
            note=found.note,
            body=dict(found.body),
            ok=view.checked.ok,
            error=view.checked.error,
            warnings=list(view.checked.warnings),
            words=list(view.checked.words),
        )


class ProcessListResponse(BaseModel):
    processes: list[ProcessModel]


class ProcessCheckBody(BaseModel):
    body: dict[str, Any] = Field(default_factory=dict[str, Any])


class ProcessCheckResponse(BaseModel):
    ok: bool
    error: str
    """The first thing to fix, in plain words. Empty when the body reads."""
    warnings: list[str]
    words: list[str]
    body: dict[str, Any] | None
    """The body as it would be saved."""

    @classmethod
    def of(cls, checked: Checked) -> ProcessCheckResponse:
        return cls(
            ok=checked.ok,
            error=checked.error,
            warnings=list(checked.warnings),
            words=list(checked.words),
            body=dict(checked.body) if checked.body is not None else None,
        )


class ProcessDifferenceModel(BaseModel):
    case_id: UUID
    number: str
    stage: str
    stage_label: str
    state: str
    differs: bool
    steps_skipped: list[str]
    steps_added: list[str]
    stops_added: list[str]
    stops_removed: list[str]
    messages: list[str]
    custom_steps: list[str]
    unknown_facts: list[str]


class ProcessTryTotals(BaseModel):
    tried: int
    differ: int
    steps_skipped: int
    steps_added: int
    stops_added: int
    stops_removed: int
    messages: int
    custom_steps: int


class ProcessTryResponse(BaseModel):
    differences: list[ProcessDifferenceModel]
    totals: ProcessTryTotals
    notes: list[str]

    @classmethod
    def of(cls, result: TryResult) -> ProcessTryResponse:
        totals = result.totals
        return cls(
            differences=[
                ProcessDifferenceModel(
                    case_id=d.case_id,
                    number=d.number,
                    stage=d.stage,
                    stage_label=STAGE_LABEL[d.stage],
                    state=d.state,
                    differs=d.differs,
                    steps_skipped=list(d.steps_skipped),
                    steps_added=list(d.steps_added),
                    stops_added=list(d.stops_added),
                    stops_removed=list(d.stops_removed),
                    messages=list(d.messages),
                    custom_steps=list(d.custom_steps),
                    unknown_facts=list(d.unknown_facts),
                )
                for d in result.differences
            ],
            totals=ProcessTryTotals(
                tried=totals.tried,
                differ=totals.differ,
                steps_skipped=totals.steps_skipped,
                steps_added=totals.steps_added,
                stops_added=totals.stops_added,
                stops_removed=totals.stops_removed,
                messages=totals.messages,
                custom_steps=totals.custom_steps,
            ),
            notes=list(result.notes),
        )


@router.get("/vocabulary", **SEE_SETTINGS)
async def get_intake_process_vocabulary(client: Viewer) -> ProcessVocabularyResponse:
    agent = await client.desk.agent(client.tenant_id)
    statuses = agent.settings.statuses if agent is not None else ()
    ceiling = agent.settings.process_ceiling if agent is not None else "suggest"
    return ProcessVocabularyResponse(
        owner=PROCESS_OWNER,
        kind=PROCESS_KIND,
        scope_keys=list(PROCESS_SCOPE),
        fixed_start=[KeyLabel(key=s, label=STAGE_LABEL[s]) for s in FIXED_START],
        steps=[
            ProcessStepInfo(
                stage=stage,
                label=STAGE_LABEL[stage],
                owner=OWNER[stage],
                owner_name=_NAMES[OWNER[stage]],
                can_switch_off=stage != "review",
                after=[StepRuleModel(stage=s, why=why) for s, why in MUST_FOLLOW.get(stage, ())],
                team_level=agent.settings.level(OWNER[stage])
                if agent is not None
                else NEW_CLIENT_LEVEL,
            )
            for stage in STEP_STAGES
        ],
        facts=[
            FactModel(
                key=fact.key,
                type=fact.type,
                label=fact.label,
                values=list(fact.values),
                known_after=fact.known_after,
                known_after_label=STAGE_LABEL[fact.known_after] if fact.known_after else "",
                operators=list(OPERATORS_FOR[fact.type]),
            )
            for fact in FACTS
        ],
        operators=[
            OperatorModel(key=op, label=OPERATOR_LABEL[op], needs_value=op not in NO_VALUE)
            for op in OPERATORS
        ],
        actions=[
            ActionModel(kind=kind, label=ACTION_LABEL[kind], needs=list(ACTION_NEEDS[kind]))
            for kind in ACTION_KINDS
        ],
        moments=[KeyLabel(key=m, label=MOMENT_LABEL[m]) for m in MOMENTS],
        message_templates=[KeyLabel(key=t, label=MESSAGE_LABEL[t]) for t in PROCESS_TEMPLATES],
        roles=list(ROLES),
        priorities=list(PRIORITIES),
        autonomy_levels=[KeyLabel(key=a, label=AUTONOMY_LABEL[a]) for a in AUTONOMY_LEVELS],
        timings=[KeyLabel(key=k, label=TIMING_LABEL[k]) for k in TIMING_KEYS],
        statuses=[KeyLabel(key=s.key, label=s.label) for s in statuses],
        ceiling=ceiling,
        max_hours=MAX_HOURS,
        max_tries=MAX_TRIES,
    )


@router.get("/templates", **SEE_SETTINGS)
async def get_intake_process_templates(client: Viewer) -> ProcessTemplatesResponse:
    built_in = await _desk(client).built_in(client.tenant_id)
    return ProcessTemplatesResponse(
        templates=[
            ProcessTemplateModel(
                key=t.key,
                name=t.name,
                description=t.description,
                body=dict(t.body),
                words=list(check(t.body).words),
            )
            for t in TEMPLATES
        ],
        built_in=ProcessTemplateModel(
            key="built_in",
            name="Built-in process",
            description="What orders follow when none of your processes applies: the built-in "
            "order, with the steps your Intake settings switch off.",
            body=process_body(built_in),
            words=plain_words(built_in),
        ),
    )


@router.get("", **SEE_SETTINGS)
async def list_intake_processes(client: Viewer) -> ProcessListResponse:
    views = await _desk(client).listed(client.tenant_id)
    return ProcessListResponse(processes=[ProcessModel.of(view) for view in views])


@router.post("/validate", **SEE_SETTINGS)
async def validate_intake_process(body: ProcessCheckBody, client: Viewer) -> ProcessCheckResponse:
    """Check a body without saving it: what to fix, the warnings and the plain words."""
    _desk(client)
    return ProcessCheckResponse.of(check(body.body))


@router.get("/{rule_set_id}", **SEE_SETTINGS)
async def get_intake_process(rule_set_id: UUID, client: Viewer) -> ProcessModel:
    return ProcessModel.of(await _desk(client).one(client.tenant_id, rule_set_id))


@router.post("/{rule_set_id}/try", **CHANGE_SETTINGS)
async def try_intake_process(
    rule_set_id: UUID,
    client: Viewer,
    limit: Annotated[int, Query(ge=1, le=MAX_TRIES)] = DEFAULT_TRIES,
) -> ProcessTryResponse:
    """What this version would do differently on the last orders. Nothing is sent or
    changed, and no system outside Connect Answer is asked."""
    result = await _desk(client).try_draft(client.tenant_id, client.actor, rule_set_id, limit)
    return ProcessTryResponse.of(result)


class ProcessSampleBody(BaseModel):
    name: str = Field(max_length=300)
    content_type: str = Field(max_length=100)
    # The file, base64 encoded. 25 MB of file is about 34 million characters.
    data: str = Field(max_length=35_000_000)


class ProcessTestRunBody(BaseModel):
    fax_id: UUID | None = None
    """A past fax: its first order is used, as it was read."""
    sample: ProcessSampleBody | None = None
    """Or a sample, read now by the same readers and not kept."""
    body: dict[str, Any] | None = None
    """The editor's body, saved or not. None: the version as saved."""


class TraceCardModel(BaseModel):
    key: str
    kind: str
    label: str
    outcome: str
    level: str | None
    lines: list[str]


class ProcessTestRunResponse(BaseModel):
    cards: list[TraceCardModel]
    notes: list[str]
    unknown_facts: list[str]
    source: str
    case_id: UUID | None

    @classmethod
    def of(cls, run: DryRun) -> ProcessTestRunResponse:
        return cls(
            cards=[
                TraceCardModel(
                    key=card.key,
                    kind=card.kind,
                    label=card.label,
                    outcome=card.outcome,
                    level=card.level,
                    lines=list(card.lines),
                )
                for card in run.trace.cards
            ],
            notes=list(run.trace.notes),
            unknown_facts=list(run.trace.unknown_facts),
            source=run.source,
            case_id=run.case_id,
        )


@router.post("/{rule_set_id}/test-run", **CHANGE_SETTINGS)
async def test_run_intake_process(
    rule_set_id: UUID, body: ProcessTestRunBody, client: Viewer
) -> ProcessTestRunResponse:
    """What the process would do on one fax, card by card: a past fax or a sample. Nothing
    is sent, saved or run; a sample is read by the same readers and not kept."""
    sample: tuple[bytes, str] | None = None
    if body.sample is not None:
        try:
            data = base64.b64decode(body.sample.data, validate=True)
        except binascii.Error, ValueError:
            raise ValidationError("the file could not be read") from None
        sample = (data, body.sample.content_type)
    run = await _desk(client).test_run(
        client.tenant_id,
        client.actor,
        rule_set_id,
        body=body.body,
        fax_id=body.fax_id,
        sample=sample,
    )
    return ProcessTestRunResponse.of(run)


@router.post("/{rule_set_id}/restore", **CHANGE_SETTINGS)
async def restore_intake_process(rule_set_id: UUID, client: Viewer) -> ProcessModel:
    """A new draft with this version's name and body. It applies only once a person
    publishes it; the version itself never changes."""
    return ProcessModel.of(await _desk(client).restore(client.tenant_id, client.actor, rule_set_id))
