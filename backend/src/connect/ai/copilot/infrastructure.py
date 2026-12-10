"""Copilot conversations in the organization's own database (t_0082). A message's text and
its citations are sealed together: a question or an answer may name a patient."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.ai.copilot.domain import Citation, Conversation, Message, Role
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place as sealed_at

_MESSAGES = "ai_copilot_messages"


def _conversation(row: Mapping[Any, Any]) -> Conversation:
    return Conversation(
        id=row["id"],
        tenant_id=row["tenant_id"],
        user_id=row["user_id"],
        title=row["title"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        archived=row["archived"],
    )


class SqlConversationStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def conversations(
        self, tenant_id: UUID, user_id: UUID, *, archived: bool
    ) -> list[Conversation]:
        rows = (
            await self._session.execute(
                text(
                    "SELECT id, tenant_id, user_id, title, created_at, updated_at, archived"
                    " FROM ai_copilot_conversations WHERE tenant_id = :tenant AND"
                    " user_id = :user AND archived = :archived ORDER BY updated_at DESC LIMIT 200"
                ),
                {"tenant": tenant_id, "user": user_id, "archived": archived},
            )
        ).mappings()
        return [_conversation(row) for row in rows]

    async def get(self, tenant_id: UUID, conversation_id: UUID) -> Conversation | None:
        row = (
            (
                await self._session.execute(
                    text(
                        "SELECT id, tenant_id, user_id, title, created_at, updated_at, archived"
                        " FROM ai_copilot_conversations WHERE tenant_id = :tenant AND id = :id"
                    ),
                    {"tenant": tenant_id, "id": conversation_id},
                )
            )
            .mappings()
            .first()
        )
        return _conversation(row) if row else None

    async def add(self, conversation: Conversation) -> None:
        await self._session.execute(
            text(
                "INSERT INTO ai_copilot_conversations (id, tenant_id, user_id, title,"
                " created_at, updated_at, archived) VALUES (:id, :tenant, :user, :title,"
                " :created, :updated, :archived)"
            ),
            {
                "id": conversation.id,
                "tenant": conversation.tenant_id,
                "user": conversation.user_id,
                "title": conversation.title,
                "created": conversation.created_at,
                "updated": conversation.updated_at,
                "archived": conversation.archived,
            },
        )

    async def save(self, conversation: Conversation) -> None:
        await self._session.execute(
            text(
                "UPDATE ai_copilot_conversations SET title = :title, updated_at = :updated,"
                " archived = :archived WHERE tenant_id = :tenant AND id = :id"
            ),
            {
                "id": conversation.id,
                "tenant": conversation.tenant_id,
                "title": conversation.title,
                "updated": conversation.updated_at,
                "archived": conversation.archived,
            },
        )

    async def add_message(self, message: Message) -> None:
        cipher = await field_cipher(self._session)
        body = json.dumps(
            {
                "text": message.text,
                "citations": [[c.record_type, c.record_id, c.label] for c in message.citations],
            }
        )
        await self._session.execute(
            text(
                "INSERT INTO ai_copilot_messages (id, tenant_id, conversation_id, role,"
                " body_sealed, at) VALUES (:id, :tenant, :conversation, :role, :sealed, :at)"
            ),
            {
                "id": message.id,
                "tenant": message.tenant_id,
                "conversation": message.conversation_id,
                "role": message.role,
                "sealed": cipher.seal(body, sealed_at(_MESSAGES, "body", message.id)),
                "at": message.at,
            },
        )

    async def messages(self, tenant_id: UUID, conversation_id: UUID) -> list[Message]:
        cipher = await field_cipher(self._session)
        rows = (
            await self._session.execute(
                text(
                    "SELECT id, tenant_id, conversation_id, role, body_sealed, at FROM"
                    " ai_copilot_messages WHERE tenant_id = :tenant AND"
                    " conversation_id = :conversation ORDER BY at, id"
                ),
                {"tenant": tenant_id, "conversation": conversation_id},
            )
        ).mappings()
        found: list[Message] = []
        for row in rows:
            body = json.loads(
                cipher.open(bytes(row["body_sealed"]), sealed_at(_MESSAGES, "body", row["id"]))
            )
            found.append(
                Message(
                    id=row["id"],
                    tenant_id=row["tenant_id"],
                    conversation_id=row["conversation_id"],
                    role=cast(Role, row["role"]),
                    text=str(body["text"]),
                    at=row["at"],
                    citations=tuple(Citation(*item) for item in body.get("citations", [])),
                )
            )
        return found
