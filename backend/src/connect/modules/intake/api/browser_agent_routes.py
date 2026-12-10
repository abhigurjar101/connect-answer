"""A client's browser agents over HTTP: `/tenants/{id}/intake/browser-agents/...`.

The list, the studio (versions, the page map, the steps, a proposal from plain English, a
test run), run history with screenshots, and how long runs are kept. Looking needs
Intake's settings read permission; changing needs its write permission. Approving,
switching on or off, retiring an approved version, opening what a run read and changing
how long runs are kept also need an owner or an administrator. A test run acts, so it also
needs the organization to pay for the employee.
"""

from __future__ import annotations

import base64
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from connect.integrations.ports import LanguageModel
from connect.modules.intake.api.dependencies import NOT_PAID, ClientIntake, get_client_intake
from connect.modules.intake.api.permissions import CHANGE_SETTINGS, SEE_SETTINGS
from connect.modules.intake.application.browser_agents import (
    AgentRunner,
    AgentSummary,
    BrowserAgentDesk,
    PortalLogins,
    Proposal,
    RunFiles,
)
from connect.modules.intake.application.logins import SiteSwitches
from connect.modules.intake.domain.browser_agents import (
    AGENT_STEP_KINDS,
    OUTCOME_LABEL,
    PURPOSE_LABEL,
    PURPOSES,
    READ_WHATS,
    SECTION_LABEL,
    SECTIONS,
    SNS_INPUTS,
    STEP_KIND_LABEL,
    TARGET_LABEL,
    TARGET_SYSTEMS,
    TEMPLATES,
    TRIGGER_LABEL,
    AgentRun,
    AgentStep,
    AgentVersion,
    RunOutputs,
    Section,
    approval_problems,
    step_json,
)
from connect.modules.intake.domain.connections import (
    needs_written_permission,
    robots_forbidden,
)
from connect.modules.intake.domain.process import (
    AGENT_NOTE,
    MAPPABLE_FIELDS,
    VOICE_PURPOSE_LABEL,
    VOICE_PURPOSES,
)
from connect.modules.intake.infrastructure.browser_agent_repository import SqlBrowserAgents
from connect.modules.intake.infrastructure.connections_repository import SqlConnections
from connect.platform.auth.dependencies import get_request_settings
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases

router = APIRouter(prefix="/tenants/{tenant_id}/intake/browser-agents", tags=["intake-browser"])


@dataclass(frozen=True, slots=True)
class BrowserAgentsRuntime:
    """What the host gives the browser agent routes: the clients' portal logins (secret
    store), the browser worker, the file store for screenshots, and the model (None: no
    proposals)."""

    logins: PortalLogins | None
    runner: AgentRunner | None
    files: RunFiles | None
    model: LanguageModel | None = None


def _runtime(request: Request) -> BrowserAgentsRuntime:
    found = getattr(request.app.state, "intake_browser", None)
    if not isinstance(found, BrowserAgentsRuntime):
        raise ServiceUnavailableError("browser agents are not set up here")
    return found


@dataclass(frozen=True, slots=True)
class AgentDesk:
    client: ClientIntake
    desk: BrowserAgentDesk

    @property
    def tenant_id(self) -> UUID:
        return self.client.tenant_id


async def get_agent_desk(
    client: Annotated[ClientIntake, Depends(get_client_intake)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[BrowserAgentsRuntime, Depends(_runtime)],
) -> AsyncIterator[AgentDesk]:
    async with get_databases(settings).tenant(client.tenant_id) as session:
        try:
            yield AgentDesk(
                client,
                BrowserAgentDesk(
                    SqlBrowserAgents(session),
                    logins=runtime.logins,
                    runner=runtime.runner,
                    files=runtime.files,
                    model=runtime.model,
                    sites=SiteSwitches(
                        SqlConnections(session),
                        logins=runtime.logins,
                        agents=SqlBrowserAgents(session),
                    ),
                ),
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Desk = Annotated[AgentDesk, Depends(get_agent_desk)]


# ---- models -------------------------------------------------------------------------


class AgentKeyLabel(BaseModel):
    key: str
    label: str


class AgentStepModel(BaseModel):
    kind: str
    key: str
    target: str = ""
    value: str = ""
    into: str = ""
    read: str = "text"
    attribute: str = ""
    optional: bool = False
    writes: bool = False
    denies_login: bool = False
    when_code: bool = False
    timeout_s: float | None = None

    @classmethod
    def of(cls, step: AgentStep) -> AgentStepModel:
        return cls.model_validate(step_json(step))


class AgentBody(BaseModel):
    name: str
    system: str
    purpose: str = "custom"
    allowed_hosts: list[str]
    start_url: str
    page_map: dict[str, str] = Field(default_factory=dict[str, str])
    sign_in: list[AgentStepModel] = Field(default_factory=list[AgentStepModel])
    steps: list[AgentStepModel] = Field(default_factory=list[AgentStepModel])
    row_steps: list[AgentStepModel] = Field(default_factory=list[AgentStepModel])
    inputs: list[str] = Field(default_factory=list[str])
    description: str = ""
    placeholder: bool = False
    """Keep True while the selectors are a template's placeholders; False once recorded."""

    def body(self) -> dict[str, Any]:
        return self.model_dump()


class AgentVersionModel(BaseModel):
    id: UUID
    agent_id: UUID
    version: int
    name: str
    system: str
    system_label: str
    purpose: str
    purpose_label: str
    status: str
    enabled: bool
    writes_data: bool
    placeholder: bool
    allowed_hosts: list[str]
    start_url: str
    page_map: dict[str, str]
    sign_in: list[AgentStepModel]
    steps: list[AgentStepModel]
    row_steps: list[AgentStepModel]
    inputs: list[str]
    outputs: list[str]
    description: str
    template: str
    created_by: UUID | None
    created_at: datetime | None
    approved_by: UUID | None
    approved_at: datetime | None
    updated_at: datetime | None
    problems: list[str]
    """Why this version cannot be approved yet (drafts only)."""

    @classmethod
    def of(cls, v: AgentVersion) -> AgentVersionModel:
        return cls(
            id=v.id,
            agent_id=v.agent_id,
            version=v.version,
            name=v.name,
            system=v.system,
            system_label=TARGET_LABEL[v.system],
            purpose=v.purpose,
            purpose_label=PURPOSE_LABEL[v.purpose],
            status=v.status,
            enabled=v.enabled,
            writes_data=v.writes_data,
            placeholder=v.placeholder,
            allowed_hosts=list(v.allowed_hosts),
            start_url=v.start_url,
            page_map=dict(v.page_map),
            sign_in=[AgentStepModel.of(s) for s in v.sign_in],
            steps=[AgentStepModel.of(s) for s in v.steps],
            row_steps=[AgentStepModel.of(s) for s in v.row_steps],
            inputs=list(v.inputs),
            outputs=list(v.outputs),
            description=v.description,
            template=v.template,
            created_by=v.created_by,
            created_at=v.created_at,
            approved_by=v.approved_by,
            approved_at=v.approved_at,
            updated_at=v.updated_at,
            problems=approval_problems(v) if v.status == "draft" else [],
        )


class RunModel(BaseModel):
    id: UUID
    agent_id: UUID
    agent_name: str
    version: int
    trigger: str
    trigger_label: str
    started_at: datetime
    duration_ms: int
    outcome: str
    outcome_label: str
    failed_step: str
    failed_key: str
    problem: str
    case_id: UUID | None
    user_id: UUID | None
    screenshots: int
    steps_done: list[str]

    @classmethod
    def of(cls, run: AgentRun) -> RunModel:
        return cls(
            id=run.id,
            agent_id=run.agent_id,
            agent_name=run.agent_name,
            version=run.version,
            trigger=run.trigger,
            trigger_label=TRIGGER_LABEL[run.trigger],
            started_at=run.started_at,
            duration_ms=run.duration_ms,
            outcome=run.outcome,
            outcome_label=OUTCOME_LABEL[run.outcome],
            failed_step=run.failed_step,
            failed_key=run.failed_key,
            problem=run.problem,
            case_id=run.case_id,
            user_id=run.user_id,
            screenshots=len(run.screenshots),
            steps_done=list(run.steps_done),
        )


class AgentSummaryModel(BaseModel):
    agent_id: UUID
    name: str
    system: str
    system_label: str
    purpose: str
    purpose_label: str
    active_version: int | None
    newest_version: int
    newest_version_id: UUID
    newest_status: str
    enabled: bool
    writes_data: bool
    versions: int
    has_draft: bool
    has_login: bool
    site_on: bool = True
    """False: the client switched this website off on Connections → Logins."""
    placeholder: bool
    allowed_hosts: list[str]
    last_run: RunModel | None

    @classmethod
    def of(cls, s: AgentSummary) -> AgentSummaryModel:
        system = s.newest.system
        purpose = s.newest.purpose
        return cls(
            agent_id=s.agent_id,
            name=s.name,
            system=system,
            system_label=TARGET_LABEL[system],
            purpose=purpose,
            purpose_label=PURPOSE_LABEL[purpose],
            active_version=s.active_version,
            newest_version=s.newest.version,
            newest_version_id=s.newest.id,
            newest_status=s.newest.status,
            enabled=s.enabled,
            writes_data=s.writes_data,
            versions=s.versions,
            has_draft=s.has_draft,
            has_login=s.has_login,
            site_on=s.site_on,
            placeholder=s.newest.placeholder,
            allowed_hosts=list(s.newest.allowed_hosts),
            last_run=RunModel.of(s.last_run) if s.last_run is not None else None,
        )


class TemplateModel(BaseModel):
    key: str
    name: str
    description: str
    system: str
    purpose: str


class AgentVocabulary(BaseModel):
    systems: list[AgentKeyLabel]
    purposes: list[AgentKeyLabel]
    step_kinds: list[AgentKeyLabel]
    sections: list[AgentKeyLabel]
    read_whats: list[str]
    sns_inputs: list[str]
    templates: list[TemplateModel]


class AgentListResponse(BaseModel):
    agents: list[AgentSummaryModel]
    vocabulary: AgentVocabulary
    proposes: bool
    """Whether a model is connected for "Describe in plain English"."""
    retention_days: int
    live_view: bool = False
    """No live browser view: the studio shows a screenshot after each step instead."""


class CreateAgentBody(BaseModel):
    template: str = ""
    agent: AgentBody | None = None


class AgentDetailResponse(BaseModel):
    versions: list[AgentVersionModel]
    runs: list[RunModel]
    has_login: bool
    site_on: bool = True


class SwitchBody(BaseModel):
    on: bool


class ProposeBody(BaseModel):
    section: Literal["sign_in", "steps", "row_steps"] = "steps"
    description: str = Field(max_length=2000)


class StepChangeModel(BaseModel):
    change: str
    key: str
    before: AgentStepModel | None
    after: AgentStepModel | None


class ProposalModel(BaseModel):
    section: str
    steps: list[AgentStepModel]
    changes: list[StepChangeModel]
    problems: list[str]

    @classmethod
    def of(cls, p: Proposal) -> ProposalModel:
        return cls(
            section=p.section,
            steps=[AgentStepModel.of(s) for s in p.steps],
            changes=[
                StepChangeModel(
                    change=c.change,
                    key=c.key,
                    before=AgentStepModel.of(c.before) if c.before else None,
                    after=AgentStepModel.of(c.after) if c.after else None,
                )
                for c in p.changes
            ],
            problems=list(p.problems),
        )


class TestRunBody(BaseModel):
    url: str = Field(max_length=500)
    values: dict[str, str] = Field(default_factory=dict[str, str])
    """Test values for the agent's inputs. Use made-up data."""
    confirm_writes: bool = False


class RunOutputsModel(BaseModel):
    values: dict[str, str]
    rows: list[dict[str, str]]

    @classmethod
    def of(cls, o: RunOutputs) -> RunOutputsModel:
        return cls(values=dict(o.values), rows=[dict(r) for r in o.rows])


class TestRunResponse(BaseModel):
    run: RunModel
    outputs: RunOutputsModel


class ScreenshotResponse(BaseModel):
    content_type: str
    data: str
    """Base64."""


class RetentionBody(BaseModel):
    retention_days: int


class RetentionResponse(BaseModel):
    retention_days: int


class PruneResponse(BaseModel):
    deleted: int


class AgentChoiceModel(BaseModel):
    agent_id: UUID
    name: str
    version: int
    enabled: bool
    writes_data: bool
    inputs: list[str]
    outputs: list[str]
    system: str = ""
    system_label: str = ""
    """The website the agent works in."""
    login_kept: bool = False
    """Whether the client's login for the website is kept (Settings, Connections)."""
    site_on: bool = True
    """Whether the client switched the website on. Off: the agent never runs from an order."""
    robots_forbidden: str = ""
    """Why the website's terms forbid a robot running by itself, in a few words. Not empty:
    a block with this agent never runs by itself, so its step cannot be set to Automatic.
    Empty once the client confirmed the website's written permission."""
    permission_confirmed: bool = False
    """The website's terms forbid robots without written permission, and the client
    confirmed that permission (Connections, Logins): the usual levels apply."""


class AgentChoicesResponse(BaseModel):
    """What the process editor's blocks may name."""

    agents: list[AgentChoiceModel]
    voice_purposes: list[AgentKeyLabel]
    case_values: list[str]
    note: str


# ---- routes -------------------------------------------------------------------------


def _admin(desk: AgentDesk) -> bool:
    return desk.client.actor.administrator


@router.get("", **SEE_SETTINGS)
async def list_intake_browser_agents(desk: Desk) -> AgentListResponse:
    agents = await desk.desk.list(desk.tenant_id)
    settings = await desk.desk.settings(desk.tenant_id)
    return AgentListResponse(
        agents=[AgentSummaryModel.of(a) for a in agents],
        vocabulary=AgentVocabulary(
            systems=[AgentKeyLabel(key=k, label=TARGET_LABEL[k]) for k in TARGET_SYSTEMS],
            purposes=[AgentKeyLabel(key=k, label=PURPOSE_LABEL[k]) for k in PURPOSES],
            step_kinds=[AgentKeyLabel(key=k, label=STEP_KIND_LABEL[k]) for k in AGENT_STEP_KINDS],
            sections=[AgentKeyLabel(key=k, label=SECTION_LABEL[k]) for k in SECTIONS],
            read_whats=list(READ_WHATS),
            sns_inputs=list(SNS_INPUTS),
            templates=[
                TemplateModel(
                    key=t.key,
                    name=t.name,
                    description=t.description,
                    system=t.draft.system,
                    purpose=t.draft.purpose,
                )
                for t in TEMPLATES
            ],
        ),
        proposes=desk.desk.proposes,
        retention_days=settings.retention_days,
    )


@router.post("", **CHANGE_SETTINGS)
async def create_intake_browser_agent(body: CreateAgentBody, desk: Desk) -> AgentVersionModel:
    """A new agent, as a draft: from a built-in template (placeholder selectors) or from
    scratch."""
    made = await desk.desk.create(
        desk.tenant_id,
        by=desk.client.actor.user_id,
        body=body.agent.body() if body.agent is not None else None,
        template=body.template,
    )
    return AgentVersionModel.of(made)


@router.get("/choices", **SEE_SETTINGS)
async def intake_browser_agent_choices(desk: Desk) -> AgentChoicesResponse:
    approved = await desk.desk.approved(desk.tenant_id)
    permitted = {
        v.system: await desk.desk.permission_confirmed(desk.tenant_id, v.system)
        for v in approved
        if needs_written_permission(v.system)
    }
    return AgentChoicesResponse(
        agents=[
            AgentChoiceModel(
                agent_id=v.agent_id,
                name=v.name,
                version=v.version,
                enabled=v.enabled,
                writes_data=v.writes_data,
                inputs=list(v.inputs),
                outputs=list(v.outputs),
                system=v.system,
                system_label=TARGET_LABEL[v.system],
                login_kept=desk.desk.has_login(desk.tenant_id, v.login_portal),
                site_on=await desk.desk.site_on(desk.tenant_id, v.system),
                robots_forbidden=robots_forbidden(
                    v.system, permitted=permitted.get(v.system, False)
                ),
                permission_confirmed=permitted.get(v.system, False),
            )
            for v in approved
        ],
        voice_purposes=[AgentKeyLabel(key=k, label=VOICE_PURPOSE_LABEL[k]) for k in VOICE_PURPOSES],
        case_values=list(MAPPABLE_FIELDS),
        note=AGENT_NOTE,
    )


@router.get("/settings", **SEE_SETTINGS)
async def get_intake_browser_settings(desk: Desk) -> RetentionResponse:
    return RetentionResponse(
        retention_days=(await desk.desk.settings(desk.tenant_id)).retention_days
    )


@router.put("/settings", **CHANGE_SETTINGS)
async def put_intake_browser_settings(body: RetentionBody, desk: Desk) -> RetentionResponse:
    saved = await desk.desk.save_settings(
        desk.tenant_id,
        body.retention_days,
        by=desk.client.actor.user_id,
        administrator=_admin(desk),
    )
    return RetentionResponse(retention_days=saved.retention_days)


@router.post("/prune", **CHANGE_SETTINGS)
async def prune_intake_browser_runs(desk: Desk) -> PruneResponse:
    """Delete the runs older than the client keeps them (the scheduler does this too)."""
    return PruneResponse(deleted=await desk.desk.prune(desk.tenant_id))


@router.get("/runs/{run_id}/outputs", **CHANGE_SETTINGS)
async def get_intake_browser_run_outputs(run_id: UUID, desk: Desk) -> RunOutputsModel:
    found = await desk.desk.run_outputs(desk.tenant_id, run_id, administrator=_admin(desk))
    return RunOutputsModel.of(found)


@router.get("/runs/{run_id}/screenshots/{number}", **SEE_SETTINGS)
async def get_intake_browser_run_screenshot(
    run_id: UUID, number: int, desk: Desk
) -> ScreenshotResponse:
    data = await desk.desk.screenshot(desk.tenant_id, run_id, number)
    return ScreenshotResponse(content_type="image/png", data=base64.b64encode(data).decode("ascii"))


@router.post("/versions/{version_id}/approve", **CHANGE_SETTINGS)
async def approve_intake_browser_agent(version_id: UUID, desk: Desk) -> AgentVersionModel:
    done = await desk.desk.approve(
        desk.tenant_id, version_id, by=desk.client.actor.user_id, administrator=_admin(desk)
    )
    return AgentVersionModel.of(done)


@router.post("/versions/{version_id}/retire", **CHANGE_SETTINGS)
async def retire_intake_browser_agent(version_id: UUID, desk: Desk) -> AgentVersionModel:
    done = await desk.desk.retire(desk.tenant_id, version_id, administrator=_admin(desk))
    return AgentVersionModel.of(done)


@router.post("/versions/{version_id}/propose", **CHANGE_SETTINGS)
async def propose_intake_browser_steps(
    version_id: UUID, body: ProposeBody, desk: Desk
) -> ProposalModel:
    """Steps the model proposes from plain English, as a difference. Nothing is saved."""
    section: Section = body.section
    found = await desk.desk.propose(desk.tenant_id, version_id, section, body.description)
    return ProposalModel.of(found)


@router.post("/versions/{version_id}/test-run", **CHANGE_SETTINGS)
async def test_run_intake_browser_agent(
    version_id: UUID, body: TestRunBody, desk: Desk
) -> TestRunResponse:
    """Run this version once from the given address, with the client's stored login. A
    screenshot is kept after each step; there is no live view."""
    if not desk.client.paid:
        raise PermissionDeniedError(NOT_PAID)
    done = await desk.desk.test_run(
        desk.tenant_id,
        version_id,
        url=body.url,
        values=body.values,
        by=desk.client.actor.user_id,
        confirm_writes=body.confirm_writes,
    )
    return TestRunResponse(run=RunModel.of(done.run), outputs=RunOutputsModel.of(done.outputs))


@router.get("/{agent_id}", **SEE_SETTINGS)
async def get_intake_browser_agent(
    agent_id: UUID,
    desk: Desk,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> AgentDetailResponse:
    versions = await desk.desk.versions(desk.tenant_id, agent_id)
    runs = await desk.desk.runs(desk.tenant_id, agent_id, limit=limit)
    return AgentDetailResponse(
        versions=[AgentVersionModel.of(v) for v in versions],
        runs=[RunModel.of(r) for r in runs],
        has_login=desk.desk.has_login(desk.tenant_id, versions[0].login_portal),
        site_on=await desk.desk.site_on(desk.tenant_id, versions[0].system),
    )


@router.put("/{agent_id}", **CHANGE_SETTINGS)
async def save_intake_browser_agent(
    agent_id: UUID, body: AgentBody, desk: Desk
) -> AgentVersionModel:
    """Save a change: into the open draft, or a new draft version. An approved version is
    never changed."""
    saved = await desk.desk.save(
        desk.tenant_id, agent_id, body.body(), by=desk.client.actor.user_id
    )
    return AgentVersionModel.of(saved)


@router.post("/{agent_id}/switch", **CHANGE_SETTINGS)
async def switch_intake_browser_agent(
    agent_id: UUID, body: SwitchBody, desk: Desk
) -> AgentVersionModel:
    done = await desk.desk.switch(desk.tenant_id, agent_id, body.on, administrator=_admin(desk))
    return AgentVersionModel.of(done)
