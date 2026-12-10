"""Intake's quality and sales opportunities over HTTP:
`/tenants/{id}/intake/quality/...` and `/tenants/{id}/intake/sales-opportunities/...`.

Accuracy per field, suggestions from corrections and the reader hints a person approved,
anonymised test cases, audits of orders done at Automatic, each team member's audited
accuracy, the Shadow comparison, the weekly summaries, and the sales opportunities. Every
change here is a person's click; nothing approves itself.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.intake.api.dependencies import (
    ClientIntake,
    get_client_intake,
    get_paid_intake,
)
from connect.modules.intake.api.permissions import (
    CHANGE_ORDERS,
    CHANGE_REPORTS,
    CHANGE_REVIEW,
    CHANGE_SETTINGS,
    SEE_REPORTS,
    SEE_REVIEW,
    SEE_SETTINGS,
)
from connect.modules.intake.application.quality import (
    AuditView,
    OpportunityDesk,
    QualityDesk,
    WeekSummary,
)
from connect.modules.intake.domain.opportunities import FAMILIES, VERIFIED_LABEL
from connect.modules.intake.domain.oversight import (
    MEMBER_NAME,
    MIN_AUDITED,
    READY_FOR_AUTOMATIC,
    READY_FOR_SUGGEST,
)
from connect.modules.intake.domain.quality import (
    DEFINITIONS,
    Accuracy,
    LearningItem,
    QualitySettings,
)
from connect.platform.common.errors import ServiceUnavailableError, ValidationError

router = APIRouter(prefix="/tenants/{tenant_id}/intake", tags=["intake"])

Viewer = Annotated[ClientIntake, Depends(get_client_intake)]
Client = Annotated[ClientIntake, Depends(get_paid_intake)]


def _quality(client: ClientIntake) -> QualityDesk:
    if client.quality is None:
        raise ServiceUnavailableError("quality is not set up here")
    return client.quality


def _sales(client: ClientIntake) -> OpportunityDesk:
    if client.opportunities is None:
        raise ServiceUnavailableError("sales opportunities are not set up here")
    return client.opportunities


# ---- accuracy ------------------------------------------------------------------------


class AccuracyRowModel(BaseModel):
    key: str
    label: str
    checked: int
    right: int
    wrong: int
    percent: float | None

    @classmethod
    def of(cls, row: Accuracy) -> AccuracyRowModel:
        return cls(
            key=row.key,
            label=row.label,
            checked=row.checked,
            right=row.right,
            wrong=row.wrong,
            percent=row.percent,
        )


class DefinitionModel(BaseModel):
    term: str
    meaning: str


class AccuracyResponse(BaseModel):
    since: datetime
    until: datetime
    overall: AccuracyRowModel
    by_field: list[AccuracyRowModel]
    by_document: list[AccuracyRowModel]
    by_method: list[AccuracyRowModel]
    by_level: list[AccuracyRowModel]
    by_source: list[AccuracyRowModel]
    definitions: list[DefinitionModel]


def _day(value: str, default: date) -> date:
    if not value:
        return default
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValidationError(f"{value} is not a date like 2026-11-01") from None


@router.get("/quality/accuracy", **SEE_REPORTS)
async def get_intake_accuracy(client: Viewer, since: str = "", until: str = "") -> AccuracyResponse:
    """Accuracy from every field a person checked, from `since` to `until` (both days
    included). The last 30 days by default."""
    today = datetime.now(UTC).date()
    last = _day(until, today)
    first = _day(since, last - timedelta(days=29))
    report = await _quality(client).accuracy(
        client.tenant_id,
        datetime.combine(first, time.min, UTC),
        datetime.combine(last + timedelta(days=1), time.min, UTC),
    )
    return AccuracyResponse(
        since=report.since,
        until=report.until,
        overall=AccuracyRowModel.of(report.overall),
        by_field=[AccuracyRowModel.of(row) for row in report.by_field],
        by_document=[AccuracyRowModel.of(row) for row in report.by_document],
        by_method=[AccuracyRowModel.of(row) for row in report.by_method],
        by_level=[AccuracyRowModel.of(row) for row in report.by_level],
        by_source=[AccuracyRowModel.of(row) for row in report.by_source],
        definitions=[DefinitionModel(term=term, meaning=text) for term, text in DEFINITIONS],
    )


# ---- settings ------------------------------------------------------------------------


class FamilyModel(BaseModel):
    key: str
    name: str
    policy_id: str
    policy_title: str
    diagnoses: list[str]
    codes: list[str]


class QualitySettingsModel(BaseModel):
    audit_percent: float = Field(ge=0, le=100)
    audit_floor: int = Field(ge=50, le=100)
    learn_after: int = Field(ge=2, le=50)
    families_off: list[str] = []


class QualitySettingsResponse(QualitySettingsModel):
    families: list[FamilyModel]
    min_audited: int


def _settings_response(settings: QualitySettings) -> QualitySettingsResponse:
    return QualitySettingsResponse(
        audit_percent=settings.audit_percent,
        audit_floor=settings.audit_floor,
        learn_after=settings.learn_after,
        families_off=list(settings.families_off),
        families=[
            FamilyModel(
                key=family.key,
                name=family.name,
                policy_id=family.policy_id,
                policy_title=family.policy_title,
                diagnoses=list(family.diagnoses),
                codes=list(family.codes),
            )
            for family in FAMILIES
        ],
        min_audited=MIN_AUDITED,
    )


@router.get("/quality/settings", **SEE_SETTINGS)
async def get_intake_quality_settings(client: Viewer) -> QualitySettingsResponse:
    return _settings_response(await _quality(client).settings(client.tenant_id))


@router.put("/quality/settings", **CHANGE_SETTINGS)
async def save_intake_quality_settings(
    body: QualitySettingsModel, client: Client
) -> QualitySettingsResponse:
    saved = await _quality(client).save_settings(
        client.tenant_id,
        client.actor,
        QualitySettings(
            audit_percent=body.audit_percent,
            audit_floor=body.audit_floor,
            learn_after=body.learn_after,
            families_off=tuple(body.families_off),
        ),
    )
    return _settings_response(saved)


# ---- suggestions and reader hints ------------------------------------------------------


class SuggestionModel(BaseModel):
    key: str
    kind: str
    text: str
    field: str
    count: int
    case_ids: list[UUID]


class HintModel(BaseModel):
    id: UUID
    field: str
    sender: str
    label: str
    approved_at: datetime


class SuggestionsResponse(BaseModel):
    suggestions: list[SuggestionModel]
    hints: list[HintModel]
    learn_after: int


class KeyModel(BaseModel):
    key: str = Field(min_length=1, max_length=400)


class DismissModel(KeyModel):
    reason: str = Field(default="", max_length=500)


async def _suggestions(client: ClientIntake) -> SuggestionsResponse:
    desk = _quality(client)
    found = await desk.suggestions(client.tenant_id)
    return SuggestionsResponse(
        suggestions=[
            SuggestionModel(
                key=item.key,
                kind=item.kind,
                text=item.text,
                field=item.field,
                count=item.count,
                case_ids=list(item.cases),
            )
            for item in found
        ],
        hints=[
            HintModel(
                id=item.id,
                field=str(item.data.get("field", "")),
                sender=str(item.data.get("sender", "")),
                label=str(item.sealed.get("label", "")),
                approved_at=item.created_at,
            )
            for item in await desk.hints(client.tenant_id)
        ],
        learn_after=(await desk.settings(client.tenant_id)).learn_after,
    )


@router.get("/quality/suggestions", **SEE_REPORTS)
async def list_intake_suggestions(client: Viewer) -> SuggestionsResponse:
    return await _suggestions(client)


class ApprovedResponse(SuggestionsResponse):
    result: str


@router.post("/quality/suggestions/approve", **CHANGE_SETTINGS)
async def approve_intake_suggestion(body: KeyModel, client: Client) -> ApprovedResponse:
    done = await _quality(client).approve_suggestion(client.tenant_id, client.actor, body.key)
    return ApprovedResponse(**(await _suggestions(client)).model_dump(), result=done)


@router.post("/quality/suggestions/dismiss", **CHANGE_SETTINGS)
async def dismiss_intake_suggestion(body: DismissModel, client: Client) -> SuggestionsResponse:
    await _quality(client).dismiss_suggestion(client.tenant_id, client.actor, body.key, body.reason)
    return await _suggestions(client)


@router.post("/quality/hints/{hint_id}/remove", **CHANGE_SETTINGS)
async def remove_intake_hint(hint_id: UUID, client: Client) -> SuggestionsResponse:
    await _quality(client).remove_hint(client.tenant_id, client.actor, hint_id)
    return await _suggestions(client)


# ---- test cases ------------------------------------------------------------------------


class GoldenModel(BaseModel):
    id: UUID
    name: str
    case_id: UUID | None
    fields: int
    text_only: bool
    made_at: datetime

    @classmethod
    def of(cls, item: LearningItem) -> GoldenModel:
        return cls(
            id=item.id,
            name=str(item.data.get("name", "")),
            case_id=item.case_id,
            fields=int(item.data.get("fields", 0)),
            text_only=bool(item.data.get("text_only", True)),
            made_at=item.created_at,
        )


class GoldenRequest(BaseModel):
    case_id: UUID


class GoldenExport(BaseModel):
    cases: list[dict[str, Any]]


@router.get("/quality/golden", **SEE_REPORTS)
async def list_intake_golden(client: Viewer) -> list[GoldenModel]:
    return [GoldenModel.of(item) for item in await _quality(client).golden(client.tenant_id)]


@router.post("/quality/golden", **CHANGE_REVIEW)
async def make_intake_golden(body: GoldenRequest, client: Client) -> list[GoldenModel]:
    desk = _quality(client)
    await desk.make_golden(client.tenant_id, client.actor, body.case_id)
    return [GoldenModel.of(item) for item in await desk.golden(client.tenant_id)]


@router.post("/quality/golden/{item_id}/remove", **CHANGE_REVIEW)
async def remove_intake_golden(item_id: UUID, client: Client) -> list[GoldenModel]:
    desk = _quality(client)
    await desk.remove_golden(client.tenant_id, client.actor, item_id)
    return [GoldenModel.of(item) for item in await desk.golden(client.tenant_id)]


@router.get("/quality/golden/export", **SEE_SETTINGS)
async def export_intake_golden(client: Viewer) -> GoldenExport:
    """The anonymised test cases as the evaluation harness loads them
    (`connect.ai.evaluations.intake_golden.from_stored`). Text only."""
    return GoldenExport(
        cases=[
            dict(item.sealed.get("case", {}))
            for item in await _quality(client).golden(client.tenant_id)
        ]
    )


# ---- audits --------------------------------------------------------------------------


class AuditFieldModel(BaseModel):
    name: str
    label: str
    value: str


class AuditModel(BaseModel):
    item_id: UUID
    case_id: UUID
    number: str
    state: str
    members: list[str]
    member_names: list[str]
    fields: list[AuditFieldModel]
    activity: list[str]

    @classmethod
    def of(cls, view: AuditView) -> AuditModel:
        return cls(
            item_id=view.item_id,
            case_id=view.case_id,
            number=view.number,
            state=view.state,
            members=list(view.members),
            member_names=[MEMBER_NAME[member] for member in view.members],
            fields=[
                AuditFieldModel(name=f.name, label=f.label, value=f.value) for f in view.fields
            ],
            activity=list(view.activity),
        )


class AuditResultModel(BaseModel):
    wrong_fields: list[str] = []
    wrong_members: list[str] = []
    note: str = Field(default="", max_length=1000)


@router.get("/quality/audits/{item_id}", **SEE_REVIEW)
async def get_intake_audit(item_id: UUID, client: Viewer) -> AuditModel:
    return AuditModel.of(await _quality(client).audit(client.tenant_id, item_id))


@router.post("/quality/audits/{item_id}", **CHANGE_REVIEW)
async def record_intake_audit(item_id: UUID, body: AuditResultModel, client: Client) -> AuditModel:
    return AuditModel.of(
        await _quality(client).record_audit(
            client.tenant_id,
            client.actor,
            item_id,
            wrong_fields=body.wrong_fields,
            wrong_members=body.wrong_members,
            note=body.note,
        )
    )


class SampledResponse(BaseModel):
    raised: int


@router.post("/quality/audit-sample", **CHANGE_SETTINGS)
async def sample_intake_audits(client: Client) -> SampledResponse:
    """Draw the audit sample now, as the daily job does."""
    return SampledResponse(raised=await _quality(client).sample_audits(client.tenant_id))


class MemberAuditModel(BaseModel):
    member: str
    name: str
    level: str
    audited: int
    right: int
    percent: float | None
    warning: bool
    advice: str


class TeamAuditResponse(BaseModel):
    members: list[MemberAuditModel]
    audit_floor: int
    min_audited: int


async def _team(client: ClientIntake) -> TeamAuditResponse:
    desk = _quality(client)
    return TeamAuditResponse(
        members=[
            MemberAuditModel(
                member=item.member,
                name=item.name,
                level=item.level,
                audited=item.audited,
                right=item.right,
                percent=item.percent,
                warning=item.warning,
                advice=item.advice,
            )
            for item in await desk.team(client.tenant_id)
        ],
        audit_floor=(await desk.settings(client.tenant_id)).audit_floor,
        min_audited=MIN_AUDITED,
    )


@router.get("/quality/team", **SEE_REPORTS)
async def get_intake_team_audits(client: Viewer) -> TeamAuditResponse:
    return await _team(client)


@router.post("/quality/team/{member}/suggest", **CHANGE_SETTINGS)
async def move_intake_member_back(member: str, client: Client) -> TeamAuditResponse:
    """A person moves a team member from Automatic back to Suggest."""
    await _quality(client).move_back(client.tenant_id, client.actor, member)
    return await _team(client)


# ---- the Shadow comparison -------------------------------------------------------------


class DisagreementModel(BaseModel):
    case_id: UUID
    number: str
    what: str


class ShadowRowModel(BaseModel):
    member: str
    name: str
    stage: str
    step: str
    level: str
    compared: int
    agreed: int
    percent: float | None
    ready: str
    basis: str
    disagreements: list[DisagreementModel]


class ShadowResponse(BaseModel):
    days: int
    rows: list[ShadowRowModel]
    ready_for_suggest: str
    ready_for_automatic: str


@router.get("/quality/shadow", **SEE_REPORTS)
async def get_intake_shadow_report(client: Viewer, days: int = 90) -> ShadowResponse:
    rows = await _quality(client).shadow(client.tenant_id, days)
    return ShadowResponse(
        days=days,
        rows=[
            ShadowRowModel(
                member=row.member,
                name=row.name,
                stage=row.stage,
                step=row.step,
                level=row.level,
                compared=row.compared,
                agreed=row.agreed,
                percent=row.percent,
                ready=row.ready,
                basis=row.basis,
                disagreements=[
                    DisagreementModel(case_id=d.case_id, number=d.number, what=d.what)
                    for d in row.disagreements
                ],
            )
            for row in rows
        ],
        ready_for_suggest=(
            f"At least {READY_FOR_SUGGEST[0]} comparisons, agreeing at least "
            f"{READY_FOR_SUGGEST[1]:g}% of the time."
        ),
        ready_for_automatic=(
            f"At least {READY_FOR_AUTOMATIC[0]} comparisons, agreeing at least "
            f"{READY_FOR_AUTOMATIC[1]:g}% of the time."
        ),
    )


# ---- weekly summaries ----------------------------------------------------------------


class SummaryModel(BaseModel):
    week: str
    made_at: datetime
    data: dict[str, Any]

    @classmethod
    def of(cls, summary: WeekSummary) -> SummaryModel:
        return cls(week=summary.week, made_at=summary.created_at, data=dict(summary.data))


@router.get("/quality/summaries", **SEE_REPORTS)
async def list_intake_quality_summaries(client: Viewer) -> list[SummaryModel]:
    return [SummaryModel.of(item) for item in await _quality(client).summaries(client.tenant_id)]


@router.post("/quality/summaries", **CHANGE_REPORTS)
async def make_intake_quality_summary(client: Client) -> list[SummaryModel]:
    """Work out this week's summary now, as the weekly job does."""
    desk = _quality(client)
    await desk.summarise_week(client.tenant_id)
    return [SummaryModel.of(item) for item in await desk.summaries(client.tenant_id)]


# ---- sales opportunities ---------------------------------------------------------------


class SalesOpportunityModel(BaseModel):
    key: str
    patient_id: UUID
    patient_name: str
    case_id: UUID | None
    family: str
    family_name: str
    diagnosis: str
    codes: list[str]
    reason: str
    policy_id: str
    policy_title: str
    payer_id: str
    payer_name: str
    verified: str
    verified_label: str


class SalesOpportunitiesResponse(BaseModel):
    found: list[SalesOpportunityModel]
    patients: int
    total: int
    families: list[FamilyModel]


async def _sales_list(
    client: ClientIntake, family: str = "", diagnosis: str = "", payer: str = ""
) -> SalesOpportunitiesResponse:
    listed = await _sales(client).list(
        client.tenant_id, family=family, diagnosis=diagnosis, payer=payer
    )
    return SalesOpportunitiesResponse(
        found=[
            SalesOpportunityModel(
                key=item.key,
                patient_id=item.patient_id,
                patient_name=item.patient_name,
                case_id=item.case_id,
                family=item.family,
                family_name=item.family_name,
                diagnosis=item.diagnosis,
                codes=list(item.codes),
                reason=item.reason,
                policy_id=item.policy_id,
                policy_title=item.policy_title,
                payer_id=item.payer_id,
                payer_name=item.payer_name,
                verified=item.verified,
                verified_label=VERIFIED_LABEL[item.verified],
            )
            for item in listed.found
        ],
        patients=listed.patients,
        total=listed.total,
        families=_settings_response(QualitySettings()).families,
    )


@router.get("/sales-opportunities", **SEE_REPORTS)
async def list_intake_sales_opportunities(
    client: Viewer, family: str = "", diagnosis: str = "", payer: str = ""
) -> SalesOpportunitiesResponse:
    return await _sales_list(client, family, diagnosis, payer)


class OpportunityDismissModel(KeyModel):
    reason: str = Field(min_length=1, max_length=500)


@router.post("/sales-opportunities/dismiss", **CHANGE_REPORTS)
async def dismiss_intake_sales_opportunity(
    body: OpportunityDismissModel, client: Client
) -> SalesOpportunitiesResponse:
    await _sales(client).dismiss(client.tenant_id, client.actor, body.key, body.reason)
    return await _sales_list(client)


class StartedResponse(BaseModel):
    order_id: UUID
    number: str


@router.post("/sales-opportunities/start", **CHANGE_ORDERS)
async def start_intake_sales_order(body: KeyModel, client: Client) -> StartedResponse:
    """A person starts an empty order for the patient from an opportunity. Nothing is sent
    to the patient."""
    order = await _sales(client).start(client.tenant_id, client.actor, body.key)
    return StartedResponse(order_id=order.id, number=order.number)
