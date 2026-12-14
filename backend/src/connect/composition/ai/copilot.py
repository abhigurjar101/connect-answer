"""The copilot wired to the organization's records: read-only tools over contacts, orders,
the directory, CRM accounts, the person's own tasks and what Sam knows, each behind its own
permission; the model in our own Azure subscription (or the local echo model on a
developer's machine); and vector search over Sam's Brain.

The vector index is the in-memory one (pgvector is not installed on our servers yet): a
collection is rebuilt from the records the first time a process searches it, and kept in
step when the count changes.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.ai.copilot.api import CopilotRuntime
from connect.ai.copilot.application import Copilot, CopilotTool
from connect.ai.copilot.domain import Found
from connect.ai.copilot.infrastructure import SqlConversationStore
from connect.composition.ai.wiring import azure_model
from connect.composition.contacts.wiring import contact_service
from connect.composition.crm.wiring import crm_service
from connect.composition.directory.wiring import directory_service
from connect.composition.identity.teams import team_directory
from connect.composition.orders.wiring import order_service
from connect.composition.workqueue.wiring import workqueue_service
from connect.integrations.llm.local import RecordsEchoModel
from connect.integrations.ports import EmbeddingModel, LanguageModel, VectorIndex
from connect.integrations.vectors.azure import AzureOpenAiEmbedding
from connect.integrations.vectors.memory import HashingEmbedding, MemoryVectorIndex
from connect.modules.orders.application.ports import OrderFilter
from connect.modules.outreach.domain.brain import Fact
from connect.modules.outreach.infrastructure.repository import SqlBrainStore
from connect.platform.auth.permissions import granted_level
from connect.platform.config.settings import Settings
from connect.platform.security.catalog import (
    CONTACTS_SEE,
    CRM_ALL_ACCOUNTS,
    CRM_SEE,
    DIRECTORY_SEE,
    ORDERS_SEE,
    SALES_AGENT_BRAIN,
    WORKQUEUE_SEE,
    Level,
)

LIMIT = 5
BRAIN = "brain_facts"


def _query(arguments: Mapping[str, object]) -> str:
    return " ".join(str(arguments.get("query", "")).split())[:80]


class GrantedAccess:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def allowed(self, tenant_id: UUID, user_id: UUID, permission: str) -> bool:
        return await granted_level(self._session, user_id, permission) >= Level.READ


# ---- vector search --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Vectors:
    embedding: EmbeddingModel
    index: VectorIndex


@cache
def _memory_index() -> MemoryVectorIndex:
    return MemoryVectorIndex()


def build_vectors(settings: Settings) -> Vectors | None:
    """Azure OpenAI embeddings when set up; the local hashing embedding locally; none
    elsewhere (keyword search stays)."""
    azure = AzureOpenAiEmbedding(
        endpoint=settings.azure_openai_endpoint,
        api_key=settings.azure_openai_api_key,
        deployment=settings.azure_openai_embedding_deployment,
        api_version=settings.azure_openai_api_version,
    )
    if azure.configured:
        return Vectors(azure, _memory_index())
    if settings.env in ("local", "test"):
        return Vectors(HashingEmbedding(), _memory_index())
    return None


class BrainRecall:
    """Sam's Brain facts nearest a question, by vector search. Used by Sam's answers and
    by the copilot."""

    def __init__(self, vectors: Vectors) -> None:
        self._vectors = vectors

    async def rank(self, tenant_id: UUID, query: str, facts: list[Fact], limit: int) -> list[Fact]:
        if not facts or not query.strip():
            return facts[:limit]
        index = self._vectors.index
        by_key = {str(fact.id): fact for fact in facts}
        known = index.keys(tenant_id, BRAIN) if isinstance(index, MemoryVectorIndex) else set()
        missing = [fact for key, fact in by_key.items() if key not in known]
        gone = [key for key in known if key not in by_key]
        embedding = self._vectors.embedding
        if missing:
            vectors = await asyncio.to_thread(embedding.embed, [f.text for f in missing])
            index.upsert(
                tenant_id, BRAIN, [(str(f.id), v) for f, v in zip(missing, vectors, strict=True)]
            )
        if gone:
            index.remove(tenant_id, BRAIN, gone)
        (asked,) = await asyncio.to_thread(embedding.embed, [query])
        hits = index.search(tenant_id, BRAIN, asked, limit)
        return [by_key[hit.key] for hit in hits if hit.key in by_key and hit.score > 0]


def brain_recall(settings: Settings) -> BrainRecall | None:
    vectors = build_vectors(settings)
    return BrainRecall(vectors) if vectors is not None else None


# ---- the tools ------------------------------------------------------------------------


class ContactsTool:
    name = "find_contacts"
    description = "Find patients or customers by name, phone or email."
    permission = CONTACTS_SEE

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def run(
        self, tenant_id: UUID, user_id: UUID, arguments: Mapping[str, object]
    ) -> list[Found]:
        people, _ = await contact_service(self._session).search(
            tenant_id, query=_query(arguments), limit=LIMIT
        )
        return [
            Found(
                "contact",
                str(p.id),
                " ".join(x for x in (p.first_name, p.last_name) if x),
                f"born {p.dob or 'unknown'}; {'active' if p.active else 'inactive'}",
            )
            for p in people
        ]


class OrdersTool:
    name = "find_orders"
    description = "Find orders by order number, or by the name of the person they are for."
    permission = ORDERS_SEE

    def __init__(self, session: AsyncSession, access: GrantedAccess) -> None:
        self._session = session
        self._access = access

    async def run(
        self, tenant_id: UUID, user_id: UUID, arguments: Mapping[str, object]
    ) -> list[Found]:
        asked = _query(arguments)
        orders = order_service(self._session)
        found, _ = await orders.page(tenant_id, OrderFilter(number=asked), limit=LIMIT)
        # By the person's name only when the asker may also look up contacts.
        if not found and await self._access.allowed(tenant_id, user_id, CONTACTS_SEE):
            people, _ = await contact_service(self._session).search(tenant_id, query=asked, limit=3)
            for person in people:
                found.extend((await orders.of_contact(tenant_id, person.id))[:LIMIT])
        return [
            Found(
                "order",
                str(o.id),
                f"Order {o.number}",
                f"status {o.status}; type {o.order_type or 'none'}; ordered "
                f"{o.order_date or 'unknown'}; items "
                + (", ".join(i.code for i in o.items[:5]) or "none"),
            )
            for o in found[:LIMIT]
        ]


class DirectoryTool:
    name = "find_doctors_and_places"
    description = "Find doctors, other prescribers, clinics and facilities in the directory."
    permission = DIRECTORY_SEE

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def run(
        self, tenant_id: UUID, user_id: UUID, arguments: Mapping[str, object]
    ) -> list[Found]:
        directory = directory_service(self._session)
        asked = _query(arguments)
        people, _ = await directory.people(tenant_id, query=asked, limit=LIMIT)
        places, _ = await directory.places(tenant_id, query=asked, limit=LIMIT)
        return [
            Found("directory_person", str(p.id), p.label, f"NPI {p.npi or 'none'}; {p.city}")
            for p in people
        ] + [
            Found("directory_place", str(p.id), p.name, f"NPI {p.npi or 'none'}; {p.city}")
            for p in places
        ]


class AccountsTool:
    name = "find_crm_accounts"
    description = "Find CRM accounts (referral sources) by name or territory."
    permission = CRM_SEE

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def run(
        self, tenant_id: UUID, user_id: UUID, arguments: Mapping[str, object]
    ) -> list[Found]:
        crm = crm_service(self._session)
        if await granted_level(self._session, user_id, CRM_ALL_ACCOUNTS) < Level.READ:
            crm.limit_to(await team_directory(self._session).people_in_view(tenant_id, user_id))
        views, _ = await crm.accounts(tenant_id, q=_query(arguments), limit=LIMIT)
        return [
            Found(
                "crm_account",
                str(v.account.id),
                v.name or "Account",
                f"status {v.account.status}; tier {v.account.tier}; "
                f"territory {v.account.territory or 'none'}",
            )
            for v in views
        ]


class TasksTool:
    name = "find_my_tasks"
    description = "Find the asking person's own open tasks by words in their title."
    permission = WORKQUEUE_SEE

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def run(
        self, tenant_id: UUID, user_id: UUID, arguments: Mapping[str, object]
    ) -> list[Found]:
        words = _query(arguments).lower().split()
        tasks, _ = await workqueue_service(self._session).tasks(
            tenant_id, user_id, view="mine", status="open", limit=200
        )
        return [
            Found(
                "workqueue_task",
                str(t.id),
                t.title,
                f"due {t.due_on or 'no date'}; priority {t.priority}",
            )
            for t in tasks
            if not words or any(w in t.title.lower() for w in words)
        ][:LIMIT]


class KnowledgeTool:
    name = "search_what_sam_knows"
    description = "Search the facts the organization taught Sam about its own business."
    permission = SALES_AGENT_BRAIN

    def __init__(self, session: AsyncSession, recall: BrainRecall | None) -> None:
        self._session = session
        self._recall = recall

    async def run(
        self, tenant_id: UUID, user_id: UUID, arguments: Mapping[str, object]
    ) -> list[Found]:
        facts = await SqlBrainStore(self._session).facts(tenant_id)
        asked = _query(arguments)
        if self._recall is not None:
            chosen = await self._recall.rank(tenant_id, asked, facts, LIMIT)
        else:
            words = set(asked.lower().split())
            chosen = [f for f in facts if words & set(f.text.lower().split())][:LIMIT]
        return [Found("brain_fact", str(f.id), f"Fact ({f.kind})", f.text[:300]) for f in chosen]


def copilot_model(settings: Settings) -> LanguageModel | None:
    """Our own Azure OpenAI deployment (records may hold patient data); the local echo
    model on a developer's machine; otherwise off."""
    model = azure_model(settings, employee="copilot", feature="questions")
    if model is not None:
        return model
    return RecordsEchoModel() if settings.env in ("local", "test") else None


def build_copilot_runtime(settings: Settings) -> CopilotRuntime:
    model = copilot_model(settings)
    vectors = build_vectors(settings)
    recall = BrainRecall(vectors) if vectors is not None else None

    def build(session: AsyncSession) -> Copilot:
        access = GrantedAccess(session)
        tools: list[CopilotTool] = [
            ContactsTool(session),
            OrdersTool(session, access),
            DirectoryTool(session),
            AccountsTool(session),
            TasksTool(session),
            KnowledgeTool(session, recall),
        ]
        return Copilot(SqlConversationStore(session), tools=tools, access=access, model=model)

    return CopilotRuntime(build=build)
