"""The intake workflow: its stages, who does each one, and what a client can set."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, get_args

from connect.modules.intake.domain.authorization import check_settings
from connect.modules.intake.domain.compliance import (
    COMPLIANCE_LISTS,
    DUE_DAYS,
    ComplianceRules,
    check_rules,
)
from connect.modules.intake.domain.confidence import Confidence, sure_enough
from connect.modules.intake.domain.contact_hours import DEFAULT_TIME_ZONE, check_hours
from connect.modules.intake.domain.inbox import (
    COPY_DAYS,
    DEFAULT_QUEUES,
    InboxQueue,
    clean_copy_days,
    clean_queues,
)
from connect.modules.intake.domain.setup import SKIPPABLE, SlotRules, check_slot_rules
from connect.modules.intake.domain.work_queues import (
    DEFAULT_WORK_QUEUES,
    OVERLAP_DAYS,
    StaffQueue,
    clean_overlap_days,
    clean_work_queues,
)
from connect.platform.common.errors import ValidationError

Stage = Literal[
    "sort",
    "read",
    "patient",
    "order",
    "qualify",
    "documents",
    "eligibility",
    "same_similar",
    "authorization",
    "registration",
    "checks",
    "review",
    "schedule",
    "handover",
    "done",
]
STAGES: tuple[Stage, ...] = get_args(Stage)
CHECKS_STAGE: Stage = "checks"
"""GF11: the Configured checks stage, just before Review. It runs only for an organization
that switched it on (`Settings.configured_checks`); for every other one it is skipped and
not shown, so its orders move exactly as before."""

SubEmployee = Literal[
    "intake",
    "document_sorter",
    "order_processor",
    "patient_matcher",
    "qualification_checker",
    "document_chaser",
    "eligibility_checker",
    "prior_auth_assistant",
    "scheduling_assistant",
    "opportunity_finder",
]


@dataclass(frozen=True, slots=True)
class TeamMember:
    key: SubEmployee
    name: str
    does: str
    duties: tuple[str, ...] = ()
    """What it does, one line each, as shown to the client."""


# The order is the order the work passes through them. The main employee comes first.
# `duties` is what each one does, in the words a client reads on its card.
TEAM: tuple[TeamMember, ...] = (
    TeamMember(
        "intake",
        "Intake",
        "Owns every order, reviews it and hands it over.",
        (
            "Owns each order from the fax to the handover.",
            "Passes the order from one team member to the next.",
            "Reviews the finished order and works out how sure it is.",
            "Stops any order that is not at High confidence for a person.",
            "Enters the finished order in your system and reads it back to check it.",
            "Warns you when an authorization is about to run out.",
        ),
    ),
    TeamMember(
        "document_sorter",
        "Document Sorter",
        "Receives each fax and sorts its pages.",
        (
            "Receives each fax, from an upload or from your fax mailbox.",
            "Reads the words on every page.",
            "Names each page: prescription, sleep study, chart notes and so on.",
            "Groups the pages into documents.",
            "Opens one order for each patient on the fax.",
            "Marks a fax it cannot read as an exception.",
        ),
    ),
    TeamMember(
        "order_processor",
        "Order Processor",
        "Reads the fields and finds the order.",
        (
            "Reads the patient, doctor, insurance and product fields from the documents.",
            "Reads every fax twice and compares the two readings.",
            "Checks each value against the words on the page.",
            "Asks a person about any value that differs or is unclear.",
            "Looks the doctor and the facility up in your directories and fills in "
            "a missing phone or fax.",
            "Adds a new doctor to the directory when the NPI is valid.",
            "Finds the open order for this patient, or creates a new one.",
            "Decides whether a new order is a new setup or a resupply, and says why.",
        ),
    ),
    TeamMember(
        "patient_matcher",
        "Patient Matcher",
        "Finds the patient on file or creates a new one.",
        (
            "Looks for the patient on file by name, date of birth and other details.",
            "Links the order when exactly one patient matches.",
            "Creates a new patient when there is none.",
            "Asks a person when several patients could match, or only the name and "
            "date of birth do.",
        ),
    ),
    TeamMember(
        "qualification_checker",
        "Qualification Checker",
        "Checks documents, rules and Rx.",
        (
            "Checks that every document the product needs is there.",
            "Applies your qualification rules to the order.",
            "Checks the prescription: signed, dated and complete.",
            "Lists what is missing and why the order cannot go on yet.",
        ),
    ),
    TeamMember(
        "document_chaser",
        "Document Chaser",
        "Asks the doctor for what is missing.",
        (
            "Writes one request to the doctor's office for everything that is missing.",
            "Sends it to the doctor's fax, from the order or from your directory.",
            "Reminds the office as many times as you have set.",
            "Asks a person when the office still has not answered.",
            "Picks the order up again when the documents arrive.",
        ),
    ),
    TeamMember(
        "eligibility_checker",
        "Eligibility Checker",
        "Verifies coverage and benefits.",
        (
            "Matches the insurance on the fax to your insurance providers.",
            "Checks with the payer that the coverage is active, trying the closest payers in turn.",
            "Checks ahead while the order waits for the doctor's documents.",
            "Records the deductible left and the coinsurance.",
            "Works out what the patient will owe from your fee schedule.",
            "Asks a person when the coverage is not active or cannot be checked.",
        ),
    ),
    TeamMember(
        "prior_auth_assistant",
        "Prior Auth Assistant",
        "Same or Similar and authorization.",
        (
            "Checks whether the patient already has the same or a similar product.",
            "Works out from your fee schedule whether authorization is needed.",
            "Sends the authorization request to the payer.",
            "Follows the request until the payer decides.",
            "Records the decision and its dates on the order.",
        ),
    ),
    TeamMember(
        "scheduling_assistant",
        "Scheduling Assistant",
        "Registration, confirmation and setup.",
        (
            "Sends the patient a link to register, by text or email, only with consent.",
            "Tells the patient what they will owe.",
            "Lets the patient pick a setup time.",
            "Follows up after the setup.",
        ),
    ),
    TeamMember(
        "opportunity_finder",
        "Opportunity Finder",
        "Spots other products to offer.",
        (
            "Compares the diagnoses on the order with your opportunity rules.",
            "Suggests other products the patient may qualify for.",
            "Never adds a product to an order by itself.",
        ),
    ),
)

OWNER: dict[Stage, SubEmployee] = {
    "sort": "document_sorter",
    "read": "order_processor",
    "patient": "patient_matcher",
    "order": "order_processor",
    "qualify": "qualification_checker",
    "documents": "document_chaser",
    "eligibility": "eligibility_checker",
    "same_similar": "prior_auth_assistant",
    "authorization": "prior_auth_assistant",
    "registration": "scheduling_assistant",
    "checks": "qualification_checker",
    "review": "intake",
    "schedule": "scheduling_assistant",
    "handover": "intake",
    "done": "intake",
}

STAGE_LABEL: dict[Stage, str] = {
    "sort": "Sort the pages",
    "read": "Read the fields",
    "patient": "Find the patient",
    "order": "Find or create the order",
    "qualify": "Qualification",
    "documents": "Missing documents",
    "eligibility": "Eligibility",
    "same_similar": "Same or Similar",
    "authorization": "Prior authorization",
    "registration": "Patient registration",
    "checks": "Configured checks",
    "review": "Review",
    "schedule": "Schedule the setup",
    "handover": "Hand over",
    "done": "Done",
}

# Stages a client may switch off. The others are fixed by the work itself: an order cannot
# be qualified before it is read, or handed over before it is checked.
OPTIONAL_STAGES: frozenset[Stage] = frozenset(
    {"same_similar", "authorization", "registration", "schedule", "handover"}
)

HandoverScope = Literal["order", "patient", "patient_and_documents"]
HANDOVER_SCOPES: tuple[HandoverScope, ...] = get_args(HandoverScope)
SCOPE_LABEL: dict[HandoverScope, str] = {
    "order": "The whole order",
    "patient": "The patient only",
    "patient_and_documents": "The patient and the documents",
}
ENDPOINT_STAGES: tuple[Stage, ...] = (
    "order",
    "documents",
    "eligibility",
    "same_similar",
    "authorization",
    "registration",
    "review",
    "schedule",
    "handover",
)
"""GF15: the steps the AI's part may stop after. Not Sort, Read or Patient (an order is not
made yet), not Qualification alone (Missing documents goes with it), not Configured checks
(Review follows it)."""


@dataclass(frozen=True, slots=True)
class EndpointTask:
    """GF15: the person's task once the AI stops, such as "Create the sales order"."""

    label: str
    role: str = ""
    """The role that owns it: owner, admin, member or one of the organization's own roles.
    Empty: anyone who works Intake's items."""
    instructions: str = ""
    due_hours: int | None = None
    """How long the person has, in hours. None: no due time."""


@dataclass(frozen=True, slots=True)
class Endpoint:
    """GF15: where the AI's part of an order stops, what the hand-over gives the client's
    order system, and the person's task after it."""

    stop_after: Stage = "handover"
    scope: HandoverScope = "order"
    """At Hand over: the whole order (as before), the patient only, or the patient and the
    order's documents (GF16's operations). Other steps hand nothing over."""
    task: EndpointTask | None = None


Autonomy = Literal["shadow", "suggest", "automatic"]
AUTONOMY_LEVELS: tuple[Autonomy, ...] = get_args(Autonomy)

# What a step does to the world outside. `none` reads and decides only. `voice_call`: a
# Voice AI call to a patient or a payer (`domain/calls.py`); it acts only at Automatic.
# `browser_agent`: a process block that runs a browser agent (a "robot" on a portal), even
# one that only reads: Shadow never runs it, Suggest waits for a person to press Run, and
# Automatic runs it (owner decision, 1 Dec 2026; the approved-version check is the block's).
Effect = Literal[
    "none",
    "lookup",
    "doctor_request",
    "patient_message",
    "submission",
    "handover",
    "voice_call",
    "browser_agent",
]

Permission_ = Literal["act", "ask", "stop"]


def may(level: Autonomy, effect: Effect) -> Permission_:
    """What a sub-employee at this level does with a step that has this effect.

    Shadow never writes outside. Suggest asks a person first, except for the request to the
    doctor and messages to the patient, which the AI sends itself once the client is live.
    """
    if effect in ("none", "lookup"):
        return "act"
    if level == "shadow":
        return "stop"
    if level == "automatic" or effect in ("doctor_request", "patient_message"):
        return "act"
    return "ask"


def stops_at_review(level: Autonomy, *, gaps: bool, by_hand: bool, confidence: Confidence) -> bool:
    """Whether a finished order waits for a person at review.

    A gap a claim would need, a step a person did by hand, or an order below high
    confidence always stops, even when the Intake employee is set to Automatic.
    """
    return gaps or by_hand or not sure_enough(confidence) or level != "automatic"


NeedsReason = Literal[
    "confirm_field",
    "which_patient",
    "which_order",
    "doctor_differs",
    "qualify_by_hand",
    "doctor_not_responding",
    "insurance_problem",
    "same_similar",
    "confirm_no_authorization",
    "authorization_not_submitted",
    "denial",
    "authorization_reply",
    "patient_not_responding",
    "approve_step",
    "ready_for_review",
    "not_connected",
    "system_problem",
    "confirm_setup_time",
    "authorization_more_info",
    "authorization_no_answer",
    "authorization_call",
    "authorization_review",
    "custom_step",
    "process_stop",
    "order_on_hold",
    "process_task",
    "step_over_time",
    "unknown_fax",
    "check_sorting",
    "finding_needs_review",
    "confirm_fax_number",
    "delivery_unknown",
    "step_keeps_failing",
    "inbox_document",
    "audit_check",
    "stock_short",
    "docs_filed",
    "wrong_patient",
    "send_check",
    "delivery_failed",
    "unreadable_fax",
    "configured_check",
    "configured_warning",
    "order_system_match",
    "order_system_off",
    "order_system_failed",
    "endpoint_task",
]

REASON_LABEL: dict[NeedsReason, str] = {
    "confirm_field": "Field to confirm",
    "which_patient": "Which patient",
    "which_order": "Which order",
    "doctor_differs": "Doctor's numbers differ from the directory",
    "qualify_by_hand": "Qualify by hand",
    "doctor_not_responding": "Doctor not responding",
    "insurance_problem": "Insurance problem",
    "same_similar": "Same or Similar",
    "confirm_no_authorization": "Confirm no authorization is needed",
    "authorization_not_submitted": "Authorization not submitted",
    "denial": "Denial",
    "authorization_reply": "Authorization reply to record",
    "patient_not_responding": "Patient not responding",
    "approve_step": "Step to approve",
    "ready_for_review": "Ready for review",
    "not_connected": "System not connected",
    "system_problem": "System problem",
    "confirm_setup_time": "Confirm the setup time",
    "authorization_more_info": "Payer needs more information",
    "authorization_no_answer": "No decision from the payer: call",
    "authorization_call": "Call the payer for authorization",
    "authorization_review": "Payer's answer to read",
    "custom_step": "Your process: a step for a person",
    "process_stop": "Your process: stopped for a person",
    "order_on_hold": "Your process: order on hold",
    "process_task": "Your process: a task",
    "step_over_time": "Step over its time limit",
    "unknown_fax": "What is this fax?",
    "check_sorting": "Check how the pages were sorted",
    "finding_needs_review": "Needs review: a finding to judge",
    "confirm_fax_number": "Confirm the fax number",
    "delivery_unknown": "Delivery unknown",
    "step_keeps_failing": "A step keeps failing",
    "inbox_document": "Document to handle",
    "audit_check": "Audit: check an order done at Automatic",
    "stock_short": "Not enough stock",
    "docs_filed": "Docs filed on an existing order",
    "wrong_patient": "Wrong patient: the documents do not match (escalated)",
    "send_check": "Check the request before it is faxed",
    "delivery_failed": "Delivery failed: check before trying again",
    "unreadable_fax": "A fax could not be read",
    "configured_check": "Your checks: a mandatory check stops the order",
    "configured_warning": "Your checks: an advisory check warns",
    "order_system_match": "Your order system: which patient there",
    "order_system_off": "Your order system: a step is off or not offered",
    "order_system_failed": "Your order system: a step did not go through",
    "endpoint_task": "Your process: the person's task after the AI stops",
}

BLOCKING_NOT: frozenset[NeedsReason] = frozenset(
    {
        "process_task",
        "step_over_time",
        "audit_check",
        "docs_filed",
        "configured_warning",
        "endpoint_task",
    }
)
"""Items raised for a person to see while the order goes on: settling one does not move
the order. An audit is of a finished order: its result is recorded on the Quality tab.
GF15: the person's task after the endpoint is on an order whose AI part is finished."""

AFTER_THE_FACT: frozenset[NeedsReason] = frozenset({"audit_check", "endpoint_task"})
"""Items about an order already finished without a person (an audit sample), or planned
work after the AI's part (GF15: the person's task after the endpoint). They are not
exceptions the order ran into: counts of orders that needed a person leave them out."""

CaseState = Literal["running", "needs_person", "waiting", "done", "closed"]


@dataclass(frozen=True, slots=True)
class Status:
    key: str
    label: str


DEFAULT_STATUSES: tuple[Status, ...] = (
    Status("incoming", "Incoming"),
    Status("needs_you", "Needs you"),
    Status("ready_for_review", "Ready for review"),
    Status("ready_to_schedule", "Ready to schedule"),
    Status("done", "Done"),
)

Channel = Literal["text", "email", "both"]
FaxSource = Literal["connected", "app"]
FAX_SOURCES: tuple[FaxSource, ...] = get_args(FaxSource)


NEW_CLIENT_LEVEL: Autonomy = "shadow"
"""Where every team member starts for a client with no saved Intake settings: it reads and
decides, but sends nothing outside and changes no record outside the order. A person at the
client turns sending on, step by step, on the settings screen."""
SAVED_BEFORE_LEVEL: Autonomy = "suggest"
"""The level a client's saved settings meant for a team member they have no level for:
the starting level before new clients started in Shadow. Saved settings keep it."""


def _default_autonomy() -> dict[SubEmployee, Autonomy]:
    return {member.key: NEW_CLIENT_LEVEL for member in TEAM}


@dataclass(frozen=True, slots=True)
class Settings:
    """One client's workflow. A custom process is settings, never custom code."""

    autonomy: Mapping[SubEmployee, Autonomy] = field(default_factory=_default_autonomy)
    off: frozenset[Stage] = frozenset()
    """Optional stages this client does not use."""
    statuses: tuple[Status, ...] = DEFAULT_STATUSES
    doctor_reminders: int = 2
    doctor_reminder_days: int = 3
    patient_reminders: int = 2
    patient_reminder_days: int = 2
    status_check_hours: int = 24
    confirm_charge_over: int = 500
    """An item charged above this with no authorization flag is shown to a person."""
    follow_up_days: int = 2
    practice_name: str = ""
    callback_phone: str = ""
    fax_mailbox: str = ""
    """The mailbox faxes arrive in. Empty means faxes are not collected: the connected
    mailbox's own inbox is never read by default."""
    fax_folder: str = ""
    """A mail folder inside the fax mailbox. When set, only that folder is read."""
    fax_source: FaxSource = "connected"
    """How the fax mailbox is read: `connected`, with the mailbox connected on the Email
    page; `app`, with Connect Answer's own Microsoft 365 app, which our staff must allow
    for this organization and mailbox (no secret is kept with the organization)."""
    fax_start_at: datetime | None = None
    """When the fax mailbox was set. Only mail received after it is collected."""
    fax_senders: tuple[str, ...] = ()
    """Addresses or @domains faxes may come from. Empty accepts every sender."""
    fax_gateway: str = ""
    """The ending that turns a fax number into an email address at the client's fax
    service, such as `@fax.example`. Empty when requests are not sent that way."""
    order_history_years: int = 5
    """How far back an earlier order counts when deciding new setup or resupply."""
    eligibility_attempts: int = 3
    """How many payers are tried for a patient's coverage, best match first."""
    sla_hours: int = 48
    """How long an open order may take from the fax arriving before it is over the time
    limit on the work list."""
    return_fax: str = ""
    """The client's fax number for replies, printed on the order status form."""
    text_order_received: bool = True
    """Tell the patient "we received your order" once, when the order is made."""
    text_waiting_on_doctor: bool = True
    """Tell the patient "we are waiting on your doctor" once, when the doctor is asked."""
    contact_start: str = "08:00"
    contact_end: str = "20:00"
    """Patients are messaged only between these times. A message due outside them waits
    for the next start."""
    time_zone: str = DEFAULT_TIME_ZONE
    """The client's time zone, for the contact hours."""
    patient_steps_off: frozenset[str] = frozenset()
    """Steps on the patient's secure link this client skips: `paperwork`, `card`, `setup`,
    `payment`."""
    setup_days: tuple[int, ...] = (0, 1, 2, 3, 4)
    """Weekdays setups are offered, Monday 0 to Sunday 6."""
    setup_open: str = "08:00"
    setup_close: str = "17:00"
    slot_minutes: int = 120
    slots_per_time: int = 1
    """How many setups can start at the same time."""
    lead_days: int = 1
    """The first setup slot offered is this many days after today."""
    clinic_address: str = ""
    """Where a patient picks up at the clinic. Shown on the setup step."""
    compliance_soon_days: tuple[int, int, int, int] = (30, 30, 30, 30)
    """Days ahead that count as soon: authorizations, prescriptions, clinical notes, usage."""
    compliance_due_days: int = DUE_DAYS
    """Days before the end at which a compliance row becomes Renewal due (authorizations)
    or Expiring (prescriptions, notes), 1 to 120, never more than those lists' days ahead.
    Before that it is Upcoming; after the end, Overdue (decision P31)."""
    notes_every_months: int = 0
    """Clinical notes are needed every this many months for `notes_hcpcs`. 0 is off."""
    notes_hcpcs: tuple[str, ...] = ()
    compliance_auto: bool = False
    """Send compliance requests to doctors on the background pass, without a person."""
    auth_check_hours: int = 24
    """Hours between status checks of a pending authorization, 4 to 168."""
    auth_check_limit: int = 10
    """Status checks of a pending authorization before a person is asked to call."""
    self_pay_allowed: bool = False
    """Whether "the patient pays" is offered when an authorization is denied."""
    patient_link_days: int = 30
    """Days a link sent to a patient works, 1 to 90."""
    reminder_gap_hours: int = 24
    """After a reminder to the patient, "Send reminder now" waits this many hours, 1 to
    168, so the patient is never reminded twice in a short time."""
    review_url: str = ""
    """The client's public review page (Google or other). When set, the follow-up after
    the setup asks the patient for a review there. Empty: the follow-up does not."""
    process_ceiling: Autonomy = "suggest"
    """The highest level a client's own process may set for a step. Only an owner or an
    administrator raises it. A process may always make a step stricter."""
    inbox_queues: tuple[InboxQueue, ...] = DEFAULT_QUEUES
    """Where each kind of non-order document goes, by the client's name, and its owner."""
    copy_days: int = COPY_DAYS
    """A fax from the same sender, with the same pages and words as one received within
    this many days, is set aside as a copy until a person says it is not one."""
    filing: tuple[tuple[str, str], ...] = ()
    work_queues: tuple[StaffQueue, ...] = DEFAULT_WORK_QUEUES
    """The people's queues (Intake, Order owner, ...), with the client's names and who
    works each one (`domain/work_queues.py`)."""
    status_queues: tuple[tuple[str, str], ...] = ()
    """The client's changes to which queue each work status goes to, as pairs of a status
    key and a queue key ("" for none). Statuses not named keep the built-in queue."""
    overlap_days: int = OVERLAP_DAYS
    """An open order made within this many days of a fax, for the same products, is shown
    as close in time when a person decides whether to file the fax on it."""
    """The client's folder or label for each kind of document in its own system, as pairs
    of a document kind and a name (`domain/catalogue.clean_filing`). A kind not named is
    filed under its own type name."""
    order: tuple[Stage, ...] = STAGES
    """The order the stages run in for one case. Never saved: the built-in order unless an
    approved process gives another (see `domain/process.py`)."""
    configured_checks: bool = False
    """GF11: the Configured checks stage (`CHECKS_STAGE`) runs the organization's order
    checks, payer checks and approved custom checks before Review. Off for every
    organization until an owner or administrator switches it on after its preview
    (`application/configured_checks.py`); the general settings save never changes it."""
    endpoint_on: bool = False
    """GF15: whether orders stop where `endpoint` (or the case's process) says. Off for
    every organization until an owner or administrator switches it on after its preview
    (`application/endpoint.py`); the general settings save never changes it."""
    endpoint: Endpoint | None = None
    """GF15: the organization's endpoint. An approved process may name its own, used for
    the orders that follow it while `endpoint_on` is true."""

    def level(self, sub: SubEmployee) -> Autonomy:
        return self.autonomy.get(sub, NEW_CLIENT_LEVEL)

    def stop(self) -> Endpoint | None:
        """GF15: the endpoint in force, None when the organization has not switched it on:
        then every order runs to Done as before."""
        return self.endpoint if self.endpoint_on else None

    def switched_on(self, stage: Stage) -> bool:
        """Whether the stage is on in the settings (or the case's process), the endpoint
        aside."""
        if stage == CHECKS_STAGE and not self.configured_checks:
            return False
        return stage not in self.off

    def after_endpoint(self, stage: Stage) -> bool:
        """GF15: the stage comes after the step the AI stops after, so it never runs."""
        stop = self.stop()
        if stop is None or stage == "done":
            return False
        order = self.order if stage in self.order and stop.stop_after in self.order else STAGES
        return order.index(stage) > order.index(stop.stop_after)

    def runs(self, stage: Stage) -> bool:
        return self.switched_on(stage) and not self.after_endpoint(stage)


def clean_settings(settings: Settings) -> Settings:
    """Refuse a workflow that could not run safely."""
    bad = settings.off - OPTIONAL_STAGES
    if bad:
        raise ValidationError(f"{STAGE_LABEL[sorted(bad)[0]]} cannot be switched off")
    for sub, level in settings.autonomy.items():
        if level not in AUTONOMY_LEVELS:
            raise ValidationError(f"unknown autonomy level for {sub}")
    keys = [status.key for status in settings.statuses]
    if len(keys) != len(set(keys)) or any(not key.strip() for key in keys):
        raise ValidationError("each status needs its own key")
    if any(not status.label.strip() for status in settings.statuses):
        raise ValidationError("each status needs a name")
    for required in DEFAULT_STATUSES:
        if required.key not in keys:
            raise ValidationError(f"the status '{required.label}' cannot be removed")
    for value, name in (
        (settings.doctor_reminders, "doctor reminders"),
        (settings.patient_reminders, "patient reminders"),
    ):
        if not 0 <= value <= 10:
            raise ValidationError(f"{name} must be between 0 and 10")
    for value, name in (
        (settings.doctor_reminder_days, "days between doctor reminders"),
        (settings.patient_reminder_days, "days between patient reminders"),
        (settings.follow_up_days, "days before the follow-up"),
    ):
        if not 1 <= value <= 30:
            raise ValidationError(f"{name} must be between 1 and 30")
    if not 1 <= settings.order_history_years <= 10:
        raise ValidationError("years of order history must be between 1 and 10")
    if not 1 <= settings.eligibility_attempts <= 5:
        raise ValidationError("payers to try for eligibility must be between 1 and 5")
    if not 1 <= settings.sla_hours <= 240:
        raise ValidationError("the time limit for an order must be between 1 and 240 hours")
    if not 1 <= settings.status_check_hours <= 168:
        raise ValidationError("hours between status checks must be between 1 and 168")
    if settings.fax_mailbox and "@" not in settings.fax_mailbox:
        raise ValidationError("the fax mailbox must be an email address")
    if settings.fax_source not in FAX_SOURCES:
        raise ValidationError("the fax mailbox is read through the connected mailbox or our app")
    if len(settings.fax_folder) > 200 or "/" in settings.fax_folder:
        raise ValidationError("the fax folder is one folder name, up to 200 characters")
    for sender in settings.fax_senders:
        if "@" not in sender:
            raise ValidationError("each allowed sender is an email address or an @domain")
    if settings.fax_gateway and not re.fullmatch(
        r"@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", settings.fax_gateway
    ):
        raise ValidationError("the fax service ending looks like @fax.example")
    if settings.confirm_charge_over < 0:
        raise ValidationError("the charge to confirm cannot be negative")
    if settings.return_fax and len(re.sub(r"\D", "", settings.return_fax)) != 10:
        raise ValidationError("the fax number for replies needs 10 digits")
    check_hours(settings.contact_start, settings.contact_end, settings.time_zone)
    unknown = settings.patient_steps_off - SKIPPABLE
    if unknown:
        raise ValidationError(f"the patient step '{sorted(unknown)[0]}' cannot be skipped")
    check_slot_rules(slot_rules(settings))
    if len(settings.clinic_address) > 300:
        raise ValidationError("keep the clinic address under 300 characters")
    check_rules(compliance_rules(settings))
    check_settings(settings.auth_check_hours, settings.auth_check_limit)
    if not 1 <= settings.patient_link_days <= 90:
        raise ValidationError("days a patient link works must be between 1 and 90")
    if settings.process_ceiling not in AUTONOMY_LEVELS:
        raise ValidationError("the highest level a process may set is shadow, suggest or automatic")
    clean_queues(settings.inbox_queues)
    clean_copy_days(settings.copy_days)
    clean_work_queues(settings.work_queues)
    clean_overlap_days(settings.overlap_days)
    if not 1 <= settings.reminder_gap_hours <= 168:
        raise ValidationError("hours between patient reminders must be between 1 and 168")
    clean_review_url(settings.review_url)
    return settings


def clean_review_url(url: str) -> str:
    """A review page is a plain https address, without spaces, under 300 characters."""
    if url and (not url.startswith("https://") or len(url) > 300 or any(c.isspace() for c in url)):
        raise ValidationError("the review link starts with https:// and has no spaces")
    return url


def slot_rules(settings: Settings) -> SlotRules:
    return SlotRules(
        days=settings.setup_days,
        opens=settings.setup_open,
        closes=settings.setup_close,
        minutes=settings.slot_minutes,
        per_time=settings.slots_per_time,
        lead_days=settings.lead_days,
        time_zone=settings.time_zone,
    )


def compliance_rules(settings: Settings) -> ComplianceRules:
    return ComplianceRules(
        soon_days=dict(zip(COMPLIANCE_LISTS, settings.compliance_soon_days, strict=True)),
        notes_every_months=settings.notes_every_months,
        notes_hcpcs=settings.notes_hcpcs,
        due_days=settings.compliance_due_days,
    )


def next_stage(after: Stage, settings: Settings) -> Stage:
    """The stage that follows `after` for this client, skipping the ones it switched off. The
    order is the built-in one unless the case follows a process with another."""
    order = settings.order if after in settings.order else STAGES
    at = order.index(after)
    for stage in order[at + 1 :]:
        if settings.runs(stage):
            return stage
    return "done"


def position(stage: Stage, settings: Settings) -> int:
    """Where a stage comes in the order this case runs in."""
    order = settings.order if stage in settings.order else STAGES
    return order.index(stage)


def board_status(
    state: CaseState, stage: Stage, reason: NeedsReason | None, chosen: str = ""
) -> str:
    """The board column for a case. `chosen` is a status a client's process moved it to."""
    if state in ("done", "closed"):
        return "done"
    if chosen:
        return chosen
    if state == "needs_person":
        return "ready_for_review" if reason == "ready_for_review" else "needs_you"
    if stage in ("schedule", "handover"):
        return "ready_to_schedule"
    return "incoming"
