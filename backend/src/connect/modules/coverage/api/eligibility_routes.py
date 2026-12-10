"""Eligibility checks over HTTP, under `/coverage/eligibility`.

Looking needs `coverage.eligibility.see`; running a check (one, a batch, again, cancelling
it) `coverage.eligibility.run`; recording a result checked by hand and deciding a check
that needs a person `coverage.eligibility.decide`; the settings and a payer's eligibility id
`coverage.eligibility.settings.change` (owners and administrators). Every route names the
organization in the path, the signed-in person must belong to it, Eligibility (or Intake)
must be switched on for it, and a record of another organization is answered as not found.

With no provider connected a check answers "not connected" (503); a stand-in answers only
on a developer's machine, and its answers say `simulated`. The member's details and the
payer's answer are returned only on a check's own detail; the provider's raw answer only on
its own route. Nothing is deleted.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel, Field

from connect.modules.coverage.api.dependencies import EligibilityClient, get_eligibility
from connect.modules.coverage.api.permissions import (
    ELIGIBILITY_DECIDE,
    ELIGIBILITY_RUN,
    ELIGIBILITY_SEE,
    ELIGIBILITY_SETTINGS,
)
from connect.modules.coverage.application.check_ports import (
    Batch,
    BatchSort,
    CataloguePayer,
    CheckSort,
)
from connect.modules.coverage.application.checks import (
    BatchRow,
    CheckAsk,
    ManualValues,
    PayerRequirements,
    Requested,
)
from connect.modules.coverage.application.verification import VerificationNoteView
from connect.modules.coverage.domain.answer import (
    Amount,
    NormalisedAnswer,
    OtherPlan,
    Person,
    Traced,
)
from connect.modules.coverage.domain.checks import (
    Check,
    CheckMove,
    CheckState,
    Decision,
    EligibilitySettings,
    ManualHow,
    MemberAsk,
    Reason,
)
from connect.modules.coverage.domain.document import CoverageDocument, document_json
from connect.modules.coverage.domain.facts import FACTS, FACTS_VERSION, FactValue
from connect.modules.coverage.domain.notes import NoteRule, note_flag
from connect.modules.coverage.domain.verdict import QUESTIONS, Verdict, question_code
from connect.modules.coverage.domain.verdict_json import verdict_json
from connect.modules.coverage.domain.verification_note import MAX_TEXT, NOTE_LABEL

router = APIRouter(
    prefix="/tenants/{tenant_id}/coverage/eligibility", tags=["coverage-eligibility"]
)

Client = Annotated[EligibilityClient, Depends(get_eligibility)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]
Search = Annotated[str, Query(max_length=80)]


# ---- what is sent ------------------------------------------------------------------------


class EligibilityMemberBody(BaseModel):
    """The person's details, when no contact or policy gives them (or to put others)."""

    member_id: str = Field(default="", max_length=45)
    first_name: str = Field(default="", max_length=45)
    last_name: str = Field(default="", max_length=60)
    birth_date: str = Field(default="", max_length=10)
    gender: str = Field(default="", max_length=10)
    group_number: str = Field(default="", max_length=45)
    subscriber_member_id: str = Field(default="", max_length=45)
    subscriber_first_name: str = Field(default="", max_length=45)
    subscriber_last_name: str = Field(default="", max_length=60)
    subscriber_birth_date: str = Field(default="", max_length=10)
    subscriber_relationship: str = Field(default="", max_length=10)

    def member(self) -> MemberAsk:
        return MemberAsk(**self.model_dump())


class EligibilityCheckBody(BaseModel):
    payer_id: str = Field(default="", max_length=40)
    """The client's payer. Empty when a policy is named."""
    contact_id: UUID | None = None
    policy_id: UUID | None = None
    member: EligibilityMemberBody = Field(default_factory=EligibilityMemberBody)
    service_types: list[str] = Field(default_factory=list[str], max_length=10)
    """X12 service type codes. Empty: the organization's settings."""
    service_date: date | None = None
    """Empty: today."""
    provider_npi: str = Field(default="", max_length=10)
    """Empty: the branch's billing NPI."""
    branch_id: UUID | None = None
    order_id: UUID | None = None

    def ask(self) -> CheckAsk:
        return CheckAsk(
            payer_id=self.payer_id,
            contact_id=self.contact_id,
            policy_id=self.policy_id,
            member=self.member.member(),
            service_types=tuple(self.service_types),
            service_date=self.service_date,
            provider_npi=self.provider_npi,
            branch_id=self.branch_id,
            order_id=self.order_id,
        )


class EligibilityRunBody(EligibilityCheckBody):
    force: bool = False
    """Ask again even when a fresh answer for the same request is kept."""


# ---- what comes back ---------------------------------------------------------------------


class EligibilityText(BaseModel):
    value: str
    where: str
    """Where in the payer's answer the value was read (`manual` for a person's)."""


class EligibilityNumber(BaseModel):
    value: float
    where: str


class EligibilityCents(BaseModel):
    value: int
    where: str


class EligibilityFlag(BaseModel):
    value: bool
    where: str


def _t(found: Traced[str] | None) -> EligibilityText | None:
    return EligibilityText(value=found.value, where=found.where) if found else None


def _c(found: Traced[int] | None) -> EligibilityCents | None:
    return EligibilityCents(value=int(found.value), where=found.where) if found else None


def _n(found: Traced[float] | None) -> EligibilityNumber | None:
    return EligibilityNumber(value=float(found.value), where=found.where) if found else None


def _f(found: Traced[bool] | None) -> EligibilityFlag | None:
    return EligibilityFlag(value=bool(found.value), where=found.where) if found else None


class EligibilityPersonModel(BaseModel):
    member_id: EligibilityText | None
    first_name: EligibilityText | None
    last_name: EligibilityText | None
    birth_date: EligibilityText | None

    @classmethod
    def of(cls, person: Person) -> EligibilityPersonModel:
        return cls(
            member_id=_t(person.member_id),
            first_name=_t(person.first_name),
            last_name=_t(person.last_name),
            birth_date=_t(person.birth_date),
        )


class EligibilityIdentityModel(BaseModel):
    field: str
    sent: str
    returned: str
    matches: bool
    where: str


class EligibilityAmountModel(BaseModel):
    kind: Literal["deductible", "out_of_pocket"]
    level: str
    network: str
    period: str
    service_type: str
    total_cents: EligibilityCents | None
    remaining_cents: EligibilityCents | None

    @classmethod
    def of(cls, amount: Amount) -> EligibilityAmountModel:
        return cls(
            kind=amount.kind,
            level=amount.level,
            network=amount.network,
            period=amount.period,
            service_type=amount.service_type,
            total_cents=_c(amount.total_cents),
            remaining_cents=_c(amount.remaining_cents),
        )


class EligibilityPlanModel(BaseModel):
    payer: EligibilityText | None
    payer_id: EligibilityText | None
    member_id: EligibilityText | None
    kind: EligibilityText | None

    @classmethod
    def of(cls, plan: OtherPlan) -> EligibilityPlanModel:
        return cls(
            payer=_t(plan.payer),
            payer_id=_t(plan.payer_id),
            member_id=_t(plan.member_id),
            kind=_t(plan.kind),
        )


class EligibilityAnswerModel(BaseModel):
    """The payer's answer, normalised. A value the payer did not give is null."""

    coverage: Literal["active", "inactive", "unknown"]
    coverage_where: str
    reference: str
    coverage_start: EligibilityText | None
    coverage_end: EligibilityText | None
    plan_name: EligibilityText | None
    plan_type: EligibilityText | None
    group_number: EligibilityText | None
    member: EligibilityPersonModel
    subscriber: EligibilityPersonModel
    identity_matches: bool | None
    identity: list[EligibilityIdentityModel]
    amounts: list[EligibilityAmountModel]
    coinsurance_percent: EligibilityNumber | None
    copay_cents: EligibilityCents | None
    in_network: EligibilityFlag | None
    benefit_types: list[str]
    dme_covered: EligibilityFlag | None
    dme_benefit: str
    authorization_required: EligibilityFlag | None
    referral_required: EligibilityFlag | None
    limits: list[EligibilityText]
    other_insurance: list[EligibilityPlanModel]
    replacing_plan: EligibilityPlanModel | None
    pcp_name: EligibilityText | None
    pcp_npi: EligibilityText | None
    notes: list[EligibilityText]
    manual: bool

    @classmethod
    def of(cls, answer: NormalisedAnswer) -> EligibilityAnswerModel:
        return cls(
            coverage=answer.coverage,
            coverage_where=answer.coverage_where,
            reference=answer.reference,
            coverage_start=_t(answer.coverage_start),
            coverage_end=_t(answer.coverage_end),
            plan_name=_t(answer.plan_name),
            plan_type=_t(answer.plan_type),
            group_number=_t(answer.group_number),
            member=EligibilityPersonModel.of(answer.member),
            subscriber=EligibilityPersonModel.of(answer.subscriber),
            identity_matches=answer.identity_matches,
            identity=[
                EligibilityIdentityModel(
                    field=c.field,
                    sent=c.sent,
                    returned=c.returned,
                    matches=c.matches,
                    where=c.where,
                )
                for c in answer.identity
            ],
            amounts=[EligibilityAmountModel.of(a) for a in answer.amounts],
            coinsurance_percent=_n(answer.coinsurance_percent),
            copay_cents=_c(answer.copay_cents),
            in_network=_f(answer.in_network),
            benefit_types=list(answer.benefit_types),
            dme_covered=_f(answer.dme_covered),
            dme_benefit=answer.dme_benefit,
            authorization_required=_f(answer.authorization_required),
            referral_required=_f(answer.referral_required),
            limits=[x for x in (_t(v) for v in answer.limits) if x],
            other_insurance=[EligibilityPlanModel.of(p) for p in answer.other_insurance],
            replacing_plan=EligibilityPlanModel.of(answer.replacing_plan)
            if answer.replacing_plan
            else None,
            pcp_name=_t(answer.pcp_name),
            pcp_npi=_t(answer.pcp_npi),
            notes=[x for x in (_t(v) for v in answer.notes) if x],
            manual=answer.manual,
        )


# ---- the business answers ------------------------------------------------------------------

Certainty = Literal["yes", "no", "unknown"]


class EligibilityQuestionModel(BaseModel):
    """One business answer: the question, yes, no or unknown, in words, why, and where in
    the payer's answer it came from."""

    code: Literal[
        "covered",
        "payer",
        "items",
        "before_delivery",
        "patient_owes",
        "in_network",
        "line_choice",
        "identity",
    ]
    question: str = ""
    certainty: Certainty
    value: str
    reasons: list[str] = Field(default_factory=list[str])
    sources: list[str] = Field(default_factory=list[str])
    """Paths in the payer's answer (`plans[0].benefits[2].amounts.coInsurance.inNetwork[1]`)."""
    check: str = ""
    """What a person checks when it is not known."""
    phone: str = ""
    """Whom to call about it, when the payer's answer gives a phone."""
    required: bool = False
    """The organization requires this to be known before an answer is used by itself."""


class EligibilityVendorModel(BaseModel):
    name: str = ""
    phone: str = ""
    where: str = ""


class EligibilityCandidateModel(BaseModel):
    """One of the payer's lines that may apply to an item."""

    where: str
    group: str
    network: str
    amount: str
    notes: list[str] = Field(default_factory=list[str])


class EligibilityTermsModel(BaseModel):
    network: Literal["in", "out", "any"]
    coinsurance_percent: float | None = None
    copay_cents: int | None = None
    deductible_applies: bool = True
    sources: list[str] = Field(default_factory=list[str])
    unknown: str = ""


class EligibilityLineEstimateModel(BaseModel):
    network: Literal["in", "out", "any"]
    allowed_cents: int | None = None
    deductible_cents: int | None = None
    coinsurance_cents: int | None = None
    copay_cents: int | None = None
    patient_cents: int | None = None
    payer_cents: int | None = None
    unknown: str = ""
    """Why there is no number, when there is none."""


class EligibilityLineModel(BaseModel):
    """One order line (or kind of equipment): covered or not, what is needed before
    delivery, the payer's line chosen (or the candidates for a person), and the estimate."""

    key: str
    """The order item's id, or `service:<type>` when there is no order."""
    code: str = ""
    category: str = ""
    mode: Literal["purchase", "rental", ""] = ""
    quantity: int = 1
    service_types: list[str] = Field(default_factory=list[str])
    covered: Certainty = "unknown"
    covered_words: str = ""
    covered_sources: list[str] = Field(default_factory=list[str])
    authorization: Certainty = "unknown"
    authorization_words: str = ""
    authorization_sources: list[str] = Field(default_factory=list[str])
    vendor: EligibilityVendorModel | None = None
    referral: Certainty = "unknown"
    limits: list[str] = Field(default_factory=list[str])
    waiting: list[str] = Field(default_factory=list[str])
    places: list[str] = Field(default_factory=list[str])
    choice: Certainty = "yes"
    """`unknown`: the payer's lines differ by notes and none clearly fits; a person picks."""
    choice_words: str = ""
    candidates: list[EligibilityCandidateModel] = Field(
        default_factory=list[EligibilityCandidateModel]
    )
    terms: list[EligibilityTermsModel] = Field(default_factory=list[EligibilityTermsModel])
    estimates: list[EligibilityLineEstimateModel] = Field(
        default_factory=list[EligibilityLineEstimateModel]
    )
    allowed_cents: int | None = None


class EligibilityPayerStepModel(BaseModel):
    position: int
    payer: str
    payer_id: str = ""
    why: str = ""
    where: str = ""
    kind: Literal["asked", "responding", "medicare", "primary", "replacing", "other"] = "asked"


class EligibilitySuggestionModel(BaseModel):
    """A correction to the contact or the policy code proposes. Only a person accepts it."""

    index: int
    field: str
    record: Literal["contact", "policy"]
    current: str
    proposed: str
    why: str
    where: str = ""
    state: Literal["open", "accepted", "dismissed"] = "open"
    decided_by: str = ""
    decided_at: str = ""


class EligibilityNoteReadingModel(BaseModel):
    """A payer note: its own words, where it was read, and the flags code read in it."""

    text: str
    where: str = ""
    flags: list[str] = Field(default_factory=list[str])
    details: list[list[str]] = Field(default_factory=list[list[str]])
    """[flag, what it names] pairs: the vendor, the waiver's condition, what is not covered."""


class EligibilityMoneyModel(BaseModel):
    kind: Literal["deductible", "out_of_pocket"]
    level: str
    network: Literal["in", "out", "any"]
    total_cents: int | None = None
    remaining_cents: int | None = None
    met_cents: int | None = None
    sources: list[str] = Field(default_factory=list[str])


class EligibilityConfidenceReasonModel(BaseModel):
    code: str
    passed: bool
    weight: int
    words: str


class EligibilityVerdictModel(BaseModel):
    """The business answers code read from the payer's answer. Nobody needs to read the
    raw answer."""

    version: int = 1
    questions: list[EligibilityQuestionModel] = Field(
        default_factory=list[EligibilityQuestionModel]
    )
    lines: list[EligibilityLineModel] = Field(default_factory=list[EligibilityLineModel])
    payer_order: list[EligibilityPayerStepModel] = Field(
        default_factory=list[EligibilityPayerStepModel]
    )
    other_coverage: bool | None = None
    suggestions: list[EligibilitySuggestionModel] = Field(
        default_factory=list[EligibilitySuggestionModel]
    )
    readings: list[EligibilityNoteReadingModel] = Field(
        default_factory=list[EligibilityNoteReadingModel]
    )
    money: list[EligibilityMoneyModel] = Field(default_factory=list[EligibilityMoneyModel])
    estimate_rule_version: int | None = None
    """The approved `patient_share` rule version the estimate used; null: the default."""
    estimate_range: bool = False
    patient_low_cents: int | None = None
    patient_high_cents: int | None = None
    score: int | None = None
    reasons: list[EligibilityConfidenceReasonModel] = Field(
        default_factory=list[EligibilityConfidenceReasonModel]
    )
    what_to_check: list[str] = Field(default_factory=list[str])
    required: list[str] = Field(default_factory=list[str])
    phone: str = ""
    manual: bool = False

    @classmethod
    def of(cls, verdict: Verdict) -> EligibilityVerdictModel:
        found = cls.model_validate(verdict_json(verdict))
        for question in found.questions:
            question.question = QUESTIONS[question.code]
            question.required = question.code in verdict.required
        return found


# ---- the payer's whole answer, in neutral terms -----------------------------------------------


class EligibilityContactModel(BaseModel):
    type: str = ""
    type_code: str = ""
    category: str = ""
    name: str = ""
    phones: list[str] = Field(default_factory=list[str])
    urls: list[str] = Field(default_factory=list[str])
    where: str = ""


class EligibilityEntryModel(BaseModel):
    group: str
    network: str
    where: str = ""
    amount: str = ""
    units: str = ""
    amount_period: str = ""
    amount_period_code: str = ""
    total: str = ""
    total_period: str = ""
    remaining: str = ""
    remaining_period: str = ""
    remaining_period_code: str = ""
    level: str = ""
    level_code: str = ""
    begin: str = ""
    end: str = ""
    place_of_service: str = ""
    place_of_service_code: str = ""
    quantity: str = ""
    quantity_qualifier: str = ""
    quantity_qualifier_code: str = ""
    authorization_required: bool | None = None
    authorization_unknown: bool = False
    insurance_type: str = ""
    insurance_type_code: str = ""
    description: str = ""
    status: str = ""
    status_code: str = ""
    notes: list[str] = Field(default_factory=list[str])
    contacts: list[EligibilityContactModel] = Field(default_factory=list[EligibilityContactModel])


class EligibilityPayerNoteModel(BaseModel):
    text: str
    type: str = ""
    type_code: str = ""
    where: str = ""


class EligibilityBenefitModel(BaseModel):
    service_type: str
    name: str = ""
    status: str = ""
    status_code: str = ""
    entries: list[EligibilityEntryModel] = Field(default_factory=list[EligibilityEntryModel])
    notes: list[EligibilityPayerNoteModel] = Field(default_factory=list[EligibilityPayerNoteModel])
    contacts: list[EligibilityContactModel] = Field(default_factory=list[EligibilityContactModel])
    where: str = ""


class EligibilityAdditionalPayerModel(BaseModel):
    name: str = ""
    payer_id: str = ""
    member_id: str = ""
    insurance_type: str = ""
    insurance_type_code: str = ""
    third_party_administrator: str = ""
    last_update: str = ""
    notes: list[str] = Field(default_factory=list[str])
    where: str = ""


class EligibilityPlanDetailModel(BaseModel):
    status: str = ""
    status_code: str = ""
    group_number: str = ""
    group_name: str = ""
    plan_number: str = ""
    plan_name: str = ""
    insurance_type: str = ""
    insurance_type_code: str = ""
    dates: dict[str, str] = Field(default_factory=dict[str, str])
    additional_payers: list[EligibilityAdditionalPayerModel] = Field(
        default_factory=list[EligibilityAdditionalPayerModel]
    )
    benefits: list[EligibilityBenefitModel] = Field(default_factory=list[EligibilityBenefitModel])
    contacts: list[EligibilityContactModel] = Field(default_factory=list[EligibilityContactModel])
    notes: list[EligibilityPayerNoteModel] = Field(default_factory=list[EligibilityPayerNoteModel])
    where: str = ""


class EligibilityPayerAnswerModel(BaseModel):
    name: str = ""
    payer_id: str = ""
    response_name: str = ""
    response_payer_id: str = ""
    third_party_administrator: str = ""
    where: str = ""


class EligibilityPersonAnswerModel(BaseModel):
    first_name: str = ""
    middle_name: str = ""
    last_name: str = ""
    member_id: str = ""
    gender: str = ""
    birth_date: str = ""
    relationship: str = ""
    relationship_code: str = ""
    update_your_records: bool = False
    where: str = ""


class EligibilitySupplementalModel(BaseModel):
    eligible_for_cob: bool | None = None
    out_of_area: bool | None = None
    care_summary_reason: str = ""
    flags: dict[str, bool] = Field(default_factory=dict[str, bool])
    where: str = ""


class EligibilityDocumentModel(BaseModel):
    """The payer's whole answer in neutral terms, every part with where it was read."""

    reference: str = ""
    status_code: str = ""
    as_of: str = ""
    expires: str = ""
    eta: str = ""
    payer: EligibilityPayerAnswerModel = Field(default_factory=EligibilityPayerAnswerModel)
    subscriber: EligibilityPersonAnswerModel = Field(default_factory=EligibilityPersonAnswerModel)
    patient: EligibilityPersonAnswerModel = Field(default_factory=EligibilityPersonAnswerModel)
    supplemental: EligibilitySupplementalModel = Field(default_factory=EligibilitySupplementalModel)
    plans: list[EligibilityPlanDetailModel] = Field(
        default_factory=list[EligibilityPlanDetailModel]
    )

    @classmethod
    def of(cls, document: CoverageDocument) -> EligibilityDocumentModel:
        data = document_json(document)
        data.pop("requested_service_types", None)
        return cls.model_validate(data)


class EligibilityMissingModel(BaseModel):
    field: str
    label: str
    why: Literal["missing", "invalid", "too_long", "not_allowed", "unsupported"]
    words: str


class EligibilityReasonModel(BaseModel):
    code: str
    passed: bool
    weight: int
    words: str


class EligibilityDifferenceModel(BaseModel):
    code: str
    before: str
    after: str


class EligibilityPlanOrderModel(BaseModel):
    position: int
    payer: str
    payer_id: str
    why: str


class EligibilityProposalModel(BaseModel):
    """The order code proposes the plans pay in. Only a person confirms it."""

    order: list[EligibilityPlanOrderModel]
    confirmed_order: list[str]
    confirmed_by: UUID | None
    confirmed_at: datetime | None


class EligibilityManualModel(BaseModel):
    by: UUID
    at: datetime
    how: ManualHow
    checked_on: date
    spoke_to: str
    reference: str
    note: str


class EligibilityCheckModel(BaseModel):
    """A check as a list shows it: no member details and no answer."""

    id: UUID
    state: CheckState
    payer_id: str
    source_payer_id: str
    source: str
    service_types: list[str]
    service_date: date
    reason: Reason
    contact_id: UUID | None
    policy_id: UUID | None
    order_id: UUID | None
    batch_id: UUID | None
    asked_for_type: str
    asked_for_id: UUID | None
    requested_at: datetime
    updated_at: datetime
    completed_at: datetime | None
    next_try_at: datetime | None
    coverage: Literal["", "active", "inactive", "unknown"]
    decision: Decision
    usable: bool
    confidence: int | None
    manual: bool
    simulated: bool
    attempts: int
    calls: int
    missing: list[EligibilityMissingModel]
    problems: list[str]
    differences: list[str]
    work_item_id: UUID | None
    result_id: UUID | None
    share_estimate_id: UUID | None
    note: str

    @classmethod
    def of(cls, check: Check) -> EligibilityCheckModel:
        return cls(
            id=check.id,
            state=check.state,
            payer_id=check.payer_id,
            source_payer_id=check.source_payer_id,
            source=check.source,
            service_types=list(check.service_types),
            service_date=check.service_date,
            reason=check.reason,
            contact_id=check.contact_id,
            policy_id=check.policy_id,
            order_id=check.order_id,
            batch_id=check.batch_id,
            asked_for_type=check.asked_for_type,
            asked_for_id=check.asked_for_id,
            requested_at=check.requested_at,
            updated_at=check.updated_at,
            completed_at=check.completed_at,
            next_try_at=check.next_try_at,
            coverage=check.answer.coverage if check.answer else "",
            decision=check.decision,
            usable=check.usable,
            confidence=check.confidence,
            manual=check.manual is not None,
            simulated=check.simulated,
            attempts=check.attempts,
            calls=check.calls,
            missing=[
                EligibilityMissingModel(field=m.field, label=m.label, why=m.why, words=m.words())
                for m in check.missing
            ],
            problems=list(check.problems),
            differences=[d.code for d in check.differences],
            work_item_id=check.work_item_id,
            result_id=check.result_id,
            share_estimate_id=check.share_estimate_id,
            note=check.note,
        )


class EligibilityMoveModel(BaseModel):
    at: datetime
    from_state: CheckState | None
    to_state: CheckState
    by: UUID | None
    why: str

    @classmethod
    def of(cls, move: CheckMove) -> EligibilityMoveModel:
        return cls(
            at=move.at, from_state=move.from_state, to_state=move.to_state, by=move.by, why=move.why
        )


class EligibilityLineShareModel(BaseModel):
    code: str
    allowed_cents: int
    deductible_cents: int
    coinsurance_cents: int
    copay_cents: int
    patient_cents: int
    payer_cents: int


class EligibilityShareModel(BaseModel):
    """The patient's share of the order, by billing's estimate."""

    estimate_id: UUID
    patient_cents: int
    payer_cents: int
    rule_version: int | None
    lines: list[EligibilityLineShareModel]


class EligibilityLinePickModel(BaseModel):
    line_key: str
    where: str
    """The picked line's place in the payer's answer: one of the line's candidates."""
    by: UUID
    at: datetime


class EligibilityCheckDetail(BaseModel):
    check: EligibilityCheckModel
    reused: bool = False
    """True when a fresh stored check of the same request was given back."""
    member: EligibilityMemberBody
    provider_npi: str
    answer: EligibilityAnswerModel | None
    reasons: list[EligibilityReasonModel]
    difference_details: list[EligibilityDifferenceModel]
    proposal: EligibilityProposalModel | None
    manual: EligibilityManualModel | None
    previous_check_id: UUID | None
    share: EligibilityShareModel | None
    history: list[EligibilityMoveModel]
    verdict: EligibilityVerdictModel | None = None
    """The business answers: what to show first."""
    document: EligibilityDocumentModel | None = None
    """The payer's whole answer in neutral terms, for the detailed sections."""
    line_picks: list[EligibilityLinePickModel] = Field(
        default_factory=list[EligibilityLinePickModel]
    )
    """The payer's lines a person picked by hand, oldest first; the last one per line is
    in force."""


class EligibilityChecksResponse(BaseModel):
    checks: list[EligibilityCheckModel]
    total: int


class EligibilityPayerAnswerResponse(BaseModel):
    answer: str
    """The provider's whole answer as it came, for a person to read."""


async def _detail(
    client: EligibilityClient, check: Check, *, reused: bool = False
) -> EligibilityCheckDetail:
    history = await client.checks.history(client.tenant_id, check.id)
    share = await client.checks.share(client.tenant_id, check)
    proposal = check.proposal
    manual = check.manual
    return EligibilityCheckDetail(
        check=EligibilityCheckModel.of(check),
        reused=reused,
        member=EligibilityMemberBody(
            **{name: getattr(check.member, name) for name in MemberAsk.__dataclass_fields__}
        ),
        provider_npi=check.provider_npi,
        answer=EligibilityAnswerModel.of(check.answer) if check.answer else None,
        reasons=[
            EligibilityReasonModel(code=r.code, passed=r.passed, weight=r.weight, words=r.words)
            for r in check.reasons
        ],
        difference_details=[
            EligibilityDifferenceModel(code=d.code, before=d.before, after=d.after)
            for d in check.differences
        ],
        proposal=EligibilityProposalModel(
            order=[
                EligibilityPlanOrderModel(
                    position=o.position, payer=o.payer, payer_id=o.payer_id, why=o.why
                )
                for o in proposal.order
            ],
            confirmed_order=list(proposal.confirmed_order),
            confirmed_by=proposal.confirmed_by,
            confirmed_at=proposal.confirmed_at,
        )
        if proposal
        else None,
        manual=EligibilityManualModel(
            by=manual.by,
            at=manual.at,
            how=manual.how,
            checked_on=manual.checked_on,
            spoke_to=manual.spoke_to,
            reference=manual.reference,
            note=manual.note,
        )
        if manual
        else None,
        previous_check_id=check.previous_check_id,
        share=EligibilityShareModel(
            estimate_id=share.estimate_id,
            patient_cents=share.patient_cents,
            payer_cents=share.payer_cents,
            rule_version=share.rule_version,
            lines=[
                EligibilityLineShareModel(
                    code=line.code,
                    allowed_cents=line.allowed_cents,
                    deductible_cents=line.deductible_cents,
                    coinsurance_cents=line.coinsurance_cents,
                    copay_cents=line.copay_cents,
                    patient_cents=line.patient_cents,
                    payer_cents=line.payer_cents,
                )
                for line in share.lines
            ],
        )
        if share
        else None,
        history=[EligibilityMoveModel.of(m) for m in history],
        verdict=EligibilityVerdictModel.of(check.verdict) if check.verdict else None,
        document=EligibilityDocumentModel.of(check.document) if check.document else None,
        line_picks=[
            EligibilityLinePickModel(line_key=k.line_key, where=k.where, by=k.by, at=k.at)
            for k in check.line_picks
        ],
    )


async def _requested(client: EligibilityClient, asked: Requested) -> EligibilityCheckDetail:
    return await _detail(client, asked.check, reused=asked.reused)


# ---- checks --------------------------------------------------------------------------------


@router.post("/checks", **ELIGIBILITY_RUN)
async def run_eligibility_check(body: EligibilityRunBody, client: Client) -> EligibilityCheckDetail:
    """Ask, validate against the payer's requirements, and send at once with a few looks.
    A quick payer's answer comes back here; otherwise the check goes on in the background."""
    asked = await client.checks.check_now(
        client.tenant_id, client.user_id, body.ask(), force=body.force
    )
    return await _requested(client, asked)


@router.get("/checks", **ELIGIBILITY_SEE)
async def list_eligibility_checks(
    client: Client,
    q: Search = "",
    member_id: Annotated[str, Query(max_length=45)] = "",
    status: Annotated[list[CheckState] | None, Query()] = None,
    payer_id: Annotated[str, Query(max_length=40)] = "",
    contact_id: UUID | None = None,
    policy_id: UUID | None = None,
    batch_id: UUID | None = None,
    order_id: UUID | None = None,
    decision: Annotated[list[Decision] | None, Query()] = None,
    outcome: Literal["clear", "needs_person"] | None = None,
    requested_from: datetime | None = None,
    requested_to: datetime | None = None,
    service_from: date | None = None,
    service_to: date | None = None,
    sort: CheckSort = "-requested_at",
    limit: Limit = 50,
    offset: Offset = 0,
) -> EligibilityChecksResponse:
    """`q` matches the payer's ids, the provider's reference, the reason, or a member id
    exactly (by its fingerprint); names are never searched. `order_id` finds an order's
    checks. `outcome` is `clear` (used: clear, manual or accepted) or `needs_person`
    (unclear or to check by hand); `decision` names decisions exactly."""
    used: list[Decision] = ["clear", "manual", "accepted"]
    waiting: list[Decision] = ["unclear", "manual_needed"]
    decisions: list[Decision] = list(decision or [])
    if outcome == "clear":
        decisions += used
    elif outcome == "needs_person":
        decisions += waiting
    found, total = await client.checks.page(
        client.tenant_id,
        q=q,
        member_id=member_id,
        states=status or (),
        payer_id=payer_id,
        contact_id=contact_id,
        policy_id=policy_id,
        batch_id=batch_id,
        order_id=order_id,
        decisions=decisions,
        since=requested_from,
        until=requested_to,
        service_from=service_from,
        service_to=service_to,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return EligibilityChecksResponse(
        checks=[EligibilityCheckModel.of(c) for c in found], total=total
    )


@router.get("/checks/{check_id}", **ELIGIBILITY_SEE)
async def get_eligibility_check(check_id: UUID, client: Client) -> EligibilityCheckDetail:
    return await _detail(client, await client.checks.get(client.tenant_id, check_id))


@router.get("/checks/{check_id}/payer-answer", **ELIGIBILITY_SEE)
async def get_eligibility_payer_answer(
    check_id: UUID, client: Client
) -> EligibilityPayerAnswerResponse:
    found = await client.checks.get(client.tenant_id, check_id)
    return EligibilityPayerAnswerResponse(answer=found.raw)


@router.post("/checks/{check_id}/retry", **ELIGIBILITY_RUN)
async def retry_eligibility_check(
    check_id: UUID, client: Client, body: EligibilityMemberBody | None = None
) -> EligibilityCheckDetail:
    """Send again. A rejected request goes again only with corrected details; a check that
    waits for details is checked again with what is given here."""
    found = await client.checks.retry(
        client.tenant_id, client.user_id, check_id, body.member() if body else None
    )
    return await _detail(client, found)


class EligibilityReasonBody(BaseModel):
    reason: str = Field(default="", max_length=500)


@router.post("/checks/{check_id}/cancel", **ELIGIBILITY_RUN)
async def cancel_eligibility_check(
    check_id: UUID, body: EligibilityReasonBody, client: Client
) -> EligibilityCheckDetail:
    found = await client.checks.cancel(client.tenant_id, client.user_id, check_id, body.reason)
    return await _detail(client, found)


class EligibilityManualBody(BaseModel):
    """What a person found by checking another way. It is marked manual everywhere."""

    how: ManualHow
    checked_on: date
    active: bool
    spoke_to: str = Field(default="", max_length=120)
    reference: str = Field(default="", max_length=80)
    plan_name: str = Field(default="", max_length=200)
    copay_cents: int | None = Field(default=None, ge=0, le=100_000_000)
    coinsurance_percent: float | None = Field(default=None, ge=0, le=100)
    deductible_remaining_cents: int | None = Field(default=None, ge=0, le=100_000_000)
    out_of_pocket_remaining_cents: int | None = Field(default=None, ge=0, le=100_000_000)
    authorization_required: bool | None = None
    note: str = Field(default="", max_length=2000)


@router.post("/checks/{check_id}/manual-result", **ELIGIBILITY_DECIDE)
async def record_eligibility_manual_result(
    check_id: UUID, body: EligibilityManualBody, client: Client
) -> EligibilityCheckDetail:
    found = await client.checks.record_manual(
        client.tenant_id, client.user_id, check_id, ManualValues(**body.model_dump())
    )
    return await _detail(client, found)


class EligibilityResolveBody(BaseModel):
    usable: bool
    """Whether the answer may be used."""
    note: str = Field(default="", max_length=500)
    confirmed_order: list[str] = Field(default_factory=list[str], max_length=10)
    """When another plan was found: the plans in the order they pay, by the payer named in
    the proposal. Policies are not reordered by this; their levels are changed on the
    policy."""


@router.post("/checks/{check_id}/resolve", **ELIGIBILITY_DECIDE)
async def resolve_eligibility_check(
    check_id: UUID, body: EligibilityResolveBody, client: Client
) -> EligibilityCheckDetail:
    found = await client.checks.resolve(
        client.tenant_id,
        client.user_id,
        check_id,
        usable=body.usable,
        note=body.note,
        confirmed_order=body.confirmed_order,
    )
    return await _detail(client, found)


@router.post("/checks/{check_id}/suggestions/{index}/accept", **ELIGIBILITY_DECIDE)
async def accept_eligibility_suggestion(
    check_id: UUID, index: Annotated[int, Path(ge=0, le=100)], client: Client
) -> EligibilityCheckDetail:
    """A person accepts a correction the payer's answer proposed: the policy's member id,
    group or subscriber, or the contact's name or birth date, is changed to the payer's."""
    found = await client.checks.decide_suggestion(
        client.tenant_id, client.user_id, check_id, index, accept=True
    )
    return await _detail(client, found)


@router.post("/checks/{check_id}/suggestions/{index}/dismiss", **ELIGIBILITY_DECIDE)
async def dismiss_eligibility_suggestion(
    check_id: UUID, index: Annotated[int, Path(ge=0, le=100)], client: Client
) -> EligibilityCheckDetail:
    found = await client.checks.decide_suggestion(
        client.tenant_id, client.user_id, check_id, index, accept=False
    )
    return await _detail(client, found)


class EligibilityLinePickBody(BaseModel):
    line_key: str = Field(min_length=1, max_length=200)
    """The order line's key, as the check's verdict lists it."""
    where: str = Field(min_length=1, max_length=300)
    """The candidate's `where`: the payer's line picked."""


@router.post("/checks/{check_id}/line-picks", **ELIGIBILITY_DECIDE)
async def pick_eligibility_line(
    check_id: UUID, body: EligibilityLinePickBody, client: Client
) -> EligibilityCheckDetail:
    """A person picks the payer's line for an order line whose lines differed only by
    notes. The pick is kept with who and when, and the line's terms and the patient's
    estimate are worked out again from it. A later pick replaces it; the history keeps
    both."""
    found = await client.checks.pick_line(
        client.tenant_id, client.user_id, check_id, body.line_key, body.where
    )
    return await _detail(client, found)


class EligibilitySavedNoteModel(BaseModel):
    note_id: UUID
    at: datetime
    by: UUID | None
    """None when the AI employee saved it by itself."""
    by_name: str
    edited: bool
    """A person changed the wording before saving."""
    edited_by: str
    text: str


class EligibilityVerificationNoteResponse(BaseModel):
    check_id: UUID
    label: str
    """What the note is called on the order's notes."""
    text: str
    """The note as code writes it from the check."""
    max_length: int
    target_type: str
    """`intake_case` or `order`; empty when the check is for neither."""
    target_id: UUID | None
    can_save: bool
    why_not: str
    saved: EligibilitySavedNoteModel | None


class EligibilityVerificationNoteBody(BaseModel):
    text: str | None = Field(default=None, max_length=MAX_TEXT + 200)
    """The person's own wording. Leave it out to save the note as code wrote it."""


def _note(view: VerificationNoteView) -> EligibilityVerificationNoteResponse:
    saved = view.saved
    return EligibilityVerificationNoteResponse(
        check_id=view.check_id,
        label=NOTE_LABEL,
        text=view.text,
        max_length=MAX_TEXT,
        target_type=view.target.record_type if view.target else "",
        target_id=view.target.record_id if view.target else None,
        can_save=view.can_save,
        why_not=view.why_not,
        saved=EligibilitySavedNoteModel(
            note_id=saved.note_id,
            at=saved.at,
            by=saved.by,
            by_name=view.saved_by,
            edited=view.edited,
            edited_by=view.edited_by,
            text=saved.text,
        )
        if saved is not None
        else None,
    )


@router.get("/checks/{check_id}/verification-note", **ELIGIBILITY_SEE)
async def get_eligibility_verification_note(
    check_id: UUID, client: Client
) -> EligibilityVerificationNoteResponse:
    """The insurance verification note code writes from the check, where it would be
    saved, and the newest one saved from it."""
    return _note(await client.checks.verification_note(client.tenant_id, check_id))


@router.post("/checks/{check_id}/verification-note", **ELIGIBILITY_DECIDE)
async def save_eligibility_verification_note(
    check_id: UUID, body: EligibilityVerificationNoteBody, client: Client
) -> EligibilityVerificationNoteResponse:
    """Save the note to the order (or Intake case) the check was made for, as a sealed
    order note of the kind "Insurance verification". Changed wording says who edited it."""
    found = await client.checks.save_verification_note(
        client.tenant_id, client.user_id, check_id, body.text
    )
    return _note(found)


class EligibilityFactModel(BaseModel):
    name: str
    type: Literal["yes_no_unknown", "boolean", "integer", "text", "text_list", "date"]
    meaning: str
    value: str | int | bool | list[str] | None


class EligibilityFactsResponse(BaseModel):
    """The named facts of a check, for workflows, rules and Intake to use as conditions."""

    version: int
    check_id: UUID | None
    """None when no check was found for the order or the policy."""
    facts: list[EligibilityFactModel]


@router.get("/facts", **ELIGIBILITY_SEE)
async def get_eligibility_facts(
    client: Client,
    check_id: UUID | None = None,
    order_id: UUID | None = None,
    policy_id: UUID | None = None,
) -> EligibilityFactsResponse:
    """A check's named facts: the check named, else the newest complete check of the order
    or the policy. Each fact's name, type and meaning are fixed (see the module's docs)."""
    check, values = await client.checks.facts(
        client.tenant_id, check_id=check_id, order_id=order_id, policy_id=policy_id
    )
    empty: dict[str, FactValue] = {}
    return EligibilityFactsResponse(
        version=FACTS_VERSION,
        check_id=check.id if check else None,
        facts=[
            EligibilityFactModel(
                name=f.name, type=f.type, meaning=f.meaning, value=(values or empty).get(f.name)
            )
            for f in FACTS
        ],
    )


class EligibilityKnownResponse(BaseModel):
    """What was known about the policy's coverage at the end of the day asked."""

    check: EligibilityCheckDetail | None


@router.get("/known", **ELIGIBILITY_SEE)
async def eligibility_known_on(
    policy_id: UUID, on: date, client: Client
) -> EligibilityKnownResponse:
    found = await client.checks.known_on(client.tenant_id, policy_id, on)
    return EligibilityKnownResponse(check=await _detail(client, found) if found else None)


# ---- batches ------------------------------------------------------------------------------


class EligibilityBatchBody(BaseModel):
    name: str = Field(default="", max_length=120)
    checks: list[EligibilityCheckBody] = Field(min_length=1, max_length=500)


class EligibilityUpcomingBody(BaseModel):
    day: date
    """Every delivery and appointment that day, each policy in force then."""


class EligibilityBatchRowModel(BaseModel):
    index: int
    check_id: UUID | None
    state: CheckState | None
    reused: bool
    error: str


class EligibilityBatchModel(BaseModel):
    id: UUID
    name: str
    reason: Reason
    total: int
    created_at: datetime
    created_by: UUID | None
    counts: dict[str, int]
    """Checks by state."""


class EligibilityBatchResponse(BaseModel):
    batch: EligibilityBatchModel
    rows: list[EligibilityBatchRowModel]


def _batch(batch: Batch, counts: dict[str, int]) -> EligibilityBatchModel:
    return EligibilityBatchModel(
        id=batch.id,
        name=batch.name,
        reason=batch.reason,
        total=batch.total,
        created_at=batch.created_at,
        created_by=batch.created_by,
        counts=counts,
    )


async def _batch_response(
    client: EligibilityClient, batch: Batch, rows: list[BatchRow]
) -> EligibilityBatchResponse:
    _found, counts = await client.checks.batch_status(client.tenant_id, batch.id)
    return EligibilityBatchResponse(
        batch=_batch(batch, counts),
        rows=[
            EligibilityBatchRowModel(
                index=r.index,
                check_id=r.check.id if r.check else None,
                state=r.check.state if r.check else None,
                reused=r.reused,
                error=r.error,
            )
            for r in rows
        ],
    )


@router.post("/batches", **ELIGIBILITY_RUN)
async def add_eligibility_batch(
    body: EligibilityBatchBody, client: Client
) -> EligibilityBatchResponse:
    """Many checks at once (a list from a spreadsheet, say), each tracked on its own. They
    are sent in the background within the call budget."""
    batch, rows = await client.checks.batch(
        client.tenant_id, client.user_id, body.name, [c.ask() for c in body.checks]
    )
    return await _batch_response(client, batch, rows)


@router.post("/batches/upcoming", **ELIGIBILITY_RUN)
async def add_eligibility_upcoming_batch(
    body: EligibilityUpcomingBody, client: Client
) -> EligibilityBatchResponse:
    batch, rows = await client.checks.upcoming_batch(client.tenant_id, client.user_id, body.day)
    return await _batch_response(client, batch, rows)


class EligibilityBatchesResponse(BaseModel):
    batches: list[EligibilityBatchModel]
    total: int


@router.get("/batches", **ELIGIBILITY_SEE)
async def list_eligibility_batches(
    client: Client,
    q: Search = "",
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    sort: BatchSort = "-created_at",
    limit: Limit = 50,
    offset: Offset = 0,
) -> EligibilityBatchesResponse:
    """The organization's batches, newest first, each with its checks by state. `q`
    matches the batch's name or why it ran."""
    found, total = await client.checks.batches(
        client.tenant_id,
        q=q,
        since=created_from,
        until=created_to,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return EligibilityBatchesResponse(
        batches=[_batch(batch, counts) for batch, counts in found], total=total
    )


class EligibilityBatchDetail(EligibilityBatchModel):
    """A batch with a page of its checks (no member details)."""

    checks: list[EligibilityCheckModel]
    checks_total: int


@router.get("/batches/{batch_id}", **ELIGIBILITY_SEE)
async def get_eligibility_batch(
    batch_id: UUID,
    client: Client,
    status: Annotated[list[CheckState] | None, Query()] = None,
    sort: CheckSort = "-requested_at",
    limit: Limit = 50,
    offset: Offset = 0,
) -> EligibilityBatchDetail:
    batch, counts = await client.checks.batch_status(client.tenant_id, batch_id)
    checks, total = await client.checks.page(
        client.tenant_id,
        batch_id=batch_id,
        states=status or (),
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return EligibilityBatchDetail(
        **_batch(batch, counts).model_dump(),
        checks=[EligibilityCheckModel.of(c) for c in checks],
        checks_total=total,
    )


# ---- the payer catalogue -------------------------------------------------------------------


class EligibilityCataloguePayerModel(BaseModel):
    payer_id: str
    """The provider's id for the payer."""
    name: str
    eligibility: bool | None
    """Whether the provider reaches this payer for eligibility. Null: it did not say."""
    refreshed_at: datetime
    rules_at: datetime | None

    @classmethod
    def of(cls, payer: CataloguePayer) -> EligibilityCataloguePayerModel:
        return cls(
            payer_id=payer.payer_id,
            name=payer.name,
            eligibility=payer.eligibility,
            refreshed_at=payer.refreshed_at,
            rules_at=payer.rules_at,
        )


class EligibilityCatalogueResponse(BaseModel):
    connected: bool
    payers: list[EligibilityCataloguePayerModel]
    total: int


@router.get("/payers", **ELIGIBILITY_SEE)
async def list_eligibility_payers(
    client: Client, q: Search = "", limit: Limit = 50, offset: Offset = 0
) -> EligibilityCatalogueResponse:
    """The eligibility provider's payers, refreshed by a scheduled job."""
    found, total = await client.checks.catalogue(q=q, limit=limit, offset=offset)
    return EligibilityCatalogueResponse(
        connected=client.checks.connected,
        payers=[EligibilityCataloguePayerModel.of(p) for p in found],
        total=total,
    )


class EligibilityFieldModel(BaseModel):
    name: str
    label: str
    required: bool
    pattern: str
    max_length: int
    values: list[str]
    known: bool
    """False when Connect Answer cannot send this field yet."""


class EligibilityRequirementsResponse(BaseModel):
    payer_id: str
    source_payer_id: str
    from_provider: bool
    """False when the provider gave no rules for this payer yet and the defaults apply."""
    fields: list[EligibilityFieldModel]
    alternatives: list[list[str]]
    service_types: list[str]
    listed: EligibilityCataloguePayerModel | None

    @classmethod
    def of(cls, found: PayerRequirements) -> EligibilityRequirementsResponse:
        rules = found.requirements
        return cls(
            payer_id=found.payer_id,
            source_payer_id=found.source_payer_id,
            from_provider=rules.from_provider,
            fields=[
                EligibilityFieldModel(
                    name=f.name,
                    label=f.label,
                    required=f.required,
                    pattern=f.pattern,
                    max_length=f.max_length,
                    values=list(f.values),
                    known=f.known,
                )
                for f in rules.fields
            ],
            alternatives=[list(c) for c in rules.alternatives],
            service_types=list(rules.service_types),
            listed=EligibilityCataloguePayerModel.of(found.listed) if found.listed else None,
        )


@router.get("/payers/{payer_id}/requirements", **ELIGIBILITY_SEE)
async def get_eligibility_payer_requirements(
    payer_id: str, client: Client
) -> EligibilityRequirementsResponse:
    """For one of the client's payers, by the provider's id it is mapped to."""
    return EligibilityRequirementsResponse.of(
        await client.checks.requirements(client.tenant_id, payer_id)
    )


class EligibilityMappingBody(BaseModel):
    source_payer_id: str = Field(default="", max_length=80)
    """The provider's id for this payer. Empty: the payer's own id."""


class EligibilityMappingResponse(BaseModel):
    payer_id: str
    eligibility_payer_id: str


@router.put("/payers/{payer_id}/mapping", **ELIGIBILITY_SETTINGS)
async def map_eligibility_payer(
    payer_id: str, body: EligibilityMappingBody, client: Client
) -> EligibilityMappingResponse:
    payer = await client.payers.map_eligibility(client.tenant_id, payer_id, body.source_payer_id)
    return EligibilityMappingResponse(
        payer_id=payer.payer_id, eligibility_payer_id=payer.eligibility_payer_id
    )


# ---- settings and usage ----------------------------------------------------------------------


class EligibilityNoteRuleModel(BaseModel):
    flag: str = Field(max_length=40)
    pattern: str = Field(min_length=1, max_length=300)


class EligibilitySettingsModel(BaseModel):
    threshold: int = Field(default=90, ge=0, le=100)
    """The confidence at or above which an answer is used by itself."""
    freshness_hours: int = Field(default=24, ge=1, le=720)
    daily_cap: int = Field(default=300, ge=1, le=100000)
    """Provider calls a day (sign-in and polling included); more wait for the next day."""
    days_before: int = Field(default=2, ge=0, le=30)
    """Check again this many days before a delivery or appointment. 0: never."""
    monthly: bool = True
    on_policy_change: bool = True
    check_other_policy: bool = False
    service_types: list[str] = Field(
        default_factory=lambda: ["30", "DM", "12", "18"], max_length=10
    )
    max_attempts: int = Field(default=5, ge=1, le=10)
    required_questions: list[str] = Field(
        default_factory=lambda: ["covered", "items", "before_delivery"], max_length=8
    )
    """Questions that must be known for an answer to be used by itself."""
    service_type_map: dict[str, list[str]] = Field(
        default_factory=lambda: {"*": ["30", "DM"], "purchase": ["12"], "rental": ["18"]}
    )
    """The service types an order's items ask for: `*` for every order, then by the item's
    mode (purchase, rental), its category, or `category:mode`."""
    note_keywords: dict[str, list[str]] = Field(default_factory=dict[str, list[str]])
    """Words in a payer's note that name an item category. Empty: the defaults."""
    code_categories: dict[str, str] = Field(default_factory=dict[str, str])
    """The organization's own product codes (or prefixes ending in *) by category."""
    note_rules: list[EligibilityNoteRuleModel] = Field(
        default_factory=list[EligibilityNoteRuleModel], max_length=50
    )
    """The organization's own note patterns, beside the defaults."""
    submitter_id: str = Field(default="", max_length=80)


class EligibilitySettingsResponse(EligibilitySettingsModel):
    connected: bool
    updated_at: datetime | None
    updated_by: UUID | None


def _settings(found: EligibilitySettings, connected: bool) -> EligibilitySettingsResponse:
    return EligibilitySettingsResponse(
        threshold=found.threshold,
        freshness_hours=found.freshness_hours,
        daily_cap=found.daily_cap,
        days_before=found.days_before,
        monthly=found.monthly,
        on_policy_change=found.on_policy_change,
        check_other_policy=found.check_other_policy,
        service_types=list(found.service_types),
        max_attempts=found.max_attempts,
        required_questions=list(found.required_questions),
        service_type_map={k: list(v) for k, v in found.service_type_map},
        note_keywords={k: list(v) for k, v in found.note_keywords},
        code_categories=dict(found.code_categories),
        note_rules=[
            EligibilityNoteRuleModel(flag=r.flag, pattern=r.pattern) for r in found.note_rules
        ],
        submitter_id=found.submitter_id,
        connected=connected,
        updated_at=found.updated_at,
        updated_by=found.updated_by,
    )


@router.get("/settings", **ELIGIBILITY_SEE)
async def get_eligibility_settings(client: Client) -> EligibilitySettingsResponse:
    return _settings(await client.checks.settings(client.tenant_id), client.checks.connected)


@router.put("/settings", **ELIGIBILITY_SETTINGS)
async def save_eligibility_settings(
    body: EligibilitySettingsModel, client: Client
) -> EligibilitySettingsResponse:
    values: dict[str, Any] = body.model_dump(
        exclude={
            "required_questions",
            "service_type_map",
            "note_keywords",
            "code_categories",
            "note_rules",
        }
    )
    values["service_types"] = tuple(values["service_types"])
    default = EligibilitySettings(tenant_id=client.tenant_id)
    saved = await client.checks.save_settings(
        client.tenant_id,
        client.user_id,
        EligibilitySettings(
            tenant_id=client.tenant_id,
            required_questions=tuple(question_code(c) for c in body.required_questions),
            service_type_map=tuple((k, tuple(v)) for k, v in body.service_type_map.items())
            or default.service_type_map,
            note_keywords=tuple((k, tuple(v)) for k, v in body.note_keywords.items())
            or default.note_keywords,
            code_categories=tuple(body.code_categories.items()),
            note_rules=tuple(
                NoteRule(note_flag(r.flag), r.pattern, own=True) for r in body.note_rules
            ),
            **values,
        ),
    )
    return _settings(saved, client.checks.connected)


class EligibilityUsageRowModel(BaseModel):
    day: date
    payer_id: str
    kind: Literal["check_started", "provider_call"]
    outcome: str
    count: int


class EligibilityUsageResponse(BaseModel):
    rows: list[EligibilityUsageRowModel]
    checks_started: int
    provider_calls: int
    calls_today: int
    daily_cap: int


@router.get("/usage", **ELIGIBILITY_SEE)
async def get_eligibility_usage(
    client: Client, since: date | None = None, until: date | None = None
) -> EligibilityUsageResponse:
    """What the organization's checks used, by day, payer, kind and outcome. Empty dates:
    the last 30 days."""
    end = until or datetime.now(UTC).date()
    start = since or (datetime.combine(end, time(0)) - timedelta(days=29)).date()
    report = await client.checks.usage(client.tenant_id, start, end)
    return EligibilityUsageResponse(
        rows=[
            EligibilityUsageRowModel(
                day=r.day, payer_id=r.payer_id, kind=r.kind, outcome=r.outcome, count=r.count
            )
            for r in report.rows
        ],
        checks_started=sum(r.count for r in report.rows if r.kind == "check_started"),
        provider_calls=sum(r.count for r in report.rows if r.kind == "provider_call"),
        calls_today=report.calls_today,
        daily_cap=report.daily_cap,
    )
