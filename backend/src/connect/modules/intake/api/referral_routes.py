"""Intake's referral and document options over HTTP (master prompt v4, wave 3, builder G).

- `GET /tenants/{id}/intake/options`, `POST .../options/preview`, `PUT .../options`: the
  organization's options, each off until switched on; the preview changes nothing; saving
  needs an owner or an administrator and is audited.
- `GET .../fax-flags?fax_id=...` and `GET .../cases/{case_id}/flags`: what Intake noticed on
  a fax: urgent, missing pages, handwriting, its language, the referral source.
- `GET .../receipts`, `POST .../receipts/{id}/send`, `POST .../receipts/{id}/cancel`:
  receipt confirmations to a referral's sender, drafts a person sends.
- `POST .../cases/{case_id}/documents-not-needed`: documents the order lacks marked not
  needed, with a reason; the checks run again; audited.
- `GET .../retention`, `POST .../retention/run`: what the retention job would delete and its
  runs; running it by hand (owner or administrator; only while it is switched on).
- `GET .../cases/{case_id}/eligibility-report`: the order's eligibility report as a PDF.
- `GET .../payer-applicability`: Same or Similar and prior authorization, payer by payer.
"""

from __future__ import annotations

import base64
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.intake.api.dependencies import ClientIntake, get_client_intake, get_paid_intake
from connect.modules.intake.api.permissions import (
    CHANGE_ORDERS,
    CHANGE_SETTINGS,
    SEE_ORDERS,
    SEE_SETTINGS,
)
from connect.modules.intake.application.referral_ports import RetentionRun
from connect.modules.intake.application.referrals import OptionsView, ReferralDesk
from connect.modules.intake.domain.document_flags import LANGUAGE_LABEL, DocumentFlags
from connect.modules.intake.domain.options import (
    RETENTION_DEFAULT_DAYS,
    RETENTION_MAX_DAYS,
    RETENTION_MIN_DAYS,
    SWITCH_LABEL,
    SWITCHES,
    IntakeOptions,
    PayerApplicability,
    PreviewLine,
)
from connect.modules.intake.domain.receipts import Receipt
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.common.time import utcnow

router = APIRouter(prefix="/tenants/{tenant_id}/intake", tags=["intake-referrals"])

Viewer = Annotated[ClientIntake, Depends(get_client_intake)]
Client = Annotated[ClientIntake, Depends(get_paid_intake)]


def _desk(client: ClientIntake) -> ReferralDesk:
    if client.referrals is None:
        raise ServiceUnavailableError("Intake's referral options are not set up here")
    return client.referrals


# ---- options --------------------------------------------------------------------------------


class PayerSkipModel(BaseModel):
    payer_id: str = Field(min_length=1, max_length=80)
    reason: str = Field(min_length=1, max_length=300)


class OptionsBody(BaseModel):
    copies_every_route: bool = False
    urgent_first: bool = False
    receipt_confirmation: bool = False
    native_text: bool = False
    image_cleanup: bool = False
    no_rule_stop: bool = False
    registry_before_doctor: bool = False
    retention: bool = False
    fax_days: int = Field(
        default=RETENTION_DEFAULT_DAYS, ge=RETENTION_MIN_DAYS, le=RETENTION_MAX_DAYS
    )
    case_days: int = Field(
        default=RETENTION_DEFAULT_DAYS, ge=RETENTION_MIN_DAYS, le=RETENTION_MAX_DAYS
    )
    same_similar_not_applicable: list[PayerSkipModel] = Field(
        default_factory=list[PayerSkipModel], max_length=200
    )

    def options(self) -> IntakeOptions:
        return IntakeOptions(
            copies_every_route=self.copies_every_route,
            urgent_first=self.urgent_first,
            receipt_confirmation=self.receipt_confirmation,
            native_text=self.native_text,
            image_cleanup=self.image_cleanup,
            no_rule_stop=self.no_rule_stop,
            registry_before_doctor=self.registry_before_doctor,
            retention=self.retention,
            fax_days=self.fax_days,
            case_days=self.case_days,
            same_similar_not_applicable=tuple(
                (item.payer_id, item.reason) for item in self.same_similar_not_applicable
            ),
        )


class SwitchModel(BaseModel):
    key: str
    label: str
    on: bool


class OptionsResponse(OptionsBody):
    origin: Literal["today", "saved"]
    """`today`: nothing saved, so every option is off (today's behavior)."""
    switches: list[SwitchModel]
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    @classmethod
    def of(cls, view: OptionsView) -> OptionsResponse:
        o = view.options
        return cls(
            copies_every_route=o.copies_every_route,
            urgent_first=o.urgent_first,
            receipt_confirmation=o.receipt_confirmation,
            native_text=o.native_text,
            image_cleanup=o.image_cleanup,
            no_rule_stop=o.no_rule_stop,
            registry_before_doctor=o.registry_before_doctor,
            retention=o.retention,
            fax_days=o.fax_days,
            case_days=o.case_days,
            same_similar_not_applicable=[
                PayerSkipModel(payer_id=payer, reason=why)
                for payer, why in o.same_similar_not_applicable
            ],
            origin="saved" if view.origin == "saved" else "today",
            switches=[SwitchModel(key=k, label=SWITCH_LABEL[k], on=o.on(k)) for k in SWITCHES],
            updated_at=o.updated_at,
            updated_by=o.updated_by,
        )


class OptionsPreviewLineModel(BaseModel):
    key: str
    label: str
    count: int
    numbers: list[str]
    words: str

    @classmethod
    def of(cls, line: PreviewLine) -> OptionsPreviewLineModel:
        return cls(
            key=line.key,
            label=line.label,
            count=line.count,
            numbers=list(line.numbers),
            words=line.words,
        )


class OptionsPreviewResponse(BaseModel):
    lines: list[OptionsPreviewLineModel]


class OptionsSavedResponse(BaseModel):
    options: OptionsResponse
    lines: list[OptionsPreviewLineModel]


@router.get("/options", **SEE_SETTINGS)
async def get_intake_options(client: Viewer) -> OptionsResponse:
    """The organization's referral and document options. Every option is off until an
    owner or an administrator switches it on."""
    return OptionsResponse.of(await _desk(client).view(client.tenant_id))


@router.post("/options/preview", **SEE_SETTINGS)
async def preview_intake_options(body: OptionsBody, client: Viewer) -> OptionsPreviewResponse:
    """What saving these options would change. Nothing is changed."""
    lines = await _desk(client).preview(client.tenant_id, body.options())
    return OptionsPreviewResponse(lines=[OptionsPreviewLineModel.of(line) for line in lines])


@router.put("/options", **CHANGE_SETTINGS)
async def save_intake_options(body: OptionsBody, client: Client) -> OptionsSavedResponse:
    """Save the options (owner or administrator), with the preview. Audited."""
    view, lines = await _desk(client).save(
        client.tenant_id, client.actor, body.options(), now=utcnow()
    )
    return OptionsSavedResponse(
        options=OptionsResponse.of(view), lines=[OptionsPreviewLineModel.of(line) for line in lines]
    )


# ---- flags ----------------------------------------------------------------------------------


class FaxFlagsModel(BaseModel):
    fax_id: UUID
    urgent: bool
    urgent_words: list[str]
    handwriting: bool
    handwriting_percent: int
    language: str
    """A language code (`en`, `es`, ...); empty when it could not be told."""
    language_label: str
    pages_received: int
    pages_declared: int | None
    missing_pages: list[int]
    pages_gap: bool
    pages_why: str
    referral_id: UUID | None
    referral_label: str
    referral_kind: str
    referral_matched_by: str
    native_text: bool
    cleanup: str
    unreadable: str
    warnings: list[str]

    @classmethod
    def of(cls, flags: DocumentFlags) -> FaxFlagsModel:
        referral = flags.referral
        return cls(
            fax_id=flags.fax_id,
            urgent=flags.urgent,
            urgent_words=list(flags.urgent_words),
            handwriting=flags.handwriting,
            handwriting_percent=round(flags.handwriting_share * 100),
            language=flags.language,
            language_label=LANGUAGE_LABEL.get(flags.language, flags.language),
            pages_received=flags.pages.received,
            pages_declared=flags.pages.declared,
            missing_pages=list(flags.pages.missing),
            pages_gap=flags.pages.gap,
            pages_why=flags.pages.why,
            referral_id=referral.id if referral else None,
            referral_label=referral.label if referral else "",
            referral_kind=referral.kind if referral else "",
            referral_matched_by=referral.matched_by if referral else "",
            native_text=flags.native_text,
            cleanup=flags.cleanup,
            unreadable=flags.unreadable,
            warnings=list(flags.warnings()),
        )


class FaxFlagsResponse(BaseModel):
    flags: list[FaxFlagsModel]


@router.get("/fax-flags", **SEE_ORDERS)
async def list_intake_fax_flags(
    client: Viewer, fax_id: Annotated[list[UUID], Query(max_length=500)]
) -> FaxFlagsResponse:
    """What Intake noticed on these faxes. A fax with nothing kept is left out."""
    found = await _desk(client).flags(client.tenant_id, fax_id)
    return FaxFlagsResponse(flags=[FaxFlagsModel.of(flags) for flags in found.values()])


class CaseFlagsResponse(BaseModel):
    flags: FaxFlagsModel | None


@router.get("/cases/{case_id}/flags", **SEE_ORDERS)
async def get_intake_case_flags(case_id: UUID, client: Viewer) -> CaseFlagsResponse:
    """What Intake noticed on the fax of this order."""
    found = await _desk(client).case_flags(client.tenant_id, case_id)
    return CaseFlagsResponse(flags=FaxFlagsModel.of(found) if found else None)


# ---- receipt confirmations ------------------------------------------------------------------


class ReceiptModel(BaseModel):
    id: UUID
    fax_id: UUID
    to_number: str
    sender_label: str
    words: str
    reference: str
    state: Literal["draft", "sent", "failed", "cancelled", "blocked"]
    created_at: datetime
    decided_at: datetime | None
    decided_by: UUID | None
    problem: str

    @classmethod
    def of(cls, receipt: Receipt) -> ReceiptModel:
        return cls(
            id=receipt.id,
            fax_id=receipt.fax_id,
            to_number=receipt.to_number,
            sender_label=receipt.sender_label,
            words=receipt.words,
            reference=receipt.reference,
            state=receipt.state,
            created_at=receipt.created_at,
            decided_at=receipt.decided_at,
            decided_by=receipt.decided_by,
            problem=receipt.problem,
        )


class ReceiptsResponse(BaseModel):
    receipts: list[ReceiptModel]


@router.get("/receipts", **SEE_ORDERS)
async def list_intake_receipts(
    client: Viewer,
    state: Annotated[Literal["", "draft", "sent", "failed", "cancelled", "blocked"], Query()] = "",
) -> ReceiptsResponse:
    """Receipt confirmations to referral senders, newest first."""
    found = await _desk(client).receipts(client.tenant_id, state)
    return ReceiptsResponse(receipts=[ReceiptModel.of(receipt) for receipt in found])


@router.post("/receipts/{receipt_id}/send", **CHANGE_ORDERS)
async def send_intake_receipt(receipt_id: UUID, client: Client) -> ReceiptModel:
    """Send a drafted receipt confirmation. The contact rules for the office are asked
    first; a refusal is kept as blocked with its reason."""
    return ReceiptModel.of(
        await _desk(client).send_receipt(client.tenant_id, receipt_id, client.actor, now=utcnow())
    )


@router.post("/receipts/{receipt_id}/cancel", **CHANGE_ORDERS)
async def cancel_intake_receipt(receipt_id: UUID, client: Client) -> ReceiptModel:
    """Do not send a drafted receipt confirmation."""
    return ReceiptModel.of(
        await _desk(client).cancel_receipt(client.tenant_id, receipt_id, client.actor, now=utcnow())
    )


# ---- documents not needed -------------------------------------------------------------------


class NotNeededBody(BaseModel):
    requirements: list[str] = Field(min_length=1, max_length=50)
    """Requirement ids (`document:study`) of documents the order lacks."""
    reason: str = Field(min_length=10, max_length=400)


class NotNeededResponse(BaseModel):
    case_id: UUID
    state: str
    stage: str


@router.post("/cases/{case_id}/documents-not-needed", **CHANGE_ORDERS)
async def mark_intake_documents_not_needed(
    case_id: UUID, body: NotNeededBody, client: Client
) -> NotNeededResponse:
    """Mark documents the order lacks as not needed, with the reason. The checks run again
    and the audit log keeps who, when, which and why."""
    case = await _desk(client).documents_not_needed(
        client.tenant_id, case_id, body.requirements, body.reason, client.actor
    )
    return NotNeededResponse(case_id=case.id, state=case.state, stage=case.stage)


# ---- retention -------------------------------------------------------------------------------


class RetentionRunModel(BaseModel):
    id: UUID
    at: datetime
    by: UUID | None
    faxes: int
    orders: int
    fax_days: int
    case_days: int

    @classmethod
    def of(cls, run: RetentionRun) -> RetentionRunModel:
        return cls(
            id=run.id,
            at=run.at,
            by=run.by,
            faxes=run.faxes,
            orders=run.orders,
            fax_days=run.fax_days,
            case_days=run.case_days,
        )


class RetentionResponse(BaseModel):
    on: bool
    fax_days: int
    case_days: int
    due_faxes: int
    """Faxes whose files the next run would delete (up to a batch)."""
    due_orders: int
    runs: list[RetentionRunModel]


@router.get("/retention", **SEE_SETTINGS)
async def get_intake_retention(client: Viewer) -> RetentionResponse:
    """What the retention job would delete now with the saved periods, and its runs."""
    desk = _desk(client)
    options = (await desk.view(client.tenant_id)).options
    plan = await desk.retention_plan(client.tenant_id, options)
    return RetentionResponse(
        on=options.retention,
        fax_days=options.fax_days,
        case_days=options.case_days,
        due_faxes=len(plan.faxes),
        due_orders=len(plan.orders),
        runs=[RetentionRunModel.of(run) for run in await desk.retention_runs(client.tenant_id)],
    )


class RetentionRunResponse(BaseModel):
    run: RetentionRunModel | None
    """None: retention is switched off, so nothing was deleted."""


@router.post("/retention/run", **CHANGE_SETTINGS)
async def run_intake_retention(client: Client) -> RetentionRunResponse:
    """Run the retention job now (owner or administrator). Audited."""
    if not client.actor.administrator:
        raise PermissionDeniedError("only an owner or an administrator runs the retention job")
    run = await _desk(client).run_retention(client.tenant_id, by=client.actor.user_id)
    return RetentionRunResponse(run=RetentionRunModel.of(run) if run else None)


# ---- eligibility report ----------------------------------------------------------------------


class EligibilityReportResponse(BaseModel):
    file_name: str
    content_type: str
    data: str
    """The PDF, base64."""


@router.get("/cases/{case_id}/eligibility-report", **SEE_ORDERS)
async def get_intake_eligibility_report(case_id: UUID, client: Viewer) -> EligibilityReportResponse:
    """The order's eligibility report as a PDF: the payers tried, coverage, benefits,
    conflicting benefits and the patient's share from the organization's fee schedule."""
    name, data = await _desk(client).eligibility_report(client.tenant_id, case_id)
    return EligibilityReportResponse(
        file_name=name, content_type="application/pdf", data=base64.b64encode(data).decode()
    )


# ---- per payer --------------------------------------------------------------------------------


class PayerApplicabilityModel(BaseModel):
    payer_id: str
    name: str
    medicare: bool
    same_similar: bool
    same_similar_why: str
    authorization: Literal["needed", "not_flagged", "no_lines"]
    authorization_codes: list[str]
    authorization_why: str

    @classmethod
    def of(cls, item: PayerApplicability) -> PayerApplicabilityModel:
        auth: Literal["needed", "not_flagged", "no_lines"] = (
            "needed"
            if item.authorization == "needed"
            else "not_flagged"
            if item.authorization == "not_flagged"
            else "no_lines"
        )
        return cls(
            payer_id=item.payer_id,
            name=item.name,
            medicare=item.medicare,
            same_similar=item.same_similar,
            same_similar_why=item.same_similar_why,
            authorization=auth,
            authorization_codes=list(item.authorization_codes),
            authorization_why=item.authorization_why,
        )


class PayerApplicabilityResponse(BaseModel):
    payers: list[PayerApplicabilityModel]


@router.get("/payer-applicability", **SEE_SETTINGS)
async def get_intake_payer_applicability(client: Viewer) -> PayerApplicabilityResponse:
    """For every active payer: whether Same or Similar is checked and whether prior
    authorization is needed, and why."""
    found = await _desk(client).payer_applicability(client.tenant_id)
    return PayerApplicabilityResponse(payers=[PayerApplicabilityModel.of(item) for item in found])
