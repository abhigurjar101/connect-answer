"""The shapes the knowledge routes answer with and take. Shared by the staff and the
organization routes."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from connect.modules.knowledge.application.benchmarks import BenchmarkRow
from connect.modules.knowledge.application.library import CheckResult, SourceView
from connect.modules.knowledge.domain.datasets import WRAPPER_LABELS, Dataset
from connect.modules.knowledge.domain.library import (
    RELEASE_STATE_LABELS,
    Change,
    Impact,
    Item,
    OrgImpact,
    Release,
    Touch,
)
from connect.modules.knowledge.domain.passages import Hit
from connect.modules.knowledge.domain.policy_rules import (
    OPERATOR_LABELS,
    GoldenCase,
    RegressionRun,
    Requirement,
)
from connect.modules.knowledge.domain.sources import (
    ACCESS_LABELS,
    PROPOSAL_LABELS,
    REVIEW_LABELS,
    SOURCE_KINDS,
    Governance,
    HistoryLine,
    OrgSource,
    Proposal,
)
from connect.modules.knowledge.domain.terms import TermsAcceptance


class KnowledgeReleaseModel(BaseModel):
    id: UUID
    source_code: str
    version: str
    effective_from: date | None
    effective_to: date | None
    retrieved_at: datetime
    file_name: str
    sha256: str
    snapshot_kept: bool
    licence_note: str
    item_count: int
    state: str
    state_label: str
    recorded_by: str
    previous_id: UUID | None
    approved_by: str
    approved_at: datetime | None
    published_by: str
    published_at: datetime | None
    decided_note: str
    note: str

    @classmethod
    def of(cls, release: Release) -> KnowledgeReleaseModel:
        return cls(
            id=release.id,
            source_code=release.source_code,
            version=release.version,
            effective_from=release.effective_from,
            effective_to=release.effective_to,
            retrieved_at=release.retrieved_at,
            file_name=release.file_name,
            sha256=release.sha256,
            snapshot_kept=bool(release.snapshot_key),
            licence_note=release.licence_note,
            item_count=release.item_count,
            state=release.state,
            state_label=RELEASE_STATE_LABELS.get(release.state, release.state),
            recorded_by=release.recorded_by,
            previous_id=release.previous_id,
            approved_by=release.approved_by,
            approved_at=release.approved_at,
            published_by=release.published_by,
            published_at=release.published_at,
            decided_note=release.decided_note,
            note=release.note,
        )


class KnowledgeSourceModel(BaseModel):
    code: str
    name: str
    publisher: str
    kind: str
    access: str
    url: str
    licence_note: str
    cadence: str
    active: bool
    auto_check: bool
    can_load: bool
    """Whether staff load it from a file or its address (else a weekly job records it)."""
    recorded_by_job: str
    policy_text: bool
    published: KnowledgeReleaseModel | None
    pending: int
    updated_at: datetime
    updated_by: str
    owner: str = ""
    schema_note: str = ""
    """The shape of one row as the library keeps it."""
    visibility: str = ""
    original_location: str = ""
    terms_required: bool = False
    may_hold_cpt: bool = False
    terms: KnowledgeTermsModel | None = None

    @classmethod
    def of(cls, view: SourceView) -> KnowledgeSourceModel:
        return cls(
            code=view.source.code,
            name=view.source.name,
            publisher=view.source.publisher,
            kind=view.source.kind,
            access=view.source.access,
            url=view.source.url,
            licence_note=view.source.licence_note,
            cadence=view.source.cadence,
            active=view.source.active,
            auto_check=view.source.auto_check,
            can_load=bool(view.info.loader),
            recorded_by_job=view.info.recorded_by_job,
            policy_text=view.info.policy_text,
            published=KnowledgeReleaseModel.of(view.published) if view.published else None,
            pending=view.pending,
            updated_at=view.source.updated_at,
            updated_by=view.source.updated_by,
            owner=view.info.owner,
            schema_note=view.info.schema,
            visibility=view.info.visibility,
            original_location=view.info.url,
            terms_required=view.info.terms_required,
            may_hold_cpt=view.info.may_hold_cpt,
            terms=KnowledgeTermsModel.of(view.terms) if view.terms else None,
        )


class KnowledgeTermsModel(BaseModel):
    id: UUID
    source_code: str
    kind: str
    accepted_by: UUID
    accepted_by_name: str
    accepted_at: datetime
    terms_note: str
    current: bool
    withdrawn_by_name: str
    withdrawn_at: datetime | None
    withdrawn_note: str

    @classmethod
    def of(cls, a: TermsAcceptance) -> KnowledgeTermsModel:
        return cls(
            id=a.id,
            source_code=a.source_code,
            kind=a.kind,
            accepted_by=a.accepted_by,
            accepted_by_name=a.accepted_by_name,
            accepted_at=a.accepted_at,
            terms_note=a.terms_note,
            current=a.current,
            withdrawn_by_name=a.withdrawn_by_name,
            withdrawn_at=a.withdrawn_at,
            withdrawn_note=a.withdrawn_note,
        )


class KnowledgeTermsResponse(BaseModel):
    acceptances: list[KnowledgeTermsModel]
    licences: dict[str, str]


class KnowledgeTermsBody(BaseModel):
    source_code: str = Field(min_length=2, max_length=40)
    accepted_by_name: str = Field(min_length=1, max_length=200)
    note: str = Field(default="", max_length=1000)


class KnowledgeWithdrawBody(BaseModel):
    note: str = Field(min_length=1, max_length=1000)
    withdrawn_by_name: str = Field(min_length=1, max_length=200)


class KnowledgeCheckResultModel(BaseModel):
    code: str
    outcome: str
    detail: str
    release_id: UUID | None

    @classmethod
    def of(cls, r: CheckResult) -> KnowledgeCheckResultModel:
        return cls(code=r.code, outcome=r.outcome, detail=r.detail, release_id=r.release_id)


class KnowledgeCheckResponse(BaseModel):
    results: list[KnowledgeCheckResultModel]


class KnowledgeDatasetModel(BaseModel):
    code: str
    name: str
    audit_row: str
    holder: str
    where: str
    owner: str
    schema_note: str
    licence: str
    refresh: str
    original_location: str
    visibility: str
    wrapper: str
    wrapper_label: str
    score: int
    needs: str

    @classmethod
    def of(cls, d: Dataset) -> KnowledgeDatasetModel:
        return cls(
            code=d.code,
            name=d.name,
            audit_row=d.audit_row,
            holder=d.holder,
            where=d.where,
            owner=d.owner,
            schema_note=d.schema,
            licence=d.licence,
            refresh=d.refresh,
            original_location=d.original_location,
            visibility=d.visibility,
            wrapper=d.wrapper,
            wrapper_label=WRAPPER_LABELS.get(d.wrapper, d.wrapper),
            score=d.score,
            needs=d.needs,
        )


class KnowledgeDatasetsResponse(BaseModel):
    datasets: list[KnowledgeDatasetModel]


class KnowledgeBenchmarkModel(BaseModel):
    metric: str
    name: str
    unit: str
    direction: str
    from_events: str
    value: float | None
    sample_size: int | None
    period_start: date | None
    period_end: date | None

    @classmethod
    def of(cls, row: BenchmarkRow) -> KnowledgeBenchmarkModel:
        v = row.latest
        return cls(
            metric=row.metric.key,
            name=row.metric.name,
            unit=row.metric.unit,
            direction=row.metric.direction,
            from_events=row.metric.from_events,
            value=v.value if v else None,
            sample_size=v.sample_size if v else None,
            period_start=v.period_start if v else None,
            period_end=v.period_end if v else None,
        )


class KnowledgeBenchmarksResponse(BaseModel):
    benchmarks: list[KnowledgeBenchmarkModel]


class KnowledgeRelatedModel(BaseModel):
    source_code: str
    key: str
    title: str
    relation: str


class KnowledgeRelatedResponse(BaseModel):
    related: list[KnowledgeRelatedModel]


class KnowledgeSourcesResponse(BaseModel):
    sources: list[KnowledgeSourceModel]


class KnowledgeReleasesResponse(BaseModel):
    releases: list[KnowledgeReleaseModel]
    total: int


class KnowledgeRuleHitModel(BaseModel):
    rule_set_id: UUID
    name: str
    kind: str
    why: str


class KnowledgeTouchModel(BaseModel):
    ref: str
    name: str
    why: str

    @classmethod
    def of(cls, t: Touch) -> KnowledgeTouchModel:
        return cls(ref=t.ref, name=t.name, why=t.why)


class KnowledgeOrgImpactModel(BaseModel):
    tenant_id: UUID
    rules: list[KnowledgeRuleHitModel]
    open_orders: int
    order_ids: list[UUID]
    error: str
    order_types: list[KnowledgeTouchModel] = Field(default_factory=list[KnowledgeTouchModel])
    checks: list[KnowledgeTouchModel] = Field(default_factory=list[KnowledgeTouchModel])
    workflows: list[KnowledgeTouchModel] = Field(default_factory=list[KnowledgeTouchModel])

    @classmethod
    def of(cls, o: OrgImpact) -> KnowledgeOrgImpactModel:
        return cls(
            tenant_id=o.tenant_id,
            rules=[
                KnowledgeRuleHitModel(
                    rule_set_id=r.rule_set_id, name=r.name, kind=r.kind, why=r.why
                )
                for r in o.rules
            ],
            open_orders=o.open_orders,
            order_ids=list(o.order_ids),
            error=o.error,
            order_types=[KnowledgeTouchModel.of(t) for t in o.order_types],
            checks=[KnowledgeTouchModel.of(t) for t in o.checks],
            workflows=[KnowledgeTouchModel.of(t) for t in o.workflows],
        )


class KnowledgeImpactModel(BaseModel):
    assessed_at: datetime
    codes: list[str]
    policies: list[str]
    rules: int
    open_orders: int
    organizations: list[KnowledgeOrgImpactModel]
    order_types: int = 0
    checks: int = 0
    workflows: int = 0

    @classmethod
    def of(cls, impact: Impact) -> KnowledgeImpactModel:
        return cls(
            assessed_at=impact.assessed_at,
            codes=list(impact.codes),
            policies=list(impact.policies),
            rules=impact.rules,
            open_orders=impact.open_orders,
            organizations=[KnowledgeOrgImpactModel.of(o) for o in impact.organizations],
            order_types=impact.order_types,
            checks=impact.checks,
            workflows=impact.workflows,
        )


class KnowledgeChangeModel(BaseModel):
    id: UUID
    source_code: str
    release_id: UUID
    previous_release_id: UUID | None
    kind: str
    added: list[str]
    removed: list[str]
    changed: list[str]
    added_count: int
    removed_count: int
    changed_count: int
    state: str
    created_at: datetime
    created_by: str
    decided_by: str
    decided_at: datetime | None
    note: str
    impact: KnowledgeImpactModel | None

    @classmethod
    def of(cls, change: Change) -> KnowledgeChangeModel:
        return cls(
            id=change.id,
            source_code=change.source_code,
            release_id=change.release_id,
            previous_release_id=change.previous_release_id,
            kind=change.kind,
            added=list(change.diff.added),
            removed=list(change.diff.removed),
            changed=list(change.diff.changed),
            added_count=change.diff.added_count,
            removed_count=change.diff.removed_count,
            changed_count=change.diff.changed_count,
            state=change.state,
            created_at=change.created_at,
            created_by=change.created_by,
            decided_by=change.decided_by,
            decided_at=change.decided_at,
            note=change.note,
            impact=KnowledgeImpactModel.of(change.impact) if change.impact else None,
        )


class KnowledgeReleaseDetailModel(BaseModel):
    release: KnowledgeReleaseModel
    change: KnowledgeChangeModel | None


class KnowledgeItemModel(BaseModel):
    key: str
    title: str
    body: dict[str, Any]
    text: str
    hcpcs: list[str]
    payer: str
    jurisdiction: str
    effective_from: date | None
    effective_to: date | None

    @classmethod
    def of(cls, item: Item, *, text_limit: int = 600) -> KnowledgeItemModel:
        return cls(
            key=item.key,
            title=item.title,
            body=dict(item.body),
            text=item.text[:text_limit],
            hcpcs=list(item.hcpcs),
            payer=item.payer,
            jurisdiction=item.jurisdiction,
            effective_from=item.effective_from,
            effective_to=item.effective_to,
        )


class KnowledgeItemsResponse(BaseModel):
    items: list[KnowledgeItemModel]
    total: int
    release: KnowledgeReleaseModel | None


class KnowledgeHitModel(BaseModel):
    key: str
    scope: str
    origin_id: UUID
    item_key: str
    title: str
    text: str
    citation: str
    hcpcs: list[str]
    payer: str
    jurisdiction: str
    effective_from: date | None
    effective_to: date | None
    score: float
    keyword_rank: int | None
    vector_rank: int | None
    plan: str = ""

    @classmethod
    def of(cls, hit: Hit) -> KnowledgeHitModel:
        p = hit.passage
        return cls(
            key=p.key,
            scope=p.scope,
            origin_id=p.origin_id,
            item_key=p.item_key,
            title=p.title,
            text=p.text,
            citation=p.citation,
            hcpcs=list(p.hcpcs),
            payer=p.payer,
            jurisdiction=p.jurisdiction,
            effective_from=p.effective_from,
            effective_to=p.effective_to,
            score=round(hit.score, 6),
            keyword_rank=hit.keyword_rank,
            vector_rank=hit.vector_rank,
            plan=p.plan,
        )


class KnowledgeSearchResponse(BaseModel):
    hits: list[KnowledgeHitModel]
    vectors: bool
    ranker: str


# ---- staff bodies ----------------------------------------------------------------------


class KnowledgeSourceBody(BaseModel):
    url: str = Field(default="", max_length=2000)
    active: bool = True
    auto_check: bool = False


class KnowledgeUploadBody(BaseModel):
    file_name: str = Field(min_length=1, max_length=300)
    data: str = Field(min_length=1)
    """The file, base64. Bigger files are read from the source's address or by
    `python -m connect.hosts.scheduler.knowledge load`."""
    version: str = Field(default="", max_length=100)
    effective_from: date | None = None
    note: str = Field(default="", max_length=1000)


class KnowledgeFetchBody(BaseModel):
    version: str = Field(default="", max_length=100)
    effective_from: date | None = None
    note: str = Field(default="", max_length=1000)


class KnowledgeDecisionBody(BaseModel):
    note: str = Field(default="", max_length=1000)


class KnowledgePublishBody(BaseModel):
    effective_from: date | None = None
    note: str = Field(default="", max_length=1000)


class KnowledgeRollbackBody(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


# ---- the organization ------------------------------------------------------------------


class KnowledgeUpdateModel(BaseModel):
    change_id: UUID
    source_code: str
    source_name: str
    release_id: UUID
    kind: str
    added_count: int
    removed_count: int
    changed_count: int
    at: datetime
    read: bool


class KnowledgeUpdatesResponse(BaseModel):
    updates: list[KnowledgeUpdateModel]
    total: int
    unread: int


class KnowledgeOrgSourceModel(BaseModel):
    id: UUID
    title: str
    kind: str
    kind_label: str
    review_status: str
    review_label: str
    version: int
    owner_user_id: UUID | None
    owner_name: str
    scope: dict[str, list[str]]
    effective_from: date | None
    effective_to: date | None
    next_review_on: date | None
    document_id: UUID | None
    text: str
    reviewed_by: UUID | None
    reviewed_at: datetime | None
    note: str
    created_at: datetime
    updated_at: datetime
    governance: KnowledgeGovernanceModel = Field(default_factory=lambda: KnowledgeGovernanceModel())
    access_label: str = ""

    @classmethod
    def of(cls, source: OrgSource, *, with_text: bool = True) -> KnowledgeOrgSourceModel:
        return cls(
            id=source.id,
            title=source.title,
            kind=source.kind,
            kind_label=SOURCE_KINDS.get(source.kind, source.kind),
            review_status=source.review_status,
            review_label=REVIEW_LABELS.get(source.review_status, source.review_status),
            version=source.version,
            owner_user_id=source.owner_user_id,
            owner_name=source.owner_name,
            scope={k: list(v) for k, v in source.scope.items()},
            effective_from=source.effective_from,
            effective_to=source.effective_to,
            next_review_on=source.next_review_on,
            document_id=source.document_id,
            text=source.text if with_text else source.text[:300],
            reviewed_by=source.reviewed_by,
            reviewed_at=source.reviewed_at,
            note=source.note,
            created_at=source.created_at,
            updated_at=source.updated_at,
            governance=KnowledgeGovernanceModel.of(source.governance),
            access_label=ACCESS_LABELS.get(
                source.governance.access_state, source.governance.access_state
            ),
        )


class KnowledgeGovernanceModel(BaseModel):
    """Where the original lives, its licence, the shape of its rows, how often it changes,
    who may see it (`user:<id>` or `role:<key>`; empty: everyone with knowledge access) and
    whether it can be read."""

    original_location: str = Field(default="", max_length=2000)
    licence: str = Field(default="", max_length=500)
    dataset_schema: str = Field(default="", max_length=2000)
    refresh_cadence: str = Field(default="", max_length=100)
    visible_to: list[str] = Field(default_factory=list[str], max_length=50)
    access_state: Literal["accessible", "inaccessible"] = "accessible"
    access_note: str = Field(default="", max_length=1000)

    @classmethod
    def of(cls, g: Governance) -> KnowledgeGovernanceModel:
        return cls(
            original_location=g.original_location,
            licence=g.licence,
            dataset_schema=g.dataset_schema,
            refresh_cadence=g.refresh_cadence,
            visible_to=list(g.visible_to),
            access_state=g.access_state,
            access_note=g.access_note,
        )

    def domain(self) -> Governance:
        return Governance(
            original_location=self.original_location,
            licence=self.licence,
            dataset_schema=self.dataset_schema,
            refresh_cadence=self.refresh_cadence,
            visible_to=tuple(self.visible_to),
            access_state=self.access_state,
            access_note=self.access_note,
        )


class KnowledgeAccessBody(BaseModel):
    access_state: Literal["accessible", "inaccessible"]
    note: str = Field(default="", max_length=1000)


class KnowledgeSourceImpactModel(BaseModel):
    source_id: UUID
    impact: KnowledgeOrgImpactModel


class KnowledgeOrgSourcesResponse(BaseModel):
    sources: list[KnowledgeOrgSourceModel]
    total: int
    kinds: dict[str, str]
    statuses: dict[str, str]


class KnowledgeOrgSourceBody(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    kind: str = Field(max_length=20)
    owner_user_id: UUID | None = None
    owner_name: str = Field(default="", max_length=200)
    scope: dict[str, list[str]] = Field(default_factory=dict[str, list[str]])
    effective_from: date | None = None
    effective_to: date | None = None
    next_review_on: date | None = None
    document_id: UUID | None = None
    text: str = Field(default="", max_length=400_000)
    note: str = Field(default="", max_length=1000)
    governance: KnowledgeGovernanceModel | None = None


class KnowledgeReviewBody(BaseModel):
    note: str = Field(default="", max_length=1000)


class KnowledgeHistoryLineModel(BaseModel):
    at: datetime
    by: UUID
    action: str
    version: int
    note: str

    @classmethod
    def of(cls, line: HistoryLine) -> KnowledgeHistoryLineModel:
        return cls(at=line.at, by=line.by, action=line.action, version=line.version, note=line.note)


class KnowledgeHistoryResponse(BaseModel):
    lines: list[KnowledgeHistoryLineModel]


class KnowledgeRequirementModel(BaseModel):
    key: str = Field(default="", max_length=60)
    label: str = Field(max_length=300)
    fact: str = Field(max_length=60)
    operator: str = Field(max_length=20)
    operator_label: str = ""
    value: str | float | list[str] | None = None
    quote: str = Field(max_length=2000)
    severity: Literal["block", "review"] = "block"

    @classmethod
    def of(cls, item: Requirement) -> KnowledgeRequirementModel:
        value: str | float | list[str] | None = (
            list(item.value) if isinstance(item.value, tuple) else item.value
        )
        return cls(
            key=item.key,
            label=item.label,
            fact=item.fact,
            operator=item.operator,
            operator_label=OPERATOR_LABELS.get(item.operator, item.operator),
            value=value,
            quote=item.quote,
            severity=item.severity,
        )

    def raw(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "fact": self.fact,
            "operator": self.operator,
            "value": self.value,
            "quote": self.quote,
            "severity": self.severity,
        }


class KnowledgeCaseResultModel(BaseModel):
    case_id: UUID
    name: str
    expected: str
    got: str
    matched: bool
    outcomes: dict[str, str]


class KnowledgeRegressionModel(BaseModel):
    ran_at: datetime
    passed: bool
    mismatches: int
    results: list[KnowledgeCaseResultModel]

    @classmethod
    def of(cls, run: RegressionRun) -> KnowledgeRegressionModel:
        return cls(
            ran_at=run.ran_at,
            passed=run.passed,
            mismatches=run.mismatches,
            results=[
                KnowledgeCaseResultModel(
                    case_id=r.case_id,
                    name=r.name,
                    expected=r.expected,
                    got=r.got,
                    matched=r.matched,
                    outcomes=dict(r.outcomes),
                )
                for r in run.results
            ],
        )


class KnowledgeProposalModel(BaseModel):
    id: UUID
    name: str
    origin_kind: str
    origin_ref: str
    origin_title: str
    origin_version: str
    scope: dict[str, str]
    requirements: list[KnowledgeRequirementModel]
    dropped: list[str]
    state: str
    state_label: str
    reader: str
    regression: KnowledgeRegressionModel | None
    rule_set_id: UUID | None
    created_at: datetime
    updated_at: datetime
    submitted_at: datetime | None

    @classmethod
    def of(cls, proposal: Proposal) -> KnowledgeProposalModel:
        return cls(
            id=proposal.id,
            name=proposal.name,
            origin_kind=proposal.origin.kind,
            origin_ref=proposal.origin.ref,
            origin_title=proposal.origin.title,
            origin_version=proposal.origin.version,
            scope=dict(proposal.scope),
            requirements=[KnowledgeRequirementModel.of(r) for r in proposal.requirements],
            dropped=list(proposal.dropped),
            state=proposal.state,
            state_label=PROPOSAL_LABELS.get(proposal.state, proposal.state),
            reader=proposal.reader,
            regression=KnowledgeRegressionModel.of(proposal.regression)
            if proposal.regression
            else None,
            rule_set_id=proposal.rule_set_id,
            created_at=proposal.created_at,
            updated_at=proposal.updated_at,
            submitted_at=proposal.submitted_at,
        )


class KnowledgeProposalsResponse(BaseModel):
    proposals: list[KnowledgeProposalModel]
    total: int


class KnowledgeProposeBody(BaseModel):
    origin: Literal["library", "organization"]
    source_id: UUID | None = None
    release_id: UUID | None = None
    item_key: str = Field(default="", max_length=200)
    scope: dict[str, str] = Field(default_factory=dict[str, str])


class KnowledgeDraftOtherBody(BaseModel):
    """Wave 3: what to draft from an approved policy for another kind."""

    what: Literal["routing", "custom"]
    """routing: rows of the claim routing matrix; custom: custom checks."""
    source_id: UUID | None = None
    release_id: UUID | None = None
    item_key: str = Field(default="", max_length=200)
    scope: dict[str, str] = Field(default_factory=dict[str, str])


class KnowledgeDraftOtherModel(BaseModel):
    what: str
    rule_set_ids: list[UUID]
    """The drafts kept in rules, for the organization's approver."""
    kept: int
    dropped: list[str]
    drafter: str


class KnowledgeReviseBody(BaseModel):
    requirements: list[KnowledgeRequirementModel] = Field(min_length=1, max_length=60)
    scope: dict[str, str] = Field(default_factory=dict[str, str])
    name: str = Field(default="", max_length=200)


class KnowledgeGoldenCaseModel(BaseModel):
    id: UUID
    name: str
    facts: dict[str, str | int | float | bool | None]
    expected: str
    hcpcs: str
    payer: str
    active: bool
    note: str
    created_at: datetime

    @classmethod
    def of(cls, case: GoldenCase) -> KnowledgeGoldenCaseModel:
        return cls(
            id=case.id,
            name=case.name,
            facts=dict(case.facts),  # type: ignore[arg-type]
            expected=case.expected,
            hcpcs=case.hcpcs,
            payer=case.payer,
            active=case.active,
            note=case.note,
            created_at=case.created_at,
        )


class KnowledgeGoldenCasesResponse(BaseModel):
    cases: list[KnowledgeGoldenCaseModel]


class KnowledgeGoldenCaseBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    facts: dict[str, str | int | float | bool | None] = Field(
        default_factory=dict[str, str | int | float | bool | None]
    )
    expected: Literal["pass", "fail", "review"]
    hcpcs: str = Field(default="", max_length=5)
    payer: str = Field(default="", max_length=100)
    active: bool = True
    note: str = Field(default="", max_length=500)
