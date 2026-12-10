"""The copilot over HTTP: a person's own conversations, and asking.

Needs `copilot.use`; each tool also needs its own permission, checked per question. Only
the conversation's owner sees it. Nothing here changes a record.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from connect.ai.copilot.application import Copilot
from connect.ai.copilot.domain import Conversation, Message
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.permissions import needs
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import COPILOT_USE, Level
from connect.platform.security.policies import require_tenant_access

router = APIRouter(prefix="/tenants/{tenant_id}/copilot", tags=["copilot"])
USE = needs(COPILOT_USE, Level.READ)


@dataclass(frozen=True, slots=True)
class CopilotRuntime:
    build: Callable[[AsyncSession], Copilot]


@dataclass(frozen=True, slots=True)
class CopilotClient:
    tenant_id: UUID
    user_id: UUID
    copilot: Copilot


def _runtime(request: Request) -> CopilotRuntime:
    found = getattr(request.app.state, "copilot", None)
    if not isinstance(found, CopilotRuntime):
        raise ServiceUnavailableError("the copilot is not configured")
    return found


async def get_copilot(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[CopilotRuntime, Depends(_runtime)],
) -> AsyncIterator[CopilotClient]:
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use the copilot")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield CopilotClient(tenant_id, principal.user_id, runtime.build(session))
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Client = Annotated[CopilotClient, Depends(get_copilot)]


class CopilotCitationModel(BaseModel):
    record_type: str
    record_id: str
    label: str


class CopilotMessageModel(BaseModel):
    id: UUID
    role: str
    text: str
    at: datetime
    citations: list[CopilotCitationModel]


class CopilotConversationModel(BaseModel):
    id: UUID
    title: str
    created_at: datetime
    updated_at: datetime
    archived: bool


class CopilotConversationList(BaseModel):
    conversations: list[CopilotConversationModel]
    switched_on: bool
    tools: list[str]
    """The tools this person may use, by name."""


class CopilotConversationDetail(BaseModel):
    conversation: CopilotConversationModel
    messages: list[CopilotMessageModel]


class CopilotAskBody(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    conversation_id: UUID | None = None


class CopilotAnswerModel(BaseModel):
    conversation: CopilotConversationModel
    question: CopilotMessageModel
    answer: CopilotMessageModel


class CopilotRenameBody(BaseModel):
    title: str = Field(min_length=1, max_length=80)


class CopilotArchiveBody(BaseModel):
    archived: bool = True


def _conversation(found: Conversation) -> CopilotConversationModel:
    return CopilotConversationModel(
        id=found.id,
        title=found.title,
        created_at=found.created_at,
        updated_at=found.updated_at,
        archived=found.archived,
    )


def _message(found: Message) -> CopilotMessageModel:
    return CopilotMessageModel(
        id=found.id,
        role=found.role,
        text=found.text,
        at=found.at,
        citations=[
            CopilotCitationModel(record_type=c.record_type, record_id=c.record_id, label=c.label)
            for c in found.citations
        ],
    )


@router.get("/conversations", **USE)
async def list_copilot_conversations(
    client: Client, archived: bool = False
) -> CopilotConversationList:
    found = await client.copilot.conversations(client.tenant_id, client.user_id, archived=archived)
    tools = await client.copilot.tools_for(client.tenant_id, client.user_id)
    return CopilotConversationList(
        conversations=[_conversation(c) for c in found],
        switched_on=client.copilot.switched_on,
        tools=[tool.name for tool in tools],
    )


@router.get("/conversations/{conversation_id}", **USE)
async def get_copilot_conversation(
    conversation_id: UUID, client: Client
) -> CopilotConversationDetail:
    found, messages = await client.copilot.conversation(
        client.tenant_id, client.user_id, conversation_id
    )
    return CopilotConversationDetail(
        conversation=_conversation(found), messages=[_message(m) for m in messages]
    )


@router.post("/ask", **USE)
async def ask_copilot(body: CopilotAskBody, client: Client) -> CopilotAnswerModel:
    """Ask in a new conversation, or in one of yours. The answer cites its records."""
    conversation, question, answer = await client.copilot.ask(
        client.tenant_id, client.user_id, body.question, conversation_id=body.conversation_id
    )
    return CopilotAnswerModel(
        conversation=_conversation(conversation),
        question=_message(question),
        answer=_message(answer),
    )


@router.put("/conversations/{conversation_id}", **USE)
async def rename_copilot_conversation(
    conversation_id: UUID, body: CopilotRenameBody, client: Client
) -> CopilotConversationModel:
    return _conversation(
        await client.copilot.rename(client.tenant_id, client.user_id, conversation_id, body.title)
    )


@router.post("/conversations/{conversation_id}/archive", **USE)
async def archive_copilot_conversation(
    conversation_id: UUID, body: CopilotArchiveBody, client: Client
) -> CopilotConversationModel:
    return _conversation(
        await client.copilot.archive(
            client.tenant_id, client.user_id, conversation_id, body.archived
        )
    )
