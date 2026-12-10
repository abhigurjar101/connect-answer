"""The rule test bench over HTTP (GF4): what each kind is judged by, trying rule set versions
on golden cases and past orders, saved runs, and golden cases.

Trying needs `rules.see` and writes nothing: its transaction is always rolled back. Keeping
a run, and adding or changing a golden case, need `rules.change`. Nothing here approves a
rule set, changes an order or a case, or sends anything. Every route names the organization
in the path and the signed-in person must belong to it; a case, a run or a rule set of
another organization is answered as not found.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.rules.api.bench_dependencies import BenchClient, get_bench, get_bench_reading
from connect.modules.rules.api.permissions import CHANGE, SEE
from connect.modules.rules.application.bench import KindSupport
from connect.modules.rules.domain.bench import (
    DEFAULT_ORDERS,
    MAX_ORDERS,
    MAX_TARGETS,
    OUTCOME_LABEL,
    BenchRow,
    BenchRun,
    Judgement,
    Sources,
    TargetPin,
    UsedSet,
)
from connect.modules.rules.domain.bench_cases import GoldenCase, facts_json

router = APIRouter(prefix="/tenants/{tenant_id}/rules/bench", tags=["rules"])

Bench = Annotated[BenchClient, Depends(get_bench)]
Reading = Annotated[BenchClient, Depends(get_bench_reading)]


# ---- models ------------------------------------------------------------------------------


class RulesBenchKindModel(BaseModel):
    owner: str
    key: str
    label: str
    scope_keys: list[str]
    judged_by: str
    specific: bool
    """True: the owner judges pass or fail. False: the bench shows which version applies."""

    @classmethod
    def of(cls, found: KindSupport) -> RulesBenchKindModel:
        return cls(
            owner=found.kind.owner,
            key=found.kind.key,
            label=found.kind.label,
            scope_keys=list(found.kind.scope_keys),
            judged_by=found.judged_by,
            specific=found.specific,
        )


class RulesBenchKindsResponse(BaseModel):
    kinds: list[RulesBenchKindModel]
    outcomes: dict[str, str]
    """Each result and its words."""


class RulesBenchSourcesModel(BaseModel):
    golden: bool = True
    """The organization's golden cases (and the knowledge module's policy golden cases)."""
    orders: int = Field(default=DEFAULT_ORDERS, ge=0, le=MAX_ORDERS)
    """How many past orders, newest first. 0: none."""
    statuses: list[str] = Field(default_factory=list[str], max_length=4)
    """Only orders in these statuses (open, on_hold, done, cancelled). Empty: every one."""
    order_ids: list[str] = Field(default_factory=list[str], max_length=MAX_ORDERS)
    case_ids: list[str] = Field(default_factory=list[str], max_length=500)
    """Only these golden cases. Empty: every active one."""

    def sources(self) -> Sources:
        return Sources(
            golden=self.golden,
            orders=self.orders,
            statuses=tuple(self.statuses),
            order_ids=tuple(self.order_ids),
            case_ids=tuple(self.case_ids),
        )

    @classmethod
    def of(cls, found: Sources) -> RulesBenchSourcesModel:
        return cls(
            golden=found.golden,
            orders=found.orders,
            statuses=list(found.statuses),
            order_ids=list(found.order_ids),
            case_ids=list(found.case_ids),
        )


class RulesBenchRunBody(BaseModel):
    rule_set_ids: list[UUID] = Field(min_length=1, max_length=MAX_TARGETS)
    sources: RulesBenchSourcesModel = Field(default_factory=RulesBenchSourcesModel)
    note: str = Field(default="", max_length=1000)


class RulesBenchUsedModel(BaseModel):
    id: str
    owner: str
    kind: str
    version: int
    state: str
    scope: dict[str, str]

    @classmethod
    def of(cls, found: UsedSet) -> RulesBenchUsedModel:
        return cls(
            id=found.id,
            owner=found.owner,
            kind=found.kind,
            version=found.version,
            state=found.state,
            scope=dict(found.scope),
        )


class RulesBenchJudgementModel(BaseModel):
    outcome: str
    why: str
    evidence: list[str]
    used: list[RulesBenchUsedModel]
    own: str

    @classmethod
    def of(cls, found: Judgement) -> RulesBenchJudgementModel:
        return cls(
            outcome=found.outcome,
            why=found.why,
            evidence=list(found.evidence),
            used=[RulesBenchUsedModel.of(u) for u in found.used],
            own=found.own,
        )


class RulesBenchFitModel(BaseModel):
    matched: dict[str, str]
    """The version's scope keys the case matched, with their values."""
    unknown: list[str]
    """The version's scope keys the case does not know: never a match."""
    differs: dict[str, str]
    """By key, the version's value and the case's."""


class RulesBenchRowModel(BaseModel):
    case_ref: str
    source: str
    """golden, knowledge or order."""
    label: str
    order_id: str
    target_id: str
    owner: str
    kind: str
    version: int
    alone: RulesBenchJudgementModel
    """The version on its own."""
    before: RulesBenchJudgementModel
    """The versions live today."""
    after: RulesBenchJudgementModel
    """The versions live once this one is."""
    changed: bool
    fit: RulesBenchFitModel
    expected: str | None
    expected_met: bool | None

    @classmethod
    def of(cls, row: BenchRow) -> RulesBenchRowModel:
        return cls(
            case_ref=row.case_ref,
            source=row.source,
            label=row.label,
            order_id=row.order_id,
            target_id=row.target_id,
            owner=row.owner,
            kind=row.kind,
            version=row.version,
            alone=RulesBenchJudgementModel.of(row.alone),
            before=RulesBenchJudgementModel.of(row.before),
            after=RulesBenchJudgementModel.of(row.after),
            changed=row.changed,
            fit=RulesBenchFitModel(
                matched=dict(row.fit.matched),
                unknown=list(row.fit.unknown),
                differs=dict(row.fit.differs),
            ),
            expected=row.expected,
            expected_met=row.expected_met,
        )


class RulesBenchTargetModel(BaseModel):
    id: str
    owner: str
    kind: str
    label: str
    version: int
    state: str
    name: str
    scope: dict[str, str]
    digest: str
    """A digest of the version's rules when it was tried."""
    judged_by: str

    @classmethod
    def of(cls, found: TargetPin) -> RulesBenchTargetModel:
        return cls(
            id=found.id,
            owner=found.owner,
            kind=found.kind,
            label=found.label,
            version=found.version,
            state=found.state,
            name=found.name,
            scope=dict(found.scope),
            digest=found.digest,
            judged_by=found.judged_by,
        )


class RulesBenchTotalsModel(BaseModel):
    cases: int
    rows: int
    changed: int
    after: dict[str, int]
    expected_met: int
    expected_missed: int


class RulesBenchRunModel(BaseModel):
    id: UUID
    at: datetime
    saved: bool
    by_user: UUID | None
    note: str
    targets: list[RulesBenchTargetModel]
    sources: RulesBenchSourcesModel
    totals: RulesBenchTotalsModel
    notes: list[str]
    rows: list[RulesBenchRowModel]

    @classmethod
    def of(cls, run: BenchRun) -> RulesBenchRunModel:
        totals = run.totals
        return cls(
            id=run.id,
            at=run.at,
            saved=run.saved,
            by_user=run.by_user,
            note=run.note,
            targets=[RulesBenchTargetModel.of(t) for t in run.targets],
            sources=RulesBenchSourcesModel.of(run.sources),
            totals=RulesBenchTotalsModel(
                cases=totals.cases,
                rows=totals.rows,
                changed=totals.changed,
                after=dict(totals.after),
                expected_met=totals.expected_met,
                expected_missed=totals.expected_missed,
            ),
            notes=list(run.notes),
            rows=[RulesBenchRowModel.of(r) for r in run.rows],
        )


class RulesBenchRunsResponse(BaseModel):
    runs: list[RulesBenchRunModel]
    """Newest first, without their rows."""


class RulesBenchCaseModel(BaseModel):
    id: UUID
    name: str
    note: str
    kinds: list[str]
    facts: dict[str, Any]
    expected: dict[str, str]
    origin: str
    """invented (typed by a person) or order (made from a past order)."""
    source_order_id: UUID | None
    active: bool
    created_at: datetime
    created_by: UUID | None
    updated_at: datetime
    updated_by: UUID | None

    @classmethod
    def of(cls, case: GoldenCase) -> RulesBenchCaseModel:
        return cls(
            id=case.id,
            name=case.name,
            note=case.note,
            kinds=list(case.kinds),
            facts=facts_json(case.facts),
            expected=dict(case.expected),
            origin=case.origin,
            source_order_id=case.source_order_id,
            active=case.active,
            created_at=case.created_at,
            created_by=case.created_by,
            updated_at=case.updated_at,
            updated_by=case.updated_by,
        )


class RulesBenchCasesResponse(BaseModel):
    cases: list[RulesBenchCaseModel]


class RulesBenchCaseBody(BaseModel):
    name: str = Field(max_length=200)
    facts: dict[str, Any] = Field(default_factory=dict[str, Any])
    """scope, items, values, documents, read and readings: structured facts only. A field
    that names a person takes a token such as name-1."""
    expected: dict[str, str] = Field(default_factory=dict[str, str])
    """By kind (owner/kind, or * for every kind): pass, fail, review, not_applicable,
    applies or not_run."""
    kinds: list[str] = Field(default_factory=list[str], max_length=30)
    note: str = Field(default="", max_length=1000)


class RulesBenchCaseChangeBody(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    facts: dict[str, Any] | None = None
    expected: dict[str, str] | None = None
    kinds: list[str] | None = Field(default=None, max_length=30)
    note: str | None = Field(default=None, max_length=1000)
    active: bool | None = None


class RulesBenchCaseFromOrderBody(BaseModel):
    order_id: UUID
    rule_set_ids: list[UUID] = Field(min_length=1, max_length=MAX_TARGETS)
    """The rule sets the case is for: only the facts they read are kept."""
    name: str = Field(max_length=200)
    expected: dict[str, str] = Field(default_factory=dict[str, str])
    note: str = Field(default="", max_length=1000)


# ---- routes ------------------------------------------------------------------------------


@router.get("/kinds", **SEE)
async def list_bench_kinds(client: Reading) -> RulesBenchKindsResponse:
    """Every kind of rule set, and what judges it on the bench."""
    return RulesBenchKindsResponse(
        kinds=[RulesBenchKindModel.of(k) for k in client.bench.kinds()],
        outcomes=dict(OUTCOME_LABEL),
    )


@router.post("/try", **SEE)
async def try_rule_sets(body: RulesBenchRunBody, client: Reading) -> RulesBenchRunModel:
    """Each version tried on the golden cases and past orders: alone, with the versions live
    today, and with it live. Writes nothing."""
    run = await client.bench.run(
        client.tenant_id,
        client.user_id,
        body.rule_set_ids,
        body.sources.sources(),
        note=body.note,
    )
    return RulesBenchRunModel.of(run)


@router.post("/runs", **CHANGE)
async def run_and_keep(body: RulesBenchRunBody, client: Bench) -> RulesBenchRunModel:
    """As `try`, and the run is kept, pinned to the versions it tried, for regression
    history. Only the run's record is written."""
    run = await client.bench.run(
        client.tenant_id,
        client.user_id,
        body.rule_set_ids,
        body.sources.sources(),
        save=True,
        note=body.note,
    )
    return RulesBenchRunModel.of(run)


@router.get("/runs", **SEE)
async def list_bench_runs(
    client: Reading, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> RulesBenchRunsResponse:
    return RulesBenchRunsResponse(
        runs=[RulesBenchRunModel.of(r) for r in await client.bench.runs(client.tenant_id, limit)]
    )


@router.get("/runs/{run_id}", **SEE)
async def get_bench_run(run_id: UUID, client: Reading) -> RulesBenchRunModel:
    return RulesBenchRunModel.of(await client.bench.saved_run(client.tenant_id, run_id))


@router.get("/cases", **SEE)
async def list_bench_cases(client: Reading, active_only: bool = False) -> RulesBenchCasesResponse:
    found = await client.bench.cases(client.tenant_id, active_only=active_only)
    return RulesBenchCasesResponse(cases=[RulesBenchCaseModel.of(c) for c in found])


@router.post("/cases", **CHANGE)
async def add_bench_case(body: RulesBenchCaseBody, client: Bench) -> RulesBenchCaseModel:
    """A golden case typed by a person: an invented or approved test order."""
    made = await client.bench.add_case(
        client.tenant_id,
        client.user_id,
        name=body.name,
        facts=body.facts,
        expected=body.expected,
        kinds=body.kinds,
        note=body.note,
    )
    return RulesBenchCaseModel.of(made)


@router.post("/cases/from-order", **CHANGE)
async def add_bench_case_from_order(
    body: RulesBenchCaseFromOrderBody, client: Bench
) -> RulesBenchCaseModel:
    """A golden case from a past order: only the facts the chosen rule sets read, names and
    identifiers as tokens, dates moved, no free text. The order is not changed."""
    made = await client.bench.case_from_order(
        client.tenant_id,
        client.user_id,
        body.order_id,
        body.rule_set_ids,
        name=body.name,
        expected=body.expected,
        note=body.note,
    )
    return RulesBenchCaseModel.of(made)


@router.get("/cases/{case_id}", **SEE)
async def get_bench_case(case_id: UUID, client: Reading) -> RulesBenchCaseModel:
    return RulesBenchCaseModel.of(await client.bench.case(client.tenant_id, case_id))


@router.put("/cases/{case_id}", **CHANGE)
async def change_bench_case(
    case_id: UUID, body: RulesBenchCaseChangeBody, client: Bench
) -> RulesBenchCaseModel:
    """Only the parts sent change. Switching a case off keeps it; nothing is deleted."""
    change = body.model_dump(exclude_none=True)
    return RulesBenchCaseModel.of(
        await client.bench.change_case(client.tenant_id, client.user_id, case_id, change)
    )
