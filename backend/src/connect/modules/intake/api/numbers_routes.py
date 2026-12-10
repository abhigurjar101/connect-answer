"""Intake's numbers report and its usage over HTTP: `/tenants/{id}/intake/report` and
`/tenants/{id}/intake/usage`.

The report needs Intake's reports read permission, like the numbers it extends. Usage is
on Intake's Settings, so it needs Intake's settings read permission. Neither writes
anything, and usage sets no price.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from connect.modules.intake.api.dependencies import ClientIntake, get_client_intake
from connect.modules.intake.api.permissions import SEE_REPORTS, SEE_SETTINGS
from connect.modules.intake.application.numbers import ORDERS_PAGE, IntakeNumbers, Report, Usage
from connect.modules.intake.domain.numbers import UNIT_LABEL, UNIT_MEANS, UNITS, rejection_of
from connect.modules.intake.domain.orders import DOCUMENT_LABEL
from connect.modules.intake.domain.workflow import STAGE_LABEL
from connect.platform.common.errors import ServiceUnavailableError

router = APIRouter(prefix="/tenants/{tenant_id}/intake", tags=["intake"])

Viewer = Annotated[ClientIntake, Depends(get_client_intake)]

FAX_KIND_LABEL: dict[str, str] = {
    "new_order": "New order",
    "authorization_reply": "Prior authorization reply",
    "other": "Other",
    "records_request": "Records request",
    "signed_form": "Signed form returned",
    "remittance": "Remittance or EOB",
    "payer_letter": "Payer letter",
    "marketing_junk": "Junk or marketing",
}


def _numbers(client: ClientIntake) -> IntakeNumbers:
    if client.numbers is None:
        raise ServiceUnavailableError("the numbers are not set up here")
    return client.numbers


class CountModel(BaseModel):
    key: str
    label: str
    count: int


class SpreadModel(BaseModel):
    count: int
    median: float | None
    p90: float | None
    average: float | None


class StageTimeModel(BaseModel):
    stage: str
    label: str
    stays: int
    median_minutes: float | None
    p90_minutes: float | None


class EligibilityWeekModel(BaseModel):
    payer_id: str
    payer: str
    week: date
    checks: int
    issues: int


class PayerLineModel(BaseModel):
    payer_id: str
    payer: str
    sent: int
    approved_percent: int | None
    denied_percent: int | None
    median_days: float | None
    eligibility_checks: int
    eligibility_issues: int


class DenialModel(BaseModel):
    authorization_id: UUID
    case_id: UUID | None
    payer: str
    reason: str
    bucket: str


class SourceLineModel(BaseModel):
    source: str
    label: str
    orders: int
    incomplete: int
    incomplete_percent: int | None


class OrderNowModel(BaseModel):
    case_id: UUID
    number: str
    patient: str
    items: list[str]
    payer_id: str
    payer: str
    source: str
    status: str
    stage: str
    days_waiting: int
    assigned_to: UUID | None


class RevenueModel(BaseModel):
    cents: int
    orders: int
    unpriced: int
    by_stage: list[CountModel]
    """Each blocked step: `count` is its orders; the value is in `cents_by_stage`."""
    cents_by_stage: dict[str, int]


class FaxCountsModel(BaseModel):
    received: int
    by_email: int
    uploaded: int
    sorted: int
    failed: int
    rejected: int
    copies: int
    pages: int


class OrderCountsModel(BaseModel):
    opened: int
    with_order: int
    finished: int
    untouched: int


class ReportResponse(BaseModel):
    """Intake's numbers for a period, with what each one means."""

    start: date
    end: date
    time_zone: str
    filtered: bool
    faxes: FaxCountsModel
    fax_kinds: list[CountModel]
    document_kinds: list[CountModel]
    orders: OrderCountsModel
    exception_percent: int | None
    touchless_percent: int | None
    first_time_percent: int | None
    first_decided: int
    turnaround_hours: SpreadModel
    ready_days: SpreadModel
    stage_times: list[StageTimeModel]
    history_from: datetime | None
    eligibility: list[EligibilityWeekModel]
    payers: list[PayerLineModel]
    rejections: list[CountModel]
    denials: list[DenialModel]
    sources: list[SourceLineModel]
    stuck: list[CountModel]
    orders_now: list[OrderNowModel]
    """One page of the open orders, the longest waiting first."""
    revenue: RevenueModel
    means: dict[str, str]
    orders_total: int = 0
    """Open orders with the filters, in all. `stuck` and `revenue` count every one."""
    orders_offset: int = 0

    @classmethod
    def of(cls, report: Report) -> ReportResponse:
        names = report.payer_names

        def spread(value: object) -> SpreadModel:
            return SpreadModel.model_validate(value, from_attributes=True)

        return cls(
            start=report.start,
            end=report.end,
            time_zone=report.time_zone,
            filtered=report.filtered,
            faxes=FaxCountsModel.model_validate(report.faxes, from_attributes=True),
            fax_kinds=[
                CountModel(key=c.key, label=FAX_KIND_LABEL.get(c.key, c.key), count=c.count)
                for c in report.fax_kinds
            ],
            document_kinds=[
                CountModel(
                    key=c.key,
                    label=next((v for k, v in DOCUMENT_LABEL.items() if k == c.key), c.key),
                    count=c.count,
                )
                for c in report.document_kinds
            ],
            orders=OrderCountsModel.model_validate(report.orders, from_attributes=True),
            exception_percent=report.exception_percent,
            touchless_percent=report.touchless_percent,
            first_time_percent=report.first_time_percent,
            first_decided=sum(line.first_decided for line in report.auths),
            turnaround_hours=spread(report.turnaround),
            ready_days=spread(report.ready_days),
            stage_times=[
                StageTimeModel(
                    stage=s.stage,
                    label=next((v for k, v in STAGE_LABEL.items() if k == s.stage), s.stage),
                    stays=s.stays,
                    median_minutes=s.median_minutes,
                    p90_minutes=s.p90_minutes,
                )
                for s in report.stage_times
            ],
            history_from=report.history_from,
            eligibility=[
                EligibilityWeekModel(
                    payer_id=w.payer_id,
                    payer=names.get(w.payer_id, w.payer_id) or "Not known",
                    week=w.week,
                    checks=w.checks,
                    issues=w.issues,
                )
                for w in report.eligibility
            ],
            payers=[
                PayerLineModel.model_validate(line, from_attributes=True) for line in report.payers
            ],
            rejections=[
                CountModel(key=r.key, label=r.label, count=r.count) for r in report.rejections
            ],
            denials=[
                DenialModel(
                    authorization_id=d.authorization_id,
                    case_id=d.case_id,
                    payer=names.get(d.payer_id) or d.payer_name or d.payer_id,
                    reason=d.reason,
                    bucket=rejection_of(d.reason),
                )
                for d in report.denials
            ],
            sources=[
                SourceLineModel.model_validate(line, from_attributes=True)
                for line in report.sources
            ],
            stuck=[
                CountModel(key=label, label=label, count=count) for label, count in report.stuck
            ],
            orders_now=[
                OrderNowModel(
                    case_id=o.case_id,
                    number=o.number,
                    patient=o.patient,
                    items=list(o.items),
                    payer_id=o.payer_id,
                    payer=o.payer,
                    source=o.source,
                    status=o.status,
                    stage=o.stage,
                    days_waiting=o.days_waiting,
                    assigned_to=o.assigned_to,
                )
                for o in report.orders_now
            ],
            revenue=RevenueModel(
                cents=report.revenue.cents,
                orders=report.revenue.orders,
                unpriced=report.revenue.unpriced,
                by_stage=[
                    CountModel(key=label, label=label, count=count)
                    for label, count, _cents in report.revenue.by_stage
                ],
                cents_by_stage={label: cents for label, _count, cents in report.revenue.by_stage},
            ),
            means=dict(report.means),
            orders_total=report.orders_total,
            orders_offset=report.orders_offset,
        )


class UnitModel(BaseModel):
    key: str
    label: str
    means: str


class UsageDayModel(BaseModel):
    day: date
    counts: dict[str, int]


class UsageMonthModel(BaseModel):
    month: str
    counts: dict[str, int]


class UsageResponse(BaseModel):
    """What Intake used, by the client's day and month. No price is set here."""

    start: date
    end: date
    time_zone: str
    units: list[UnitModel]
    days: list[UsageDayModel]
    months: list[UsageMonthModel]

    @classmethod
    def of(cls, usage: Usage) -> UsageResponse:
        return cls(
            start=usage.start,
            end=usage.end,
            time_zone=usage.time_zone,
            units=[UnitModel(key=u, label=UNIT_LABEL[u], means=UNIT_MEANS[u]) for u in UNITS],
            days=[
                UsageDayModel(day=d.day, counts={u: d.count(u) for u in UNITS}) for d in usage.days
            ],
            months=[UsageMonthModel(month=m, counts=c) for m, c in usage.months],
        )


@router.get("/report", **SEE_REPORTS)
async def get_intake_report(
    client: Viewer,
    start: date | None = None,
    end: date | None = None,
    payer_id: Annotated[str, Query(max_length=100)] = "",
    source: Annotated[str, Query(max_length=200)] = "",
    member: UUID | None = None,
    orders_offset: Annotated[int, Query(ge=0)] = 0,
    orders_limit: Annotated[int, Query(ge=1, le=500)] = ORDERS_PAGE,
) -> ReportResponse:
    """The numbers for the client's days `start` to `end` (the last 30 days by default),
    filtered by payer, ordering doctor or the person orders are assigned to. The open
    orders are counted, aged and valued whole; `orders_now` is the page from
    `orders_offset`, `orders_limit` long, the longest waiting first."""
    report = await _numbers(client).report(
        client.tenant_id,
        start=start,
        end=end,
        payer_id=payer_id,
        source=source,
        member=member,
        orders_offset=orders_offset,
        orders_limit=orders_limit,
    )
    return ReportResponse.of(report)


@router.get("/usage", **SEE_SETTINGS)
async def get_intake_usage(
    client: Viewer, start: date | None = None, end: date | None = None
) -> UsageResponse:
    """Each billable unit by the client's day, from the first of this month by default."""
    return UsageResponse.of(await _numbers(client).usage(client.tenant_id, start, end))
