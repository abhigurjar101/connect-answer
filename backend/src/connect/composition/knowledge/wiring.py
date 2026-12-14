"""The knowledge library, and the wiring from its ports to other modules.

`knowledge` imports no other module. Here it is given:

- blob storage for each release's snapshot: the object store documents keep files in (a
  local folder on a developer's machine; elsewhere "not connected", and the release is kept
  with a note that no snapshot was);
- a fetch for a source's address (https only, size-limited; never called in tests);
- the embedding model copilot uses (Azure OpenAI in our subscription, the local hashing
  embedding on a developer's machine) and, for ranking, pgvector when the extension is
  installed in that database, else the in-memory index;
- impact: every active organization's approved rule sets (through `rules`' own service) and
  open orders (through `orders`' own service) that name a changed code or policy;
- `rules`' draft use case, under the AI employee key `knowledge`, for the policy-to-rule
  assistant; its kind `knowledge/policy_checks` is registered in `composition/rules/wiring.py`;
- the text of a linked document, through `documents`' own service and the PDF text layer;
- the AI model that reads policies (our Azure OpenAI deployment, metered), or the local
  reader with no AI on a developer's machine.

The weekly HCPCS and LCD jobs call `record_job_release` after reading their file; a failure
there is logged and never stops the job.

Wave 3 adds: terms acceptance kept in the control plane (`cp_0014`); raw snapshots in Azure
Blob Storage outside a developer's machine when `CONNECT_KNOWLEDGE_SNAPSHOT_ACCOUNT_URL` names
the account (workload identity); impact on order types, checks and workflows; a work item to
every active organization when a change is published, and a rule proposal drafted in each
organization whose rules a changed policy touches; and the scheduled source check.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from functools import cache
from typing import Any
from uuid import UUID, uuid4

import httpx
import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.ai.copilot import build_vectors
from connect.composition.ai.wiring import azure_model
from connect.composition.documents.wiring import document_service, object_store
from connect.composition.rules.wiring import rule_service
from connect.integrations.documents.text import PdfTextLayer
from connect.integrations.storage.azure_blob import AzureBlobObjectStore
from connect.integrations.vectors.memory import MemoryVectorIndex
from connect.integrations.vectors.pgvector import (
    MemoryRanker,
    PgVectorRanker,
    extension_installed,
)
from connect.modules.knowledge.api.dependencies import KnowledgeRuntime
from connect.modules.knowledge.application.assistant import PolicyRuleAssistant
from connect.modules.knowledge.application.benchmarks import BenchmarkService
from connect.modules.knowledge.application.library import CheckResult, LibraryService
from connect.modules.knowledge.application.ports import (
    Embedder,
    PassageRanker,
    PolicyReader,
    SnapshotStore,
)
from connect.modules.knowledge.application.reader import ModelPolicyReader
from connect.modules.knowledge.application.search import PolicySearch
from connect.modules.knowledge.application.sources import LibraryUpdates, OrgSourceService
from connect.modules.knowledge.domain.library import (
    SOURCES,
    Change,
    Item,
    OrgImpact,
    RuleHit,
    Touch,
)
from connect.modules.knowledge.domain.policy_rules import ASSISTANT, OWNER, POLICY_CHECKS
from connect.modules.knowledge.infrastructure.benchmark_repository import SqlBenchmarkStore
from connect.modules.knowledge.infrastructure.library_repository import SqlLibraryStore
from connect.modules.knowledge.infrastructure.loaders import PARSERS
from connect.modules.knowledge.infrastructure.local_reader import LocalPolicyReader
from connect.modules.knowledge.infrastructure.org_repository import SqlOrgStore
from connect.modules.knowledge.infrastructure.terms_repository import SqlTermsStore
from connect.modules.orders.application.ports import OrderFilter
from connect.modules.rules.domain.lists import LIST_CHECKS
from connect.modules.rules.domain.rules import Actor
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import Databases, get_databases
from connect.platform.tenancy.context import apply_session_context

log = structlog.get_logger()

MAX_DOWNLOAD = 800 * 1024 * 1024
MAX_ORDERS_READ = 5000
MAX_RULES_READ = 2000
ORDER_IDS_KEPT = 20
TOUCHES_KEPT = 50
SYSTEM_USER = UUID(int=0)
"""Who drafted a proposal from a library change: no person, the library itself."""
LIBRARY_UPDATE = "library_update"
CHANGE_RECORD = "knowledge_change"


class BlobSnapshots:
    """Raw snapshots in Azure Blob Storage, one client per write (workload identity, no
    key). Each key holds the release's id, so a snapshot is never written over."""

    def __init__(self, account_url: str, container: str) -> None:
        self._account_url = account_url
        self._container = container

    async def put(self, *, key: str, data: bytes, content_type: str) -> str:
        async with AzureBlobObjectStore.from_account_url(
            self._account_url, container=self._container
        ) as store:
            return await store.put(key=key, data=data, content_type=content_type)

    async def get(self, *, key: str) -> bytes:
        async with AzureBlobObjectStore.from_account_url(
            self._account_url, container=self._container
        ) as store:
            return await store.get(key=key)


def snapshot_store(settings: Settings) -> SnapshotStore | None:
    """Where release snapshots are kept: the local folder on a developer's machine, Azure
    Blob Storage where the account is named, else nowhere (each release says so)."""
    if settings.knowledge_snapshot_account_url.strip():
        return BlobSnapshots(
            settings.knowledge_snapshot_account_url.strip(),
            settings.knowledge_snapshot_container.strip() or "knowledge-snapshots",
        )
    if settings.env == "local":
        return object_store(settings)
    return None


async def web_fetch(url: str) -> bytes:
    """A public dataset's file from its https address."""
    if not url.startswith("https://"):
        raise ValueError("a source is read only over https")

    def read() -> bytes:
        with httpx.Client(timeout=300.0, follow_redirects=True) as client:
            response = client.get(url, headers={"User-Agent": "ConnectAnswer-knowledge/1.0"})
            response.raise_for_status()
            if len(response.content) > MAX_DOWNLOAD:
                raise ValueError("the download is larger than the library takes")
            return response.content

    return await asyncio.to_thread(read)


@cache
def _memory_index() -> MemoryVectorIndex:
    return MemoryVectorIndex()


def embedder(settings: Settings) -> Embedder | None:
    vectors = build_vectors(settings)
    return vectors.embedding if vectors is not None else None


async def ranker(session: AsyncSession, table: str) -> tuple[PassageRanker, str]:
    """pgvector when installed in this database, else the in-memory index."""
    try:
        installed = await extension_installed(session)
    except Exception:  # A database that cannot say: rank in memory.
        installed = False
    if installed:
        return PgVectorRanker(session, f"public.{table}"), "pgvector"
    return MemoryRanker(_memory_index(), table), "memory"


def policy_reader(settings: Settings) -> PolicyReader | None:
    model = azure_model(settings, employee="knowledge", feature="policy_rules")
    if model is not None:
        return ModelPolicyReader(model)
    return LocalPolicyReader() if settings.env in ("local", "test") else None


async def active_tenants(databases: Databases) -> list[UUID]:
    session = databases.control_plane()
    try:
        await apply_session_context(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        found = await session.execute(text("SELECT id FROM tenants WHERE status = 'active'"))
        return list(found.scalars().all())
    finally:
        await session.rollback()
        await session.close()


def _why(
    scope: Mapping[str, str], body: Mapping[str, Any], codes: set[str], policies: set[str]
) -> str:
    named = {v.upper() for v in scope.values()}
    hit_codes = sorted(named & codes)
    if hit_codes:
        return f"scoped to {', '.join(hit_codes[:5])}"
    words = json.dumps(body, default=str).upper()
    cited = sorted(p for p in policies if p.upper() in words)
    if cited:
        return f"cites {', '.join(cited[:5])}"
    used = sorted(c for c in codes if c in words)
    if used:
        return f"names {', '.join(used[:5])}"
    return ""


class TenantImpact:
    """Reads each active organization through `rules`' and `orders`' own services."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def assess(
        self, codes: Sequence[str], policies: Sequence[str], *, source: str = ""
    ) -> list[OrgImpact]:
        databases = get_databases(self._settings)
        wanted_codes = {c.upper() for c in codes}
        wanted_policies = {p for p in policies if p}
        found: list[OrgImpact] = []
        for tenant_id in await active_tenants(databases):
            try:
                async with databases.tenant(tenant_id) as session:
                    try:
                        found.append(
                            await self._one(
                                session, tenant_id, wanted_codes, wanted_policies, source
                            )
                        )
                    finally:
                        await session.rollback()
            except Exception as error:  # One organization must not stop the others.
                log.warning("knowledge.impact_failed", tenant_id=str(tenant_id))
                found.append(OrgImpact(tenant_id=tenant_id, error=type(error).__name__))
        return [
            o
            for o in found
            if o.rules or o.open_orders or o.order_types or o.checks or o.workflows or o.error
        ]

    async def _one(
        self,
        session: AsyncSession,
        tenant_id: UUID,
        codes: set[str],
        policies: set[str],
        source: str = "",
    ) -> OrgImpact:
        # Imported here: `hosts.orders` imports much of the product.
        from connect.composition.orders.wiring import order_service

        rules = rule_service(session)
        hits: list[RuleHit] = []
        offset = 0
        while offset < MAX_RULES_READ:
            page, total = await rules.page(tenant_id, state="approved", limit=200, offset=offset)
            for rule_set in page:
                why = _why(rule_set.scope, rule_set.body, codes, policies)
                if why:
                    hits.append(
                        RuleHit(
                            rule_set.id,
                            rule_set.name or rule_set.kind,
                            f"{rule_set.owner}/{rule_set.kind}",
                            why,
                        )
                    )
            offset += 200
            if offset >= total:
                break
        orders = order_service(session)
        count = 0
        ids: list[UUID] = []
        offset = 0
        if codes:
            while offset < MAX_ORDERS_READ:
                page_orders, total = await orders.page(
                    tenant_id, OrderFilter(statuses=("open", "on_hold")), limit=200, offset=offset
                )
                for order in page_orders:
                    if any(item.code.upper() in codes for item in order.items):
                        count += 1
                        if len(ids) < ORDER_IDS_KEPT:
                            ids.append(order.id)
                offset += 200
                if offset >= total:
                    break
        return OrgImpact(
            tenant_id=tenant_id,
            rules=tuple(hits),
            open_orders=count,
            order_ids=tuple(ids),
            order_types=await _order_types(session, tenant_id, codes),
            checks=await _checks(session, tenant_id, source, hits),
            workflows=await _workflows(session, tenant_id, codes, policies),
        )


class OrgSourceImpact:
    """The same reading for one organization's own source, on its own session."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    async def assess_one(
        self, tenant_id: UUID, codes: Sequence[str], policies: Sequence[str]
    ) -> OrgImpact:
        return await TenantImpact(self._settings)._one(  # pyright: ignore[reportPrivateUsage]
            self._session, tenant_id, {c.upper() for c in codes}, {p for p in policies if p}
        )


async def _order_types(
    session: AsyncSession, tenant_id: UUID, codes: set[str]
) -> tuple[Touch, ...]:
    """Order types whose default lines name a changed code (read-only)."""
    if not codes:
        return ()
    rows = await session.execute(
        text(
            "SELECT t.code, t.description, string_agg(DISTINCT upper(l.code), ', ') AS codes"
            " FROM public.orders_types t JOIN public.orders_type_lines l"
            " ON l.tenant_id = t.tenant_id AND l.order_type = t.code"
            " WHERE t.tenant_id = :tenant AND upper(l.code) = ANY(:codes)"
            " GROUP BY t.code, t.description ORDER BY t.code LIMIT :limit"
        ),
        {"tenant": tenant_id, "codes": sorted(codes), "limit": TOUCHES_KEPT},
    )
    return tuple(
        Touch(r.code, r.description or r.code, f"default lines name {r.codes}") for r in rows
    )


async def _checks(
    session: AsyncSession, tenant_id: UUID, source: str, rules: Sequence[RuleHit]
) -> tuple[Touch, ...]:
    """Checks that read the changed library source (with the organization's level for
    each), and the policy checks among the rule sets it touches."""
    found: list[Touch] = []
    reading = [c for c in LIST_CHECKS if source and c.source == source]
    if reading:
        rows = await session.execute(
            text(
                "SELECT check_key, severity FROM public.rules_check_levels"
                " WHERE tenant_id = :tenant AND check_key = ANY(:keys)"
            ),
            {"tenant": tenant_id, "keys": [c.key for c in reading]},
        )
        levels = {r.check_key: r.severity for r in rows}
        for check in reading:
            level = levels.get(check.key, "off")
            found.append(Touch(check.key, check.label, f"reads this source (level: {level})"))
    for hit in rules:
        if hit.kind.endswith("/policy_checks"):
            found.append(Touch(str(hit.rule_set_id), hit.name, f"policy check {hit.why}"))
    return tuple(found[:TOUCHES_KEPT])


async def _workflows(
    session: AsyncSession, tenant_id: UUID, codes: set[str], policies: set[str]
) -> tuple[Touch, ...]:
    """Workflows in use whose stages or moves name a changed code or policy."""
    words = sorted({*codes, *policies})[:200]
    if not words:
        return ()
    rows = await session.execute(
        text(
            "SELECT id, name, record_type FROM public.workflows_definitions"
            " WHERE tenant_id = :tenant AND retired_at IS NULL"
            " AND (stages::text || ' ' || moves::text) ILIKE ANY(:patterns)"
            " ORDER BY name LIMIT :limit"
        ),
        {
            "tenant": tenant_id,
            "patterns": [f"%{w}%" for w in words],
            "limit": TOUCHES_KEPT,
        },
    )
    return tuple(
        Touch(str(r.id), r.name, f"{r.record_type} workflow names a changed code or policy")
        for r in rows
    )


class WorkItemNotifier:
    """Each active organization gets an item in its inbox for a published change."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def published(self, change: Change, source_name: str, version: str) -> int:
        # Imported here: `hosts.workqueue` imports much of the product.
        from connect.composition.workqueue.wiring import workqueue_service

        databases = get_databases(self._settings)
        counts = change.diff
        summary = (
            f"Knowledge library update: {source_name}, version {version}, was published"
            f" ({counts.added_count} added, {counts.changed_count} changed,"
            f" {counts.removed_count} removed). Review what it means for your rules."
        )[:500]
        told = 0
        for tenant_id in await active_tenants(databases):
            try:
                async with databases.tenant(tenant_id) as session:
                    try:
                        await workqueue_service(session).raise_item(
                            WorkItem(
                                id=uuid4(),
                                tenant_id=tenant_id,
                                kind=LIBRARY_UPDATE,
                                record_type=CHANGE_RECORD,
                                record_id=change.id,
                                summary=summary,
                                raised_by="library",
                                raised_by_module="knowledge",
                                opened_at=utcnow(),
                                details={
                                    "change_id": str(change.id),
                                    "release_id": str(change.release_id),
                                    "source": change.source_code,
                                },
                                source="knowledge",
                            )
                        )
                        await session.commit()
                        told += 1
                    except Exception:
                        await session.rollback()
                        raise
            except Exception:  # One organization must not stop the others.
                log.warning("knowledge.notify_failed", tenant_id=str(tenant_id))
        return told


class TenantProposalDrafter:
    """Drafts a rule proposal in an organization from a published library policy, through
    its own rule assistant; its people test and approve it there."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def draft(
        self, tenant_id: UUID, release_id: UUID, item_key: str, scope: Mapping[str, str]
    ) -> UUID | None:
        reader = policy_reader(self._settings)
        if reader is None:
            return None
        databases = get_databases(self._settings)
        platform = databases.platform()
        try:
            async with databases.tenant(tenant_id) as session:
                try:
                    proposal = await PolicyRuleAssistant(
                        SqlOrgStore(session),
                        library=SqlLibraryStore(platform),
                        reader=reader,
                        rules=KnowledgeRuleDrafts(session),
                    ).propose_from_library(tenant_id, SYSTEM_USER, release_id, item_key, scope)
                    await session.commit()
                except Exception:
                    await session.rollback()
                    raise
        finally:
            await platform.rollback()
            await platform.close()
        return proposal.id


class KnowledgeRuleDrafts:
    """`rules`' own draft use case: the assistant proposes, a person approves in rules."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def propose(
        self,
        tenant_id: UUID,
        scope: Mapping[str, str],
        body: Mapping[str, Any],
        *,
        name: str,
        note: str,
    ) -> UUID:
        made = await rule_service(self._session).draft(
            tenant_id,
            Actor.ai_employee(ASSISTANT),
            OWNER,
            POLICY_CHECKS,
            scope,
            body,
            name=name,
            note=note[:500],
        )
        return made.id


class KnowledgeKindDrafts:
    """`rules`' own draft use case for the other kinds the assistant proposes (wave 3): the
    claim routing matrix (billing's: the rows in force with the new ones added) and custom
    checks (rules'). Each is a draft proposed by the knowledge assistant; a person approves
    in rules."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def propose_routing(
        self, tenant_id: UUID, rows: Sequence[Mapping[str, Any]], *, note: str
    ) -> UUID:
        from connect.modules.billing.domain.routing import ROUTING_RULES

        rules = rule_service(self._session)
        current = await rules.current(tenant_id, "billing", ROUTING_RULES)
        kept: list[Any] = []
        if current:
            newest = max(current, key=lambda s: s.version)
            kept = list(newest.body.get("rows") or [])
        made = await rules.draft(
            tenant_id,
            Actor.ai_employee(ASSISTANT),
            "billing",
            ROUTING_RULES,
            {},
            {"rows": [*kept, *[dict(r) for r in rows]]},
            name="Claim routing (drafted from a policy)",
            note=note[:500],
        )
        return made.id

    async def propose_custom(
        self, tenant_id: UUID, body: Mapping[str, Any], scope: Mapping[str, str], *, note: str
    ) -> UUID:
        from connect.modules.rules.domain.custom import CUSTOM_CHECK, clean_custom_check
        from connect.modules.rules.domain.custom import OWNER as RULES

        cleaned = clean_custom_check(body)
        made = await rule_service(self._session).draft(
            tenant_id,
            Actor.ai_employee(ASSISTANT),
            RULES,
            CUSTOM_CHECK,
            {**dict(scope), "check": cleaned["key"]},
            cleaned,
            name=cleaned["label"],
            note=note[:500],
        )
        return made.id


class PolicySourceDrafter:
    """The knowledge module's `SourceDrafter` (wave 3): routing rows from the policy's
    sentences that say where claims go, and custom checks written by the Check Studio's
    writer (the model in our own Azure subscription, else the local one) from the sentences
    that state a requirement. Policy text only; never patient data."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @property
    def kind(self) -> str:
        from connect.composition.checks.runs import check_writer

        return check_writer(self._settings).kind

    async def routing_rows(self, title: str, text: str, payer_id: str) -> list[Mapping[str, Any]]:
        from connect.modules.knowledge.infrastructure.local_drafter import routing_rows

        del title
        return routing_rows(text, payer_id)

    async def custom_checks(self, title: str, text: str) -> list[Mapping[str, Any]]:
        from connect.composition.checks.runs import check_writer
        from connect.modules.knowledge.infrastructure.local_drafter import check_sentences
        from connect.modules.rules.domain.custom import FIELDS

        del title
        writer = check_writer(self._settings)
        found: list[Mapping[str, Any]] = []
        for sentence in check_sentences(text):
            found.append({"quote": sentence, "body": await writer.write(sentence, FIELDS)})
        return found


class DocumentTexts:
    """A document's text layer, through `documents`' own service (its checks and audit)."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    async def text(self, tenant_id: UUID, document_id: UUID, by: UUID) -> str:
        service = document_service(self._session, object_store(self._settings))
        found = await service.download(tenant_id, document_id, by=by)
        pages = await asyncio.to_thread(
            PdfTextLayer().pages,
            found.data,
            found.version.content_type or found.document.content_type,
        )
        return "\n\n".join(p for p in pages if p.strip())


def library_service(
    session: AsyncSession, settings: Settings, control: AsyncSession | None = None
) -> LibraryService:
    """The library on a platform session. With a control-plane session (staff context) it
    reads and records terms acceptance; without one, and with
    `CONNECT_KNOWLEDGE_JOBS_REQUIRE_TERMS` on, a source with terms is not fetched."""
    return LibraryService(
        SqlLibraryStore(session),
        parsers=PARSERS,
        snapshots=snapshot_store(settings),
        fetch=web_fetch,
        impact=TenantImpact(settings),
        embedder=embedder(settings),
        terms=SqlTermsStore(control) if control is not None else None,
        require_terms=settings.knowledge_jobs_require_terms,
        notifier=WorkItemNotifier(settings),
        drafter=TenantProposalDrafter(settings),
    )


async def _staff_control(databases: Databases) -> AsyncSession:
    session = databases.control_plane()
    await apply_session_context(
        session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )
    return session


async def jobs_may_fetch(settings: Settings, code: str) -> bool:
    """Whether a weekly job may fetch this source's file. Always, unless the switch
    `CONNECT_KNOWLEDGE_JOBS_REQUIRE_TERMS` is on and the source's terms were not accepted."""
    info = SOURCES.get(code)
    if not settings.knowledge_jobs_require_terms or info is None or not info.terms_required:
        return True
    control = await _staff_control(get_databases(settings))
    try:
        accepted = await SqlTermsStore(control).current(code)
    finally:
        await control.rollback()
        await control.close()
    if accepted is None:
        log.info("knowledge.job_waits_for_terms", source=code)
    return accepted is not None


async def check_knowledge_sources(settings: Settings) -> list[CheckResult]:
    """The scheduled source check (switched off unless `CONNECT_KNOWLEDGE_SOURCE_CHECK_ENABLED`).
    Each new release waits for staff approval."""
    if not settings.knowledge_source_check_enabled:
        return []
    databases = get_databases(settings)
    control = await _staff_control(databases)
    try:
        async with databases.platform() as session:
            try:
                found = await library_service(session, settings, control).check_sources()
                await session.commit()
            except Exception:
                await session.rollback()
                raise
    finally:
        await control.rollback()
        await control.close()
    for result in found:
        log.info("knowledge.source_checked", source=result.code, outcome=result.outcome)
    return found


def build_knowledge_runtime(settings: Settings) -> KnowledgeRuntime:
    vectors = embedder(settings)
    reader = policy_reader(settings)

    async def search(platform: AsyncSession, tenant: AsyncSession | None) -> PolicySearch:
        public, name = await ranker(platform, "knowledge_passages")
        private = (
            (await ranker(tenant, "knowledge_org_passages"))[0] if tenant is not None else None
        )
        return PolicySearch(
            library=SqlLibraryStore(platform),
            org=SqlOrgStore(tenant) if tenant is not None else None,
            embedder=vectors,
            public_ranker=public,
            org_ranker=private,
            ranker_name=name if vectors is not None else "none",
        )

    return KnowledgeRuntime(
        library=lambda session: library_service(session, settings),
        staff_library=lambda session, control: library_service(session, settings, control),
        benchmarks=lambda session: BenchmarkService(SqlBenchmarkStore(session)),
        search=search,
        sources=lambda session: OrgSourceService(
            SqlOrgStore(session),
            documents=DocumentTexts(session, settings),
            embedder=vectors,
            impact=OrgSourceImpact(session, settings),
        ),
        assistant=lambda tenant, platform: PolicyRuleAssistant(
            SqlOrgStore(tenant),
            library=SqlLibraryStore(platform),
            reader=reader,
            rules=KnowledgeRuleDrafts(tenant),
            drafter=PolicySourceDrafter(settings),
            kinds=KnowledgeKindDrafts(tenant),
        ),
        updates=lambda platform, tenant: LibraryUpdates(
            SqlLibraryStore(platform), SqlOrgStore(tenant)
        ),
    )


# ---- the weekly jobs' hook -------------------------------------------------------------


async def record_job_release(
    settings: Settings,
    code: str,
    items: Callable[[], Sequence[Item]],
    *,
    job: str,
    version: str,
    effective_from: date | None,
    file_name: str,
) -> None:
    """Record what a weekly job read as a published release of the library. Never raises:
    the job keeps working as it always has when the library cannot record it. `items` is
    called here, so a row the library cannot read cannot stop the job either."""
    try:
        rows = items()
        databases = get_databases(settings)
        async with databases.platform() as session:
            try:
                recorded = await library_service(session, settings).record_job_release(
                    code,
                    rows,
                    job=job,
                    version=version,
                    effective_from=effective_from,
                    file_name=file_name,
                )
                await session.commit()
            except Exception:
                await session.rollback()
                raise
        if recorded is not None:
            log.info(
                "knowledge.job_release_recorded",
                source=code,
                version=recorded.version,
                items=recorded.item_count,
            )
    except Exception:  # The library must never stop the job.
        log.warning("knowledge.job_release_not_recorded", source=code, job=job, exc_info=True)


def hcpcs_items(codes: Sequence[Any]) -> list[Item]:
    """The weekly HCPCS file's codes as library rows."""
    return [
        Item(
            key=c.code,
            title=c.short_description,
            body={
                "long_description": c.long_description,
                "pricing_indicator": c.pricing_indicator,
                "added_on": c.added_on.isoformat() if c.added_on else "",
            },
            hcpcs=(c.code,),
            payer="",
            effective_from=c.effective_on,
            effective_to=c.terminated_on,
        )
        for c in codes
    ]


def lcd_items(lcds: Sequence[Any]) -> list[Item]:
    """The weekly LCD file's LCDs as library rows, with their policy text for search."""
    found: list[Item] = []
    for lcd in lcds:
        try:
            effective = date.fromisoformat(lcd.effective) if lcd.effective else None
        except ValueError:
            effective = None
        found.append(
            Item(
                key=lcd.lcd_id,
                title=lcd.title,
                body={"version": lcd.version},
                text=lcd.text,
                hcpcs=tuple(lcd.hcpcs),
                payer="medicare",
                jurisdiction=", ".join(lcd.contractors),
                effective_from=effective,
            )
        )
    return found
