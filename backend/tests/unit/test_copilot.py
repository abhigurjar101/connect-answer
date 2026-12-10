"""The copilot with no database and no vendor: the local echo model, made-up records and
an in-memory conversation store. Tools are offered by permission, answers cite only
records a tool returned, and a conversation is its owner's alone."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from connect.ai.copilot.application import Copilot
from connect.ai.copilot.domain import NOT_FOUND, Conversation, Found, Message, cite
from connect.integrations.llm.local import RecordsEchoModel
from connect.integrations.vectors.memory import HashingEmbedding, MemoryVectorIndex
from connect.platform.common.errors import (
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
ME = UUID("33333333-3333-4333-8333-333333333333")
OTHER = UUID("44444444-4444-4444-8444-444444444444")
NOW = datetime(2026, 12, 3, 15, tzinfo=UTC)


class MemoryConversations:
    def __init__(self) -> None:
        self.rows: dict[UUID, Conversation] = {}
        self.said: list[Message] = []

    async def conversations(
        self, tenant_id: UUID, user_id: UUID, *, archived: bool
    ) -> list[Conversation]:
        return [c for c in self.rows.values() if c.user_id == user_id and c.archived == archived]

    async def get(self, tenant_id: UUID, conversation_id: UUID) -> Conversation | None:
        return self.rows.get(conversation_id)

    async def add(self, conversation: Conversation) -> None:
        self.rows[conversation.id] = conversation

    save = add

    async def add_message(self, message: Message) -> None:
        self.said.append(message)

    async def messages(self, tenant_id: UUID, conversation_id: UUID) -> list[Message]:
        return [m for m in self.said if m.conversation_id == conversation_id]


class OrdersTool:
    name = "find_orders"
    description = "Find orders."
    permission = "orders.see"

    async def run(
        self, tenant_id: UUID, user_id: UUID, arguments: Mapping[str, object]
    ) -> list[Found]:
        if "A100" not in str(arguments.get("query", "")):
            return []
        return [Found("order", "o-1", "Order A100", "status delivered")]


class Grants:
    def __init__(self, codes: set[str]) -> None:
        self.codes = codes

    async def allowed(self, tenant_id: UUID, user_id: UUID, permission: str) -> bool:
        return permission in self.codes


def _copilot(
    codes: set[str], model: RecordsEchoModel | None = None
) -> tuple[Copilot, MemoryConversations]:
    store = MemoryConversations()
    copilot = Copilot(
        store,
        tools=[OrdersTool()],
        access=Grants(codes),
        model=model if model is not None else RecordsEchoModel(),
        now=lambda: NOW,
    )
    return copilot, store


def test_cite_keeps_only_marks_for_returned_records() -> None:
    refs = {"R1": Found("order", "o-1", "Order A100", "")}
    text, citations = cite("Order A100 was delivered [R1] and also [R7].", refs)
    assert text == "Order A100 was delivered [R1] and also ." and len(citations) == 1
    assert cite("It was delivered yesterday.", refs) == (NOT_FOUND, ())


async def test_an_answer_cites_the_record_it_came_from() -> None:
    copilot, store = _copilot({"orders.see"})
    conversation, question, answer = await copilot.ask(TENANT, ME, "What happened to A100")
    assert question.text == "What happened to A100"
    assert "[R1]" in answer.text
    assert [(c.record_type, c.record_id) for c in answer.citations] == [("order", "o-1")]
    assert conversation.title == "What happened to A100"
    again = await copilot.ask(TENANT, ME, "Anything for B200", conversation_id=conversation.id)
    assert again[2].text == NOT_FOUND and again[2].citations == ()
    _found, messages = await copilot.conversation(TENANT, ME, conversation.id)
    assert [m.role for m in messages] == ["person", "copilot", "person", "copilot"]
    assert len(store.rows) == 1


async def test_tools_follow_permissions_and_conversations_their_owner() -> None:
    copilot, _ = _copilot(set())
    with pytest.raises(PermissionDeniedError):
        await copilot.ask(TENANT, ME, "What happened to A100")
    allowed, _ = _copilot({"orders.see"})
    conversation, _q, _a = await allowed.ask(TENANT, ME, "A100")
    with pytest.raises(NotFoundError):
        await allowed.conversation(TENANT, OTHER, conversation.id)
    archived = await allowed.archive(TENANT, ME, conversation.id)
    assert archived.archived
    assert await allowed.conversations(TENANT, ME) == []


async def test_switched_off_without_a_model() -> None:
    store = MemoryConversations()
    off = Copilot(store, tools=[OrdersTool()], access=Grants({"orders.see"}), model=None)
    assert not off.switched_on
    with pytest.raises(ServiceUnavailableError):
        await off.ask(TENANT, ME, "A100")


def test_vector_search_finds_the_nearest_fact_and_never_crosses_organizations() -> None:
    embedding = HashingEmbedding()
    index = MemoryVectorIndex()
    facts = {
        "f1": "We deliver CPAP machines within two days",
        "f2": "Our office is closed on public holidays",
    }
    vectors = embedding.embed(list(facts.values()))
    index.upsert(TENANT, "brain_facts", list(zip(facts, vectors, strict=True)))
    (asked,) = embedding.embed(["how fast do you deliver a CPAP machine"])
    assert index.search(TENANT, "brain_facts", asked, 1)[0].key == "f1"
    assert index.search(uuid4(), "brain_facts", asked, 5) == []
    index.remove(TENANT, "brain_facts", ["f1"])
    assert [hit.key for hit in index.search(TENANT, "brain_facts", asked, 5)] == ["f2"]
