"""The AI agents over HTTP: which agents there are (switched on or not, and what the person
may do with each), asking one for a proposal, the proposals, and approving or turning one
down.

Looking needs `ai_agents.use` at read; asking and deciding need it at write. Each agent's
own permission, and the owner's permission it reads or carries out with, are checked by
the desk for every call. Only an organization's own people come here, and only for an
organization they belong to.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from connect.ai.agents.application import AgentDesk, AgentView
from connect.ai.agents.domain import Proposal, agent_of, status_of
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.permissions import needs
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import AI_AGENTS_USE, Level
from connect.platform.security.policies import require_tenant_access

router = APIRouter(prefix="/tenants/{tenant_id}/ai-agents", tags=["ai-agents"])
SEE = needs(AI_AGENTS_USE, Level.READ)
USE = needs(AI_AGENTS_USE, Level.WRITE)

AgentText = Literal["insurance", "appointment", "communication", "summary"]
RecordText = Literal["contact", "order"]
StatusText = Literal["waiting", "done", "failed", "turned_down"]


@dataclass(frozen=True, slots=True)
class AgentsRuntime:
    # The employee keys switched on for an organization, read from the control plane.
    switched_on: Callable[[UUID], Awaitable[frozenset[str]]]
    # The desk on a tenant's session, with the keys switched on.
    build: Callable[[AsyncSession, frozenset[str]], AgentDesk]


@dataclass(frozen=True, slots=True)
class AgentsClient:
    tenant_id: UUID
    user_id: UUID
    desk: AgentDesk


def _runtime(request: Request) -> AgentsRuntime:
    found = getattr(request.app.state, "ai_agents", None)
    if not isinstance(found, AgentsRuntime):
        raise ServiceUnavailableError("the AI agents are not configured")
    return found


async def get_agents(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[AgentsRuntime, Depends(_runtime)],
) -> AsyncIterator[AgentsClient]:
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use the AI agents")
    require_tenant_access(principal, tenant_id)
    on = await runtime.switched_on(tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield AgentsClient(tenant_id, principal.user_id, runtime.build(session, on))
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Client = Annotated[AgentsClient, Depends(get_agents)]


class AiAgentModel(BaseModel):
    key: str
    name: str
    role: str
    proposes: str
    action: str
    """What approving does, as its button says it."""
    needs_choice: bool
    edits_words: bool
    on: bool
    """Connect Answer switched it on for the organization."""
    can_see: bool
    can_ask: bool
    can_carry_out: bool

    @classmethod
    def of(cls, view: AgentView) -> AiAgentModel:
        spec = view.spec
        return cls(
            key=spec.key,
            name=spec.name,
            role=spec.role,
            proposes=spec.proposes,
            action=spec.action,
            needs_choice=spec.needs_choice,
            edits_words=spec.edits_words,
            on=view.on,
            can_see=view.can_see,
            can_ask=view.can_ask,
            can_carry_out=view.can_carry_out,
        )


class AiAgentsResponse(BaseModel):
    agents: list[AiAgentModel]
    model_on: bool
    """A language model is set up here. Without one, no agent drafts."""


class AiAgentCitationModel(BaseModel):
    record_type: str
    record_id: str
    label: str


class AiAgentOptionModel(BaseModel):
    key: str
    label: str
    detail: str


class AiAgentProposalModel(BaseModel):
    id: UUID
    agent: str
    record_type: str
    record_id: UUID
    status: str
    """waiting, done, failed or turned_down."""
    title: str
    body: str
    citations: list[AiAgentCitationModel]
    options: list[AiAgentOptionModel]
    instructions: str
    asked_by: UUID
    asked_at: datetime
    decided_by: UUID | None
    decided_at: datetime | None
    choice: str
    outcome_type: str
    outcome_id: str
    problem: str

    @classmethod
    def of(cls, proposal: Proposal) -> AiAgentProposalModel:
        return cls(
            id=proposal.id,
            agent=proposal.agent,
            record_type=proposal.record_type,
            record_id=proposal.record_id,
            status=proposal.status,
            title=proposal.title,
            body=proposal.body,
            citations=[
                AiAgentCitationModel(
                    record_type=c.record_type, record_id=c.record_id, label=c.label
                )
                for c in proposal.citations
            ],
            options=[
                AiAgentOptionModel(key=o.key, label=o.label, detail=o.detail)
                for o in proposal.options
            ],
            instructions=proposal.instructions,
            asked_by=proposal.asked_by,
            asked_at=proposal.asked_at,
            decided_by=proposal.decided_by,
            decided_at=proposal.decided_at,
            choice=proposal.choice,
            outcome_type=proposal.outcome_type,
            outcome_id=proposal.outcome_id,
            problem=proposal.problem,
        )


class AiAgentProposalsResponse(BaseModel):
    proposals: list[AiAgentProposalModel]
    total: int


class AiAgentAskBody(BaseModel):
    record_type: RecordText
    record_id: UUID
    instructions: str = Field(default="", max_length=500)


class AiAgentApproveBody(BaseModel):
    choice: str = Field(default="", max_length=200)
    body: str | None = Field(default=None, max_length=4000)
    """Changed words, for an agent whose words are sent or saved."""


class AiAgentTurnDownBody(BaseModel):
    reason: str = Field(max_length=300)


@router.get("", **SEE)
async def list_ai_agents(client: Client) -> AiAgentsResponse:
    views = await client.desk.agents(client.tenant_id, client.user_id)
    return AiAgentsResponse(
        agents=[AiAgentModel.of(v) for v in views], model_on=client.desk.model_on
    )


@router.get("/proposals", **SEE)
async def list_ai_agent_proposals(
    client: Client,
    agent: Annotated[AgentText | None, Query()] = None,
    status: Annotated[StatusText | None, Query()] = None,
    record_type: Annotated[str, Query(max_length=40)] = "",
    record_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=100000)] = 0,
) -> AiAgentProposalsResponse:
    """The proposals of the agents the person may see, newest first."""
    found, total = await client.desk.proposals(
        client.tenant_id,
        client.user_id,
        agent=agent_of(agent) if agent else None,
        status=status_of(status) if status else None,
        record_type=record_type,
        record_id=record_id,
        limit=limit,
        offset=offset,
    )
    return AiAgentProposalsResponse(
        proposals=[AiAgentProposalModel.of(p) for p in found], total=total
    )


@router.get("/proposals/{proposal_id}", **SEE)
async def get_ai_agent_proposal(proposal_id: UUID, client: Client) -> AiAgentProposalModel:
    found = await client.desk.proposal(client.tenant_id, client.user_id, proposal_id)
    return AiAgentProposalModel.of(found)


@router.post("/{agent}/ask", **USE)
async def ask_ai_agent(
    agent: AgentText, body: AiAgentAskBody, client: Client
) -> AiAgentProposalModel:
    """Ask an agent for a proposal about one contact or order. Nothing is sent, booked,
    asked of a payer or saved until a person approves it."""
    made = await client.desk.ask(
        client.tenant_id,
        client.user_id,
        agent_of(agent),
        record_type=body.record_type,
        record_id=body.record_id,
        instructions=body.instructions,
    )
    return AiAgentProposalModel.of(made)


@router.post("/proposals/{proposal_id}/approve", **USE)
async def approve_ai_agent_proposal(
    proposal_id: UUID, body: AiAgentApproveBody, client: Client
) -> AiAgentProposalModel:
    """Approve: the payer is asked, the time booked, the message sent or the note saved,
    once. A refusal is kept on the proposal as failed, with the reason."""
    done = await client.desk.approve(
        client.tenant_id, client.user_id, proposal_id, choice=body.choice, body=body.body
    )
    return AiAgentProposalModel.of(done)


@router.post("/proposals/{proposal_id}/turn-down", **USE)
async def turn_down_ai_agent_proposal(
    proposal_id: UUID, body: AiAgentTurnDownBody, client: Client
) -> AiAgentProposalModel:
    done = await client.desk.turn_down(
        client.tenant_id, client.user_id, proposal_id, reason=body.reason
    )
    return AiAgentProposalModel.of(done)
