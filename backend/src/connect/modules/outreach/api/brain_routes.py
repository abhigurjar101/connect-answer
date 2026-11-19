"""Sam's Brain, writing style, asking Sam, and drafting the email with AI."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends
from pydantic import BaseModel, Field

from connect.modules.outreach.api.dependencies import (
    ClientSales,
    OutreachRuntime,
    get_outreach_runtime,
    get_paid_sales,
    run_crawl,
)
from connect.modules.outreach.api.permissions import (
    CHANGE_BRAIN,
    CHANGE_EMAILS,
    SEE_BRAIN,
    SEE_EMAILS,
)
from connect.modules.outreach.application.brain import BrainView
from connect.modules.outreach.domain.brain import FACT_KINDS, LIMITS, MAX_FACT, Fact, Source
from connect.modules.outreach.domain.crawl import Crawl, Profile, TeamMember
from connect.platform.auth.dependencies import get_request_settings
from connect.platform.config.settings import Settings

router = APIRouter(prefix="/tenants/{tenant_id}/sales-agent", tags=["sales-agent"])

Client = Annotated[ClientSales, Depends(get_paid_sales)]


class FactResponse(BaseModel):
    id: UUID
    kind: str
    text: str
    source_id: UUID | None
    pinned: bool

    @classmethod
    def of(cls, fact: Fact) -> FactResponse:
        return cls(
            id=fact.id,
            kind=fact.kind,
            text=fact.text,
            source_id=fact.source_id,
            pinned=fact.pinned,
        )


class SourceResponse(BaseModel):
    id: UUID
    kind: str
    label: str
    created_at: datetime

    @classmethod
    def of(cls, source: Source) -> SourceResponse:
        return cls(id=source.id, kind=source.kind, label=source.label, created_at=source.created_at)


class BrainResponse(BaseModel):
    facts: list[FactResponse]
    sources: list[SourceResponse]
    used: int
    budget: int
    # The kinds a fact can have, and the longest a fact can be.
    kinds: list[str]
    max_fact: int
    style: str
    # Uses of the AI left this month: draft, ask, learn, style.
    left: dict[str, int]
    limits: dict[str, int]
    # Five or more facts is enough for Sam to write about the business.
    enough: bool
    ai_available: bool

    @classmethod
    def of(cls, view: BrainView) -> BrainResponse:
        return cls(
            facts=[FactResponse.of(fact) for fact in view.facts],
            sources=[SourceResponse.of(source) for source in view.sources],
            used=view.used,
            budget=view.budget,
            kinds=list(FACT_KINDS),
            max_fact=MAX_FACT,
            style=view.style,
            left=view.left,
            limits=dict(LIMITS),
            enough=view.enough,
            ai_available=view.ai_available,
        )


class FactBody(BaseModel):
    kind: str = Field(default="other", max_length=20)
    text: str = Field(max_length=2000)
    pinned: bool = False


class LearnBody(BaseModel):
    source: Literal["typed", "website", "document"]
    text: str = Field(default="", max_length=60_000)
    url: str = Field(default="", max_length=2000)
    label: str = Field(default="", max_length=200)
    hint: str = Field(default="", max_length=20)


class LearnResponse(BaseModel):
    added: int
    dropped: int
    used_ai: bool
    source: SourceResponse


class AskBody(BaseModel):
    question: str = Field(max_length=2000)


class AskResponse(BaseModel):
    answer: str
    known: bool


class StyleBody(BaseModel):
    rules: str = Field(max_length=5000)


class StyleResponse(BaseModel):
    rules: str


class SamplesBody(BaseModel):
    samples: str = Field(max_length=20_000)


class DraftBody(BaseModel):
    goal: str = Field(default="", max_length=1000)


class DraftResponse(BaseModel):
    subject: str
    body: str
    left: int


@router.get("/brain", **SEE_BRAIN)
async def get_brain(client: Client) -> BrainResponse:
    return BrainResponse.of(await client.brain.view(client.tenant_id))


@router.post("/brain/facts", status_code=201, **CHANGE_BRAIN)
async def add_fact(body: FactBody, client: Client) -> FactResponse:
    return FactResponse.of(
        await client.brain.add_fact(
            client.tenant_id, kind=body.kind, text=body.text, pinned=body.pinned
        )
    )


@router.put("/brain/facts/{fact_id}", **CHANGE_BRAIN)
async def edit_fact(fact_id: UUID, body: FactBody, client: Client) -> FactResponse:
    return FactResponse.of(
        await client.brain.edit_fact(
            client.tenant_id, fact_id, kind=body.kind, text=body.text, pinned=body.pinned
        )
    )


@router.delete("/brain/facts/{fact_id}", status_code=204, **CHANGE_BRAIN)
async def delete_fact(fact_id: UUID, client: Client) -> None:
    await client.brain.delete_fact(client.tenant_id, fact_id)


@router.post("/brain/learn", **CHANGE_BRAIN)
async def learn(body: LearnBody, client: Client) -> LearnResponse:
    """Teach Sam from typed text, a document's text, or a public web page."""
    result = await client.brain.learn(
        client.tenant_id,
        source=body.source,
        text=body.text,
        url=body.url,
        label=body.label,
        hint=body.hint,
    )
    return LearnResponse(
        added=result.added,
        dropped=result.dropped,
        used_ai=result.used_ai,
        source=SourceResponse.of(result.source),
    )


@router.delete("/brain/sources/{source_id}", status_code=204, **CHANGE_BRAIN)
async def forget_source(source_id: UUID, client: Client) -> None:
    """Forget a website or document and every fact learned from it."""
    await client.brain.forget_source(client.tenant_id, source_id)


@router.post("/brain/ask", **SEE_BRAIN)
async def ask_sam(body: AskBody, client: Client) -> AskResponse:
    """Ask Sam a question about the business. Sam answers only from what it was taught."""
    answer = await client.brain.ask(client.tenant_id, body.question)
    return AskResponse(answer=answer.text, known=answer.known)


@router.get("/style", **SEE_EMAILS)
async def get_style(client: Client) -> StyleResponse:
    return StyleResponse(rules=await client.brain.style(client.tenant_id))


@router.put("/style", **CHANGE_EMAILS)
async def save_style(body: StyleBody, client: Client) -> StyleResponse:
    return StyleResponse(rules=await client.brain.save_style(client.tenant_id, body.rules))


@router.post("/style/learn", **CHANGE_EMAILS)
async def learn_style(body: SamplesBody, client: Client) -> StyleResponse:
    """Work out how the business writes from sample emails."""
    return StyleResponse(rules=await client.brain.learn_style(client.tenant_id, body.samples))


@router.post("/email/draft", **CHANGE_EMAILS)
async def draft_email(body: DraftBody, client: Client) -> DraftResponse:
    """A first email written from the Brain and the writing style. It is not saved: the
    person reads it, edits it, and saves it as their own."""
    draft, left = await client.brain.draft(client.tenant_id, body.goal)
    return DraftResponse(subject=draft.subject, body=draft.body, left=left)


class CrawlBody(BaseModel):
    url: str = Field(max_length=500)


class CrawlResponse(BaseModel):
    id: UUID
    url: str
    # queued, running, done or failed
    status: str
    pages_found: int
    pages_read: int
    facts_added: int
    error: str
    created_at: datetime
    finished_at: datetime | None

    @classmethod
    def of(cls, crawl: Crawl) -> CrawlResponse:
        return cls(
            id=crawl.id,
            url=crawl.url,
            status=crawl.status,
            pages_found=crawl.pages_found,
            pages_read=crawl.pages_read,
            facts_added=crawl.facts_added,
            error=crawl.error,
            created_at=crawl.created_at,
            finished_at=crawl.finished_at,
        )


class PersonResponse(BaseModel):
    name: str
    role: str

    @classmethod
    def of(cls, member: TeamMember) -> PersonResponse:
        return cls(name=member.name, role=member.role)


class ProfileResponse(BaseModel):
    """What Sam knows about the business, from its website. Empty until a site is read."""

    found: bool
    name: str = ""
    summary: str = ""
    services: list[str] = Field(default_factory=list)
    audience: str = ""
    owner: PersonResponse | None = None
    team: list[PersonResponse] = Field(default_factory=list)
    emails: list[str] = Field(default_factory=list)
    phones: list[str] = Field(default_factory=list)
    address: str = ""
    hours: str = ""
    pricing: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    proof: list[str] = Field(default_factory=list)
    # What Sam could not find on the site, to add by hand.
    missing: list[str] = Field(default_factory=list)
    crawls: list[CrawlResponse] = Field(default_factory=list)

    @classmethod
    def of(cls, profile: Profile | None, crawls: list[Crawl]) -> ProfileResponse:
        history = [CrawlResponse.of(item) for item in crawls]
        if profile is None:
            return cls(found=False, crawls=history)
        return cls(
            found=True,
            name=profile.name,
            summary=profile.summary,
            services=list(profile.services),
            audience=profile.audience,
            owner=PersonResponse.of(profile.owner) if profile.owner else None,
            team=[PersonResponse.of(item) for item in profile.team],
            emails=list(profile.emails),
            phones=list(profile.phones),
            address=profile.address,
            hours=profile.hours,
            pricing=list(profile.pricing),
            locations=list(profile.locations),
            proof=list(profile.proof),
            missing=list(profile.missing),
            crawls=history,
        )


@router.post("/brain/crawl", status_code=202, **CHANGE_BRAIN)
async def read_website(
    body: CrawlBody,
    client: Client,
    background: BackgroundTasks,
    runtime: Annotated[OutreachRuntime, Depends(get_outreach_runtime)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> CrawlResponse:
    """Read every page of the website, up to 60, in the background. Ask for the profile
    to see how it is going."""
    crawl = await client.crawler.queue(client.tenant_id, body.url)
    # The read runs in a session of its own right after the answer. Save the queued read
    # first, or that session would not find it.
    await client.commit()
    background.add_task(run_crawl, settings, runtime, client.tenant_id, crawl.id)
    return CrawlResponse.of(crawl)


@router.get("/brain/profile", **SEE_BRAIN)
async def business_profile(client: Client) -> ProfileResponse:
    return ProfileResponse.of(
        await client.crawler.profile(client.tenant_id),
        await client.crawler.recent(client.tenant_id),
    )
