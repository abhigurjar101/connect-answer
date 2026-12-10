"""Knowledge for an organization (`/tenants/{tenant_id}/knowledge`): policy search over the
shared library and its own approved sources; the library's sources and published rows; the
library's updates; its source registry; rule proposals from a policy; and golden cases.

Looking and searching need `knowledge.see`; registering and changing a source and sending it
for review need `knowledge.sources.change`; approving, sending back and retiring need
`knowledge.sources.review`; proposals and golden cases need `knowledge.rules.propose`. A
proposal sent to rules waits there for a person holding `rules.approve`.
"""

from __future__ import annotations

import hashlib
from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from connect.modules.knowledge.api.dependencies import KnowledgeClient, get_knowledge
from connect.modules.knowledge.api.models import (
    KnowledgeAccessBody,
    KnowledgeBenchmarkModel,
    KnowledgeBenchmarksResponse,
    KnowledgeDatasetModel,
    KnowledgeDatasetsResponse,
    KnowledgeDraftOtherBody,
    KnowledgeDraftOtherModel,
    KnowledgeGoldenCaseBody,
    KnowledgeGoldenCaseModel,
    KnowledgeGoldenCasesResponse,
    KnowledgeHistoryLineModel,
    KnowledgeHistoryResponse,
    KnowledgeHitModel,
    KnowledgeItemModel,
    KnowledgeItemsResponse,
    KnowledgeOrgImpactModel,
    KnowledgeOrgSourceBody,
    KnowledgeOrgSourceModel,
    KnowledgeOrgSourcesResponse,
    KnowledgeProposalModel,
    KnowledgeProposalsResponse,
    KnowledgeProposeBody,
    KnowledgeRelatedModel,
    KnowledgeRelatedResponse,
    KnowledgeReleaseModel,
    KnowledgeReviewBody,
    KnowledgeReviseBody,
    KnowledgeSearchResponse,
    KnowledgeSourceImpactModel,
    KnowledgeSourceModel,
    KnowledgeSourcesResponse,
    KnowledgeUpdateModel,
    KnowledgeUpdatesResponse,
)
from connect.modules.knowledge.api.permissions import PROPOSE, SEE, SOURCES_CHANGE, SOURCES_REVIEW
from connect.modules.knowledge.domain.datasets import DATASETS
from connect.modules.knowledge.domain.library import SOURCES
from connect.modules.knowledge.domain.passages import SearchFilter
from connect.modules.knowledge.domain.sources import (
    REVIEW_LABELS,
    SOURCE_KINDS,
    Governance,
    OrgSource,
    SourceDraft,
)
from connect.platform.common.errors import ServiceUnavailableError, ValidationError
from connect.platform.messaging.business_events import OutboxBusinessEvents
from connect.platform.messaging.contracts import QUESTION_UNANSWERED
from connect.platform.messaging.outbox import SqlOutbox

router = APIRouter(prefix="/tenants/{tenant_id}/knowledge", tags=["knowledge"])

Client = Annotated[KnowledgeClient, Depends(get_knowledge)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=1_000_000)]
Text = Annotated[str, Query(max_length=200)]


# ---- search and the library ------------------------------------------------------------


@router.get("/search", **SEE)
async def search_knowledge(
    client: Client,
    q: Text = "",
    payer: Text = "",
    hcpcs: Annotated[str, Query(max_length=5)] = "",
    jurisdiction: Text = "",
    date_of_service: date | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    plan: Annotated[str, Query(max_length=100)] = "",
    state: Annotated[str, Query(max_length=2)] = "",
) -> KnowledgeSearchResponse:
    """Hybrid search over the library's published policies and the organization's own
    approved sources, each hit with its citation."""
    search = await client.runtime.search(client.platform, client.tenant)
    answer = await search.search(
        q,
        SearchFilter(
            payer=payer,
            hcpcs=hcpcs,
            jurisdiction=jurisdiction,
            date_of_service=date_of_service,
            plan=plan,
            state=state,
        ),
        tenant_id=client.tenant_id,
        limit=limit,
        viewer=client.viewer,
    )
    if not answer.hits and q.strip():
        _tell_unanswered(client, q, payer, hcpcs)
    return KnowledgeSearchResponse(
        hits=[KnowledgeHitModel.of(h) for h in answer.hits],
        vectors=answer.vectors,
        ranker=answer.ranker,
    )


def question_key(q: str) -> str:
    """The same question asked again gets the same key; the words are never kept."""
    words = " ".join(q.lower().split())
    return "q_" + hashlib.sha256(words.encode()).hexdigest()[:16]


def _tell_unanswered(client: KnowledgeClient, q: str, payer: str, hcpcs: str) -> None:
    """Tell Connect Intelligence a question found no source (a knowledge gap): the question's
    key, the payer and the code only, in the organization's outbox."""
    OutboxBusinessEvents(SqlOutbox(client.tenant)).emit(
        client.tenant_id,
        QUESTION_UNANSWERED,
        record_type="knowledge_question",
        record_id=None,
        actor_kind="person",
        actor_ref=client.user_id,
        subject=f"payer:{payer.strip()}" if payer.strip() else "",
        code=hcpcs.strip().upper(),
        outcome="no_source",
        attributes={"question": question_key(q), "screen": "knowledge_search"},
    )


@router.get("/library/sources", **SEE)
async def list_library_sources(client: Client) -> KnowledgeSourcesResponse:
    views = await client.runtime.library(client.platform).sources()
    return KnowledgeSourcesResponse(sources=[KnowledgeSourceModel.of(v) for v in views])


@router.get("/library/related/{item_key}", **SEE)
async def list_related_policies(item_key: str, client: Client) -> KnowledgeRelatedResponse:
    """An LCD's billing and coding articles, or an article's LCDs, in the published
    releases."""
    found = await client.runtime.library(client.platform).related(item_key)
    return KnowledgeRelatedResponse(
        related=[
            KnowledgeRelatedModel(source_code=c, key=k, title=t, relation=r) for c, k, t, r in found
        ]
    )


@router.get("/datasets", **SEE)
async def list_knowledge_datasets(client: Client) -> KnowledgeDatasetsResponse:
    """The thirty DME datasets: where each lives, its owner, licence, refresh, who may see
    it and how far it is from an approved, versioned dataset."""
    return KnowledgeDatasetsResponse(datasets=[KnowledgeDatasetModel.of(d) for d in DATASETS])


@router.get("/benchmarks", **SEE)
async def list_knowledge_benchmarks(client: Client) -> KnowledgeBenchmarksResponse:
    """The operational benchmark metrics and the latest value of each (none until
    Intelligence computes them)."""
    if client.runtime.benchmarks is None:
        raise ServiceUnavailableError("benchmarks are not set up here")
    rows = await client.runtime.benchmarks(client.tenant).table(client.tenant_id)
    return KnowledgeBenchmarksResponse(benchmarks=[KnowledgeBenchmarkModel.of(r) for r in rows])


@router.get("/library/sources/{code}/items", **SEE)
async def list_library_items(
    code: str, client: Client, q: Text = "", limit: Limit = 50, offset: Offset = 0
) -> KnowledgeItemsResponse:
    """The rows of a source's published release (public reference data)."""
    release, rows, total = await client.runtime.library(client.platform).published_items(
        code, query=q, limit=limit, offset=offset
    )
    return KnowledgeItemsResponse(
        items=[KnowledgeItemModel.of(i) for i in rows],
        total=total,
        release=KnowledgeReleaseModel.of(release) if release else None,
    )


@router.get("/library/releases/{release_id}/items/{item_key}", **SEE)
async def get_library_item(release_id: UUID, item_key: str, client: Client) -> KnowledgeItemModel:
    found = await client.runtime.library(client.platform).item(release_id, item_key)
    return KnowledgeItemModel.of(found, text_limit=400_000)


@router.get("/updates", **SEE)
async def list_knowledge_updates(
    client: Client, limit: Limit = 50, offset: Offset = 0
) -> KnowledgeUpdatesResponse:
    """The library's published changes, newest first, and which ones were marked read."""
    rows, total, unread = await client.runtime.updates(client.platform, client.tenant).page(
        client.tenant_id, limit=limit, offset=offset
    )
    return KnowledgeUpdatesResponse(
        updates=[
            KnowledgeUpdateModel(
                change_id=u.change.id,
                source_code=u.change.source_code,
                source_name=SOURCES[u.change.source_code].name
                if u.change.source_code in SOURCES
                else u.change.source_code,
                release_id=u.change.release_id,
                kind=u.change.kind,
                added_count=u.change.diff.added_count,
                removed_count=u.change.diff.removed_count,
                changed_count=u.change.diff.changed_count,
                at=u.change.decided_at or u.change.created_at,
                read=u.read,
            )
            for u in rows
        ],
        total=total,
        unread=unread,
    )


@router.post("/updates/{change_id}/read", **SEE)
async def mark_knowledge_update_read(change_id: UUID, client: Client) -> None:
    await client.runtime.updates(client.platform, client.tenant).mark_read(
        client.tenant_id, change_id, client.user_id
    )


# ---- the source registry ---------------------------------------------------------------


async def _visible(client: KnowledgeClient, source_id: UUID) -> OrgSource:
    """The source, when this person may see it; refused as not found otherwise."""
    return await client.runtime.sources(client.tenant).existing(
        client.tenant_id, source_id, client.viewer
    )


def _draft(body: KnowledgeOrgSourceBody, keep: Governance | None = None) -> SourceDraft:
    governance = body.governance.domain() if body.governance is not None else keep
    return SourceDraft(
        governance=governance or Governance(),
        title=body.title,
        kind=body.kind,
        owner_user_id=body.owner_user_id,
        owner_name=body.owner_name,
        scope=body.scope,
        effective_from=body.effective_from,
        effective_to=body.effective_to,
        next_review_on=body.next_review_on,
        document_id=body.document_id,
        text=body.text,
        note=body.note,
    )


@router.get("/sources", **SEE)
async def list_org_sources(
    client: Client,
    status: Annotated[str, Query(max_length=20)] = "",
    kind: Annotated[str, Query(max_length=20)] = "",
    q: Text = "",
    limit: Limit = 50,
    offset: Offset = 0,
    access: Annotated[str, Query(max_length=20)] = "",
) -> KnowledgeOrgSourcesResponse:
    rows, total = await client.runtime.sources(client.tenant).page(
        client.tenant_id,
        status=status,
        kind=kind,
        query=q,
        limit=limit,
        offset=offset,
        viewer=client.viewer,
        access=access,
    )
    return KnowledgeOrgSourcesResponse(
        sources=[KnowledgeOrgSourceModel.of(s, with_text=False) for s in rows],
        total=total,
        kinds=dict(SOURCE_KINDS),
        statuses=dict(REVIEW_LABELS),
    )


@router.post("/sources", **SOURCES_CHANGE)
async def add_org_source(body: KnowledgeOrgSourceBody, client: Client) -> KnowledgeOrgSourceModel:
    added = await client.runtime.sources(client.tenant).add(
        client.tenant_id, client.user_id, _draft(body)
    )
    return KnowledgeOrgSourceModel.of(added)


@router.get("/sources/{source_id}", **SEE)
async def get_org_source(source_id: UUID, client: Client) -> KnowledgeOrgSourceModel:
    return KnowledgeOrgSourceModel.of(await _visible(client, source_id))


@router.put("/sources/{source_id}", **SOURCES_CHANGE)
async def change_org_source(
    source_id: UUID, body: KnowledgeOrgSourceBody, client: Client
) -> KnowledgeOrgSourceModel:
    """A change. An approved source becomes a new draft version, to be reviewed again."""
    found = await _visible(client, source_id)
    changed = await client.runtime.sources(client.tenant).change(
        client.tenant_id, client.user_id, source_id, _draft(body, found.governance)
    )
    return KnowledgeOrgSourceModel.of(changed)


@router.post("/sources/{source_id}/read-document", **SOURCES_CHANGE)
async def read_org_source_document(source_id: UUID, client: Client) -> KnowledgeOrgSourceModel:
    """The linked document's text layer becomes the source's text."""
    await _visible(client, source_id)
    updated = await client.runtime.sources(client.tenant).read_document(
        client.tenant_id, client.user_id, source_id
    )
    return KnowledgeOrgSourceModel.of(updated)


@router.post("/sources/{source_id}/submit", **SOURCES_CHANGE)
async def submit_org_source(
    source_id: UUID, body: KnowledgeReviewBody, client: Client
) -> KnowledgeOrgSourceModel:
    await _visible(client, source_id)
    updated = await client.runtime.sources(client.tenant).submit(
        client.tenant_id, client.user_id, source_id, body.note
    )
    return KnowledgeOrgSourceModel.of(updated)


@router.post("/sources/{source_id}/approve", **SOURCES_REVIEW)
async def approve_org_source(
    source_id: UUID, body: KnowledgeReviewBody, client: Client
) -> KnowledgeOrgSourceModel:
    """Approved, the source is searched and may be read by the rule assistant."""
    await _visible(client, source_id)
    updated = await client.runtime.sources(client.tenant).approve(
        client.tenant_id, client.user_id, source_id, body.note
    )
    return KnowledgeOrgSourceModel.of(updated)


@router.post("/sources/{source_id}/send-back", **SOURCES_REVIEW)
async def send_back_org_source(
    source_id: UUID, body: KnowledgeReviewBody, client: Client
) -> KnowledgeOrgSourceModel:
    await _visible(client, source_id)
    updated = await client.runtime.sources(client.tenant).send_back(
        client.tenant_id, client.user_id, source_id, body.note
    )
    return KnowledgeOrgSourceModel.of(updated)


@router.post("/sources/{source_id}/retire", **SOURCES_REVIEW)
async def retire_org_source(
    source_id: UUID, body: KnowledgeReviewBody, client: Client
) -> KnowledgeOrgSourceModel:
    await _visible(client, source_id)
    updated = await client.runtime.sources(client.tenant).retire(
        client.tenant_id, client.user_id, source_id, body.note
    )
    return KnowledgeOrgSourceModel.of(updated)


@router.get("/sources/{source_id}/history", **SEE)
async def get_org_source_history(source_id: UUID, client: Client) -> KnowledgeHistoryResponse:
    lines = await client.runtime.sources(client.tenant).history(
        client.tenant_id, source_id, client.viewer
    )
    return KnowledgeHistoryResponse(lines=[KnowledgeHistoryLineModel.of(line) for line in lines])


@router.get("/dependencies", **SEE)
async def list_knowledge_dependencies(client: Client) -> KnowledgeOrgSourcesResponse:
    """Sources known but not readable: open dependencies, never searched."""
    rows = await client.runtime.sources(client.tenant).dependencies(client.tenant_id, client.viewer)
    return KnowledgeOrgSourcesResponse(
        sources=[KnowledgeOrgSourceModel.of(s, with_text=False) for s in rows],
        total=len(rows),
        kinds=dict(SOURCE_KINDS),
        statuses=dict(REVIEW_LABELS),
    )


@router.post("/sources/{source_id}/access", **SOURCES_CHANGE)
async def record_org_source_access(
    source_id: UUID, body: KnowledgeAccessBody, client: Client
) -> KnowledgeOrgSourceModel:
    """Record that the source can, or cannot, be read (with why)."""
    updated = await client.runtime.sources(client.tenant).record_access(
        client.tenant_id, client.user_id, source_id, body.access_state, body.note, client.viewer
    )
    return KnowledgeOrgSourceModel.of(updated)


@router.post("/sources/{source_id}/check-access", **SOURCES_CHANGE)
async def check_org_source_access(source_id: UUID, client: Client) -> KnowledgeOrgSourceModel:
    """Try to open the linked document; one that cannot be opened is recorded as known but
    not readable."""
    updated = await client.runtime.sources(client.tenant).check_access(
        client.tenant_id, client.user_id, source_id, client.viewer
    )
    return KnowledgeOrgSourceModel.of(updated)


@router.get("/sources/{source_id}/impact", **SEE)
async def get_org_source_impact(source_id: UUID, client: Client) -> KnowledgeSourceImpactModel:
    """What a change to this source would touch: rules, open orders, order types, checks
    and workflows naming its codes or citing it."""
    found = await client.runtime.sources(client.tenant).impact(
        client.tenant_id, source_id, client.viewer
    )
    return KnowledgeSourceImpactModel(source_id=source_id, impact=KnowledgeOrgImpactModel.of(found))


# ---- rule proposals --------------------------------------------------------------------


@router.get("/proposals", **PROPOSE)
async def list_rule_proposals(
    client: Client,
    state: Annotated[str, Query(max_length=20)] = "",
    limit: Limit = 50,
    offset: Offset = 0,
) -> KnowledgeProposalsResponse:
    assistant = client.runtime.assistant(client.tenant, client.platform)
    rows, total = await assistant.page(client.tenant_id, state=state, limit=limit, offset=offset)
    return KnowledgeProposalsResponse(
        proposals=[KnowledgeProposalModel.of(p) for p in rows], total=total
    )


@router.post("/proposals", **PROPOSE)
async def propose_rules(body: KnowledgeProposeBody, client: Client) -> KnowledgeProposalModel:
    """The assistant reads an approved policy and proposes checks, each quoting the policy
    word for word. Nothing applies until a person approves it in rules."""
    assistant = client.runtime.assistant(client.tenant, client.platform)
    if body.origin == "organization":
        if body.source_id is None:
            raise ValidationError("name the source to read")
        made = await assistant.propose_from_source(
            client.tenant_id, client.user_id, body.source_id, body.scope
        )
    else:
        if body.release_id is None or not body.item_key:
            raise ValidationError("name the library policy to read")
        made = await assistant.propose_from_library(
            client.tenant_id, client.user_id, body.release_id, body.item_key, body.scope
        )
    return KnowledgeProposalModel.of(made)


@router.get("/proposals/{proposal_id}", **PROPOSE)
async def get_rule_proposal(proposal_id: UUID, client: Client) -> KnowledgeProposalModel:
    assistant = client.runtime.assistant(client.tenant, client.platform)
    return KnowledgeProposalModel.of(await assistant.existing(client.tenant_id, proposal_id))


@router.put("/proposals/{proposal_id}", **PROPOSE)
async def revise_rule_proposal(
    proposal_id: UUID, body: KnowledgeReviseBody, client: Client
) -> KnowledgeProposalModel:
    """A person changes the checks. Every quote must still be the policy's own words; the
    golden cases are run again before sending."""
    assistant = client.runtime.assistant(client.tenant, client.platform)
    revised = await assistant.revise(
        client.tenant_id,
        proposal_id,
        [r.raw() for r in body.requirements],
        body.scope,
        name=body.name,
    )
    return KnowledgeProposalModel.of(revised)


@router.post("/proposals/{proposal_id}/regression", **PROPOSE)
async def run_rule_proposal_regression(proposal_id: UUID, client: Client) -> KnowledgeProposalModel:
    assistant = client.runtime.assistant(client.tenant, client.platform)
    return KnowledgeProposalModel.of(await assistant.run_regression(client.tenant_id, proposal_id))


@router.post("/proposals/{proposal_id}/submit", **PROPOSE)
async def submit_rule_proposal(proposal_id: UUID, client: Client) -> KnowledgeProposalModel:
    """Sent to rules as a draft proposed by the knowledge assistant, for the organization's
    approver (`rules.approve`)."""
    assistant = client.runtime.assistant(client.tenant, client.platform)
    return KnowledgeProposalModel.of(
        await assistant.submit(client.tenant_id, client.user_id, proposal_id)
    )


@router.post("/proposals/{proposal_id}/discard", **PROPOSE)
async def discard_rule_proposal(proposal_id: UUID, client: Client) -> KnowledgeProposalModel:
    assistant = client.runtime.assistant(client.tenant, client.platform)
    return KnowledgeProposalModel.of(await assistant.discard(client.tenant_id, proposal_id))


# ---- golden cases ----------------------------------------------------------------------


@router.get("/golden-cases", **PROPOSE)
async def list_golden_cases(client: Client) -> KnowledgeGoldenCasesResponse:
    assistant = client.runtime.assistant(client.tenant, client.platform)
    cases = await assistant.cases(client.tenant_id)
    return KnowledgeGoldenCasesResponse(cases=[KnowledgeGoldenCaseModel.of(c) for c in cases])


@router.post("/golden-cases", **PROPOSE)
async def add_golden_case(
    body: KnowledgeGoldenCaseBody, client: Client
) -> KnowledgeGoldenCaseModel:
    """Facts and the verdict expected. Synthetic or de-identified facts only."""
    assistant = client.runtime.assistant(client.tenant, client.platform)
    added = await assistant.add_case(
        client.tenant_id,
        client.user_id,
        name=body.name,
        facts=body.facts,
        expected=body.expected,
        hcpcs=body.hcpcs,
        payer=body.payer,
        note=body.note,
    )
    return KnowledgeGoldenCaseModel.of(added)


@router.put("/golden-cases/{case_id}", **PROPOSE)
async def change_golden_case(
    case_id: UUID, body: KnowledgeGoldenCaseBody, client: Client
) -> KnowledgeGoldenCaseModel:
    assistant = client.runtime.assistant(client.tenant, client.platform)
    changed = await assistant.change_case(
        client.tenant_id,
        case_id,
        name=body.name,
        facts=body.facts,
        expected=body.expected,
        hcpcs=body.hcpcs,
        payer=body.payer,
        active=body.active,
        note=body.note,
    )
    return KnowledgeGoldenCaseModel.of(changed)


@router.post("/drafts", **PROPOSE)
async def draft_from_policy(
    body: KnowledgeDraftOtherBody, client: Client
) -> KnowledgeDraftOtherModel:
    """From an approved policy, the assistant drafts claim routing rows or custom checks for
    the organization's approver in rules (wave 3). Each quotes the policy word for word;
    nothing applies until a person approves it."""
    assistant = client.runtime.assistant(client.tenant, client.platform)
    made = await assistant.draft_other(
        client.tenant_id,
        body.what,
        source_id=body.source_id,
        release_id=body.release_id,
        item_key=body.item_key,
        scope=body.scope,
    )
    return KnowledgeDraftOtherModel(
        what=made.what,
        rule_set_ids=list(made.rule_set_ids),
        kept=made.kept,
        dropped=list(made.dropped),
        drafter=made.drafter,
    )
