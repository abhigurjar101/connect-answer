"""Coverage over HTTP: a person's policies, eligibility results and authorizations.

Looking needs `coverage.see`. Adding and changing policies, results and authorizations,
and using an authorization's units, need `coverage.records.change`; recording a status on
an authorization needs `coverage.authorizations.decide`. Nothing is deleted: a policy is
ended or deactivated, a result voided, an authorization cancelled. A record's
`legacy_id` is never returned. Intake's old `/intake/...` routes keep their shapes and
reach the same services.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.coverage.api.dependencies import CoverageClient, get_coverage
from connect.modules.coverage.api.permissions import CHANGE_RECORDS, DECIDE, SEE
from connect.modules.coverage.application.authorizations import AuthorizationView
from connect.modules.coverage.domain.authorizations import (
    AuthChannel,
    AuthDetails,
    AuthKind,
    AuthLine,
    Authorization,
    AuthStatus,
    Communication,
    Decision,
    LogAction,
    LogChannel,
)
from connect.modules.coverage.domain.eligibility import EligibilityResult
from connect.modules.coverage.domain.policies import (
    Benefits,
    Employer,
    Policy,
    PolicySaved,
    Subscriber,
)
from connect.platform.common.errors import NotFoundError

router = APIRouter(prefix="/tenants/{tenant_id}/coverage", tags=["coverage"])

Client = Annotated[CoverageClient, Depends(get_coverage)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_NOBODY = UUID(int=0)


# ---- policies ------------------------------------------------------------------------------


class CoverageSubscriberModel(BaseModel):
    first_name: str = Field(default="", max_length=45)
    last_name: str = Field(default="", max_length=45)
    dob: str = Field(default="", max_length=10)
    gender: str = Field(default="", max_length=10)
    title: str = Field(default="", max_length=10)
    middle_name: str = Field(default="", max_length=45)
    address: str = Field(default="", max_length=250)
    phone: str = Field(default="", max_length=20)
    mobile: str = Field(default="", max_length=20)
    ssn: str = Field(default="", max_length=11)


class CoverageEmployerModel(BaseModel):
    """The insured's employer."""

    name: str = Field(default="", max_length=120)
    mobile: str = Field(default="", max_length=20)
    phone: str = Field(default="", max_length=20)
    line1: str = Field(default="", max_length=120)
    line2: str = Field(default="", max_length=120)
    zip: str = Field(default="", max_length=10)
    city: str = Field(default="", max_length=45)
    state: str = Field(default="", max_length=2)


class CoverageBenefitsModel(BaseModel):
    eligibility_status: str = Field(default="NV", max_length=10)
    eligibility_method: str = Field(default="", max_length=10)
    covered_percent: float | None = None
    deductible_cents: int | None = None
    deductible_met_cents: int | None = None
    copay_cents: int | None = None
    out_of_pocket_cents: int | None = None
    out_of_pocket_met_cents: int | None = None
    plan_network: str = Field(default="", max_length=10)


class CoveragePolicyBody(BaseModel):
    """A policy as someone changes it. The person it covers does not change."""

    level: str = Field(max_length=10)
    """A code of the `insurance_type` list: P, S, T or W. Self pay is not a policy."""
    payer_id: str = Field(default="", max_length=40)
    payer_name: str = Field(default="", max_length=200)
    member_id: str = Field(max_length=45)
    group_number: str = Field(default="", max_length=45)
    plan_name: str = Field(default="", max_length=200)
    plan_type: str = Field(default="", max_length=45)
    plan_number: str = Field(default="", max_length=45)
    relationship: str = Field(default="S", max_length=10)
    subscriber_contact_id: UUID | None = None
    subscriber: CoverageSubscriberModel = Field(default_factory=CoverageSubscriberModel)
    employer: CoverageEmployerModel = Field(default_factory=CoverageEmployerModel)
    starts: str = Field(default="", max_length=10)
    ends: str = Field(default="", max_length=10)
    benefits: CoverageBenefitsModel = Field(default_factory=CoverageBenefitsModel)
    notes: str = Field(default="", max_length=2000)

    def policy(self, contact_id: UUID) -> Policy:
        return Policy(
            id=_NOBODY,
            tenant_id=_NOBODY,
            contact_id=contact_id,
            level=self.level,
            created_at=_EPOCH,
            updated_at=_EPOCH,
            payer_id=self.payer_id,
            payer_name=self.payer_name,
            member_id=self.member_id,
            group_number=self.group_number,
            plan_name=self.plan_name,
            plan_type=self.plan_type,
            plan_number=self.plan_number,
            relationship=self.relationship,
            subscriber_contact_id=self.subscriber_contact_id,
            subscriber=Subscriber(**self.subscriber.model_dump()),
            employer=Employer(**self.employer.model_dump()),
            starts=self.starts,
            ends=self.ends,
            benefits=Benefits(**self.benefits.model_dump()),
            notes=self.notes,
        )


class NewCoveragePolicyBody(CoveragePolicyBody):
    contact_id: UUID
    """The person covered: one of the client's contacts."""


class CoveragePolicyEndBody(BaseModel):
    ends: str = Field(max_length=10)


class CoveragePolicyModel(BaseModel):
    id: UUID
    contact_id: UUID
    level: str
    payer_id: str
    payer_name: str
    member_id: str
    group_number: str
    plan_name: str
    plan_type: str
    plan_number: str
    relationship: str
    subscriber_contact_id: UUID | None
    subscriber: CoverageSubscriberModel
    employer: CoverageEmployerModel = Field(default_factory=CoverageEmployerModel)
    starts: str
    ends: str
    benefits: CoverageBenefitsModel
    notes: str
    active: bool
    in_force: bool
    """Active, started and not ended today (UTC)."""
    source: str
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, policy: Policy) -> CoveragePolicyModel:
        return cls(
            id=policy.id,
            contact_id=policy.contact_id,
            level=policy.level,
            payer_id=policy.payer_id,
            payer_name=policy.payer_name,
            member_id=policy.member_id,
            group_number=policy.group_number,
            plan_name=policy.plan_name,
            plan_type=policy.plan_type,
            plan_number=policy.plan_number,
            relationship=policy.relationship,
            subscriber_contact_id=policy.subscriber_contact_id,
            subscriber=CoverageSubscriberModel(**asdict(policy.subscriber)),
            employer=CoverageEmployerModel(**asdict(policy.employer)),
            starts=policy.starts,
            ends=policy.ends,
            benefits=CoverageBenefitsModel(
                eligibility_status=policy.benefits.eligibility_status,
                eligibility_method=policy.benefits.eligibility_method,
                covered_percent=policy.benefits.covered_percent,
                deductible_cents=policy.benefits.deductible_cents,
                deductible_met_cents=policy.benefits.deductible_met_cents,
                copay_cents=policy.benefits.copay_cents,
                out_of_pocket_cents=policy.benefits.out_of_pocket_cents,
                out_of_pocket_met_cents=policy.benefits.out_of_pocket_met_cents,
                plan_network=policy.benefits.plan_network,
            ),
            notes=policy.notes,
            active=policy.active,
            in_force=policy.in_force(datetime.now(UTC).date()),
            source=policy.source,
            created_at=policy.created_at,
            updated_at=policy.updated_at,
        )


class CoverageShortenedModel(BaseModel):
    ended_before: str
    """The old end date; empty when the policy was open-ended."""
    ends: str


class CoveragePolicySavedResponse(BaseModel):
    policy: CoveragePolicyModel
    shortened: CoverageShortenedModel | None = None
    """Set when the policy now ends earlier: orders that use it after the new end may need
    another policy."""

    @classmethod
    def of(cls, saved: PolicySaved) -> CoveragePolicySavedResponse:
        short = saved.shortened
        return cls(
            policy=CoveragePolicyModel.of(saved.policy),
            shortened=CoverageShortenedModel(ended_before=short.ended_before, ends=short.ends)
            if short
            else None,
        )


class CoveragePoliciesResponse(BaseModel):
    policies: list[CoveragePolicyModel]
    total: int


@router.get("/policies", **SEE)
async def list_coverage_policies(
    client: Client,
    contact_id: UUID | None = None,
    member_id: Annotated[str, Query(max_length=45)] = "",
    payer_id: Annotated[str, Query(max_length=40)] = "",
    inactive: bool = False,
    limit: Limit = 50,
    offset: Offset = 0,
) -> CoveragePoliciesResponse:
    """A person's policies, or the policies with a member id or payer, newest first."""
    policies, total = await client.need_policies().page(
        client.tenant_id,
        contact_id=contact_id,
        member_id=member_id,
        payer_id=payer_id,
        include_inactive=inactive,
        limit=limit,
        offset=offset,
    )
    return CoveragePoliciesResponse(
        policies=[CoveragePolicyModel.of(policy) for policy in policies], total=total
    )


class CoverageEndingPoliciesResponse(BaseModel):
    policies: list[CoveragePolicyModel]
    """Soonest end first."""
    total: int
    days: int


@router.get("/policies/ending", **SEE)
async def list_coverage_policies_ending(
    client: Client,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
    payer_id: Annotated[str, Query(max_length=40)] = "",
    ended: bool = False,
    limit: Limit = 50,
    offset: Offset = 0,
) -> CoverageEndingPoliciesResponse:
    """The insurance expiry list: active policies that end within `days` from today,
    soonest first. With `ended`, also those that ended in the last `days`."""
    found, total = await client.need_policies().ending(
        client.tenant_id,
        days=days,
        payer_id=payer_id,
        include_ended=ended,
        limit=limit,
        offset=offset,
    )
    return CoverageEndingPoliciesResponse(
        policies=[CoveragePolicyModel.of(policy) for policy in found], total=total, days=days
    )


class CoverageNumberCheckBody(BaseModel):
    """A member id to check against its payer before saving. Sent in the body, never in
    the address."""

    payer_id: str = Field(default="", max_length=40)
    member_id: str = Field(max_length=45)


class CoverageNumberCheckResponse(BaseModel):
    problems: list[str]
    """What is wrong with the member id for the payer, in plain words. Empty: nothing."""


@router.post("/policies/number-check", **SEE)
async def check_coverage_member_id(
    body: CoverageNumberCheckBody, client: Client
) -> CoverageNumberCheckResponse:
    """Whether a member id has its payer's shape: a Medicare payer's is a Medicare
    Beneficiary Identifier (MBI) in CMS's published format; another payer's matches the
    formats listed on it. Saving a policy refuses the same problems."""
    problems = await client.need_policies().number_problems(
        client.tenant_id, body.payer_id, body.member_id
    )
    return CoverageNumberCheckResponse(problems=list(problems))


@router.get("/policies/{policy_id}", **SEE)
async def get_coverage_policy(policy_id: UUID, client: Client) -> CoveragePolicyModel:
    return CoveragePolicyModel.of(
        await client.need_policies().existing(client.tenant_id, policy_id)
    )


@router.post("/policies", **CHANGE_RECORDS)
async def add_coverage_policy(body: NewCoveragePolicyBody, client: Client) -> CoveragePolicyModel:
    policy = await client.need_policies().add(
        client.tenant_id, client.user_id, body.policy(body.contact_id)
    )
    return CoveragePolicyModel.of(policy)


@router.put("/policies/{policy_id}", **CHANGE_RECORDS)
async def change_coverage_policy(
    policy_id: UUID, body: CoveragePolicyBody, client: Client
) -> CoveragePolicySavedResponse:
    saved = await client.need_policies().change(
        client.tenant_id, client.user_id, policy_id, body.policy(_NOBODY)
    )
    return CoveragePolicySavedResponse.of(saved)


@router.post("/policies/{policy_id}/end", **CHANGE_RECORDS)
async def end_coverage_policy(
    policy_id: UUID, body: CoveragePolicyEndBody, client: Client
) -> CoveragePolicySavedResponse:
    saved = await client.need_policies().end(client.tenant_id, client.user_id, policy_id, body.ends)
    return CoveragePolicySavedResponse.of(saved)


@router.post("/policies/{policy_id}/deactivate", **CHANGE_RECORDS)
async def deactivate_coverage_policy(policy_id: UUID, client: Client) -> CoveragePolicyModel:
    policy = await client.need_policies().set_active(
        client.tenant_id, client.user_id, policy_id, False
    )
    return CoveragePolicyModel.of(policy)


@router.post("/policies/{policy_id}/reactivate", **CHANGE_RECORDS)
async def reactivate_coverage_policy(policy_id: UUID, client: Client) -> CoveragePolicyModel:
    policy = await client.need_policies().set_active(
        client.tenant_id, client.user_id, policy_id, True
    )
    return CoveragePolicyModel.of(policy)


# ---- eligibility results --------------------------------------------------------------------


class CoverageEligibilityModel(BaseModel):
    id: UUID
    payer_id: str
    checked_at: datetime
    source: str
    """`payer` (the payer's system answered), `phone` (a person called) or `legacy`."""
    status: str
    """`active` or `inactive`: what the payer said about the coverage."""
    contact_id: UUID | None
    policy_id: UUID | None
    asked_for_type: str
    asked_for_id: UUID | None
    covered: bool | None
    in_network: bool | None
    copay_cents: int | None
    coinsurance_percent: float | None
    deductible_remaining_cents: int | None
    out_of_pocket_remaining_cents: int | None
    plan_name: str
    reference: str
    has_payer_answer: bool
    """Whether the payer's whole answer is kept. It is not returned here."""
    recorded_by: UUID | None
    spoke_to: str
    call_reference: str
    call_date: str
    voided: bool

    @classmethod
    def of(cls, result: EligibilityResult) -> CoverageEligibilityModel:
        return cls(
            id=result.id,
            payer_id=result.payer_id,
            checked_at=result.checked_at,
            source=result.source,
            status=result.status,
            contact_id=result.contact_id,
            policy_id=result.policy_id,
            asked_for_type=result.asked_for_type,
            asked_for_id=result.asked_for_id,
            covered=result.covered,
            in_network=result.in_network,
            copay_cents=result.copay_cents,
            coinsurance_percent=result.coinsurance_percent,
            deductible_remaining_cents=result.deductible_remaining_cents,
            out_of_pocket_remaining_cents=result.out_of_pocket_remaining_cents,
            plan_name=result.plan_name,
            reference=result.reference,
            has_payer_answer=bool(result.raw),
            recorded_by=result.recorded_by,
            spoke_to=result.spoke_to,
            call_reference=result.call_reference,
            call_date=result.call_date,
            voided=result.voided,
        )


class CoverageEligibilityResultsResponse(BaseModel):
    results: list[CoverageEligibilityModel]
    total: int


class CoveragePhoneResultBody(BaseModel):
    """A phone verification a person records for one of the client's policies."""

    policy_id: UUID
    active: bool
    covered: bool | None = None
    in_network: bool | None = None
    copay_cents: int | None = None
    coinsurance_percent: float | None = None
    deductible_remaining_cents: int | None = None
    out_of_pocket_remaining_cents: int | None = None
    plan_name: str = Field(default="", max_length=200)
    spoke_to: str = Field(max_length=120)
    call_reference: str = Field(max_length=80)
    call_date: str = Field(max_length=10)
    """YYYY-MM-DD, not in the future."""

    def result(self) -> EligibilityResult:
        return EligibilityResult(
            id=_NOBODY,
            tenant_id=_NOBODY,
            payer_id="",
            checked_at=_EPOCH,
            source="phone",
            status="active" if self.active else "inactive",
            covered=self.covered,
            in_network=self.in_network,
            copay_cents=self.copay_cents,
            coinsurance_percent=self.coinsurance_percent,
            deductible_remaining_cents=self.deductible_remaining_cents,
            out_of_pocket_remaining_cents=self.out_of_pocket_remaining_cents,
            plan_name=self.plan_name,
            spoke_to=self.spoke_to,
            call_reference=self.call_reference,
            call_date=self.call_date,
        )


class CoveragePayerAnswerResponse(BaseModel):
    answer: str
    """The payer's whole answer as it came. Empty when none is kept."""


@router.get("/eligibility-results", **SEE)
async def list_coverage_eligibility_results(
    client: Client,
    contact_id: UUID | None = None,
    policy_id: UUID | None = None,
    voided: bool = False,
    limit: Limit = 50,
    offset: Offset = 0,
) -> CoverageEligibilityResultsResponse:
    """A person's or a policy's results, newest check first."""
    results, total = await client.need_results().page(
        client.tenant_id,
        contact_id=contact_id,
        policy_id=policy_id,
        include_voided=voided,
        limit=limit,
        offset=offset,
    )
    return CoverageEligibilityResultsResponse(
        results=[CoverageEligibilityModel.of(result) for result in results], total=total
    )


async def _result(client: CoverageClient, result_id: UUID) -> EligibilityResult:
    found = await client.need_results().get(client.tenant_id, result_id)
    if found is None:
        raise NotFoundError("that eligibility result is not in your records")
    return found


@router.get("/eligibility-results/{result_id}", **SEE)
async def get_coverage_eligibility_result(
    result_id: UUID, client: Client
) -> CoverageEligibilityModel:
    return CoverageEligibilityModel.of(await _result(client, result_id))


@router.get("/eligibility-results/{result_id}/payer-answer", **SEE)
async def get_coverage_payer_answer(result_id: UUID, client: Client) -> CoveragePayerAnswerResponse:
    return CoveragePayerAnswerResponse(answer=(await _result(client, result_id)).raw)


@router.post("/eligibility-results", **CHANGE_RECORDS)
async def add_coverage_eligibility_result(
    body: CoveragePhoneResultBody, client: Client
) -> CoverageEligibilityModel:
    result = await client.need_results().add_phone(
        client.tenant_id, client.user_id, body.policy_id, body.result()
    )
    return CoverageEligibilityModel.of(result)


@router.post("/eligibility-results/{result_id}/void", **CHANGE_RECORDS)
async def void_coverage_eligibility_result(
    result_id: UUID, client: Client
) -> CoverageEligibilityModel:
    """A result entered by mistake. It stays kept, marked void."""
    return CoverageEligibilityModel.of(
        await client.need_results().void(client.tenant_id, result_id)
    )


# ---- authorizations ----------------------------------------------------------------------


class CoverageAuthLineModel(BaseModel):
    hcpcs: str
    units_approved: int | None
    units_used: int
    units_remaining: int | None
    carried: bool
    """Carried from the authorization this one renews."""
    period: str = ""
    """`month`, `quarter` or `year` when the payer allows units per period; empty for the
    whole authorization."""
    units_per_period: int | None = None

    @classmethod
    def of(cls, line: AuthLine) -> CoverageAuthLineModel:
        return cls(
            hcpcs=line.hcpcs,
            units_approved=line.units_approved,
            units_used=line.units_used,
            units_remaining=line.units_remaining,
            carried=line.carried_from is not None,
            period=line.period,
            units_per_period=line.units_per_period,
        )


class CoverageAuthOrderModel(BaseModel):
    order_id: UUID
    how: str
    """`linked` by a person, or `carried` forward to a later order."""
    linked_at: datetime
    linked_by: UUID | None


class CoverageAuthUseModel(BaseModel):
    hcpcs: str
    units: int
    """Negative: units given back."""
    order_id: UUID | None
    service_date: str
    at: datetime
    by: UUID | None


class CoverageAuthOrderUnitsModel(BaseModel):
    order_id: UUID | None
    """None: units not named to an order."""
    units: int


class CoverageAuthPeriodUnitsModel(BaseModel):
    starts: str
    """The first day of the period."""
    used: int
    remaining: int | None


class CoverageAuthUsageModel(BaseModel):
    hcpcs: str
    by_order: list[CoverageAuthOrderUnitsModel]
    by_period: list[CoverageAuthPeriodUnitsModel]
    """Newest first. Empty for a line with no period."""


class CoverageAuthLogModel(BaseModel):
    at: datetime
    channel: str
    """`portal`, `fax`, `phone`, `email` or `mail`."""
    action: str
    result: str
    status: str | None
    reference: str
    contact: str
    by: UUID | None
    note: str


class CoverageWarningModel(BaseModel):
    kind: str
    """`expires_soon`, `expired` or `over_used`."""
    text: str
    hcpcs: str


class CoverageAuthorizationModel(BaseModel):
    id: UUID
    case_id: UUID | None
    order_id: UUID
    kind: str
    payer_id: str
    payer_name: str
    channel: str
    status: str
    linked_to: UUID | None
    superseded_by: UUID | None = None
    """The renewal whose approval replaced this one."""
    reference: str
    number: str
    submitted_at: datetime | None
    decided_on: str
    starts: str
    ends: str
    units: int | None
    appeal_by: str
    checks: int
    next_check: datetime | None
    source: str
    created_at: datetime
    updated_at: datetime
    assignee_id: UUID | None = None
    """The person working the request."""
    services: str = ""
    authorized_by: str = ""
    """Who at the payer authorized it."""

    @classmethod
    def of(cls, auth: Authorization) -> CoverageAuthorizationModel:
        return cls(
            id=auth.id,
            case_id=auth.case_id,
            order_id=auth.order_id,
            kind=auth.kind,
            payer_id=auth.payer_id,
            payer_name=auth.payer_name,
            channel=auth.channel,
            status=auth.status,
            linked_to=auth.linked_to,
            superseded_by=auth.superseded_by,
            reference=auth.reference,
            number=auth.number,
            submitted_at=auth.submitted_at,
            decided_on=auth.decided_on,
            starts=auth.starts,
            ends=auth.ends,
            units=auth.units,
            appeal_by=auth.appeal_by,
            checks=auth.checks,
            next_check=auth.next_check,
            source=auth.source,
            created_at=auth.created_at,
            updated_at=auth.updated_at,
            assignee_id=auth.assignee_id,
            services=auth.services,
            authorized_by=auth.authorized_by,
        )


class CoverageAuthorizationResponse(BaseModel):
    authorization: CoverageAuthorizationModel
    denial_reason: str
    asked_for: str
    comments: str = ""
    """A person's comments on the request."""
    lines: list[CoverageAuthLineModel]
    log: list[CoverageAuthLogModel]
    """Newest first."""
    warnings: list[CoverageWarningModel]
    orders: list[CoverageAuthOrderModel] = Field(default_factory=list[CoverageAuthOrderModel])
    """The other orders this authorization covers, beside its own."""
    uses: list[CoverageAuthUseModel] = Field(default_factory=list[CoverageAuthUseModel])
    """Every use of its units, oldest first."""
    usage: list[CoverageAuthUsageModel] = Field(default_factory=list[CoverageAuthUsageModel])
    """Each billing code's units by order and by period."""

    @classmethod
    def of(cls, view: AuthorizationView) -> CoverageAuthorizationResponse:
        auth = view.authorization
        return cls(
            orders=[
                CoverageAuthOrderModel(
                    order_id=link.order_id,
                    how=link.how,
                    linked_at=link.linked_at,
                    linked_by=link.linked_by,
                )
                for link in view.orders
            ],
            uses=[
                CoverageAuthUseModel(
                    hcpcs=use.hcpcs,
                    units=use.units,
                    order_id=use.order_id,
                    service_date=use.service_date,
                    at=use.at,
                    by=use.by,
                )
                for use in view.uses
            ],
            usage=[
                CoverageAuthUsageModel(
                    hcpcs=line.hcpcs,
                    by_order=[
                        CoverageAuthOrderUnitsModel(order_id=order, units=units)
                        for order, units in line.by_order
                    ],
                    by_period=[
                        CoverageAuthPeriodUnitsModel(starts=starts, used=used, remaining=left)
                        for starts, used, left in line.by_period
                    ],
                )
                for line in view.usage
            ],
            authorization=CoverageAuthorizationModel.of(auth),
            denial_reason=auth.denial_reason,
            asked_for=auth.asked_for,
            comments=auth.comments,
            lines=[CoverageAuthLineModel.of(line) for line in view.lines],
            log=[
                CoverageAuthLogModel(
                    at=line.at,
                    channel=line.channel,
                    action=line.action,
                    result=line.result,
                    status=line.status,
                    reference=line.reference,
                    contact=line.contact,
                    by=line.by,
                    note=line.note,
                )
                for line in view.log
            ],
            warnings=[
                CoverageWarningModel(kind=w.kind, text=w.text, hcpcs=w.hcpcs) for w in view.warnings
            ],
        )


class CoverageAuthorizationsResponse(BaseModel):
    authorizations: list[CoverageAuthorizationModel]
    total: int


class CoverageAuthLineBody(BaseModel):
    hcpcs: str = Field(max_length=5)
    units_approved: int | None = None
    period: Literal["", "month", "quarter", "year"] = ""
    """When the payer allows units per month, quarter or year."""
    units_per_period: int | None = None


def _lines(lines: list[CoverageAuthLineBody]) -> list[AuthLine]:
    return [
        AuthLine(
            id=_NOBODY,
            tenant_id=_NOBODY,
            authorization_id=_NOBODY,
            hcpcs=line.hcpcs,
            units_approved=line.units_approved,
            period=line.period,
            units_per_period=line.units_per_period,
        )
        for line in lines
    ]


class CoverageAuthorizationChangeBody(BaseModel):
    reference: str = Field(default="", max_length=80)
    number: str = Field(default="", max_length=80)
    starts: str = Field(default="", max_length=10)
    ends: str = Field(default="", max_length=10)
    units: int | None = None


class CoverageAuthorizationDetailsBody(CoverageAuthorizationChangeBody):
    """A change, with the working details. A detail left out is kept as it is; a null
    `assignee_id` takes the request off whoever has it."""

    assignee_id: UUID | None = None
    services: str | None = Field(default=None, max_length=200)
    authorized_by: str | None = Field(default=None, max_length=120)
    comments: str | None = Field(default=None, max_length=2000)

    def details(self) -> AuthDetails | None:
        given = self.model_fields_set
        if not given & {"assignee_id", "services", "authorized_by", "comments"}:
            return None
        return AuthDetails(
            assign="assignee_id" in given,
            assignee_id=self.assignee_id,
            services=self.services,
            authorized_by=self.authorized_by,
            comments=self.comments,
        )


class NewCoverageAuthorizationBody(CoverageAuthorizationChangeBody):
    order_id: UUID
    """The order the authorization is for. Kept as an id, with no key to the order."""
    payer_id: str = Field(min_length=1, max_length=40)
    kind: Literal["first", "resubmission", "appeal", "renewal"] = "first"
    channel: Literal["portal", "fax", "phone"] = "portal"
    linked_to: UUID | None = None
    lines: list[CoverageAuthLineBody] = Field(default_factory=list, max_length=50)

    def authorization(self) -> Authorization:
        kind: AuthKind = self.kind
        channel: AuthChannel = self.channel
        return Authorization(
            id=_NOBODY,
            tenant_id=_NOBODY,
            case_id=None,
            order_id=self.order_id,
            kind=kind,
            payer_id=self.payer_id,
            payer_name="",
            channel=channel,
            status="drafted",
            created_at=_EPOCH,
            updated_at=_EPOCH,
            linked_to=self.linked_to,
            reference=self.reference,
            number=self.number,
            starts=self.starts,
            ends=self.ends,
            units=self.units,
        )


class CoverageAuthLinesBody(BaseModel):
    lines: list[CoverageAuthLineBody] = Field(max_length=50)


class CoverageAuthStatusBody(BaseModel):
    """A status a person records: what the payer said, or that the request was sent or
    cancelled."""

    status: Literal["submitted", "pending", "approved", "denied", "more_info", "cancelled"]
    note: str = Field(default="", max_length=2000)
    reference: str = Field(default="", max_length=80)
    number: str = Field(default="", max_length=80)
    decided_on: str = Field(default="", max_length=10)
    starts: str = Field(default="", max_length=10)
    ends: str = Field(default="", max_length=10)
    units: int | None = None
    reason: str = Field(default="", max_length=2000)
    """For a denial: the payer's reason."""
    asked_for: str = Field(default="", max_length=2000)
    """For more information needed: what the payer asked for."""

    def decision(self) -> Decision:
        status: AuthStatus = self.status
        return Decision(
            status=status,
            note=self.note,
            reference=self.reference,
            number=self.number,
            decided_on=self.decided_on,
            starts=self.starts,
            ends=self.ends,
            units=self.units,
            reason=self.reason,
            asked_for=self.asked_for,
        )


class CoverageUnitsBody(BaseModel):
    hcpcs: str = Field(max_length=5)
    units: int = Field(ge=-9999, le=9999)
    """Units used; a negative number gives units back."""
    order_id: UUID | None = None
    """The order the units were used for: the authorization's own or one linked to it."""
    service_date: str = Field(default="", max_length=10)
    """YYYY-MM-DD, inside the authorization's dates. Empty: today, for the period count."""


@router.get("/authorizations", **SEE)
async def list_coverage_authorizations(
    client: Client,
    order_id: UUID | None = None,
    status: Annotated[str, Query(max_length=20)] = "",
    number: Annotated[str, Query(max_length=80)] = "",
    limit: Limit = 50,
    offset: Offset = 0,
) -> CoverageAuthorizationsResponse:
    """An order's authorizations, or those in a status or with a number, newest first."""
    found, total = await client.need_authorizations().page(
        client.tenant_id,
        order_id=order_id,
        status=status,
        number=number,
        limit=limit,
        offset=offset,
    )
    return CoverageAuthorizationsResponse(
        authorizations=[CoverageAuthorizationModel.of(auth) for auth in found], total=total
    )


@router.get("/authorizations/{authorization_id}", **SEE)
async def get_coverage_authorization(
    authorization_id: UUID, client: Client
) -> CoverageAuthorizationResponse:
    view = await client.need_authorizations().view(client.tenant_id, authorization_id)
    return CoverageAuthorizationResponse.of(view)


@router.post("/authorizations", **CHANGE_RECORDS)
async def add_coverage_authorization(
    body: NewCoverageAuthorizationBody, client: Client
) -> CoverageAuthorizationResponse:
    view = await client.need_authorizations().add(
        client.tenant_id, client.user_id, body.authorization(), _lines(body.lines)
    )
    return CoverageAuthorizationResponse.of(view)


@router.put("/authorizations/{authorization_id}", **CHANGE_RECORDS)
async def change_coverage_authorization(
    authorization_id: UUID, body: CoverageAuthorizationDetailsBody, client: Client
) -> CoverageAuthorizationResponse:
    changes = Authorization(
        id=_NOBODY,
        tenant_id=_NOBODY,
        case_id=None,
        order_id=_NOBODY,
        kind="first",
        payer_id="",
        payer_name="",
        channel="portal",
        status="drafted",
        created_at=_EPOCH,
        updated_at=_EPOCH,
        reference=body.reference,
        number=body.number,
        starts=body.starts,
        ends=body.ends,
        units=body.units,
    )
    view = await client.need_authorizations().change(
        client.tenant_id, client.user_id, authorization_id, changes, body.details()
    )
    return CoverageAuthorizationResponse.of(view)


@router.put("/authorizations/{authorization_id}/lines", **CHANGE_RECORDS)
async def set_coverage_authorization_lines(
    authorization_id: UUID, body: CoverageAuthLinesBody, client: Client
) -> CoverageAuthorizationResponse:
    view = await client.need_authorizations().set_lines(
        client.tenant_id, client.user_id, authorization_id, _lines(body.lines)
    )
    return CoverageAuthorizationResponse.of(view)


@router.post("/authorizations/{authorization_id}/status", **DECIDE)
async def move_coverage_authorization(
    authorization_id: UUID, body: CoverageAuthStatusBody, client: Client
) -> CoverageAuthorizationResponse:
    view = await client.need_authorizations().decide(
        client.tenant_id, client.user_id, authorization_id, body.decision()
    )
    return CoverageAuthorizationResponse.of(view)


@router.post("/authorizations/{authorization_id}/renewals", **CHANGE_RECORDS)
async def renew_coverage_authorization(
    authorization_id: UUID, client: Client
) -> CoverageAuthorizationResponse:
    """A renewal of an approval, as a draft starting with its billing codes."""
    view = await client.need_authorizations().renew(
        client.tenant_id, client.user_id, authorization_id
    )
    return CoverageAuthorizationResponse.of(view)


@router.post("/authorizations/{authorization_id}/units", **CHANGE_RECORDS)
async def use_coverage_authorization_units(
    authorization_id: UUID, body: CoverageUnitsBody, client: Client
) -> CoverageAuthorizationResponse:
    """Units of one code used on an approved authorization. More than remain is refused."""
    view = await client.need_authorizations().use_units(
        client.tenant_id,
        client.user_id,
        authorization_id,
        body.hcpcs,
        body.units,
        order_id=body.order_id,
        service_date=body.service_date,
    )
    return CoverageAuthorizationResponse.of(view)


class CoverageAuthOrderBody(BaseModel):
    order_id: UUID


@router.post("/authorizations/{authorization_id}/orders", **CHANGE_RECORDS)
async def link_coverage_authorization_order(
    authorization_id: UUID, body: CoverageAuthOrderBody, client: Client
) -> CoverageAuthorizationResponse:
    """One authorization on several orders: another order is covered by it too."""
    view = await client.need_authorizations().link_order(
        client.tenant_id, client.user_id, authorization_id, body.order_id
    )
    return CoverageAuthorizationResponse.of(view)


@router.post("/authorizations/{authorization_id}/orders/{order_id}/unlink", **CHANGE_RECORDS)
async def unlink_coverage_authorization_order(
    authorization_id: UUID, order_id: UUID, client: Client
) -> CoverageAuthorizationResponse:
    """An order linked by mistake is taken off; not its own order, nor one units were used
    for."""
    view = await client.need_authorizations().unlink_order(
        client.tenant_id, client.user_id, authorization_id, order_id
    )
    return CoverageAuthorizationResponse.of(view)


@router.post("/authorizations/{authorization_id}/carry-forward", **CHANGE_RECORDS)
async def carry_coverage_authorization_forward(
    authorization_id: UUID, body: CoverageAuthOrderBody, client: Client
) -> CoverageAuthorizationResponse:
    """An approval still in force covers a later order too (a resupply or a re-order)."""
    view = await client.need_authorizations().link_order(
        client.tenant_id, client.user_id, authorization_id, body.order_id, how="carried"
    )
    return CoverageAuthorizationResponse.of(view)


class CoverageCommunicationBody(BaseModel):
    """What was sent to or received from the payer, how and when, a call, or a note."""

    channel: Literal["portal", "fax", "phone", "email", "mail"]
    action: Literal["sent", "received", "call", "note"]
    at: datetime
    """When it was sent, received or said. Not in the future."""
    what: str = Field(min_length=1, max_length=500)
    contact: str = Field(default="", max_length=120)
    reference: str = Field(default="", max_length=80)
    note: str = Field(default="", max_length=2000)


@router.post("/authorizations/{authorization_id}/communications", **CHANGE_RECORDS)
async def add_coverage_authorization_communication(
    authorization_id: UUID, body: CoverageCommunicationBody, client: Client
) -> CoverageAuthorizationResponse:
    """A line in the authorization's communication log, kept with who recorded it. The
    note is sealed."""
    channel: LogChannel = body.channel
    action: LogAction = body.action
    at = body.at if body.at.tzinfo is not None else body.at.replace(tzinfo=UTC)
    view = await client.need_authorizations().communicate(
        client.tenant_id,
        client.user_id,
        authorization_id,
        Communication(
            channel=channel,
            action=action,
            at=at,
            what=body.what,
            contact=body.contact,
            reference=body.reference,
            note=body.note,
        ),
    )
    return CoverageAuthorizationResponse.of(view)


class CoverageSetupProblemModel(BaseModel):
    authorization_id: UUID
    number: str
    problem: str


class CoverageSetupCheckResponse(BaseModel):
    day: str
    ok: bool
    """An approved authorization of the order (its own or linked) covers the setup day."""
    problems: list[CoverageSetupProblemModel]
    """When not ok: why each approved authorization of the order does not cover it."""


@router.get("/setup-check", **SEE)
async def check_coverage_setup_day(
    client: Client, order_id: UUID, day: date
) -> CoverageSetupCheckResponse:
    """Whether the order's setup day is inside an approved authorization's dates, as the
    order check `authorization_dates` asks."""
    found = await client.need_authorizations().setup_check(client.tenant_id, order_id, day)
    return CoverageSetupCheckResponse(
        day=found.day.isoformat(),
        ok=found.ok,
        problems=[
            CoverageSetupProblemModel(authorization_id=auth.id, number=auth.number, problem=text)
            for auth, text in found.problems
        ],
    )
