"""The check engine's wave 3 routes (master prompt v4, sections 4B, 5 and 7B): the shared
result vocabulary, a check's full definition, product line templates, select all eligible,
the impact of a setting change, a custom check written from words, what applies to an order
type and a payer, an order's check runs and policy checks, re-evaluation of open orders, and
monitoring.

Looking needs `rules.see`; anything that writes a draft, a setting, a run or a job needs
`rules.change`. Nothing here approves, moves an order or changes a status.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.rules.api.check_routes import (
    ChecksEffectiveCheckModel,
    ChecksRuleAppliesModel,
    ChecksScopeBody,
)
from connect.modules.rules.api.dependencies import RunsClient, get_runs
from connect.modules.rules.api.permissions import CHANGE, SEE
from connect.modules.rules.api.routes import RulesConflictModel, RulesRuleSetModel
from connect.modules.rules.application.checks import BulkLine
from connect.modules.rules.application.runs import Impact, Preview
from connect.modules.rules.domain.catalog import check_of
from connect.modules.rules.domain.definitions import (
    Definition,
    catalog_definition,
    custom_definition,
)
from connect.modules.rules.domain.dependencies import dependencies_of, dependents_of
from connect.modules.rules.domain.effective import OrderScope
from connect.modules.rules.domain.results import ENGINE_WORDS, RESULT_LABEL, RESULTS
from connect.modules.rules.domain.runs import (
    TRIGGER_LABEL,
    CheckRun,
    CheckTrend,
    PolicyCheckResult,
    Reevaluation,
    RunLine,
)
from connect.modules.rules.domain.studio import Scope, clean_scope
from connect.modules.rules.domain.templates import TEMPLATES, Template, known_suggestions

router = APIRouter(prefix="/tenants/{tenant_id}/rules/checks", tags=["rules"])

Runs = Annotated[RunsClient, Depends(get_runs)]


# ---- models ------------------------------------------------------------------------------


class ChecksVocabularyEngineModel(BaseModel):
    engine: str
    words: dict[str, str]
    """The engine's own word, and the shared result it means."""


class ChecksVocabularyResponse(BaseModel):
    results: list[str]
    labels: dict[str, str]
    engines: list[ChecksVocabularyEngineModel]


class ChecksTriggerModel(BaseModel):
    kind: str
    value: str


class ChecksDefinitionModel(BaseModel):
    key: str
    name: str
    description: str
    stage: int
    owner: str
    inputs: list[str]
    evidence: str
    depends_on: list[str]
    dependents: list[str]
    klass: str
    output_schema: dict[str, Any]
    applicability: str
    version: str
    triggers: list[ChecksTriggerModel]
    action: str
    permissions: dict[str, str]
    timeout_seconds: int
    retry: int
    review_outcome: str
    escalation: str
    executable: bool

    @classmethod
    def of(cls, d: Definition, dependents: tuple[str, ...] = ()) -> ChecksDefinitionModel:
        return cls(
            key=d.key,
            name=d.name,
            description=d.description,
            stage=d.stage,
            owner=d.owner,
            inputs=list(d.inputs),
            evidence=d.evidence,
            depends_on=list(d.depends_on),
            dependents=list(dependents),
            klass=d.klass,
            output_schema=dict(d.output_schema),
            applicability=d.applicability,
            version=d.version,
            triggers=[ChecksTriggerModel(kind=t.kind, value=t.value) for t in d.triggers],
            action=d.action,
            permissions=dict(d.permissions),
            timeout_seconds=d.timeout_seconds,
            retry=d.retry,
            review_outcome=d.review_outcome,
            escalation=d.escalation,
            executable=d.executable,
        )


class ChecksTemplateModel(BaseModel):
    key: str
    label: str
    description: str
    codes: list[str]
    suggested: list[str]
    custom: list[dict[str, Any]]
    """Starter custom check bodies; applied, each is a draft marked "needs your review"."""

    @classmethod
    def of(cls, t: Template) -> ChecksTemplateModel:
        return cls(
            key=t.key,
            label=t.label,
            description=t.description,
            codes=list(t.codes),
            suggested=list(known_suggestions(t)),
            custom=[dict(c) for c in t.custom],
        )


class ChecksTemplatesResponse(BaseModel):
    templates: list[ChecksTemplateModel]


class ChecksTemplateBody(BaseModel):
    scope: dict[str, str] = Field(default_factory=dict[str, str], max_length=6)
    """Where the drafts apply: any of hcpcs, payer_id, order_type, plan_id, contract_id,
    branch_id; none for every order."""


class ChecksTemplateAppliedModel(BaseModel):
    template: str
    drafts: list[RulesRuleSetModel]
    suggested: list[str]


class ChecksBulkBody(BaseModel):
    keys: list[str] = Field(max_length=200)
    scope: ChecksScopeBody = Field(default_factory=ChecksScopeBody)
    severity: str = Field(max_length=20)
    note: str = Field(default="", max_length=500)


class ChecksBulkLineModel(BaseModel):
    key: str
    label: str
    done: bool
    """Eligible (on a check) or set (on a change)."""
    message: str

    @classmethod
    def of(cls, line: BulkLine) -> ChecksBulkLineModel:
        return cls(key=line.key, label=line.label, done=line.done, message=line.message)


class ChecksBulkResponse(BaseModel):
    lines: list[ChecksBulkLineModel]


class ChecksImpactBody(BaseModel):
    scope: ChecksScopeBody = Field(default_factory=ChecksScopeBody)
    severity: str = Field(max_length=20)


class ChecksImpactModel(BaseModel):
    key: str
    severity: str
    scanned: int
    limited: bool
    would_stop: list[UUID]
    would_warn: list[UUID]
    would_release: list[UUID]
    note: str
    dependency_notes: list[str]

    @classmethod
    def of(cls, i: Impact, notes: list[str]) -> ChecksImpactModel:
        return cls(
            key=i.key,
            severity=i.severity,
            scanned=i.scanned,
            limited=i.limited,
            would_stop=list(i.would_stop),
            would_warn=list(i.would_warn),
            would_release=list(i.would_release),
            note=i.note,
            dependency_notes=notes,
        )


class ChecksWordsBody(BaseModel):
    words: str = Field(max_length=2000)
    scope: dict[str, str] = Field(default_factory=dict[str, str], max_length=6)


class ChecksWordsModel(BaseModel):
    rule_set: RulesRuleSetModel | None
    """The draft kept, for the approver; none when the words did not fit the blocks."""
    body: dict[str, Any]
    problem: str
    writer: str
    """model or local."""


class ChecksWhatAppliesBody(BaseModel):
    order_type: str = Field(default="", max_length=80)
    payer_id: str = Field(default="", max_length=80)
    hcpcs: list[str] = Field(default_factory=list[str], max_length=20)
    plan_id: str = Field(default="", max_length=80)
    branch_id: str = Field(default="", max_length=80)


class ChecksWhatAppliesResponse(BaseModel):
    checks: list[ChecksEffectiveCheckModel]
    rules: list[ChecksRuleAppliesModel]
    custom: list[RulesRuleSetModel]
    policies: list[RulesRuleSetModel]
    conflicts: list[RulesConflictModel]

    @classmethod
    def of(cls, p: Preview) -> ChecksWhatAppliesResponse:
        return cls(
            checks=[ChecksEffectiveCheckModel.of(r) for r in p.checks],
            rules=[ChecksRuleAppliesModel.of(r) for r in p.rules],
            custom=[RulesRuleSetModel.of(s) for s in p.custom],
            policies=[RulesRuleSetModel.of(s) for s in p.policies],
            conflicts=[RulesConflictModel.of(c) for c in p.conflicts],
        )


class ChecksRunLineModel(BaseModel):
    key: str
    label: str
    engine: str
    result: str
    severity: str
    own: str
    detail: str

    @classmethod
    def of(cls, line: RunLine) -> ChecksRunLineModel:
        return cls(
            key=line.key,
            label=line.label,
            engine=line.engine,
            result=line.result,
            severity=line.severity,
            own=line.own,
            detail=line.detail,
        )


class ChecksPinnedSetModel(BaseModel):
    owner: str
    kind: str
    id: str
    version: int


class ChecksPinsModel(BaseModel):
    rule_sets: list[ChecksPinnedSetModel]
    settings: dict[str, str]
    fee: dict[str, str]
    route: dict[str, str]


class ChecksRunRecordModel(BaseModel):
    id: UUID
    order_id: UUID
    claim_id: UUID | None
    trigger: str
    trigger_label: str
    at: datetime
    status: str
    by_user: UUID | None
    reevaluation_id: UUID | None
    note: str
    counts: dict[str, int]
    lines: list[ChecksRunLineModel]
    pins: ChecksPinsModel

    @classmethod
    def of(cls, run: CheckRun) -> ChecksRunRecordModel:
        return cls(
            id=run.id,
            order_id=run.order_id,
            claim_id=run.claim_id,
            trigger=run.trigger,
            trigger_label=TRIGGER_LABEL[run.trigger],
            at=run.at,
            status=run.status,
            by_user=run.by_user,
            reevaluation_id=run.reevaluation_id,
            note=run.note,
            counts=run.counts,
            lines=[ChecksRunLineModel.of(line) for line in run.lines],
            pins=ChecksPinsModel(
                rule_sets=[
                    ChecksPinnedSetModel(owner=p.owner, kind=p.kind, id=p.id, version=p.version)
                    for p in run.pins.rule_sets
                ],
                settings=dict(run.pins.settings),
                fee=dict(run.pins.fee),
                route=dict(run.pins.route),
            ),
        )


class ChecksRunsResponse(BaseModel):
    runs: list[ChecksRunRecordModel]


class ChecksPolicyResultModel(BaseModel):
    rule_set_id: str
    version: int
    title: str
    verdict: str
    result: str
    failing: list[str]
    unknown: list[str]

    @classmethod
    def of(cls, p: PolicyCheckResult) -> ChecksPolicyResultModel:
        return cls(
            rule_set_id=p.rule_set_id,
            version=p.version,
            title=p.title,
            verdict=p.verdict,
            result=p.result,
            failing=list(p.failing),
            unknown=list(p.unknown),
        )


class ChecksPolicyResultsResponse(BaseModel):
    results: list[ChecksPolicyResultModel]
    """Review only: a policy check never stops a move or changes a status."""


class ChecksReevaluateBody(BaseModel):
    reason: str = Field(default="", max_length=500)
    scope: dict[str, str] = Field(default_factory=dict[str, str], max_length=6)
    """What the change touched: any of payer_id, order_type, hcpcs, plan_id, contract_id,
    branch_id. Empty: every open order."""
    rule_set_id: UUID | None = None
    """The rule set that changed: its scope is added to `scope`."""
    check_key: str = Field(default="", max_length=80)
    """Only this check's lines are listed."""


class ChecksReevaluatedOrderModel(BaseModel):
    order_id: UUID
    failing: list[str]
    blocking: list[str]
    review: list[str]


class ChecksReevaluationModel(BaseModel):
    id: UUID
    state: str
    reason: str
    scope: dict[str, str]
    started_at: datetime
    finished_at: datetime | None
    by_user: UUID | None
    rule_set_id: UUID | None
    check_key: str
    scanned: int
    limited: bool
    orders: list[ChecksReevaluatedOrderModel]
    error: str
    changed_orders: int = 0
    """Always 0: a re-evaluation reports; it never moves an order or changes a status."""

    @classmethod
    def of(cls, job: Reevaluation) -> ChecksReevaluationModel:
        return cls(
            id=job.id,
            state=job.state,
            reason=job.reason,
            scope=dict(job.scope),
            started_at=job.started_at,
            finished_at=job.finished_at,
            by_user=job.by_user,
            rule_set_id=job.rule_set_id,
            check_key=job.check_key,
            scanned=job.scanned,
            limited=job.limited,
            orders=[
                ChecksReevaluatedOrderModel(
                    order_id=o.order_id,
                    failing=list(o.failing),
                    blocking=list(o.blocking),
                    review=list(o.review),
                )
                for o in job.orders
            ],
            error=job.error,
        )


class ChecksReevaluationsResponse(BaseModel):
    jobs: list[ChecksReevaluationModel]


class ChecksTrendModel(BaseModel):
    key: str
    label: str
    counts: dict[str, int]
    runs: int
    fail_rate: float

    @classmethod
    def of(cls, t: CheckTrend) -> ChecksTrendModel:
        return cls(
            key=t.key, label=t.label, counts=dict(t.counts), runs=t.runs, fail_rate=t.fail_rate
        )


class ChecksMonitoringResponse(BaseModel):
    days: int
    runs: int
    checks: list[ChecksTrendModel]


# ---- routes ------------------------------------------------------------------------------


@router.get("/results", **SEE)
async def get_check_result_vocabulary(client: Runs) -> ChecksVocabularyResponse:
    """The one result vocabulary every engine maps to, and each engine's own words."""
    del client
    return ChecksVocabularyResponse(
        results=list(RESULTS),
        labels=dict(RESULT_LABEL),
        engines=[
            ChecksVocabularyEngineModel(engine=e, words=dict(w)) for e, w in ENGINE_WORDS.items()
        ],
    )


@router.get("/catalog/{key}/definition", **SEE)
async def get_check_definition(key: str, client: Runs) -> ChecksDefinitionModel:
    """A catalog check's full definition: output schema, applicability, version, triggers,
    action, permissions, time limit, retries and escalation."""
    del client
    check = check_of(key)
    found = replace(catalog_definition(check), depends_on=dependencies_of(check))
    return ChecksDefinitionModel.of(found, dependents_of(check.key))


@router.get("/custom/{rule_set_id}/definition", **SEE)
async def get_custom_check_definition(rule_set_id: UUID, client: Runs) -> ChecksDefinitionModel:
    found = await client.runs.custom_check(client.tenant_id, rule_set_id)
    scope = {k: v for k, v in found.scope.items() if k != "check"}
    return ChecksDefinitionModel.of(custom_definition(found.body, scope, found.version))


@router.get("/templates", **SEE)
async def list_check_templates(client: Runs) -> ChecksTemplatesResponse:
    """Templates per product line. Applied, each starter custom check is a draft marked
    "needs your review"; the suggested catalog checks are chosen by a person."""
    del client
    return ChecksTemplatesResponse(templates=[ChecksTemplateModel.of(t) for t in TEMPLATES])


@router.post("/templates/{key}/apply", **CHANGE)
async def apply_check_template(
    key: str, body: ChecksTemplateBody, client: Runs
) -> ChecksTemplateAppliedModel:
    applied = await client.studio.apply_template(client.tenant_id, client.user_id, key, body.scope)
    return ChecksTemplateAppliedModel(
        template=applied.template,
        drafts=[RulesRuleSetModel.of(d) for d in applied.drafts],
        suggested=list(applied.suggested),
    )


def _studio_scope(body: ChecksScopeBody) -> Scope:
    return clean_scope(
        body.kind,
        order_type=body.order_type,
        payer_id=body.payer_id,
        hcpcs=body.hcpcs,
        status=body.status,
    )


@router.post("/catalog/eligible", **SEE)
async def list_eligible_checks(body: ChecksBulkBody, client: Runs) -> ChecksBulkResponse:
    """For each check, whether it may be set to the severity for the scope, and why not.
    Reads only."""
    lines = await client.studio.eligible(
        client.tenant_id, body.keys, _studio_scope(body.scope), body.severity
    )
    return ChecksBulkResponse(lines=[ChecksBulkLineModel.of(line) for line in lines])


@router.put("/catalog/settings", **CHANGE)
async def set_many_check_settings(body: ChecksBulkBody, client: Runs) -> ChecksBulkResponse:
    """Set every eligible check of the list at once; the others are left and say why."""
    lines = await client.studio.set_many(
        client.tenant_id,
        client.user_id,
        body.keys,
        _studio_scope(body.scope),
        body.severity,
        note=body.note,
    )
    return ChecksBulkResponse(lines=[ChecksBulkLineModel.of(line) for line in lines])


@router.post("/catalog/{key}/impact", **SEE)
async def preview_check_impact(key: str, body: ChecksImpactBody, client: Runs) -> ChecksImpactModel:
    """What setting the check would do to the open orders it can touch, before it is made.
    Reads only."""
    found = await client.runs.impact(
        client.tenant_id, key, _studio_scope(body.scope), body.severity
    )
    notes = await client.studio.dependency_notes(client.tenant_id, key, body.severity)
    return ChecksImpactModel.of(found, notes)


@router.post("/custom/from-words", **CHANGE)
async def draft_custom_check_from_words(body: ChecksWordsBody, client: Runs) -> ChecksWordsModel:
    """A person's words as a draft custom check: checked against the building blocks and
    kept only as a draft for the approver. Nothing is run."""
    found = await client.studio.draft_from_words(
        client.tenant_id, client.user_id, body.words, body.scope, writer=client.writer
    )
    return ChecksWordsModel(
        rule_set=RulesRuleSetModel.of(found.rule_set) if found.rule_set is not None else None,
        body=dict(found.body),
        problem=found.problem,
        writer=found.writer,
    )


@router.post("/what-applies", **SEE)
async def preview_what_applies(
    body: ChecksWhatAppliesBody, client: Runs
) -> ChecksWhatAppliesResponse:
    """Every check and rule that would apply to an order of this type and payer (and item
    codes, plan, branch), before one exists. Reads only."""
    scope = OrderScope(
        order_id="",
        order_type=body.order_type.strip(),
        payer_id=body.payer_id.strip(),
        hcpcs=tuple(dict.fromkeys(c.strip().upper() for c in body.hcpcs if c.strip())),
        self_pay=not body.payer_id.strip(),
        status="open",
        plan_id="".join(body.plan_id.split()).upper(),
        branch_id=body.branch_id.strip().lower(),
    )
    return ChecksWhatAppliesResponse.of(await client.runs.what_applies(client.tenant_id, scope))


@router.get("/orders/{order_id}/runs", **SEE)
async def list_order_check_runs(
    order_id: UUID, client: Runs, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> ChecksRunsResponse:
    """The order's check runs, newest first, each with the versions it used."""
    runs = await client.runs.order_runs(client.tenant_id, order_id, limit)
    return ChecksRunsResponse(runs=[ChecksRunRecordModel.of(r) for r in runs])


@router.post("/orders/{order_id}/runs", **CHANGE)
async def run_order_checks_now(order_id: UUID, client: Runs) -> ChecksRunRecordModel:
    """Run the order's checks now and keep the run. Reads the order only."""
    run = await client.runs.run_now(client.tenant_id, client.user_id, order_id)
    return ChecksRunRecordModel.of(run)


@router.get("/orders/{order_id}/policy-checks", **SEE)
async def list_order_policy_checks(order_id: UUID, client: Runs) -> ChecksPolicyResultsResponse:
    """Approved policy checks judged on the order. Review only."""
    found = await client.runs.policy_results(client.tenant_id, order_id)
    return ChecksPolicyResultsResponse(results=[ChecksPolicyResultModel.of(p) for p in found])


@router.post("/reevaluations", **CHANGE)
async def start_reevaluation(body: ChecksReevaluateBody, client: Runs) -> ChecksReevaluationModel:
    """Re-evaluate the open orders a change can touch: the list of what fails or needs
    review now. It reports; no order moves and no status changes."""
    job = await client.runs.reevaluate(
        client.tenant_id,
        client.user_id,
        reason=body.reason,
        scope=body.scope,
        rule_set_id=body.rule_set_id,
        check_key=body.check_key.strip(),
    )
    return ChecksReevaluationModel.of(job)


@router.get("/reevaluations", **SEE)
async def list_reevaluations(
    client: Runs, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> ChecksReevaluationsResponse:
    jobs = await client.runs.reevaluations(client.tenant_id, limit)
    return ChecksReevaluationsResponse(jobs=[ChecksReevaluationModel.of(j) for j in jobs])


@router.get("/reevaluations/{job_id}", **SEE)
async def get_reevaluation(job_id: UUID, client: Runs) -> ChecksReevaluationModel:
    return ChecksReevaluationModel.of(await client.runs.reevaluation(client.tenant_id, job_id))


@router.get("/monitoring", **SEE)
async def get_check_monitoring(
    client: Runs, days: Annotated[int, Query(ge=1, le=365)] = 30
) -> ChecksMonitoringResponse:
    """Per check, how its results fell over the runs of the last days, most failing first."""
    found, count = await client.runs.monitoring(client.tenant_id, days)
    return ChecksMonitoringResponse(
        days=days, runs=count, checks=[ChecksTrendModel.of(t) for t in found]
    )
