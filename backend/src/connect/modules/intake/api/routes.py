"""The Intake employee's routes for a tenant's own people: `/tenants/{id}/intake/...`,
and the pages a patient reaches from a signed link: `/public/intake/...`."""

from __future__ import annotations

import base64
import binascii
from dataclasses import asdict, replace
from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query, Request
from pydantic import BaseModel, Field

from connect.modules.intake.api.checks_routes import CaseChecksModel
from connect.modules.intake.api.dependencies import (
    ClientIntake,
    get_client_intake,
    get_paid_intake,
    get_patient_desk,
    verify_patient_link,
)
from connect.modules.intake.api.endpoint_routes import EndpointRunModel
from connect.modules.intake.api.permissions import (
    CHANGE_ORDERS,
    CHANGE_REPORTS,
    CHANGE_REVIEW,
    CHANGE_SETTINGS,
    SEE_ORDER_LIST,
    SEE_ORDERS,
    SEE_REPORTS,
    SEE_REVIEW,
    SEE_SETTINGS,
)
from connect.modules.intake.application.authorizations import (
    AuthorizationDesk,
    AuthorizationView,
)
from connect.modules.intake.application.board import PER_COLUMN, BoardCard
from connect.modules.intake.application.compliance import ComplianceDesk, Monitor
from connect.modules.intake.application.desk import (
    NEEDS_PAGE,
    WORK_PAGE,
    CaseView,
    FaxBulkChange,
    LiveView,
    Numbers,
    clean_work_view,
)
from connect.modules.intake.application.doctor_requests import RequestDesk
from connect.modules.intake.application.identity import (
    PatientIdentity,
    identity_of,
    patients_counted,
)
from connect.modules.intake.application.inbox import InboxEntry, InboxQuery
from connect.modules.intake.application.patient import PatientDesk, PatientPage
from connect.modules.intake.application.ports import IntakeAgent, OpportunityRule
from connect.modules.intake.application.request_forms import RequestView
from connect.modules.intake.application.steps import Journey, PatientSteps, StepView
from connect.modules.intake.domain.auth_progress import masked_member_id
from connect.modules.intake.domain.authorization import ACTION_LABEL as AUTH_ACTION_LABEL
from connect.modules.intake.domain.authorization import (
    CHANNEL_LABEL,
    WAITING,
    Authorization,
    CallRecord,
    SubmissionDetails,
    appeal_days_left,
    appeal_words,
    auth_status,
    fee_schedule_name,
)
from connect.modules.intake.domain.authorization import KIND_LABEL as AUTH_KIND_LABEL
from connect.modules.intake.domain.authorization import STATUS_LABEL as AUTH_STATUS_LABEL
from connect.modules.intake.domain.board import PatientMatch, clean_filter, patient_match
from connect.modules.intake.domain.card_payments import (
    AGREEMENT_KINDS,
    Accepted,
    AgreementKind,
    may_stop,
    stop_text,
)
from connect.modules.intake.domain.case import (
    ATTEMPT_LABEL,
    Activity,
    Case,
    Fax,
    NeedsYou,
    Note,
    Resolution,
    RuleCheck,
    overall,
)
from connect.modules.intake.domain.compliance import ACTION as COMPLIANCE_ACTION
from connect.modules.intake.domain.compliance import ACTION_LABEL as COMPLIANCE_ACTION_LABEL
from connect.modules.intake.domain.compliance import COMPLIANCE_LISTS, LIST_LABEL, left_words
from connect.modules.intake.domain.compliance import STATUS_LABEL as COMPLIANCE_STATUS_LABEL
from connect.modules.intake.domain.directory import Doctor, Facility
from connect.modules.intake.domain.doctor_request import (
    MAX_NOTE,
    MAX_REASON,
    OUTBOX_KINDS,
    OUTBOX_STATUS,
    REQUESTABLE,
    OutboxFilter,
)
from connect.modules.intake.domain.exceptions import (
    CATEGORIES,
    CATEGORY_LABEL,
    CAUSE_LABEL,
    Category,
    Cause,
    exception_class,
)
from connect.modules.intake.domain.fields import BY_NAME, normalise
from connect.modules.intake.domain.inbox import KIND_LABEL as INBOX_KIND_LABEL
from connect.modules.intake.domain.inbox import InboxQueue, queue_for, queue_kind
from connect.modules.intake.domain.matching import CONTACT_FIELDS, WEIGHTS
from connect.modules.intake.domain.messages import STATUS_LABEL, SentMessage, initials
from connect.modules.intake.domain.order_type import OrderKind
from connect.modules.intake.domain.orders import DOCUMENT_LABEL, Order
from connect.modules.intake.domain.orders import Patient as PatientRecord
from connect.modules.intake.domain.pages import EDIT_LABEL, FaxVersion, undo_step
from connect.modules.intake.domain.queue import WORK_STATUSES
from connect.modules.intake.domain.records import bmi
from connect.modules.intake.domain.review import evidence, result_of
from connect.modules.intake.domain.rules import (
    GROUP_LABEL,
    RESULT_LABEL,
    AppliedTree,
    Branch,
    CheckResult,
    FeeLine,
    ResultNode,
    RuleSet,
    criterion_body,
    fee_line,
    regrade,
)
from connect.modules.intake.domain.setup import day_words, local_day, time_words
from connect.modules.intake.domain.templates import KIND_LABEL as MESSAGE_LABEL
from connect.modules.intake.domain.templates import (
    PATIENT_KINDS,
)
from connect.modules.intake.domain.typed_referral import TypedReferral
from connect.modules.intake.domain.workflow import (
    AUTONOMY_LEVELS,
    CHECKS_STAGE,
    OPTIONAL_STAGES,
    OWNER,
    REASON_LABEL,
    STAGE_LABEL,
    STAGES,
    TEAM,
    Settings,
    Stage,
    Status,
    SubEmployee,
    board_status,
)
from connect.platform.common.errors import (
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.http_guard import CLIENT_FORWARDED

router = APIRouter(prefix="/tenants/{tenant_id}/intake", tags=["intake"])
# Every patient route checks the link's signature first.
public_router = APIRouter(
    prefix="/public/intake",
    tags=["intake-public"],
    dependencies=[Depends(verify_patient_link)],
)

# `Viewer` may look. `Client` is paying for the employee and may act.
Viewer = Annotated[ClientIntake, Depends(get_client_intake)]
Client = Annotated[ClientIntake, Depends(get_paid_intake)]
Patient = Annotated[PatientDesk, Depends(get_patient_desk)]

_NAMES = {member.key: member.name for member in TEAM}


class StatusModel(BaseModel):
    key: str = Field(max_length=40)
    label: str = Field(max_length=80)


class IntakeSettingsModel(BaseModel):
    autonomy: dict[str, str] = Field(default_factory=dict)
    off: list[str] = Field(default_factory=list, max_length=20)
    statuses: list[StatusModel] = Field(default_factory=list, max_length=30)
    doctor_reminders: int = 2
    doctor_reminder_days: int = 3
    patient_reminders: int = 2
    patient_reminder_days: int = 2
    status_check_hours: int = 24
    confirm_charge_over: int = 500
    follow_up_days: int = 2
    practice_name: str = Field(default="", max_length=200)
    callback_phone: str = Field(default="", max_length=40)
    fax_mailbox: str = Field(default="", max_length=320)
    """The mailbox faxes arrive in. Empty: faxes are not collected."""
    fax_folder: str = Field(default="", max_length=200)
    """A mail folder inside the fax mailbox. When set, only that folder is read."""
    fax_source: Literal["connected", "app"] = "connected"
    """How the fax mailbox is read: the mailbox connected under Email, or Connect Answer's
    own Microsoft 365 app, which our staff allow per organization and mailbox."""
    fax_start_at: datetime | None = None
    """When the fax mailbox was set; only mail received after it is collected. Set by the
    server; ignored on save."""
    fax_senders: list[str] = Field(default_factory=list, max_length=50)
    fax_gateway: str = Field(default="", max_length=120)
    order_history_years: int = 5
    """How far back an earlier order counts for new setup or resupply. 1 to 10."""
    eligibility_attempts: int = 3
    """How many payers are tried for coverage, best match first. 1 to 5."""
    sla_hours: int = 48
    """Hours from the fax arriving before an open order is over the time limit. 1 to 240."""
    return_fax: str = Field(default="", max_length=40)
    """The client's fax number for replies, printed on the order status form."""
    text_order_received: bool = True
    """Text the patient once when the order is made."""
    text_waiting_on_doctor: bool = True
    """Text the patient once when the doctor is asked for documents."""
    contact_start: str = Field(default="08:00", max_length=5)
    contact_end: str = Field(default="20:00", max_length=5)
    """Patients are messaged only between these times, in `time_zone`."""
    time_zone: str = Field(default="America/New_York", max_length=64)
    patient_steps_off: list[str] = Field(default_factory=list, max_length=4)
    """Steps on the patient's secure link the client skips: paperwork, card, setup,
    payment."""
    setup_days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4], max_length=7)
    """Weekdays setups are offered, Monday 0 to Sunday 6."""
    setup_open: str = Field(default="08:00", max_length=5)
    setup_close: str = Field(default="17:00", max_length=5)
    slot_minutes: int = 120
    slots_per_time: int = 1
    lead_days: int = 1
    clinic_address: str = Field(default="", max_length=300)
    compliance_soon_days: list[int] = Field(
        default_factory=lambda: [30, 30, 30, 30], min_length=4, max_length=4
    )
    """Days ahead that count as soon: authorizations, prescriptions, clinical notes, usage."""
    compliance_due_days: int | None = None
    """Days before the end at which a compliance row becomes Renewal due (authorizations)
    or Expiring (prescriptions, notes). 1 to 120, never more than those lists' days ahead.
    Left out on a save: the saved value is kept (14 for a client that never set it)."""
    notes_every_months: int = 0
    """Clinical notes are needed every this many months for `notes_hcpcs`. 0 is off."""
    notes_hcpcs: list[str] = Field(default_factory=list, max_length=50)
    compliance_auto: bool = False
    """Send compliance requests on the background pass without a person."""
    auth_check_hours: int = 24
    """Hours between status checks of a pending authorization. 4 to 168."""
    auth_check_limit: int = 10
    """Status checks of a pending authorization before a person is asked to call."""
    self_pay_allowed: bool = False
    """Offer "the patient pays" when an authorization is denied."""
    patient_link_days: int = 30
    """Days a link sent to a patient works. 1 to 90."""
    reminder_gap_hours: int = 24
    """Hours "Send reminder now" waits after a reminder to the patient. 1 to 168."""
    review_url: str = Field(default="", max_length=300)
    """The public review page asked for in the follow-up. Empty: none."""
    process_ceiling: Literal["shadow", "suggest", "automatic"] | None = None
    """The highest level a client's own process may set for a step. A process may always
    make a step stricter. Left out when saving: the level kept stays."""
    branch_name: str = Field(default="", max_length=200)
    branch_npi: str = Field(default="", max_length=20)
    branch_tax_id: str = Field(default="", max_length=20)

    @classmethod
    def of(cls, agent: IntakeAgent) -> IntakeSettingsModel:
        settings = agent.settings
        return cls(
            autonomy={member.key: settings.level(member.key) for member in TEAM},
            off=sorted(settings.off),
            statuses=[StatusModel(key=s.key, label=s.label) for s in settings.statuses],
            doctor_reminders=settings.doctor_reminders,
            doctor_reminder_days=settings.doctor_reminder_days,
            patient_reminders=settings.patient_reminders,
            patient_reminder_days=settings.patient_reminder_days,
            status_check_hours=settings.status_check_hours,
            confirm_charge_over=settings.confirm_charge_over,
            follow_up_days=settings.follow_up_days,
            practice_name=settings.practice_name,
            callback_phone=settings.callback_phone,
            fax_mailbox=settings.fax_mailbox,
            fax_folder=settings.fax_folder,
            fax_source=settings.fax_source,
            fax_start_at=settings.fax_start_at,
            fax_senders=list(settings.fax_senders),
            fax_gateway=settings.fax_gateway,
            order_history_years=settings.order_history_years,
            eligibility_attempts=settings.eligibility_attempts,
            sla_hours=settings.sla_hours,
            return_fax=settings.return_fax,
            text_order_received=settings.text_order_received,
            text_waiting_on_doctor=settings.text_waiting_on_doctor,
            contact_start=settings.contact_start,
            contact_end=settings.contact_end,
            time_zone=settings.time_zone,
            patient_steps_off=sorted(settings.patient_steps_off),
            setup_days=list(settings.setup_days),
            setup_open=settings.setup_open,
            setup_close=settings.setup_close,
            slot_minutes=settings.slot_minutes,
            slots_per_time=settings.slots_per_time,
            lead_days=settings.lead_days,
            clinic_address=settings.clinic_address,
            compliance_soon_days=list(settings.compliance_soon_days),
            compliance_due_days=settings.compliance_due_days,
            notes_every_months=settings.notes_every_months,
            notes_hcpcs=list(settings.notes_hcpcs),
            compliance_auto=settings.compliance_auto,
            auth_check_hours=settings.auth_check_hours,
            auth_check_limit=settings.auth_check_limit,
            self_pay_allowed=settings.self_pay_allowed,
            patient_link_days=settings.patient_link_days,
            reminder_gap_hours=settings.reminder_gap_hours,
            review_url=settings.review_url,
            process_ceiling=settings.process_ceiling,
            branch_name=agent.branch.name,
            branch_npi=agent.branch.npi,
            branch_tax_id=agent.branch.tax_id,
        )

    def settings(self) -> Settings:
        members: dict[str, SubEmployee] = {member.key: member.key for member in TEAM}
        autonomy = {}
        for key, level in self.autonomy.items():
            if key not in members:
                raise ValidationError(f"unknown team member: {key}")
            found = next((known for known in AUTONOMY_LEVELS if known == level), None)
            if found is None:
                raise ValidationError(f"unknown autonomy level: {level}")
            autonomy[members[key]] = found
        off: set[Stage] = set()
        for name in self.off:
            stages: list[Stage] = [known for known in OPTIONAL_STAGES if known == name]
            if not stages:
                raise ValidationError(f"{name} cannot be switched off")
            off.add(stages[0])
        return Settings(
            autonomy={**Settings().autonomy, **autonomy},
            off=frozenset(off),
            statuses=tuple(Status(s.key.strip(), s.label.strip()) for s in self.statuses)
            or Settings().statuses,
            doctor_reminders=self.doctor_reminders,
            doctor_reminder_days=self.doctor_reminder_days,
            patient_reminders=self.patient_reminders,
            patient_reminder_days=self.patient_reminder_days,
            status_check_hours=self.status_check_hours,
            confirm_charge_over=self.confirm_charge_over,
            follow_up_days=self.follow_up_days,
            practice_name=self.practice_name.strip(),
            callback_phone=self.callback_phone.strip(),
            fax_mailbox=self.fax_mailbox.strip(),
            fax_folder=self.fax_folder.strip(),
            fax_source=self.fax_source,
            fax_senders=tuple(item.strip() for item in self.fax_senders if item.strip()),
            fax_gateway=self.fax_gateway.strip(),
            order_history_years=self.order_history_years,
            eligibility_attempts=self.eligibility_attempts,
            sla_hours=self.sla_hours,
            return_fax=self.return_fax.strip(),
            text_order_received=self.text_order_received,
            text_waiting_on_doctor=self.text_waiting_on_doctor,
            contact_start=self.contact_start.strip(),
            contact_end=self.contact_end.strip(),
            time_zone=self.time_zone.strip(),
            patient_steps_off=frozenset(item.strip() for item in self.patient_steps_off),
            setup_days=tuple(sorted(set(self.setup_days))),
            setup_open=self.setup_open.strip(),
            setup_close=self.setup_close.strip(),
            slot_minutes=self.slot_minutes,
            slots_per_time=self.slots_per_time,
            lead_days=self.lead_days,
            clinic_address=" ".join(self.clinic_address.split()),
            compliance_soon_days=(
                self.compliance_soon_days[0],
                self.compliance_soon_days[1],
                self.compliance_soon_days[2],
                self.compliance_soon_days[3],
            ),
            compliance_due_days=(
                Settings().compliance_due_days
                if self.compliance_due_days is None
                else self.compliance_due_days
            ),
            notes_every_months=self.notes_every_months,
            notes_hcpcs=tuple(
                dict.fromkeys(code.strip().upper() for code in self.notes_hcpcs if code.strip())
            ),
            compliance_auto=self.compliance_auto,
            auth_check_hours=self.auth_check_hours,
            auth_check_limit=self.auth_check_limit,
            self_pay_allowed=self.self_pay_allowed,
            patient_link_days=self.patient_link_days,
            reminder_gap_hours=self.reminder_gap_hours,
            review_url=self.review_url.strip(),
            process_ceiling=self.process_ceiling or Settings().process_ceiling,
        )


class TeamInfo(BaseModel):
    key: str
    name: str
    does: str
    duties: list[str]


class StageInfo(BaseModel):
    key: str
    label: str
    sub: str
    optional: bool


class IntakeOverviewResponse(BaseModel):
    """The Intake employee for this organization. `hired` is false until someone hires it."""

    hired: bool
    paid: bool
    hired_at: datetime | None
    settings: IntakeSettingsModel | None
    team: list[TeamInfo]
    stages: list[StageInfo]
    levels: list[str]
    document_kinds: dict[str, str]
    fields: dict[str, str]

    @classmethod
    def of(cls, agent: IntakeAgent | None, paid: bool) -> IntakeOverviewResponse:
        return cls(
            hired=agent is not None,
            paid=paid,
            hired_at=agent.hired_at if agent else None,
            settings=IntakeSettingsModel.of(agent) if agent else None,
            team=[
                TeamInfo(key=m.key, name=m.name, does=m.does, duties=list(m.duties)) for m in TEAM
            ],
            stages=[
                StageInfo(key=key, label=label, sub=OWNER[key], optional=key in OPTIONAL_STAGES)
                for key, label in STAGE_LABEL.items()
                if key not in ("sort", "done")
                # GF11: listed only for an organization that switched the stage on.
                and (key != CHECKS_STAGE or bool(agent and agent.settings.configured_checks))
            ],
            levels=list(AUTONOMY_LEVELS),
            document_kinds={str(kind): label for kind, label in DOCUMENT_LABEL.items()},
            fields={spec.name: spec.label for spec in BY_NAME.values()},
        )


class ActivityModel(BaseModel):
    id: UUID
    case_id: UUID | None
    at: datetime
    sub: str
    sub_name: str
    kind: str
    text: str

    @classmethod
    def of(cls, line: Activity) -> ActivityModel:
        return cls(
            id=line.id,
            case_id=line.case_id,
            at=line.at,
            sub=line.sub,
            sub_name=_NAMES[line.sub],
            kind=line.kind,
            text=line.text,
        )


class MemberModel(BaseModel):
    key: str
    name: str
    does: str
    duties: list[str]
    level: str
    state: str
    doing: str
    orders: int
    waiting_on_person: int


class LiveResponse(BaseModel):
    team: list[MemberModel]
    activity: list[ActivityModel]
    faxes_today: int
    in_progress: int
    needs_you: int
    no_touch_percent: int | None

    @classmethod
    def of(cls, view: LiveView) -> LiveResponse:
        return cls(
            team=[
                MemberModel(
                    key=m.key,
                    name=m.name,
                    does=m.does,
                    duties=list(m.duties),
                    level=m.level,
                    state=m.state,
                    doing=m.doing,
                    orders=m.orders,
                    waiting_on_person=m.waiting_on_person,
                )
                for m in view.team
            ],
            activity=[ActivityModel.of(line) for line in view.activity],
            faxes_today=view.faxes_today,
            in_progress=view.in_progress,
            needs_you=view.needs_you,
            no_touch_percent=view.no_touch_percent,
        )


class CaseCard(BaseModel):
    id: UUID
    number: str
    kind: str
    part: int
    patient: str
    """The patient's initials. The full name is on the case page, and on the work list
    and the board for a person allowed to see it (W6), in fields of their own."""
    stage: str
    stage_label: str
    sub: str
    sub_name: str
    state: str
    status: str
    reason: str | None
    reason_label: str
    detail: str
    waiting_for: str
    shadow: bool
    assigned_to: UUID | None
    created_at: datetime
    updated_at: datetime
    confidence: str
    """The order's confidence: high, medium, low or confirmed. Worked out by code."""
    confidence_reason: str
    priority: str = ""
    """low, normal, high or urgent, when the client's process set one."""
    assigned_role: str = ""
    """The role the client's process assigned the order to, when it did."""
    patient_match: PatientMatch = ""
    """existing (found on file, or filed on an open order), new (added as a new patient), or
    empty before the patient step decided."""
    own_pages: list[int] = []
    """The sorted pages of the order's documents on its own fax. Pages filed from a later
    fax are left out."""
    category: Category | None = None
    """GF14: the exception category of what the order waits on, when it waits on a person."""
    category_label: str = ""
    endpoint_words: str = ""
    """GF15: "Stopped at: Hand over; waiting on: Create the sales order (intake role)", when
    the AI's part stopped at the organization's endpoint. Empty otherwise."""

    @classmethod
    def of(cls, case: Case) -> CaseCard:
        sure = overall(case)
        kind = exception_class(case.reason) if case.reason else None
        return cls(
            category=kind.category if kind is not None else None,
            category_label=CATEGORY_LABEL[kind.category] if kind is not None else "",
            endpoint_words=case.endpoint.words if case.endpoint is not None else "",
            patient_match=patient_match(case),
            own_pages=sorted(
                {page for d in case.documents if d.fax_id is None for page in d.pages}
            ),
            priority=case.priority,
            assigned_role=case.assigned_role,
            confidence=sure.level,
            confidence_reason=sure.reason,
            id=case.id,
            number=case.number,
            kind=case.kind,
            part=case.part,
            patient=initials(case.value("patient_first_name"), case.value("patient_last_name")),
            stage=case.stage,
            stage_label=STAGE_LABEL[case.stage],
            sub=case.owner,
            sub_name=_NAMES[case.owner],
            state=case.state,
            status=board_status(case.state, case.stage, case.reason),
            reason=case.reason,
            reason_label=REASON_LABEL[case.reason] if case.reason else "",
            detail=case.detail,
            waiting_for=case.waiting_for,
            shadow=case.shadow,
            assigned_to=case.assigned_to,
            created_at=case.created_at,
            updated_at=case.updated_at,
        )


class BoardCardModel(CaseCard):
    """A card on the order board: the case card, with when its fax arrived, its tag and
    how far along its process it is."""

    received_at: datetime
    age: str
    """Time since the fax arrived, in short words such as "3 h" or "2 d"."""
    work_status: str
    work_status_label: str
    tag: str = ""
    tag_label: str = ""
    progress_done: int = 0
    """Stages finished."""
    progress_total: int = 0
    """Stages in this order's process. A stage switched off for the client does not
    count."""
    patient_name: str = ""
    """The patient's full name, only for a person allowed to see it (W6); else empty and
    `patient` (initials) is shown."""
    patient_dob: str = ""
    """The patient's date of birth as MM/DD/YYYY, on the same terms as `patient_name`."""
    queue: str = ""
    """The key of the people's queue its work status goes to; empty when Intake works it
    alone ("System")."""
    queue_name: str = ""
    item_words: str = ""
    """The order's items named: the catalogue item, the fax's words, else CMS's short
    description, each with its code (P30). Empty before there is an order."""

    @classmethod
    def of_card(
        cls, card: BoardCard, tags: dict[str, str], identity: PatientIdentity | None = None
    ) -> BoardCardModel:
        return cls(
            **CaseCard.of(card.case).model_dump(),
            patient_name=identity.name if identity is not None else "",
            patient_dob=identity.dob if identity is not None else "",
            received_at=card.received_at,
            age=card.age,
            work_status=card.status.key,
            work_status_label=card.status.label,
            tag=card.tag,
            tag_label=tags.get(card.tag, card.tag),
            progress_done=card.done,
            progress_total=card.total,
            queue=card.queue.key if card.queue is not None else "",
            queue_name=card.queue.name if card.queue is not None else "",
            item_words=card.item_words,
        )


class ColumnModel(BaseModel):
    key: str
    label: str
    cases: list[BoardCardModel]
    """One page of the column's cards."""
    total: int = 0
    """How many cards the column has in all, with the filters."""
    offset: int = 0
    """Where `cases` starts in the column. "Show more" asks from `offset` plus their number."""


class BoardChoiceModel(BaseModel):
    key: str
    label: str


class BoardStatusModel(BaseModel):
    key: str
    label: str
    open: bool


class BoardFilterModel(BaseModel):
    """The filter the board applied, cleaned. No status chosen means the open ones."""

    received_from: date | None = None
    received_to: date | None = None
    assignee: str = "anyone"
    tags: list[str] = Field(default_factory=list[str])
    statuses: list[str] = Field(default_factory=list[str])
    confidence: str = ""
    payers: list[str] = Field(default_factory=list[str])
    order_types: list[str] = Field(default_factory=list[str])
    patient: str = "any"
    search: str = ""
    queue: str = ""
    """Every queue (empty), "mine", or one queue's key."""


class BoardResponse(BaseModel):
    columns: list[ColumnModel]
    shown: int = 0
    """How many cards fit the filter."""
    confidence_counts: dict[str, int] = Field(default_factory=dict[str, int])
    """For each confidence level, and "all", how many orders fit every other filter."""
    filter: BoardFilterModel | None = None
    statuses: list[BoardStatusModel] = Field(default_factory=list[BoardStatusModel])
    payers: list[BoardChoiceModel] = Field(default_factory=list[BoardChoiceModel])
    tags: list[BoardChoiceModel] = Field(default_factory=list[BoardChoiceModel])
    order_types: list[BoardChoiceModel] = Field(default_factory=list[BoardChoiceModel])
    me: UUID | None = None
    can_assign_others: bool = False
    per_column: int = 0
    """The most cards a column's page has."""
    """Whether this person may give orders to someone else or take them off someone."""


class ChoiceModel(BaseModel):
    key: str
    label: str
    confidence: str | None = None
    """For a field to confirm: how sure the readings were of it."""
    confidence_reason: str = ""


class AttemptModel(BaseModel):
    """One payer tried for the patient's coverage."""

    rank: int
    payer_id: str
    payer_name: str
    match_percent: int
    result: str
    result_label: str
    match_reasons: str = ""
    """What the match rests on, such as "Name + state + member ID prefix XQB"."""


def _attempts(case: Case | None) -> list[AttemptModel]:
    if case is None:
        return []
    return [
        AttemptModel(
            rank=rank,
            payer_id=attempt.payer_id,
            payer_name=attempt.payer_name,
            match_percent=round(attempt.score * 100),
            result=attempt.result,
            result_label=ATTEMPT_LABEL[attempt.result],
            match_reasons=attempt.reasons,
        )
        for rank, attempt in enumerate(case.eligibility_tries, start=1)
    ]


class ItemModel(BaseModel):
    id: UUID
    case_id: UUID
    case_number: str
    reason: str
    reason_label: str
    sub: str
    sub_name: str
    stage: str
    detail: str
    choices: list[ChoiceModel]
    state: str
    assigned_to: UUID | None
    created_at: datetime
    resolved_at: datetime | None
    resolution: str
    attempts: list[AttemptModel] = Field(default_factory=list[AttemptModel])
    """For an insurance problem: the payers tried, in order."""
    ahead: bool = False
    """True when the item was raised while the order waited for documents."""
    category: Category = "human_approval"
    """GF14: the exception category, from the item's reason (`domain/exceptions.py`)."""
    category_label: str = ""
    cause: Cause = "real_exception"
    """GF14: real exception, AI or reading mistake, configuration gap or integration
    limitation."""
    cause_label: str = ""

    @classmethod
    def of(cls, item: NeedsYou, number: str, case: Case | None = None) -> ItemModel:
        kind = exception_class(item.reason)
        return cls(
            category=kind.category,
            category_label=CATEGORY_LABEL[kind.category],
            cause=kind.cause,
            cause_label=CAUSE_LABEL[kind.cause],
            attempts=_attempts(case) if item.reason == "insurance_problem" else [],
            ahead=case is not None
            and item.state == "open"
            and item.stage in ("eligibility", "same_similar")
            and STAGES.index(case.stage) < STAGES.index(item.stage),
            id=item.id,
            case_id=item.case_id,
            case_number=number,
            reason=item.reason,
            reason_label=REASON_LABEL[item.reason],
            sub=item.sub,
            sub_name=_NAMES[item.sub],
            stage=item.stage,
            detail=item.detail,
            choices=[
                ChoiceModel(
                    key=c.key, label=c.label, confidence=c.confidence, confidence_reason=c.why
                )
                for c in item.choices
            ],
            state=item.state,
            assigned_to=item.assigned_to,
            created_at=item.created_at,
            resolved_at=item.resolved_at,
            resolution=item.resolution,
        )


class CategoryCountModel(BaseModel):
    category: Category
    label: str
    count: int


class NeedsResponse(BaseModel):
    items: list[ItemModel]
    """One page of the open items, oldest first."""
    total: int = 0
    """How many items are open in all (on the orders asked for, when `case` was given;
    in the categories asked for, when `category` was given)."""
    offset: int = 0
    limit: int = 0
    by_category: list[CategoryCountModel] = Field(default_factory=list[CategoryCountModel])
    """GF14: every open item counted by exception category, whatever the filter; every
    category listed, 0 when none."""


class ValueModel(BaseModel):
    name: str
    label: str
    value: str
    raw: str
    source: str
    page: int
    quote: str
    box: list[float] | None
    confidence: str
    """High, medium, low or confirmed, worked out by code from the evidence."""
    confidence_reason: str
    ocr: float | None
    """The document reader's score for the line, 0 to 1, when it gave one."""
    was: str | None
    """For a value a person set: the level the AI had given the field."""
    changed: bool
    """True when a person's value is not what the AI read."""
    fax_id: UUID | None = None
    """The fax `page` is on, when it is not the order's own fax: one filed on the order
    later. Open the page on that fax."""


class PathModel(BaseModel):
    stage: str
    label: str
    sub: str
    sub_name: str
    state: str
    confidence: str | None = None
    """How sure the step was, once it has decided."""
    confidence_reason: str = ""


class IntakeOrderConfidenceModel(BaseModel):
    """The order's confidence: the weakest of its critical fields and its steps, and how
    many fields are at each level."""

    level: str
    reason: str
    high: int
    medium: int
    low: int
    confirmed: int


class IntakeCalibrationModel(BaseModel):
    """For one level the AI gave fields: how many, and how many a person then changed."""

    level: str
    fields: int
    share_percent: int
    changed: int
    changed_percent: int | None


class OrderItemModel(BaseModel):
    hcpcs: str
    units: int
    diagnoses: list[str]
    charge_cents: int | None
    authorization_required: bool | None
    price_type: str = ""
    """Rental or purchase: a code from the `price_type` list, or empty."""


class OrderModel(BaseModel):
    id: UUID
    number: str
    state: str
    items: list[OrderItemModel]
    new_setup: bool = True
    order_kind: OrderKind = "new_setup"
    """`new_setup`, `resupply`, `replacement` or `recertification`."""
    type_review: bool = False
    """True when Intake could not decide the type: a person decides it at Review."""
    order_type: str = ""
    """The code from the client's order type list, or empty when the list has none that
    fits."""
    type_reason: str = ""
    """Why the order is of its type, in one sentence."""
    type_by: str = ""
    """`intake` or `person`."""
    length_of_need: int | None = None
    physician_name: str
    physician_npi: str
    order_date: str
    signed_date: str
    payer_id: str
    authorization_number: str
    authorization_expires: str
    same_similar: str
    external_id: str
    order_url: str = ""
    """The order's page in the client's own system, when the hand-over learnt it."""

    @classmethod
    def of(cls, order: Order) -> OrderModel:
        return cls(
            id=order.id,
            number=order.number,
            state=order.state,
            items=[
                OrderItemModel(
                    hcpcs=item.hcpcs,
                    units=item.units,
                    diagnoses=list(item.diagnoses),
                    charge_cents=item.charge_cents,
                    authorization_required=item.authorization_required,
                    price_type=item.price_type,
                )
                for item in order.items
            ],
            new_setup=order.new_setup,
            order_kind=order.kind,
            type_review=order.extras.type_review,
            order_type=order.extras.order_type,
            type_reason=order.extras.type_reason,
            type_by=order.extras.type_by,
            length_of_need=order.extras.length_of_need,
            physician_name=order.physician_name,
            physician_npi=order.physician_npi,
            order_date=order.order_date,
            signed_date=order.signed_date,
            payer_id=order.payer_id,
            authorization_number=order.authorization_number,
            authorization_expires=order.authorization_expires,
            same_similar=order.same_similar,
            external_id=order.external_id,
            order_url=order.extras.handover.url if order.extras.handover else "",
        )


class HandoverModel(BaseModel):
    """What was done in the client's order system at the hand-over. No patient detail."""

    at: datetime | None
    """When the order was read back, or when a person said they entered it by hand."""
    external_id: str
    """The order's id in the client's system."""
    url: str
    """The order's page there. Empty when not known."""
    patient: str
    """found, created, or empty when the system does not say."""
    documents_attached: int | None
    """Null when the system does not say."""
    already_entered: bool
    """The order was already there, so nothing new was made."""
    matched: bool
    """The order read back the same as was sent."""
    differences: list[str]
    """The fields that read back differently. Never their values."""
    by_hand: bool
    """A person entered the order by hand."""
    member: str
    """The Intake team member who did the hand-over."""
    person: UUID | None
    """The person who approved the step, or entered it by hand. Null when Intake went
    ahead on its own."""
    person_at: datetime | None


def _handover_model(view: CaseView) -> HandoverModel | None:
    """The "What was done in your order system" card, from what the hand-over kept on the
    order and the person who approved the step or did it by hand."""
    order = view.order
    record = order.extras.handover if order else None
    by_hand = "by_hand:handover" in view.case.marks
    if record is None and not by_hand:
        return None
    done_at = datetime.fromisoformat(record.at) if record else None
    answered = sorted(
        (
            item
            for item in view.items
            if item.stage == "handover"
            and item.state != "open"
            and item.resolved_by is not None
            and item.resolved_at is not None
        ),
        key=lambda item: item.resolved_at or item.created_at,
    )
    by_hand_item = next(
        (item for item in reversed(answered) if item.resolution == "done_by_hand"), None
    )
    hand = by_hand and (
        done_at is None
        or (by_hand_item is not None and (by_hand_item.resolved_at or done_at) >= done_at)
    )
    if hand:
        person = by_hand_item
    else:
        person = next(
            (
                item
                for item in reversed(answered)
                if item.resolution != "done_by_hand"
                and done_at is not None
                and (item.resolved_at or done_at) <= done_at
            ),
            None,
        )
    kept = None if hand else record
    return HandoverModel(
        at=(person.resolved_at if person else None) if hand else done_at,
        external_id=(kept.external_id if kept else "") or (order.external_id if order else ""),
        url=kept.url if kept else "",
        patient=kept.patient if kept else "",
        documents_attached=kept.documents_attached if kept else None,
        already_entered=kept.already_entered if kept else False,
        matched=kept.matched if kept else True,
        differences=list(kept.differences) if kept else [],
        by_hand=hand,
        member=_NAMES[OWNER["handover"]],
        person=person.resolved_by if person else None,
        person_at=person.resolved_at if person else None,
    )


class CoverageModel(BaseModel):
    payer_id: str
    active: bool
    covered: bool | None
    in_network: bool | None
    copay_cents: int | None
    coinsurance_percent: float | None
    deductible_remaining_cents: int | None
    plan_name: str
    out_of_pocket_remaining_cents: int | None = None
    source: str = "payer"
    """`payer` when the payer's system answered, `phone` when a person called the payer."""
    reference: str = ""
    recorded_by: UUID | None = None
    recorded_at: datetime | None = None
    spoke_to: str = ""
    call_date: str = ""
    has_payer_answer: bool = False
    """True when the payer's full answer is kept and can be opened."""
    result_id: UUID | None = None
    """The eligibility result `coverage` keeps this as: its payer's answer is read from
    `coverage`. None for a case saved before the coverage moved there."""
    check_id: UUID | None = None
    """The eligibility check in `coverage` the answer came from: its verdict is read at
    `/coverage/eligibility/checks/{check_id}`. None when no check made it."""


class AheadModel(BaseModel):
    """A check run while the order waited for the doctor's documents."""

    stage: str
    label: str
    at: datetime
    ok: bool
    detail: str


class PayerAnswerResponse(BaseModel):
    """The payer's whole answer, as it came. It holds patient data."""

    payer_id: str
    reference: str
    answer: str


class DocumentModel(BaseModel):
    kind: str
    label: str
    pages: list[int]
    fax_id: UUID | None = None
    """The fax these pages are on, when it is not the order's own fax."""


class EvidenceModel(BaseModel):
    quote: str
    """The words on the page. Empty for a document."""
    page: int
    """The page to open. 0 when nothing was found."""
    box: list[float] | None
    pages: list[int] = Field(default_factory=list[int])
    """For a document: every page of it."""
    fax_id: UUID | None = None
    """The fax `page` is on, when it is not the order's own fax."""
    page_faxes: list[UUID | None] = Field(default_factory=list[UUID | None])
    """For a document: the fax of each of `pages`, null for the order's own fax."""


class RuleMarkModel(BaseModel):
    passed: bool
    note: str
    by: UUID
    at: datetime


class RequirementResultModel(BaseModel):
    """One qualification requirement: Intake's result, a person's mark, and the evidence."""

    id: str
    """`kind:key`. Send it back to mark the requirement."""
    kind: str
    key: str
    label: str
    hcpcs: list[str]
    intake_passed: bool
    """What Intake decided at the last qualification."""
    passed: bool
    """What counts: the person's mark when there is one, otherwise Intake's result."""
    mark: RuleMarkModel | None
    evidence: EvidenceModel
    intake_result: str = "pass"
    """Intake's own result: pass, fail or needs_review. Needs review blocks like a fail,
    but it is a question for a person, not for the doctor."""
    intake_result_label: str = ""
    """Met, Not met or Needs review."""
    result_reason: str = ""
    """For a typed criterion: what the value was compared with, or the question."""


class RuleNodeModel(BaseModel):
    """A block or a requirement of a rule set as it came out for one product."""

    outcome: str
    """pass, fail or needs_review, with a person's marks taken into account."""
    outcome_label: str
    mode: str | None
    """all or any for a block; null for a requirement."""
    mode_label: str
    """"All of these" or "Any of these" for a block."""
    label: str
    codes: list[str]
    """The HCPCS codes it is limited to. Empty: every code of the rule set."""
    requirement: str
    """For a requirement: its id, the same as in `requirements`."""
    children: list[RuleNodeModel]

    @classmethod
    def of(cls, node: ResultNode) -> RuleNodeModel:
        return cls(
            outcome=node.outcome,
            outcome_label=RESULT_LABEL.get(node.outcome, ""),
            mode=node.mode,
            mode_label=GROUP_LABEL.get(node.mode or "", ""),
            label=node.label,
            codes=list(node.codes),
            requirement=node.requirement,
            children=[cls.of(child) for child in node.children],
        )


class RuleTreeModel(BaseModel):
    """One rule set's blocks for one product at the last qualification."""

    hcpcs: str
    rule_set_id: UUID
    rule_version: int
    source: str
    name: str
    lcd_id: str
    root: RuleNodeModel


def _trees(case: Case) -> list[RuleTreeModel]:
    """The blocks as they stand now: each requirement's result with any mark a person made."""
    outcomes: dict[str, CheckResult] = {}
    for check in case.checks:
        mark = case.mark(check.id)
        outcome = check.outcome if mark is None else ("pass" if mark.passed else "fail")
        outcomes[check.id] = (
            "pass" if outcome == "pass" else "fail" if outcome == "fail" else "needs_review"
        )

    def model(tree: AppliedTree) -> RuleTreeModel:
        return RuleTreeModel(
            hcpcs=tree.hcpcs,
            rule_set_id=tree.rule_set_id,
            rule_version=tree.rule_version,
            source=tree.source,
            name=tree.name,
            lcd_id=tree.lcd_id,
            root=RuleNodeModel.of(regrade(tree.root, outcomes)),
        )

    return [model(tree) for tree in case.rule_trees]


class ClassifiedPageModel(BaseModel):
    page: int
    kind: str
    label: str
    by: UUID
    at: datetime


class CaseProcessModel(BaseModel):
    """The client's own process an order follows, and the custom step it waits at."""

    id: UUID
    version: int
    name: str
    custom_step: str
    custom_step_label: str


class CaseResponse(BaseModel):
    card: CaseCard
    documents: list[DocumentModel]
    values: list[ValueModel]
    missing: list[str]
    marks: list[str]
    order: OrderModel | None
    coverage: CoverageModel | None
    share_cents: int | None
    path: list[PathModel]
    items: list[ItemModel]
    activity: list[ActivityModel]
    fax_received_at: datetime | None
    fax_source: str
    confidence: IntakeOrderConfidenceModel
    eligibility_attempts: list[AttemptModel] = Field(default_factory=list[AttemptModel])
    """The payers tried at the last eligibility check, in order."""
    ahead: list[AheadModel] = Field(default_factory=list[AheadModel])
    """Checks run while the order waited for documents."""
    fax_id: UUID | None = None
    fax_pictures: bool = False
    """True when the fax has page pictures: it is a PDF or an image, not a synthetic text
    fax."""
    requirements: list[RequirementResultModel] = Field(default_factory=list[RequirementResultModel])
    """Each qualification requirement at the last qualification."""
    rule_trees: list[RuleTreeModel] = Field(default_factory=list[RuleTreeModel])
    """Each rule set's blocks ("all of these", "any of these") per product, whose
    requirements are those in `requirements`. Empty on an order qualified before blocks."""
    classified: list[ClassifiedPageModel] = Field(default_factory=list[ClassifiedPageModel])
    """Pages a person classified by hand."""
    form_reference: str = ""
    """The reference on the order status form sent to the doctor. Empty before the first."""
    process: CaseProcessModel | None = None
    """The client's own process the order follows. None for the built-in process."""
    handover: HandoverModel | None = None
    """What was done in the client's order system at the hand-over. None before it."""
    checks: CaseChecksModel | None = None
    """Sections A (required documents), C (Rx validity) and the result summary, with the
    matrix and versions of the last checks run. B is `requirements` and `rule_trees`."""
    endpoint: EndpointRunModel | None = None
    """GF15: where the AI's part stopped and the person's task after it. None when the
    organization's endpoint was off when the order finished."""

    @classmethod
    def of(cls, view: CaseView) -> CaseResponse:
        case = view.case
        coverage = case.coverage
        sure = overall(case)
        return cls(
            endpoint=EndpointRunModel.of(case.endpoint) if case.endpoint is not None else None,
            handover=_handover_model(view),
            process=CaseProcessModel(
                id=case.process_id,
                version=case.process_version,
                name=case.process_name,
                custom_step=case.custom_step,
                custom_step_label=view.custom_step_label,
            )
            if case.process_id is not None
            else None,
            confidence=IntakeOrderConfidenceModel(
                level=sure.level,
                reason=sure.reason,
                high=sure.high,
                medium=sure.medium,
                low=sure.low,
                confirmed=sure.confirmed,
            ),
            card=CaseCard.of(case),
            documents=[
                DocumentModel(
                    kind=d.kind, label=DOCUMENT_LABEL[d.kind], pages=list(d.pages), fax_id=d.fax_id
                )
                for d in case.documents
            ],
            values=[
                ValueModel(
                    name=v.name,
                    label=BY_NAME[v.name].label
                    if v.name in BY_NAME
                    else v.name.removeprefix("finding:"),
                    value=v.value,
                    raw=v.raw,
                    source=v.source,
                    page=v.page,
                    quote=v.quote,
                    box=list(v.box) if v.box else None,
                    confidence=v.confidence,
                    confidence_reason=v.why,
                    ocr=v.ocr,
                    was=v.was,
                    changed=v.changed,
                    fax_id=v.fax_id,
                )
                for v in case.values
            ],
            missing=list(case.missing),
            marks=sorted(case.marks),
            order=OrderModel.of(view.order) if view.order else None,
            coverage=CoverageModel(
                payer_id=coverage.payer_id,
                active=coverage.active,
                covered=coverage.covered,
                in_network=coverage.in_network,
                copay_cents=coverage.copay_cents,
                coinsurance_percent=coverage.coinsurance_percent,
                deductible_remaining_cents=coverage.deductible_remaining_cents,
                plan_name=coverage.plan_name,
                out_of_pocket_remaining_cents=coverage.out_of_pocket_remaining_cents,
                source=coverage.source,
                reference=coverage.reference,
                recorded_by=coverage.recorded_by,
                recorded_at=coverage.recorded_at,
                spoke_to=coverage.spoke_to,
                call_date=coverage.call_date,
                has_payer_answer=bool(coverage.raw),
                result_id=coverage.result_id,
                check_id=coverage.check_id,
            )
            if coverage
            else None,
            eligibility_attempts=_attempts(case),
            ahead=[
                AheadModel(
                    stage=check.stage,
                    label=STAGE_LABEL[check.stage],
                    at=check.at,
                    ok=check.ok,
                    detail=check.detail,
                )
                for check in case.ahead
            ],
            share_cents=case.share_cents,
            path=[
                PathModel(
                    stage=s.stage,
                    label=s.label,
                    sub=s.sub,
                    sub_name=_NAMES[s.sub],
                    state=s.state,
                    confidence=s.confidence.level if s.confidence else None,
                    confidence_reason=s.confidence.reason if s.confidence else "",
                )
                for s in view.path
            ],
            items=[ItemModel.of(item, case.number, case) for item in view.items],
            activity=[ActivityModel.of(line) for line in view.activity],
            fax_received_at=view.fax.received_at if view.fax else None,
            fax_source=view.fax.source if view.fax else "",
            fax_id=view.fax.id if view.fax else None,
            fax_pictures=view.fax is not None and view.fax.content_type != "text/plain",
            requirements=[_requirement(check, case) for check in case.checks],
            rule_trees=_trees(case),
            classified=[
                ClassifiedPageModel(
                    page=item.page,
                    kind=item.kind,
                    label=DOCUMENT_LABEL[item.kind],
                    by=item.by,
                    at=item.at,
                )
                for item in case.classified
            ],
            form_reference=case.form_reference,
            checks=CaseChecksModel.of(case),
        )


def _requirement(check: RuleCheck, case: Case) -> RequirementResultModel:
    mark = case.mark(check.id)
    found = evidence(check, case)
    return RequirementResultModel(
        id=check.id,
        kind=check.kind,
        key=check.key,
        label=check.label,
        hcpcs=list(check.hcpcs),
        intake_passed=check.passed,
        passed=result_of(check, case.rule_marks),
        mark=RuleMarkModel(passed=mark.passed, note=mark.note, by=mark.by, at=mark.at)
        if mark
        else None,
        evidence=EvidenceModel(
            quote=found.quote,
            page=found.page,
            box=list(found.box) if found.box else None,
            pages=list(found.pages),
            fax_id=found.fax_id,
            page_faxes=list(found.page_faxes),
        ),
        intake_result=check.outcome,
        intake_result_label=RESULT_LABEL.get(check.outcome, ""),
        result_reason=check.why,
    )


class LineModel(BaseModel):
    text: str
    box: list[float]
    ocr: float | None = None
    """The document reader's score for the line, 0 to 1, when it gave one."""


class PageModel(BaseModel):
    number: int
    lines: list[LineModel]
    fax_id: UUID | None = None
    """The fax this page is on. The order's own fax comes first."""


class PlaceModel(BaseModel):
    """Where a value's words are on the fax."""

    index: int
    """The value's position in the case's `values`."""
    page: int
    box: list[float] | None
    """Left, top, right, bottom as fractions of the page. None when only the page is
    known: open the page without a box."""
    fax_id: UUID | None = None
    """The fax the page is on."""


class PagesResponse(BaseModel):
    pages: list[PageModel]
    places: list[PlaceModel] = Field(default_factory=list[PlaceModel])


class FaxModel(BaseModel):
    id: UUID
    source: str
    sender: str
    received_at: datetime
    state: str
    page_count: int
    problem: str
    priority: str
    tag: str
    comment: str
    assigned_to: UUID | None
    reject_reason: str
    cases: list[CaseCard]
    version: int = 1
    """The version of the file the fax uses now. Page edits add versions."""
    split_from: UUID | None = None
    merged_into: UUID | None = None

    @classmethod
    def of(cls, fax: Fax, cases: tuple[Case, ...]) -> FaxModel:
        return cls(
            version=fax.version,
            split_from=fax.split_from,
            merged_into=fax.merged_into,
            id=fax.id,
            source=fax.source,
            sender=fax.sender,
            received_at=fax.received_at,
            state=fax.state,
            page_count=fax.page_count,
            problem=fax.problem,
            priority=fax.priority,
            tag=fax.tag,
            comment=fax.comment,
            assigned_to=fax.assigned_to,
            reject_reason=fax.reject_reason,
            cases=[CaseCard.of(case) for case in cases],
        )


class InboxQueueModel(BaseModel):
    kind: str
    label: str = ""
    """The kind of document the queue is for, in words. Ignored on save."""
    name: str = Field(max_length=60)
    owner: UUID | None = None
    """Who each new item of the queue is given to. Null: anyone may take it."""


class InboxFaxModel(FaxModel):
    """A fax as the inbox shows it: its kind, where it went, and its cover note."""

    kind: str = ""
    """new_order, authorization_reply, records_request, signed_form, remittance,
    payer_letter, marketing_junk or other. Empty while it is being sorted."""
    kind_label: str = ""
    status: str = "new"
    """new, exception, processed, rejected or set_aside."""
    outcome: str = ""
    """What will happen or happened to the fax, in one short phrase."""
    queue: str | None = None
    """The queue the fax waits in now, if any."""
    queue_name: str = ""
    subject: str = ""
    """The subject of the email the fax came in."""
    cover_note: str = ""
    """The email's body, read as the fax's cover note."""
    copy_of: UUID | None = None
    """For a fax set aside as a copy: the earlier fax it looks like."""
    copy_of_sender: str = ""
    copy_of_received_at: datetime | None = None

    @classmethod
    def entry(cls, found: InboxEntry, queues: tuple[InboxQueue, ...]) -> InboxFaxModel:
        base = FaxModel.of(found.fax, found.cases)
        queue = queue_for(queues, found.queue) if found.queue else None
        return cls(
            **base.model_dump(),
            kind=found.kind,
            kind_label=INBOX_KIND_LABEL.get(found.kind, ""),
            status=found.status,
            outcome=found.outcome,
            queue=found.queue,
            queue_name=queue.name if queue else "",
            subject=found.fax.subject,
            cover_note=found.fax.cover_note,
            copy_of=found.fax.copy_of,
            copy_of_sender=found.copy_of.sender if found.copy_of else "",
            copy_of_received_at=found.copy_of.received_at if found.copy_of else None,
        )


def _queue_models(queues: tuple[InboxQueue, ...]) -> list[InboxQueueModel]:
    return [
        InboxQueueModel(
            kind=queue.kind, label=INBOX_KIND_LABEL[queue.kind], name=queue.name, owner=queue.owner
        )
        for queue in queues
    ]


class FaxesResponse(BaseModel):
    faxes: list[InboxFaxModel]
    kinds: dict[str, int] = Field(default_factory=dict[str, int])
    """How many faxes of each kind match the search, queue and status."""
    statuses: dict[str, int] = Field(default_factory=dict[str, int])
    """How many faxes in each status match the search, kind and queue."""
    queues: list[InboxQueueModel] = Field(default_factory=list[InboxQueueModel])
    matched: int = 0
    """How many faxes match, before at most 200 are shown."""


class UploadBody(BaseModel):
    name: str = Field(max_length=300)
    content_type: str = Field(max_length=100)
    # The file, base64 encoded. 25 MB of file is about 34 million characters.
    data: str = Field(max_length=35_000_000)


class UploadResponse(BaseModel):
    cases: list[CaseCard]


class ResolveBody(BaseModel):
    action: str = Field(max_length=80)
    values: dict[str, str] = Field(default_factory=dict)
    note: str = Field(default="", max_length=4000)


class AssignBody(BaseModel):
    user_id: UUID | None = None


class RequirementModel(BaseModel):
    kind: str = Field(max_length=30)
    key: str = Field(max_length=80)
    label: str = Field(max_length=200)
    days: int = 0
    criterion: dict[str, Any] | None = None
    """For a field or a finding: what its value must be (type, op and its values). None:
    being there is enough."""
    evidence: list[str] = Field(default_factory=list[str])
    """The evidence scope: the document types whose pages may satisfy it. Empty: any."""


class RuleSetModel(BaseModel):
    id: UUID
    source: str
    hcpcs: str
    payer_id: str
    version: int
    name: str
    requirements: list[RequirementModel]
    current: bool

    @classmethod
    def of(cls, rule: RuleSet, current: bool) -> RuleSetModel:
        return cls(
            id=rule.id,
            source=rule.source,
            hcpcs=rule.hcpcs,
            payer_id=rule.payer_id,
            version=rule.version,
            name=rule.name,
            requirements=[
                RequirementModel(
                    kind=r.kind,
                    key=r.key,
                    label=r.label,
                    days=r.days,
                    criterion=criterion_body(r.criterion) if r.criterion else None,
                    evidence=list(r.evidence),
                )
                for r in rule.requirements
            ],
            current=current,
        )


class FeeLineModel(BaseModel):
    payer_id: str = Field(default="", max_length=40)
    hcpcs: str = Field(max_length=20)
    charge_cents: int
    authorization_required: bool
    begins: str = Field(default="", max_length=20)
    ends: str = Field(default="", max_length=20)
    max_units: int = 0
    price_type: str = Field(default="", max_length=40)
    """Rental or purchase: a code from the `price_type` list, or empty."""


class FeeLinesBody(BaseModel):
    lines: list[FeeLineModel] = Field(max_length=5000)


class OpportunityRuleModel(BaseModel):
    icd_prefix: str = Field(max_length=12)
    suggestion: str = Field(max_length=300)


class OpportunityRulesBody(BaseModel):
    rules: list[OpportunityRuleModel] = Field(max_length=200)


class OpportunityModel(BaseModel):
    id: UUID
    case_id: UUID
    suggestion: str
    created_at: datetime


class OpportunitiesResponse(BaseModel):
    rules: list[OpportunityRuleModel]
    found: list[OpportunityModel]


class CauseCountModel(BaseModel):
    cause: Cause
    label: str
    count: int


class NumbersResponse(BaseModel):
    days: int
    faxes: int
    faxes_by_email: int
    faxes_uploaded: int
    cases: int
    new_patients: int
    existing_patients: int
    finished: int
    needed_a_person: int
    fields_corrected: int
    waiting_now: int
    by_day: list[tuple[str, int]]
    calibration: list[IntakeCalibrationModel]
    """For each level the AI gave a field, how often a person later changed it."""
    fields_confirmed: int
    by_category: list[CategoryCountModel] = Field(default_factory=list[CategoryCountModel])
    """GF14: the period's items (open or settled, audits and planned tasks left out) by
    exception category."""
    by_cause: list[CauseCountModel] = Field(default_factory=list[CauseCountModel])
    """GF14: the same items by cause, so the share that were AI or reading mistakes shows."""

    @classmethod
    def of(cls, numbers: Numbers) -> NumbersResponse:
        return cls(
            by_category=[
                CategoryCountModel(category=key, label=CATEGORY_LABEL[key], count=count)
                for key, count in numbers.by_category
            ],
            by_cause=[
                CauseCountModel(cause=key, label=CAUSE_LABEL[key], count=count)
                for key, count in numbers.by_cause
            ],
            calibration=[
                IntakeCalibrationModel(
                    level=row.level,
                    fields=row.fields,
                    share_percent=row.share_percent,
                    changed=row.changed,
                    changed_percent=row.changed_percent,
                )
                for row in numbers.calibration
            ],
            fields_confirmed=numbers.fields_confirmed,
            days=numbers.days,
            faxes=numbers.faxes,
            faxes_by_email=numbers.faxes_by_email,
            faxes_uploaded=numbers.faxes_uploaded,
            cases=numbers.cases,
            new_patients=numbers.new_patients,
            existing_patients=numbers.existing_patients,
            finished=numbers.finished,
            needed_a_person=numbers.needed_a_person,
            fields_corrected=numbers.fields_corrected,
            waiting_now=numbers.waiting_now,
            by_day=list(numbers.by_day),
        )


async def _overview(client: ClientIntake) -> IntakeOverviewResponse:
    return IntakeOverviewResponse.of(await client.desk.agent(client.tenant_id), client.paid)


@router.get("", **SEE_SETTINGS)
async def get_intake(client: Viewer) -> IntakeOverviewResponse:
    return await _overview(client)


@router.post("/hire", **CHANGE_SETTINGS)
async def hire_intake(client: Client) -> IntakeOverviewResponse:
    await client.desk.hire(client.tenant_id, client.actor)
    return await _overview(client)


@router.put("/settings", **CHANGE_SETTINGS)
async def save_intake_settings(body: IntakeSettingsModel, client: Client) -> IntakeOverviewResponse:
    settings = body.settings()
    kept = await client.desk.agent(client.tenant_id)
    if kept is not None:
        # Settings saved on their own screens are not on this form: keep them.
        settings = replace(
            settings,
            inbox_queues=kept.settings.inbox_queues,
            copy_days=kept.settings.copy_days,
            filing=kept.settings.filing,
        )
        if body.process_ceiling is None:
            settings = replace(settings, process_ceiling=kept.settings.process_ceiling)
        if body.compliance_due_days is None:
            settings = replace(settings, compliance_due_days=kept.settings.compliance_due_days)
    await client.desk.save_settings(
        client.tenant_id,
        client.actor,
        settings,
        Branch(body.branch_name, body.branch_npi, body.branch_tax_id),
    )
    return await _overview(client)


@router.get("/live", **SEE_ORDERS)
async def get_intake_live(client: Viewer) -> LiveResponse:
    return LiveResponse.of(await client.desk.live(client.tenant_id))


def _filters_used(**given: str | list[str] | None) -> list[str]:
    """The names of the filters a list was asked with, for the audit log. Never their
    values: a search may be a patient's name."""
    return [name for name, value in given.items() if value]


async def _identities(
    client: ClientIntake, cases: list[Case], list_name: str, filters: list[str]
) -> dict[UUID, PatientIdentity]:
    """Each order's full patient name and date of birth, for a person allowed to see them
    on a list (W6), with one audit entry for the list. Empty for anyone else, who gets
    initials: the decision is made here, so a browser never receives what it may not show."""
    gate = client.identity
    if gate is None or not await gate.allowed(client.actor.user_id):
        return {}
    found = {case.id: identity_of(case) for case in cases}
    found = {key: value for key, value in found.items() if value.shown}
    await gate.shown(client.actor.user_id, list_name, patients_counted(found.values()), filters)
    return found


@router.get("/board", **SEE_ORDER_LIST)
async def get_intake_board(
    client: Viewer,
    received_from: str = "",
    received_to: str = "",
    assignee: str = "",
    tag: Annotated[list[str] | None, Query()] = None,
    status: Annotated[list[str] | None, Query()] = None,
    confidence: str = "",
    payer: Annotated[list[str] | None, Query()] = None,
    order_type: Annotated[list[str] | None, Query()] = None,
    patient: str = "",
    q: Annotated[str, Query(max_length=200)] = "",
    queue: str = "",
    per_column: Annotated[int, Query(ge=1, le=500)] = PER_COLUMN,
    column: Annotated[str, Query(max_length=40)] = "",
    offset: Annotated[int, Query(ge=0)] = 0,
) -> BoardResponse:
    """The board, filtered and searched on the server. Every filter is optional; with no
    status the open ones are shown. `q` searches the order and case number, the
    references, and the patient's name and date of birth.

    Every column says how many cards it has (`total`) and carries its first `per_column`
    cards. With `column`, only that column's cards from `offset` ("Show more"); the other
    columns keep their counts and carry no cards."""
    wanted = clean_filter(
        received_from=received_from,
        received_to=received_to,
        assignee=assignee,
        tags=tag or (),
        statuses=status or (),
        confidence=confidence,
        payers=payer or (),
        order_types=order_type or (),
        patient=patient,
        search=q,
        queue=queue,
    )
    if client.board is None:
        raise ServiceUnavailableError("the order board is not configured")
    view = await client.board.view(
        client.tenant_id,
        client.actor.user_id,
        wanted,
        per_column=per_column,
        column=column,
        offset=offset,
    )
    tags = {choice.key: choice.label for choice in view.tags}
    applied = view.wanted
    full = await _identities(
        client,
        [card.case for column in view.columns for card in column.cards],
        "board",
        _filters_used(
            received_from=received_from,
            received_to=received_to,
            assignee=assignee,
            tag=tag,
            status=status,
            confidence=confidence,
            payer=payer,
            order_type=order_type,
            patient=patient,
            search=q,
            queue=queue,
        ),
    )
    return BoardResponse(
        columns=[
            ColumnModel(
                key=column.status.key,
                label=column.status.label,
                cases=[
                    BoardCardModel.of_card(card, tags, full.get(card.case.id))
                    for card in column.cards
                ],
                total=column.total,
                offset=column.offset,
            )
            for column in view.columns
        ],
        shown=view.shown,
        confidence_counts=dict(view.confidence_counts),
        filter=BoardFilterModel(
            received_from=applied.received_from,
            received_to=applied.received_to,
            assignee=applied.assignee,
            tags=sorted(applied.tags),
            statuses=[s.key for s in WORK_STATUSES if s.key in applied.statuses],
            confidence=applied.confidence,
            payers=sorted(applied.payers),
            order_types=sorted(applied.order_types),
            patient=applied.patient,
            search=applied.search,
            queue=applied.queue,
        ),
        statuses=[BoardStatusModel(key=s.key, label=s.label, open=s.open) for s in WORK_STATUSES],
        payers=[BoardChoiceModel(key=c.key, label=c.label) for c in view.payers],
        tags=[BoardChoiceModel(key=c.key, label=c.label) for c in view.tags],
        order_types=[BoardChoiceModel(key=c.key, label=c.label) for c in view.order_types],
        me=client.actor.user_id,
        can_assign_others=client.actor.administrator,
        per_column=view.per_column,
    )


class IntakeWorkerModel(BaseModel):
    user_id: UUID
    name: str
    """The member's name, or empty when it is not known."""
    you: bool


class IntakeWorkersResponse(BaseModel):
    workers: list[IntakeWorkerModel]
    """Members who may work intake orders. Without the host's list, only you."""
    can_assign_others: bool


@router.get("/workers", **SEE_ORDERS)
async def get_intake_workers(client: Viewer) -> IntakeWorkersResponse:
    """Who an order can be assigned to: members allowed to change intake orders."""
    me = client.actor.user_id
    found = await client.board.workers(client.tenant_id, me) if client.board is not None else ()
    return IntakeWorkersResponse(
        workers=[
            IntakeWorkerModel(user_id=w.user_id, name=w.name, you=w.user_id == me) for w in found
        ],
        can_assign_others=client.actor.administrator,
    )


class BulkAssignBody(BaseModel):
    case_ids: list[UUID] = Field(min_length=1, max_length=200)
    user_id: UUID | None = None


class BulkAssignResponse(BaseModel):
    cases: list[CaseCard]


@router.post("/board/assign", **CHANGE_ORDERS)
async def assign_intake_cases(body: BulkAssignBody, client: Client) -> BulkAssignResponse:
    """Assign several orders from the board at once. Giving them to someone else, or
    taking them off someone, is for a manager."""
    cases = await client.desk.assign_cases(
        client.tenant_id, client.actor, body.case_ids, body.user_id
    )
    return BulkAssignResponse(cases=[CaseCard.of(case) for case in cases])


class WorkStatusModel(BaseModel):
    key: str
    label: str
    count: int
    open: bool
    """False for Finished, Closed and Stopped in Shadow."""


class WorkRowModel(BaseModel):
    card: CaseCard
    status: str
    status_label: str
    received_at: datetime
    """When the fax arrived."""
    age: str
    """Time since the fax arrived, in short words such as "3 h" or "2 d"."""
    over: bool
    """True when the order is open and older than the client's time limit."""
    today: bool
    """The fax arrived today, in the client's time zone."""
    owner: str
    """The team member the order is with now."""
    doctor: str
    items: list[str]
    """The HCPCS codes read from the fax."""
    order_type: str = ""
    """The order type's code in the client's list, or empty before there is an order."""
    order_type_label: str = ""
    item_words: str = ""
    """The order's items named, each with its code (P30). Empty before there is an
    order."""
    assigned_name: str = ""
    """The name of the person the order is assigned to (`card.assigned_to`), when known."""
    queue: str = ""
    """The key of the people's queue its status goes to; empty when Intake works it alone."""
    queue_name: str = ""
    patient_name: str = ""
    """The patient's full name, only for a person allowed to see it (W6); else empty and
    `card.patient` (initials) is shown."""
    patient_dob: str = ""
    """The patient's date of birth as MM/DD/YYYY, on the same terms as `patient_name`."""


class WorkFilterModel(BaseModel):
    """The work list's filters, cleaned as the board cleans them."""

    received_from: date | None = None
    received_to: date | None = None
    assignee: str = "anyone"
    payers: list[str] = Field(default_factory=list[str])
    queue: str = ""
    """Every queue (empty), "mine", or one queue's key."""


class WorkResponse(BaseModel):
    rows: list[WorkRowModel]
    statuses: list[WorkStatusModel]
    open_count: int
    faxes_today: int
    faxes_today_sorted: int
    needs_person: int
    needs_person_statuses: int
    over_limit: int
    oldest_over: str
    ready_to_schedule: int
    sla_hours: int
    payers: list[BoardChoiceModel] = Field(default_factory=list[BoardChoiceModel])
    """The payers on the orders read, for the payer filter."""
    filter: WorkFilterModel | None = None
    filtered: bool = False
    """Whether a filter narrowed the rows; the strip and tile counts are then of them."""
    me: UUID | None = None
    total: int = 0
    """How many orders the table shows in all (`show`, `tile`, `confidence`); `rows` is
    the page from `offset`."""
    offset: int = 0
    limit: int = 0
    confidence_counts: dict[str, int] = Field(default_factory=dict[str, int])
    """For each confidence level, and "all", how many orders fit the table but its
    confidence."""


@router.get("/work", **SEE_ORDER_LIST)
async def get_intake_work(
    client: Viewer,
    received_from: str = "",
    received_to: str = "",
    assignee: str = "",
    payer: Annotated[list[str] | None, Query()] = None,
    queue: str = "",
    show: Annotated[str, Query(max_length=40)] = "",
    tile: Annotated[str, Query(max_length=10)] = "",
    confidence: Annotated[str, Query(max_length=20)] = "",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = WORK_PAGE,
) -> WorkResponse:
    """The work list: every order with its status, age, order type, owner and assignee,
    and the counts for the status strip and the tiles, in one call. The filters are the
    board's: the days the fax arrived on, who it is assigned to, the payer, and the
    people's queue (every queue, "mine", or a queue's key). The counts are of the rows
    that fit.

    The table pages: `show` is "all" (the default), "open" or one status's key, `tile`
    one of the tiles (today, needs, over, ready), `confidence` a level; `rows` is the page
    from `offset`, `limit` long, and `total` how many there are. Only the page's orders
    are opened."""
    wanted = clean_filter(
        received_from=received_from,
        received_to=received_to,
        assignee=assignee,
        payers=payer or (),
        queue=queue,
    )
    view = clean_work_view(show=show, tile=tile, confidence=confidence, offset=offset, limit=limit)
    work = await client.desk.work(client.tenant_id, client.actor.user_id, wanted, view)
    full = await _identities(
        client,
        [row.case for row in work.rows],
        "work list",
        _filters_used(
            received_from=received_from,
            received_to=received_to,
            assignee=assignee,
            payer=payer,
            queue=queue,
        ),
    )
    nobody = PatientIdentity("", "")
    return WorkResponse(
        rows=[
            WorkRowModel(
                patient_name=full.get(row.case.id, nobody).name,
                patient_dob=full.get(row.case.id, nobody).dob,
                card=CaseCard.of(row.case),
                status=row.status.key,
                status_label=row.status.label,
                received_at=row.received_at,
                age=row.age,
                over=row.over,
                today=row.today,
                owner=_NAMES[row.case.owner],
                doctor=row.case.written("physician_name"),
                items=list(dict.fromkeys(row.case.all("hcpcs_codes"))),
                item_words=row.item_words,
                order_type=row.order_type,
                order_type_label=row.order_type_label,
                assigned_name=row.assigned_name,
                queue=row.queue,
                queue_name=row.queue_name,
            )
            for row in work.rows
        ],
        statuses=[
            WorkStatusModel(key=status.key, label=status.label, count=count, open=status.open)
            for status, count in work.counts
        ],
        open_count=work.open_count,
        faxes_today=work.faxes_today,
        faxes_today_sorted=work.faxes_today_sorted,
        needs_person=work.needs_person,
        needs_person_statuses=work.needs_person_statuses,
        over_limit=work.over_limit,
        oldest_over=work.oldest_over,
        ready_to_schedule=work.ready_to_schedule,
        sla_hours=work.sla_hours,
        payers=[BoardChoiceModel(key=key, label=label) for key, label in work.payers],
        filter=WorkFilterModel(
            received_from=wanted.received_from,
            received_to=wanted.received_to,
            assignee=wanted.assignee,
            payers=sorted(wanted.payers),
            queue=wanted.queue,
        ),
        filtered=work.filtered,
        me=client.actor.user_id,
        total=work.total,
        offset=work.offset,
        limit=work.limit,
        confidence_counts=dict(work.confidence_counts),
    )


@router.get("/cases/{case_id}", **SEE_ORDERS)
async def get_intake_case(case_id: UUID, client: Viewer) -> CaseResponse:
    return CaseResponse.of(await client.desk.case(client.tenant_id, case_id))


@router.get("/cases/{case_id}/pages", **SEE_ORDERS)
async def get_intake_case_pages(case_id: UUID, client: Viewer) -> PagesResponse:
    texts = await client.desk.fax_pages(client.tenant_id, case_id)
    places = await client.desk.places(client.tenant_id, case_id)
    return PagesResponse(
        places=[
            PlaceModel(
                index=place.index,
                page=place.page,
                box=list(place.box) if place.box else None,
                fax_id=place.fax_id,
            )
            for place in places
        ],
        pages=[
            PageModel(
                number=page.number,
                lines=[
                    LineModel(
                        text=line.text,
                        box=[line.box.left, line.box.top, line.box.right, line.box.bottom],
                        ocr=line.confidence,
                    )
                    for line in page.lines
                ],
                fax_id=fax_id,
            )
            for fax_id, text in texts
            for page in text.pages
        ],
    )


@router.get("/cases/{case_id}/payer-answer", **SEE_ORDERS)
async def get_intake_payer_answer(case_id: UUID, client: Viewer) -> PayerAnswerResponse:
    """The payer's full eligibility answer kept with the coverage."""
    coverage = (await client.desk.case(client.tenant_id, case_id)).case.coverage
    if coverage is None or not coverage.raw:
        raise NotFoundError("the payer's answer is not kept for this order")
    return PayerAnswerResponse(
        payer_id=coverage.payer_id, reference=coverage.reference, answer=coverage.raw
    )


class MarkBody(BaseModel):
    requirement: str = Field(max_length=200)
    """The requirement's `id`, such as `finding:ahi`."""
    result: str = Field(max_length=10)
    """`pass`, `fail` or `clear`."""
    note: str = Field(default="", max_length=300)
    """Why, in a few words. Needed to mark pass or fail."""


@router.post("/cases/{case_id}/requirements/mark", **CHANGE_REVIEW)
async def mark_intake_requirement(case_id: UUID, body: MarkBody, client: Client) -> CaseResponse:
    """Mark a qualification requirement as met or not met, or clear the mark. Intake never
    overwrites a mark; the next qualification uses it."""
    results = {"pass": True, "fail": False, "clear": None}
    if body.result not in results:
        raise ValidationError("the result is pass, fail or clear")
    await client.desk.mark_requirement(
        client.tenant_id, client.actor, case_id, body.requirement, results[body.result], body.note
    )
    return CaseResponse.of(await client.desk.case(client.tenant_id, case_id))


class ClassifyBody(BaseModel):
    kind: str = Field(max_length=40)
    """A document type, one of `document_kinds`."""
    fax_id: UUID | None = None
    """For a page of a fax filed on the order later: that fax. None for the order's own fax."""


@router.post("/cases/{case_id}/pages/{page}/classify", **CHANGE_ORDERS)
async def classify_intake_page(
    case_id: UUID, page: int, body: ClassifyBody, client: Client
) -> CaseResponse:
    """Say what document a page is. The sorter never changes it after this, and the order
    checks its documents again."""
    await client.desk.reclassify(
        client.tenant_id, client.actor, case_id, page, body.kind, body.fax_id
    )
    return CaseResponse.of(await client.desk.case(client.tenant_id, case_id))


@router.post("/cases/{case_id}/setup-done", **CHANGE_ORDERS)
async def mark_intake_setup_done(case_id: UUID, client: Client) -> CaseResponse:
    await client.desk.setup_done(client.tenant_id, case_id)
    return CaseResponse.of(await client.desk.case(client.tenant_id, case_id))


@router.get("/faxes", **SEE_ORDERS)
async def list_intake_faxes(
    client: Viewer,
    q: Annotated[str, Query(max_length=200)] = "",
    kind: Annotated[str, Query(max_length=40)] = "",
    queue: Annotated[str, Query(max_length=40)] = "",
    status: Annotated[str, Query(max_length=40)] = "",
) -> FaxesResponse:
    """The inbox: the newest faxes with their kind and where each went. `q` searches the
    sender and fax number, the email's subject and cover note, the patient's name once
    read, and order, case and form references."""
    page = await client.desk.inbox.list(
        client.tenant_id, InboxQuery(text=q, kind=kind, queue=queue, status=status)
    )
    return FaxesResponse(
        faxes=[InboxFaxModel.entry(entry, page.queues) for entry in page.entries],
        kinds=dict(page.kinds),
        statuses=dict(page.statuses),
        queues=_queue_models(page.queues),
        matched=page.matched,
    )


class InboxSettingsModel(BaseModel):
    queues: list[InboxQueueModel] = Field(max_length=10)
    copy_days: int = 14
    """A fax from the same sender, with the same pages and words as one received within
    this many days, is set aside as a copy. 1 to 90."""


@router.get("/inbox/settings", **SEE_SETTINGS)
async def get_intake_inbox_settings(client: Viewer) -> InboxSettingsModel:
    queues, days = await client.desk.inbox.queues(client.tenant_id)
    return InboxSettingsModel(queues=_queue_models(queues), copy_days=days)


@router.put("/inbox/settings", **CHANGE_SETTINGS)
async def save_intake_inbox_settings(
    body: InboxSettingsModel, client: Client
) -> InboxSettingsModel:
    queues: list[InboxQueue] = []
    for item in body.queues:
        found = queue_kind(item.kind)
        if found is None:
            raise ValidationError(f"unknown queue: {item.kind}")
        queues.append(InboxQueue(found, item.name, item.owner))
    agent = await client.desk.inbox.save_settings(
        client.tenant_id,
        administrator=client.actor.administrator,
        queues=queues,
        copy_days=body.copy_days,
    )
    return InboxSettingsModel(
        queues=_queue_models(agent.settings.inbox_queues), copy_days=agent.settings.copy_days
    )


class InboxTargetModel(BaseModel):
    kind: str
    """order or patient."""
    id: UUID
    label: str
    detail: str


class InboxTargetsResponse(BaseModel):
    targets: list[InboxTargetModel]


@router.get("/inbox/targets", **SEE_ORDERS)
async def find_intake_inbox_targets(
    client: Viewer, q: Annotated[str, Query(max_length=100)] = ""
) -> InboxTargetsResponse:
    """Open orders and patients a document can be filed on."""
    found = await client.desk.inbox.targets(client.tenant_id, q)
    return InboxTargetsResponse(
        targets=[
            InboxTargetModel(kind=t.kind, id=t.id, label=t.label, detail=t.detail) for t in found
        ]
    )


@router.post("/faxes/{fax_id}/not-a-copy", **CHANGE_ORDERS)
async def release_intake_fax_copy(fax_id: UUID, client: Client) -> UploadResponse:
    """A fax set aside as a copy is not one: it is sorted and moved on."""
    cases = await client.desk.inbox.not_a_copy(client.tenant_id, fax_id)
    return UploadResponse(cases=[CaseCard.of(case) for case in cases])


@router.post("/inbox/{case_id}/take-back", **CHANGE_ORDERS)
async def take_back_intake_junk(case_id: UUID, client: Client) -> UploadResponse:
    """Take a fax back from junk. A person then says what it is."""
    case = await client.desk.inbox.take_back(client.tenant_id, case_id)
    return UploadResponse(cases=[CaseCard.of(case)])


@router.post("/faxes", **CHANGE_ORDERS)
async def upload_intake_fax(body: UploadBody, client: Client) -> UploadResponse:
    try:
        data = base64.b64decode(body.data, validate=True)
    except binascii.Error, ValueError:
        raise ValidationError("the file could not be read") from None
    cases = await client.desk.upload(
        client.tenant_id, client.actor, data=data, content_type=body.content_type, name=body.name
    )
    return UploadResponse(cases=[CaseCard.of(case) for case in cases])


class TypedReferralBody(BaseModel):
    """A referral typed in with no document, such as one that came by phone."""

    patient_first_name: str = Field(max_length=100)
    patient_last_name: str = Field(max_length=100)
    patient_dob: str = Field(max_length=20)
    member_id: str = Field(max_length=60)
    payer_name: str = Field(max_length=200)
    hcpcs_codes: list[str] = Field(max_length=20)
    physician_name: str = Field(max_length=200)
    physician_npi: str = Field(default="", max_length=20)
    icd10_codes: list[str] = Field(default_factory=list, max_length=20)
    group_number: str = Field(default="", max_length=60)
    patient_phone: str = Field(default="", max_length=40)
    order_date: str = Field(default="", max_length=20)


@router.post("/cases/typed", **CHANGE_ORDERS)
async def start_intake_typed_case(body: TypedReferralBody, client: Client) -> UploadResponse:
    """Start a case from typed-in fields, with no document. Its source is `typed`: there is
    no fax to look at. It goes through the same patient, doctor, eligibility and order steps
    as a fax."""
    case = await client.desk.start_typed(
        client.tenant_id,
        client.actor,
        TypedReferral(
            patient_first_name=body.patient_first_name,
            patient_last_name=body.patient_last_name,
            patient_dob=body.patient_dob,
            member_id=body.member_id,
            payer_name=body.payer_name,
            hcpcs_codes=body.hcpcs_codes,
            physician_name=body.physician_name,
            physician_npi=body.physician_npi,
            icd10_codes=body.icd10_codes,
            group_number=body.group_number,
            patient_phone=body.patient_phone,
            order_date=body.order_date,
        ),
    )
    return UploadResponse(cases=[CaseCard.of(case)])


@router.get("/needs", **SEE_REVIEW)
async def list_intake_needs(
    client: Viewer,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = NEEDS_PAGE,
    case: Annotated[list[UUID] | None, Query(max_length=200)] = None,
    category: Annotated[list[Category] | None, Query(max_length=len(CATEGORIES))] = None,
) -> NeedsResponse:
    """One page of everything waiting on a person, oldest first, and how many there are.
    `case` narrows it to the items on those orders; `category` (GF14) to those exception
    categories. `by_category` counts every open item."""
    found, total = await client.desk.needs_page(
        client.tenant_id, offset=offset, limit=limit, case_ids=case, categories=category
    )
    counts = await client.desk.open_by_category(client.tenant_id)
    return NeedsResponse(
        items=[ItemModel.of(item, row.number, row) for item, row in found],
        total=total,
        offset=offset,
        limit=limit,
        by_category=[
            CategoryCountModel(category=key, label=CATEGORY_LABEL[key], count=count)
            for key, count in counts.items()
        ],
    )


@router.post("/needs/{item_id}/resolve", **CHANGE_REVIEW)
async def resolve_intake_need(item_id: UUID, body: ResolveBody, client: Client) -> CaseResponse:
    case = await client.desk.resolve(
        client.tenant_id, client.actor, item_id, Resolution(body.action, body.values, body.note)
    )
    return CaseResponse.of(await client.desk.case(client.tenant_id, case.id))


class MatchFieldModel(BaseModel):
    field: str
    label: str
    fax: str
    on_file: str
    result: str
    """`same`, `differs` or `missing`."""


class MatchCandidateModel(BaseModel):
    patient_id: UUID
    name: str
    dob: str
    score: int
    """0 to 100. Date of birth and member ID weigh most."""
    fields: list[MatchFieldModel]
    contact_differs: bool
    """True when the phone or the address on file differs from the fax, so a person may
    copy them over."""


class MatchFaxModel(BaseModel):
    name: str
    dob: str
    phone: str
    address: str
    payer: str
    member_id: str


class MatchResponse(BaseModel):
    """For a "which patient" item: the fax beside each patient on file, best score first.
    It holds patient data."""

    fax: MatchFaxModel
    candidates: list[MatchCandidateModel]
    weights: dict[str, int]


@router.get("/needs/{item_id}/match", **SEE_ORDERS)
async def get_intake_patient_match(item_id: UUID, client: Viewer) -> MatchResponse:
    details, ranked = await client.desk.match(client.tenant_id, item_id)
    candidates: list[MatchCandidateModel] = []
    for match in ranked:
        name = next(line for line in match.fields if line.field == "name")
        dob = next(line for line in match.fields if line.field == "dob")
        candidates.append(
            MatchCandidateModel(
                patient_id=match.patient_id,
                name=name.on_file,
                dob=dob.on_file,
                score=match.score,
                fields=[
                    MatchFieldModel(
                        field=line.field,
                        label=line.label,
                        fax=line.fax,
                        on_file=line.on_file,
                        result=line.result,
                    )
                    for line in match.fields
                ],
                contact_differs=any(match.differs(field) for field in CONTACT_FIELDS),
            )
        )
    address = ", ".join(
        part
        for part in (details.address, details.city, f"{details.state} {details.zip}".strip())
        if part.strip()
    )
    return MatchResponse(
        fax=MatchFaxModel(
            name=" ".join(p for p in (details.first_name, details.last_name) if p),
            dob=details.dob,
            phone=details.phone,
            address=address,
            payer=details.payer_name,
            member_id=details.member_id,
        ),
        candidates=candidates,
        weights={str(field): points for field, points in WEIGHTS.items()},
    )


def _fee_models(lines: list[FeeLine]) -> FeeLinesBody:
    return FeeLinesBody(
        lines=[
            FeeLineModel(
                payer_id=line.payer_id,
                hcpcs=line.hcpcs,
                charge_cents=line.charge_cents,
                authorization_required=line.authorization_required,
                begins=line.begins,
                ends=line.ends,
                max_units=line.max_units,
                price_type=line.price_type,
            )
            for line in lines
        ]
    )


@router.get("/fee-lines", **SEE_SETTINGS)
async def list_intake_fee_lines(client: Viewer) -> FeeLinesBody:
    return _fee_models(await client.desk.fee_lines(client.tenant_id))


@router.put("/fee-lines", **CHANGE_SETTINGS)
async def save_intake_fee_lines(body: FeeLinesBody, client: Client) -> FeeLinesBody:
    saved = await client.desk.save_fee_lines(
        client.tenant_id,
        client.actor,
        [
            FeeLine(
                payer_id=line.payer_id,
                hcpcs=line.hcpcs,
                charge_cents=line.charge_cents,
                authorization_required=line.authorization_required,
                begins=line.begins,
                ends=line.ends,
                max_units=line.max_units,
                price_type=line.price_type,
            )
            for line in body.lines
        ],
    )
    return _fee_models(saved)


# ---- the doctor and facility directories ---------------------------------------------


class IntakeDoctorModel(BaseModel):
    id: UUID
    first_name: str
    last_name: str
    credential: str
    npi: str
    specialty: str
    phone: str
    fax: str
    email: str
    line1: str
    line2: str
    city: str
    state: str
    zip: str
    practice_name: str
    notes: str
    active: bool
    source: str
    """`person`, or `intake` when Intake added the doctor from a fax."""
    label: str
    created_at: datetime
    created_by: UUID | None
    updated_at: datetime
    updated_by: UUID | None

    @classmethod
    def of(cls, doctor: Doctor) -> IntakeDoctorModel:
        values = asdict(doctor)
        values.pop("tenant_id")
        return cls(**values, label=doctor.label)


class IntakeFacilityModel(BaseModel):
    id: UUID
    name: str
    kind: str
    npi: str
    phone: str
    fax: str
    line1: str
    line2: str
    city: str
    state: str
    zip: str
    notes: str
    active: bool
    source: str
    label: str
    created_at: datetime
    created_by: UUID | None
    updated_at: datetime
    updated_by: UUID | None

    @classmethod
    def of(cls, facility: Facility) -> IntakeFacilityModel:
        values = asdict(facility)
        values.pop("tenant_id")
        return cls(**values, label=facility.label)


async def _opportunities(client: ClientIntake) -> OpportunitiesResponse:
    return OpportunitiesResponse(
        rules=[
            OpportunityRuleModel(icd_prefix=rule.icd_prefix, suggestion=rule.suggestion)
            for rule in await client.desk.opportunity_rules(client.tenant_id)
        ],
        found=[
            OpportunityModel(
                id=found.id,
                case_id=found.case_id,
                suggestion=found.suggestion,
                created_at=found.created_at,
            )
            for found in await client.desk.opportunities(client.tenant_id)
        ],
    )


@router.get("/opportunities", **SEE_REPORTS)
async def list_intake_opportunities(client: Viewer) -> OpportunitiesResponse:
    return await _opportunities(client)


@router.put("/opportunities/rules", **CHANGE_SETTINGS)
async def save_intake_opportunity_rules(
    body: OpportunityRulesBody, client: Client
) -> OpportunitiesResponse:
    await client.desk.save_opportunity_rules(
        client.tenant_id,
        client.actor,
        [OpportunityRule(rule.icd_prefix, rule.suggestion) for rule in body.rules],
    )
    return await _opportunities(client)


@router.post("/opportunities/{opportunity_id}/dismiss", **CHANGE_REPORTS)
async def dismiss_intake_opportunity(opportunity_id: UUID, client: Client) -> OpportunitiesResponse:
    await client.desk.dismiss_opportunity(client.tenant_id, opportunity_id)
    return await _opportunities(client)


@router.get("/numbers", **SEE_REPORTS)
async def get_intake_numbers(
    client: Viewer, days: Annotated[int, Query(ge=1, le=365)] = 30
) -> NumbersResponse:
    return NumbersResponse.of(await client.desk.numbers(client.tenant_id, days))


class RecordResponse(BaseModel):
    """The patient and order behind a case, with every field a person can edit."""

    patient: dict[str, Any] | None
    order: dict[str, Any] | None
    bmi: float | None


def _record(patient: PatientRecord | None, order: Order | None) -> RecordResponse:
    details = patient.details if patient else None
    return RecordResponse(
        patient=asdict(details) if details else None,
        order={
            "number": order.number,
            "state": order.state,
            "new_setup": order.new_setup,
            "order_kind": order.kind,
            "physician_name": order.physician_name,
            "physician_npi": order.physician_npi,
            "order_date": order.order_date,
            "signed_date": order.signed_date,
            "payer_id": order.payer_id,
            "items": [asdict(item) for item in order.items],
            # What the hand-over did is not a field a person edits: the case shows it.
            **{k: v for k, v in asdict(order.extras).items() if k != "handover"},
        }
        if order
        else None,
        bmi=bmi(details.weight_lbs, details.height_ft, details.height_in) if details else None,
    )


@router.get("/cases/{case_id}/record", **SEE_ORDERS)
async def get_intake_record(case_id: UUID, client: Viewer) -> RecordResponse:
    _case, patient, order = await client.desk.record(client.tenant_id, case_id)
    return _record(patient, order)


@router.put("/cases/{case_id}/patient", **CHANGE_ORDERS)
async def save_intake_patient(
    case_id: UUID, body: Annotated[dict[str, Any], Body()], client: Client
) -> RecordResponse:
    await client.desk.save_patient(client.tenant_id, client.actor, case_id, body)
    _case, patient, order = await client.desk.record(client.tenant_id, case_id)
    return _record(patient, order)


class MemberBody(BaseModel):
    member_id: str = Field(max_length=45)
    group_number: str = Field(default="", max_length=45)


@router.put("/cases/{case_id}/member", **CHANGE_ORDERS)
async def save_intake_member(case_id: UUID, body: MemberBody, client: Client) -> CaseCard:
    """The member ID and group number from the eligibility panel. They change the same
    fields the Patient tab edits, before eligibility is run again."""
    case = await client.desk.save_member(
        client.tenant_id,
        client.actor,
        case_id,
        member_id=body.member_id,
        group_number=body.group_number,
    )
    return CaseCard.of(case)


@router.put("/cases/{case_id}/order", **CHANGE_ORDERS)
async def save_intake_order(
    case_id: UUID, body: Annotated[dict[str, Any], Body()], client: Client
) -> RecordResponse:
    await client.desk.save_order(client.tenant_id, client.actor, case_id, body)
    _case, patient, order = await client.desk.record(client.tenant_id, case_id)
    return _record(patient, order)


class TriageBody(BaseModel):
    priority: str = Field(default="", max_length=40)
    tag: str = Field(default="", max_length=40)
    comment: str = Field(default="", max_length=500)
    assigned_to: UUID | None = None


class RejectBody(BaseModel):
    reason: str = Field(max_length=40)
    comment: str = Field(default="", max_length=500)


class NoteModel(BaseModel):
    id: UUID
    case_id: UUID
    case_number: str
    kind: str
    reason: str
    severity: str
    text: str
    state: str
    assigned_to: UUID | None
    needed_by: str
    created_by: UUID
    created_at: datetime
    closed_at: datetime | None

    @classmethod
    def of(cls, note: Note, number: str = "") -> NoteModel:
        return cls(
            id=note.id,
            case_id=note.case_id,
            case_number=number,
            kind=note.kind,
            reason=note.reason,
            severity=note.severity,
            text=note.text,
            state=note.state,
            assigned_to=note.assigned_to,
            needed_by=note.needed_by,
            created_by=note.created_by,
            created_at=note.created_at,
            closed_at=note.closed_at,
        )


class MineResponse(BaseModel):
    me: UUID
    faxes: list[FaxModel]
    cases: list[CaseCard]
    """The newest of the open orders assigned to you."""
    items: list[ItemModel]
    """The oldest of the open items assigned to you."""
    notes: list[NoteModel]
    cases_total: int = 0
    """Open orders assigned to you, in all."""
    items_total: int = 0
    """Open items assigned to you, in all."""


@router.put("/faxes/{fax_id}", **CHANGE_ORDERS)
async def triage_intake_fax(fax_id: UUID, body: TriageBody, client: Client) -> FaxModel:
    fax = await client.desk.triage_fax(
        client.tenant_id,
        client.actor,
        fax_id,
        priority=body.priority,
        tag=body.tag,
        comment=body.comment,
        assigned_to=body.assigned_to,
    )
    return FaxModel.of(fax, ())


class IntakeFaxBulkBody(BaseModel):
    fax_ids: list[UUID] = Field(min_length=1, max_length=200)
    priority: str | None = Field(default=None, max_length=40)
    """A code of `fax_priority`; empty clears it; leave out to keep each fax's own."""
    tag: str | None = Field(default=None, max_length=40)
    """A code of `fax_tag`; empty clears it; leave out to keep each fax's own."""
    comment: str | None = Field(default=None, max_length=500)
    assign: bool = False
    """Set `assigned_to` on every fax (null: nobody). Giving faxes to someone else, or
    taking them off someone else, is for administrators."""
    assigned_to: UUID | None = None
    reject_reason: str | None = Field(default=None, max_length=40)
    """A code of `fax_reject_reason`: reject every fax not rejected yet."""
    reject_comment: str = Field(default="", max_length=500)


class IntakeFaxBulkResponse(BaseModel):
    faxes: list[FaxModel]


@router.post("/faxes/bulk", **CHANGE_ORDERS)
async def bulk_change_intake_faxes(
    body: IntakeFaxBulkBody, client: Client
) -> IntakeFaxBulkResponse:
    """Change many faxes from the fax grid at once. Every fax and value is checked before
    any fax is changed."""
    faxes = await client.desk.bulk_faxes(
        client.tenant_id,
        client.actor,
        body.fax_ids,
        FaxBulkChange(
            priority=body.priority,
            tag=body.tag,
            comment=body.comment,
            assign=body.assign,
            assigned_to=body.assigned_to,
            reject_reason=body.reject_reason,
            reject_comment=body.reject_comment,
        ),
    )
    return IntakeFaxBulkResponse(faxes=[FaxModel.of(fax, ()) for fax in faxes])


class IntakeFaxWordsResponse(BaseModel):
    indexed: int


@router.post("/faxes/index-words", **CHANGE_SETTINGS)
async def index_intake_fax_words(client: Client) -> IntakeFaxWordsResponse:
    """Put the words already read on the newest 500 faxes into the documents search index,
    for faxes read before it existed. New faxes are indexed when they are read."""
    return IntakeFaxWordsResponse(indexed=await client.desk.index_fax_words(client.tenant_id))


@router.post("/faxes/{fax_id}/reject", **CHANGE_ORDERS)
async def reject_intake_fax(fax_id: UUID, body: RejectBody, client: Client) -> FaxModel:
    fax = await client.desk.reject_fax(
        client.tenant_id, client.actor, fax_id, reason=body.reason, comment=body.comment
    )
    return FaxModel.of(fax, ())


@router.post("/faxes/{fax_id}/restore", **CHANGE_ORDERS)
async def restore_intake_fax(fax_id: UUID, client: Client) -> UploadResponse:
    cases = await client.desk.restore_fax(client.tenant_id, client.actor, fax_id)
    return UploadResponse(cases=[CaseCard.of(case) for case in cases])


# ---- page tools on a fax ----------------------------------------------------------


class IntakePageImageModel(BaseModel):
    number: int
    image: str
    """The page as a PNG, base64 encoded."""


class IntakePagesResponse(BaseModel):
    fax_id: UUID
    version: int
    pages: list[IntakePageImageModel]


class IntakeFaxVersionModel(BaseModel):
    number: int
    action: str
    label: str
    detail: str
    page_count: int
    made_at: datetime
    made_by: UUID | None
    other_fax_id: UUID | None
    current: bool
    """True for the newest version: the file the fax uses now."""
    restricted: bool = False
    """From before a redaction: its pages need `documents.originals.see`."""

    @classmethod
    def of(cls, version: FaxVersion, current: bool) -> IntakeFaxVersionModel:
        return cls(
            number=version.number,
            action=version.action,
            label=EDIT_LABEL[version.action],
            detail=version.detail,
            page_count=version.page_count,
            made_at=version.made_at,
            made_by=version.made_by,
            other_fax_id=version.other_fax_id,
            current=current,
            restricted=version.restricted and not current,
        )


class IntakeFaxVersionsResponse(BaseModel):
    fax: FaxModel
    versions: list[IntakeFaxVersionModel]
    can_undo: bool
    undo_needs_admin: bool
    """Taking back a redaction shows the words again, so it is for an owner or admin."""
    new_fax: FaxModel | None = None
    """After a split: the new fax with the pages that were moved."""

    @classmethod
    def of(
        cls, fax: Fax, versions: tuple[FaxVersion, ...], new_fax: Fax | None = None
    ) -> IntakeFaxVersionsResponse:
        step = undo_step(versions) if fax.state != "merged" else None
        return cls(
            fax=FaxModel.of(fax, ()),
            versions=[
                IntakeFaxVersionModel.of(version, version.number == versions[-1].number)
                for version in reversed(versions)
            ],
            can_undo=step is not None,
            undo_needs_admin=step is not None and step[0].action == "redact",
            new_fax=FaxModel.of(new_fax, ()) if new_fax else None,
        )


class IntakeRotateBody(BaseModel):
    page: int = Field(ge=1, le=1000)
    degrees: int = Field(description="90 turns right, 270 or -90 turns left, 180 upside down")


class IntakePageBody(BaseModel):
    page: int = Field(ge=1, le=1000)


class IntakeSplitBody(BaseModel):
    pages: list[int] = Field(min_length=1, max_length=1000)
    """The pages that move to the new fax."""


class IntakeMergeBody(BaseModel):
    other_fax_id: UUID


class IntakeBoxModel(BaseModel):
    """An area as fractions of the page's width and height, from the top left."""

    left: float = Field(ge=0, le=1)
    top: float = Field(ge=0, le=1)
    right: float = Field(ge=0, le=1)
    bottom: float = Field(ge=0, le=1)


class IntakeRedactBody(BaseModel):
    page: int = Field(ge=1, le=1000)
    boxes: list[IntakeBoxModel] = Field(min_length=1, max_length=20)


def _png(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


async def _versions(client: ClientIntake, fax_id: UUID) -> IntakeFaxVersionsResponse:
    fax, versions = await client.pages.versions(client.tenant_id, fax_id)
    return IntakeFaxVersionsResponse.of(fax, versions)


@router.get("/faxes/{fax_id}/pages", **SEE_ORDERS)
async def list_intake_fax_pages(
    fax_id: UUID, client: Viewer, width: Annotated[int, Query(ge=32, le=1600)] = 160
) -> IntakePagesResponse:
    """Small pictures of every page of the fax as it is now."""
    fax, _versions_list = await client.pages.versions(client.tenant_id, fax_id)
    pictures = await client.pages.pictures(client.tenant_id, fax_id, width=width)
    return IntakePagesResponse(
        fax_id=fax.id,
        version=fax.version,
        pages=[
            IntakePageImageModel(number=number, image=_png(picture))
            for number, picture in enumerate(pictures, start=1)
        ],
    )


@router.get("/faxes/{fax_id}/pages/{page}", **SEE_ORDERS)
async def get_intake_fax_page(
    fax_id: UUID,
    page: int,
    client: Viewer,
    width: Annotated[int, Query(ge=32, le=1600)] = 1000,
) -> IntakePageImageModel:
    picture = await client.pages.picture(client.tenant_id, fax_id, page, width=width)
    return IntakePageImageModel(number=page, image=_png(picture))


@router.get("/faxes/{fax_id}/versions", **SEE_ORDERS)
async def list_intake_fax_versions(fax_id: UUID, client: Viewer) -> IntakeFaxVersionsResponse:
    return await _versions(client, fax_id)


_FILE_ENDINGS = {
    "application/pdf": "pdf",
    "image/tiff": "tif",
    "image/png": "png",
    "image/jpeg": "jpg",
}


class IntakeFaxFileResponse(BaseModel):
    file_name: str
    """A name made from the fax's short id and its version, such as `1A2B3C4D-v2.pdf`."""
    content_type: str
    version: int
    data: str
    """The file, base64."""


@router.get("/faxes/{fax_id}/file", **SEE_ORDERS)
async def get_intake_fax_file(fax_id: UUID, client: Viewer) -> IntakeFaxFileResponse:
    """The fax's file as it is now (page edits included), to download."""
    fax, data = await client.pages.file(client.tenant_id, fax_id)
    ending = _FILE_ENDINGS.get(fax.content_type, "bin")
    short = fax.id.hex[-8:].upper()  # the tail: a v7 id starts with its timestamp
    return IntakeFaxFileResponse(
        file_name=f"{short}-v{fax.version}.{ending}",
        content_type=fax.content_type,
        version=fax.version,
        data=base64.b64encode(data).decode("ascii"),
    )


@router.get("/faxes/{fax_id}/versions/{number}/pages/{page}", **CHANGE_SETTINGS)
async def get_intake_fax_version_page(
    fax_id: UUID,
    number: int,
    page: int,
    client: Viewer,
    width: Annotated[int, Query(ge=32, le=1600)] = 1000,
) -> IntakePageImageModel:
    """A page of an earlier version, such as the original before a redaction. A version
    from before a redaction also needs `documents.originals.see` (403 `permission_denied`
    without it); each page opened of one is audited."""
    picture = await client.pages.version_picture(
        client.tenant_id, client.actor, fax_id, number, page, width=width
    )
    return IntakePageImageModel(number=page, image=_png(picture))


@router.post("/faxes/{fax_id}/rotate", **CHANGE_ORDERS)
async def rotate_intake_fax_page(
    fax_id: UUID, body: IntakeRotateBody, client: Client
) -> IntakeFaxVersionsResponse:
    await client.pages.rotate(
        client.tenant_id, client.actor, fax_id, page=body.page, degrees=body.degrees
    )
    return await _versions(client, fax_id)


@router.post("/faxes/{fax_id}/delete-page", **CHANGE_ORDERS)
async def delete_intake_fax_page(
    fax_id: UUID, body: IntakePageBody, client: Client
) -> IntakeFaxVersionsResponse:
    await client.pages.delete_page(client.tenant_id, client.actor, fax_id, page=body.page)
    return await _versions(client, fax_id)


@router.post("/faxes/{fax_id}/split", **CHANGE_ORDERS)
async def split_intake_fax(
    fax_id: UUID, body: IntakeSplitBody, client: Client
) -> IntakeFaxVersionsResponse:
    _fax, new = await client.pages.split(client.tenant_id, client.actor, fax_id, pages=body.pages)
    fax, versions = await client.pages.versions(client.tenant_id, fax_id)
    return IntakeFaxVersionsResponse.of(fax, versions, new)


@router.post("/faxes/{fax_id}/merge", **CHANGE_ORDERS)
async def merge_intake_fax(
    fax_id: UUID, body: IntakeMergeBody, client: Client
) -> IntakeFaxVersionsResponse:
    await client.pages.merge(client.tenant_id, client.actor, fax_id, other_id=body.other_fax_id)
    return await _versions(client, fax_id)


@router.post("/faxes/{fax_id}/redact", **CHANGE_ORDERS)
async def redact_intake_fax_page(
    fax_id: UUID, body: IntakeRedactBody, client: Client
) -> IntakeFaxVersionsResponse:
    await client.pages.redact(
        client.tenant_id,
        client.actor,
        fax_id,
        page=body.page,
        boxes=[(box.left, box.top, box.right, box.bottom) for box in body.boxes],
    )
    return await _versions(client, fax_id)


class IntakeCropBody(BaseModel):
    page: int = Field(ge=1, le=1000)
    box: IntakeBoxModel
    """The area to keep, as the page is shown."""


@router.post("/faxes/{fax_id}/crop", **CHANGE_ORDERS)
async def crop_intake_fax_page(
    fax_id: UUID, body: IntakeCropBody, client: Client
) -> IntakeFaxVersionsResponse:
    """Keep only an area of a page. A new version is kept; Undo brings the page back."""
    box = body.box
    await client.pages.crop(
        client.tenant_id,
        client.actor,
        fax_id,
        page=body.page,
        box=(box.left, box.top, box.right, box.bottom),
    )
    return await _versions(client, fax_id)


@router.post("/faxes/{fax_id}/undo", **CHANGE_ORDERS)
async def undo_intake_fax_edit(fax_id: UUID, client: Client) -> IntakeFaxVersionsResponse:
    await client.pages.undo(client.tenant_id, client.actor, fax_id)
    return await _versions(client, fax_id)


@router.post("/cases/{case_id}/assign", **CHANGE_ORDERS)
async def assign_intake_case(case_id: UUID, body: AssignBody, client: Client) -> CaseCard:
    return CaseCard.of(
        await client.desk.assign_case(client.tenant_id, client.actor, case_id, body.user_id)
    )


@router.get("/mine", **SEE_ORDERS)
async def get_my_intake_work(client: Viewer) -> MineResponse:
    work = await client.desk.mine(client.tenant_id, client.actor)
    return MineResponse(
        me=client.actor.user_id,
        faxes=[FaxModel.of(fax, ()) for fax in work.faxes],
        cases=[CaseCard.of(case) for case in work.cases],
        items=[ItemModel.of(item, case.number, case) for item, case in work.items],
        notes=[NoteModel.of(note, case.number) for note, case in work.notes],
        cases_total=work.cases_total,
        items_total=work.items_total,
    )


# ---- message wording, the messages on an order, the order status form ------------------


class IntakeMessageModel(BaseModel):
    id: UUID
    audience: str
    channel: str
    kind: str
    label: str
    status: str
    status_label: str
    created_at: datetime
    send_at: datetime | None
    sent_at: datetime | None
    provider_id: str
    template_version: int
    attempt: int
    final: bool
    by_person: bool
    problem: str
    opened: bool = False
    """The patient opened the link this message carried. The status then says Opened."""

    @classmethod
    def of(cls, message: SentMessage, opened: bool = False) -> IntakeMessageModel:
        seen = opened and message.status in ("queued", "sent", "delivered")
        return cls(
            opened=seen,
            id=message.id,
            audience=message.audience,
            channel=message.channel,
            kind=message.kind,
            label=MESSAGE_LABEL[message.kind],
            status=message.status,
            status_label="Opened" if seen else STATUS_LABEL[message.status],
            created_at=message.created_at,
            send_at=message.send_at,
            sent_at=message.sent_at,
            provider_id=message.provider_id,
            template_version=message.template_version,
            attempt=message.attempt,
            final=message.final,
            by_person=message.scheduled_by is not None,
            problem=message.problem,
        )


class IntakeMessagesResponse(BaseModel):
    messages: list[IntakeMessageModel]
    """Newest first."""
    kinds: dict[str, str]
    """The patient messages a person may send, by kind."""


class IntakeSendBody(BaseModel):
    kind: str = Field(max_length=40)
    channel: str = Field(max_length=10)
    send_at: datetime | None = None
    """Empty sends now (or at the start of the contact hours)."""


def _messages(
    messages: list[SentMessage], opened: frozenset[UUID] = frozenset()
) -> IntakeMessagesResponse:
    return IntakeMessagesResponse(
        messages=[IntakeMessageModel.of(message, message.id in opened) for message in messages],
        kinds={kind: MESSAGE_LABEL[kind] for kind in PATIENT_KINDS},
    )


@router.get("/cases/{case_id}/messages", **SEE_ORDERS)
async def list_intake_messages(case_id: UUID, client: Viewer) -> IntakeMessagesResponse:
    found = await client.messages.timeline(client.tenant_id, case_id)
    opened = await client.ready.opened(client.tenant_id, case_id) if client.ready else frozenset()
    return _messages(found, opened)


@router.post("/cases/{case_id}/messages", **CHANGE_REVIEW)
async def send_intake_message(
    case_id: UUID, body: IntakeSendBody, client: Client
) -> IntakeMessagesResponse:
    """Send a patient message now, or schedule it. Consent and the team member's level are
    checked now and again when it goes."""
    return _messages(
        await client.messages.send(
            client.tenant_id,
            client.actor,
            case_id,
            kind=body.kind,
            channel=body.channel,
            when=body.send_at,
        )
    )


@router.post("/cases/{case_id}/messages/new-link", **CHANGE_REVIEW)
async def send_intake_new_link(case_id: UUID, client: Client) -> IntakeMessagesResponse:
    """Send the patient a new link for the step the order is at, on each channel the patient
    agreed to. Consent, the level and the contact hours apply as for any patient message."""
    return _messages(await client.messages.new_link(client.tenant_id, client.actor, case_id))


@router.post("/cases/{case_id}/messages/{message_id}/cancel", **CHANGE_REVIEW)
async def cancel_intake_message(
    case_id: UUID, message_id: UUID, client: Client
) -> IntakeMessagesResponse:
    return _messages(
        await client.messages.cancel(client.tenant_id, client.actor, case_id, message_id)
    )


class IntakeFormResponse(BaseModel):
    file_name: str
    content_type: str
    data: str
    """The PDF, base64."""


@router.get("/cases/{case_id}/form", **SEE_ORDERS)
async def get_intake_status_form(case_id: UUID, client: Viewer) -> IntakeFormResponse:
    """The order status form as it stands: what the doctor is asked for, with its
    reference and barcode."""
    name, data = await client.messages.form(client.tenant_id, case_id)
    return IntakeFormResponse(
        file_name=name,
        content_type="application/pdf",
        data=base64.b64encode(data).decode("ascii"),
    )


# ---- the request to the doctor, and the outbox ------------------------------------------


class IntakeRequestLineModel(BaseModel):
    key: str
    what: str
    why: str
    """The rule in plain words, written by code; for a line a person added, their reason."""
    satisfies: str
    source: str
    """rule or person."""
    removed: bool
    """A line written by code that a person took off the request."""
    hcpcs: list[str]


class IntakePlannedStepModel(BaseModel):
    """One fax still to go to the doctor, or the day a person is asked."""

    on: date
    kind: str
    """request, reminder, final or escalate."""
    attempt: int
    label: str


class IntakeRequestResponse(BaseModel):
    """The request to the doctor as it would go now, with a picture of every page."""

    lines: list[IntakeRequestLineModel]
    """The lines written by code (removed ones too, marked), then the lines a person added."""
    sending_count: int
    pages: list[str]
    """Each page as a PNG, base64."""
    page_count: int
    reference: str
    fax_number: str
    cover_note: str
    """The person's note for this order, or empty for the template's."""
    default_note: str
    skipped: str
    skipped_at: datetime | None
    problem: str
    already_sent: bool
    next_reminder: datetime | None
    stage: str
    waiting_for_doctor: bool
    kinds: dict[str, str]
    """The kinds of document a person may add, by key."""
    reminders: int = 0
    """Reminders this order gets: the person's for this order, else the setting."""
    reminder_days: int = 0
    own_schedule: bool = False
    """Whether a person set the reminders or the days for this order."""
    text_patient: bool = False
    """Whether the patient is texted that we are waiting on their doctor (with consent)."""
    text_patient_own: bool = False
    """Whether a person set the tick for this order, rather than the setting."""
    upcoming: list[IntakePlannedStepModel] = Field(default_factory=list[IntakePlannedStepModel])
    """The faxes still to go and the day a person is asked."""
    doctor_prefers: str = ""
    """How the directory says the doctor wants documents sent: F fax, E email, B both, or
    empty when it does not say. Intake sends the request by fax."""


def _request(view: RequestView) -> IntakeRequestResponse:
    edits = view.case.doctor_request
    sending = {line.key for line in view.sending}
    lines = [
        IntakeRequestLineModel(
            key=line.key,
            what=line.what,
            why=line.why,
            satisfies=line.satisfies,
            source=line.source,
            removed=line.key not in sending,
            hcpcs=list(line.hcpcs),
        )
        for line in view.written
    ] + [
        IntakeRequestLineModel(
            key=line.key,
            what=line.what,
            why=line.why,
            satisfies=line.satisfies,
            source=line.source,
            removed=False,
            hcpcs=[],
        )
        for line in view.sending
        if line.source == "person"
    ]
    return IntakeRequestResponse(
        lines=lines,
        sending_count=len(view.sending),
        pages=[base64.b64encode(page).decode("ascii") for page in view.pages],
        page_count=view.page_count,
        reference=view.case.form_reference,
        fax_number=view.fax_number,
        cover_note=edits.cover_note,
        default_note=view.default_note,
        skipped=edits.skipped,
        skipped_at=edits.skipped_at,
        problem=view.problem,
        already_sent=view.already_sent,
        next_reminder=view.next_reminder,
        stage=view.case.stage,
        waiting_for_doctor=view.case.waiting_for == "doctor",
        kinds={kind: DOCUMENT_LABEL[kind] for kind in REQUESTABLE},
        reminders=view.plan.reminders if view.plan else 0,
        reminder_days=view.plan.days if view.plan else 0,
        own_schedule=view.plan.own if view.plan else False,
        text_patient=view.plan.text_patient if view.plan else False,
        text_patient_own=edits.text_patient is not None,
        upcoming=[
            IntakePlannedStepModel(on=s.on, kind=s.kind, attempt=s.attempt, label=s.label)
            for s in view.upcoming
        ],
        doctor_prefers=view.doctor_prefers,
    )


def _need_requests(client: ClientIntake) -> RequestDesk:
    if client.requests is None:
        raise ServiceUnavailableError("the request to the doctor is not configured")
    return client.requests


class IntakeRequestAddBody(BaseModel):
    document: str = Field(max_length=40)
    reason: str = Field(max_length=MAX_REASON)


class IntakeRequestLineBody(BaseModel):
    key: str = Field(max_length=300)


class IntakeRequestNoteBody(BaseModel):
    note: str = Field(default="", max_length=MAX_NOTE)
    """Empty goes back to the template's note."""


class IntakeRequestSkipBody(BaseModel):
    reason: str = Field(max_length=MAX_REASON)


class IntakeRequestFollowUpBody(BaseModel):
    reminders: int | None = None
    """Reminders for this order, 0 to 10. None: the client's setting."""
    reminder_days: int | None = None
    """Days between reminders for this order, 1 to 30. None: the client's setting."""
    text_patient: Literal["on", "off", "default", ""] = ""
    """Text the patient that we are waiting on their doctor: on, off, the setting
    (default), or leave as it is (empty)."""


@router.put("/cases/{case_id}/doctor-request/follow-up", **CHANGE_REVIEW)
async def save_intake_request_follow_up(
    case_id: UUID, body: IntakeRequestFollowUpBody, client: Client
) -> IntakeRequestResponse:
    """This order's reminders and days, and the patient text tick. Kept with the request
    edits; a cleared value goes back to the client's setting."""
    return _request(
        await _need_requests(client).follow_up(
            client.tenant_id,
            client.actor,
            case_id,
            reminders=body.reminders,
            reminder_days=body.reminder_days,
            text_patient=body.text_patient,
        )
    )


@router.get("/cases/{case_id}/doctor-request", **SEE_ORDERS)
async def get_intake_doctor_request(case_id: UUID, client: Viewer) -> IntakeRequestResponse:
    """The request to the doctor as it would go now: each document with its reason, the
    cover note, and every page (cover sheet, form, written order, CMN page)."""
    return _request(await _need_requests(client).view(client.tenant_id, case_id))


@router.post("/cases/{case_id}/doctor-request/add", **CHANGE_REVIEW)
async def add_intake_request_line(
    case_id: UUID, body: IntakeRequestAddBody, client: Client
) -> IntakeRequestResponse:
    """Add a document to ask for, with the person's reason in their own words."""
    return _request(
        await _need_requests(client).add(
            client.tenant_id, client.actor, case_id, document=body.document, reason=body.reason
        )
    )


@router.post("/cases/{case_id}/doctor-request/remove", **CHANGE_REVIEW)
async def remove_intake_request_line(
    case_id: UUID, body: IntakeRequestLineBody, client: Client
) -> IntakeRequestResponse:
    return _request(
        await _need_requests(client).remove(client.tenant_id, client.actor, case_id, body.key)
    )


@router.post("/cases/{case_id}/doctor-request/restore", **CHANGE_REVIEW)
async def restore_intake_request_line(
    case_id: UUID, body: IntakeRequestLineBody, client: Client
) -> IntakeRequestResponse:
    return _request(
        await _need_requests(client).restore(client.tenant_id, client.actor, case_id, body.key)
    )


@router.put("/cases/{case_id}/doctor-request/note", **CHANGE_REVIEW)
async def save_intake_request_note(
    case_id: UUID, body: IntakeRequestNoteBody, client: Client
) -> IntakeRequestResponse:
    return _request(
        await _need_requests(client).note(client.tenant_id, client.actor, case_id, body.note)
    )


@router.post("/cases/{case_id}/doctor-request/skip", **CHANGE_REVIEW)
async def skip_intake_doctor_request(
    case_id: UUID, body: IntakeRequestSkipBody, client: Client
) -> IntakeRequestResponse:
    """Do not send the request. The order then asks a person to qualify it by hand."""
    return _request(
        await _need_requests(client).skip(client.tenant_id, client.actor, case_id, body.reason)
    )


@router.post("/cases/{case_id}/doctor-request/send", **CHANGE_REVIEW)
async def send_intake_doctor_request(case_id: UUID, client: Client) -> IntakeRequestResponse:
    """Send the request now, through the same checks as when Intake sends it: the team
    member's level, the doctor's fax number, and never the same request twice."""
    return _request(await _need_requests(client).send(client.tenant_id, client.actor, case_id))


class IntakeOutboxRowModel(BaseModel):
    id: str
    case_id: UUID
    case_number: str
    at: datetime
    to_name: str
    to_number: str
    """A business number (a doctor's office or a payer), shown as the app shows them."""
    audience: str
    channel: str
    kind: str
    kind_label: str
    status: str
    status_label: str
    reference: str
    pages: int
    """0 when not known: a fax sent before pages were kept."""
    next_reminder: datetime | None
    problem: str
    attempt: int
    final: bool


class IntakeOutboxResponse(BaseModel):
    rows: list[IntakeOutboxRowModel]
    """Newest first, at most 500."""
    kinds: dict[str, str]
    statuses: dict[str, str]


@router.get("/outbox", **SEE_ORDERS)
async def get_intake_outbox(
    client: Viewer,
    kind: Annotated[str, Query(max_length=40)] = "",
    status: Annotated[str, Query(max_length=40)] = "",
    audience: Annotated[str, Query(max_length=20)] = "",
    q: Annotated[str, Query(max_length=100)] = "",
) -> IntakeOutboxResponse:
    """Every fax and email to doctors' offices and payers on every order: when, to whom,
    which order, what kind, pages, status, reference and the next reminder."""
    rows = await _need_requests(client).outbox(
        client.tenant_id, OutboxFilter(kind=kind, status=status, audience=audience, search=q)
    )
    return IntakeOutboxResponse(
        rows=[
            IntakeOutboxRowModel(
                id=row.id,
                case_id=row.case_id,
                case_number=row.case_number,
                at=row.at,
                to_name=row.to_name,
                to_number=row.to_number,
                audience=row.audience,
                channel=row.channel,
                kind=row.kind,
                kind_label=OUTBOX_KINDS.get(row.kind, row.kind),
                status=row.status,
                status_label=OUTBOX_STATUS.get(row.status, row.status),
                reference=row.reference,
                pages=row.pages,
                next_reminder=row.next_reminder,
                problem=row.problem,
                attempt=row.attempt,
                final=row.final,
            )
            for row in rows
        ],
        kinds=OUTBOX_KINDS,
        statuses=OUTBOX_STATUS,
    )


class PatientPageResponse(BaseModel):
    """What anyone holding the link sees. Nothing clinical."""

    purpose: str
    practice: str
    open: bool
    phone: str = ""
    progress: str = ""
    """Where the order stands: received, waiting_on_doctor, checking_insurance, ready,
    scheduled."""
    progress_label: str = ""
    steps: list[PatientStepModel] = Field(default_factory=list)
    link_state: str = ""
    """`expired` when the link is past its time, `stopped` when the order is closed or
    cancelled. The page then shows nothing of the order."""


def _page_model(page: PatientPage) -> PatientPageResponse:
    return PatientPageResponse(
        purpose=page.purpose,
        practice=page.practice,
        open=page.open,
        phone=page.phone,
        progress=page.progress,
        progress_label=page.progress_label,
        steps=_steps(page.steps),
        link_state=page.link_state,
    )


class RegisterBody(BaseModel):
    birth_date: str = Field(max_length=40)
    phone: str = Field(default="", max_length=40)
    email: str = Field(default="", max_length=320)
    consent_text: bool = False
    consent_email: bool = False
    name_fix: str = Field(default="", max_length=200)
    """What the patient says their name should be, when it is wrong. Empty: it is right."""
    address_fix: str = Field(default="", max_length=300)
    insurance_fix: str = Field(default="", max_length=300)
    """The patient's own words about their insurance (payer, member ID), when it is wrong.
    A person checks each correction; nothing is changed on the record by itself."""


class ScheduleBody(BaseModel):
    birth_date: str = Field(max_length=40)
    preferred: str = Field(max_length=200)


class FeedbackBody(BaseModel):
    rating: int


class DoneResponse(BaseModel):
    done: bool = True


def _only(purpose: str, wanted: str) -> None:
    """A link signed for one purpose does nothing on another's route."""
    if purpose != wanted:
        raise NotFoundError("this link is not valid")


@public_router.get("/{tenant_id}/{case_id}/{purpose}")
async def get_patient_page(
    tenant_id: UUID, case_id: UUID, purpose: str, patients: Patient
) -> PatientPageResponse:
    return _page_model(await patients.page(tenant_id, case_id, purpose))


@public_router.post("/{tenant_id}/{case_id}/{purpose}/register")
async def register_patient(
    tenant_id: UUID, case_id: UUID, purpose: str, body: RegisterBody, patients: Patient
) -> DoneResponse:
    _only(purpose, "register")
    await patients.register(
        tenant_id,
        case_id,
        birth_date=body.birth_date,
        phone=body.phone,
        email=body.email,
        consent_text=body.consent_text,
        consent_email=body.consent_email,
        corrections={
            "name": body.name_fix,
            "address": body.address_fix,
            "insurance": body.insurance_fix,
        },
    )
    return DoneResponse()


@public_router.post("/{tenant_id}/{case_id}/{purpose}/schedule")
async def schedule_patient(
    tenant_id: UUID, case_id: UUID, purpose: str, body: ScheduleBody, patients: Patient
) -> DoneResponse:
    _only(purpose, "schedule")
    await patients.schedule(
        tenant_id, case_id, birth_date=body.birth_date, preferred=body.preferred
    )
    return DoneResponse()


@public_router.post("/{tenant_id}/{case_id}/{purpose}/feedback")
async def patient_feedback(
    tenant_id: UUID, case_id: UUID, purpose: str, body: FeedbackBody, patients: Patient
) -> DoneResponse:
    _only(purpose, "feedback")
    await patients.feedback(tenant_id, case_id, rating=body.rating)
    return DoneResponse()


# ---- the patient's steps --------------------------------------------------------------


class PatientStepModel(BaseModel):
    key: str
    label: str
    state: str
    """`todo`, `done`, or `info` when there is nothing to do here (pay at the setup)."""
    minutes: int = 0
    """About how long the step takes. 0 when there is nothing to do."""


class PatientPaperModel(BaseModel):
    kind: str
    title: str
    text: str
    version: str
    """The hash of the text. Signing names it."""
    sample: bool
    signed_at: datetime | None


class PatientAppointmentModel(BaseModel):
    kind: str
    kind_label: str
    day: str
    time: str
    starts_at: datetime
    status: str
    """`requested` until a person confirms it, then `confirmed`."""


class PatientSlotModel(BaseModel):
    starts_at: datetime
    ends_at: datetime
    date: str
    """The local date, ISO."""
    day: str
    time: str


class EstimateLineModel(BaseModel):
    label: str
    cents: int
    rental: bool = False
    """A rental: the label says "rental, month 1" and `cents` is the first month."""
    patient_cents: int | None = None
    """For a rental: the patient's share of the first month."""


class EstimateModel(BaseModel):
    lines: list[EstimateLineModel]
    insurance_cents: int
    patient_cents: int
    capped: bool
    basis: str = "billed"
    """`allowed`: worked out from the payer's allowed amount; `billed`: from the billed
    charge, because the allowed amount is not known."""
    basis_label: str = ""
    """What the estimate was based on, in words, to show with it."""


class PatientAgreementModel(BaseModel):
    kind: str
    """`plan`, `after_setup` or `rental`."""
    title: str
    text: str
    version: str
    """The hash of the words. Accepting names it."""


class PatientArrangedChargeModel(BaseModel):
    kind: str
    number: int
    amount_cents: int
    due_on: date | None
    """None: after setup, until the equipment is delivered."""
    status: str


class PatientArrangementModel(BaseModel):
    """What was set up with a saved card. Only the card's brand, last four and expiry."""

    choice: str
    status: str
    keep_card: bool
    url: str
    """The payment provider's page where the card is saved, until it is."""
    charges: list[PatientArrangedChargeModel]
    brand: str
    last4: str
    expiry: str
    rental_month_cents: int
    rental_status: str
    rental_next_on: date | None
    stop_reason: str
    can_stop: bool = False
    """A plan or the monthly rental is active: the patient may stop future charges."""
    stop_text: str = ""
    """What stopping does, shown in the confirmation before the patient stops."""


class PatientPaymentModel(BaseModel):
    available: bool
    status: str
    amount_cents: int | None
    url: str
    choices: list[str] = []
    """`full`, `plan`, `after_setup`: the ways to pay with a saved card. Empty: paying on
    the provider's page, or at setup, as before."""
    plan_cents: list[int] = []
    rental_month_cents: int | None = None
    """The estimated share of a rental month: the card may be kept on file for it."""
    agreements: list[PatientAgreementModel] = []
    arranged: PatientArrangementModel | None = None


class PatientDetailResponse(BaseModel):
    """What the patient sees once the date of birth matched. It holds patient data."""

    page: PatientPageResponse
    first_name: str
    codes: list[str]
    doctor: str
    insurance: str
    papers: list[PatientPaperModel]
    card: list[str]
    appointment: PatientAppointmentModel | None
    slots: list[PatientSlotModel]
    clinic_address: str
    home_address: str
    estimate: EstimateModel | None
    payment: PatientPaymentModel
    full_name: str = ""
    """For "Confirm your info": the name on the order."""
    member_id: str = ""
    """The member ID masked: "ending in 1234"."""
    reply_by_text: bool = False
    """True when the patient may answer our text (texting set up, consent on file)."""


def _steps(steps: tuple[StepView, ...]) -> list[PatientStepModel]:
    return [
        PatientStepModel(key=s.key, label=s.label, state=s.state, minutes=s.minutes) for s in steps
    ]


def _appointment_model(journey: Journey) -> PatientAppointmentModel | None:
    booked = journey.appointment
    if booked is None:
        return None
    return PatientAppointmentModel(
        kind=booked.kind,
        kind_label=booked.kind_label,
        day=booked.day,
        time=booked.time,
        starts_at=booked.starts_at,
        status=booked.status,
    )


def _payment_model(journey: Journey) -> PatientPaymentModel:
    payment = journey.payment
    arranged = payment.arranged
    return PatientPaymentModel(
        available=payment.available,
        status=payment.status,
        amount_cents=payment.amount_cents,
        url=payment.url,
        choices=list(payment.choices),
        plan_cents=list(payment.plan_cents),
        rental_month_cents=payment.rental_month_cents,
        agreements=[
            PatientAgreementModel(kind=a.kind, title=a.title, text=a.text, version=a.version)
            for a in payment.agreements
        ],
        arranged=PatientArrangementModel(
            choice=arranged.choice,
            status=arranged.status,
            keep_card=arranged.keep_card,
            url=arranged.url if arranged.status == "waiting_card" else "",
            charges=[
                PatientArrangedChargeModel(
                    kind=c.kind,
                    number=c.number,
                    amount_cents=c.amount_cents,
                    due_on=c.due_on,
                    status=c.status,
                )
                for c in arranged.charges
            ],
            brand=arranged.brand,
            last4=arranged.last4,
            expiry=arranged.expiry,
            rental_month_cents=arranged.rental_month_cents,
            rental_status=arranged.rental_status,
            rental_next_on=arranged.rental_next_on,
            stop_reason=arranged.stop_reason,
            can_stop=may_stop(arranged),
            stop_text=stop_text(arranged) if may_stop(arranged) else "",
        )
        if arranged is not None
        else None,
    )


def _detail(page: PatientPage, journey: Journey) -> PatientDetailResponse:
    estimate = journey.estimate
    return PatientDetailResponse(
        page=_page_model(page),
        first_name=journey.first_name,
        codes=list(journey.codes),
        doctor=journey.doctor,
        insurance=journey.insurance,
        papers=[
            PatientPaperModel(
                kind=p.kind,
                title=p.title,
                text=p.text,
                version=p.version,
                sample=p.sample,
                signed_at=p.signed_at,
            )
            for p in journey.papers
        ],
        card=list(journey.card),
        appointment=_appointment_model(journey),
        slots=[
            PatientSlotModel(
                starts_at=slot.starts_at,
                ends_at=slot.ends_at,
                date=local_day(slot.starts_at, journey.time_zone).isoformat(),
                day=day_words(slot.starts_at, journey.time_zone),
                time=time_words(slot.starts_at, slot.ends_at, journey.time_zone),
            )
            for slot in journey.slots
        ],
        clinic_address=journey.clinic_address,
        home_address=journey.home_address,
        estimate=EstimateModel(
            lines=[
                EstimateLineModel(
                    label=line.label,
                    cents=line.cents,
                    rental=line.rental,
                    patient_cents=line.patient_cents,
                )
                for line in estimate.lines
            ],
            insurance_cents=estimate.insurance_cents,
            patient_cents=estimate.patient_cents,
            capped=estimate.capped,
            basis=estimate.basis,
            basis_label=estimate.basis_label,
        )
        if estimate
        else None,
        payment=_payment_model(journey),
        full_name=journey.full_name,
        member_id=journey.member_id,
        reply_by_text=journey.reply_by_text,
    )


class BirthDateBody(BaseModel):
    birth_date: str = Field(max_length=40)


class SignBody(BaseModel):
    birth_date: str = Field(max_length=40)
    document: str = Field(max_length=40)
    name: str = Field(max_length=200)
    """The full name the patient typed."""
    drawing: str = Field(default="", max_length=420_000)
    """The drawn signature, a PNG, base64. Optional."""
    version: str = Field(max_length=64)
    """The version of the text the page showed."""


class CardBody(BaseModel):
    birth_date: str = Field(max_length=40)
    side: str = Field(max_length=10)
    data: str = Field(max_length=14_000_000)
    """The photo, base64. Its type is read from its bytes, not its name."""


class SetupBody(BaseModel):
    birth_date: str = Field(max_length=40)
    kind: str = Field(max_length=10)
    """`home` or `clinic`."""
    starts_at: datetime
    address: str = Field(default="", max_length=300)
    reminder: bool = False


def _decoded(data: str, what: str) -> bytes:
    if not data:
        return b""
    try:
        return base64.b64decode(data, validate=True)
    except binascii.Error, ValueError:
        raise ValidationError(f"the {what} could not be read") from None


def _client_of(request: Request) -> tuple[str, str]:
    """The patient's IP address and browser, kept with a signature. The address is the
    patient's when a trusted proxy passed it on (`HttpGuard`). Otherwise it is only the
    address that connected, which may be a proxy's, and it is kept labelled so."""
    host = request.client.host if request.client else ""
    if host and not request.scope.get(CLIENT_FORWARDED, False):
        host = f"{host} (connecting address)"
    return host, request.headers.get("user-agent", "")


@public_router.post("/{tenant_id}/{case_id}/{purpose}/verify")
async def verify_patient(
    tenant_id: UUID, case_id: UUID, purpose: str, body: BirthDateBody, patients: Patient
) -> PatientDetailResponse:
    """The date of birth opens the order's details. A wrong one counts toward the lock."""
    page, journey = await patients.verify(tenant_id, case_id, purpose, birth_date=body.birth_date)
    return _detail(page, journey)


@public_router.post("/{tenant_id}/{case_id}/{purpose}/sign")
async def sign_patient_document(
    tenant_id: UUID,
    case_id: UUID,
    purpose: str,
    body: SignBody,
    request: Request,
    patients: Patient,
) -> PatientDetailResponse:
    ip, agent = _client_of(request)
    page, journey = await patients.sign(
        tenant_id,
        case_id,
        purpose,
        birth_date=body.birth_date,
        document=body.document,
        name=body.name,
        drawing=_decoded(body.drawing, "drawn signature"),
        version=body.version,
        ip=ip,
        user_agent=agent,
    )
    return _detail(page, journey)


@public_router.post("/{tenant_id}/{case_id}/{purpose}/card")
async def send_insurance_card(
    tenant_id: UUID, case_id: UUID, purpose: str, body: CardBody, patients: Patient
) -> PatientDetailResponse:
    page, journey = await patients.card(
        tenant_id,
        case_id,
        purpose,
        birth_date=body.birth_date,
        side=body.side,
        data=_decoded(body.data, "photo"),
    )
    return _detail(page, journey)


@public_router.post("/{tenant_id}/{case_id}/{purpose}/setup")
async def request_setup_time(
    tenant_id: UUID, case_id: UUID, purpose: str, body: SetupBody, patients: Patient
) -> PatientDetailResponse:
    """The patient asks for a setup time. A person confirms it."""
    if body.starts_at.tzinfo is None:
        raise ValidationError("give the time with its time zone")
    page, journey = await patients.setup(
        tenant_id,
        case_id,
        purpose,
        birth_date=body.birth_date,
        kind=body.kind,
        starts_at=body.starts_at,
        address=body.address,
        reminder=body.reminder,
    )
    return _detail(page, journey)


class AcceptedAgreementBody(BaseModel):
    kind: str = Field(max_length=20)
    version: str = Field(max_length=64)
    """The version of the words the page showed."""


class PayBody(BaseModel):
    birth_date: str = Field(max_length=40)
    choice: str = Field(default="full", max_length=20)
    """`full`, `plan` or `after_setup`."""
    keep_card: bool = False
    """Keep the card on file for the monthly rental."""
    agreements: list[AcceptedAgreementBody] = Field(default=[], max_length=3)
    name: str = Field(default="", max_length=200)
    """The full name the patient typed to accept the agreements."""


@public_router.post("/{tenant_id}/{case_id}/{purpose}/pay")
async def start_patient_payment(
    tenant_id: UUID,
    case_id: UUID,
    purpose: str,
    body: PayBody,
    request: Request,
    patients: Patient,
) -> PatientDetailResponse:
    """Make the payment link at the provider. The patient pays on the provider's page. A
    plan, a charge after setup or a card kept for the rental saves the card on the
    provider's page instead, once the patient accepted the agreement (its words, version,
    the name typed, the time, the address and the browser are kept)."""
    ip, agent = _client_of(request)
    page, journey = await patients.pay(
        tenant_id,
        case_id,
        purpose,
        birth_date=body.birth_date,
        choice=body.choice,
        keep_card=body.keep_card,
        accepted=[
            Accepted(
                kind=_agreement_kind(a.kind),
                text="",
                version=a.version,
                name=body.name,
                ip=ip,
                user_agent=agent,
            )
            for a in body.agreements
        ],
    )
    return _detail(page, journey)


@public_router.post("/{tenant_id}/{case_id}/{purpose}/stop-charges")
async def stop_patient_card_charges(
    tenant_id: UUID, case_id: UUID, purpose: str, body: BirthDateBody, patients: Patient
) -> PatientDetailResponse:
    """The patient stops future charges of a payment plan or the monthly rental on the
    saved card (decision P31), after the date of birth matched. The agreement is marked
    revoked, a person is asked to follow up, and the patient gets a confirmation."""
    page, journey = await patients.stop_charges(
        tenant_id, case_id, purpose, birth_date=body.birth_date
    )
    return _detail(page, journey)


def _agreement_kind(value: str) -> AgreementKind:
    for kind in AGREEMENT_KINDS:
        if kind == value:
            return kind
    raise ValidationError("unknown agreement")


# ---- the patient's steps, as staff see them -------------------------------------------


class SignedPaperModel(BaseModel):
    kind: str
    title: str
    signed_at: datetime | None
    version: str
    sample: bool


class CaseStepsResponse(BaseModel):
    """The patient's progress through the steps on the secure link. No values."""

    progress: str
    progress_label: str
    steps: list[PatientStepModel]
    papers: list[SignedPaperModel]
    card: list[str]
    appointment: PatientAppointmentModel | None
    payment: PatientPaymentModel
    contact_id: UUID | None = None
    """The patient, for the card on file in billing."""


def _need_steps(client: ClientIntake) -> PatientSteps:
    if client.steps is None:
        raise ServiceUnavailableError("the patient steps are not configured")
    return client.steps


@router.get("/cases/{case_id}/patient-steps", **SEE_ORDERS)
async def get_intake_patient_steps(case_id: UUID, client: Viewer) -> CaseStepsResponse:
    journey = await _need_steps(client).for_staff(client.tenant_id, case_id)
    return CaseStepsResponse(
        progress=journey.progress,
        progress_label=journey.progress_label,
        steps=_steps(journey.steps),
        papers=[
            SignedPaperModel(
                kind=p.kind,
                title=p.title,
                signed_at=p.signed_at,
                version=p.version,
                sample=p.sample,
            )
            for p in journey.papers
        ],
        card=list(journey.card),
        appointment=_appointment_model(journey),
        payment=_payment_model(journey),
        contact_id=journey.patient_id,
    )


@router.get("/cases/{case_id}/signatures/{document}", **SEE_ORDERS)
async def get_intake_signed_record(
    case_id: UUID, document: str, client: Viewer
) -> IntakeFormResponse:
    """The record of a signed document as a PDF: the words, the typed name, the drawing,
    when, the version, the IP address and the browser."""
    name, data = await _need_steps(client).signed_record(client.tenant_id, case_id, document)
    return IntakeFormResponse(
        file_name=name,
        content_type="application/pdf",
        data=base64.b64encode(data).decode("ascii"),
    )


class CardPhotoResponse(BaseModel):
    content_type: str
    data: str
    """The photo, base64."""


@router.get("/cases/{case_id}/card/{side}", **SEE_ORDERS)
async def get_intake_card_photo(case_id: UUID, side: str, client: Viewer) -> CardPhotoResponse:
    kind, data = await _need_steps(client).card_for(client.tenant_id, case_id, side)
    return CardPhotoResponse(content_type=kind, data=base64.b64encode(data).decode("ascii"))


# ---- the compliance monitor ----------------------------------------------------------


class ComplianceRowModel(BaseModel):
    key: str
    kind: str
    case_id: UUID
    order_number: str
    patient: str
    """Initials only."""
    codes: list[str]
    what: str
    reference: str
    due: str
    """ISO date."""
    days_left: int
    left_words: str
    last_sent: datetime | None
    status: str = "upcoming"
    """overdue, renewal_due, expiring, upcoming or scheduled."""
    status_label: str = ""
    action: str = "view"
    """The row's own action: renew (start a renewal of the authorization), request_rx (ask
    the doctor for a new prescription), fax_request (ask for clinical notes) or view."""
    action_label: str = ""
    queued: bool = False
    """The request for this row is in the queue, to send later with others."""


class ComplianceListModel(BaseModel):
    key: str
    label: str
    count: int
    soon_days: int
    connected: bool
    """False for usage: no device data source is connected."""
    rows: list[ComplianceRowModel]


class ComplianceResponse(BaseModel):
    lists: list[ComplianceListModel]
    auto: bool
    """Requests go on the background pass without a person."""
    shadow: bool
    """Document Chaser is at Shadow: requests are held, not sent."""
    interval_days: int
    """A row is asked at most once in this many days."""
    queued: int = 0
    """Rows in the queue."""
    due_days: int = 14
    """Days before the end at which a row becomes Renewal due or Expiring."""


class ComplianceAskBody(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=200)


class ComplianceQueueBody(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=200)
    queued: bool = True
    """True puts the rows in the queue; false takes them out."""


class ComplianceAskResponse(BaseModel):
    sent: int
    held: int
    skipped: list[str]
    problems: list[str]
    monitor: ComplianceResponse


def _need_compliance(client: ClientIntake) -> ComplianceDesk:
    if client.compliance is None:
        raise ServiceUnavailableError("the compliance monitor is not configured")
    return client.compliance


def _monitor(monitor: Monitor) -> ComplianceResponse:
    return ComplianceResponse(
        lists=[
            ComplianceListModel(
                key=name,
                label=LIST_LABEL[name],
                count=len(monitor.lists[name]),
                soon_days=monitor.soon_days.get(name, 30),
                connected=name != "usage" or monitor.usage_connected,
                rows=[
                    ComplianceRowModel(
                        key=row.key,
                        kind=row.kind,
                        case_id=row.case_id,
                        order_number=row.order_number,
                        patient=row.patient,
                        codes=list(row.codes),
                        what=row.what,
                        reference=row.reference,
                        due=row.due.isoformat(),
                        days_left=row.days_left,
                        left_words=left_words(row.days_left),
                        last_sent=row.last_sent,
                        status=row.status,
                        status_label=COMPLIANCE_STATUS_LABEL[row.status],
                        action=COMPLIANCE_ACTION[row.kind],
                        action_label=COMPLIANCE_ACTION_LABEL[COMPLIANCE_ACTION[row.kind]],
                        queued=row.queued,
                    )
                    for row in monitor.lists[name]
                ],
            )
            for name in COMPLIANCE_LISTS
        ],
        auto=monitor.auto,
        shadow=monitor.shadow,
        interval_days=monitor.interval_days,
        queued=sum(1 for rows in monitor.lists.values() for row in rows if row.queued),
        due_days=monitor.due_days,
    )


@router.get("/compliance", **SEE_ORDERS)
async def get_intake_compliance(client: Viewer) -> ComplianceResponse:
    """The four lists with their counts, in one call."""
    return _monitor(await _need_compliance(client).monitor(client.tenant_id))


@router.post("/compliance/ask", **CHANGE_ORDERS)
async def ask_intake_compliance(body: ComplianceAskBody, client: Client) -> ComplianceAskResponse:
    """Ask the doctor for one row or many. One request per order. A row asked within the
    reminder interval is skipped."""
    desk = _need_compliance(client)
    result = await desk.ask(client.tenant_id, client.actor, body.keys)
    return ComplianceAskResponse(
        sent=result.sent,
        held=result.held,
        skipped=list(result.skipped),
        problems=list(result.problems),
        monitor=_monitor(await desk.monitor(client.tenant_id)),
    )


@router.post("/compliance/queue", **CHANGE_ORDERS)
async def queue_intake_compliance(body: ComplianceQueueBody, client: Client) -> ComplianceResponse:
    """Put rows in the queue to send later in one go, or take them out. Nothing is sent."""
    desk = _need_compliance(client)
    await desk.queue(client.tenant_id, body.keys, queued=body.queued)
    return _monitor(await desk.monitor(client.tenant_id))


@router.post("/compliance/queue/send", **CHANGE_ORDERS)
async def send_intake_compliance_queue(client: Client) -> ComplianceAskResponse:
    """Send every request in the queue: one request per order, as "Send selected"."""
    desk = _need_compliance(client)
    keys = await desk.queued_keys(client.tenant_id)
    if not keys:
        raise ValidationError("The queue is empty.")
    result = await desk.ask(client.tenant_id, client.actor, keys)
    return ComplianceAskResponse(
        sent=result.sent,
        held=result.held,
        skipped=list(result.skipped),
        problems=list(result.problems),
        monitor=_monitor(await desk.monitor(client.tenant_id)),
    )


# ---- prior authorizations ------------------------------------------------------------


class IntakeAuthorizationModel(BaseModel):
    id: UUID
    kind: str
    kind_label: str
    linked_to: UUID | None
    payer_id: str
    payer_name: str
    channel: str
    channel_label: str
    status: str
    status_label: str
    reference: str
    number: str
    submitted_at: datetime | None
    decided_on: str
    starts: str
    ends: str
    units: int | None
    appeal_by: str
    """ISO date: the last day an appeal is accepted. Empty unless denied."""
    appeal_days_left: int | None
    appeal_words: str
    checks: int
    next_check: datetime | None
    asked_doctor_at: datetime | None
    reply_filed: bool
    denial_reason: str
    """The payer's words. Sealed in the database."""
    asked_for: str
    """What the payer asked for, in its words. Sealed in the database."""


class IntakeAuthLogModel(BaseModel):
    id: UUID
    authorization_id: UUID
    at: datetime
    channel: str
    channel_label: str
    action: str
    action_label: str
    result: str
    status: str
    status_label: str
    reference: str
    contact: str
    """For a call: who at the payer was spoken to."""
    by_person: bool
    by_you: bool
    note: str
    by_name: str = ""
    """The person who logged the line, when the host knows their name."""
    portal: str = ""
    """For a submission on a portal: the portal's name."""
    units_requested: str = ""
    """For a submission: the units or duration asked for."""
    documents: list[str] = Field(default_factory=list[str])
    """For a submission: the kinds of the documents that went."""
    document_labels: list[str] = Field(default_factory=list[str])
    document_pages: list[int] = Field(default_factory=list[int])
    """For a submission Intake sent itself: the pages of each document, in the order of
    `documents`. Empty when not known."""
    callback_on: str = ""
    """For a call: the day the payer asked to be called back."""


class IntakeAuthDocumentModel(BaseModel):
    """One document the request needs, and whether it is on the order."""

    kind: str
    label: str
    on_order: bool
    pages: int
    dated: str
    """ISO date written on the document, when known: the prescription's signed date."""
    received_at: datetime | None
    """When the first fax with it arrived."""


class IntakeAuthChecklistModel(BaseModel):
    documents: list[IntakeAuthDocumentModel]
    have: int
    need: int
    words: str
    """Like "4 of 5 on the order"."""
    from_rules: bool
    """False when no rule names the documents: the packet's usual ones are listed."""


class IntakeAuthStepModel(BaseModel):
    key: str
    """documents, submitted, review or decision."""
    label: str
    state: str
    """done, current or to_come."""
    at: datetime | None
    """When it happened, from the authorization or its log. Null when not recorded."""
    on: str
    """ISO date when only the day is known."""
    detail: str


class IntakeAuthTimelineModel(BaseModel):
    authorization_id: UUID
    kind_label: str
    current: bool
    result: str
    """approved, denied, more_info, review (an answer to read), cancelled, or empty."""
    result_words: str
    steps: list[IntakeAuthStepModel]


class IntakeAuthItemModel(BaseModel):
    hcpcs: str
    units: int
    diagnoses: list[str]
    authorization_required: bool | None = None
    """What the fee schedule says. None: the code is not in the fee schedule."""
    fee_schedule: str = ""
    """The fee schedule the line comes from, with the day it began. Empty: not in it."""


class IntakeAuthSummaryModel(BaseModel):
    """The coverage and the equipment the request is for."""

    payer_name: str
    plan_name: str
    member_id: str
    """Masked: like "ending in 1234"."""
    items: list[IntakeAuthItemModel]
    diagnoses: list[str]
    physician_name: str
    physician_npi: str


class IntakeAuthorizationsResponse(BaseModel):
    authorizations: list[IntakeAuthorizationModel]
    """Newest first."""
    log: list[IntakeAuthLogModel]
    """Newest first."""
    current_id: UUID | None
    method: str
    """How the payer takes authorizations: portal, fax or phone. Empty when not set."""
    method_label: str
    payer_name: str
    payer_fax: str
    appeal_days: int
    check_hours: int
    check_limit: int
    checks_left: int | None
    next_check: datetime | None
    can_check: bool
    can_renew: bool = False
    """The order has an approved authorization and no request open: a renewal can start."""
    self_pay_allowed: bool
    item: ItemModel | None
    """The open "Needs you" item of the authorization stage, with its answers."""
    payer_phone: str = ""
    """The payer's phone, from the payer list."""
    summary: IntakeAuthSummaryModel | None = None
    checklist: IntakeAuthChecklistModel | None = None
    """The documents the current request needs, as the packet finds them on the order."""
    timelines: list[IntakeAuthTimelineModel] = Field(default_factory=list[IntakeAuthTimelineModel])
    """Each authorization's steps, the current one first."""


class IntakeAuthCallBody(BaseModel):
    called_at: datetime
    contact: str = Field(max_length=120)
    """Who at the payer you spoke to."""
    reference: str = Field(default="", max_length=80)
    outcome: str = Field(max_length=20)
    """submitted, pending, approved, denied or more_info."""
    note: str = Field(default="", max_length=2000)
    number: str = Field(default="", max_length=80)
    starts: str = Field(default="", max_length=20)
    ends: str = Field(default="", max_length=20)
    units: int | None = None
    reason: str = Field(default="", max_length=2000)
    """For a denial: the payer's reason."""
    asked_for: str = Field(default="", max_length=2000)
    """For more information needed: what the payer asked for."""
    callback_on: str = Field(default="", max_length=20)
    """The day the payer asked to be called back, for a request it still has. The order
    waits until then and a person is reminded."""


class IntakeAuthSubmissionBody(BaseModel):
    channel: str = Field(max_length=10)
    """portal, fax or phone."""
    submitted_at: datetime
    reference: str = Field(default="", max_length=80)
    note: str = Field(default="", max_length=2000)
    portal: str = Field(default="", max_length=80)
    """For a portal submission: the portal's name, such as Availity."""
    units_requested: str = Field(default="", max_length=120)
    """The units or duration asked for, such as "1 unit, 13 months"."""
    documents: list[str] = Field(default_factory=list[str], max_length=20)
    """The kinds of the order's documents that went, such as "prescription"."""


async def _auth_names(client: ClientIntake) -> dict[UUID, str]:
    """The names of the people who may work orders, to say who logged each line."""
    if client.board is None:
        return {}
    return {
        w.user_id: w.name
        for w in await client.board.workers(client.tenant_id, client.actor.user_id)
    }


def _need_auths(client: ClientIntake) -> AuthorizationDesk:
    if client.auths is None:
        raise ServiceUnavailableError("prior authorizations are not configured")
    return client.auths


def _day(text: str) -> str:
    if not text.strip():
        return ""
    day = normalise("date", text)
    if not day:
        raise ValidationError(f"'{text}' is not a date")
    return day


def _auths(
    view: AuthorizationView, me: UUID, names: dict[UUID, str] | None = None
) -> IntakeAuthorizationsResponse:
    payer = view.payer
    doc_labels = {str(kind): label for kind, label in DOCUMENT_LABEL.items()}
    now_current = view.current
    waiting = now_current is not None and now_current.status in WAITING

    def model(auth: Authorization) -> IntakeAuthorizationModel:
        left: int | None = None
        words = ""
        if auth.appeal_by and auth.status == "denied":
            left = appeal_days_left(view.today, date.fromisoformat(auth.appeal_by))
            words = appeal_words(left)
        return IntakeAuthorizationModel(
            id=auth.id,
            kind=auth.kind,
            kind_label=AUTH_KIND_LABEL[auth.kind],
            linked_to=auth.linked_to,
            payer_id=auth.payer_id,
            payer_name=auth.payer_name,
            channel=auth.channel,
            channel_label=CHANNEL_LABEL[auth.channel],
            status=auth.status,
            status_label=AUTH_STATUS_LABEL[auth.status],
            reference=auth.reference,
            number=auth.number,
            submitted_at=auth.submitted_at,
            decided_on=auth.decided_on,
            starts=auth.starts,
            ends=auth.ends,
            units=auth.units,
            appeal_by=auth.appeal_by,
            appeal_days_left=left,
            appeal_words=words,
            checks=auth.checks,
            next_check=auth.next_check,
            asked_doctor_at=auth.asked_doctor_at,
            reply_filed=auth.reply_filed,
            denial_reason=auth.denial_reason,
            asked_for=auth.asked_for,
        )

    return IntakeAuthorizationsResponse(
        authorizations=[model(auth) for auth in view.authorizations],
        log=[
            IntakeAuthLogModel(
                id=line.id,
                authorization_id=line.authorization_id,
                at=line.at,
                channel=line.channel,
                channel_label=CHANNEL_LABEL[line.channel],
                action=line.action,
                action_label=AUTH_ACTION_LABEL[line.action],
                result=line.result,
                status=line.status or "",
                status_label=AUTH_STATUS_LABEL[line.status] if line.status else "",
                reference=line.reference,
                contact=line.contact,
                by_person=line.by is not None,
                by_you=line.by == me,
                note=line.note,
                by_name=(names or {}).get(line.by, "") if line.by is not None else "",
                portal=line.portal,
                units_requested=line.units_requested,
                documents=list(line.documents),
                document_labels=[doc_labels.get(d, d) for d in line.documents],
                document_pages=list(line.document_pages),
                callback_on=line.callback_on,
            )
            for line in view.log
        ],
        current_id=now_current.id if now_current else None,
        method=view.method or "",
        method_label=CHANNEL_LABEL[view.method] if view.method else "",
        payer_name=payer.name if payer else "",
        payer_fax=(payer.auth_fax or payer.fax) if payer else "",
        appeal_days=payer.appeal_days if payer else 60,
        check_hours=view.check_hours,
        check_limit=view.check_limit,
        checks_left=max(view.check_limit - now_current.checks, 0)
        if waiting and now_current is not None
        else None,
        next_check=now_current.next_check if waiting and now_current is not None else None,
        can_check=view.can_check,
        can_renew=view.can_renew,
        self_pay_allowed=view.self_pay_allowed,
        item=ItemModel.of(view.item, view.case.number, view.case) if view.item else None,
        payer_phone=payer.phone if payer else "",
        summary=_auth_summary(view),
        checklist=IntakeAuthChecklistModel(
            documents=[
                IntakeAuthDocumentModel(
                    kind=d.kind,
                    label=d.label,
                    on_order=d.on_order,
                    pages=d.pages,
                    dated=d.dated,
                    received_at=d.received_at,
                )
                for d in view.checklist.documents
            ],
            have=view.checklist.have,
            need=view.checklist.need,
            words=view.checklist.words,
            from_rules=view.checklist.from_rules,
        )
        if view.checklist
        else None,
        timelines=[
            IntakeAuthTimelineModel(
                authorization_id=t.authorization.id,
                kind_label=AUTH_KIND_LABEL[t.authorization.kind],
                current=t.current,
                result=t.result,
                result_words=t.result_words,
                steps=[
                    IntakeAuthStepModel(
                        key=s.key, label=s.label, state=s.state, at=s.at, on=s.on, detail=s.detail
                    )
                    for s in t.steps
                ],
            )
            for t in view.timelines
        ],
    )


def _auth_summary(view: AuthorizationView) -> IntakeAuthSummaryModel:
    """The coverage and equipment lines at the top of the panel: the order's when it has
    one, else what was read from the fax. The member ID is masked."""
    case, order = view.case, view.order
    if order is not None and order.items:
        items = [
            IntakeAuthItemModel(hcpcs=i.hcpcs, units=i.units, diagnoses=list(i.diagnoses))
            for i in order.items
        ]
    else:
        items = [
            IntakeAuthItemModel(hcpcs=code, units=1, diagnoses=[])
            for code in case.all("hcpcs_codes")
        ]
    payer_id = (order.payer_id if order else "") or case.payer_id
    payer_name = view.payer.name if view.payer else ""
    for item in items:
        line = fee_line(item.hcpcs, payer_id, view.today.isoformat(), view.fee_lines)
        if line is not None:
            item.authorization_required = line.authorization_required
            item.fee_schedule = fee_schedule_name(line.payer_id, payer_name, line.begins)
    diagnoses = list(dict.fromkeys(code for item in items for code in item.diagnoses))
    return IntakeAuthSummaryModel(
        payer_name=(view.payer.name if view.payer else "") or case.value("payer_name"),
        plan_name=case.coverage.plan_name if case.coverage else "",
        member_id=masked_member_id(case.value("member_id")),
        items=items,
        diagnoses=diagnoses or list(case.all("icd10_codes")),
        physician_name=(order.physician_name if order else "") or case.value("physician_name"),
        physician_npi=(order.physician_npi if order else "") or case.value("physician_npi"),
    )


@router.get("/cases/{case_id}/authorizations", **SEE_ORDERS)
async def list_intake_authorizations(case_id: UUID, client: Viewer) -> IntakeAuthorizationsResponse:
    """Every authorization of the order, newest first, with the log of every submission,
    status check and call."""
    view = await _need_auths(client).view(client.tenant_id, case_id)
    return _auths(view, client.actor.user_id, await _auth_names(client))


@router.post("/cases/{case_id}/authorizations/calls", **CHANGE_REVIEW)
async def record_intake_authorization_call(
    case_id: UUID, body: IntakeAuthCallBody, client: Client
) -> IntakeAuthorizationsResponse:
    """A person called the payer. The outcome updates the authorization like any answer."""
    record = CallRecord(
        called_at=body.called_at,
        contact=body.contact,
        reference=body.reference,
        outcome=auth_status(body.outcome.strip()),
        note=body.note,
        number=body.number,
        starts=_day(body.starts),
        ends=_day(body.ends),
        units=body.units,
        reason=body.reason,
        asked_for=body.asked_for,
        callback_on=_day(body.callback_on),
    )
    view = await _need_auths(client).record_call(client.tenant_id, client.actor, case_id, record)
    return _auths(view, client.actor.user_id, await _auth_names(client))


@router.post("/cases/{case_id}/authorizations/submissions", **CHANGE_REVIEW)
async def record_intake_authorization_submission(
    case_id: UUID, body: IntakeAuthSubmissionBody, client: Client
) -> IntakeAuthorizationsResponse:
    """A person submitted the authorization by hand. Intake checks on it from now on."""
    view = await _need_auths(client).record_submission(
        client.tenant_id,
        client.actor,
        case_id,
        channel=body.channel.strip(),
        submitted_at=body.submitted_at,
        reference=body.reference,
        note=body.note,
        details=SubmissionDetails(
            portal=body.portal,
            units_requested=body.units_requested,
            documents=tuple(body.documents),
        ),
    )
    return _auths(view, client.actor.user_id, await _auth_names(client))


@router.post("/cases/{case_id}/authorizations/renewals", **CHANGE_REVIEW)
async def start_intake_authorization_renewal(
    case_id: UUID, client: Client
) -> IntakeAuthorizationsResponse:
    """Start renewing the order's approved authorization: a renewal is drafted after it.
    Then log its submission or a call with the payer."""
    view = await _need_auths(client).start_renewal(client.tenant_id, client.actor, case_id)
    return _auths(view, client.actor.user_id, await _auth_names(client))


@router.post("/cases/{case_id}/authorizations/check", **CHANGE_ORDERS)
async def check_intake_authorization(case_id: UUID, client: Client) -> IntakeAuthorizationsResponse:
    """Check the status of a submitted authorization now."""
    view = await _need_auths(client).check_now(client.tenant_id, case_id)
    return _auths(view, client.actor.user_id, await _auth_names(client))


@router.get("/cases/{case_id}/authorizations/packet", **SEE_ORDERS)
async def get_intake_authorization_packet(case_id: UUID, client: Viewer) -> IntakeFormResponse:
    """The packet for the payer as it stands: the cover sheet, the appeal letter for an
    appeal, and the documents the rules ask for. For a person to send by hand."""
    name, data = await _need_auths(client).packet(client.tenant_id, case_id)
    return IntakeFormResponse(
        file_name=name,
        content_type="application/pdf",
        data=base64.b64encode(data).decode("ascii"),
    )
