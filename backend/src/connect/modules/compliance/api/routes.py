"""Compliance over HTTP: monitored devices, their daily usage, therapy detail, evaluations
and history, an order's devices for billing and paperwork, and the settings; and the work
around a device: the bucket counts, notes, an email to the patient, follow-ups, the
maker's system (adding the patient, its report), reports read for a person to accept,
orders made from compliance, long-term checks, a second trial and bucket upkeep.

Usage data is medical: everything here, usage included, needs `compliance.see`; every
change needs `compliance.change`; the settings need `compliance.settings.change`. Every
route names the organization in the path, the signed-in person must belong to it, and a
record of another organization is answered as not found. The serial and the device
maker's references are never returned (only whether the maker's system knows the device);
`legacy_id` is never returned and nothing is deleted.
"""

from __future__ import annotations

import base64
import binascii
from datetime import date, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.compliance.api.dependencies import ComplianceClient, get_compliance
from connect.modules.compliance.api.permissions import CHANGE, SEE, SETTINGS
from connect.modules.compliance.application.ports import Maker, OrderFacts
from connect.modules.compliance.domain.devices import (
    Device,
    DeviceIssue,
    DeviceMove,
    DeviceStatus,
    Settings,
    UsageDay,
    Window,
)
from connect.modules.compliance.domain.work import (
    FollowUp,
    LongTermCheck,
    Note,
    Report,
    Therapy,
)
from connect.platform.common.errors import ValidationError

router = APIRouter(prefix="/tenants/{tenant_id}/compliance", tags=["compliance"])

Client = Annotated[ComplianceClient, Depends(get_compliance)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]
Search = Annotated[str, Query(max_length=80)]


class ComplianceDeviceModel(BaseModel):
    id: UUID
    contact_id: UUID
    order_id: UUID
    item_code: str
    branch_id: UUID | None
    setup_on: date
    status: DeviceStatus
    status_reason: str
    has_serial: bool
    connected: bool
    """Whether the device maker's system knows the device."""
    maker: str
    """The maker's system its usage comes from, or empty."""
    fetched_through: date | None
    met_on: date | None
    created_at: datetime
    updated_at: datetime
    source: str
    trial: int
    first_trial_id: UUID | None
    removed: bool
    """Taken out of its bucket by a person: still evaluated, left off the bucket lists."""
    removed_reason: str
    removed_at: datetime | None
    enrolled_at: datetime | None
    met_order_id: UUID | None
    long_term_since: date | None
    next_check_on: date | None

    @classmethod
    def of(cls, device: Device) -> ComplianceDeviceModel:
        return cls(
            id=device.id,
            contact_id=device.contact_id,
            order_id=device.order_id,
            item_code=device.item_code,
            branch_id=device.branch_id,
            setup_on=device.setup_on,
            status=device.status,
            status_reason=device.status_reason,
            has_serial=bool(device.serial),
            connected=bool(device.device_reference),
            maker=device.maker,
            fetched_through=device.fetched_through,
            met_on=device.met_on,
            created_at=device.created_at,
            updated_at=device.updated_at,
            source=device.source,
            trial=device.trial,
            first_trial_id=device.first_trial_id,
            removed=device.removed,
            removed_reason=device.removed_reason,
            removed_at=device.removed_at,
            enrolled_at=device.enrolled_at,
            met_order_id=device.met_order_id,
            long_term_since=device.long_term_since,
            next_check_on=device.next_check_on,
        )


class ComplianceDevicesResponse(BaseModel):
    devices: list[ComplianceDeviceModel]
    """Newest setup first."""
    total: int


class ComplianceFactsModel(BaseModel):
    """What the old compliance grids showed beside a device, read from the modules around
    it (orders, coverage, scheduling, the work queue) when asked."""

    device_id: UUID
    prescriber_name: str
    prescriber_npi: str
    primary_payer_id: str
    primary_payer: str
    secondary_payer: str
    plan_type: str
    """The primary policy's plan type: the old "insurance group"."""
    technician_id: UUID | None
    technician: str
    schedule_start: datetime | None
    schedule_end: datetime | None
    warehouse_id: UUID | None
    last_note: str
    last_note_at: datetime | None
    percent: int | None
    """Days met of the days required in the newest evaluation, in percent."""
    usage_days: int
    """Days of use kept: the old "Total Days"."""
    referral_source: str
    """The order's referral source, named."""
    facility: str
    """The order's facility, named."""
    marketing_rep_id: UUID | None
    """The order's primary marketing rep (a person of the organization)."""
    stat: str
    """Whether the order is STAT: "Yes", "No" or empty."""

    @classmethod
    def of(
        cls, device: Device, facts: OrderFacts, window: Window | None, days: int
    ) -> ComplianceFactsModel:
        percent = (
            min(100, round(window.days_met * 100 / window.days_required))
            if window is not None and window.days_required
            else None
        )
        return cls(
            device_id=device.id,
            prescriber_name=facts.prescriber_name,
            prescriber_npi=facts.prescriber_npi,
            primary_payer_id=facts.primary_payer_id,
            primary_payer=facts.primary_payer,
            secondary_payer=facts.secondary_payer,
            plan_type=facts.plan_type,
            technician_id=facts.technician_id,
            technician=facts.technician,
            schedule_start=facts.schedule_start,
            schedule_end=facts.schedule_end,
            warehouse_id=facts.warehouse_id,
            last_note=facts.last_note,
            last_note_at=facts.last_note_at,
            percent=percent,
            usage_days=days,
            referral_source=facts.referral_source,
            facility=facts.facility,
            marketing_rep_id=facts.marketing_rep_id,
            stat=facts.stat,
        )


class ComplianceChoiceModel(BaseModel):
    value: str
    label: str
    count: int
    """Live devices with this choice."""


class ComplianceFiltersModel(BaseModel):
    """The dashboard filter's choices, from the live devices."""

    doctors: list[ComplianceChoiceModel]
    """By NPI."""
    branches: list[ComplianceChoiceModel]
    """By branch id; the label is empty (the branch list names them)."""
    payers: list[ComplianceChoiceModel]
    """By payer id."""
    makers: list[ComplianceChoiceModel]
    technicians: list[ComplianceChoiceModel]
    """By resource id."""
    plan_types: list[ComplianceChoiceModel]
    """The old "insurance group"."""


def _choices(pairs: list[tuple[str, str]]) -> list[ComplianceChoiceModel]:
    counted: dict[str, tuple[str, int]] = {}
    for value, label in pairs:
        if not value:
            continue
        kept = counted.get(value)
        counted[value] = (kept[0] if kept and kept[0] else label, (kept[1] if kept else 0) + 1)
    return sorted(
        (
            ComplianceChoiceModel(value=v, label=lab or v, count=n)
            for v, (lab, n) in counted.items()
        ),
        key=lambda c: c.label.lower(),
    )


class ComplianceMonitorBody(BaseModel):
    contact_id: UUID
    order_id: UUID
    item_code: str = Field(min_length=1, max_length=20)
    setup_on: date | None = None
    """The delivery day when left out."""
    patient_reference: str = Field(default="", max_length=120)
    """How the device maker's system knows the patient. Kept sealed."""
    maker: str = Field(default="", max_length=40)
    """The maker's system; the only one set up when left out."""


class ComplianceReasonBody(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class ComplianceUsageDayModel(BaseModel):
    day: date
    minutes: int = Field(ge=0, le=1440)


class ComplianceUsageRowModel(BaseModel):
    day: date
    minutes: int
    source: str
    received_at: datetime

    @classmethod
    def of(cls, row: UsageDay) -> ComplianceUsageRowModel:
        return cls(day=row.day, minutes=row.minutes, source=row.source, received_at=row.received_at)


class ComplianceUsageBody(BaseModel):
    days: list[ComplianceUsageDayModel] = Field(min_length=1, max_length=400)


class ComplianceWindowModel(BaseModel):
    id: UUID
    evaluated_at: datetime
    result: str
    window_start: date
    window_end: date
    days_required: int
    days_met: int
    rule_set_id: UUID | None
    rule_version: int
    inputs: dict[str, Any]

    @classmethod
    def of(cls, window: Window) -> ComplianceWindowModel:
        return cls(
            id=window.id,
            evaluated_at=window.evaluated_at,
            result=window.result,
            window_start=window.window_start,
            window_end=window.window_end,
            days_required=window.days_required,
            days_met=window.days_met,
            rule_set_id=window.rule_set_id,
            rule_version=window.rule_version,
            inputs=dict(window.inputs),
        )


class ComplianceMoveModel(BaseModel):
    from_status: DeviceStatus | None
    to_status: DeviceStatus
    at: datetime
    origin: str
    by_user: UUID | None
    reason: str

    @classmethod
    def of(cls, move: DeviceMove) -> ComplianceMoveModel:
        return cls(
            from_status=move.from_status,
            to_status=move.to_status,
            at=move.at,
            origin=move.origin,
            by_user=move.by_user,
            reason=move.reason,
        )


class ComplianceOrderModel(BaseModel):
    """What billing and paperwork read: whether each device of the order met its pattern."""

    order_id: UUID
    met: bool
    """Every live device of the order met its pattern (false with none)."""
    devices: list[ComplianceDeviceModel]


class ComplianceMakerModel(BaseModel):
    name: str
    label: str
    set_up: bool
    """False: "not set up" (the client's account at the maker is not in the secret store)."""

    @classmethod
    def of(cls, maker: Maker) -> ComplianceMakerModel:
        return cls(name=maker.name, label=maker.label, set_up=maker.system is not None)


class ComplianceSettingsModel(BaseModel):
    coaching: bool
    alerts: bool
    connected: bool
    """Whether a device maker's system can be set up here."""
    follow_up_days: dict[str, int]
    order_when_met: bool
    met_order_type: str
    met_order_codes: list[str]
    long_term: bool
    long_term_every_days: int
    long_term_orders: bool
    report_every_days: int
    reads_reports: bool
    """Whether reports can be read here (documents and a reader are connected)."""

    @classmethod
    def of(
        cls, settings: Settings, connected: bool, reads_reports: bool
    ) -> ComplianceSettingsModel:
        return cls(
            coaching=settings.coaching,
            alerts=settings.alerts,
            connected=connected,
            follow_up_days=dict(settings.follow_up_days),
            order_when_met=settings.order_when_met,
            met_order_type=settings.met_order_type,
            met_order_codes=list(settings.met_order_codes),
            long_term=settings.long_term,
            long_term_every_days=settings.long_term_every_days,
            long_term_orders=settings.long_term_orders,
            report_every_days=settings.report_every_days,
            reads_reports=reads_reports,
        )


class ComplianceSettingsBody(BaseModel):
    coaching: bool = False
    alerts: bool = True
    follow_up_days: dict[str, int] | None = None
    """Days after a device enters each bucket that a follow-up is due; left out: kept."""
    order_when_met: bool | None = None
    met_order_type: str | None = Field(default=None, max_length=40)
    met_order_codes: list[str] | None = Field(default=None, max_length=10)
    long_term: bool | None = None
    long_term_every_days: int | None = Field(default=None, ge=7, le=366)
    long_term_orders: bool | None = None
    report_every_days: int | None = Field(default=None, ge=0, le=366)


class ComplianceCountsModel(BaseModel):
    monitoring: int
    at_risk: int
    met: int
    not_met: int
    error: int
    ended: int
    removed: int
    """Taken out of their bucket (not counted in their status)."""
    follow_ups_due: int
    reports_to_review: int


class ComplianceTherapyModel(BaseModel):
    day: date
    minutes: int
    ahi: float | None
    leak_median: float | None
    leak_95: float | None
    pressure_median: float | None
    pressure_95: float | None
    pressure_max: float | None
    hourly: list[int]
    settings: dict[str, str]
    received_at: datetime
    central_ai: float | None = None
    obstructive_ai: float | None = None
    unknown_ai: float | None = None
    rera_index: float | None = None

    @classmethod
    def of(cls, row: Therapy) -> ComplianceTherapyModel:
        return cls(
            day=row.day,
            minutes=row.minutes,
            ahi=row.ahi,
            leak_median=row.leak_median,
            leak_95=row.leak_95,
            pressure_median=row.pressure_median,
            pressure_95=row.pressure_95,
            pressure_max=row.pressure_max,
            hourly=list(row.hourly),
            settings=dict(row.settings),
            received_at=row.received_at,
            central_ai=row.central_ai,
            obstructive_ai=row.obstructive_ai,
            unknown_ai=row.unknown_ai,
            rera_index=row.rera_index,
        )


class ComplianceCheckModel(BaseModel):
    id: UUID
    period_start: date
    period_end: date
    checked_at: datetime
    result: str
    days_known: int
    days_counting: int
    days_required: int
    min_minutes: int
    rule_set_id: UUID | None
    rule_version: int
    order_id: UUID | None

    @classmethod
    def of(cls, check: LongTermCheck) -> ComplianceCheckModel:
        return cls(
            id=check.id,
            period_start=check.period_start,
            period_end=check.period_end,
            checked_at=check.checked_at,
            result=check.result,
            days_known=check.days_known,
            days_counting=check.days_counting,
            days_required=check.days_required,
            min_minutes=check.min_minutes,
            rule_set_id=check.rule_set_id,
            rule_version=check.rule_version,
            order_id=check.order_id,
        )


class ComplianceNoteModel(BaseModel):
    id: UUID
    device_id: UUID
    body: str
    open: bool
    created_at: datetime
    created_by: UUID | None
    closed_at: datetime | None
    closed_by: UUID | None

    @classmethod
    def of(cls, note: Note) -> ComplianceNoteModel:
        return cls(
            id=note.id,
            device_id=note.device_id,
            body=note.body,
            open=note.open,
            created_at=note.created_at,
            created_by=note.created_by,
            closed_at=note.closed_at,
            closed_by=note.closed_by,
        )


class ComplianceNoteBody(BaseModel):
    body: str = Field(min_length=1, max_length=2000)


class ComplianceEmailBody(BaseModel):
    subject: str = Field(min_length=1, max_length=150)
    body: str = Field(min_length=1, max_length=2000)


class ComplianceEmailResult(BaseModel):
    status: str
    """`sent`, `scheduled` (after the quiet hours), `blocked` (no consent) or `no_address`."""


class ComplianceFollowUpModel(BaseModel):
    id: UUID
    device_id: UUID
    due_on: date
    origin: str
    bucket: str
    note: str
    assignee_id: UUID | None
    open: bool
    created_at: datetime
    created_by: UUID | None
    done_at: datetime | None
    done_by: UUID | None
    done_note: str
    raised_at: datetime | None

    @classmethod
    def of(cls, row: FollowUp) -> ComplianceFollowUpModel:
        return cls(
            id=row.id,
            device_id=row.device_id,
            due_on=row.due_on,
            origin=row.origin,
            bucket=row.bucket,
            note=row.note,
            assignee_id=row.assignee_id,
            open=row.open,
            created_at=row.created_at,
            created_by=row.created_by,
            done_at=row.done_at,
            done_by=row.done_by,
            done_note=row.done_note,
            raised_at=row.raised_at,
        )


class ComplianceFollowUpsResponse(BaseModel):
    follow_ups: list[ComplianceFollowUpModel]
    """Soonest due first."""
    total: int


class ComplianceFollowUpBody(BaseModel):
    due_on: date
    note: str = Field(default="", max_length=1000)
    assignee_id: UUID | None = None


class ComplianceDoneBody(BaseModel):
    note: str = Field(default="", max_length=1000)


class ComplianceSecondTrialBody(BaseModel):
    setup_on: date
    reason: str = Field(default="", max_length=400)


class ComplianceMakerBody(BaseModel):
    maker: str = Field(default="", max_length=40)
    """The maker's system; the device's own, or the only one set up, when left out."""


class ComplianceReportPeriodBody(BaseModel):
    start: date | None = None
    end: date | None = None
    """Yesterday when left out; the start 30 days before."""


class ComplianceProposedDayModel(BaseModel):
    day: date
    minutes: int
    page: int
    quote: str


class ComplianceReportModel(BaseModel):
    id: UUID
    device_id: UUID
    document_id: UUID
    origin: str
    created_at: datetime
    created_by: UUID | None
    start: date | None
    end: date | None
    read_status: str
    attempts: int
    next_try_at: datetime | None
    problem: str
    proposed: list[ComplianceProposedDayModel]
    decided_at: datetime | None
    decided_by: UUID | None
    decision_note: str

    @classmethod
    def of(cls, report: Report) -> ComplianceReportModel:
        return cls(
            id=report.id,
            device_id=report.device_id,
            document_id=report.document_id,
            origin=report.origin,
            created_at=report.created_at,
            created_by=report.created_by,
            start=report.start,
            end=report.end,
            read_status=report.read_status,
            attempts=report.attempts,
            next_try_at=report.next_try_at,
            problem=report.problem,
            proposed=[
                ComplianceProposedDayModel(day=p.day, minutes=p.minutes, page=p.page, quote=p.quote)
                for p in report.proposed
            ],
            decided_at=report.decided_at,
            decided_by=report.decided_by,
            decision_note=report.decision_note,
        )


class ComplianceReportBody(BaseModel):
    """A report to read: a document already on file for the contact or the order, or a
    file uploaded now (base64, at most 25 MB) that is filed with the contact."""

    document_id: UUID | None = None
    title: str = Field(default="", max_length=200)
    content_type: str = Field(default="", max_length=100)
    data: str = Field(default="", max_length=35_000_000)


class ComplianceAcceptBody(BaseModel):
    days: list[ComplianceUsageDayModel] = Field(min_length=1, max_length=400)
    note: str = Field(default="", max_length=500)


# ---- devices ---------------------------------------------------------------------------


@router.get("/devices", **SEE)
async def list_compliance_devices(
    client: Client,
    q: Search = "",
    status: Annotated[list[DeviceStatus] | None, Query()] = None,
    contact_id: UUID | None = None,
    order_id: UUID | None = None,
    setup_from: date | None = None,
    setup_to: date | None = None,
    removed: bool | None = None,
    issue: DeviceIssue | None = None,
    branch_id: UUID | None = None,
    maker: Annotated[str | None, Query(max_length=40)] = None,
    prescriber_npi: Annotated[str, Query(max_length=10)] = "",
    payer_id: Annotated[str, Query(max_length=40)] = "",
    plan_type: Annotated[str, Query(max_length=60)] = "",
    technician_id: UUID | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> ComplianceDevicesResponse:
    """`issue` is one of the old dashboard's other buckets (no data, ad hoc, therapy, AHI,
    central apnoea, initial, long term, no issue). The doctor, branch, payer, maker,
    technician and plan type are the dashboard filter's."""
    found, total = await client.compliance.devices(
        client.tenant_id,
        q=q,
        statuses=status or (),
        contact_id=contact_id,
        order_id=order_id,
        setup_from=setup_from,
        setup_to=setup_to,
        limit=limit,
        offset=offset,
        removed=removed,
        issue=issue,
        branch_id=branch_id,
        maker=maker,
        prescriber_npi=prescriber_npi.strip(),
        payer_id=payer_id.strip(),
        plan_type=plan_type.strip(),
        technician_id=technician_id,
    )
    return ComplianceDevicesResponse(
        devices=[ComplianceDeviceModel.of(d) for d in found], total=total
    )


@router.post("/devices", **CHANGE)
async def add_compliance_device(
    body: ComplianceMonitorBody, client: Client
) -> ComplianceDeviceModel:
    return ComplianceDeviceModel.of(
        await client.compliance.monitor(
            client.tenant_id,
            client.user_id,
            contact_id=body.contact_id,
            order_id=body.order_id,
            item_code=body.item_code,
            setup_on=body.setup_on,
            patient_reference=body.patient_reference,
            maker=body.maker,
        )
    )


@router.get("/device-facts", **SEE)
async def list_compliance_device_facts(
    client: Client,
    device_id: Annotated[list[UUID], Query(min_length=1, max_length=200)],
) -> list[ComplianceFactsModel]:
    """For each device named: the insurance, doctor, technician, delivery window, newest
    note, compliance percentage and days of use the old grids showed, and the order's
    referral source, facility, marketing rep and STAT."""
    rows = await client.compliance.device_facts(client.tenant_id, device_id)
    return [ComplianceFactsModel.of(d, f, w, n) for d, f, w, n in rows]


@router.get("/filters", **SEE)
async def get_compliance_filters(client: Client) -> ComplianceFiltersModel:
    rows = await client.compliance.filter_choices(client.tenant_id)
    labels = {m.name: m.label for m in await client.compliance.makers(client.tenant_id)}
    return ComplianceFiltersModel(
        doctors=_choices([(f.prescriber_npi, f.prescriber_name) for _d, f in rows]),
        branches=_choices([(str(d.branch_id) if d.branch_id else "", "") for d, _f in rows]),
        payers=_choices([(f.primary_payer_id, f.primary_payer) for _d, f in rows]),
        makers=_choices([(d.maker, labels.get(d.maker, d.maker)) for d, _f in rows]),
        technicians=_choices(
            [(str(f.technician_id) if f.technician_id else "", f.technician) for _d, f in rows]
        ),
        plan_types=_choices([(f.plan_type, f.plan_type) for _d, f in rows]),
    )


@router.get("/counts", **SEE)
async def get_compliance_counts(
    client: Client, branch_id: UUID | None = None
) -> ComplianceCountsModel:
    """The dashboard: devices in each bucket, follow-ups due and reports to review."""
    found = await client.compliance.counts(client.tenant_id, branch_id)
    return ComplianceCountsModel(**{k: found.get(k, 0) for k in ComplianceCountsModel.model_fields})


@router.get("/makers", **SEE)
async def list_compliance_makers(client: Client) -> list[ComplianceMakerModel]:
    return [ComplianceMakerModel.of(m) for m in await client.compliance.makers(client.tenant_id)]


@router.get("/devices/{device_id}", **SEE)
async def get_compliance_device(device_id: UUID, client: Client) -> ComplianceDeviceModel:
    return ComplianceDeviceModel.of(await client.compliance.device(client.tenant_id, device_id))


@router.get("/devices/{device_id}/usage", **SEE)
async def list_compliance_usage(
    device_id: UUID, client: Client, start: date | None = None, end: date | None = None
) -> list[ComplianceUsageRowModel]:
    rows = await client.compliance.usage(client.tenant_id, device_id, start, end)
    return [ComplianceUsageRowModel.of(r) for r in rows]


@router.post("/devices/{device_id}/usage", **CHANGE)
async def add_compliance_usage(
    device_id: UUID, body: ComplianceUsageBody, client: Client
) -> ComplianceDeviceModel:
    """Usage typed from a report; a day given again replaces the one kept."""
    return ComplianceDeviceModel.of(
        await client.compliance.record_usage(
            client.tenant_id, device_id, [(d.day, d.minutes) for d in body.days]
        )
    )


@router.get("/devices/{device_id}/therapy", **SEE)
async def list_compliance_therapy(
    device_id: UUID, client: Client, start: date | None = None, end: date | None = None
) -> list[ComplianceTherapyModel]:
    """AHI, leak, pressures, hourly use and settings per day, from the maker's system."""
    rows = await client.compliance.therapy(client.tenant_id, device_id, start, end)
    return [ComplianceTherapyModel.of(r) for r in rows]


@router.post("/devices/{device_id}/evaluate", **CHANGE)
async def evaluate_compliance_device(device_id: UUID, client: Client) -> ComplianceDeviceModel:
    return ComplianceDeviceModel.of(await client.compliance.evaluate(client.tenant_id, device_id))


@router.post("/devices/{device_id}/end", **CHANGE)
async def end_compliance_device(
    device_id: UUID, body: ComplianceReasonBody, client: Client
) -> ComplianceDeviceModel:
    return ComplianceDeviceModel.of(
        await client.compliance.end(client.tenant_id, client.user_id, device_id, body.reason)
    )


@router.post("/devices/{device_id}/error", **CHANGE)
async def error_compliance_device(
    device_id: UUID, body: ComplianceReasonBody, client: Client
) -> ComplianceDeviceModel:
    """Move to error: the device's data is wrong; not fetched or evaluated until put back."""
    return ComplianceDeviceModel.of(
        await client.compliance.to_error(client.tenant_id, client.user_id, device_id, body.reason)
    )


@router.post("/devices/{device_id}/restore", **CHANGE)
async def restore_compliance_device(device_id: UUID, client: Client) -> ComplianceDeviceModel:
    return ComplianceDeviceModel.of(
        await client.compliance.restore(client.tenant_id, client.user_id, device_id)
    )


@router.post("/devices/{device_id}/remove", **CHANGE)
async def remove_compliance_device(
    device_id: UUID, body: ComplianceReasonBody, client: Client
) -> ComplianceDeviceModel:
    """Take out of its bucket (an open order, say): still evaluated, off the bucket lists."""
    return ComplianceDeviceModel.of(
        await client.compliance.remove(client.tenant_id, client.user_id, device_id, body.reason)
    )


@router.post("/devices/{device_id}/return", **CHANGE)
async def return_compliance_device(device_id: UUID, client: Client) -> ComplianceDeviceModel:
    return ComplianceDeviceModel.of(
        await client.compliance.put_in_bucket(client.tenant_id, client.user_id, device_id)
    )


@router.post("/devices/{device_id}/long-term", **CHANGE)
async def mark_compliance_long_term(device_id: UUID, client: Client) -> ComplianceDeviceModel:
    """The old "Mark as Long Term": a met device goes to long-term tracking now."""
    return ComplianceDeviceModel.of(
        await client.compliance.mark_long_term(client.tenant_id, client.user_id, device_id)
    )


@router.post("/devices/{device_id}/second-trial", **CHANGE)
async def start_compliance_second_trial(
    device_id: UUID, body: ComplianceSecondTrialBody, client: Client
) -> ComplianceDeviceModel:
    """After a not met result: ends the first trial and starts a second from the new setup
    day, linked to the first. Answers the new device."""
    return ComplianceDeviceModel.of(
        await client.compliance.second_trial(
            client.tenant_id, client.user_id, device_id, setup_on=body.setup_on, reason=body.reason
        )
    )


@router.post("/devices/{device_id}/maker", **CHANGE)
async def add_compliance_device_at_maker(
    device_id: UUID, body: ComplianceMakerBody, client: Client
) -> ComplianceDeviceModel:
    """Add the patient and the device at the maker's system."""
    return ComplianceDeviceModel.of(
        await client.compliance.add_at_maker(
            client.tenant_id, client.user_id, device_id, body.maker
        )
    )


@router.post("/devices/{device_id}/maker-report", **CHANGE)
async def download_compliance_maker_report(
    device_id: UUID, body: ComplianceReportPeriodBody, client: Client
) -> ComplianceReportModel:
    """Fetch the maker's compliance report and file it with the contact and the order."""
    return ComplianceReportModel.of(
        await client.compliance.download_report(
            client.tenant_id, client.user_id, device_id, start=body.start, end=body.end
        )
    )


@router.post("/devices/{device_id}/order", **CHANGE)
async def make_compliance_order(device_id: UUID, client: Client) -> ComplianceDeviceModel:
    """Make the follow-on order of a device that met its pattern. Made once."""
    return ComplianceDeviceModel.of(
        await client.compliance.make_order(client.tenant_id, client.user_id, device_id)
    )


@router.get("/devices/{device_id}/windows", **SEE)
async def list_compliance_windows(
    device_id: UUID, client: Client, limit: Limit = 50
) -> list[ComplianceWindowModel]:
    found = await client.compliance.windows(client.tenant_id, device_id, limit)
    return [ComplianceWindowModel.of(w) for w in found]


@router.get("/devices/{device_id}/history", **SEE)
async def list_compliance_history(device_id: UUID, client: Client) -> list[ComplianceMoveModel]:
    found = await client.compliance.history(client.tenant_id, device_id)
    return [ComplianceMoveModel.of(m) for m in found]


@router.get("/devices/{device_id}/checks", **SEE)
async def list_compliance_checks(device_id: UUID, client: Client) -> list[ComplianceCheckModel]:
    found = await client.compliance.checks(client.tenant_id, device_id)
    return [ComplianceCheckModel.of(c) for c in found]


# ---- reports ---------------------------------------------------------------------------


@router.get("/devices/{device_id}/reports", **SEE)
async def list_compliance_reports(device_id: UUID, client: Client) -> list[ComplianceReportModel]:
    found = await client.compliance.reports(client.tenant_id, device_id)
    return [ComplianceReportModel.of(r) for r in found]


@router.post("/devices/{device_id}/reports", **CHANGE)
async def add_compliance_report(
    device_id: UUID, body: ComplianceReportBody, client: Client
) -> ComplianceReportModel:
    """Give a maker's report to be read. The days read are only proposed."""
    data = b""
    if body.document_id is None:
        try:
            data = base64.b64decode(body.data, validate=True)
        except binascii.Error, ValueError:
            raise ValidationError("the file could not be read") from None
    return ComplianceReportModel.of(
        await client.compliance.add_report(
            client.tenant_id,
            client.user_id,
            device_id,
            document_id=body.document_id,
            title=body.title,
            data=data,
            content_type=body.content_type,
        )
    )


@router.post("/reports/{report_id}/read", **CHANGE)
async def read_compliance_report(report_id: UUID, client: Client) -> ComplianceReportModel:
    return ComplianceReportModel.of(
        await client.compliance.read_again(client.tenant_id, client.user_id, report_id)
    )


@router.post("/reports/{report_id}/accept", **CHANGE)
async def accept_compliance_report(
    report_id: UUID, body: ComplianceAcceptBody, client: Client
) -> ComplianceReportModel:
    """Keep the days (as the person corrected them) as usage from a report."""
    return ComplianceReportModel.of(
        await client.compliance.accept_report(
            client.tenant_id,
            client.user_id,
            report_id,
            [(d.day, d.minutes) for d in body.days],
            body.note,
        )
    )


@router.post("/reports/{report_id}/reject", **CHANGE)
async def reject_compliance_report(
    report_id: UUID, body: ComplianceReasonBody, client: Client
) -> ComplianceReportModel:
    return ComplianceReportModel.of(
        await client.compliance.reject_report(
            client.tenant_id, client.user_id, report_id, body.reason
        )
    )


# ---- notes and email -------------------------------------------------------------------


@router.get("/devices/{device_id}/notes", **SEE)
async def list_compliance_notes(device_id: UUID, client: Client) -> list[ComplianceNoteModel]:
    found = await client.compliance.notes(client.tenant_id, device_id)
    return [ComplianceNoteModel.of(n) for n in found]


@router.post("/devices/{device_id}/notes", **CHANGE)
async def add_compliance_note(
    device_id: UUID, body: ComplianceNoteBody, client: Client
) -> ComplianceNoteModel:
    return ComplianceNoteModel.of(
        await client.compliance.add_note(client.tenant_id, client.user_id, device_id, body.body)
    )


@router.post("/notes/{note_id}/close", **CHANGE)
async def close_compliance_note(note_id: UUID, client: Client) -> ComplianceNoteModel:
    return ComplianceNoteModel.of(
        await client.compliance.close_note(client.tenant_id, client.user_id, note_id)
    )


@router.post("/notes/{note_id}/reopen", **CHANGE)
async def reopen_compliance_note(note_id: UUID, client: Client) -> ComplianceNoteModel:
    return ComplianceNoteModel.of(
        await client.compliance.close_note(client.tenant_id, client.user_id, note_id, closed=False)
    )


@router.post("/devices/{device_id}/email", **CHANGE)
async def email_compliance_patient(
    device_id: UUID, body: ComplianceEmailBody, client: Client
) -> ComplianceEmailResult:
    """An email the person wrote, to the contact through messaging (consent first)."""
    status = await client.compliance.email_patient(
        client.tenant_id, client.user_id, device_id, subject=body.subject, body=body.body
    )
    return ComplianceEmailResult(status=status)


# ---- follow-ups ------------------------------------------------------------------------


@router.get("/follow-ups", **SEE)
async def list_compliance_follow_ups(
    client: Client,
    device_id: UUID | None = None,
    open_only: bool = True,
    due_by: date | None = None,
    assignee_id: UUID | None = None,
    mine: bool = False,
    limit: Limit = 50,
    offset: Offset = 0,
) -> ComplianceFollowUpsResponse:
    found, total = await client.compliance.follow_ups(
        client.tenant_id,
        device_id=device_id,
        open_only=open_only,
        due_by=due_by,
        assignee_id=client.user_id if mine else assignee_id,
        limit=limit,
        offset=offset,
    )
    return ComplianceFollowUpsResponse(
        follow_ups=[ComplianceFollowUpModel.of(f) for f in found], total=total
    )


@router.post("/devices/{device_id}/follow-ups", **CHANGE)
async def add_compliance_follow_up(
    device_id: UUID, body: ComplianceFollowUpBody, client: Client
) -> ComplianceFollowUpModel:
    return ComplianceFollowUpModel.of(
        await client.compliance.add_follow_up(
            client.tenant_id,
            client.user_id,
            device_id,
            due_on=body.due_on,
            note=body.note,
            assignee_id=body.assignee_id,
        )
    )


@router.put("/follow-ups/{follow_up_id}", **CHANGE)
async def change_compliance_follow_up(
    follow_up_id: UUID, body: ComplianceFollowUpBody, client: Client
) -> ComplianceFollowUpModel:
    return ComplianceFollowUpModel.of(
        await client.compliance.change_follow_up(
            client.tenant_id,
            client.user_id,
            follow_up_id,
            due_on=body.due_on,
            note=body.note,
            assignee_id=body.assignee_id,
        )
    )


@router.post("/follow-ups/{follow_up_id}/done", **CHANGE)
async def finish_compliance_follow_up(
    follow_up_id: UUID, body: ComplianceDoneBody, client: Client
) -> ComplianceFollowUpModel:
    return ComplianceFollowUpModel.of(
        await client.compliance.finish_follow_up(
            client.tenant_id, client.user_id, follow_up_id, body.note
        )
    )


# ---- an order's devices and the settings -----------------------------------------------


@router.get("/orders/{order_id}", **SEE)
async def get_compliance_order(order_id: UUID, client: Client) -> ComplianceOrderModel:
    devices = await client.compliance.met_for_order(client.tenant_id, order_id)
    live = [d for d in devices if d.live]
    return ComplianceOrderModel(
        order_id=order_id,
        met=bool(live) and all(d.status == "met" for d in live),
        devices=[ComplianceDeviceModel.of(d) for d in devices],
    )


@router.get("/settings", **SEE)
async def get_compliance_settings(client: Client) -> ComplianceSettingsModel:
    return ComplianceSettingsModel.of(
        await client.compliance.settings(client.tenant_id),
        client.compliance.connected,
        client.compliance.reads_reports,
    )


@router.put("/settings", **SETTINGS)
async def put_compliance_settings(
    body: ComplianceSettingsBody, client: Client
) -> ComplianceSettingsModel:
    saved = await client.compliance.save_settings(
        client.tenant_id,
        client.user_id,
        coaching=body.coaching,
        alerts=body.alerts,
        follow_up_days=body.follow_up_days,
        order_when_met=body.order_when_met,
        met_order_type=body.met_order_type,
        met_order_codes=body.met_order_codes,
        long_term=body.long_term,
        long_term_every_days=body.long_term_every_days,
        long_term_orders=body.long_term_orders,
        report_every_days=body.report_every_days,
    )
    return ComplianceSettingsModel.of(
        saved, client.compliance.connected, client.compliance.reads_reports
    )
