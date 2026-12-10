"""The check catalog over HTTP: the 140 checks with what the organization uses for each, the
Check Studio's changes (switch, severity, scope, clone, restore defaults), the safety
switches with their preview, the starter pack's review, custom checks from building
blocks, and for one order its seven-stage map and its effective configuration.

Looking needs `rules.see`; Studio changes and custom check drafts need `rules.change`; the
safety switches and the starter pack's review need `rules.approve`, the organization's
approver. An order's stage map needs `orders.see`. Every route names the organization in
the path and the signed-in person must belong to it.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.rules.api.dependencies import StudioClient, get_studio
from connect.modules.rules.api.permissions import APPROVE, CHANGE, SEE
from connect.modules.rules.api.routes import RulesRuleSetModel
from connect.modules.rules.application.checks import (
    CatalogRow,
    Effective,
    Simulation,
    StudioResult,
    SwitchPreview,
)
from connect.modules.rules.domain.catalog import (
    BY_KEY,
    CLASS_LABEL,
    IMPL_LABEL,
    PROCESS_FACTS,
    STAGE_NAMES,
    check_of,
    class_of,
    needs_expert_review,
    stage_of,
)
from connect.modules.rules.domain.custom import (
    BLOCK_LABEL,
    CALC_OPS,
    COMPARE_OPS,
    COUNT_LABEL,
    DATE_OPS,
    DOCUMENT_KINDS,
    FIELDS,
    JOIN_OPS,
    MATCH_OPS,
    RUNS_ON,
    CustomResult,
)
from connect.modules.rules.domain.dependencies import dependencies_of
from connect.modules.rules.domain.effective import EffectiveCheck, RuleApplies, SetRef, Was
from connect.modules.rules.domain.results import result_of
from connect.modules.rules.domain.stages import STAGE_STATE_LABEL, StageMap
from connect.modules.rules.domain.studio import Scope, StudioLine, Switches, clean_scope
from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import ORDERS_SEE, Level

router = APIRouter(prefix="/tenants/{tenant_id}/rules/checks", tags=["rules"])

Studio = Annotated[StudioClient, Depends(get_studio)]
ORDER_SEE = needs(ORDERS_SEE, Level.READ)


class ChecksImplModel(BaseModel):
    kind: str
    key: str
    label: str
    """What carries it out, in words: an order check, a claim check, built in, not yet."""
    detail: str
    """For a process fact, what the platform does."""


class ChecksCatalogModel(BaseModel):
    key: str
    stage: int
    stage_name: str
    klass: str
    """M mandatory, R recommended, O optional."""
    class_label: str
    label: str
    description: str
    owner: str
    inputs: list[str]
    evidence: str
    depends_on: list[str]
    implemented_by: ChecksImplModel
    available: bool
    configurable: bool
    """The Studio switches it and sets its severity."""
    default_severity: str
    current: str
    """What every order (or claim) uses today."""
    locked: bool
    scoped: int
    expert_review: bool = False
    """Its starter content is a draft an expert confirms: "needs your review" (wave 3)."""

    @classmethod
    def of(cls, row: CatalogRow) -> ChecksCatalogModel:
        check = row.check
        return cls(
            key=check.key,
            stage=check.stage,
            stage_name=STAGE_NAMES[check.stage],
            klass=check.klass,
            class_label=CLASS_LABEL[check.klass],
            label=check.label,
            description=check.description,
            owner=check.owner,
            inputs=list(check.inputs),
            evidence=check.evidence,
            depends_on=list(dependencies_of(check)),
            implemented_by=ChecksImplModel(
                kind=check.impl.kind,
                key=check.impl.key,
                label=IMPL_LABEL[check.impl.kind],
                detail=PROCESS_FACTS.get(check.impl.key, "")
                if check.impl.kind == "process"
                else "",
            ),
            available=check.impl.available,
            configurable=check.impl.configurable,
            default_severity=check.default_severity,
            current=row.current,
            locked=row.locked,
            scoped=row.scoped,
            expert_review=needs_expert_review(check),
        )


class ChecksSwitchesModel(BaseModel):
    mandatory_lock: bool
    payer_adds: bool
    starter: str
    """needs_review or reviewed."""
    reviewed_by: UUID | None
    reviewed_at: datetime | None
    updated_at: datetime | None
    updated_by: UUID | None
    kept: bool
    """False: an organization made after the change, with both switches on."""

    @classmethod
    def of(cls, s: Switches) -> ChecksSwitchesModel:
        return cls(
            mandatory_lock=s.mandatory_lock,
            payer_adds=s.payer_adds,
            starter=s.starter,
            reviewed_by=s.reviewed_by,
            reviewed_at=s.reviewed_at,
            updated_at=s.updated_at,
            updated_by=s.updated_by,
            kept=s.kept,
        )


class ChecksStageModel(BaseModel):
    number: int
    name: str
    count: int


class ChecksCatalogResponse(BaseModel):
    checks: list[ChecksCatalogModel]
    switches: ChecksSwitchesModel
    stages: list[ChecksStageModel]


class ChecksScopeBody(BaseModel):
    kind: str = Field(default="all", max_length=20)
    """all, order_type, payer or hcpcs."""
    order_type: str = Field(default="", max_length=80)
    payer_id: str = Field(default="", max_length=80)
    hcpcs: str = Field(default="", max_length=10)
    status: str = Field(default="done", max_length=20)
    """The move the order check runs on; done (completing the order) by default."""


class ChecksSettingBody(BaseModel):
    scope: ChecksScopeBody = Field(default_factory=ChecksScopeBody)
    severity: str = Field(max_length=20)
    """off, information, warning or error (a claim check: off, warning or error)."""
    kinds: list[str] = Field(default_factory=list[str], max_length=40)
    note: str = Field(default="", max_length=500)


class ChecksCloneBody(BaseModel):
    source: ChecksScopeBody
    target: ChecksScopeBody


class ChecksResultModel(BaseModel):
    message: str
    rule_set_id: UUID | None
    notes: list[str] = Field(default_factory=list[str])
    """Advice on the checks this one rests on or that rest on it (wave 3)."""

    @classmethod
    def of(cls, result: StudioResult) -> ChecksResultModel:
        return cls(message=result.message, rule_set_id=result.rule_set_id, notes=list(result.notes))


class ChecksSwitchBody(BaseModel):
    mandatory_lock: bool
    payer_adds: bool


class ChecksSwitchSaveBody(BaseModel):
    mandatory_lock: bool
    payer_adds: bool
    previewed: int | None = Field(default=None, ge=0)
    """How many open orders the preview said would now stop. Needed to switch one on."""


class ChecksAffectedModel(BaseModel):
    order_id: UUID
    checks: list[str]


class ChecksPreviewModel(BaseModel):
    mandatory_lock: bool
    payer_adds: bool
    affected: list[ChecksAffectedModel]
    scanned: int
    limited: bool

    @classmethod
    def of(cls, p: SwitchPreview) -> ChecksPreviewModel:
        return cls(
            mandatory_lock=p.mandatory_lock,
            payer_adds=p.payer_adds,
            affected=[
                ChecksAffectedModel(order_id=a.order_id, checks=list(a.checks)) for a in p.affected
            ],
            scanned=p.scanned,
            limited=p.limited,
        )


class ChecksStarterChangeModel(BaseModel):
    check_key: str
    order_check: str
    severity: str


class ChecksStarterModel(BaseModel):
    state: str
    reviewed_by: UUID | None
    reviewed_at: datetime | None
    changes: list[ChecksStarterChangeModel]
    """What applying it would add to every order's completion."""


class ChecksStarterBody(BaseModel):
    apply: bool = False


class ChecksHistoryModel(BaseModel):
    at: datetime
    action: str
    check_key: str
    by_user: UUID | None
    detail: dict[str, Any]

    @classmethod
    def of(cls, line: StudioLine) -> ChecksHistoryModel:
        return cls(
            at=line.at,
            action=line.action,
            check_key=line.check_key,
            by_user=line.by_user,
            detail=dict(line.detail),
        )


class ChecksHistoryResponse(BaseModel):
    lines: list[ChecksHistoryModel]


class ChecksCustomBody(BaseModel):
    body: dict[str, Any]
    """key, label, stage, severity, description and block (see the blocks route)."""
    scope: dict[str, str] = Field(default_factory=dict[str, str], max_length=6)
    """Any of hcpcs, payer_id, order_type, plan_id, contract_id, branch_id and (GF1) the
    shared keys payer_class, patient_state, patient_county, delivery_type; none for every
    order. A shared key whose value the order does not have makes the check "needs
    review", never a pass."""


class ChecksCustomCloneBody(BaseModel):
    key: str = Field(max_length=60)
    label: str = Field(default="", max_length=200)


class ChecksFieldModel(BaseModel):
    name: str
    type: str
    label: str


class ChecksBlocksResponse(BaseModel):
    blocks: dict[str, str]
    fields: list[ChecksFieldModel]
    date_ops: list[str]
    calc_ops: list[str]
    compare_ops: list[str]
    match_ops: list[str]
    count_of: dict[str, str] = Field(default_factory=dict[str, str])
    """What a count block counts, in words (wave 2)."""
    document_kinds: list[str] = Field(default_factory=list[str])
    join_ops: list[str] = Field(default_factory=list[str])
    """How several blocks join: all (every one passes) or any (one does)."""
    runs_on: list[str] = Field(default_factory=list[str])
    """The status moves a custom check may run on; none: shown on the order only."""


class ChecksSetupCheckModel(BaseModel):
    applies: bool
    """False outside healthcare: the check is never shown or run."""
    severity: str
    """off, information, warning (the default) or error."""


class ChecksSetupCheckBody(BaseModel):
    severity: str = Field(max_length=20)


class ChecksStageViewModel(BaseModel):
    number: int
    name: str
    state: str
    state_label: str
    detail: str
    intake_stages: list[str]


class ChecksMilestoneModel(BaseModel):
    key: str
    label: str
    state: str
    """reached, partly, not_reached or unknown."""
    detail: str


class ChecksStageMapResponse(BaseModel):
    stages: list[ChecksStageViewModel]
    milestones: list[ChecksMilestoneModel]
    current: list[int]

    @classmethod
    def of(cls, m: StageMap) -> ChecksStageMapResponse:
        return cls(
            stages=[
                ChecksStageViewModel(
                    number=v.number,
                    name=v.name,
                    state=v.state,
                    state_label=STAGE_STATE_LABEL[v.state],
                    detail=v.detail,
                    intake_stages=list(v.intake_stages),
                )
                for v in m.stages
            ],
            milestones=[
                ChecksMilestoneModel(key=x.key, label=x.label, state=x.state, detail=x.detail)
                for x in m.milestones
            ],
            current=list(m.current),
        )


class ChecksWasModel(BaseModel):
    source: str
    value: str

    @classmethod
    def of(cls, w: Was) -> ChecksWasModel:
        return cls(source=w.source, value=w.value)


class ChecksEffectiveCheckModel(BaseModel):
    key: str
    label: str
    stage: int
    klass: str
    impl_kind: str
    impl_key: str
    enabled: bool
    applicable: bool
    executable: bool
    blocking: bool
    severity: str
    source: str
    overrode: list[ChecksWasModel]
    locked: bool
    why: str

    @classmethod
    def of(cls, row: EffectiveCheck) -> ChecksEffectiveCheckModel:
        return cls(
            key=row.key,
            label=row.label,
            stage=row.stage,
            klass=row.klass,
            impl_kind=row.impl_kind,
            impl_key=row.impl_key,
            enabled=row.enabled,
            applicable=row.applicable,
            executable=row.executable,
            blocking=row.blocking,
            severity=row.severity,
            source=row.source,
            overrode=[ChecksWasModel.of(w) for w in row.overrode],
            locked=row.locked,
            why=row.why,
        )


class ChecksSetRefModel(BaseModel):
    id: str
    version: int
    scope: dict[str, str]
    name: str
    effective_from: date | None
    state: str

    @classmethod
    def of(cls, r: SetRef) -> ChecksSetRefModel:
        return cls(
            id=r.id,
            version=r.version,
            scope=dict(r.scope),
            name=r.name,
            effective_from=r.effective_from,
            state=r.state,
        )


class ChecksRuleAppliesModel(BaseModel):
    owner: str
    kind: str
    label: str
    lookup: dict[str, str]
    chosen: ChecksSetRefModel | None
    overridden: list[ChecksSetRefModel]
    tied: list[ChecksSetRefModel]
    expired: list[ChecksSetRefModel]

    @classmethod
    def of(cls, a: RuleApplies) -> ChecksRuleAppliesModel:
        return cls(
            owner=a.owner,
            kind=a.kind,
            label=a.label,
            lookup=dict(a.lookup),
            chosen=ChecksSetRefModel.of(a.chosen) if a.chosen is not None else None,
            overridden=[ChecksSetRefModel.of(r) for r in a.overridden],
            tied=[ChecksSetRefModel.of(r) for r in a.tied],
            expired=[ChecksSetRefModel.of(r) for r in a.expired],
        )


class ChecksCustomResultModel(BaseModel):
    key: str
    label: str
    outcome: str
    """pass, fail or needs_review."""
    severity: str
    detail: str
    fields: list[str]
    result: str = ""
    """The shared result: pass, fail, review, not_applicable or not_run (wave 3)."""

    @classmethod
    def of(cls, r: CustomResult) -> ChecksCustomResultModel:
        return cls(
            key=r.key,
            label=r.label,
            outcome=r.outcome,
            severity=r.severity,
            detail=r.detail,
            fields=list(r.fields),
            result=result_of("custom", r.outcome),
        )


class ChecksConflictModel(BaseModel):
    kind: str
    fingerprint: str
    summary: str


class ChecksOrderScopeModel(BaseModel):
    order_type: str
    payer_id: str
    hcpcs: list[str]
    self_pay: bool
    status: str


class ChecksEffectiveResponse(BaseModel):
    scope: ChecksOrderScopeModel
    switches: ChecksSwitchesModel
    checks: list[ChecksEffectiveCheckModel]
    rules: list[ChecksRuleAppliesModel]
    custom: list[ChecksCustomResultModel]
    conflicts: list[ChecksConflictModel]
    raised: int

    @classmethod
    def of(cls, e: Effective) -> ChecksEffectiveResponse:
        return cls(
            scope=ChecksOrderScopeModel(
                order_type=e.scope.order_type,
                payer_id=e.scope.payer_id,
                hcpcs=list(e.scope.hcpcs),
                self_pay=e.scope.self_pay,
                status=e.scope.status,
            ),
            switches=ChecksSwitchesModel.of(e.switches),
            checks=[ChecksEffectiveCheckModel.of(r) for r in e.checks],
            rules=[ChecksRuleAppliesModel.of(r) for r in e.rules],
            custom=[ChecksCustomResultModel.of(r) for r in e.custom],
            conflicts=[
                ChecksConflictModel(kind=c.kind, fingerprint=c.fingerprint, summary=c.summary)
                for c in e.conflicts
            ],
            raised=e.raised,
        )


class ChecksSimulateBody(BaseModel):
    rule_set_id: UUID


class ChecksSimulationResponse(BaseModel):
    rule_set: RulesRuleSetModel
    before: ChecksRuleAppliesModel | None
    after: ChecksRuleAppliesModel | None
    custom: ChecksCustomResultModel | None
    changes: bool
    sent: int
    """Always 0: a simulation sends nothing and raises nothing."""

    @classmethod
    def of(cls, s: Simulation) -> ChecksSimulationResponse:
        return cls(
            rule_set=RulesRuleSetModel.of(s.rule_set),
            before=ChecksRuleAppliesModel.of(s.before) if s.before is not None else None,
            after=ChecksRuleAppliesModel.of(s.after) if s.after is not None else None,
            custom=ChecksCustomResultModel.of(s.custom) if s.custom is not None else None,
            changes=s.changes,
            sent=0,
        )


def _scope(body: ChecksScopeBody) -> Scope:
    return clean_scope(
        body.kind,
        order_type=body.order_type,
        payer_id=body.payer_id,
        hcpcs=body.hcpcs,
        status=body.status,
    )


@router.get("/catalog", **SEE)
async def list_check_catalog(
    client: Studio,
    text: Annotated[str, Query(max_length=100)] = "",
    stage: Annotated[str, Query(max_length=2)] = "",
    klass: Annotated[str, Query(max_length=1)] = "",
    available: bool | None = None,
) -> ChecksCatalogResponse:
    """The checks that fit the search, with what the organization uses for each today."""
    rows = await client.studio.catalog(
        client.tenant_id,
        text=text,
        stage=stage_of(stage) if stage else None,
        klass=class_of(klass) if klass else "",
        available=available,
    )
    switches = await client.studio.switches(client.tenant_id)
    counts: dict[int, int] = {}
    for check in BY_KEY.values():
        counts[check.stage] = counts.get(check.stage, 0) + 1
    return ChecksCatalogResponse(
        checks=[ChecksCatalogModel.of(r) for r in rows],
        switches=ChecksSwitchesModel.of(switches),
        stages=[
            ChecksStageModel(number=n, name=name, count=counts.get(n, 0))
            for n, name in STAGE_NAMES.items()
        ],
    )


@router.put("/catalog/{key}/setting", **CHANGE)
async def set_check_setting(key: str, body: ChecksSettingBody, client: Studio) -> ChecksResultModel:
    """Switch a check on or off, or set its severity, for every order, an order type, a
    payer (a draft for the approver) or an item code."""
    check_of(key)
    result = await client.studio.set_check(
        client.tenant_id,
        client.user_id,
        key,
        _scope(body.scope),
        body.severity,
        kinds=body.kinds,
        note=body.note,
    )
    return ChecksResultModel.of(result)


@router.post("/catalog/{key}/clone", **CHANGE)
async def clone_check_setting(key: str, body: ChecksCloneBody, client: Studio) -> ChecksResultModel:
    """Copy a check's setting from one scope to another."""
    result = await client.studio.clone(
        client.tenant_id, client.user_id, key, _scope(body.source), _scope(body.target)
    )
    return ChecksResultModel.of(result)


@router.post("/catalog/{key}/restore", **CHANGE)
async def restore_check_defaults(key: str, client: Studio) -> ChecksResultModel:
    """Back to the defaults for every order; item code choices end."""
    return ChecksResultModel.of(await client.studio.restore(client.tenant_id, client.user_id, key))


@router.get("/switches", **SEE)
async def get_check_switches(client: Studio) -> ChecksSwitchesModel:
    return ChecksSwitchesModel.of(await client.studio.switches(client.tenant_id))


@router.post("/switches/preview", **APPROVE)
async def preview_check_switches(body: ChecksSwitchBody, client: Studio) -> ChecksPreviewModel:
    """The open orders that would now stop on completion with the switches as given. Reads
    only."""
    preview = await client.studio.preview_switches(
        client.tenant_id, mandatory_lock=body.mandatory_lock, payer_adds=body.payer_adds
    )
    return ChecksPreviewModel.of(preview)


@router.put("/switches", **APPROVE)
async def save_check_switches(body: ChecksSwitchSaveBody, client: Studio) -> ChecksSwitchesModel:
    """Switch the safety changes. Switching one on needs the preview's count; the switch is
    written to the audit log."""
    saved = await client.studio.set_switches(
        client.tenant_id,
        client.user_id,
        mandatory_lock=body.mandatory_lock,
        payer_adds=body.payer_adds,
        previewed=body.previewed,
    )
    return ChecksSwitchesModel.of(saved)


@router.get("/starter-pack", **SEE)
async def get_check_starter_pack(client: Studio) -> ChecksStarterModel:
    """The platform's starter pack: needs your review until the approver reviews it."""
    switches = await client.studio.switches(client.tenant_id)
    changes = await client.studio.starter_preview(client.tenant_id)
    return ChecksStarterModel(
        state=switches.starter,
        reviewed_by=switches.reviewed_by,
        reviewed_at=switches.reviewed_at,
        changes=[
            ChecksStarterChangeModel(check_key=c, order_check=k, severity=s) for c, k, s in changes
        ],
    )


@router.post("/starter-pack/review", **APPROVE)
async def review_check_starter_pack(body: ChecksStarterBody, client: Studio) -> ChecksSwitchesModel:
    """The approver reviews the starter pack and, with `apply`, adds its recommended checks
    not chosen yet."""
    saved = await client.studio.review_starter(client.tenant_id, client.user_id, apply=body.apply)
    return ChecksSwitchesModel.of(saved)


@router.get("/history", **SEE)
async def list_check_history(
    client: Studio,
    check_key: Annotated[str, Query(max_length=80)] = "",
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> ChecksHistoryResponse:
    lines = await client.studio.history(client.tenant_id, check_key, limit)
    return ChecksHistoryResponse(lines=[ChecksHistoryModel.of(line) for line in lines])


@router.get("/custom/blocks", **SEE)
async def list_custom_check_blocks(client: Studio) -> ChecksBlocksResponse:
    """The building blocks and the fields a custom check may read."""
    del client
    return ChecksBlocksResponse(
        blocks=dict(BLOCK_LABEL),
        fields=[ChecksFieldModel(name=n, type=t, label=label) for n, (t, label) in FIELDS.items()],
        date_ops=list(DATE_OPS),
        calc_ops=list(CALC_OPS),
        compare_ops=list(COMPARE_OPS),
        match_ops=list(MATCH_OPS),
        count_of=dict(COUNT_LABEL),
        document_kinds=list(DOCUMENT_KINDS),
        join_ops=list(JOIN_OPS),
        runs_on=list(RUNS_ON),
    )


@router.get("/setup-check", **SEE)
async def get_setup_check(client: Studio) -> ChecksSetupCheckModel:
    """ "Setup missing" (Healthcare Core readiness) on orders: whether it applies to the
    organization (healthcare only) and its level."""
    applies, severity = await client.studio.setup_check(client.tenant_id)
    return ChecksSetupCheckModel(applies=applies, severity=severity)


@router.put("/setup-check", **CHANGE)
async def set_setup_check(body: ChecksSetupCheckBody, client: Studio) -> ChecksSetupCheckModel:
    """Set the level of "setup missing" for every order. Refused outside healthcare."""
    await client.studio.set_setup_check(client.tenant_id, client.user_id, body.severity)
    applies, severity = await client.studio.setup_check(client.tenant_id)
    return ChecksSetupCheckModel(applies=applies, severity=severity)


@router.post("/custom", **CHANGE)
async def add_custom_check(body: ChecksCustomBody, client: Studio) -> RulesRuleSetModel:
    """A custom check as a draft: it applies once the approver approves it."""
    made = await client.studio.draft_custom(client.tenant_id, client.user_id, body.body, body.scope)
    return RulesRuleSetModel.of(made)


@router.post("/custom/{rule_set_id}/clone", **CHANGE)
async def clone_custom_check(
    rule_set_id: UUID, body: ChecksCustomCloneBody, client: Studio
) -> RulesRuleSetModel:
    made = await client.studio.clone_custom(
        client.tenant_id, client.user_id, rule_set_id, body.key, body.label
    )
    return RulesRuleSetModel.of(made)


@router.get("/orders/{order_id}/stages", **ORDER_SEE)
async def get_order_stage_map(order_id: UUID, client: Studio) -> ChecksStageMapResponse:
    """The order's seven stages and four milestones, from today's facts. Read only."""
    return ChecksStageMapResponse.of(await client.studio.stages(client.tenant_id, order_id))


@router.get("/orders/{order_id}/effective", **SEE)
async def get_order_effective_configuration(
    order_id: UUID, client: Studio
) -> ChecksEffectiveResponse:
    """Every check and rule that applies to the order, its source and what it overrode.
    A conflict is raised once as a 'Needs you' item on the order for the approver."""
    return ChecksEffectiveResponse.of(await client.studio.effective(client.tenant_id, order_id))


@router.post("/orders/{order_id}/simulate", **SEE)
async def simulate_rule_set_on_order(
    order_id: UUID, body: ChecksSimulateBody, client: Studio
) -> ChecksSimulationResponse:
    """What a draft rule set would change for the order if approved today. Writes, raises
    and sends nothing."""
    found = await client.studio.simulate(client.tenant_id, order_id, body.rule_set_id)
    return ChecksSimulationResponse.of(found)
