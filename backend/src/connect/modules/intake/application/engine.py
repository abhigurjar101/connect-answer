"""The engine that takes an order from fax to hand-over.

A case runs stage by stage until it needs a person or has to wait for the outside world.
Every outside write has a key that makes a repeat harmless. A system that is not connected,
or that fails, turns into a "Needs you" item; it never loses the order.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from dataclasses import field as dataclass_field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal, cast
from uuid import UUID, uuid5

import structlog

from connect.integrations.ports import (
    Attachment,
    AuthorizationRequest,
    AuthorizationStatus,
    ClientSameOrSimilar,
    DeliveryState,
    DmeDocument,
    DmeEntry,
    DmeEntryReport,
    DmeOrder,
    DmeOrderLine,
    DocumentReadError,
    DocumentText,
    EligibilityAnswer,
    EligibilityRequest,
    EmailSender,
    EmailWithAttachment,
    NoAnswer,
    NotConnected,
    OutsideSystemError,
    PageBox,
    PageContent,
    PageLine,
    RequestIncomplete,
    SortedPage,
)
from connect.modules.coverage.domain.payer_class import payer_class_of
from connect.modules.coverage.domain.verification_note import NOTE_KIND as VERIFICATION_NOTE
from connect.modules.intake.application.call_hook import CallHook
from connect.modules.intake.application.item_names import item_names as names_of_items
from connect.modules.intake.application.learning import (
    LearningStore,
    approved_hints,
    hinted,
)
from connect.modules.intake.application.learning import record as record_checks
from connect.modules.intake.application.matches import Matches
from connect.modules.intake.application.patients import PatientRecords
from connect.modules.intake.application.ports import (
    AccuracyStore,
    Authorizations,
    BillingBranch,
    BranchOffices,
    CasePayer,
    Catalogue,
    ConfiguredChecks,
    Contacts,
    DeliveredOrders,
    Directory,
    EligibilityAsk,
    EligibilityChecks,
    EligibilityNotes,
    EligibilityOutcome,
    FaxRotation,
    HandoverFile,
    HandoverPatient,
    HandoverStep,
    IntakeAgent,
    ListValues,
    Messaging,
    Opportunity,
    OrderPaperwork,
    OrderSystemSteps,
    Outside,
    PatientProfiles,
    PayerClasses,
    Payers,
    Policies,
    RecipientCheck,
    RxRequirements,
    StockHolds,
    Store,
)
from connect.modules.intake.application.process import Plan, Processes, process_ref
from connect.modules.intake.application.reader import read_text
from connect.modules.intake.application.referral_ports import (
    FlagStore,
    NpiRules,
    OptionsStore,
    PageCleaner,
    ReceiptStore,
    TextLayer,
)
from connect.modules.intake.application.request_forms import (
    NPI_INTERNAL,
    RequestView,
    cover_note,
    lines_for,
    registry_npi,
    request_form,
    rule_lines,
    rx_internal,
    rx_missing,
)
from connect.modules.intake.application.stock import (
    STOCK_HELD,
    STOCK_SKIPPED,
    STOCK_TRIED,
    short_words,
    stock_plan,
)
from connect.modules.intake.domain import messages
from connect.modules.intake.domain.accuracy import (
    BENEFIT_CONFLICTS_FACT,
    BUILTIN_OVER,
    DELAY_TOLD,
    FOLLOW_UP_ASKED,
    AccuracySettings,
    BenefitsSeen,
    FaxLine,
    PatientReading,
    SendChannel,
    benefit_conflicts,
    builtin_over,
    delayed,
    episode_key,
    fax_check,
    follow_up_due,
    hours_since,
    legacy,
    mismatch_key,
    patient_channel,
    patient_mismatch,
    waits_for_person,
)
from connect.modules.intake.domain.authorization import (
    CHANNEL_LABEL,
    DECIDED,
    WAITING,
    AuthChannel,
    AuthLogLine,
    Authorization,
    AuthStatus,
    CallRecord,
    LogAction,
    PacketSource,
    SubmissionDetails,
    appeal_days_left,
    appeal_deadline,
    appeal_words,
    auth_channel,
    auth_status,
    callback_due,
    channel_of,
    checks_used_up,
    clean_call,
    clean_submission,
    current,
    follow_up_kind,
    missing_details,
    move,
    newest_approved,
    next_check,
    outcome_words,
    packet_cover,
    packet_documents,
    packet_file_name,
    packet_parts,
    received_status,
    request_ends,
    requested_words,
    required_kinds,
)
from connect.modules.intake.domain.billing import BillingOffice
from connect.modules.intake.domain.calls import CALL_CHOICE, CallPurpose, purpose_of_choice
from connect.modules.intake.domain.case import (
    Activity,
    ActivityKind,
    AttemptResult,
    Case,
    Choice,
    EligibilityAttempt,
    Fax,
    FaxSource,
    NeedsYou,
    Note,
    OutsideAction,
    PageClass,
    ReadValue,
    Resolution,
    RuleMark,
    action_key,
    fields_level,
    overall,
    read_level,
)
from connect.modules.intake.domain.catalogue import filed_under
from connect.modules.intake.domain.confidence import (
    LABEL,
    Confidence,
    StepConfidence,
    lowest,
    sure_enough,
)
from connect.modules.intake.domain.configured_checks import (
    ACCEPT as CONFIGURED_ACCEPT,
)
from connect.modules.intake.domain.configured_checks import (
    ACCEPTED as CONFIGURED_ACCEPTED,
)
from connect.modules.intake.domain.configured_checks import (
    ConfiguredRun,
    Decision,
    Finding,
    decide,
    finding_of,
    finding_ref,
    item_choices,
    item_words,
)
from connect.modules.intake.domain.configured_checks import rating as configured_rating
from connect.modules.intake.domain.contact_hours import (
    day_before,
    inside,
    next_open,
    still_day_before,
    zone,
)
from connect.modules.intake.domain.directory import (
    Doctor,
    Facility,
    find_doctor,
    find_facility,
    name_key,
    npi_valid,
    split_name,
    written_phone,
)
from connect.modules.intake.domain.doctor_request import (
    MAX_ADDED,
    AddedLine,
    RequestLine,
    clean_reason,
    lines_to_send,
    requestable,
)
from connect.modules.intake.domain.doctor_request import (
    clean_note as clean_cover_note,
)
from connect.modules.intake.domain.document_flags import (
    DocumentFlags,
    KnownSender,
    native_text_reliable,
    phone_digits,
    read_flags,
)
from connect.modules.intake.domain.endpoint import EndpointRun, task_words
from connect.modules.intake.domain.fields import BY_NAME, CATALOG, FieldSpec, normalise
from connect.modules.intake.domain.forms import (
    LENGTH_OF_NEED,
    OrderStatusForm,
    find_references,
    form_file_name,
    new_reference,
    order_status_form,
)
from connect.modules.intake.domain.handover import HandoverRecord, read_back_differences
from connect.modules.intake.domain.inbox import (
    FILED_ON_PATIENT,
    INBOX_DONE,
    INBOX_KINDS,
    KIND_CHOICE,
    SET_ASIDE_JUNK,
    InboxKind,
    first_pages_print,
    inbox_kind,
    queue_for,
    whole_fax_kind,
)
from connect.modules.intake.domain.inbox import KIND_LABEL as INBOX_LABEL
from connect.modules.intake.domain.lists import ListDef, Option, merged
from connect.modules.intake.domain.matching import contact_changes
from connect.modules.intake.domain.messages import (
    CASE_RECORD,
    MessageChannel,
    MessageStatus,
    SentMessage,
)
from connect.modules.intake.domain.npi_lookup import (
    NPI_ASK_DOCTOR,
    NPI_CONFIRMED,
    REGISTRY_NPI,
    registry_name_agrees,
)
from connect.modules.intake.domain.options import (
    AppliedRule,
    IntakeOptions,
    without_payer_rule,
)
from connect.modules.intake.domain.order_checks import (
    ChecksRun,
    Enrollment,
    NpiKnown,
    RuleUsed,
    RxResult,
    SameSimilarResult,
    Seen,
    apply_payer_requirements,
    check_rx,
)
from connect.modules.intake.domain.order_overlap import (
    ACKNOWLEDGE,
    alert_words,
    fax_of,
    order_overlaps,
)
from connect.modules.intake.domain.order_type import (
    KIND_LABEL,
    EarlierOrder,
    OrderTypeDecision,
    decide_order_type,
    is_rental,
    order_type_code,
)
from connect.modules.intake.domain.orders import (
    DOCUMENT_KINDS,
    DOCUMENT_LABEL,
    Document,
    DocumentKind,
    FaxKind,
    Order,
    OrderItem,
    PageLabel,
    Patient,
    PatientDetails,
    PatientPart,
    build_items,
    find_open_order,
    match_patient,
    split,
)
from connect.modules.intake.domain.patient_form import new_patient_form
from connect.modules.intake.domain.process import (
    AGENT_GO,
    AGENT_RUN,
    BLOCK_KINDS,
    CUSTOM_DONE,
    LEVEL,
    OVER_TIME,
    RANK,
    SKIP,
    STEP_STAGES,
    AgentStanding,
    Applied,
    CustomStep,
    Fired,
    agent_gate,
    block_words,
    fired_mark,
)
from connect.modules.intake.domain.process import SELF_PAY as PROCESS_SELF_PAY
from connect.modules.intake.domain.quality import approved as approved_checks
from connect.modules.intake.domain.quality import edited
from connect.modules.intake.domain.queue import (
    AUTH_BY_FAX,
    AUTH_DOCTOR,
    DOCS_FILED_MARK,
    REOPENED_WAIT,
)
from connect.modules.intake.domain.receipts import Receipt, receipt_reference, receipt_words
from connect.modules.intake.domain.records import OrderExtras
from connect.modules.intake.domain.referral_portal import CONFIRM_PATIENT, CONFIRM_PATIENT_TEXT
from connect.modules.intake.domain.request_tracking import (
    PlannedStep,
    ReminderPlan,
    clean_override,
    is_final,
    moved_wait,
    plan_of,
    schedule,
)
from connect.modules.intake.domain.review import clean_note, relabel, rule_checks
from connect.modules.intake.domain.rules import (
    AuthorizationDecision,
    AuthorizationNeed,
    Branch,
    Coverage,
    Facts,
    Observed,
    Payer,
    PayerGuess,
    Qualification,
    RuleSet,
    allowed_amounts,
    claim_gaps,
    coverage_problem,
    decide_authorization,
    match_payers,
    patient_share_cents,
    phone_coverage,
    price,
    qualify,
    question_name,
)
from connect.modules.intake.domain.setup import (
    SETUP_LABEL,
    Appointment,
    day_words,
    live,
    time_words,
)
from connect.modules.intake.domain.sorting import (
    PageIdentity,
    check_pages,
    disagreements,
    identity_from_lines,
    identity_of,
    split_by_identity,
)
from connect.modules.intake.domain.templates import (
    KIND_LABEL as MESSAGE_LABEL,
)
from connect.modules.intake.domain.templates import (
    LINK_PURPOSE,
    PATIENT_KINDS,
    PURPOSE,
    MessageKind,
    PatientKind,
)
from connect.modules.intake.domain.templates import (
    OWNER as TEMPLATE_OWNER,
)
from connect.modules.intake.domain.templates import render as render_template
from connect.modules.intake.domain.workflow import (
    BLOCKING_NOT,
    CHECKS_STAGE,
    OWNER,
    REASON_LABEL,
    STAGE_LABEL,
    STAGES,
    TEAM,
    Autonomy,
    Effect,
    HandoverScope,
    NeedsReason,
    Settings,
    Stage,
    SubEmployee,
    may,
    next_stage,
    position,
    slot_rules,
    stops_at_review,
)
from connect.modules.messaging.domain.messages import Outgoing
from connect.modules.rules.domain.scope_keys import SharedFacts, shared_facts
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.messaging.business_events import BusinessEvents, actor_of
from connect.platform.messaging.contracts import (
    DOCTOR_REQUEST_ANSWERED,
    DOCTOR_REQUEST_SENT,
    FAX_RECEIVED,
    NPI_CORRECTED,
    EventContract,
)

IDENTITY = ("patient_first_name", "patient_last_name", "patient_dob", "member_id")
ORDER_FIELDS = (
    "hcpcs_codes",
    "icd10_codes",
    "physician_name",
    "physician_npi",
    "order_date",
    "signed_date",
)
BY_A_PERSON = "A person did this step by hand."
RETRY_AFTER = (
    timedelta(seconds=30),
    timedelta(minutes=2),
    timedelta(minutes=8),
    timedelta(minutes=20),
)
EXPIRY_WARNING_DAYS = 60
READING = "reading"
"""`waiting_for` while a case's fax is read with no transaction open (see `_lease`)."""
READ_LEASE = timedelta(minutes=10)
"""How long a reading holds its case. A reading that stopped part way (the process ended)
leaves the case waiting until then; the background pass then reads it again."""

RETRY = Choice("retry", "Try again")
BY_HAND = Choice("done_by_hand", "I did this step myself")
CLOSE = Choice("close", "Close this case")
QUALIFY_CHOICES = (
    Choice("qualifies", "It qualifies"),
    Choice("missing", "Something is missing"),
    CLOSE,
)
"""The answers to "Qualify by hand", also when the request to the doctor was skipped."""
NPI_RIGHT = Choice("npi_confirmed", "The NPI is right: use it")
NPI_ASK_DOCTOR_CHOICE = Choice("npi_ask_doctor", "Ask the doctor for the NPI instead")
FAX_AND_DIRECTORY = Choice("fax_update_directory", "The fax is right: update the directory")
FAX_ONLY = Choice("fax_only", "The fax is right for this order only")
DIRECTORY_RIGHT = Choice("directory", "The directory is right")

NPI_FIELDS = ("physician_npi", "facility_npi")
SENT_STATES = ("queued", "sent", "delivered")
"""A message in one of these left: the provider took it."""


def _npi_subject(npi: str) -> str:
    """What Connect Intelligence groups a doctor's events by: the public NPI, when valid."""
    value = npi.strip()
    return f"npi:{value}" if npi_valid(value) else ""


def _answer_key(case: Case) -> str:
    """The key Connect Intelligence keeps a doctor's answer by: once per round of asking."""
    round_of = hashlib.sha256(case.doctor_request.sent_round.encode()).hexdigest()[:16]
    return f"doctor_answer:{case.id}:{round_of}"


BAD_NPI = "The NPI's check digit is wrong, so it was misread or mistyped."
FROM_DOCTORS = "From your doctor directory"
DIRECTORY_CHECKED = "directory:checked"
DIRECTORY_SETTLED = "directory:settled"
TYPED_CASE = "case:typed"
"""The case mark of a case a person typed in: it has no source document."""

CHOOSE_PAYER = Choice("choose_payer", "Choose a payer and run again")
PHONE_VERIFIED = Choice("phone_verified", "Verified by phone")
NEW_CARD = Choice("new_card", "Ask the patient for a new insurance card")
INSURANCE_CHOICES = (CHOOSE_PAYER, PHONE_VERIFIED, NEW_CARD, RETRY, CLOSE)
USE_RESULT = Choice("use_result", "Use this result")
VERIFICATION_MARK = "verification_note:"
"""A case mark: the verification note of this check (its id follows) was saved."""
INTAKE_EMPLOYEE = UUID(int=0)
"""Who wrote a note the AI employee saved by itself."""
APPROVE_CHOICES = (USE_RESULT, CHOOSE_PAYER, PHONE_VERIFIED, RETRY, CLOSE)
"""When Eligibility Checker is at Suggest: a clear answer waits for a person's approval."""
SAME_SIMILAR_CHOICES = (Choice("proceed", "Go ahead anyway"), CLOSE)
FAX_RIGHT = Choice("fax_number_right", "The number is right: send")
FAX_CORRECTED = Choice("fax_number_corrected", "Use the number I typed")
FAX_ASKED = "fax_asked:"
"""Mark `fax_asked:<digits>`: a person was asked to confirm this fax number."""
FAX_CONFIRMED = "fax_confirmed:"
"""Mark `fax_confirmed:<digits>`: a person said this doctor's fax number is right."""
DELIVERED = Choice("delivered", "It arrived: do not send it again")
SEND_AGAIN = Choice("send_again", "It did not arrive: send it again")
DELIVERY_UNKNOWN = "delivery_unknown:"
"""Mark `delivery_unknown:<action key>`: a send whose result is not known. It is not sent
again until a person says whether it arrived."""
PATIENT_MESSAGE_WORDS = "the message to the patient"
SIDE_ANSWERS: frozenset[NeedsReason] = frozenset(
    {"confirm_fax_number", "delivery_unknown", "delivery_failed"}
)
"""Items whose answer is kept on the case; the order moves on only if it waited for it."""
# ---- accuracy (master prompt v4, workstream 7) ---------------------------------------
HELD = "held:"
"""Mark `held:<audience>:<message id>`: a delivery that failed or has no report. The next
attempt to that audience waits for a person (`delivery_review`)."""
DELIVERY_SEEN = "delivery_seen:"
"""Mark `delivery_seen:<message id>`: its failed or unknown delivery was raised once."""
DELIVERY_CHECKED = Choice("delivery_checked", "Checked: go on with the next attempt")
SAME_PATIENT = Choice("same_patient", "I checked: it is the same patient")
PATIENT_CHECKED = "patient_checked:"
"""Mark `patient_checked:<key>`: a person said the documents are for one patient, for
exactly the differences they were shown."""
SEND_ANYWAY = Choice("send_anyway", "Send it anyway (give the reason)")
SEND_FIXED = Choice("send_fixed", "I fixed it: check again")
SEND_OVERRIDE = "send_override:"
"""Mark `send_override:<attempt>`: a person let this request go despite the checks before
a fax, with a reason kept in a sealed note."""
ATTEMPTS_CANCELLED = "attempts_cancelled:"
"""Mark `attempts_cancelled:<doctor|patient>`: a person cancelled the remaining attempts."""
NOT_AN_ORDER = Choice("not_an_order", "Not an order")
IS_AN_ORDER = Choice("is_an_order", "It is an order")
KIND_CHOICES = tuple(Choice(f"{KIND_CHOICE}{kind}", INBOX_LABEL[kind]) for kind in INBOX_KINDS)
UNKNOWN_CHOICES = (NOT_AN_ORDER, IS_AN_ORDER, *KIND_CHOICES)
"""What is this fax?: not an order, an order, or one of the inbox kinds by name."""
ORDER_AFTER_ALL = Choice("is_an_order", "It is an order after all")
FILE_DOCUMENT = Choice("file_document", "File on a patient or order")
DOCUMENT_DONE = Choice("document_done", "Done")
JUNK = Choice("junk", "Junk")
DOCUMENT_CHOICES = (ORDER_AFTER_ALL, FILE_DOCUMENT, DOCUMENT_DONE, JUNK)
"""For a document in one of the inbox's queues. Filing takes `order_id` or `patient_id`."""
SORTING_RIGHT = Choice("sorting_right", "The sorting is right: go on")
READ_AGAIN = Choice("read_again", "Read it again")
"""For a fax that could not be read: try the reading again (after the page tools fixed
it, or once the reader answers again)."""
FINDING_MET = Choice("met", "Yes, it is met")
FINDING_NOT_MET = Choice("not_met", "No, it is not met: ask the doctor")
FINDING_CHOICES = (FINDING_MET, FINDING_NOT_MET, CLOSE)
"""For a requirement whose value code could not judge: the person's answer is kept as a
mark, as if they had marked the requirement themselves."""
CONFIRM_TIME = Choice("confirm_time", "Booked: confirm this time")
OTHER_TIME = Choice("other_time", "Not this time: we will call the patient")

UPDATE_CONTACT = "update_contact"
"""On "which patient": copy the phone and address from the fax onto the patient chosen."""
AHEAD_SAID = "Checked ahead while waiting for documents"
AHEAD_STAGES: frozenset[Stage] = frozenset({"eligibility", "same_similar"})
"""Stages whose "Needs you" item can be raised while the order waits for documents."""
NEED_LABEL: dict[AuthorizationNeed, str] = {
    "needed": "The fee schedule says prior authorization is needed.",
    "not_needed": "The fee schedule says no prior authorization is needed.",
    "confirm": "A person confirms whether prior authorization is needed.",
}

APPROVED_BY_HAND = Choice("approved", "It was approved")
RESUBMIT = Choice("resubmit", "Resubmit with more documents")
APPEAL = Choice("appeal", "Appeal")
SELF_PAY = Choice("self_pay", "The patient pays")
RECORD_CALL = Choice("record_call", "Record a call with the payer")
CHECK_AGAIN = Choice("check_again", "Check the status again")
ASK_DOCTOR = Choice("ask_doctor", "Ask the doctor again")
RESEND = Choice("resubmit", "Resubmit to the payer")
SENT_BY_HAND = Choice("sent_by_hand", "I sent it by hand")
STOCK_SKIP = Choice("stock_skip", "Go on without holding stock")
AUTH_SELF_PAY = "auth:self_pay"
"""A person chose that the patient pays after a denial: the order goes on without one."""
AUTH_RESUBMIT = "auth:resubmit"
"""A person said to resubmit to the payer now, with what the doctor sent."""
PAGE_WIDTH = 1700
"""Pixels across a page picture in a packet: 8.5 inches at 200 dots per inch."""

RETURNED = "returned_form:"
"""Mark on a case made from a returned order status form: `returned_form:<case id>`."""
ATTACHED = "attached_to:"
"""Mark on a case made from a file a person attached on an order's Documents tab:
`attached_to:<case id>`. It is read, then filed on that order without matching."""
ATTACHED_BY = "attached_by:"
"""Who attached the file: `attached_by:<user id>`. No patient detail."""
SENDER: dict[PatientKind, SubEmployee] = {
    "order_received": "order_processor",
    "waiting_on_doctor": "document_chaser",
    "registration_link": "scheduling_assistant",
    "order_confirmed": "scheduling_assistant",
    "new_insurance_card": "eligibility_checker",
    "follow_up": "scheduling_assistant",
    "setup_confirmed": "scheduling_assistant",
    "setup_reminder": "scheduling_assistant",
    "order_delayed": "order_processor",
}


def link_kind(case: Case) -> PatientKind:
    """The message that carries the link for the step an order is at: the feedback link
    once it is finished, the setup time link at scheduling and hand-over, otherwise the
    registration link."""
    if case.state == "done":
        return "follow_up"
    if case.stage in ("schedule", "handover"):
        return "order_confirmed"
    return "registration_link"


SETUP_REMINDER = "setup_reminder:"
"""Key of the reminder the day before a setup: `setup_reminder:<appointment id>:<channel>`.
One per appointment, so a changed time never gets the old time's reminder."""
DOCTOR_ROUND = "doctor_round:"
"""Mark `doctor_round:<n>`: a person said "Try again" after the doctor did not answer, so
the next request is a new send, not a repeat of the last one."""
PATIENT_ROUND = "patient_round:"
"""Mark `patient_round:<n>`: the same for the registration link after no reply."""
CLOSED_BY_PERSON = "Closed by a person."
CLOSED_WITH_NOTE = "Closed by a person. Why is in the order's notes."
"""A person's words on closing are kept sealed in a note, never in the plain detail."""
SETUP_KINDS: frozenset[PatientKind] = frozenset({"setup_confirmed", "setup_reminder"})
"""Messages that name a booked setup time: they go only with a confirmed appointment."""
ASKED: frozenset[str] = frozenset({"queued", "sent", "delivered"})
"""Message rows that went to the patient."""

_log = structlog.get_logger()


@dataclass(frozen=True, slots=True)
class Checkpoint:
    """How the background pass keeps one piece of work apart from the next.

    `keep` makes what was done so far permanent. `undo` takes back only what was done
    since the last `keep`. The pass keeps after every order step, every message, every fax
    and every compliance request, so a failure later in the pass never takes back a send
    already made. That matters because not every outside system honours our key: Twilio
    ignores it, and an email to a fax service has none, so a send that was taken back
    would go a second time on the next pass.

    `failures` holds the errors of the units that were taken back this pass, so the pass
    can say at its end that not everything was done."""

    keep: Callable[[], Awaitable[None]]
    undo: Callable[[], Awaitable[None]]
    failures: list[Exception] = dataclass_field(default_factory=lambda: [])


async def isolated[T](
    checkpoint: Checkpoint | None, unit: str, ref: object, work: Callable[[], Awaitable[T]]
) -> T | None:
    """Run one unit of work. Without a checkpoint (a person's request) an error goes to the
    caller as before. With one (the background pass) the unit is kept when it succeeds;
    when it fails only this unit is taken back, the failure is logged with the unit's id
    and the error type (never its words, which may hold patient detail) and kept in the
    checkpoint's `failures`, and None comes back so the pass carries on."""
    if checkpoint is None:
        return await work()
    try:
        result = await work()
    except Exception as error:
        checkpoint.failures.append(error)
        await checkpoint.undo()
        _log.warning("intake.unit_failed", unit=unit, id=str(ref), error=type(error).__name__)
        return None
    await checkpoint.keep()
    return result


class _ReadTaken(Exception):
    """While a case's fax was read (no transaction open), someone else moved the case on:
    the reading is dropped and the case is left as they left it."""

    def __init__(self, case: Case) -> None:
        super().__init__("the case was moved on while its fax was read")
        self.case = case


APPROVED = "approved:"
CONFIGURED_RERUN = "configured_rerun"
"""GF11: the Configured checks stage runs again because a person answered one of its items
(kept on the run as `by_person`, then dropped)."""
"""Mark `approved:<stage>`: a person approved the outside write of that stage once."""


class DeliveryUnknown(OutsideSystemError):
    """A send timed out or its result is not known, and it cannot be looked up. It is not
    sent again; a "Delivery unknown" item asks a person whether it arrived."""


@dataclass(frozen=True, slots=True)
class SendGuard:
    """For a send (fax, email, text): what it is, in words, and how to look an earlier
    send up by its key, when the port can answer. None: it cannot be looked up."""

    what: str
    lookup: Callable[[str], str | None] | None = None


FAILING = "failing:"
"""Mark `failing:<n>`: the case's step failed this many times in a row on the pass."""


def _failures(case: Case) -> int:
    counts = [int(m.removeprefix(FAILING)) for m in case.marks if m.startswith(FAILING)]
    return max(counts, default=0)


STEP_FAILURES_CAP = 5
"""Tries of a step that keeps failing before it is raised to a person and left out of the
due queue."""
STEP_FAILURE_GAPS = (
    timedelta(minutes=1),
    timedelta(minutes=5),
    timedelta(minutes=30),
    timedelta(hours=2),
)
"""How long to wait after the first, second, third and fourth failure."""


def _without_approval(case: Case) -> frozenset[str]:
    """The case's marks less a person's approval of a step, once it is used."""
    return frozenset(mark for mark in case.marks if not mark.startswith(APPROVED))


def _round(case: Case, prefix: str) -> int:
    """The highest round a person started with "Try again", 0 when none."""
    rounds = [int(mark.removeprefix(prefix)) for mark in case.marks if mark.startswith(prefix)]
    return max(rounds, default=0)


def _next_round(case: Case, prefix: str) -> frozenset[str]:
    """The case's marks with the next round in place of the last one."""
    kept = frozenset(mark for mark in case.marks if not mark.startswith(prefix))
    return kept | {f"{prefix}{_round(case, prefix) + 1}"}


@dataclass(frozen=True, slots=True)
class _Checked:
    """How an eligibility check came out: good, a problem for a person, or no payer
    answered at all."""

    kind: Literal["ok", "problem", "unanswered"]
    detail: str = ""
    choices: tuple[Choice, ...] = INSURANCE_CHOICES


def _not_confirmed(tries: Sequence[EligibilityAttempt], failures: Sequence[str]) -> _Checked:
    """Why no payer confirmed active coverage, in one sentence."""
    results = {attempt.result for attempt in tries}
    count = len(tries)
    plural = "s" if count != 1 else ""
    if results <= {"no_answer", "error"}:
        problem = failures[0] if failures else "No payer answered."
        return _Checked("unanswered", f"No payer answered after {count} attempt{plural}. {problem}")
    if results == {"inactive"}:
        return _Checked("problem", "The coverage is not active.")
    if results == {"not_found"}:
        return _Checked("problem", f"The {count} closest payer{plural} did not know this member.")
    return _Checked("problem", f"No payer confirmed active coverage in {count} attempt{plural}.")


def _listed(words: Sequence[str]) -> str:
    if len(words) <= 1:
        return "".join(words)
    return f"{', '.join(words[:-1])} and {words[-1]}"


def _earlier(orders: Sequence[Order], *, before: Order | None = None) -> list[EarlierOrder]:
    """The patient's orders made before `before`, or all of them for a new order. A
    cancelled order does not count."""
    found: list[EarlierOrder] = []
    for order in orders:
        if order.state == "cancelled":
            continue
        if before is not None and (
            order.id == before.id
            or (order.created_at, order.number) >= (before.created_at, before.number)
        ):
            continue
        rentals = frozenset(item.hcpcs for item in order.items if is_rental(item.price_type))
        found.append(EarlierOrder(order.codes, order.created_at.date(), rentals))
    return found


def finding_name(key: str) -> str:
    return f"finding:{key}"


def specs_for(rule_sets: Sequence[RuleSet]) -> tuple[FieldSpec, ...]:
    """The fields to read: the fixed list, each clinical finding a rule asks for, and each
    question a rule asks. A question is answered yes or no with the words on the page that
    prove it; the reading keeps the answer only when those words are on that page."""
    findings: dict[str, FieldSpec] = {}
    for rule_set in rule_sets:
        for requirement in rule_set.requirements:
            if requirement.kind == "question":
                name = question_name(requirement.key)
                findings[name] = FieldSpec(
                    name,
                    requirement.label,
                    "answer",
                    f"Answer yes or no: {requirement.label} Answer only from what the documents"
                    " say. Quote the exact words on the page that prove the answer. If the"
                    " documents do not say, give no answer.",
                )
            if requirement.kind == "finding":
                name = finding_name(requirement.key)
                findings[name] = FieldSpec(
                    name,
                    requirement.label,
                    "text",
                    f"Clinical finding: {requirement.label}. Give the words that state it.",
                )
    return (*CATALOG, *findings.values())


def words_json(text: DocumentText) -> bytes:
    return json.dumps(
        [
            {
                "n": page.number,
                "l": [
                    [
                        line.text,
                        line.box.left,
                        line.box.top,
                        line.box.right,
                        line.box.bottom,
                        line.confidence,
                    ]
                    for line in page.lines
                ],
            }
            for page in text.pages
        ]
    ).encode()


def text_of_layer(pages: Sequence[str]) -> DocumentText:
    """A PDF's own text as the words of its pages: each line where it falls down the page,
    across the full width. The layer gives no score, so none is given."""
    found: list[PageContent] = []
    for number, text in enumerate(pages, start=1):
        rows = [" ".join(row.split()) for row in text.splitlines()]
        rows = [row for row in rows if row]
        step = 1.0 / max(len(rows), 1)
        found.append(
            PageContent(
                number=number,
                lines=tuple(
                    PageLine(row, PageBox(0.0, at * step, 1.0, min((at + 1) * step, 1.0)))
                    for at, row in enumerate(rows)
                ),
            )
        )
    return DocumentText(tuple(found))


def words_from_json(data: bytes) -> DocumentText:
    return DocumentText(
        tuple(
            PageContent(
                number=int(page["n"]),
                lines=tuple(
                    PageLine(
                        str(line[0]),
                        PageBox(*(float(value) for value in line[1:5])),
                        float(line[5]) if len(line) > 5 and line[5] is not None else None,
                    )
                    for line in page["l"]
                ),
            )
            for page in json.loads(data)
        )
    )


def _payer_fax(payer: Payer | None) -> str:
    """Where a payer takes authorization faxes: its authorization fax, or else its fax."""
    if payer is None:
        return ""
    return payer.auth_fax or payer.fax


def _iso_words(text: str) -> str:
    try:
        day = date.fromisoformat(text)
    except ValueError:
        return ""
    return f"{day:%b} {day.day}, {day.year}"


def _when_from(text: str, now: datetime) -> datetime:
    """A time a person typed: an ISO date and time, or a date (taken as noon UTC), or now
    when blank."""
    text = text.strip()
    if not text:
        return now
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        day = normalise("date", text)
        if not day:
            raise ValidationError(f"'{text}' is not a date") from None
        when = datetime.fromisoformat(f"{day}T12:00:00")
    return when if when.tzinfo is not None else when.replace(tzinfo=UTC)


def _call_from(values: Mapping[str, str], now: datetime) -> CallRecord:
    """A call record from the answers on a "Needs you" item."""
    units = values.get("units", "").strip()
    if units and not units.isdigit():
        raise ValidationError("approved units must be a whole number")
    return CallRecord(
        called_at=_when_from(values.get("called_at", ""), now),
        contact=values.get("contact", ""),
        reference=values.get("reference", ""),
        outcome=auth_status(values.get("outcome", "").strip() or "pending"),
        note=values.get("note", ""),
        number=values.get("number", ""),
        starts=_iso_or_blank(values.get("starts", "")),
        ends=_iso_or_blank(values.get("ends", "")),
        units=int(units) if units else None,
        reason=values.get("reason", ""),
        asked_for=values.get("asked_for", ""),
        callback_on=_iso_or_blank(values.get("callback_on", "")),
    )


def _iso_or_blank(text: str) -> str:
    if not text.strip():
        return ""
    day = normalise("date", text)
    if not day:
        raise ValidationError(f"'{text}' is not a date")
    return day


def _first_upper(text: str) -> str:
    return text[:1].upper() + text[1:]


def _need[T](port: T | None, name: str) -> T:
    if port is None:
        raise NotConnected(f"{name} is not connected yet")
    return port


def _uuid(text: str) -> UUID:
    try:
        return UUID(text)
    except ValueError:
        raise ValidationError("that choice is not offered for this item") from None


def _by_email(mailer: EmailSender, to: str, subject: str, body: str) -> str:
    """Send through the platform's email. Any failure there is an outside-system failure
    here, so the step is retried and then handed to a person like any other."""
    try:
        return mailer.send(to=to, subject=subject, body=body)
    except OutsideSystemError:
        raise
    except Exception as error:
        raise OutsideSystemError(f"The email to the fax service was not sent: {error}") from error


def _by_email_with(
    mailer: EmailWithAttachment, to: str, subject: str, body: str, attachment: Attachment
) -> str:
    """`_by_email` with the order status form attached."""
    try:
        return mailer.send_with_attachment(to=to, subject=subject, body=body, attachment=attachment)
    except OutsideSystemError:
        raise
    except Exception as error:
        raise OutsideSystemError(f"The email to the fax service was not sent: {error}") from error


def _handover_done(entry: DmeEntry, matched: bool) -> str:
    """The "what was done" list for the case page, as one activity line: what happened in
    the client's system and where to open the order. No patient detail."""
    parts: list[str] = []
    if entry.already_entered:
        parts.append(f"order {entry.external_id} was already there, so nothing new was made")
    else:
        if entry.patient:
            parts.append(f"patient {entry.patient}")
        parts.append(f"order {entry.external_id} made")
        documents = entry.documents_attached
        parts.append(
            "no documents attached"
            if documents == 0
            else f"{documents} document{'' if documents == 1 else 's'} attached"
        )
    parts.append("read back the same" if matched else "read back did NOT match")
    done = "Done in your order system: " + "; ".join(parts) + "."
    return f"{done} Open it: {entry.url}" if entry.url else done


def _handover_record(
    entry: DmeEntry | None,
    external: str,
    sent: DmeOrder,
    back: DmeOrder,
    *,
    matched: bool,
    at: datetime,
) -> HandoverRecord:
    """What the hand-over did, kept on the order for the "What was done" card. A connector
    that does not report its entry gives only the order's id and the read-back."""
    return HandoverRecord(
        at=at.isoformat(),
        external_id=external,
        url=entry.url if entry else "",
        patient=entry.patient if entry else "",
        documents_attached=entry.documents_attached if entry else None,
        already_entered=entry.already_entered if entry else False,
        matched=matched,
        differences=() if matched else read_back_differences(sent, back),
    )


def _on_file(case: Case) -> tuple[tuple[str, str], ...]:
    """What the doctor request already shows as on file: codes and the doctor's NPI."""
    return (
        ("HCPCS", ", ".join(case.all("hcpcs_codes"))),
        ("Diagnosis", ", ".join(case.all("icd10_codes"))),
        ("Ordering doctor NPI", case.value("physician_npi")),
    )


def _before(
    before: Sequence[ReadValue], question: Choice | None, new: set[str]
) -> tuple[Confidence | None, bool]:
    """The level the AI had given a field before a person set it, and whether the person's
    value differs from what the AI read."""
    earlier = [item for item in before if item.source == "person" and item.was is not None]
    if earlier:
        # A person set it before: keep the AI's level from that first time.
        first = earlier[0]
        return first.was, first.changed or {item.value for item in before} != new
    ai = [item for item in before if item.source == "ai"]
    if ai:
        return lowest(item.confidence for item in ai), {item.value for item in ai} != new
    if question is not None and question.confidence is not None:
        # Not accepted from the fax: the readings' values are on the question.
        return question.confidence, not new <= set(question.seen)
    return None, False


def _check_npi(value: ReadValue) -> ReadValue:
    """An NPI the AI read whose check digit is wrong is low: a person looks at it."""
    if value.name in NPI_FIELDS and value.source == "ai" and not npi_valid(value.value):
        return replace(value, confidence="low", why=BAD_NPI)
    return value


def _verb(channel: str) -> str:
    return "email" if channel == "email" else "text"


def _requested(order: Order) -> str:
    """The units and duration an automatic submission asked for, as a person logs them."""
    return requested_words(
        [(item.hcpcs, item.units) for item in order.items], order.extras.length_of_need
    )


def _reminder_plan(case: Case, settings: Settings) -> ReminderPlan:
    """The order's reminders, days and text tick: a person's for this order, else the
    client's settings."""
    return plan_of(
        case.doctor_request,
        reminders=settings.doctor_reminders,
        days=settings.doctor_reminder_days,
        text_patient=settings.text_waiting_on_doctor,
    )


def _local_date(when: datetime, settings: Settings) -> str:
    day = when.astimezone(zone(settings.time_zone)).date()
    return f"{day:%b} {day.day}, {day.year}"


def _clock_words(when: datetime, settings: Settings) -> str:
    local = when.astimezone(zone(settings.time_zone))
    return f"{local:%b} {local.day} at {local:%H:%M}"


def _uuid_or_none(text: str) -> UUID | None:
    try:
        return UUID(text)
    except ValueError:
        return None


def _marked(case: Case, prefix: str) -> UUID | None:
    """The directory entry a case was matched to, kept as a mark such as `doctor:<id>`."""
    for mark in sorted(case.marks):
        if mark.startswith(prefix):
            return _uuid_or_none(mark.removeprefix(prefix))
    return None


def _pages(case: Case) -> tuple[int, ...]:
    return tuple(page for document in case.documents for page in document.pages)


def _request_kind(case: Case) -> str:
    """The kind of a request to the doctor, for its key. Each round of asking has its own:
    a round starts when the documents the order has, or what is missing, changed. So a
    second round after the doctor's reply, or after a person marked a requirement not met,
    is sent, while a repeat of the same request is not. A person's "Try again" after the
    doctor did not answer starts a round too. The first round keeps the key it always had."""
    wanted = "|".join(sorted(case.missing))
    again = _round(case, DOCTOR_ROUND)
    round_part = f"#r{again}" if again else ""
    # A person added or removed a document on the request: that is a new request too.
    # Without such a change the key is the one it always was.
    edits = case.doctor_request.digest()
    round_part += f"#e{edits}" if edits else ""
    digest = hashlib.sha256(f"{wanted}#{len(case.documents)}{round_part}".encode()).hexdigest()[:12]
    return f"doctor_request:{digest}"


def _new_round(case: Case) -> bool:
    """Whether a person changed the documents asked for since the last request went: then
    a press of Send is a new request, not the same one again."""
    edits = case.doctor_request
    return edits.changes_lines and edits.sent_round != _request_kind(case)


SAME_SIMILAR_YEARS = 5
"""How far back a Same or Similar check looks: Medicare's five-year reasonable useful
lifetime for DME."""


def _order_type(order: Order) -> str:
    """The order's type in the words rule sets are limited by (`domain/order_type.py`)."""
    return order.kind


def facts_of(case: Case) -> Facts:
    """What the case holds, as qualification reads it."""
    prefix = finding_name("")
    return Facts(
        documents=frozenset(document.kind for document in case.documents),
        fields=case.field_names,
        findings=frozenset(
            name.removeprefix(prefix) for name in case.field_names if name.startswith(prefix)
        ),
        signed_date=case.value("signed_date"),
        order_date=case.value("order_date"),
        values={
            name: Observed(case.written(name), case.level(name) or "low", _documents_of(case, name))
            for name in case.field_names
        },
    )


def _document_on(case: Case, page: int, fax_id: UUID | None) -> str:
    """The kind of the case's document a page is on, or empty when none holds it."""
    if page <= 0:
        return ""
    return next((str(d.kind) for d in case.documents if page in d.pages and d.fax_id == fax_id), "")


def _documents_of(case: Case, name: str) -> frozenset[str]:
    """The kinds of the documents a field was read on, for an evidence scope."""
    found = {
        _document_on(case, value.page, value.fax_id) for value in case.values if value.name == name
    }
    return frozenset(kind for kind in found if kind)


def _sound_pages(pages: Sequence[SortedPage], count: int) -> list[SortedPage]:
    """Each page of the fax once, in order: the first answer for a page in range, a kind
    that is not known as `other`, a page left out as `other`."""
    kept: dict[int, SortedPage] = {}
    for page in pages:
        if 1 <= page.page <= count and page.page not in kept:
            kind = page.kind if page.kind in DOCUMENT_KINDS else "other"
            kept[page.page] = replace(page, kind=kind, sure=page.sure and kind == page.kind)
    return [kept.get(n) or SortedPage(n, "other", sure=False) for n in range(1, count + 1)]


def _checked_sort(
    text: DocumentText, pages: Sequence[SortedPage], crossed: Sequence[SortedPage] | None
) -> tuple[list[SortedPage], tuple[str, ...]]:
    """The sorter's answer as code checked it, and why a person must look. An answer that
    fails the checks is replaced by the cross-check's, when there is one; either way a
    person looks. Two sound answers that disagree also go to a person."""
    count = len(text.pages)
    problems = check_pages([(p.page, p.kind) for p in pages], count, DOCUMENT_KINDS)
    if problems:
        fallback = crossed if crossed is not None else pages
        return _sound_pages(fallback, count), problems
    sound = _sound_pages(pages, count)
    if crossed is None:
        return sound, ()
    other = _sound_pages(crossed, count)
    return sound, disagreements(
        [(p.page, p.kind) for p in sound], [(p.page, p.kind, p.sure) for p in other]
    )


def _inbox_doubt(
    kind: InboxKind | Literal["mixed"],
    page_kinds: Sequence[str],
    pages: Sequence[SortedPage],
    crossed: Sequence[SortedPage] | None,
    doubts: Sequence[str],
    by_person: Mapping[int, PageClass],
) -> str:
    """Why code is not sure a whole fax is this inbox kind; empty when it is. The model
    proposes; the keyword sorter must then find the kind's words on one of its pages.
    Keywords alone must find them in a page's heading. A page a person classified counts."""
    if doubts:
        return doubts[0]
    if kind == "mixed":
        return "Its pages look like different kinds of document."
    mine = {number for number, found in enumerate(page_kinds, start=1) if found == kind}
    if mine & by_person.keys():
        return ""
    if crossed is not None:
        if any(page.page in mine and page.kind == kind for page in crossed):
            return ""
        return "The words that kind of document uses were not found on its pages."
    if any(page.sure for page in pages if page.page in mine):
        return ""
    return "Its kind was found only in the body of a page, not in a heading."


def _page_identity(content: PageContent, page: SortedPage | None) -> PageIdentity:
    """Who a page names: what the sorter read, where the page proves it, otherwise the
    labelled lines on the page."""
    lines = [line.text for line in content.lines]
    if page is not None and (page.name or page.birth_date):
        found = identity_of(page.name, page.birth_date, "\n".join(lines))
        if not found.empty:
            return found
    return identity_from_lines(lines)


def details_of(case: Case) -> PatientDetails:
    return PatientDetails(
        first_name=case.written("patient_first_name"),
        last_name=case.written("patient_last_name"),
        dob=case.value("patient_dob"),
        phone=case.value("patient_phone"),
        address=case.written("patient_address"),
        city=case.written("patient_city"),
        state=case.value("patient_state"),
        zip=case.value("patient_zip"),
        member_id=case.value("member_id"),
        payer_name=case.written("payer_name"),
        group_number=case.value("group_number"),
    )


class Engine:
    def __init__(
        self,
        store: Store,
        outside: Outside,
        *,
        lists: ListValues,
        directory: Directory,
        payers: Payers,
        contacts: Contacts,
        profiles: PatientProfiles,
        policies: Policies,
        authorizations: Authorizations,
        messaging: Messaging,
        billing: BillingBranch | None = None,
        paperwork: OrderPaperwork | None = None,
        checks: EligibilityChecks | None = None,
        now: Callable[[], datetime] = utcnow,
        learning: LearningStore | None = None,
    ) -> None:
        self._store = store
        # Voice AI calls to patients and payers (`application/calls.py`), set by the host
        # after it builds them. None: no call is offered.
        self.calls: CallHook | None = None
        # Stock for an order's lines, held at the schedule step (`application/stock.py`)
        # with the client's item catalogue. Set by `wire_stock`; None holds nothing.
        self.stock: StockHolds | None = None
        # When orders were delivered, kept by `orders`: the delivery follow-up reads it.
        # None: no follow-up is made.
        self.deliveries: DeliveredOrders | None = None
        self.catalogue: Catalogue | None = None
        # Automatic assignment of new faxes by shift, kept by the work queue. None, or
        # stopped: a new fax waits for someone to take it.
        self.rotation: FaxRotation | None = None
        # Field checks and approved reader hints (`application/learning.py`). None
        # records nothing and gives no hint.
        self.learning = learning
        # Eligibility checks kept by `coverage`. None: the `EligibilityCheck` in `outside`.
        self._checks = checks
        self._outside = outside
        # The order's paperwork, kept by `orders`: what Intake asked the doctor for and what
        # came back. None records nothing.
        self._paperwork = paperwork
        # The one way a text or email to a patient leaves, with its consent gate and the
        # quiet hours, kept by `messaging`.
        self._messaging = messaging
        # A client's own values for the dropdown lists, kept by `reference`.
        self.lists = lists
        # The doctors and facilities, kept by `directory`.
        self.directory = directory
        # The payers, kept by `coverage`.
        self.payers = payers
        # The patients: contacts and their patient profiles, kept by `contacts`.
        self.patients = PatientRecords(contacts, profiles, policies, now=now)
        # An order's prior authorizations and their log, kept by `coverage`.
        self.auths = authorizations
        # The organization's default branch for billing, kept by `tenants`. None uses
        # only Intake's own billing provider setting.
        self._billing = billing
        # Every match decision on an order, and the branch it is billed under.
        self.matches = Matches(store, directory=directory, payers=payers, billing=billing)
        self._now = now
        # The client's own process: which version applies to a case, the settings it runs
        # with at its stage, the facts and what the process's rules say.
        self.processes = Processes(
            store,
            payers=payers,
            patients=self.patients,
            authorizations=authorizations,
            now=now,
            shared=self.shared_facts,
        )
        self._steps: dict[Stage, Callable[[Case, IntakeAgent], Awaitable[Case]]] = {
            "sort": self._read,
            "read": self._read,
            "patient": self._patient,
            "order": self._order,
            "qualify": self._qualify,
            "documents": self._documents,
            "eligibility": self._eligibility,
            "same_similar": self._same_similar,
            "authorization": self._authorization,
            "registration": self._registration,
            "checks": self._configured,
            "review": self._review,
            "schedule": self._schedule,
            "handover": self._handover,
        }
        # The organization's accuracy switches (`domain/accuracy.py`). None, or no row
        # kept: today's behavior.
        self.accuracy: AccuracyStore | None = None
        # Connect Intelligence is told of a fax received, an NPI a person corrected, and a
        # request to the doctor sent and answered (ids and codes only), on the tenant's
        # outbox in the same transaction. Set by the host; None tells nobody.
        self.events: BusinessEvents | None = None
        # The organization's recipient check before patient data leaves (`messaging`). None,
        # or switched off: the fax number floor as before.
        self.recipients: RecipientCheck | None = None
        # The organization's referral and document options (`domain/options.py`), what
        # was noticed on each fax, receipt confirmations, a PDF's own text and the page
        # clean-up, and approved NPI lookups (wave 3). None: today's behavior.
        self.options: OptionsStore | None = None
        self.flags: FlagStore | None = None
        self.receipts: ReceiptStore | None = None
        self.text_layer: TextLayer | None = None
        self.cleaner: PageCleaner | None = None
        self.npi_rules: NpiRules | None = None
        # The payer's approved prescription rules (wave 3), read only when the
        # organization's switch is on. None, or the switch off: the fixed checklist.
        self.rx_requirements: RxRequirements | None = None
        # GF1: the payer's class with its plan's, kept by `coverage`. None: the payer's own
        # class (or its record's default) from the payer list, without its plan's.
        self.payer_classes: PayerClasses | None = None
        # GF11: the organization's configured order, payer and custom checks, run read only
        # by the Configured checks stage (off by default). None: the stage checks nothing.
        self.configured_checks: ConfiguredChecks | None = None
        # GF15: the client's order system's patient and document steps (GF16's operations
        # in `integrations`), for a hand-over that gives the patient, or the patient and
        # the documents, instead of the whole order. None: such a hand-over asks a person.
        self.order_system: OrderSystemSteps | None = None
        # Ends the open database transaction, keeping what was written (the session's
        # commit), set by the host. Called before every slow outside call on the reading
        # path (the document reader, the page sorter, the field readers), so no
        # transaction waits on one: the database closes a connection left idle in a
        # transaction (15 s for the API's role, 60 s for the worker's). None: the caller
        # holds no transaction, or keeps the whole request as one.
        self.commit: Callable[[], Awaitable[None]] | None = None

    async def shared_facts(self, case: Case, order: Order | None) -> SharedFacts:
        """GF1: the payer's class and the patient facts for the case, worked out now and
        kept in memory only: the class (the plan's first when `payer_classes` is wired),
        the patient's home state, county and ZIP, and the age on the service date. Before
        delivery the service date is not known, so Intake uses the order date. The
        delivery type is not known in Intake."""
        payer_id = (order.payer_id if order is not None else "") or case.payer_id
        payer_class = ""
        if payer_id:
            if self.payer_classes is not None:
                payer_class = await self.payer_classes.class_of(
                    case.tenant_id, payer_id, case.value("plan_number")
                )
            else:
                payer = next(
                    (p for p in await self.payers.all(case.tenant_id) if p.payer_id == payer_id),
                    None,
                )
                payer_class = payer_class_of(payer).code
        patient = (
            await self.patients.get(case.tenant_id, case.patient_id)
            if case.patient_id is not None
            else None
        )
        details = patient.details if patient is not None else None
        return shared_facts(
            payer_class=payer_class,
            dob=details.dob if details is not None else None,
            service_date=order.order_date if order is not None else None,
            state=details.state if details is not None else "",
            county=details.county if details is not None else "",
            zip_code=details.zip if details is not None else "",
        )

    async def _known(
        self, case: Case, order: Order, rule_sets: Sequence[RuleSet]
    ) -> dict[str, str]:
        """GF1: the shared scope keys known for the case, worked out only when a client
        rule set names one: otherwise qualification reads nothing more than before."""
        if not any(rule_set.conditions for rule_set in rule_sets):
            return {}
        return (await self.shared_facts(case, order)).scope()

    async def _no_transaction(self) -> None:
        """Keep what was written so far and end the transaction, before a slow outside
        call. The next statement starts a new, short one."""
        if self.commit is not None:
            await self.commit()

    async def _fax_unchanged(self, fax: Fax) -> bool:
        """After a reading done with no transaction open: whether the fax is still as it
        was when the reading began (same state, same file). Its row is held from here
        until the results are kept, so a second reading of the same fax that finishes
        later (a second "Read it again", a page edited meanwhile) finds it changed and
        keeps nothing."""
        current = await self._store.lock_fax(fax.tenant_id, fax.id)
        return (
            current is not None
            and current.state == fax.state
            and current.version == fax.version
            and current.file_key == fax.file_key
        )

    async def _lease(self, case: Case) -> datetime | None:
        """Before a case's fax is read with no transaction open: the case is kept as it is,
        waiting for the reading until `READ_LEASE` from now, so the background pass leaves
        it alone while it is read, and reads it again if the reading stops part way. The
        case in hand stays running. None when no transaction is ended here."""
        if self.commit is None:
            return None
        until = self._now() + READ_LEASE
        await self._store.save_case(
            replace(case, state="waiting", wait_until=until, waiting_for=READING)
        )
        await self._no_transaction()
        return until

    async def _lease_held(self, case: Case, until: datetime | None) -> None:
        """After the reading: the case must still be waiting on this reading. Otherwise
        someone moved it on meanwhile (a person, or the pass after the lease ran out), and
        the reading is dropped."""
        if until is None:
            return
        current = await self._store.lock_case(case.tenant_id, case.id)
        if current is None:
            raise NotFoundError("case not found")
        if not (
            current.state == "waiting"
            and current.waiting_for == READING
            and current.wait_until == until
            and current.stage == case.stage
        ):
            raise _ReadTaken(current)

    def _tell(
        self,
        tenant_id: UUID,
        event: EventContract,
        *,
        record_type: str,
        record_id: UUID | None,
        by: UUID | None = None,
        employee: str = "",
        subject: str = "",
        code: str = "",
        outcome: str = "",
        attributes: Mapping[str, object] | None = None,
        dedupe_key: str = "",
    ) -> None:
        if self.events is None:
            return
        kind, ref = actor_of(by, employee)
        self.events.emit(
            tenant_id,
            event,
            record_type=record_type,
            record_id=record_id,
            actor_kind=kind,
            actor_ref=ref,
            subject=subject,
            code=code,
            outcome=outcome,
            attributes=attributes,
            dedupe_key=dedupe_key,
        )

    async def accuracy_settings(self, tenant_id: UUID) -> AccuracySettings:
        """The organization's accuracy switches; today's behavior when none are kept."""
        if self.accuracy is None:
            return legacy()
        return await self.accuracy.get(tenant_id) or legacy()

    async def intake_options(self, tenant_id: UUID) -> IntakeOptions:
        """The organization's referral and document options; all off when none are kept."""
        if self.options is None:
            return IntakeOptions()
        return await self.options.get(tenant_id) or IntakeOptions()

    async def patient_problems(self, case: Case) -> tuple[str, ...]:
        """Where the patient's name or date of birth differs across the order's documents,
        or from the patient on file. Only reads."""
        names = {"patient_first_name", "patient_last_name", "patient_dob"}
        readings = [
            PatientReading(
                value.name, value.value, _document_on(case, value.page, value.fax_id), value.page
            )
            for value in case.values
            if value.name in names
        ]
        on_file: tuple[str, str, str] | None = None
        if case.patient_id is not None:
            patient = await self.patients.get(case.tenant_id, case.patient_id)
            if patient is not None:
                details = patient.details
                on_file = (details.first_name, details.last_name, details.dob)
        return patient_mismatch(readings, on_file)

    async def _wrong_patient(self, case: Case) -> Case | None:
        """The wrong-patient hard stop, when the organization has it on: the order stops,
        escalated, until a person says the documents are for one patient (for exactly the
        differences shown) or closes it. Nothing is asked of the doctor meanwhile."""
        if not (await self.accuracy_settings(case.tenant_id)).wrong_patient_stop:
            return None
        problems = await self.patient_problems(case)
        if not problems or f"{PATIENT_CHECKED}{mismatch_key(problems)}" in case.marks:
            return None
        return await self._ask(
            case,
            "wrong_patient",
            "Escalated: the documents may be for different patients. "
            + " ".join(problems)
            + " Nothing is sent to the doctor or the patient until a person checks every page.",
            (SAME_PATIENT, CLOSE),
        )

    async def _keep_reason(self, case: Case, text: str, by: UUID) -> None:
        """A person's reason for an override, kept as a sealed note on the case."""
        now = self._now()
        await self._store.add_note(
            Note(
                id=new_id(),
                tenant_id=case.tenant_id,
                case_id=case.id,
                kind="",
                reason="",
                severity="",
                text=text[:4000],
                created_by=by,
                created_at=now,
                state="closed",
                closed_at=now,
                closed_by=by,
            )
        )

    def _held(self, case: Case, audience: str) -> tuple[str, ...]:
        """The deliveries to this audience that failed or have no report, not yet checked."""
        prefix = f"{HELD}{audience}:"
        return tuple(sorted(m.removeprefix(prefix) for m in case.marks if m.startswith(prefix)))

    async def _before_fax(
        self, case: Case, order: Order, lines: Sequence[RequestLine], fax_number: str
    ) -> Case | None:
        """The checks before a fax to a doctor, when the organization has them on: every
        line says exactly what is missing, and the number is the one on file for the
        doctor. A person may let it go anyway with a reason, for this attempt only."""
        if not (await self.accuracy_settings(case.tenant_id)).fax_checks:
            return None
        if f"{SEND_OVERRIDE}{case.attempts}" in case.marks:
            return None
        doctor = await self._directory_doctor(case, order)
        found = fax_check(
            [FaxLine(line.key, line.what, line.why) for line in lines],
            fax_number=fax_number,
            on_file_fax=doctor.fax if doctor is not None else "",
            doctor_known=doctor is not None,
        )
        if found.ok:
            return None
        return await self._ask(
            case,
            "send_check",
            "The request to the doctor was not faxed: " + " ".join(found.problems),
            (SEND_FIXED, SEND_ANYWAY, CLOSE),
        )

    async def _close_after_attempts(self, case: Case, attempts: int) -> Case:
        """The organization's policy after the last attempt with no reply: the order is
        closed, and can be reopened when the reply comes."""
        await self._say(
            case.tenant_id,
            case.id,
            case.owner,
            "info",
            f"No reply from the doctor after {attempts} attempts: the order is closed, as your "
            "policy says. Reopen it if the documents come.",
        )
        closed = replace(
            case,
            state="closed",
            reason=None,
            detail=f"Closed after {attempts} attempts with no reply (your policy).",
            wait_until=None,
            waiting_for="",
        )
        await self.order_closed(closed, "", by=None)
        return closed

    async def _channel_gate(
        self, case: Case, agent: IntakeAgent, effect: Effect, what: str
    ) -> Case | None:
        """The accuracy checks before a send Intake makes itself: a delivery that failed
        or has no report goes to a person first (`delivery_review`), and at Suggest a
        channel whose send permission is off waits for a person's approval (approved
        safety change 3). None when the send may go."""
        if effect not in ("doctor_request", "patient_message"):
            return None
        accuracy = await self.accuracy_settings(case.tenant_id)
        audience = "doctor" if effect == "doctor_request" else "patient"
        if accuracy.delivery_review and self._held(case, audience):
            return await self._ask(
                case,
                "delivery_failed",
                f"The last {'fax to the doctor' if audience == 'doctor' else 'patient message'}"
                " failed or has no delivery report. Check the number or address before the next "
                f"attempt: {what}.",
                (DELIVERY_CHECKED, CLOSE),
            )
        level = agent.settings.level(case.owner)
        channels: tuple[SendChannel, ...] = (
            ("doctor_fax",) if audience == "doctor" else ("patient_text", "patient_email")
        )
        if all(waits_for_person(level, channel, accuracy) for channel in channels):
            if f"{APPROVED}{case.stage}" in case.marks:
                return None
            return await self._ask(
                case,
                "approve_step",
                f"{what}. The send permission for this channel is off at Suggest, so a person "
                "approves each send.",
                (Choice("approve", "Approve"), BY_HAND, CLOSE),
            )
        return None

    # ---- entry points -------------------------------------------------------------

    async def receive(
        self,
        tenant_id: UUID,
        *,
        data: bytes,
        content_type: str,
        source: FaxSource,
        sender: str,
        subject: str = "",
        cover_note: str = "",
        rotate: bool = True,
    ) -> Fax:
        """Keep an incoming fax. Nothing is read yet. The subject and body of the email it
        came in are kept as its cover note. While automatic assignment runs, the fax is
        given to the next person on shift (not a file a person attached on an order)."""
        await self._agent(tenant_id)
        fax_id = new_id()
        key = f"intake/{tenant_id}/faxes/{fax_id}/document"
        await self._outside.files.put(key=key, data=data, content_type=content_type)
        fax = Fax(
            id=fax_id,
            tenant_id=tenant_id,
            source=source,
            sender=sender.strip()[:320],
            file_key=key,
            content_type=content_type,
            received_at=self._now(),
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            subject=" ".join(subject.split())[:300],
            cover_note=cover_note.strip()[:4000],
        )
        await self._store.add_fax(fax)
        await self._say(tenant_id, None, "document_sorter", "info", "A fax arrived.")
        self._tell(
            tenant_id,
            FAX_RECEIVED,
            record_type="intake_fax",
            record_id=fax.id,
            code=str(source),
            outcome="received",
            attributes={"size_kb": len(data) // 1024, "by_email": bool(subject or cover_note)},
        )
        if rotate and self.rotation is not None:
            person = await self.rotation.give_new(tenant_id, fax.id)
            if person is not None:
                fax = replace(fax, assigned_to=person)
                await self._store.save_fax(fax)
        return fax

    async def attach(
        self,
        tenant_id: UUID,
        target: Case,
        *,
        data: bytes,
        content_type: str,
        name: str,
        by: UUID,
    ) -> tuple[Fax, list[Case]]:
        """A file a person attached on an order: kept like a fax, sorted and read by the same
        sorter and readers, then filed on that order without matching, and the order checks
        its documents again. No case when the file could not be read (the fax says why)."""
        fax = await self.receive(
            tenant_id,
            data=data,
            content_type=content_type,
            source="upload",
            sender=name,
            rotate=False,
        )
        cases = await self.sort(tenant_id, fax.id, onto=target, by=by)
        done = [await self.advance(tenant_id, case.id) for case in cases]
        kept = await self._store.get_fax(tenant_id, fax.id)
        return (kept or fax), done

    async def start_typed(
        self, tenant_id: UUID, values: Mapping[str, str], *, by: UUID, sender: str = ""
    ) -> Case:
        """Open a case from fields a person typed in, with no document: a referral that came
        by phone, or a test. The fax row (source `typed`) holds a one-line note, never a
        patient's data, so it is clear no source document exists. The typed values are the
        person's, confirmed, so the case goes straight to the directory, patient, order,
        qualification and eligibility steps, the same ones a fax goes through. The caller
        advances the case. Nothing about the patient is logged."""
        await self._agent(tenant_id)
        now = self._now()
        fax_id = new_id()
        note = b"Typed in by staff. There is no source document."
        key = f"intake/{tenant_id}/faxes/{fax_id}/document"
        await self._outside.files.put(key=key, data=note, content_type="text/plain")
        fax = Fax(
            id=fax_id,
            tenant_id=tenant_id,
            source="typed",
            sender=" ".join(sender.split())[:320] or "Typed in by staff",
            file_key=key,
            content_type="text/plain",
            received_at=now,
            state="sorted",
            size_bytes=len(note),
            sha256=hashlib.sha256(note).hexdigest(),
        )
        case = Case(
            id=new_id(),
            tenant_id=tenant_id,
            fax_id=fax.id,
            number=await self._store.next_number(tenant_id, "IN"),
            part=1,
            kind="new_order",
            documents=(),
            stage="read",
            state="running",
            created_at=now,
            updated_at=now,
            steps=(StepConfidence("sort", "high", "Typed in by a person: no document to sort."),),
            marks=frozenset({"fields_confirmed", TYPED_CASE}),
        )
        case = self.with_values(case, values)  # refuses an unusable value before anything is kept
        await self._store.add_fax(fax)
        await self._store.add_case(case)
        await self._say(
            tenant_id,
            case.id,
            "document_sorter",
            "info",
            "A case was started from typed-in fields. There is no source document.",
        )
        self._tell(
            tenant_id,
            FAX_RECEIVED,
            record_type="intake_fax",
            record_id=fax.id,
            code="typed",
            outcome="received",
            attributes={"typed": True},
        )
        return case

    async def read_sample(
        self, tenant_id: UUID, *, data: bytes, content_type: str
    ) -> tuple[tuple[tuple[str, tuple[int, ...]], ...], tuple[tuple[str, str], ...]]:
        """Read a sample document as a fax is read, for a process test run: the same reader
        of words, page sorter and field readers. Nothing is kept: no file, fax, case,
        activity line or message. The kind of each page with its pages, and each value."""
        await self._agent(tenant_id)
        specs = specs_for(await self._store.rule_sets(tenant_id))
        # Nothing is written; the transaction ends before the reader and the model.
        await self._no_transaction()
        try:
            text = await asyncio.to_thread(
                _need(self._outside.words, "The document reader").read,
                data=data,
                content_type=content_type,
            )
            sorter = _need(self._outside.sorter, "The page sorter")
            sorted_pages = await asyncio.to_thread(sorter.sort, text=text, kinds=DOCUMENT_KINDS)
            reading = await asyncio.to_thread(
                read_text,
                text,
                data=data,
                content_type=content_type,
                first=_need(self._outside.first, "The first reader"),
                second=_need(self._outside.second, "The second reader"),
                specs=specs,
                second_reads_words=self._outside.second_reads_words,
            )
        except (OutsideSystemError, DocumentReadError) as error:
            raise ValidationError(f"the sample could not be read: {error}") from error
        kinds: dict[str, list[int]] = {}
        for page in sorted_pages:
            kinds.setdefault(page.kind, []).append(page.page)
        values = tuple(
            (field.name, value.value) for field in reading.fields for value in field.values
        )
        return tuple((kind, tuple(pages)) for kind, pages in kinds.items()), values

    async def agent_standing(self, tenant_id: UUID, agent_id: str) -> AgentStanding | None:
        """A browser agent's standing, as a process block sees it, for a test run. None:
        browser agents are not set up here. Nothing is run."""
        agents = self._outside.process_agents
        if agents is None:
            return None
        try:
            found = UUID(agent_id)
        except ValueError:
            return AgentStanding()
        return await agents.standing(tenant_id, found)

    def reminders_ahead(self, case: Case, settings: Settings) -> tuple[PlannedStep, ...]:
        """The faxes to the doctor still to go and the day a person is asked."""
        if not case.missing or case.state in ("done", "closed"):
            return ()
        return self._upcoming(case, settings)

    async def sort(
        self,
        tenant_id: UUID,
        fax_id: UUID,
        *,
        classified: Sequence[PageClass] = (),
        onto: Case | None = None,
        by: UUID | None = None,
    ) -> list[Case]:
        """Read the words of a fax, sort its pages, and open one case per patient. A page a
        person classified keeps that kind: the sorter does not change it. With `onto`, a
        person attached the file on that order: one case for the whole file, filed there."""
        agent = await self._agent(tenant_id)
        fax = await self._store.get_fax(tenant_id, fax_id)
        if fax is None:
            raise NotFoundError("fax not found")
        if fax.state in ("sorted", "copy"):
            # A fax set aside as a copy is sorted only after a person says it is not one.
            return []
        options = await self.intake_options(tenant_id)
        # The fax is kept before it is read: the reader and the model run with no
        # transaction open, and what they found is kept in a new, short one after.
        await self._no_transaction()
        read = await self._sort_outside(fax, options)
        if not await self._fax_unchanged(fax):
            # Read again or changed by someone else meanwhile: their result stands.
            return []
        if isinstance(read, str):
            failed = replace(fax, state="failed", problem=read[:500])
            await self._store.save_fax(failed)
            await self._say(tenant_id, None, "document_sorter", "flag", "A fax could not be read.")
            if onto is None:
                await self._unreadable(failed, read)
            return []
        text, native, cleanup, sorted_pages, crossed = read
        # The same words, as the fax document's search index (documents' content search).
        await self._store.index_fax_words(
            tenant_id,
            fax.id,
            fax.version,
            ["\n".join(line.text for line in page.lines) for page in text.pages],
        )
        fax = replace(
            fax,
            first_pages=first_pages_print([[line.text for line in p.lines] for p in text.pages]),
        )
        flags = await self._notice(fax, text, native=native, cleanup=cleanup)
        original = await self._near_copy(
            fax,
            len(text.pages),
            agent.settings,
            every_route=options.copies_every_route and onto is None,
        )
        if original is not None:
            await self._store.save_fax(
                replace(fax, state="copy", copy_of=original.id, page_count=len(text.pages))
            )
            await self._say(
                tenant_id,
                None,
                "document_sorter",
                "flag",
                "A fax was set aside: it looks like a copy of an earlier fax from the same "
                "sender. Nothing was dropped; say Not a copy to take it in.",
            )
            return []
        by_person = {item.page: item for item in classified}
        sorted_pages, doubts = _checked_sort(text, sorted_pages, crossed)
        sort_doubts = doubts
        identities = [
            _page_identity(page_content, next((p for p in sorted_pages if p.page == n), None))
            for n, page_content in enumerate(text.pages, start=1)
        ]
        kinds_by_page = {page.page: page.kind for page in sorted_pages}
        page_kinds = [
            by_person[n].kind if n in by_person else kinds_by_page.get(n, "other")
            for n in range(1, len(text.pages) + 1)
        ]
        people = split_by_identity(identities, page_kinds)
        doubts = (*doubts, *people.doubts)
        labels = [
            PageLabel(n, known, patient)
            for n, (kind, patient) in enumerate(zip(page_kinds, people.patients, strict=True), 1)
            for known in DOCUMENT_KINDS
            if known == kind
        ]
        parts = split(labels, len(text.pages))
        unsure = {page.page for page in sorted_pages if not page.sure} - by_person.keys()
        now = self._now()
        if onto is not None:
            return [await self._open_returned(fax, text, parts, onto, by_person, attached_by=by)]
        target = await self._returned_form(tenant_id, text)
        if target is not None:
            return [await self._open_returned(fax, text, parts, target, by_person)]
        whole = whole_fax_kind(page_kinds)
        if whole is not None:
            doubt = _inbox_doubt(whole, page_kinds, sorted_pages, crossed, sort_doubts, by_person)
            return [await self._open_inbox(fax, text, parts, whole, doubt, by_person, agent)]
        cases: list[Case] = []
        for part in parts:
            other = part.fax_kind == "other"
            mine = [page for document in part.documents for page in document.pages]
            fallback = sorted(page for page in mine if page in unsure)
            sorting = (
                StepConfidence(
                    "sort",
                    "medium",
                    f"Page{'s' if len(fallback) != 1 else ''} "
                    f"{', '.join(str(page) for page in fallback)} sorted by words in the body "
                    "only, not by the heading.",
                )
                if fallback
                else StepConfidence("sort", "high", "Every page was sorted by its heading.")
            )
            held = other or bool(doubts)
            case = Case(
                id=new_id(),
                tenant_id=tenant_id,
                fax_id=fax.id,
                number=await self._store.next_number(tenant_id, "IN"),
                part=part.patient,
                kind=part.fax_kind,
                documents=part.documents,
                # A fax code is not sure of stays at sorting for a person. Nothing is ever
                # closed as "not an order" without a person's name on it.
                stage="sort" if held else "read",
                state="running",
                created_at=now,
                updated_at=now,
                steps=(sorting,),
                classified=tuple(by_person[page] for page in mine if page in by_person),
                priority="urgent" if options.urgent_first and flags.urgent else "",
            )
            # Kept first: the "Needs you" line in the activity names the case, and the
            # database holds that line only for a case it has.
            await self._store.add_case(case)
            if other:
                case = await self._ask(
                    case.rated("sort", "low", "No page was recognised as part of an order."),
                    "unknown_fax",
                    "We could not tell what this fax is. Please look.",
                    UNKNOWN_CHOICES,
                )
            elif doubts:
                case = await self._ask(
                    case.rated("sort", "low", doubts[0]),
                    "check_sorting",
                    " ".join(doubts)[:1000]
                    + " Check the pages, then say the sorting is right, or fix it with the page"
                    " tools.",
                    (SORTING_RIGHT, CLOSE),
                )
            if other or doubts:
                await self._store.save_case(case)
            cases.append(case)
        await self._store.save_fax(replace(fax, state="sorted", page_count=len(text.pages)))
        if cases and options.receipt_confirmation:
            await self._draft_receipt(fax, flags, len(text.pages))
        count = sum(len(part.documents) for part in parts)
        await self._say(
            tenant_id,
            cases[0].id if cases else None,
            "document_sorter",
            "done",
            f"Fax sorted into {count} document{'s' if count != 1 else ''}"
            f"{f' for {len(parts)} patients' if len(parts) > 1 else ''}.",
        )
        return cases

    async def _sort_outside(
        self, fax: Fax, options: IntakeOptions
    ) -> tuple[DocumentText, bool, str, Sequence[SortedPage], Sequence[SortedPage] | None] | str:
        """The slow part of sorting, run with no transaction open: the fax's file, its
        words (the document reader), the page sorter and its cross-check, and the words
        kept beside the file. Nothing is written to the database here. The reading, or why
        it failed: an outside system's own words, or a plain line for anything else that
        stopped it (never the fax's words, never logged)."""
        try:
            data = await self._outside.files.get(key=fax.file_key)
            text, native, cleanup = await self._read_words(fax, data, options)
            sorter = _need(self._outside.sorter, "The page sorter")
            sorted_pages = await asyncio.to_thread(sorter.sort, text=text, kinds=DOCUMENT_KINDS)
            checker = self._outside.check_sorter
            crossed = (
                await asyncio.to_thread(checker.sort, text=text, kinds=DOCUMENT_KINDS)
                if checker is not None and checker is not sorter
                else None
            )
            await self._outside.files.put(
                key=f"{fax.file_key}.words.json",
                data=words_json(text),
                content_type="application/json",
            )
        except (OutsideSystemError, DocumentReadError) as error:
            return str(error)
        except Exception as error:
            # Anything else that stops the reading part way leaves the fax kept and raised
            # for a person ("Read it again"), never lost.
            _log.warning("intake.fax_read_failed", fax=str(fax.id), error=type(error).__name__)
            return "The reading stopped part way. Read it again."
        return text, native, cleanup, sorted_pages, crossed

    async def _read_words(
        self, fax: Fax, data: bytes, options: IntakeOptions
    ) -> tuple[DocumentText, bool, str]:
        """The words of a fax, with whether the PDF's own text was used and what the page
        clean-up did. The organization's options decide: a PDF's text layer stands in for
        the reader only when it is reliable on every page, and the clean-up reads a
        straightened copy (the file received is never changed)."""
        kind = fax.content_type.split(";")[0].strip().lower()
        if options.native_text and self.text_layer is not None and kind == "application/pdf":
            pages = await asyncio.to_thread(self.text_layer.pages, data, fax.content_type)
            reliable, _why = native_text_reliable(pages, len(pages))
            if reliable:
                return text_of_layer(pages), True, ""
        cleanup = ""
        if options.image_cleanup and self.cleaner is not None and kind.startswith("image/"):
            data, cleanup = await asyncio.to_thread(
                self.cleaner.clean, data=data, content_type=fax.content_type
            )
        text = await asyncio.to_thread(
            _need(self._outside.words, "The document reader").read,
            data=data,
            content_type=fax.content_type,
        )
        return text, False, cleanup

    async def _senders(self, tenant_id: UUID, sender: str) -> list[KnownSender]:
        """The directory's doctors and facilities whose fax or phone is the sender's number."""
        number = phone_digits(sender)
        if not number:
            return []
        try:
            people = await self.directory.people_like(tenant_id, npi="", phone=number, fax=number)
            places = await self.directory.places_like(tenant_id, npi="", name="", fax=number)
        except Exception:  # the directory never stops a fax from being read
            return []
        return [
            *(KnownSender(d.id, d.label, "doctor", d.fax, d.phone) for d in people if d.active),
            *(KnownSender(f.id, f.label, "facility", f.fax, f.phone) for f in places if f.active),
        ]

    async def _notice(
        self, fax: Fax, text: DocumentText, *, native: bool, cleanup: str
    ) -> DocumentFlags:
        """What is noticed on the fax as it is read: urgency, handwriting, its language,
        missing pages and who referred it. Kept beside the fax and said in the activity.
        A warning for a person: it stops nothing."""
        flags = read_flags(
            fax.id,
            [[(line.text, line.confidence) for line in page.lines] for page in text.pages],
            sender=fax.sender,
            directory=await self._senders(fax.tenant_id, fax.sender),
            native_text=native,
            cleanup=cleanup,
        )
        if self.flags is not None:
            await self.flags.save(fax.tenant_id, flags, at=self._now())
        for warning in flags.warnings():
            await self._say(fax.tenant_id, None, "document_sorter", "flag", warning[:300])
        return flags

    async def _unreadable(self, fax: Fax, problem: str) -> None:
        """A fax that could not be read is raised as a "Needs you" item: a person reads it
        again or closes it. Nothing about the fax is guessed."""
        now = self._now()
        case = Case(
            id=new_id(),
            tenant_id=fax.tenant_id,
            fax_id=fax.id,
            number=await self._store.next_number(fax.tenant_id, "IN"),
            part=1,
            kind="other",
            documents=(),
            stage="sort",
            state="running",
            created_at=now,
            updated_at=now,
            steps=(StepConfidence("sort", "low", "The fax could not be read."),),
        )
        await self._store.add_case(case)
        case = await self._ask(
            case,
            "unreadable_fax",
            "This fax could not be read. Look at it, fix the pages with the page tools if "
            "they need it, then say Read it again, or close it.",
            (READ_AGAIN, CLOSE),
        )
        await self._store.save_case(case)
        if self.flags is not None:
            await self.flags.save(
                fax.tenant_id,
                DocumentFlags(fax_id=fax.id, unreadable=problem[:300] or "the reader failed"),
                at=now,
            )

    async def _draft_receipt(self, fax: Fax, flags: DocumentFlags, pages: int) -> None:
        """A draft receipt confirmation to a referral's sender, for a person to send. Only
        to a sender in the directory with a fax number on file, and once per fax."""
        referral = flags.referral
        if self.receipts is None or referral is None or not referral.known:
            return
        if await self.receipts.for_fax(fax.tenant_id, fax.id) is not None:
            return
        found = await self._senders(fax.tenant_id, fax.sender)
        entry = next((item for item in found if item.id == referral.id), None)
        number = phone_digits(entry.fax) if entry is not None else ""
        if not number:
            return
        agent = await self._agent(fax.tenant_id)
        reference = receipt_reference()
        await self.receipts.add(
            Receipt(
                id=new_id(),
                tenant_id=fax.tenant_id,
                fax_id=fax.id,
                to_number=number,
                words=receipt_words(
                    agent.settings.practice_name,
                    _local_date(fax.received_at, agent.settings),
                    pages,
                    reference,
                ),
                reference=reference,
                created_at=self._now(),
                sender_label=referral.label,
            )
        )
        await self._say(
            fax.tenant_id,
            None,
            "document_sorter",
            "info",
            "A receipt confirmation to the sender is drafted. A person sends it.",
        )

    async def _registry_first(self, case: Case, order: Order) -> Case:
        """Before the doctor is asked for an NPI missing from the prescription: the NPI our
        directory keeps for the doctor, checked as active in the public registry under the
        same name. Found, a person confirms it instead of a request to the doctor. Only when
        the organization approved this for the doctor's NPI or switched it on for all."""
        run = case.checks_run
        item = next((i for i in run.rx.items if i.key == "npi"), None) if run else None
        case = replace(
            case, marks=frozenset(m for m in case.marks if not m.startswith(REGISTRY_NPI))
        )
        if item is None or item.status != "missing" or NPI_ASK_DOCTOR in case.marks:
            return case
        doctor = await self._directory_doctor(case, order)
        fax_number = case.value("physician_fax")
        if doctor is None and fax_number:
            # Found by the doctor's fax number and name, as the request would be sent.
            try:
                known = await self.directory.people_like(
                    case.tenant_id, npi="", phone="", fax=fax_number
                )
            except Exception:  # the directory not answering means the doctor is asked
                known = []
            # The prescription has no NPI, so the directory entry is the active doctor with
            # this name and fax number, whatever NPI the directory keeps for them.
            key = name_key(order.physician_name)
            same = [
                d
                for d in known
                if d.active and key and name_key(d.name) == key and d.fax == fax_number
            ]
            doctor = same[0] if len(same) == 1 else None
        candidate = doctor.npi.strip() if doctor is not None and npi_valid(doctor.npi) else ""
        if not candidate:
            return case
        options = await self.intake_options(case.tenant_id)
        approved = options.registry_before_doctor or (
            self.npi_rules is not None
            and await self.npi_rules.registry_first(case.tenant_id, candidate)
        )
        registry = self._outside.npi_registry
        if not approved or registry is None:
            return case
        try:
            record = await asyncio.to_thread(registry.lookup, candidate)
        except Exception:  # the registry not answering means the doctor is asked, as before
            return case
        physician = order.physician_name or case.value("physician_name")
        if not (record.found and record.active) or not registry_name_agrees(
            physician, record.last_name, record.organization
        ):
            await self._say(
                case.tenant_id,
                case.id,
                case.owner,
                "info",
                "The NPI was looked up before asking the doctor, but the registry did not "
                "confirm it for this doctor.",
            )
            return case
        await self._say(
            case.tenant_id,
            case.id,
            case.owner,
            "info",
            f"NPI {candidate} for the doctor is in our directory and active in the NPI "
            "registry: a person confirms it instead of asking the doctor.",
        )
        return replace(case, marks=case.marks | {f"{REGISTRY_NPI}{candidate}"})

    async def _without_payer_rule(
        self, case: Case, order: Order, result: Qualification, rule_sets: Sequence[RuleSet]
    ) -> tuple[str, ...]:
        """The products no rule the organization approved covers for the order's payer,
        when the organization switched that stop on; empty otherwise or once a person
        qualified the order."""
        if not case.payer_id:
            return ()
        if not (await self.intake_options(case.tenant_id)).no_rule_stop:
            return ()
        payer = await self._payer(case)
        by_id = {rule_set.id: rule_set for rule_set in rule_sets}
        applied = [
            AppliedRule(
                tree.hcpcs,
                tree.source,
                by_id[tree.rule_set_id].payer_id if tree.rule_set_id in by_id else "",
            )
            for tree in result.trees
        ]
        return without_payer_rule(
            [item.hcpcs for item in order.items],
            applied,
            case.payer_id,
            payer is not None and payer.medicare,
        )

    async def _returned_form(self, tenant_id: UUID, text: DocumentText) -> Case | None:
        """The open order whose order status form came back on this fax: by the barcode
        first, then by the reference printed on the page. None when there is no reference,
        or it is unknown, or its order is closed or finished."""
        lines = (line.text for page in text.pages for line in page.lines)
        for reference in find_references(text.barcodes, lines):
            case = await self._store.case_by_reference(tenant_id, reference)
            if case is not None and case.state not in ("done", "closed") and case.order_id:
                return case
        return None

    async def _open_returned(
        self,
        fax: Fax,
        text: DocumentText,
        parts: Sequence[PatientPart],
        target: Case,
        by_person: Mapping[int, PageClass],
        *,
        attached_by: UUID | None = None,
    ) -> Case:
        """One case for the whole returned fax. It is read, then filed on the order the
        reference names, without looking for the patient. With `attached_by`, a person
        attached the file on the order: it is filed there the same way."""
        now = self._now()
        documents = tuple(document for part in parts for document in part.documents)
        pages = [page for document in documents for page in document.pages]
        attached = attached_by is not None
        marks = (
            frozenset({f"{ATTACHED}{target.id}", f"{ATTACHED_BY}{attached_by}"})
            if attached
            else frozenset({f"{RETURNED}{target.id}"})
        )
        sorted_by = (
            "A person attached this file on the order."
            if attached
            else "The reference on the returned form names its order."
        )
        case = Case(
            id=new_id(),
            tenant_id=fax.tenant_id,
            fax_id=fax.id,
            number=await self._store.next_number(fax.tenant_id, "IN"),
            part=1,
            kind="new_order",
            documents=documents,
            stage="read",
            state="running",
            created_at=now,
            updated_at=now,
            marks=marks,
            steps=(StepConfidence("sort", "confirmed" if attached else "high", sorted_by),),
            classified=tuple(by_person[page] for page in pages if page in by_person),
        )
        await self._store.add_case(case)
        await self._store.save_fax(replace(fax, state="sorted", page_count=len(text.pages)))
        if not attached:
            await self._say(
                fax.tenant_id,
                target.id,
                "document_sorter",
                "done",
                "A returned order status form arrived. Its reference names this order.",
            )
        return case

    # ---- the inbox: documents that are not orders ------------------------------------

    async def _near_copy(
        self, fax: Fax, page_count: int, settings: Settings, *, every_route: bool = False
    ) -> Fax | None:
        """The earlier fax this one looks like a copy of: the same sender, the same number
        of pages and the same words on its first pages, received within the client's days.
        Only faxes that came by email are checked, unless the organization switched on
        checking every route (`every_route`: a fax vendor, an upload, a portal), and never
        one a person cleared."""
        if (fax.source != "email" and not every_route) or fax.copy_cleared or not fax.first_pages:
            return None
        if not fax.sender.strip():
            return None
        since = fax.received_at - timedelta(days=settings.copy_days)
        for earlier in await self._store.near_copies(
            fax.tenant_id,
            sender=fax.sender,
            first_pages=fax.first_pages,
            since=since,
            exclude=fax.id,
        ):
            if earlier.page_count != page_count or earlier.received_at > fax.received_at:
                continue
            if earlier.state == "merged":
                continue
            if earlier.copy_of is not None:
                first = await self._store.get_fax(fax.tenant_id, earlier.copy_of)
                if first is not None:
                    return first
            return earlier
        return None

    async def _open_inbox(
        self,
        fax: Fax,
        text: DocumentText,
        parts: Sequence[PatientPart],
        kind: InboxKind | Literal["mixed"],
        doubt: str,
        by_person: Mapping[int, PageClass],
        agent: IntakeAgent,
    ) -> Case:
        """One case for the whole fax, which is not an order. When code is sure of its kind
        it goes to that kind's queue, or is set aside as junk; otherwise a person says what
        it is. Nothing is read from it and nothing is sent."""
        now = self._now()
        documents = tuple(document for part in parts for document in part.documents)
        pages = [page for document in documents for page in document.pages]
        proposed: FaxKind = "other" if kind == "mixed" else kind
        label = INBOX_LABEL[proposed].lower()
        case = Case(
            id=new_id(),
            tenant_id=fax.tenant_id,
            fax_id=fax.id,
            number=await self._store.next_number(fax.tenant_id, "IN"),
            part=1,
            kind=proposed,
            documents=documents,
            stage="sort",
            state="running",
            created_at=now,
            updated_at=now,
            steps=(
                StepConfidence(
                    "sort",
                    "low" if doubt else "high",
                    doubt or f"Sorted as {label} by the words on its pages.",
                ),
            ),
            classified=tuple(by_person[page] for page in pages if page in by_person),
        )
        # Kept first: the activity line of a "Needs you" item names the case.
        await self._store.add_case(case)
        if doubt:
            case = await self._ask(
                case,
                "unknown_fax",
                (f"This may be: {label}. {doubt} Please say what it is.")[:1000],
                UNKNOWN_CHOICES,
            )
            said = f"A fax that may not be an order arrived ({label}). A person is asked."
        elif proposed == "marketing_junk":
            case = self._junk(case, "Set aside as junk by the sorter. Kept; it can be taken back.")
            said = "A fax was set aside as junk. It is kept and can be taken back."
        else:
            case = await self._route_document(case, agent.settings)
            said = f"A fax that is not an order arrived: {label}. It went to its queue."
        await self._store.save_case(case)
        await self._store.save_fax(replace(fax, state="sorted", page_count=len(text.pages)))
        await self._say(
            fax.tenant_id, case.id, "document_sorter", "flag" if doubt else "done", said
        )
        return case

    def _junk(self, case: Case, detail: str) -> Case:
        """Set aside as junk: closed and kept, with a mark so it can be taken back."""
        return replace(
            case,
            state="closed",
            reason=None,
            detail=detail,
            marks=case.marks | {SET_ASIDE_JUNK},
            updated_at=self._now(),
        )

    async def _route_document(self, case: Case, settings: Settings) -> Case:
        """An item in the kind's queue, given to the queue's owner when it has one."""
        queue = queue_for(settings.inbox_queues, case.kind)
        if queue is None:
            raise ValidationError("this kind of document has no queue")
        return await self._ask(
            case,
            "inbox_document",
            f"{INBOX_LABEL[case.kind]}. Sent to {queue.name}. Handle it, file it on a patient "
            "or an order, or set it aside as junk.",
            DOCUMENT_CHOICES,
            assigned_to=queue.owner,
        )

    async def _named_document(self, case: Case, chosen: str) -> Case:
        """A person said what a fax is: one of the inbox kinds."""
        kind = inbox_kind(chosen)
        if kind is None:
            raise ValidationError("that is not a kind of document")
        case = replace(case, kind=kind).rated(
            "sort", "confirmed", f"A person said this fax is: {INBOX_LABEL[kind].lower()}."
        )
        if kind == "marketing_junk":
            return self._junk(case, "A person set this fax aside as junk. It can be taken back.")
        agent = await self._agent(case.tenant_id)
        return await self._route_document(
            replace(case, state="running", reason=None, detail=""), agent.settings
        )

    async def _settle_document(self, case: Case, action: str, values: Mapping[str, str]) -> Case:
        """A person handled a document from a queue: filed it, finished it, or set it aside.
        "It is an order after all" is settled by the caller."""
        if action == JUNK.key:
            return self._junk(
                case, "A person set this document aside as junk. It can be taken back."
            )
        if action == DOCUMENT_DONE.key:
            return replace(
                case,
                state="closed",
                reason=None,
                detail="Handled by a person.",
                marks=case.marks | {INBOX_DONE},
            )
        if action != FILE_DOCUMENT.key:
            raise ValidationError("that choice is not offered for this item")
        order_id = values.get("order_id", "").strip()
        if order_id:
            return await self._file(case, _uuid(order_id), by_person=True)
        patient_id = values.get("patient_id", "").strip()
        if not patient_id:
            raise ValidationError("choose the patient or the order to file this on")
        patient = await self.patients.get(case.tenant_id, _uuid(patient_id))
        if patient is None:
            raise ValidationError("that patient is not on file")
        return replace(
            case,
            state="closed",
            reason=None,
            patient_id=patient.id,
            detail="A person filed this document on the patient's record.",
            marks=case.marks | {FILED_ON_PATIENT},
        ).rated("sort", "confirmed", "A person filed this document on a patient.")

    async def restore_document(self, tenant_id: UUID, case_id: UUID) -> Case:
        """Take a fax back from junk. Nothing was deleted: a person says again what it is."""
        case = await self._store.lock_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        if case.state != "closed" or SET_ASIDE_JUNK not in case.marks:
            raise ConflictError("only a fax set aside as junk can be taken back")
        case = replace(
            case, marks=case.marks - {SET_ASIDE_JUNK}, stage="sort", state="running", reason=None
        ).rated("sort", "low", "Taken back from junk by a person.")
        case = await self._ask(
            case,
            "unknown_fax",
            "This fax was taken back from junk. Please say what it is.",
            UNKNOWN_CHOICES,
        )
        await self._store.save_case(case)
        await self._say(
            tenant_id, case.id, "document_sorter", "info", "A person took a fax back from junk."
        )
        return case

    async def release_copy(self, tenant_id: UUID, fax_id: UUID) -> list[Case]:
        """A person said a fax set aside as a copy is not one: it is sorted now, and never
        checked for a copy again."""
        fax = await self._store.get_fax(tenant_id, fax_id)
        if fax is None:
            raise NotFoundError("fax not found")
        if fax.state != "copy":
            raise ConflictError("this fax is not set aside as a copy")
        await self._store.save_fax(replace(fax, state="received", copy_cleared=True))
        await self._say(
            tenant_id, None, "document_sorter", "info", "A person said a fax is not a copy."
        )
        return await self.sort(tenant_id, fax_id)

    async def advance(
        self, tenant_id: UUID, case_id: UUID, *, checkpoint: Checkpoint | None = None
    ) -> Case:
        """Run a case until it needs a person, has to wait, or is finished. On the
        background pass each finished step is kept at once, so a later step that fails
        never takes back a message an earlier step sent."""
        agent = await self._agent(tenant_id)
        case = await self._case(tenant_id, case_id)
        for _ in range(2 * len(STAGES) + 2):
            if case.state != "running":
                break
            try:
                # The client's process decides the order, the levels and the timings the
                # step runs with, and what happens on entering and finishing it.
                plan = await self.processes.plan(case, agent)
                case = await self._follow(case, plan)
                if case.entered != case.stage:
                    case = await self._enter(case, plan, agent)
                    if case.state != "running" or case.entered != case.stage:
                        await self._store.save_case(case)
                        if checkpoint is not None:
                            await checkpoint.keep()
                        continue
                    if plan.applied is not None:
                        # A rule on entering may have set this step's level.
                        plan = await self.processes.plan(case, agent)
                here = plan.agent
                before = case.stage
                if f"by_hand:{case.stage}" in case.marks:
                    case = await self._next(
                        case.rated(case.stage, "confirmed", BY_A_PERSON), here, ""
                    )
                else:
                    case = await self._steps[case.stage](case, here)
                if case.stage != before:
                    case = await self._finished(case, plan, before)
                stop = plan.agent.settings.stop()
                if stop is not None and case.stage == "done" and case.state == "done":
                    # GF15: the AI's part ends here; the person's task comes after it.
                    case = await self._at_endpoint(case, plan.agent, before)
            except _ReadTaken as taken:
                # Moved on by someone else while its fax was read: left as they left it.
                return taken.case
            except NotConnected as error:
                case = await self._ask(case, "not_connected", str(error), (RETRY, BY_HAND, CLOSE))
            except DeliveryUnknown as error:
                # The item naming the send is open: the order waits for a person's answer.
                case = await self._ask(
                    case, "delivery_unknown", str(error), (DELIVERED, SEND_AGAIN, CLOSE)
                )
            except (OutsideSystemError, DocumentReadError) as error:
                case = await self._retry_later(case, str(error))
            await self._store.save_case(case)
            if checkpoint is not None:
                await checkpoint.keep()
        return case

    async def run_due(self, tenant_id: UUID, *, checkpoint: Checkpoint | None = None) -> int:
        """Advance every case that is running or whose wait has run out. With a checkpoint
        each case is its own unit: one that fails is taken back and logged, the others go
        on."""
        if await self._store.agent(tenant_id) is None:
            return 0
        done = 0
        for case in await self._store.due_cases(tenant_id, self._now()):

            async def step(case: Case = case) -> bool:
                if case.state == "done":
                    await self._follow_up(case)
                else:
                    if case.state == "waiting":
                        await self._store.save_case(
                            replace(case, state="running", updated_at=self._now())
                        )
                    await self.advance(tenant_id, case.id, checkpoint=checkpoint)
                await self._failures_cleared(tenant_id, case.id)
                return True

            went = await isolated(checkpoint, "case", case.id, step)
            if went is None and checkpoint is not None:
                # Taken back: count the failure, so a case that keeps failing waits longer
                # each time and then goes to a person, and never blocks newer cases.
                await self._step_failed(tenant_id, case.id)
                await checkpoint.keep()
            done += 1
        await self.deliver_due(tenant_id, checkpoint=checkpoint)
        return done

    async def _failures_cleared(self, tenant_id: UUID, case_id: UUID) -> None:
        """After a pass that went through: the count of failures starts again."""
        found = await self._store.get_case(tenant_id, case_id)
        if found is not None and any(mark.startswith(FAILING) for mark in found.marks):
            await self._store.save_case(
                replace(found, marks=frozenset(m for m in found.marks if not m.startswith(FAILING)))
            )

    async def _step_failed(self, tenant_id: UUID, case_id: UUID) -> None:
        """A case whose step failed on the background pass. It is tried again after a
        growing gap; after `STEP_FAILURES_CAP` failures it goes to a person and leaves the
        due queue. Only the error's type is logged, never its words."""
        try:
            case = await self._store.get_case(tenant_id, case_id)
            if case is None:
                return
            count = _failures(case) + 1
            marks = frozenset(m for m in case.marks if not m.startswith(FAILING))
            marks = marks | {f"{FAILING}{count}"}
            now = self._now()
            if count < STEP_FAILURES_CAP:
                gap = STEP_FAILURE_GAPS[min(count, len(STEP_FAILURE_GAPS)) - 1]
                waits = case.state == "done"
                await self._store.save_case(
                    replace(
                        case,
                        marks=marks,
                        state=case.state if waits else "waiting",
                        wait_until=now + gap,
                        updated_at=now,
                    )
                )
                return
            detail = (
                f"This order's step failed {count} times in a row on the background pass. "
                "It is left out of the pass until a person looks."
            )
            if case.state == "done":
                # A follow-up that keeps failing: the order stays done, only the follow-up
                # stops, and a person sees why.
                await self._raise_seen(replace(case, marks=marks), "step_keeps_failing", detail)
                await self._store.save_case(
                    replace(case, marks=marks, wait_until=None, updated_at=now)
                )
                return
            asked = await self._ask(
                replace(case, marks=marks, wait_until=None),
                "step_keeps_failing",
                detail,
                (RETRY, BY_HAND, CLOSE),
            )
            await self._store.save_case(asked)
        except Exception as error:
            _log.warning("intake.failure_not_counted", id=str(case_id), error=type(error).__name__)

    async def event(self, tenant_id: UUID, case_id: UUID, kind: str) -> Case:
        """Something happened outside the engine: the patient registered, the setup is done,
        the patient asked for a setup time."""
        if kind not in ("registered", "setup_done", "appointment_requested"):
            raise ValidationError("unknown event")
        case = await self._case(tenant_id, case_id)
        if case.state in ("done", "closed"):
            return case
        if kind == "appointment_requested":
            return await self._time_requested(case)
        case = replace(case, marks=case.marks | {kind}, updated_at=self._now())
        waiting_here = case.state == "waiting" and case.waiting_for in ("patient", "setup")
        if waiting_here:
            case = replace(case, state="running")
        await self._store.save_case(case)
        return await self.advance(tenant_id, case_id) if waiting_here else case

    async def monitor(self, tenant_id: UUID) -> int:
        """Flag authorizations that are about to run out."""
        before = (self._now() + timedelta(days=EXPIRY_WARNING_DAYS)).date().isoformat()
        orders = await self._store.expiring_orders(tenant_id, before)
        for order in orders:
            await self._store.save_order(replace(order, expiry_alerted=True))
            case = await self._store.case_for_order(tenant_id, order.id)
            await self._say(
                tenant_id,
                case.id if case else None,
                "prior_auth_assistant",
                "flag",
                f"The authorization for order {order.number} runs out on "
                f"{order.authorization_expires}. Ask for a renewal.",
            )
        return len(orders)

    # ---- a person's decision ------------------------------------------------------

    async def resolve(
        self, tenant_id: UUID, item_id: UUID, resolution: Resolution, *, by: UUID
    ) -> Case:
        found = await self._store.get_item(tenant_id, item_id)
        if found is None:
            raise NotFoundError("item not found")
        # Two people answering for one order are handled one after the other: the second
        # waits for the first, then reads the item again and finds it settled.
        locked = await self._store.lock_case(tenant_id, found.case_id)
        if locked is None:
            raise NotFoundError("case not found")
        item = await self._store.get_item(tenant_id, item_id) or found
        if item.state != "open":
            raise ConflictError("this item was already settled")
        offered = {choice.key for choice in item.choices}
        if item.reason == "confirm_field":
            # Typed values are the answer only to "confirm the fields".
            offered.add("values")
        if resolution.action not in offered:
            raise ValidationError("that choice is not offered for this item")
        case = locked
        purpose = purpose_of_choice(resolution.action)
        if purpose is not None:
            # A Voice AI call: the item stays open until the call's result is applied.
            if self.calls is None:
                raise ValidationError("Voice AI calls are not set up here")
            await self.calls.chosen(case, purpose, by=by)
            return case
        if resolution.action == NEW_CARD.key:
            # The item stays open: the patient has not answered yet.
            return await self._ask_for_card(case, item)
        if item.reason in SIDE_ANSWERS and not (
            case.state == "needs_person" and case.reason == item.reason
        ):
            # Raised beside the order's own work (a send a person started, a courtesy
            # message): the answer is kept, and the order is not moved.
            case = await self._side_answer(case, item, resolution, by=by)
            now = self._now()
            await self._store.save_item(
                replace(
                    item,
                    state="resolved",
                    resolved_at=now,
                    resolved_by=by,
                    resolution=resolution.action,
                )
            )
            case = replace(case, updated_at=now)
            await self._store.save_case(case)
            await self._say(
                tenant_id,
                case.id,
                item.sub,
                "info",
                f"A person settled: {REASON_LABEL[item.reason]}.",
            )
            return case
        if item.reason in BLOCKING_NOT:
            # A task or a time limit the client's process raised for a person to see: the
            # order went on meanwhile, so settling it moves nothing. Acknowledging filed
            # documents ends the order's "Docs filed" status once no other alert is open.
            if item.reason == "endpoint_task" and case.endpoint is not None:
                # GF15: the person did the task after the endpoint; the case shows it.
                case = replace(
                    case,
                    endpoint=replace(case.endpoint, task_done_at=self._now(), task_done_by=by),
                )
                await self._store.save_case(case)
            if item.reason == "docs_filed" and not [
                other
                for other in await self._store.items(tenant_id, case_id=case.id)
                if other.reason == "docs_filed" and other.state == "open" and other.id != item.id
            ]:
                case = replace(case, marks=case.marks - {DOCS_FILED_MARK})
                await self._store.save_case(case)
            await self._store.save_item(
                replace(
                    item,
                    state="resolved",
                    resolved_at=self._now(),
                    resolved_by=by,
                    resolution=resolution.action,
                )
            )
            await self._say(
                tenant_id,
                case.id,
                item.sub,
                "info",
                f"A person settled: {REASON_LABEL[item.reason]}.",
            )
            return case
        if await self._raised_ahead(case, item):
            decided = await self._resolve_ahead(case, item, resolution, by=by)
            if decided.state == "closed":
                await self.order_closed(decided, resolution.note, by=by)
            return decided
        before = case
        case = await self._decide(case, item, resolution, by=by)
        await self._learn(before, case, item, by)
        if case.state == "closed" and resolution.action == CLOSE.key:
            await self.order_closed(case, resolution.note, by=by)
        now = self._now()
        await self._store.save_item(
            replace(
                item,
                state="resolved",
                resolved_at=now,
                resolved_by=by,
                resolution=resolution.action,
            )
        )
        await self._store.save_case(replace(case, updated_at=now))
        await self._say(
            tenant_id, case.id, item.sub, "info", f"A person settled: {REASON_LABEL[item.reason]}."
        )
        return await self.advance(tenant_id, case.id)

    async def _side_answer(
        self, case: Case, item: NeedsYou, resolution: Resolution, *, by: UUID
    ) -> Case:
        """What a person said about a fax number or a send whose delivery is unknown, kept
        on the case and on the record of the send."""
        if item.reason == "confirm_fax_number":
            return self._fax_answer(case, resolution)
        if item.reason == "delivery_failed":
            # Checked: the next attempt may go. The deliveries stay seen, not raised again.
            return replace(case, marks=frozenset(m for m in case.marks if not m.startswith(HELD)))
        keys = {key for choice in item.choices for key in choice.seen}
        arrived = resolution.action == DELIVERED.key
        for key in sorted(keys):
            earlier = await self._store.get_action(case.tenant_id, key)
            if earlier is None or earlier.state != "started":
                continue
            await self._record(
                case,
                key,
                earlier.kind,
                "confirmed" if arrived else "failed",
                reference=earlier.reference or "confirmed-by-a-person",
                problem="" if arrived else "A person said it did not arrive.",
            )
        return case

    async def _raised_ahead(self, case: Case, item: NeedsYou) -> bool:
        """Whether the item was raised by a check run ahead, for a stage the case has not
        reached yet in the order it runs in."""
        if item.stage not in AHEAD_STAGES or case.state == "closed":
            return False
        plan = await self.processes.plan(case, await self._agent(case.tenant_id))
        settings = plan.agent.settings
        return position(case.stage, settings) < position(item.stage, settings)

    async def _resolve_ahead(
        self, case: Case, item: NeedsYou, resolution: Resolution, *, by: UUID
    ) -> Case:
        """Settle an item raised ahead. The answer is kept for its stage, and the case stays
        where it is: still waiting for the doctor's documents."""
        decided = await self._decide(replace(case, stage=item.stage), item, resolution, by=by)
        if decided.state == "closed":
            case = replace(case, state="closed", reason=None, detail=decided.detail)
        else:
            case = replace(
                case,
                marks=decided.marks,
                steps=decided.steps,
                coverage=decided.coverage,
                payer_id=decided.payer_id,
                share_cents=decided.share_cents,
            )
        now = self._now()
        await self._store.save_item(
            replace(
                item,
                state="resolved",
                resolved_at=now,
                resolved_by=by,
                resolution=resolution.action,
            )
        )
        case = replace(case, updated_at=now)
        await self._say(
            case.tenant_id,
            case.id,
            item.sub,
            "info",
            f"A person settled: {REASON_LABEL[item.reason]}.",
        )
        again = resolution.action in (RETRY.key, CHOOSE_PAYER.key)
        if item.stage == "eligibility" and again and case.state != "closed":
            # Run the check again now, still ahead of its turn.
            agent = await self._agent(case.tenant_id)
            case, ran = await self._ahead_eligibility(
                replace(case, ahead=tuple(c for c in case.ahead if c.stage != "eligibility")),
                agent,
            )
            if ran:
                await self._say(
                    case.tenant_id,
                    case.id,
                    "eligibility_checker",
                    "done",
                    f"{AHEAD_SAID}: eligibility.",
                )
        await self._store.save_case(case)
        return case

    async def _ask_for_card(self, case: Case, item: NeedsYou) -> Case:
        """Ask the patient for a new insurance card, by text or email, only with consent. The
        message names no insurer, product or condition. The item stays open."""
        agent = await self._agent(case.tenant_id)
        if may(agent.settings.level("eligibility_checker"), "patient_message") == "stop":
            raise ValidationError(
                "Eligibility Checker is at Shadow, so it sends no messages. "
                "Ask the patient yourself."
            )
        consent = await self.patients.consent(case.tenant_id, self._patient_id(case))
        if not consent.channels():
            raise ValidationError(
                "There is no recorded consent to text or email this patient. "
                "Call the patient instead."
            )
        if not self._messaging.connected():
            raise ValidationError("Patient messaging is not connected yet.")
        # One request per item. A second ask says so plainly, instead of claiming a send
        # that its key would skip. One that failed or waits for the contact hours is not
        # a send yet, and goes on as before.
        key = f"insurance_card:{item.id}"
        earlier = await self._store.messages(case.tenant_id, case.id)
        if any(m.key.startswith(key) and m.status in ASKED for m in earlier):
            raise ConflictError(
                "The patient was already asked for a new insurance card. Call the patient, "
                "or wait for the photo."
            )
        try:
            sent = await self._send_patient(
                case, agent, "new_insurance_card", consent, key=key, by_person=True
            )
        except OutsideSystemError as error:
            raise ValidationError(f"The message was not sent: {error}") from error
        await self._say(
            case.tenant_id,
            case.id,
            "eligibility_checker",
            "done",
            self._sent_words(sent, agent.settings, "Asked the patient for a new insurance card."),
        )
        return case

    async def mark_requirement(
        self,
        tenant_id: UUID,
        case_id: UUID,
        requirement: str,
        passed: bool | None,
        note: str = "",
        *,
        by: UUID,
    ) -> Case:
        """A person marks a qualification requirement as met or not met, with a short
        reason, or clears the mark (`passed` None). Intake never overwrites a mark; every
        qualification after it uses it."""
        case = await self._case(tenant_id, case_id)
        if case.state in ("done", "closed"):
            raise ConflictError("this order is finished or closed")
        check = next((c for c in case.checks if c.id == requirement), None)
        if check is None:
            raise ValidationError("that requirement is not checked on this order")
        kept = tuple(mark for mark in case.rule_marks if mark.requirement != requirement)
        if passed is None:
            if len(kept) == len(case.rule_marks):
                return case
            case = replace(case, rule_marks=kept)
            said = f'A person cleared the mark on "{check.label}". Intake\'s own result counts.'
        else:
            mark = RuleMark(requirement, passed, clean_note(note), by, self._now())
            case = replace(case, rule_marks=(*kept, mark))
            said = f'A person marked "{check.label}" as {"met" if passed else "not met"}.'
        await self._say(tenant_id, case.id, "qualification_checker", "info", said)
        return await self._check_again(replace(case, updated_at=self._now()))

    async def reclassify(
        self,
        tenant_id: UUID,
        case_id: UUID,
        page: int,
        kind: str,
        *,
        by: UUID,
        fax_id: UUID | None = None,
    ) -> Case:
        """A person says what document a page is. The sorter never changes it after this,
        and the order checks its documents again. `fax_id` names a fax filed on the order
        later; None (or the order's own fax) is the order's own fax."""
        case = await self._case(tenant_id, case_id)
        if case.state == "closed":
            raise ConflictError("this order is closed")
        kinds: dict[str, DocumentKind] = {str(known): known for known in DOCUMENT_KINDS}
        chosen = kinds.get(kind)
        if chosen is None:
            raise ValidationError("choose a document type from the list")
        later = fax_id if fax_id is not None and fax_id != case.fax_id else None
        documents = relabel(case.documents, page, chosen, later)
        now = self._now()
        case = replace(
            case,
            documents=documents,
            # The sorter keeps a person's choice on the order's own fax when it sorts again.
            classified=case.classified
            if later is not None
            else (
                *(item for item in case.classified if item.page != page),
                PageClass(page, chosen, by, now),
            ),
            updated_at=now,
        )
        where = f"page {page} of a later fax" if later is not None else f"page {page}"
        await self._say(
            tenant_id,
            case.id,
            "document_sorter",
            "info",
            f"A person classified {where} as {DOCUMENT_LABEL[chosen].lower()}.",
        )
        return await self._check_again(case)

    async def documents_changed(self, case: Case) -> Case:
        """A document was added to an order from outside a fax, such as the patient's photo
        of the insurance card. The order checks its documents again."""
        return await self._check_again(case)

    async def _qualification(self, case: Case) -> Qualification:
        """Qualification as it would come out now, changing nothing."""
        order = await self._order_of(case)
        rule_sets = await self._store.rule_sets(case.tenant_id)
        return qualify(
            order.items,
            case.payer_id,
            facts_of(case),
            rule_sets,
            case.marked,
            _order_type(order),
            plan_id=case.value("plan_number"),
            known=await self._known(case, order, rule_sets),
        )

    # ---- the fixed checks beside the rule sets (Rx validity, the matrix) -----------

    async def _enrollment(self, npi: str, medicare: bool) -> Enrollment:
        """Ask the public NPI sources about the ordering practitioner. Only the NPI goes
        out; nothing about the patient. A source not set, or one that fails, leaves its
        part not checked."""
        enrolled: bool | None = None
        problem = ""
        found: Enrollment = Enrollment(medicare)
        if not npi_valid(npi):
            return found
        enrollment = self._outside.enrollment
        if medicare:
            if enrollment is None:
                problem = "no Order and Referring file is set."
            else:
                try:
                    answer = await asyncio.to_thread(enrollment.ordering, npi)
                    enrolled = answer.enrolled
                except OutsideSystemError as error:
                    problem = f"the Order and Referring file could not be read ({error})."
        registry = self._outside.npi_registry
        registry_found: bool | None = None
        active, name, individual = True, "", True
        if registry is not None:
            try:
                record = await asyncio.to_thread(registry.lookup, npi)
                registry_found, active = record.found, record.active
                individual = record.individual
                name = record.last_name if record.individual else record.organization
            except OutsideSystemError:
                registry_found = None
        return Enrollment(
            medicare=medicare,
            enrolled=enrolled,
            enrollment_problem=problem,
            registry_found=registry_found,
            registry_active=active,
            registry_name=name if individual else "",
            registry_individual=individual,
        )

    async def _rx(self, case: Case, order: Order) -> RxResult:
        """The Rx validity checklist for the order as it is now. Code decides every item."""
        values: dict[str, Seen] = {}
        codes: dict[str, Seen] = {}
        for item in case.values:
            seen = Seen(
                item.value,
                item.quote,
                item.page,
                case.level(item.name) or item.confidence,
                item.fax_id,
            )
            values.setdefault(item.name, seen)
            if item.name == "hcpcs_codes":
                codes.setdefault(item.value, seen)
        on_file: tuple[str, str, str] | None = None
        if case.patient_id is not None:
            patient = await self.patients.get(case.tenant_id, case.patient_id)
            if patient is not None:
                details = patient.details
                on_file = (details.first_name, details.last_name, details.dob)
        payer = next(
            (p for p in await self.payers.all(case.tenant_id) if p.payer_id == case.payer_id),
            None,
        )
        npi = case.value("physician_npi") or order.physician_npi
        physician = case.value("physician_name") or order.physician_name
        result = check_rx(
            values,
            items=[(item.hcpcs, item.units) for item in order.items],
            codes_read=codes,
            on_file=on_file,
            physician=physician,
            enrollment=await self._enrollment(npi, payer is not None and payer.medicare),
            length_on_order=order.extras.length_of_need,
            npi_known=await self._npi_known(case, order, physician),
        )
        if self.rx_requirements is not None and case.payer_id:
            levels = await self.rx_requirements.levels(
                case.tenant_id, case.payer_id, case.patient_id
            )
            result = apply_payer_requirements(result, levels)
        return result

    async def _npi_known(self, case: Case, order: Order, physician: str) -> NpiKnown:
        """What our own physician list says about the NPI on the documents, for the NPI's
        reason. Only reads. A list that cannot answer leaves it not looked up."""
        on_documents = case.value("physician_npi").strip()
        elsewhere = "" if on_documents else order.physician_npi.strip()
        if not npi_valid(on_documents):
            return NpiKnown(elsewhere=elsewhere)
        try:
            listed = await self.directory.people_like(
                case.tenant_id, npi=on_documents, phone="", fax=""
            )
            same_name: list[Doctor] = []
            last = split_name(physician)[1] if physician.strip() else ""
            if not listed and last:
                found, _count = await self.directory.people(
                    case.tenant_id, query=last, include_inactive=True, limit=20
                )
                key = name_key(physician)
                same_name = [d for d in found if name_key(f"{d.first_name} {d.last_name}") == key]
        except Exception:  # an outside list that fails never stops the checks
            return NpiKnown(elsewhere=elsewhere)
        open_items = await self._store.items(case.tenant_id, case_id=case.id)
        differs = any(i.state == "open" and i.reason == "doctor_differs" for i in open_items)
        active = [d for d in listed if d.active]
        pending = bool(listed) and (
            not active
            or differs
            or all(d.source == "intake" and d.updated_by is None for d in active)
        )
        # One doctor of this name in our directory, without the NPI on the documents: our
        # setup has a gap (kept without an NPI) or a conflicting identity (another NPI).
        directory = ""
        named = [d for d in same_name if d.active] or same_name
        if len(named) == 1:
            kept = named[0].npi.strip()
            directory = "missing_npi" if not kept else "differs" if kept != on_documents else ""
        return NpiKnown(
            in_list=bool(listed),
            ambiguous=len(active) > 1 or (bool(same_name) and not directory),
            pending_approval=pending,
            elsewhere=elsewhere,
            directory=directory,
        )

    async def _checks_run(
        self,
        case: Case,
        order: Order,
        result: Qualification,
        rule_sets: Sequence[RuleSet],
        *,
        by_person: bool = False,
    ) -> Case:
        """Keep the run on the case: the matrix, the rule set versions and the Rx checks."""
        names = {rule_set.id: rule_set.name for rule_set in rule_sets}
        used: dict[UUID, RuleUsed] = {}
        for tree in result.trees:
            used.setdefault(
                tree.rule_set_id,
                RuleUsed(
                    tree.rule_set_id,
                    tree.name or names.get(tree.rule_set_id, "") or tree.hcpcs,
                    tree.rule_version,
                    tree.source,
                ),
            )
        payer = next(
            (p for p in await self.payers.all(case.tenant_id) if p.payer_id == case.payer_id),
            None,
        )
        run = ChecksRun(
            at=self._now(),
            order_type=_order_type(order),
            payer_id=case.payer_id,
            payer_name=payer.name if payer is not None else "",
            codes=tuple(item.hcpcs for item in order.items),
            rules=tuple(used.values()),
            rx=await self._rx(case, order),
            by_person=by_person,
        )
        await self._say(case.tenant_id, case.id, case.owner, "info", run.versions + ".")
        npi = next((item for item in run.rx.items if item.key == "npi"), None)
        if npi is not None and npi.reason not in ("", "ok"):
            await self._say(
                case.tenant_id, case.id, case.owner, "info", f"NPI: {npi.reason_label}."
            )
        accuracy = await self.accuracy_settings(case.tenant_id)
        marks = case.marks - {NPI_INTERNAL}
        if accuracy.internal_npi_no_fax:
            marks = marks | {NPI_INTERNAL}
        return replace(case, checks_run=run, marks=frozenset(marks))

    async def recheck(self, tenant_id: UUID, case_id: UUID, *, by: UUID) -> Case:
        """A person pressed "Re-run checks": qualification and the Rx checks run again on
        the order as it is now, the run and the versions used are kept and said in the
        activity, and the order moves as `_check_again` decides."""
        case = await self._store.get_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        if case.order_id is None:
            raise ConflictError("the order is not made yet, so there is nothing to check")
        if case.state in ("done", "closed"):
            raise ConflictError("the order is finished, so its checks are not run again")
        await self._say(tenant_id, case.id, case.owner, "info", "A person re-ran the checks.")
        return await self._rerun(case, by_person=True)

    async def _rerun(self, case: Case, *, by_person: bool) -> Case:
        """Qualification and the Rx checks on the order as it is now: the run is kept and
        said in the activity, then the order moves as `_check_again` decides."""
        order = await self._order_of(case)
        rule_sets = await self._store.rule_sets(case.tenant_id)
        result = qualify(
            order.items,
            case.payer_id,
            facts_of(case),
            rule_sets,
            case.marked,
            _order_type(order),
            plan_id=case.value("plan_number"),
            known=await self._known(case, order, rule_sets),
        )
        case = replace(case, checks=rule_checks(result), rule_trees=result.trees)
        case = await self._checks_run(case, order, result, rule_sets, by_person=by_person)
        return await self._check_again(case)

    async def reopen(
        self, tenant_id: UUID, order: Order, case: Case | None, *, reason: str, by: UUID
    ) -> Case | None:
        """A manager reopened a finished or closed order (`domain/reopen.py` decided they
        may). The order is open again. Why is kept as a sealed note on the case; the
        activity says only that it was reopened. Its case runs its checks again: an order
        that had finished waits as "Reopened" for documents or a person; one a person had
        closed part way carries on from qualification. When something now fails, the order
        goes back through qualification as after any change."""
        if order.state != "open":
            await self._store.save_order(replace(order, state="open", closed_at=None))
        if case is None:
            return None
        now = self._now()
        await self._store.add_note(
            Note(
                id=new_id(),
                tenant_id=tenant_id,
                case_id=case.id,
                kind="",
                reason="",
                severity="",
                text=f"Why the order was reopened: {reason}"[:4000],
                created_by=by,
                created_at=now,
                state="closed",
                closed_at=now,
                closed_by=by,
            )
        )
        await self._say(
            tenant_id, case.id, case.owner, "info", f"A manager reopened order {order.number}."
        )
        settings = (await self.processes.plan(case, await self._agent(tenant_id))).agent.settings
        finished = case.stage == "done"
        case = replace(
            case,
            state="waiting" if finished else "running",
            reason=None,
            detail="Reopened by a manager.",
            wait_until=None,
            waiting_for=REOPENED_WAIT if finished else "",
            shadow=False,
            updated_at=now,
        )
        if position(case.stage, settings) < position("qualify", settings):
            await self._store.save_case(case)
            return await self.advance(tenant_id, case.id)
        if not finished:
            # Closed part way: it carries on from qualification.
            case = replace(case, stage="qualify")
            await self._store.save_case(case)
            return await self.advance(tenant_id, case.id)
        return await self._rerun(case, by_person=True)

    async def _check_again(self, case: Case) -> Case:
        """After a person changed what qualification reads, run the order through the
        stage logic that is already there.

        Before qualification nothing more happens now: the order is qualified in its turn.
        At qualification it is qualified again at once. While the doctor is asked, it moves
        on when it now qualifies, asks again when something else is missing, and otherwise
        keeps waiting. Further on, it goes back only when a requirement now fails, and the
        missing documents path asks the doctor."""
        settings = (
            await self.processes.plan(case, await self._agent(case.tenant_id))
        ).agent.settings
        if case.state in ("done", "closed") or position(case.stage, settings) < position(
            "qualify", settings
        ):
            await self._store.save_case(case)
            return case
        if case.stage != "qualify":
            result = await self._qualification(case)
            # The Rx checks block like a requirement not met (`_qualify`).
            rx = await self._rx(case, await self._order_of(case))
            missing = {*result.missing, *(item.problem for item in rx.blocking)}
            qualifies = result.qualifies and not rx.blocking
            keep_waiting = (
                case.stage == "documents"
                and not qualifies
                and not result.without_rules
                and missing == set(case.missing)
            )
            moves_on = case.stage != "documents" and qualifies
            if keep_waiting or moves_on:
                await self._store.save_case(case)
                return case
        await self._withdraw(case, case.stage, "the order is being checked again")
        case = replace(
            case,
            stage="qualify",
            state="running",
            reason=None,
            detail="",
            wait_until=None,
            waiting_for="",
            retries=0,
            reference="",
        )
        await self._store.save_case(case)
        return await self.advance(case.tenant_id, case.id)

    async def _withdraw(self, case: Case, stage: Stage, why: str) -> None:
        """Close the open "Needs you" items of a stage that no longer need an answer, and
        say so."""
        now = self._now()
        for item in await self._store.items(case.tenant_id, case_id=case.id):
            if item.state != "open" or item.stage != stage or item.reason == "docs_filed":
                # An alert about filed documents waits for its owner to acknowledge it.
                continue
            await self._store.save_item(replace(item, state="withdrawn", resolved_at=now))
            await self._say(
                case.tenant_id,
                case.id,
                item.sub,
                "info",
                f'Closed "{REASON_LABEL[item.reason]}": {why}.',
            )

    async def _decide(
        self, case: Case, item: NeedsYou, resolution: Resolution, *, by: UUID
    ) -> Case:
        action, values = resolution.action, resolution.values

        def go(*marks: str, stage: Stage | None = None) -> Case:
            return replace(
                case,
                state="running",
                reason=None,
                detail="",
                stage=stage or case.stage,
                marks=case.marks | set(marks),
                wait_until=None,
                waiting_for="" if stage else case.waiting_for,
                retries=0,
            )

        if action == "close":
            # The person's words are kept sealed in a note (see `order_closed`), not here.
            detail = CLOSED_WITH_NOTE if resolution.note.strip() else CLOSED_BY_PERSON
            return replace(case, state="closed", reason=None, detail=detail)
        if item.reason == "configured_check":
            return await self._configured_answer(case, item, resolution, by=by)

        async def active_payer(chosen: str) -> str:
            payers = await self.payers.all(case.tenant_id)
            if not any(p.payer_id == chosen and p.active for p in payers):
                raise ValidationError("choose a payer from your active payers")
            return chosen

        if item.reason == "insurance_problem" and action == CHOOSE_PAYER.key:
            chosen = await active_payer(values.get("payer_id", "").strip())
            # Checks run ahead for the old payer no longer count.
            return replace(go("payer_chosen"), payer_id=chosen, attempts=0, ahead=())
        if item.reason == "insurance_problem" and action == PHONE_VERIFIED.key:
            coverage = phone_coverage(
                values,
                payer_id=case.payer_id,
                plan_name=case.coverage.plan_name if case.coverage else "",
                by=by,
                at=self._now(),
            )
            await self._say(
                case.tenant_id,
                case.id,
                "eligibility_checker",
                "info",
                "A person recorded a phone verification of the coverage.",
            )
            # The eligibility stage reads the phone verification and rates it.
            return replace(go("eligibility_phone"), coverage=coverage)
        if action == "retry":
            if values.get("payer_id", "").strip():
                chosen = await active_payer(values["payer_id"].strip())
                return replace(go("payer_chosen"), payer_id=chosen, ahead=())
            if item.reason == "patient_not_responding" and case.patient_id:
                await self._new_contact(case.tenant_id, case.patient_id, values)
            if values.get("physician_fax"):
                case = self.with_values(case, {"physician_fax": values["physician_fax"]})
            # A new round: the next request or link is a new send, not a repeat of the
            # last one, which would be skipped as already sent.
            if item.reason == "doctor_not_responding":
                case = replace(case, marks=_next_round(case, DOCTOR_ROUND))
            elif item.reason == "patient_not_responding":
                case = replace(case, marks=_next_round(case, PATIENT_ROUND))
            elif item.reason == "step_keeps_failing":
                # A person's "Try again" starts the count of failures again.
                case = replace(
                    case, marks=frozenset(m for m in case.marks if not m.startswith(FAILING))
                )
            # A new round: attempts a person cancelled before start again.
            case = replace(
                case,
                marks=frozenset(m for m in case.marks if not m.startswith(ATTEMPTS_CANCELLED)),
            )
            return replace(go(), attempts=0, waiting_for="")

        def settled(reason: str, *marks: str, stage: Stage | None = None) -> Case:
            """A person decided this stage's outcome: it is confirmed."""
            return go(*marks, stage=stage).rated(case.stage, "confirmed", reason)

        if item.reason == "stock_short" and action == STOCK_SKIP.key:
            return go(STOCK_SKIPPED)
        if item.reason == "wrong_patient" and action == SAME_PATIENT.key:
            why = resolution.note.strip()
            if not why:
                raise ValidationError("say how you checked that every page is for one patient")
            problems = await self.patient_problems(case)
            await self._keep_reason(case, f"Same patient confirmed across documents: {why}", by)
            return go(f"{PATIENT_CHECKED}{mismatch_key(problems)}")
        if item.reason == "send_check" and action == SEND_ANYWAY.key:
            why = resolution.note.strip()
            if not why:
                raise ValidationError("give the reason to send the request anyway")
            await self._keep_reason(case, f"Request faxed despite the checks: {why}", by)
            return go(f"{SEND_OVERRIDE}{case.attempts}")
        if item.reason == "send_check" and action == SEND_FIXED.key:
            return go()
        if action == "done_by_hand":
            return go(f"by_hand:{case.stage}")
        if item.reason in SIDE_ANSWERS:
            answered = await self._side_answer(case, item, resolution, by=by)
            return replace(
                answered, state="running", reason=None, detail="", wait_until=None, retries=0
            )
        if item.reason == "unknown_fax" and action.startswith(KIND_CHOICE):
            return await self._named_document(case, action.removeprefix(KIND_CHOICE))
        if item.reason == "inbox_document":
            if action == ORDER_AFTER_ALL.key:
                return replace(
                    settled("A person said this document is an order after all.", stage="read"),
                    kind="new_order",
                )
            return await self._settle_document(case, action, values)
        if item.reason == "unknown_fax":
            if action == NOT_AN_ORDER.key:
                # Who and when are kept on the item this answers.
                return replace(
                    case,
                    state="closed",
                    reason=None,
                    detail="A person said this fax is not an order. Kept with the fax.",
                )
            return replace(
                settled("A person said this fax is an order.", stage="read"), kind="new_order"
            )
        if item.reason == "check_sorting":
            return settled("A person checked how the pages were sorted.", stage="read")
        if item.reason == "unreadable_fax" and action == READ_AGAIN.key:
            # This item is settled; the fax is read again and, if it still cannot be read,
            # a new item is raised.
            await self.sort(case.tenant_id, case.fax_id)
            return replace(
                case,
                state="closed",
                reason=None,
                detail="A person asked for the fax to be read again.",
            )
        if item.reason == "finding_needs_review":
            # The answer is kept as a mark on each requirement in question, with who and
            # when, so the next qualification passes or asks the doctor.
            met = action == FINDING_MET.key
            note = clean_note(
                resolution.note.strip()
                or ("A person reviewed it: met." if met else "A person reviewed it: not met.")
            )
            asked = {c.id for c in case.checks if c.outcome == "needs_review" and c.counts} - {
                mark.requirement for mark in case.rule_marks
            }
            now = self._now()
            added = tuple(RuleMark(requirement, met, note, by, now) for requirement in asked)
            return replace(go(), rule_marks=(*case.rule_marks, *added))
        if item.reason == "confirm_field":
            return replace(
                self.with_values(case, values, asked=item.choices),
                state="running",
                reason=None,
                detail="",
                marks=case.marks | {"fields_confirmed"},
            )
        if item.reason == "doctor_differs":
            case = await self._settle_doctor(case, action, by)
            # The values are settled now: the fax is not read again.
            return replace(
                case,
                state="running",
                reason=None,
                detail="",
                marks=case.marks | {DIRECTORY_SETTLED, "fields_confirmed"},
            )
        if item.reason == "which_patient":
            if action == "new":
                form = new_patient_form(values, await self.list_defs(case.tenant_id))
                if form is None:
                    return settled("A person chose to create a new patient.", "patient:create")
                patient = Patient(
                    new_id(), case.tenant_id, form.details(details_of(case)), self._now()
                )
                await self.patients.add(patient)
                return replace(
                    settled(
                        "A person checked the new patient's details and created the patient.",
                        "patient:new",
                    ),
                    patient_id=patient.id,
                )
            patient = await self.patients.get(case.tenant_id, _uuid(action))
            if patient is None:
                raise ValidationError("that patient is not on file")
            if values.get(UPDATE_CONTACT, "").strip().casefold() in ("yes", "true", "1"):
                await self._update_contact(case, patient)
            return replace(
                settled("A person chose the patient on file.", "patient:existing"),
                patient_id=patient.id,
            )
        if item.reason == "which_order":
            if action == "new":
                return settled("A person chose to create a new order.", "order:new")
            return await self._file(case, _uuid(action), by_person=True)
        if item.reason == "qualify_by_hand" and action == NPI_RIGHT.key:
            found_npi = registry_npi(case)
            if not found_npi:
                raise ValidationError("there is no NPI from the registry to confirm")
            return go(f"{NPI_CONFIRMED}{found_npi}")
        if item.reason == "qualify_by_hand" and action == NPI_ASK_DOCTOR_CHOICE.key:
            return go(NPI_ASK_DOCTOR)
        if item.reason == "qualify_by_hand":
            if action == "qualifies":
                return settled("A person qualified this order.", "qualified_by_hand")
            wanted = tuple(line.strip() for line in resolution.note.splitlines() if line.strip())
            if not wanted:
                raise ValidationError("say what is missing, one thing per line")
            # A person said what to ask for: a skipped request is no longer skipped.
            unskipped = replace(case.doctor_request, skipped="", skipped_by=None, skipped_at=None)
            return replace(
                go(stage="documents"), missing=wanted, attempts=0, doctor_request=unskipped
            )
        if item.reason == "doctor_not_responding":
            return settled(
                "A person said the documents arrived.", "qualified_by_hand", stage="qualify"
            )
        if item.reason == "insurance_problem":
            if action == USE_RESULT.key:
                # Suggest: the person approved the answer, so its verification note is
                # saved on the order.
                case = await self._keep_verification_note(case, by)
            return settled("A person verified the coverage.", "eligibility_ok")
        if item.reason == "same_similar":
            return settled("A person chose to go ahead after the check.", "same_similar_ok")
        if item.reason == "confirm_no_authorization":
            if action == "needed":
                return go("auth_needed")
            return settled("A person said no authorization is needed.", "auth_not_needed")
        if item.stage == "authorization" and item.reason != "authorization_reply":
            decided = await self._decide_authorization(case, item, resolution, by=by)
            if decided is not None:
                return decided
        if item.reason in (
            "authorization_not_submitted",
            "denial",
            "authorization_reply",
            "authorization_review",
        ):
            target = case
            if item.reason == "authorization_reply" and case.reference:
                target = await self._case(case.tenant_id, UUID(case.reference))
            if target.order_id is None:
                raise ValidationError("there is no order to record this on")
            order = await self._order_of(target)
            await self._record_approval(
                target,
                order,
                values.get("number", "").strip(),
                normalise("date", values.get("expires", "")),
                by=by,
            )
            recorded = "A person recorded the payer's decision."
            if target.id == case.id:
                return settled(recorded, "authorized")
            await self._store.save_case(
                replace(
                    target,
                    state="running",
                    reason=None,
                    marks=target.marks | {"authorized"},
                    wait_until=None,
                    waiting_for="",
                ).rated("authorization", "confirmed", recorded)
            )
            await self.advance(target.tenant_id, target.id)
            return replace(case, state="closed", reason=None, detail="Recorded on the order.")
        if item.reason == "patient_not_responding":
            return settled("A person registered the patient.", "registered")
        if item.reason == "confirm_setup_time":
            booked = live(await self._store.appointments(case.tenant_id, case.id))
            if booked is None or booked.status != "requested":
                raise ValidationError("there is no requested setup time to confirm")
            confirmed = action == CONFIRM_TIME.key
            if confirmed:
                await self._slot_still_free(case, booked)
            await self._store.save_appointment(
                replace(
                    booked,
                    status="confirmed" if confirmed else "cancelled",
                    decided_at=self._now(),
                    decided_by=by,
                )
            )
            if confirmed:
                return settled("A person booked the time the patient asked for.")
            await self._say(
                case.tenant_id,
                case.id,
                "scheduling_assistant",
                "info",
                "A person did not take the time the patient asked for. Call the patient to "
                "agree another.",
            )
            return go()
        if item.reason == "approve_step":
            return go(f"{APPROVED}{case.stage}")
        if item.reason == "ready_for_review":
            if action == "approve":
                # Every match decision must be settled before the order is approved.
                agent = await self._agent(case.tenant_id)
                undecided = (await self.matches.decisions(case, agent.settings)).blocking_words
                if undecided:
                    raise ValidationError(undecided)
            return settled("A person reviewed and approved the order.", "reviewed")
        if item.reason == "custom_step":
            if action == "skip" and not resolution.note.strip():
                raise ValidationError("say why the step is skipped")
            if action == "run" and case.custom_step:
                # A person pressed Run on a browser agent block: the order goes back to
                # the block, which runs the agent's approved version once.
                return replace(go(f"{AGENT_GO}{case.custom_step}"), custom_step="")
            done = f"{CUSTOM_DONE}{case.custom_step}" if case.custom_step else ""
            return replace(go(*([done] if done else [])), custom_step="")
        if item.reason in ("process_stop", "order_on_hold"):
            # The board status the stop moved the order to ends with it.
            return replace(go(), board="")
        raise ValidationError("that choice is not offered for this item")

    async def _slot_still_free(self, case: Case, booked: Appointment) -> None:
        """Before a person confirms the time a patient asked for: hold that time, then count
        the setups at it again. Two patients who asked for one time at once cannot both be
        booked into it."""
        agent = await self._agent(case.tenant_id)
        await self._store.lock_slot(case.tenant_id, booked.starts_at)
        at_that_time = await self._store.taken_slots(
            case.tenant_id, booked.starts_at, booked.starts_at + timedelta(seconds=1)
        )
        # This patient's own request is one of them.
        others = sum(1 for moment in at_that_time if moment == booked.starts_at) - 1
        if others >= slot_rules(agent.settings).per_time:
            raise ValidationError(
                'Another patient already has this setup time. Choose "Not this time" and '
                "call the patient to agree another."
            )

    async def order_closed(self, case: Case, note: str = "", *, by: UUID | None) -> None:
        """After a person closed an order: why they closed it is kept as a sealed note, and
        its authorizations still open are cancelled, so none waits at the payer forever.
        Any other place that closes an order (rejecting its fax, the organization's policy
        after the last attempt: `by` None) calls this too."""
        now = self._now()
        words = note.strip()
        if words and by is not None:
            await self._store.add_note(
                Note(
                    id=new_id(),
                    tenant_id=case.tenant_id,
                    case_id=case.id,
                    kind="",
                    reason="",
                    severity="",
                    text=f"Why the order was closed: {words}"[:4000],
                    created_by=by,
                    created_at=now,
                    state="closed",
                    closed_at=now,
                    closed_by=by,
                )
            )
        for auth in await self.auths.for_case(case.tenant_id, case.id):
            if not auth.open:
                continue
            cancelled = move(auth, "cancelled", now, next_check=None)
            await self.auths.save(cancelled)
            await self._auth_log(
                case, cancelled, "recorded", "Cancelled: the order was closed.", by=by
            )

    async def _new_contact(
        self, tenant_id: UUID, patient_id: UUID, values: Mapping[str, str]
    ) -> None:
        """A person gave a new mobile number or email for a patient who has not answered.
        A blank field keeps what is recorded, so a call with every field blank changes
        nothing and never wipes the consent on file."""
        phone = values.get("phone", "").strip()
        email = values.get("email", "").strip()
        if not phone and not email:
            return
        number = normalise("phone", phone) if phone else ""
        if phone and not number:
            raise ValidationError("enter a 10-digit mobile number")
        if email and "@" not in email:
            raise ValidationError("enter a valid email address")
        before = await self.patients.consent(tenant_id, patient_id)
        await self.patients.save_consent(
            tenant_id,
            patient_id,
            messages.Consent(
                text=True if number else before.text,
                email=True if email else before.email,
                phone=number or before.phone,
                email_address=email or before.email_address,
            ),
        )

    async def _update_contact(self, case: Case, patient: Patient) -> None:
        """Copy the phone and the address from the fax onto the patient on file, where they
        differ, because a person ticked the box. Never done without that tick. The activity
        names the fields, never their values."""
        changes = contact_changes(details_of(case), patient.details)
        if not changes:
            return
        await self.patients.save(
            replace(patient, details=replace(patient.details, **cast(Any, changes)))
        )
        names = ["phone"] if "phone" in changes else []
        if changes.keys() - {"phone"}:
            names.append("address")
        await self._say(
            case.tenant_id,
            case.id,
            "patient_matcher",
            "info",
            f"A person updated the patient's {_listed(names)} on file from the fax.",
        )

    async def _learn(self, before: Case, after: Case, item: NeedsYou, by: UUID) -> None:
        """Field checks for the accuracy numbers: the fields a person confirmed or
        corrected, and every field kept when a person approved the order at review."""
        if item.reason == "confirm_field":
            await self.learn_edit(before, after, by=by, asked=item.choices)
        elif (
            item.reason == "ready_for_review"
            and "reviewed" in after.marks
            and self.learning is not None
        ):
            await record_checks(
                self.learning,
                self._store,
                self._outside.files,
                after,
                approved_checks(after),
                source="approved",
                by=by,
                now=self._now(),
            )

    async def learn_edit(
        self, before: Case, after: Case, *, by: UUID, asked: Sequence[Choice] = ()
    ) -> None:
        """Field checks for what a person changed between two versions of a case."""
        for name in NPI_FIELDS:
            was, now = before.value(name).strip(), after.value(name).strip()
            if was and now != was:
                # A person corrected an NPI Intake had: grouped by the doctor's public NPI.
                self._tell(
                    after.tenant_id,
                    NPI_CORRECTED,
                    record_type="intake_case",
                    record_id=after.id,
                    by=by,
                    subject=_npi_subject(now) or _npi_subject(was),
                    code=name,
                    outcome="corrected" if now else "cleared",
                    attributes={"was_valid": npi_valid(was), "now_valid": npi_valid(now)},
                )
        if self.learning is None:
            return
        await record_checks(
            self.learning,
            self._store,
            self._outside.files,
            after,
            edited(before, after, asked),
            source="review",
            by=by,
            now=self._now(),
        )

    def with_values(
        self, case: Case, values: Mapping[str, str], *, asked: Sequence[Choice] = ()
    ) -> Case:
        """Put what a person gave on the case. The values become confirmed.

        A value the same as the one already there is left as it was, unless the person was
        asked to confirm that field. Each new value keeps the level the AI had given the
        field, and whether the person changed it, for the numbers.
        """
        kept = list(case.values)
        questions = {choice.key: choice for choice in asked}
        for name, written in values.items():
            spec = BY_NAME.get(name)
            kind = spec.kind if spec else "text"
            many = bool(spec and spec.many)
            parts = [part for part in (written.split(",") if many else [written]) if part.strip()]
            cleaned = [(normalise(kind, part), part.strip()) for part in parts]
            if any(not value for value, _raw in cleaned):
                raise ValidationError(f"'{written}' is not a usable value for {name}")
            before = [item for item in kept if item.name == name]
            new = {value for value, _raw in cleaned}
            question = questions.get(name)
            if question is None and before and {item.value for item in before} == new:
                continue
            was, changed = _before(before, question, new)
            kept = [item for item in kept if item.name != name]
            kept.extend(
                ReadValue(
                    name,
                    value,
                    raw,
                    "person",
                    confidence="confirmed",
                    why="A person confirmed this value."
                    if not changed
                    else "A person corrected this value.",
                    was=was,
                    changed=changed,
                )
                for value, raw in cleaned
            )
        return replace(case, values=tuple(kept))

    # ---- stages -------------------------------------------------------------------

    async def _read(self, case: Case, agent: IntakeAgent) -> Case:
        if "fields_confirmed" in case.marks:
            case = await self._directory(case, agent)
            if case.state == "needs_person":
                return case
            return await self._next(self._rate(case, *read_level(case)), agent, "")
        fax = await self._store.get_fax(case.tenant_id, case.fax_id)
        if fax is None:
            raise NotFoundError("fax not found")
        first = _need(self._outside.first, "The first reader")
        second = _need(self._outside.second, "The second reader")
        specs = specs_for(await self._store.rule_sets(case.tenant_id))
        if self.learning is not None:
            # Labels a person approved for this sender, as context for the readers.
            hints = await approved_hints(self.learning, case.tenant_id)
            specs = hinted(specs, hints, fax.sender)
        # Everything the readers need from the database is read; the case is kept as
        # waiting on this reading and the transaction ends before the files and the model.
        lease = await self._lease(case)
        data = await self._outside.files.get(key=fax.file_key)
        text = words_from_json(await self._outside.files.get(key=f"{fax.file_key}.words.json"))
        reading = await asyncio.to_thread(
            read_text,
            text,
            data=data,
            content_type=fax.content_type,
            first=first,
            second=second,
            specs=specs,
            pages=_pages(case),
            second_reads_words=self._outside.second_reads_words,
        )
        # A new, short transaction keeps what was read, if the case still waits on it.
        await self._lease_held(case, lease)
        values = tuple(
            ReadValue(
                value.name,
                value.value,
                value.raw,
                "ai",
                value.evidence.page,
                value.evidence.quote,
                (
                    value.evidence.box.left,
                    value.evidence.box.top,
                    value.evidence.box.right,
                    value.evidence.box.bottom,
                ),
                confidence=field.confidence,
                why=f"{field.why[:1].upper()}{field.why[1:]}.",
                ocr=value.evidence.ocr,
            )
            for field in reading.fields
            for value in field.values
        )
        case = replace(case, values=tuple(_check_npi(value) for value in values))
        returned = await self._file_returned(case)
        if returned is not None:
            return returned
        labels = {spec.name: spec.label for spec in specs}
        doubts: list[Choice] = []
        for field in reading.fields:
            unsure = field.status == "needs_person"
            absent = field.status == "missing" and field.name in IDENTITY
            if unsure or absent:
                seen = " or ".join(dict.fromkeys(c.raw for c in field.candidates)) or "not found"
                doubts.append(
                    Choice(
                        field.name,
                        f"{labels[field.name]}: {seen}",
                        confidence=field.confidence,
                        why=f"{field.why[:1].upper()}{field.why[1:]}.",
                        seen=tuple(dict.fromkeys(c.value for c in field.candidates)),
                    )
                )
        asked = {choice.key for choice in doubts}
        for name in NPI_FIELDS:
            wrong = [v for v in case.values if v.name == name and v.why == BAD_NPI]
            if wrong and name not in asked:
                doubts.append(
                    Choice(
                        name,
                        f"{labels[name]}: {wrong[0].raw} (its check digit is wrong)",
                        confidence="low",
                        why=BAD_NPI,
                        seen=(wrong[0].value,),
                    )
                )
        if doubts:
            count = len(doubts)
            return await self._ask(
                case,
                "confirm_field",
                f"{count} field{'s' if count != 1 else ''} to confirm.",
                tuple(doubts),
            )
        case = await self._directory(case, agent)
        if case.state == "needs_person":
            return case
        return await self._next(
            self._rate(case, *read_level(case)),
            agent,
            f"Read {len(values)} values, each with its proof.",
        )

    async def _file_returned(self, case: Case) -> Case | None:
        """A returned order status form goes on the order its reference names, without
        looking for the patient, and the order checks its documents again. None when the
        case is not a returned form, or its order is no longer open: then the fax goes the
        normal way. A file a person attached on an order is filed there the same way."""
        attached = await self._file_attached(case)
        if attached is not None:
            return attached
        target_id = _marked(case, RETURNED)
        if target_id is None:
            return None
        target = await self._store.get_case(case.tenant_id, target_id)
        if target is None or target.state in ("done", "closed") or target.order_id is None:
            return None
        order = await self._order_of(target)
        await self._say(
            case.tenant_id,
            target.id,
            "document_chaser",
            "done",
            f"The returned order status form was filed on order {order.number} by its "
            "reference. The order checks its documents again.",
        )
        self._tell(
            case.tenant_id,
            DOCTOR_REQUEST_ANSWERED,
            record_type="intake_case",
            record_id=target.id,
            employee="intake",
            subject=_npi_subject(target.value("physician_npi")),
            code="returned_form",
            outcome="answered",
            attributes={"attempts": target.attempts, "fax_id": case.fax_id or ""},
            dedupe_key=_answer_key(target),
        )
        filed = await self._file(
            replace(case, patient_id=target.patient_id), target.order_id, recheck=True
        )
        return filed.rated("read", "high", "Filed by the reference on the returned form.")

    async def _file_attached(self, case: Case) -> Case | None:
        """A file a person attached on an order goes on that order without matching, and
        qualification runs again. None when the case is not one, or its order closed while
        the file was read: then it goes the normal way and a person sees it."""
        target_id = _marked(case, ATTACHED)
        if target_id is None:
            return None
        target = await self._store.get_case(case.tenant_id, target_id)
        if target is None or target.state in ("done", "closed") or target.order_id is None:
            return None
        by = _marked(case, ATTACHED_BY)
        filed = await self._file(
            replace(case, patient_id=target.patient_id),
            target.order_id,
            by_person=True,
            recheck=True,
            # The person who attached it is told nothing they did not just do.
            alert=by is None or by != target.assigned_to,
        )
        return filed.rated("read", "confirmed", "A person attached this file on the order.")

    # ---- the doctor and facility directories ----------------------------------------

    async def _directory(self, case: Case, agent: IntakeAgent) -> Case:
        """Look the doctor and the facility up in the client's directories, once the fields
        are settled. A known doctor fills the numbers the fax left out. A new doctor or
        facility with a valid NPI, read with confidence, is added."""
        if DIRECTORY_CHECKED in case.marks:
            return case
        if DIRECTORY_SETTLED not in case.marks:
            case = await self._doctor_directory(case, agent)
            if case.state == "needs_person":
                return case
        case = await self._facility_directory(case, agent)
        return replace(case, marks=case.marks | {DIRECTORY_CHECKED})

    async def _doctor_directory(self, case: Case, agent: IntakeAgent) -> Case:
        npi = case.value("physician_npi")
        npi = npi if npi_valid(npi) else ""
        name = case.written("physician_name")
        phone, fax = case.value("physician_phone"), case.value("physician_fax")
        if not npi and not name:
            return case
        known = await self.directory.people_like(case.tenant_id, npi=npi, phone=phone, fax=fax)
        found = find_doctor(known, npi=npi, name=name, phone=phone, fax=fax)
        if found is None:
            return await self._new_doctor(case, agent, npi, name)
        doctor = found.doctor
        if not doctor.active:
            return case
        case = replace(case, marks=case.marks | {f"doctor:{doctor.id}"})
        if found.by == "npi":
            differ = [
                f"{what} {written_phone(read)} where your directory has {written_phone(kept)}"
                for what, read, kept in (("fax", fax, doctor.fax), ("phone", phone, doctor.phone))
                if read and kept and read != kept
            ]
            if differ:
                return await self._ask(
                    case,
                    "doctor_differs",
                    f"The fax gives {doctor.label} the {' and the '.join(differ)}. Which is right?",
                    (FAX_AND_DIRECTORY, FAX_ONLY, DIRECTORY_RIGHT, CLOSE),
                )
        level: Confidence = "high" if found.by == "npi" else "medium"
        why = (
            f"{FROM_DOCTORS}, matched by NPI."
            if found.by == "npi"
            else f"{FROM_DOCTORS}, matched by name and a phone or fax number."
        )
        filled: list[ReadValue] = []
        for field, kept, shown in (
            ("physician_fax", doctor.fax, written_phone(doctor.fax)),
            ("physician_phone", doctor.phone, written_phone(doctor.phone)),
            ("physician_name", normalise("name", doctor.name), doctor.name),
        ):
            if not kept or case.value(field):
                continue
            if field == "physician_name" and found.by != "npi":
                continue
            filled.append(ReadValue(field, kept, shown, "ai", confidence=level, why=why))
        if filled:
            case = replace(case, values=(*case.values, *filled))
            await self._say(
                case.tenant_id,
                case.id,
                case.owner,
                "info",
                f"Filled {len(filled)} doctor detail{'s' if len(filled) != 1 else ''} "
                "from the doctor directory.",
            )
        return case

    def _sure(self, case: Case, *names: str) -> bool:
        return all((level := case.level(name)) is not None and sure_enough(level) for name in names)

    async def _new_doctor(self, case: Case, agent: IntakeAgent, npi: str, name: str) -> Case:
        """A doctor the directory does not know yet. Added only with a valid NPI and a name
        both read at high confidence or confirmed by a person."""
        first, last, credential = split_name(name)
        if not npi or not first or not last:
            return case
        if not self._sure(case, "physician_npi", "physician_name"):
            return case
        if agent.settings.level(case.owner) == "shadow":
            await self._say(
                case.tenant_id,
                case.id,
                case.owner,
                "shadow",
                "Shadow: would now add a new doctor to the directory.",
            )
            return case
        now = self._now()
        doctor = Doctor(
            id=new_id(),
            tenant_id=case.tenant_id,
            first_name=first[:60],
            last_name=last[:60],
            created_at=now,
            updated_at=now,
            credential=credential,
            npi=npi,
            phone=case.value("physician_phone"),
            # Only a fax number read at high confidence: the directory's number is what
            # lets patient data be faxed without a person confirming it.
            fax=case.value("physician_fax") if self._sure(case, "physician_fax") else "",
            source="intake",
        )
        await self.directory.record_person(doctor)
        await self._say(
            case.tenant_id, case.id, case.owner, "done", "A new doctor was added to the directory."
        )
        return replace(case, marks=case.marks | {f"doctor:{doctor.id}"})

    async def _facility_directory(self, case: Case, agent: IntakeAgent) -> Case:
        npi = case.value("facility_npi")
        npi = npi if npi_valid(npi) else ""
        name = case.written("facility_name")
        if not npi and not name:
            return case
        known = await self.directory.places_like(case.tenant_id, npi=npi, name=name, fax="")
        found = find_facility(known, npi=npi, name=name)
        if found is not None:
            if not found.facility.active:
                return case
            return replace(case, marks=case.marks | {f"facility:{found.facility.id}"})
        if not npi or not name or not self._sure(case, "facility_npi", "facility_name"):
            return case
        if agent.settings.level(case.owner) == "shadow":
            await self._say(
                case.tenant_id,
                case.id,
                case.owner,
                "shadow",
                "Shadow: would now add a new facility to the directory.",
            )
            return case
        now = self._now()
        facility = Facility(
            id=new_id(),
            tenant_id=case.tenant_id,
            name=" ".join(name.split())[:200],
            created_at=now,
            updated_at=now,
            npi=npi,
            source="intake",
        )
        await self.directory.record_place(facility)
        await self._say(
            case.tenant_id,
            case.id,
            case.owner,
            "done",
            "A new facility was added to the directory.",
        )
        return replace(case, marks=case.marks | {f"facility:{facility.id}"})

    async def _settle_doctor(self, case: Case, action: str, by: UUID) -> Case:
        """A person said which numbers are right when the fax and the directory differ."""
        if action == FAX_ONLY.key:
            return case
        found = _marked(case, "doctor:")
        doctor = await self.directory.person(case.tenant_id, found) if found else None
        if doctor is None:
            raise ValidationError("the doctor is no longer in the directory")
        if action == DIRECTORY_RIGHT.key:
            return self.with_values(
                case,
                {
                    name: value
                    for name, value in (
                        ("physician_fax", doctor.fax),
                        ("physician_phone", doctor.phone),
                    )
                    if value
                },
            )
        if action == FAX_AND_DIRECTORY.key:
            await self.directory.update_numbers(
                case.tenant_id,
                by,
                doctor.id,
                fax=case.value("physician_fax"),
                phone=case.value("physician_phone"),
            )
            await self._say(
                case.tenant_id,
                case.id,
                case.owner,
                "info",
                "A person updated the doctor's numbers in the directory.",
            )
            return case
        raise ValidationError("that choice is not offered for this item")

    async def _directory_fax(self, case: Case, order: Order) -> str:
        """The doctor's fax number from the directory, for a request when the fax gave none."""
        doctor = await self._directory_doctor(case, order)
        return doctor.fax if doctor is not None else ""

    async def _doctor_prefers(self, case: Case, order: Order) -> str:
        """How the directory says the doctor wants documents sent (a code of the
        `doctor_contact_preference` list), or empty when it does not say."""
        doctor = await self._directory_doctor(case, order)
        return doctor.contact_preference if doctor is not None else ""

    async def _directory_doctor(self, case: Case, order: Order) -> Doctor | None:
        """The order's doctor in the directory, when it is there and in use."""
        doctor_id = _marked(case, "doctor:")
        if order.extras.doctor_id:
            doctor_id = _uuid_or_none(order.extras.doctor_id) or doctor_id
        doctor = await self.directory.person(case.tenant_id, doctor_id) if doctor_id else None
        if doctor is None:
            npi = order.physician_npi if npi_valid(order.physician_npi) else ""
            phone = case.value("physician_phone")
            known = await self.directory.people_like(case.tenant_id, npi=npi, phone=phone, fax="")
            found = find_doctor(known, npi=npi, name=order.physician_name, phone=phone, fax="")
            doctor = found.doctor if found else None
        if doctor is None or not doctor.active:
            return None
        return doctor

    async def _fax_doubt(self, case: Case, order: Order, fax_number: str) -> str:
        """Why the doctor's fax number may not get patient data yet, or empty when it may.

        A floor, at every level, like the review floor: the number must be read at high
        confidence (or confirmed by a person), or be the number the directory holds for the
        doctor (same digits), or a person confirmed this very number."""
        digits = normalise("phone", fax_number) or "".join(c for c in fax_number if c.isdigit())
        if f"{FAX_CONFIRMED}{digits}" in case.marks:
            return ""
        # The organization's recipient check (off by default): when on, a number only read
        # from a fax waits for a person even at high confidence, and so does a directory
        # entry Intake added by itself from a fax, unless a person of the organization
        # confirmed the number before.
        strict = self.recipients is not None and await self.recipients.strict(case.tenant_id)
        doctor = await self._directory_doctor(case, order)
        directory = doctor.fax if doctor is not None else ""
        if (
            directory
            and normalise("phone", directory) == digits
            and not (strict and doctor is not None and doctor.source == "intake")
        ):
            return ""
        if (
            strict
            and self.recipients is not None
            and await self.recipients.confirmed(case.tenant_id, "fax", digits)
        ):
            return ""
        read = next((v for v in case.values if v.name == "physician_fax"), None)
        level = case.level("physician_fax")
        if read is not None and normalise("phone", read.value) == digits:
            if level is not None and sure_enough(level) and not strict:
                return ""
            proof = f' (page {read.page}: "{read.quote}")' if read.quote else ""
            sure = LABEL[level or "low"].lower()
            on_fax = f"{read.raw or read.value}, read at {sure} confidence{proof}"
        else:
            on_fax = "none"
        if strict:
            on_fax += (
                ". Your organization's recipient check is on: a number not in the directory "
                "is confirmed by a person first"
            )
        return (
            "Before patient data is faxed, confirm the doctor's fax number. "
            f"The number to use: {fax_number}. On the fax: {on_fax}. "
            f"In the directory: {directory or 'none'}."
        )

    async def _confirm_fax(self, case: Case, fax_number: str, doubt: str) -> Case:
        """Stop for a person to confirm or correct the doctor's fax number."""
        digits = normalise("phone", fax_number) or "".join(c for c in fax_number if c.isdigit())
        asked = frozenset(m for m in case.marks if not m.startswith(FAX_ASKED))
        return await self._ask(
            replace(case, marks=asked | {f"{FAX_ASKED}{digits}"}),
            "confirm_fax_number",
            doubt,
            (FAX_RIGHT, FAX_CORRECTED, CLOSE),
        )

    def _fax_answer(self, case: Case, resolution: Resolution) -> Case:
        """A person's answer about the doctor's fax number, kept on the case."""
        if resolution.action == FAX_RIGHT.key:
            asked = [m.removeprefix(FAX_ASKED) for m in case.marks if m.startswith(FAX_ASKED)]
            return replace(case, marks=case.marks | {f"{FAX_CONFIRMED}{d}" for d in asked})
        number = resolution.values.get("physician_fax", "").strip()
        if not number:
            raise ValidationError("type the right fax number")
        return self.with_values(case, {"physician_fax": number})

    async def _patient(self, case: Case, agent: IntakeAgent) -> Case:
        if case.patient_id is not None:
            if case.step("patient") is None:
                case = case.rated("patient", "high", "The patient was already linked.")
            return await self._next(case, agent, "Patient matched.")
        details = details_of(case)
        if "patient:create" not in case.marks:
            known = await self.patients.find(case.tenant_id, details)
            match = match_patient(details, known)
            # A referral from the referral portal: a person confirms the patient, even an
            # exact match, and sees who on file looks like them before creating one.
            confirm = CONFIRM_PATIENT in case.marks
            if match.kind == "exact" and not confirm:
                case = replace(
                    case, patient_id=match.patient_id, marks=case.marks | {"patient:existing"}
                ).rated(
                    "patient",
                    "high",
                    "Matched on both names, the date of birth and one more identifier.",
                )
                return await self._next(case, agent, "Patient matched to one already on file.")
            if match.kind == "unclear" or confirm:
                by_id = {patient.id: patient for patient in known}
                candidates = (
                    match.candidates
                    if match.kind == "unclear"
                    else (match.patient_id,)
                    if match.patient_id is not None
                    else tuple(patient.id for patient in known[:10])
                )
                choices = [
                    Choice(
                        str(patient_id),
                        f"On file: {messages.initials(p.details.first_name, p.details.last_name)} "
                        f"born {p.details.dob[:4] or 'unknown'}",
                    )
                    for patient_id in candidates
                    if (p := by_id.get(patient_id))
                ]
                return await self._ask(
                    case,
                    "which_patient",
                    CONFIRM_PATIENT_TEXT
                    if confirm and match.kind != "unclear"
                    else "This could be a patient already on file.",
                    (*choices, Choice("new", "Create a new patient"), CLOSE),
                )
        if not details.first_name or not details.last_name:
            return await self._ask(
                case,
                "confirm_field",
                "The patient's name is needed to create a record.",
                tuple(
                    Choice(
                        name,
                        f"{BY_NAME[name].label}: not found",
                        confidence="low",
                        why="Not found on the fax.",
                    )
                    for name in ("patient_first_name", "patient_last_name")
                ),
            )
        patient = Patient(new_id(), case.tenant_id, details, self._now())
        await self.patients.add(patient)
        case = replace(case, patient_id=patient.id, marks=case.marks | {"patient:new"})
        case = self._rate(case, *fields_level(case, IDENTITY, "The new patient"))
        return await self._next(case, agent, "New patient created.")

    async def _order(self, case: Case, agent: IntakeAgent) -> Case:
        if case.order_id is not None:
            if case.step("order") is None:
                case = case.rated("order", "high", "The order was already made.")
            return await self._next(case, agent, "")
        patient_id = self._patient_id(case)
        if case.kind == "authorization_reply":
            waiting = [
                other
                for other in await self._store.cases_of_patient(case.tenant_id, patient_id)
                if other.stage == "authorization" and other.state in ("waiting", "needs_person")
            ]
            if len(waiting) != 1:
                return await self._ask(
                    case,
                    "authorization_reply",
                    "No single order is waiting for authorization for this patient.",
                    (CLOSE,),
                )
            case = replace(case, reference=str(waiting[0].id))
            return await self._ask(
                case,
                "authorization_reply",
                f"A payer's reply arrived for case {waiting[0].number}. Record the decision.",
                (Choice("approved", "Approved"), CLOSE),
            )
        codes = frozenset(case.all("hcpcs_codes"))
        orders = await self._store.orders_of(case.tenant_id, patient_id)
        if "order:new" not in case.marks:
            match = find_open_order(codes, orders)
            if match.kind == "same" and match.order_id:
                return await self._file(case, match.order_id)
            if match.kind == "unclear":
                by_id = {order.id: order for order in orders}
                why = await self._overlaps(case, agent, orders)
                choices = [
                    Choice(
                        str(order_id),
                        f"File on order {by_id[order_id].number}",
                        why=why.get(order_id, ""),
                    )
                    for order_id in match.candidates
                ]
                return await self._ask(
                    case,
                    "which_order",
                    "This patient has an open order. Is this fax for it?",
                    (*choices, Choice("new", "Create a new order"), CLOSE),
                )
        guesses = match_payers(
            case.value("payer_name"),
            await self.payers.all(case.tenant_id),
            state=case.value("patient_state"),
            member_id=case.value("member_id"),
        )
        payer_id = guesses[0].payer.payer_id if guesses else ""
        doctor_id, facility_id = _marked(case, "doctor:"), _marked(case, "facility:")
        facility = await self.directory.place(case.tenant_id, facility_id) if facility_id else None
        read_npi = case.value("facility_npi")
        now = self._now()
        items = price(
            build_items(case.all("hcpcs_codes"), case.all("icd10_codes")),
            payer_id,
            case.value("order_date"),
            await self._store.fee_lines(case.tenant_id),
        )
        decision = decide_order_type(
            codes,
            _earlier(orders),
            today=now.date(),
            years=agent.settings.order_history_years,
            words=await self._fax_words(case),
            modifiers=[modifier for item in items for modifier in item.modifiers],
        )
        length = case.value("length_of_need")
        order = Order(
            id=new_id(),
            tenant_id=case.tenant_id,
            patient_id=patient_id,
            number=await self._store.next_number(case.tenant_id, "ORD"),
            items=items,
            state="open",
            new_setup=decision.kind == "new_setup",
            created_at=now,
            physician_name=next((v.raw for v in case.values if v.name == "physician_name"), ""),
            physician_npi=case.value("physician_npi"),
            order_date=case.value("order_date"),
            signed_date=case.value("signed_date"),
            payer_id=payer_id,
            extras=OrderExtras(
                physician_phone=case.value("physician_phone"),
                physician_fax=case.value("physician_fax"),
                doctor_id=str(doctor_id) if doctor_id else "",
                facility_id=str(facility.id) if facility else "",
                facility_name=facility.name if facility else case.written("facility_name"),
                facility_npi=facility.npi if facility else read_npi if npi_valid(read_npi) else "",
                order_type=order_type_code(
                    decision.kind, await self._options(case.tenant_id, "order_type")
                ),
                type_reason=decision.reason,
                type_by="intake",
                type_kind=decision.kind,
                type_review=decision.needs_person,
                length_of_need=int(length) if length else None,
            ),
        )
        await self._store.add_order(order)
        await self._find_opportunities(case, order)
        case = replace(case, order_id=order.id, payer_id=payer_id)
        if agent.settings.text_order_received:
            await self._courtesy(case, agent, "order_received")
        case = self._rate(case, *fields_level(case, ORDER_FIELDS, "The new order"))
        case = self._rate_type(case, decision)
        case = await self._rate_payer_guess(case, guesses[0] if guesses else None)
        return await self._next(
            case,
            agent,
            f"Order {order.number} created as a {KIND_LABEL[decision.kind].lower()}"
            f"{' for now: a person decides its type' if decision.needs_person else ''}. "
            f"{decision.reason}",
        )

    async def _rate_payer_guess(self, case: Case, best: PayerGuess | None) -> Case:
        """Wave 3 (C0216), behind the accuracy switch `payer_guess_review` (off for every
        organization until switched on): a payer matched below certainty (not its exact name
        or one of its other names) lowers the order step to Medium, so a person confirms the
        payer at Review. Off: the best guess is taken, as before."""
        if best is None or best.score >= 1.0 or not case.value("payer_name"):
            return case
        if not (await self.accuracy_settings(case.tenant_id)).payer_guess_review:
            return case
        kept = case.step("order")
        if kept is not None and kept.level in ("medium", "low"):
            return case
        return self._rate_stage(
            case,
            "order",
            "medium",
            f"The payer was matched at {round(best.score * 100)}% to {best.payer.name}: "
            "a person confirms it.",
        )

    def _rate_type(self, case: Case, decision: OrderTypeDecision) -> Case:
        """An order type Intake could not decide lowers the order step to Medium, so the
        order stops at Review for a person, as any decision below High does."""
        if not decision.needs_person:
            return case
        kept = case.step("order")
        if kept is not None and kept.level in ("medium", "low"):
            return case
        return self._rate_stage(case, "order", "medium", f"The order type: {decision.reason}")

    async def _fax_words(self, case: Case) -> str:
        """The words on this case's own pages of its fax, for the order type. Empty when the
        words are not kept."""
        fax = await self._store.get_fax(case.tenant_id, case.fax_id)
        if fax is None:
            return ""
        try:
            text = words_from_json(await self._outside.files.get(key=f"{fax.file_key}.words.json"))
        except Exception:
            # No words kept (an order made by hand, or a store that lost them): no words.
            return ""
        pages = {
            page
            for document in case.documents
            if document.fax_id is None
            for page in document.pages
        }
        return "\n".join(
            line.text
            for page in text.pages
            if not pages or page.number in pages
            for line in page.lines
        )

    async def _billing_branch(self, agent: IntakeAgent, case: Case | None) -> Branch | None:
        """The branch an order is billed under: the one chosen for it (by a person, or the
        nearest to the patient), else the organization's default branch for billing."""
        if self._billing is None:
            return None
        if case is not None and isinstance(self._billing, BranchOffices):
            chosen = await self.matches.billing_branch_id(case)
            if chosen is not None:
                found = await self._billing.billing_for(agent.tenant_id, chosen)
                if found is not None:
                    return found
        return await self._billing.default_billing(agent.tenant_id)

    async def billing_provider(self, agent: IntakeAgent, case: Case | None = None) -> Branch:
        """Who is paid for an order. Each value the order's branch (`_billing_branch`) has
        wins; an empty one falls back to Intake's own setting."""
        own = agent.branch
        found = await self._billing_branch(agent, case)
        if found is None:
            return own
        return Branch(
            name=found.name or own.name,
            npi=found.npi or own.npi,
            tax_id=found.tax_id or own.tax_id,
        )

    async def list_defs(self, tenant_id: UUID) -> tuple[ListDef, ...]:
        """Every dropdown list with this client's values."""
        return merged(await self.lists.overrides(tenant_id))

    async def _options(self, tenant_id: UUID, key: str) -> tuple[Option, ...]:
        lists = await self.list_defs(tenant_id)
        return next((item.options for item in lists if item.key == key), ())

    async def _retype(self, case: Case, agent: IntakeAgent, order: Order) -> Order:
        """Decide the order's type again from its items as they are now. A type a person
        set is kept."""
        if order.extras.type_by == "person":
            return order
        earlier = await self._store.orders_of(case.tenant_id, order.patient_id)
        decision = decide_order_type(
            order.codes,
            _earlier(earlier, before=order),
            today=order.created_at.date(),
            years=agent.settings.order_history_years,
            words=await self._fax_words(case),
            modifiers=[modifier for item in order.items for modifier in item.modifiers],
        )
        new_setup = decision.kind == "new_setup"
        if (
            decision.kind == order.kind
            and decision.reason == order.extras.type_reason
            and decision.needs_person == order.extras.type_review
        ):
            return order
        code = order_type_code(decision.kind, await self._options(case.tenant_id, "order_type"))
        changed = replace(
            order,
            new_setup=new_setup,
            extras=replace(
                order.extras,
                order_type=code,
                type_reason=decision.reason,
                type_by="intake",
                type_kind=decision.kind,
                type_review=decision.needs_person,
            ),
        )
        await self._store.save_order(changed)
        if decision.kind != order.kind or (decision.needs_person and not order.extras.type_review):
            await self._say(
                case.tenant_id,
                case.id,
                "order_processor",
                "info",
                f"Order {order.number} is now a {KIND_LABEL[decision.kind].lower()}"
                f"{' for now: a person decides its type' if decision.needs_person else ''}. "
                f"{decision.reason}",
            )
        return changed

    async def _file(
        self,
        case: Case,
        order_id: UUID,
        *,
        by_person: bool = False,
        recheck: bool = False,
        alert: bool = True,
    ) -> Case:
        """This fax is for an order that is already open: file it there and raise an alert
        for the order's owner (not when `alert` is False). With `recheck`, an order that is
        not waiting for the doctor checks its documents again too."""
        order = await self._store.get_order(case.tenant_id, order_id)
        if order is None:
            raise ValidationError("that order is not on file")
        if order.state != "open":
            raise ConflictError(
                f"order {order.number} is closed. Documents can be filed on it only after a "
                "manager reopens it."
            )
        case = (
            case.rated("order", "confirmed", f"A person filed this on order {order.number}.")
            if by_person
            else case.rated(
                "order",
                "high",
                f"The same products as order {order.number}, already open. Filed on it.",
            )
        )
        target = await self._store.case_for_order(case.tenant_id, order_id)
        if target is not None and target.id != case.id:
            have = target.field_names
            # The pages filed here are on this case's fax, not the order's: keep which.
            source = case.fax_id if case.fax_id != target.fax_id else None
            merged = replace(
                target,
                documents=(
                    *target.documents,
                    *(replace(d, fax_id=d.fax_id or source) for d in case.documents),
                ),
                values=(
                    *target.values,
                    *(
                        replace(v, fax_id=v.fax_id or source)
                        for v in case.values
                        if v.name not in have
                    ),
                ),
                updated_at=self._now(),
            )
            chasing = target.stage == "documents" and target.state in ("waiting", "needs_person")
            for_payer = await self._reply_for_payer(target)
            if for_payer:
                # The doctor answered what the payer asked for: the authorization goes on.
                merged = replace(
                    merged,
                    state="running",
                    reason=None,
                    detail="",
                    wait_until=None,
                    waiting_for="",
                )
            if chasing:
                merged = replace(
                    merged,
                    stage="qualify",
                    state="running",
                    reason=None,
                    detail="",
                    wait_until=None,
                    waiting_for="",
                    attempts=0,
                ).rated("documents", "high", "The doctor's office sent more documents.")
            if alert:
                merged = replace(merged, marks=merged.marks | {DOCS_FILED_MARK})
            await self._store.save_case(merged)
            await self._say(
                case.tenant_id,
                target.id,
                "order_processor",
                "flag",
                f"A new document arrived for order {order.number} and was filed on it.",
            )
            if alert:
                await self._alert_owner(merged, case, order)
            if chasing:
                # "Doctor not responding" and the like no longer need an answer.
                await self._withdraw(target, "documents", "the doctor's office sent documents")
                await self.advance(case.tenant_id, target.id)
            elif for_payer:
                await self._withdraw(target, "authorization", "the doctor's office sent documents")
                await self._say(
                    case.tenant_id,
                    target.id,
                    "prior_auth_assistant",
                    "done",
                    "The doctor's reply to what the payer asked for was filed.",
                )
                await self.advance(case.tenant_id, target.id)
            elif merged.state == "waiting" and merged.waiting_for == REOPENED_WAIT:
                # A reopened order: the checks run again and are kept.
                await self._rerun(merged, by_person=False)
            elif recheck or merged.state not in ("done", "closed"):
                # New documents can change what qualification finds: an order at or past
                # qualification is checked again every time something is filed on it.
                await self._check_again(merged)
        return replace(
            case,
            state="closed",
            reason=None,
            filed_on=order_id,
            detail=f"Filed on order {order.number}.",
        )

    async def _overlaps(
        self, case: Case, agent: IntakeAgent, orders: Sequence[Order]
    ) -> dict[UUID, str]:
        """Why each of the patient's orders overlaps this fax, in one sentence."""
        fax = await self._store.get_fax(case.tenant_id, case.fax_id)
        found = order_overlaps(
            fax_of(case),
            fax.received_at if fax is not None else case.created_at,
            orders,
            days=agent.settings.overlap_days,
        )
        return {overlap.order.id: overlap.reason for overlap in found}

    async def _alert_owner(self, target: Case, filed: Case, order: Order) -> None:
        """Tell the order's owner that documents were filed on it: an item they acknowledge,
        given to the person the order is assigned to, else left in the queue for "Docs
        filed". The order shows "Docs filed" until it is acknowledged."""
        await self._store.add_item(
            NeedsYou(
                id=new_id(),
                tenant_id=target.tenant_id,
                case_id=target.id,
                reason="docs_filed",
                sub=target.owner,
                stage=target.stage,
                detail=alert_words(order.number, filed.number, filed.documents)[:1000],
                choices=(Choice(ACKNOWLEDGE, "Acknowledge"),),
                created_at=self._now(),
                assigned_to=target.assigned_to,
            )
        )

    async def _reply_for_payer(self, target: Case) -> bool:
        """Whether a fax filed on this order answers what the payer asked for: the order
        waits at authorization for the doctor. The authorization is marked as answered."""
        if target.stage != "authorization" or target.state in ("done", "closed"):
            return False
        auth = current(await self.auths.for_case(target.tenant_id, target.id))
        if auth is None or auth.status != "more_info" or auth.asked_doctor_at is None:
            return False
        await self.auths.save(replace(auth, reply_filed=True, updated_at=self._now()))
        return True

    async def _qualify(self, case: Case, agent: IntakeAgent) -> Case:
        after = next_stage("documents", agent.settings)
        if "qualified_by_hand" in case.marks:
            # Nothing is asked of the doctor any more.
            return replace(
                self._move(self._rate(case, "confirmed", "A person qualified this order."), after),
                missing=(),
            )
        order = await self._order_of(case)
        rule_sets = await self._store.rule_sets(case.tenant_id)
        items = price(
            order.items,
            case.payer_id,
            order.order_date,
            await self._store.fee_lines(case.tenant_id),
        )
        extras = order.extras
        length = case.value("length_of_need")
        if length and length.isdigit() and extras.length_of_need is None:
            # The length of need came with documents sent later.
            extras = replace(extras, length_of_need=int(length))
        order = replace(order, items=items, extras=extras)
        await self._store.save_order(order)
        order = await self._retype(case, agent, order)
        if order.extras.type_review and order.extras.type_by != "person":
            case = self._rate_type(
                case, OrderTypeDecision(order.kind, order.extras.type_reason, True)
            )
        result = qualify(
            items,
            case.payer_id,
            facts_of(case),
            rule_sets,
            case.marked,
            _order_type(order),
            plan_id=case.value("plan_number"),
            known=await self._known(case, order, rule_sets),
        )
        case = replace(case, checks=rule_checks(result), rule_trees=result.trees)
        # The Rx validity checklist and the matrix, kept beside the rule sets' results.
        case = await self._checks_run(case, order, result, rule_sets)
        stopped = await self._wrong_patient(case)
        if stopped is not None:
            return stopped
        case = await self._registry_first(case, order)
        found_npi = registry_npi(case)
        if found_npi and f"{NPI_CONFIRMED}{found_npi}" not in case.marks:
            # The registry confirmed the NPI our directory keeps for the doctor: a person
            # says it is right before it stands in for the doctor's answer.
            return await self._ask(
                case,
                "qualify_by_hand",
                f"The prescription has no NPI. NPI {found_npi} is in our doctor directory and "
                "active in the NPI registry under the same name. Confirm it instead of asking "
                "the doctor, or ask the doctor for it.",
                (NPI_RIGHT, NPI_ASK_DOCTOR_CHOICE, CLOSE),
            )
        rx_problems = rx_missing(case)
        internal = rx_internal(case)
        if internal and not (result.failed or rx_problems or result.to_review):
            # Ours to fix (our physician list, an uncertain reading): a person settles it.
            # It is never asked of the doctor.
            return await self._ask(
                case,
                "qualify_by_hand",
                "The NPI needs a fix on our side, not the doctor's: "
                + "; ".join(f"{item.reason_label}. {item.why}" for item in internal)
                + " Correct our records or the reading, then re-run the checks.",
                QUALIFY_CHOICES,
            )
        if case.checks_run is not None and case.checks_run.rx.warnings:
            # A warning is said, never blocks and is not asked of the doctor by code.
            await self._say(
                case.tenant_id,
                case.id,
                case.owner,
                "info",
                "; ".join(item.problem for item in case.checks_run.rx.warnings) + ".",
            )
        if result.without_rules:
            return await self._ask(
                case,
                "qualify_by_hand",
                f"No qualification rules are loaded for {', '.join(result.without_rules)}.",
                (
                    Choice("qualifies", "It qualifies"),
                    Choice("missing", "Something is missing"),
                    CLOSE,
                ),
            )
        lacking = await self._without_payer_rule(case, order, result, rule_sets)
        if lacking:
            return await self._ask(
                case,
                "qualify_by_hand",
                f"No rule your organization approved covers {', '.join(lacking)} for this "
                "order's payer: only the base Medicare rules apply. A person qualifies it.",
                QUALIFY_CHOICES,
            )
        if result.to_review:
            # A value is there but code cannot judge it: a person answers before anything
            # is asked of the doctor, so the doctor gets one request with everything.
            questions = tuple(
                dict.fromkeys(
                    # A rule's question is named, so the person knows what to answer.
                    f"{check.requirement.label} {check.why}"
                    if check.requirement.kind == "question"
                    else check.why
                    for check in result.to_review
                )
            )
            count = len(questions)
            case = case.rated(
                "qualify",
                "low",
                f"{count} requirement{'s' if count != 1 else ''} need{'s' if count == 1 else ''}"
                " review by a person.",
            )
            return await self._ask(
                case, "finding_needs_review", " ".join(questions)[:1000], FINDING_CHOICES
            )
        if result.failed or rx_problems:
            # An Rx item missing or not valid blocks like a requirement not met, and is
            # asked of the doctor with the rest.
            missing = tuple(dict.fromkeys((*result.missing, *rx_problems)))
            await self._say(
                case.tenant_id,
                case.id,
                case.owner,
                "flag",
                f"{len(missing)} thing{'s' if len(missing) != 1 else ''} missing to qualify.",
            )
            count = len(missing)
            case = case.rated(
                "qualify",
                "low",
                f"{count} requirement{'s' if count != 1 else ''} not met: {', '.join(missing)}.",
            )
            return replace(self._move(case, "documents"), missing=missing)
        await self._say(
            case.tenant_id,
            case.id,
            case.owner,
            "done",
            f"Qualified on {len(result.checks)} checks.",
        )
        used: list[str] = []
        for check in result.checks:
            requirement = check.requirement
            if check.marked or not check.passed:
                # A person's mark is confirmed: its fields do not lower the level. A check
                # not met in an "any of these" block met another way was not used.
                continue
            if requirement.kind == "question":
                used.append(question_name(requirement.key))
            elif requirement.kind == "field":
                used.append(requirement.key)
            elif requirement.kind == "finding":
                used.append(finding_name(requirement.key))
            elif requirement.kind == "signed_within_days":
                used.extend(("signed_date", "order_date"))
        level: Confidence = "high"
        reason = f"Every requirement was met: {len(result.checks)} checks on the documents."
        if used:
            level, reason = fields_level(
                case, dict.fromkeys(used), "Every requirement", "was met from"
            )
        elif result.checks and all(check.marked for check in result.checks):
            level, reason = "confirmed", "A person marked every requirement as met."
        if case.doctor_request.sent_round:
            # The doctor was asked, and what came back qualifies the order. Kept once per
            # round of asking, with the returned form's event of the same round.
            self._tell(
                case.tenant_id,
                DOCTOR_REQUEST_ANSWERED,
                record_type="intake_case",
                record_id=case.id,
                employee="intake",
                subject=_npi_subject(case.value("physician_npi")),
                code="qualified",
                outcome="answered",
                attributes={"checks": len(result.checks)},
                dedupe_key=_answer_key(case),
            )
        await self._paperwork_back(case)
        # The order qualifies: nothing is asked of the doctor any more.
        return replace(self._move(case.rated("qualify", level, reason), after), missing=())

    async def _paperwork_asked(self, case: Case, settings: Settings) -> None:
        """Record on the order's paperwork each document asked of the doctor."""
        if self._paperwork is None or case.order_id is None:
            return
        plan = _reminder_plan(case, settings)
        next_on = (self._now() + timedelta(days=plan.days)).date()
        for document in dict.fromkeys(
            c.key for c in case.checks if c.kind == "document" and not c.passed and c.counts
        ):
            await self._paperwork.asked(
                case.tenant_id,
                case.order_id,
                document,
                how="fax",
                next_on=next_on,
                limit=plan.reminders,
            )

    async def _paperwork_back(self, case: Case) -> None:
        """Record on the order's paperwork each document the order qualified with, and the
        signed date Intake read for the prescription."""
        if self._paperwork is None or case.order_id is None:
            return
        for check in case.checks:
            if check.kind != "document" or not check.passed:
                continue
            found = next((d for d in case.documents if d.kind == check.key), None)
            if found is None:
                continue
            await self._paperwork.came_back(
                case.tenant_id,
                case.order_id,
                check.key,
                # A fax's file is a document with the fax's own id.
                document_id=found.fax_id or case.fax_id,
                signed_on=case.value("signed_date") if check.key == "prescription" else "",
            )

    async def _documents(self, case: Case, agent: IntakeAgent) -> Case:
        settings = agent.settings
        if case.attempts == 0 and case.waiting_for != "doctor":
            # Before the first request goes out: so the order is ready when the documents
            # come back. Kept at once, so a request that then fails does not lose them.
            case = await self._run_ahead(case, agent)
            await self._store.save_case(case)
        choices = (Choice("received", "The documents arrived"), RETRY, CLOSE)
        plan = _reminder_plan(case, settings)
        cancelled = f"{ATTEMPTS_CANCELLED}doctor" in case.marks
        if case.waiting_for == "doctor" and (cancelled or case.attempts > plan.reminders):
            accuracy = await self.accuracy_settings(case.tenant_id)
            if accuracy.after_last_attempt == "close_order" and not cancelled:
                return await self._close_after_attempts(case, plan.reminders + 1)
            return await self._ask(
                case,
                "doctor_not_responding",
                "A person cancelled the remaining reminders to the doctor."
                if cancelled
                else "No reply from the doctor after the reminders.",
                choices,
            )
        if case.doctor_request.skipped:
            # A person chose not to ask the doctor: nothing is sent. The order is settled
            # by hand, or the person sends the request after all from its screen.
            return await self._ask(
                case,
                "qualify_by_hand",
                "A person skipped the request to the doctor: "
                f"{case.doctor_request.skipped} Qualify the order by hand, or send the request "
                "from the order's Request to doctor screen.",
                QUALIFY_CHOICES,
            )
        rule_sets = await self._store.rule_sets(case.tenant_id)
        asked = lines_for(case, rule_sets)
        if not asked:
            return await self._ask(
                case,
                "qualify_by_hand",
                "Every document was taken off the request to the doctor, so nothing is asked. "
                "Qualify the order by hand, or add a document to the request.",
                QUALIFY_CHOICES,
            )
        wanted = ", ".join(line.what for line in asked)
        if may(settings.level(case.owner), "doctor_request") == "stop":
            await self._log(case, "doctor", "fax", "doctor_request", "held", attempt=case.attempts)
        gate = await self._permit(case, agent, "doctor_request", f"Ask the doctor for: {wanted}")
        if gate is not None:
            return gate
        order = await self._order_of(case)
        fax_number = case.value("physician_fax")
        if not fax_number:
            # The fax left the number out: the doctor directory may have it.
            fax_number = await self._directory_fax(case, order)
            if fax_number and case.attempts == 0:
                await self._say(
                    case.tenant_id,
                    case.id,
                    case.owner,
                    "info",
                    "The doctor's fax number came from the doctor directory.",
                )
        if not fax_number:
            return await self._ask(
                case,
                "doctor_not_responding",
                "The fax has no fax number for the doctor's office, and the doctor directory "
                "has none either. Give one to send the request.",
                choices,
            )
        doubt = await self._fax_doubt(case, order, fax_number)
        if doubt:
            return await self._confirm_fax(case, fax_number, doubt)
        stopped = await self._before_fax(case, order, asked, fax_number)
        if stopped is not None:
            return stopped
        if not case.form_reference:
            case = replace(case, form_reference=new_reference(secrets.token_bytes(5)))
            # Kept now, so a reply that comes back at once still finds its order.
            await self._store.save_case(case)
        final = is_final(case.attempts, plan)
        wording, version = await self._wording(case.tenant_id, "doctor_request", "fax")
        request = messages.doctor_request(
            practice=settings.practice_name,
            callback_phone=settings.callback_phone,
            order_number=order.number,
            physician_name=order.physician_name,
            patient_initials=messages.initials(
                case.value("patient_first_name"), case.value("patient_last_name")
            ),
            patient_dob=case.value("patient_dob"),
            missing=tuple(line.what for line in asked),
            prefilled=_on_file(case),
            reminder=case.attempts,
            final=final,
            reference=case.form_reference,
            template=wording,
        )
        attachment: Attachment | None = None
        pages = 0
        if self._outside.forms is not None:
            form = await self._request_form(
                case,
                order,
                settings,
                fax_number,
                rule_sets=rule_sets,
                lines=asked,
                reminder=case.attempts,
                final=final,
            )
            data = await asyncio.to_thread(self._outside.forms.pdf, form)
            attachment = Attachment(form_file_name(form.reference), "application/pdf", data)
            pages = form.page_count
        send = self._doctor_sender(settings.fax_gateway, fax_number, request, attachment)
        reference, fresh = await self._once_new(
            case,
            _request_kind(case),
            case.attempts,
            send,
            send=self._fax_guard(
                "the request to the doctor's office", settings.fax_gateway, attachment
            ),
        )
        if fresh:
            sent = await self._log(
                case,
                "doctor",
                "fax",
                "doctor_request",
                "sent",
                attempt=case.attempts,
                final=final,
                provider_id=reference,
                template_version=version,
                address=fax_number,
            )
            # The outbox shows the pages; a second press of Send sees this round went.
            case = replace(
                case,
                doctor_request=replace(
                    case.doctor_request.with_pages(sent.id, pages),
                    sent_round=_request_kind(case),
                ),
            )
            await self._say(
                case.tenant_id,
                case.id,
                case.owner,
                "done",
                "Final reminder faxed to the doctor."
                if final
                else "Reminder faxed to the doctor."
                if case.attempts
                else "Request faxed to the doctor with the order status form.",
            )
        else:
            await self._say(
                case.tenant_id,
                case.id,
                case.owner,
                "info",
                "This request was already faxed to the doctor. It was not sent again.",
            )
        if fresh:
            await self._paperwork_asked(case, settings)
        if case.attempts == 0 and plan.text_patient:
            # Only with recorded consent, within contact hours (`_courtesy`).
            await self._courtesy(case, agent, "waiting_on_doctor")
        return self._wait(
            replace(case, attempts=case.attempts + 1, reference=reference),
            timedelta(days=plan.days),
            "doctor",
        )

    def _fax_guard(self, what: str, gateway: str, attachment: Attachment | None) -> SendGuard:
        """How a fax send is guarded against a second blind send: by the outgoing fax's
        own record of what it sent, when it keeps one; an email to a fax service cannot be
        looked up."""
        by_mail = bool(gateway) and (
            (attachment is not None and self._outside.email_files is not None)
            or self._outside.email is not None
        )
        found: object = None if by_mail else getattr(self._outside.fax, "sent_reference", None)
        lookup = cast(Callable[[str], str | None], found) if callable(found) else None
        return SendGuard(what, lookup)

    def _doctor_sender(
        self,
        gateway: str,
        fax_number: str,
        request: messages.DoctorRequest,
        attachment: Attachment | None,
    ) -> Callable[[str], str]:
        """How the request leaves: by email to the client's fax service when it has one,
        otherwise by the outgoing fax. The order status form goes with it when printed."""
        mailer = self._outside.email
        files = self._outside.email_files
        if gateway and attachment is not None and files is not None:
            # The client's fax service takes an email to <number><ending> and faxes it.
            def by_service(key: str) -> str:
                return _by_email_with(
                    files, f"{fax_number}{gateway}", request.subject, request.body, attachment
                )

            return by_service
        if gateway and mailer is not None:

            def by_email(key: str) -> str:
                return _by_email(mailer, f"{fax_number}{gateway}", request.subject, request.body)

            return by_email
        sender = _need(self._outside.fax, "Outgoing fax")

        def by_fax(key: str) -> str:
            return sender.send(
                to_number=fax_number,
                subject=request.subject,
                body=request.body,
                idempotency_key=key,
                attachment=attachment,
            )

        return by_fax

    def status_form(
        self,
        case: Case,
        order: Order,
        settings: Settings,
        fax_number: str,
        *,
        reminder: int = 0,
        final: bool = False,
    ) -> OrderStatusForm:
        """The order status form for what the doctor is asked for now."""
        return order_status_form(
            client_name=settings.practice_name,
            client_phone=settings.callback_phone,
            client_fax=settings.return_fax,
            doctor_name=order.physician_name,
            doctor_fax=fax_number,
            reference=case.form_reference,
            date=_local_date(self._now(), settings),
            patient_initials=messages.initials(
                case.value("patient_first_name"), case.value("patient_last_name")
            ),
            patient_dob=case.value("patient_dob"),
            order_number=order.number,
            missing=case.missing,
            length_of_need_labels=(
                check.label
                for check in case.checks
                if check.kind == "field" and check.key == LENGTH_OF_NEED
            ),
            on_file=_on_file(case),
            reminder=reminder,
            final=final,
        )

    async def form_for(self, tenant_id: UUID, case_id: UUID) -> tuple[str, bytes]:
        """The order status form as it stands, to download. The order gets its reference
        now if it has none yet."""
        printer = self._outside.forms
        if printer is None:
            raise ValidationError("Printing the order status form is not set up.")
        agent = await self._agent(tenant_id)
        case = await self._case(tenant_id, case_id)
        if not case.missing:
            raise ValidationError("Nothing is asked of the doctor on this order.")
        order = await self._order_of(case)
        if not case.form_reference:
            case = replace(case, form_reference=new_reference(secrets.token_bytes(5)))
            await self._store.save_case(case)
        fax_number = case.value("physician_fax") or await self._directory_fax(case, order)
        rule_sets = await self._store.rule_sets(tenant_id)
        if lines_for(case, rule_sets):
            # The whole request as it would go: cover sheet, reasons, written order, CMN.
            form = await self._request_form(
                case, order, agent.settings, fax_number, rule_sets=rule_sets
            )
        else:
            form = self.status_form(case, order, agent.settings, fax_number)
        return form_file_name(form.reference), await asyncio.to_thread(printer.pdf, form)

    # ---- the "Request to doctor" screen -------------------------------------------------

    async def _request_form(
        self,
        case: Case,
        order: Order,
        settings: Settings,
        fax_number: str,
        *,
        rule_sets: Sequence[RuleSet],
        lines: Sequence[RequestLine] | None = None,
        reminder: int = 0,
        final: bool = False,
    ) -> OrderStatusForm:
        """Every page of the request, as the step sends it and the screen shows it."""
        note, _version = await self._wording(case.tenant_id, "doctor_cover_note", "fax")
        names = await self.item_names(case.tenant_id, [(case, order)])
        return request_form(
            case,
            order,
            settings,
            fax_number,
            rule_sets=rule_sets,
            note_template=note,
            date=_local_date(self._now(), settings),
            lines=lines,
            reminder=reminder,
            final=final,
            on_file=_on_file(case),
            names=names.get(order.id, {}),
        )

    async def item_names(
        self, tenant_id: UUID, pairs: Sequence[tuple[Case, Order]]
    ) -> dict[UUID, dict[str, str]]:
        """By order id, each item's name: the catalogue item, the fax's words, else CMS's
        short description (P30). For staff screens, the doctor's form and the patient's
        estimate; never for a patient message (P19)."""
        return await names_of_items(self._store, self.catalogue, tenant_id, pairs)

    async def request_view(self, tenant_id: UUID, case_id: UUID) -> RequestView:
        """The request to the doctor as it stands: the lines written by code (each marked
        when a person removed it), the lines a person added, the cover note, and a picture
        of every page. Nothing is sent and nothing is saved, except a reference for an
        order that has none yet, so the preview shows the one that will go."""
        agent = await self._agent(tenant_id)
        case = await self._case(tenant_id, case_id)
        rule_sets = await self._store.rule_sets(tenant_id)
        # Only an order at missing documents asks the doctor for anything.
        asking = bool(case.missing) and case.state not in ("done", "closed")
        written = rule_lines(case, rule_sets) if asking else ()
        sending = lines_to_send(written, case.doctor_request) if asking else ()
        pictures: tuple[bytes, ...] = ()
        pages = 0
        fax_number = ""
        problem = ""
        prefers = ""
        order = await self._store.get_order(tenant_id, case.order_id) if case.order_id else None
        if order is not None:
            fax_number = case.value("physician_fax") or await self._directory_fax(case, order)
            prefers = await self._doctor_prefers(case, order)
        if not sending:
            problem = "Nothing is asked of the doctor on this order."
        elif order is None:
            problem = "The order is not made yet, so the request cannot be shown."
        elif self._outside.forms is None:
            problem = "Printing the request is not set up."
        else:
            if not case.form_reference:
                case = replace(case, form_reference=new_reference(secrets.token_bytes(5)))
                await self._store.save_case(case)
            form = await self._request_form(
                case, order, agent.settings, fax_number, rule_sets=rule_sets, lines=sending
            )
            pictures = tuple(await asyncio.to_thread(self._outside.forms.pngs, form))
            pages = form.page_count
        note, _version = await self._wording(tenant_id, "doctor_cover_note", "fax")
        return RequestView(
            case=case,
            written=written,
            sending=sending,
            pages=pictures,
            page_count=pages,
            fax_number=fax_number,
            default_note=cover_note(
                replace(case, doctor_request=replace(case.doctor_request, cover_note="")),
                agent.settings,
                note,
                order.number if order else "",
                pages,
            ),
            problem=problem,
            already_sent=case.waiting_for == "doctor" and not _new_round(case),
            next_reminder=case.wait_until if case.waiting_for == "doctor" else None,
            plan=_reminder_plan(case, agent.settings),
            upcoming=self._upcoming(case, agent.settings) if asking else (),
            doctor_prefers=prefers,
        )

    def _upcoming(self, case: Case, settings: Settings) -> tuple[PlannedStep, ...]:
        """The faxes still to go and the day a person is asked, in the client's days. Before
        the first fax, from today; while waiting, from the day the order wakes."""
        plan = _reminder_plan(case, settings)
        where = zone(settings.time_zone)
        waiting = case.waiting_for == "doctor" and case.wait_until is not None
        when = case.wait_until if waiting and case.wait_until is not None else self._now()
        return schedule(case.attempts if waiting else 0, when.astimezone(where).date(), plan)

    async def edit_request(
        self,
        tenant_id: UUID,
        case_id: UUID,
        *,
        by: UUID,
        add: tuple[str, str] | None = None,
        remove: str = "",
        restore: str = "",
        note: str | None = None,
        follow_up: tuple[int | None, int | None] | None = None,
        text_patient: Literal["on", "off", "default", ""] = "",
    ) -> Case:
        """A person adds a document to ask for (a kind and their reason), removes a line,
        puts a removed line back, or changes the cover note. Or sets this order's reminders
        and days (`follow_up`; None in either is the client's setting) or whether the patient
        is texted that we are waiting on their doctor. Kept for the next request; nothing is
        sent here."""
        case = await self._store.lock_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        if case.state in ("done", "closed"):
            raise ConflictError("this order is closed")
        edits = case.doctor_request
        if add is not None:
            if len(edits.added) >= MAX_ADDED:
                raise ValidationError(f"a request can have at most {MAX_ADDED} added documents")
            line = AddedLine(
                id=secrets.token_hex(4),
                document=requestable(add[0]),
                reason=clean_reason(add[1]),
                by=by,
                at=self._now(),
            )
            edits = replace(edits, added=(*edits.added, line))
            said = f"Added to the request to the doctor: {DOCUMENT_LABEL[line.document]}."
        elif remove.startswith("person:"):
            kept = tuple(a for a in edits.added if f"person:{a.id}" != remove)
            if len(kept) == len(edits.added):
                raise ValidationError("that line is not on the request")
            edits = replace(edits, added=kept)
            said = "A document a person added was taken off the request to the doctor."
        elif remove:
            edits = replace(edits, removed=edits.removed | {remove[:300]})
            said = "A line was taken off the request to the doctor."
        elif restore:
            edits = replace(edits, removed=edits.removed - {restore})
            said = "A line was put back on the request to the doctor."
        elif note is not None:
            edits = replace(edits, cover_note=clean_cover_note(note))
            said = (
                "The cover note of the request was changed."
                if edits.cover_note
                else "The cover note of the request is your template's again."
            )
        elif follow_up is not None:
            count, days = clean_override(*follow_up)
            settings = (await self._agent(tenant_id)).settings
            before = _reminder_plan(case, settings).days
            edits = replace(edits, reminders=count, reminder_days=days)
            said = (
                "The reminders for this order are the client's settings again."
                if count is None and days is None
                else "The reminders for this order were changed: "
                f"{'the setting' if count is None else count} reminders, "
                f"{'the setting' if days is None else days} days apart."
            )
            moved = self.moved_reminder(replace(case, doctor_request=edits), before, settings)
            if moved is not None:
                case = replace(case, wait_until=moved[0].wait_until)
                said = f"{said} {moved[1]}"
        elif text_patient:
            chosen = {"on": True, "off": False}.get(text_patient)
            edits = replace(edits, text_patient=chosen)
            said = (
                "The patient will be texted that we are waiting on their doctor, with consent."
                if chosen
                else "The patient will not be texted that we are waiting on their doctor."
                if chosen is False
                else "Texting the patient while we wait on the doctor follows the setting again."
            )
        else:
            raise ValidationError("say what to change on the request")
        case = replace(case, doctor_request=edits, updated_at=self._now())
        await self._store.save_case(case)
        await self._say(tenant_id, case.id, "document_chaser", "info", said)
        return case

    def moved_reminder(
        self, case: Case, old_days: int, settings: Settings
    ) -> tuple[Case, str] | None:
        """When the days between doctor reminders change (this order's or the client's), a
        reminder already waiting moves to the time the last fax went plus the new days; one
        that is overdue goes out on the next pass. Returns the case with its new wait (not
        saved) and the activity line that says so, or None when nothing waits or nothing
        moved."""
        if case.state != "waiting" or case.waiting_for != "doctor" or case.wait_until is None:
            return None
        now = self._now()
        moved = moved_wait(case.wait_until, old_days, _reminder_plan(case, settings).days, now)
        if moved is None or moved == case.wait_until:
            return None
        said = (
            "The waiting reminder to the doctor is overdue with the new days: it goes out "
            "on the next pass."
            if moved <= now
            else f"The waiting reminder to the doctor moved to {_clock_words(moved, settings)}."
        )
        return replace(case, wait_until=moved), said

    async def skip_request(self, tenant_id: UUID, case_id: UUID, *, by: UUID, reason: str) -> Case:
        """A person chooses not to send the request, with a reason. Nothing is sent; the
        order asks a person to qualify it by hand."""
        case = await self._store.lock_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        if case.stage != "documents" or case.state in ("done", "closed"):
            raise ValidationError("This order is not waiting for documents from the doctor.")
        why = clean_reason(reason)
        case = replace(
            case,
            doctor_request=replace(
                case.doctor_request, skipped=why, skipped_by=by, skipped_at=self._now()
            ),
            state="running",
            wait_until=None,
            updated_at=self._now(),
        )
        await self._store.save_case(case)
        await self._say(
            tenant_id, case.id, "document_chaser", "info", f"A person skipped the request: {why}"
        )
        return await self.advance(tenant_id, case_id)

    async def send_request(self, tenant_id: UUID, case_id: UUID, *, by: UUID) -> Case:
        """A person asks for the request to go now. It goes through the same step as when
        Intake sends it: the team member's level (Shadow sends nothing), the check of the
        doctor's fax number, and the record that sends a request once only. A request that
        already went, with nothing changed since, is not sent again."""
        case = await self._store.lock_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        if case.stage != "documents" or case.state in ("done", "closed"):
            raise ValidationError("This order is not waiting for documents from the doctor.")
        if case.waiting_for == "doctor" and not _new_round(case):
            settings = (await self._agent(tenant_id)).settings
            day = _local_date(case.wait_until, settings) if case.wait_until else ""
            when = f" The next reminder goes on {day}." if day else ""
            raise ValidationError(
                f"This request was already sent. It is not sent twice.{when} Add or remove a "
                "document to send a new request."
            )
        if case.doctor_request.skipped:
            for item in await self._store.items(tenant_id, case_id=case.id):
                if item.state == "open" and item.reason == "qualify_by_hand":
                    await self._store.save_item(
                        replace(item, state="withdrawn", resolved_at=self._now())
                    )
        fresh_round = case.waiting_for == "doctor"
        case = replace(
            case,
            doctor_request=replace(
                case.doctor_request, skipped="", skipped_by=None, skipped_at=None
            ),
            state="running",
            reason=None,
            detail="",
            wait_until=None,
            waiting_for="",
            attempts=0 if fresh_round else case.attempts,
            marks=frozenset(m for m in case.marks if m != f"{ATTEMPTS_CANCELLED}doctor"),
            updated_at=self._now(),
        )
        await self._store.save_case(case)
        await self._say(tenant_id, case.id, "document_chaser", "info", "A person sent the request.")
        return await self.advance(tenant_id, case_id)

    async def compliance_request(
        self,
        tenant_id: UUID,
        case_id: UUID,
        lines: Sequence[str],
        *,
        key: str,
        by_person: bool = True,
    ) -> SentMessage:
        """Ask the doctor for what an order needs to keep being supplied: a new
        prescription, clinical notes, records to renew an authorization. It goes the same
        way as a request for missing documents, with the order status form, and the same
        team member's level decides: at Shadow nothing is sent. `key` names the rows asked
        for; the timeline keeps it so a row is not asked twice too soon."""
        agent = await self._agent(tenant_id)
        settings = agent.settings
        case = await self._case(tenant_id, case_id)
        if not lines:
            raise ValidationError("choose what to ask the doctor for")
        wanted = tuple(lines)
        if may(settings.level("document_chaser"), "doctor_request") == "stop":
            await self._say(
                tenant_id,
                case.id,
                "document_chaser",
                "shadow",
                "Shadow: would now ask the doctor for renewal documents.",
            )
            return await self._log(case, "doctor", "fax", "compliance_request", "held", key=key)
        accuracy = await self.accuracy_settings(tenant_id)
        if not by_person and waits_for_person(
            settings.level("document_chaser"), "doctor_fax", accuracy
        ):
            # Sent on the background pass without a person: at Suggest with the doctor fax
            # permission off, it waits for a person to send it from the monitor.
            await self._say(
                tenant_id,
                case.id,
                "document_chaser",
                "info",
                "The renewal request waits for a person: the send permission for doctor "
                "faxes is off at Suggest.",
            )
            return await self._log(
                case,
                "doctor",
                "fax",
                "compliance_request",
                "held",
                key=key,
                problem="Waits for a person: the doctor fax permission is off at Suggest.",
            )
        order = await self._order_of(case)
        fax_number = case.value("physician_fax") or await self._directory_fax(case, order)
        if not fax_number:
            raise ValidationError(
                "This order has no fax number for the doctor, and the doctor directory has "
                "none either. Add one on the order first."
            )
        doubt = await self._fax_doubt(case, order, fax_number)
        if doubt:
            # A person asked for this send: they are told, and an item shows both numbers.
            # Once the number is confirmed or corrected there, the request can be sent.
            digits = normalise("phone", fax_number) or fax_number
            await self._store.save_case(replace(case, marks=case.marks | {f"{FAX_ASKED}{digits}"}))
            if await self._open_item(case, case.stage, "confirm_fax_number") is None:
                await self._store.add_item(
                    NeedsYou(
                        id=new_id(),
                        tenant_id=case.tenant_id,
                        case_id=case.id,
                        reason="confirm_fax_number",
                        sub="document_chaser",
                        stage=case.stage,
                        detail=doubt,
                        choices=(FAX_RIGHT, FAX_CORRECTED),
                        created_at=self._now(),
                    )
                )
            raise ValidationError(
                "Confirm the doctor's fax number first: it was not read with high confidence "
                "and is not the number in the directory. See the order's items."
            )
        if not case.form_reference:
            case = replace(case, form_reference=new_reference(secrets.token_bytes(5)))
            await self._store.save_case(case)
        asking = replace(case, missing=wanted, checks=())
        wording, version = await self._wording(tenant_id, "compliance_request", "fax")
        request = messages.doctor_request(
            practice=settings.practice_name,
            callback_phone=settings.callback_phone,
            order_number=order.number,
            physician_name=order.physician_name,
            patient_initials=messages.initials(
                case.value("patient_first_name"), case.value("patient_last_name")
            ),
            patient_dob=case.value("patient_dob"),
            missing=wanted,
            prefilled=_on_file(case),
            reference=case.form_reference,
            template=wording,
            kind="compliance_request",
        )
        attachment: Attachment | None = None
        if self._outside.forms is not None:
            form = self.status_form(asking, order, settings, fax_number)
            data = await asyncio.to_thread(self._outside.forms.pdf, form)
            attachment = Attachment(form_file_name(form.reference), "application/pdf", data)
        digest = hashlib.sha256(f"{key}#{self._now().date()}".encode()).hexdigest()[:12]
        try:
            # Inside the try: with no way to send at all, the request is recorded as not
            # connected and the person is told, like any other failure to send.
            send = self._doctor_sender(settings.fax_gateway, fax_number, request, attachment)
            reference = await self._once(
                case,
                f"compliance:{digest}",
                0,
                send,
                send=self._fax_guard(
                    "the renewal request to the doctor's office", settings.fax_gateway, attachment
                ),
            )
        except OutsideSystemError as error:
            await self._log(
                case,
                "doctor",
                "fax",
                "compliance_request",
                "not_connected" if isinstance(error, NotConnected) else "failed",
                key=key,
                problem=str(error),
                template_version=version,
            )
            raise ValidationError(f"The request was not sent: {error}") from error
        sent = await self._log(
            case,
            "doctor",
            "fax",
            "compliance_request",
            "sent",
            provider_id=reference,
            template_version=version,
            key=key,
        )
        count = len(wanted)
        await self._say(
            tenant_id,
            case.id,
            "document_chaser",
            "done",
            f"Asked the doctor for {count} renewal document{'s' if count != 1 else ''} "
            "with the order status form.",
        )
        return sent

    async def _eligibility(self, case: Case, agent: IntakeAgent) -> Case:
        if "eligibility_ok" in case.marks:
            return await self._next(
                self._rate(case, "confirmed", "A person verified the coverage."), agent, ""
            )
        if "eligibility_phone" in case.marks and case.coverage and case.coverage.source == "phone":
            return await self._by_phone(case, agent, case.coverage)
        ahead = case.checked_ahead("eligibility", self._now())
        if ahead is not None and ahead.ok and case.coverage is not None:
            return await self._next(
                case, agent, "Eligibility was checked ahead while waiting for documents."
            )
        if ahead is not None and not ahead.ok and await self._open_item(case, "eligibility"):
            return await self._ask(case, "insurance_problem", ahead.detail, INSURANCE_CHOICES)
        case, checked = await self._check_eligibility(case, agent)
        if checked.kind == "unanswered" and case.retries < len(RETRY_AFTER):
            raise OutsideSystemError(checked.detail)
        if checked.kind == "unanswered":
            # No payer answered at all: a Voice AI call to the payer's line may.
            return await self._ask_with_call(
                case, "insurance_problem", checked.detail, checked.choices, "payer_benefits"
            )
        if checked.kind != "ok":
            return await self._ask(case, "insurance_problem", checked.detail, checked.choices)
        return await self._next(case, agent, "Eligibility verified.")

    async def _by_phone(self, case: Case, agent: IntakeAgent, coverage: Coverage) -> Case:
        """A person called the payer and recorded what it said."""
        if not coverage.active:
            return await self._ask(
                replace(case, marks=case.marks - {"eligibility_phone"}),
                "insurance_problem",
                "A person called the payer: the coverage is not active.",
                INSURANCE_CHOICES,
            )
        order = await self._order_of(case)
        allowed = await self._allowed(case, order.items, coverage.payer_id, order.order_date)
        case = replace(case, share_cents=patient_share_cents(order.items, coverage, allowed))
        return await self._next(
            self._rate(case, "confirmed", "A person verified the coverage by phone."),
            agent,
            "Coverage verified by phone.",
        )

    async def _check_eligibility(self, case: Case, agent: IntakeAgent) -> tuple[Case, _Checked]:
        """Try the closest payers, best match first, up to the client's number of attempts.

        Each attempt is recorded with its payer, how close the match was and what came back.
        Returns the case with the attempts, the coverage found and the eligibility rating,
        and whether a person is needed. Only reads: nothing is written outside.
        """
        limit = agent.settings.eligibility_attempts
        payers = await self.payers.all(case.tenant_id)
        if "payer_chosen" in case.marks:
            guesses = [PayerGuess(p, 1.0) for p in payers if p.payer_id == case.payer_id][:1]
        else:
            guesses = list(
                match_payers(
                    case.value("payer_name"),
                    payers,
                    limit,
                    state=case.value("patient_state"),
                    member_id=case.value("member_id"),
                )
            )
        if not guesses:
            return replace(case, eligibility_tries=()), _Checked(
                "problem", "The insurance on the fax was not recognised."
            )
        checks = self._checks
        checker = None if checks is not None else _need(self._outside.eligibility, "Eligibility")
        provider = await self.billing_provider(agent, case)
        order = await self._order_of(case)
        tries: list[EligibilityAttempt] = []
        failures: list[str] = []
        found: tuple[Coverage, PayerGuess, bool] | None = None
        inactive: Coverage | None = None
        by_hand = ""
        rejected = ""
        decided: EligibilityOutcome | None = None
        pending = False
        for guess in guesses:
            payer = guess.payer
            outcome_check: UUID | None = None
            try:
                if checks is not None:
                    outcome = await checks.check(
                        case.tenant_id,
                        EligibilityAsk(
                            payer_id=payer.payer_id,
                            member_id=case.value("member_id"),
                            first_name=case.value("patient_first_name"),
                            last_name=case.value("patient_last_name"),
                            birth_date=case.value("patient_dob"),
                            provider_npi=provider.npi,
                            case_id=case.id,
                            contact_id=case.patient_id,
                        ),
                    )
                    if outcome.state == "pending":
                        pending = True
                        raise NoAnswer(outcome.detail or "The payer has not answered yet.")
                    if outcome.state == "rejected":
                        # Refused as sent: another payer is not tried, and asking again
                        # would send the same request. A person is told why.
                        rejected = outcome.detail or "The eligibility request was rejected."
                        tries.append(
                            EligibilityAttempt(
                                payer.payer_id, payer.name, guess.score, "error", guess.reason_words
                            )
                        )
                        break
                    if outcome.state in ("failed", "needs_person"):
                        if outcome.state == "needs_person":
                            by_hand = by_hand or outcome.detail
                        raise OutsideSystemError(outcome.detail or "The check failed.")
                    answer = outcome.answer or EligibilityAnswer(found=False)
                    outcome_check = outcome.check_id
                    decided = outcome if outcome.answer is not None else decided
                else:
                    assert checker is not None
                    answer = await asyncio.to_thread(
                        checker.check,
                        EligibilityRequest(
                            payer_id=payer.payer_id,
                            member_id=case.value("member_id"),
                            first_name=case.value("patient_first_name"),
                            last_name=case.value("patient_last_name"),
                            birth_date=case.value("patient_dob"),
                            hcpcs=tuple(item.hcpcs for item in order.items),
                            provider_npi=provider.npi,
                        ),
                    )
            except NotConnected:
                raise
            except OutsideSystemError as error:
                result: AttemptResult = "no_answer" if isinstance(error, NoAnswer) else "error"
                tries.append(
                    EligibilityAttempt(
                        payer.payer_id, payer.name, guess.score, result, guess.reason_words
                    )
                )
                failures.append(str(error)[:300])
                if pending:
                    # A check still pending with this payer: the next payer is not tried
                    # until it answers. The step is tried again later.
                    break
                continue
            if not answer.found:
                tries.append(
                    EligibilityAttempt(
                        payer.payer_id, payer.name, guess.score, "not_found", guess.reason_words
                    )
                )
                continue
            coverage = Coverage(
                payer_id=payer.payer_id,
                active=answer.active,
                covered=answer.covered,
                in_network=answer.in_network,
                copay_cents=answer.copay_cents,
                coinsurance_percent=answer.coinsurance_percent,
                deductible_remaining_cents=answer.deductible_remaining_cents,
                plan_name=answer.plan_name,
                reference=answer.reference,
                out_of_pocket_remaining_cents=answer.out_of_pocket_remaining_cents,
                raw=answer.raw,
                check_id=outcome_check,
            )
            if not answer.active:
                tries.append(
                    EligibilityAttempt(
                        payer.payer_id, payer.name, guess.score, "inactive", guess.reason_words
                    )
                )
                inactive = inactive or coverage
                continue
            tries.append(
                EligibilityAttempt(
                    payer.payer_id, payer.name, guess.score, "active", guess.reason_words
                )
            )
            found = (coverage, guess, answer.simulated)
            break
        case = replace(case, eligibility_tries=tuple(tries))
        if decided is not None:
            # Coverage's named facts of the answer, kept sealed for the client's process.
            case = replace(case, eligibility_facts=dict(decided.facts))
        if found is None:
            if inactive is not None:
                case = replace(case, coverage=inactive)
            if rejected and inactive is None:
                return case, _Checked("problem", rejected)
            if by_hand and inactive is None:
                return case, _Checked("problem", f"Check the coverage by hand: {by_hand}")
            return case, _not_confirmed(tries, failures)
        coverage, guess, simulated = found
        items = order.items
        if coverage.payer_id != case.payer_id:
            items = price(
                items,
                coverage.payer_id,
                order.order_date,
                await self._store.fee_lines(case.tenant_id),
            )
        await self._store.save_order(replace(order, payer_id=coverage.payer_id, items=items))
        case = replace(
            case,
            payer_id=coverage.payer_id,
            coverage=coverage,
            share_cents=patient_share_cents(
                items,
                coverage,
                await self._allowed(case, items, coverage.payer_id, order.order_date),
            ),
        )
        problem = coverage_problem(coverage)
        if problem:
            return case, _Checked("problem", f"{problem[:1].upper()}{problem[1:]}.")
        case, conflicted = await self._benefits(case, coverage)
        if conflicted is not None:
            return case, conflicted
        if checks is not None and decided is not None:
            held = await self._decided_by_level(case, agent, decided)
            if held is not None:
                return case, held
            if decided.clear and agent.settings.level("eligibility_checker") == "automatic":
                # Automatic and clear: the verification note is saved on the order now.
                case = await self._keep_verification_note(case, None)
        if simulated:
            rating: tuple[Confidence, str] = (
                "medium",
                "The answer came from a stand-in, not from the payer's system.",
            )
        elif guess.score < 1.0:
            rating = (
                "medium",
                "The payer's system answered, but the payer was matched by a close name, "
                "not by its ID or exact name.",
            )
        else:
            rating = ("high", "The payer's system answered and the plan is active.")
        return self._rate_stage(case, "eligibility", *rating), _Checked("ok")

    async def _benefits(self, case: Case, coverage: Coverage) -> tuple[Case, _Checked | None]:
        """The named conflicting-benefits flag: where the answer's benefits disagree with
        each other or with coverage's facts for the same check (read only). Kept among the
        case's eligibility facts and said; it blocks only when the organization chose so."""
        found = benefit_conflicts(
            BenefitsSeen(
                active=coverage.active,
                covered=coverage.covered,
                in_network=coverage.in_network,
                deductible_remaining_cents=coverage.deductible_remaining_cents,
                out_of_pocket_remaining_cents=coverage.out_of_pocket_remaining_cents,
                copay_cents=coverage.copay_cents,
                coinsurance_percent=coverage.coinsurance_percent,
            ),
            case.eligibility_facts,
        )
        facts = {k: v for k, v in case.eligibility_facts.items() if k != BENEFIT_CONFLICTS_FACT}
        if found:
            facts[BENEFIT_CONFLICTS_FACT] = list(found)
        case = replace(case, eligibility_facts=facts)
        if not found:
            return case, None
        accuracy = await self.accuracy_settings(case.tenant_id)
        words_ = "Conflicting benefits: " + " ".join(found)
        if accuracy.conflicting_benefits == "block":
            return case, _Checked("problem", words_)
        await self._say(
            case.tenant_id, case.id, "eligibility_checker", "flag", f"Warning: {words_}"[:1000]
        )
        return case, None

    async def _decided_by_level(
        self, case: Case, agent: IntakeAgent, outcome: EligibilityOutcome
    ) -> _Checked | None:
        """Coverage's decision on the answer, by Eligibility Checker's level. Shadow: shown
        on the activity, and the case goes on as before. Suggest: a clear answer waits for a
        person to approve it. Automatic: a clear answer is used. An unclear answer always
        goes to a person with the reasons. None: go on."""
        level = agent.settings.level("eligibility_checker")
        why = " ".join(outcome.reasons)
        if level == "shadow":
            await self._say(
                case.tenant_id,
                case.id,
                "eligibility_checker",
                "shadow",
                f"Eligibility answer checked by code: {'clear' if outcome.clear else 'not clear'}."
                + (f" {why}" if why else ""),
            )
            return None
        if not outcome.clear:
            return _Checked("problem", f"The eligibility answer is not clear. {why}".strip())
        if level == "suggest":
            return _Checked(
                "problem",
                "Eligibility found active coverage. Approve the result to use it.",
                APPROVE_CHOICES,
            )
        return None

    async def _same_similar(self, case: Case, agent: IntakeAgent) -> Case:
        order = await self._order_of(case)
        if "same_similar_ok" in case.marks:
            return await self._next(
                self._rate(case, "confirmed", "A person chose to go ahead after the check."),
                agent,
                "",
            )
        if not order.new_setup:
            return await self._next(
                self._rate(case, "high", "Not a new setup, so no check is needed."), agent, ""
            )
        skip = (await self.intake_options(case.tenant_id)).same_similar_skip(case.payer_id)
        if skip:
            return await self._next(
                self._rate(case, "high", f"Same or Similar does not apply to this payer: {skip}"),
                agent,
                "Same or Similar does not apply to this payer.",
            )
        ahead = case.checked_ahead("same_similar", self._now())
        if ahead is not None and ahead.ok:
            return await self._next(
                case, agent, "Same or Similar was checked ahead while waiting for documents."
            )
        recorded = case.same_similar_check is not None and case.same_similar_check.by_person
        if ahead is not None and (recorded or await self._open_item(case, "same_similar")):
            # Found ahead, or a person recorded a found result (P31): a person decides.
            return await self._ask(case, "same_similar", ahead.detail, SAME_SIMILAR_CHOICES)
        case, found, similar = await self._check_same_similar(case, order)
        if similar:
            return await self._ask(case, "same_similar", found, SAME_SIMILAR_CHOICES)
        return await self._next(case, agent, "Same or Similar checked: none found.")

    async def _check_same_similar(self, case: Case, order: Order) -> tuple[Case, str, bool]:
        """Ask whether the payer already paid for the same or a similar item. Only reads."""
        checker = _need(self._outside.same_similar, "The Same or Similar check")
        if isinstance(checker, ClientSameOrSimilar):
            # Per client (the browser worker with the client's own portal login).
            payer = next(
                (p for p in await self.payers.all(case.tenant_id) if p.payer_id == case.payer_id),
                None,
            )
            answer = await checker.lookup_for(
                tenant_id=case.tenant_id,
                case_id=case.id,
                medicare=payer is not None and payer.medicare,
                state=case.value("patient_state"),
                first_name=case.value("patient_first_name"),
                last_name=case.value("patient_last_name"),
                payer_id=case.payer_id,
                member_id=case.value("member_id"),
                birth_date=case.value("patient_dob"),
                hcpcs=[item.hcpcs for item in order.items],
            )
        else:
            answer = await asyncio.to_thread(
                checker.lookup,
                payer_id=case.payer_id,
                member_id=case.value("member_id"),
                birth_date=case.value("patient_dob"),
                hcpcs=[item.hcpcs for item in order.items],
            )
        found = answer.detail or (
            "A similar item was found." if answer.similar_found else "None found."
        )
        await self._store.save_order(replace(order, same_similar=found))
        # The result with where and when it was found, on the order and the patient's file.
        source = answer.source or (
            "The payer's portal" if isinstance(checker, ClientSameOrSimilar) else "Payer check"
        )
        kept = SameSimilarResult(
            similar_found=answer.similar_found,
            detail=found,
            source=source,
            checked_at=self._now(),
            codes=tuple(item.hcpcs for item in order.items),
            years=SAME_SIMILAR_YEARS,
            reference=answer.reference,
            case_number=case.number,
        )
        case = replace(case, same_similar_check=kept)
        if await self.patients.keep_same_similar(case.tenant_id, order.patient_id, kept):
            await self._say(
                case.tenant_id,
                case.id,
                "prior_auth_assistant",
                "info",
                f"Same or Similar result saved to the patient's file ({source}).",
            )
        # What the check found, for the client's process conditions.
        seen = "process:ss:found" if answer.similar_found else "process:ss:none"
        case = replace(case, marks=(case.marks - {"process:ss:found", "process:ss:none"}) | {seen})
        if not answer.similar_found:
            case = self._rate_stage(
                case, "same_similar", "high", "The check answered: no similar item on record."
            )
        return case, found, answer.similar_found

    async def record_same_similar(
        self, tenant_id: UUID, case_id: UUID, result: SameSimilarResult, *, by: UUID
    ) -> Case:
        """Keep a Same or Similar result a person got themselves (by phone or from a portal)
        the same way as one the check answered: on the order, on the case and on the
        patient's file. It settles the step like an automatic result (decision P31): clear
        lets the order go on; found asks a person whether to go ahead."""
        case = await self._store.lock_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        if case.order_id is None:
            raise ValidationError("there is no order to record this on yet")
        if case.state == "closed":
            raise ValidationError("this order is closed")
        order = await self._order_of(case)
        now = self._now()
        kept = replace(result, case_number=case.number)
        await self._store.save_order(replace(order, same_similar=kept.detail))
        seen = "process:ss:found" if kept.similar_found else "process:ss:none"
        check = case.ahead_check("same_similar", now, not kept.similar_found, kept.detail)
        case = replace(
            case,
            same_similar_check=kept,
            marks=(case.marks - {"process:ss:found", "process:ss:none"}) | {seen},
        ).with_ahead(check)
        if not kept.similar_found:
            case = self._rate_stage(
                case, "same_similar", "confirmed", "A person recorded the check: none found."
            )
        on_file = await self.patients.keep_same_similar(tenant_id, order.patient_id, kept)
        await self._say(
            tenant_id,
            case.id,
            "prior_auth_assistant",
            "info",
            f"Same or Similar result recorded by a person ({kept.source}): {kept.result_label}."
            + (" Saved to the patient's file." if on_file else ""),
        )
        # What waited on the check is settled; a found item stays for a person's decision.
        for item in await self._store.items(tenant_id, case_id=case.id):
            if item.state != "open" or item.stage != "same_similar":
                continue
            if item.reason == "same_similar" and kept.similar_found:
                continue
            await self._store.save_item(
                replace(
                    item, state="resolved", resolved_at=now, resolved_by=by, resolution="recorded"
                )
            )
        here = case.stage == "same_similar" and case.state in ("needs_person", "waiting")
        if here and not (kept.similar_found and case.reason == "same_similar"):
            await self._store.save_case(
                replace(case, state="running", reason=None, detail="", updated_at=now)
            )
            return await self.advance(tenant_id, case.id)
        if kept.similar_found and order.new_setup:
            plan = await self.processes.plan(case, await self._agent(tenant_id))
            settings = plan.agent.settings
            if settings.runs("same_similar") and position(case.stage, settings) < position(
                "same_similar", settings
            ):
                await self._raise_ahead(
                    case, "same_similar", "same_similar", kept.detail, SAME_SIMILAR_CHOICES
                )
        case = replace(case, updated_at=now)
        await self._store.save_case(case)
        return case

    # ---- checks run ahead while waiting for documents -------------------------------

    async def _run_ahead(self, case: Case, agent: IntakeAgent) -> Case:
        """While the order waits for the doctor, run the checks that only read: eligibility,
        Same or Similar for a new setup, and whether prior authorization is needed.

        Nothing is written outside: no authorization request, no registration, no message
        to the patient. A check already run in the last 30 days is not run again. A problem
        found raises its "Needs you" item now, and the order keeps waiting for the doctor.
        Everything happens in this one pass over the case, never at the same time as another
        stage.
        """
        settings = agent.settings
        now = self._now()
        ran: list[str] = []
        settled = {"eligibility_ok", "eligibility_phone"} & case.marks

        def still_ahead(stage: Stage) -> bool:
            # Only a check whose step comes after the doctor's documents in the order this
            # case runs in: one the client put earlier has run already.
            return position(stage, settings) > position("documents", settings)

        if (
            not settled
            and still_ahead("eligibility")
            and case.checked_ahead("eligibility", now) is None
            and may(settings.level("eligibility_checker"), "lookup") == "act"
        ):
            case, done = await self._ahead_eligibility(case, agent)
            if done:
                ran.append("eligibility")
        order = await self._order_of(case)
        eligibility = case.checked_ahead("eligibility", now)
        # Same or Similar asks the payer about this member: only once the payer is known
        # and eligibility did not fail. Otherwise the stage itself runs it in its turn.
        payer_known = bool(case.payer_id) and (
            bool(settled) or (eligibility is not None and eligibility.ok)
        )
        if (
            settings.runs("same_similar")
            and still_ahead("same_similar")
            and order.new_setup
            and payer_known
            and "same_similar_ok" not in case.marks
            and case.checked_ahead("same_similar", now) is None
            and may(settings.level("prior_auth_assistant"), "lookup") == "act"
        ):
            try:
                case, found, similar = await self._check_same_similar(case, order)
            except OutsideSystemError:
                # Not connected, or it failed: the stage itself tries later.
                pass
            else:
                case = case.with_ahead(case.ahead_check("same_similar", now, not similar, found))
                ran.append("Same or Similar")
                if similar:
                    await self._raise_ahead(
                        case, "same_similar", "same_similar", found, SAME_SIMILAR_CHOICES
                    )
        if (
            settings.runs("authorization")
            and still_ahead("authorization")
            and case.checked_ahead("authorization", now) is None
            and may(settings.level("prior_auth_assistant"), "none") == "act"
        ):
            order = await self._order_of(case)
            decision = self._authorization_decision(case, order, settings)
            need = decision.need
            case = case.with_ahead(
                case.ahead_check("authorization", now, True, decision.why or NEED_LABEL[need])
            )
            ran.append("prior authorization need")
        if ran:
            await self._say(
                case.tenant_id,
                case.id,
                "eligibility_checker" if "eligibility" in ran else "prior_auth_assistant",
                "done",
                f"{AHEAD_SAID}: {_listed(ran)}.",
            )
        return case

    async def _ahead_eligibility(self, case: Case, agent: IntakeAgent) -> tuple[Case, bool]:
        """Eligibility run ahead. False when nothing could be learned, so the stage itself
        runs it later."""
        try:
            checked_case, checked = await self._check_eligibility(case, agent)
        except OutsideSystemError:
            return case, False
        if checked.kind == "unanswered":
            return replace(case, eligibility_tries=checked_case.eligibility_tries), False
        ok = checked.kind == "ok"
        case = checked_case.with_ahead(
            checked_case.ahead_check("eligibility", self._now(), ok, checked.detail)
        )
        if not ok:
            await self._raise_ahead(
                case, "eligibility", "insurance_problem", checked.detail, checked.choices
            )
        return case, True

    async def _raise_ahead(
        self,
        case: Case,
        stage: Stage,
        reason: NeedsReason,
        detail: str,
        choices: Sequence[Choice],
    ) -> None:
        """A "Needs you" item for a problem found ahead. The case keeps its stage and keeps
        waiting for the doctor."""
        if await self._open_item(case, stage, reason):
            return
        await self._store.add_item(
            NeedsYou(
                id=new_id(),
                tenant_id=case.tenant_id,
                case_id=case.id,
                reason=reason,
                sub=OWNER[stage],
                stage=stage,
                detail=detail,
                choices=tuple(choices),
                created_at=self._now(),
            )
        )
        await self._say(
            case.tenant_id,
            case.id,
            OWNER[stage],
            "flag",
            f"Needs you: {REASON_LABEL[reason]}. Found while waiting for documents.",
        )

    async def _open_item(
        self, case: Case, stage: Stage, reason: NeedsReason | None = None
    ) -> NeedsYou | None:
        return next(
            (
                item
                for item in await self._store.items(case.tenant_id, case_id=case.id)
                if item.state == "open"
                and item.stage == stage
                and (reason is None or item.reason == reason)
            ),
            None,
        )

    async def _authorization(self, case: Case, agent: IntakeAgent) -> Case:
        if "authorized" in case.marks:
            return await self._next(
                self._rate(case, "confirmed", "A person recorded the payer's decision."),
                agent,
                "Authorization recorded.",
            )
        if AUTH_SELF_PAY in case.marks:
            return await self._next(
                self._rate(case, "confirmed", "A person chose that the patient pays."),
                agent,
                "The patient pays: the order goes on without an authorization.",
            )
        order = await self._order_of(case)
        why = ""
        if "auth_needed" in case.marks:
            need = "needed"
        elif "auth_not_needed" in case.marks:
            need = "not_needed"
        else:
            decision = self._authorization_decision(case, order, agent.settings)
            need, why = decision.need, decision.why
            if decision.disagree:
                # The case says why: the payer's answer and the fee schedule disagree.
                await self._say(case.tenant_id, case.id, case.owner, "info", why)
        if need == "confirm":
            return await self._ask(
                case,
                "confirm_no_authorization",
                why
                or "The fee schedule does not say authorization is needed, but an item has no fee "
                f"line or is charged over ${agent.settings.confirm_charge_over}.",
                (
                    Choice("needed", "Authorization is needed"),
                    Choice("not_needed", "Not needed"),
                    CLOSE,
                ),
            )
        if need == "not_needed":
            return await self._next(
                self._rate(
                    case, "high", why or "The fee schedule says no authorization is needed."
                ),
                agent,
                "No authorization needed.",
            )
        payer = await self._payer(case)
        auths = await self.auths.for_case(case.tenant_id, case.id)
        auth = current(auths)
        if auth is None:
            auth = await self._first_authorization(case, order, payer)
        if auth is None:
            return await self._ask(
                case,
                "authorization_not_submitted",
                "No authorization route is set for this payer.",
                (APPROVED_BY_HAND, RETRY, CLOSE),
            )
        if auth.status == "approved":
            return await self._approved(case, agent, order, auths)
        if auth.status == "denied":
            return await self._denied(case, agent, auth, payer)
        if auth.status == "more_info":
            return await self._more_info(case, agent, order, payer, auth)
        if auth.status == "drafted":
            return await self._submit(case, agent, order, payer, auth)
        return await self._check(case, agent, order, payer, auth)

    # ---- prior authorization in depth -------------------------------------------------

    def _authorization_decision(
        self, case: Case, order: Order, settings: Settings
    ) -> AuthorizationDecision:
        """The one decision on prior authorization: the payer's eligibility answer first,
        then the fee schedule and the charge guard; the stricter wins."""
        facts = case.eligibility_facts
        return decide_authorization(
            order.items,
            settings.confirm_charge_over,
            facts.get("eligibility.authorization_required", "unknown"),
            str(facts.get("eligibility.authorization_vendor") or ""),
            str(facts.get("eligibility.authorization_vendor_phone") or ""),
        )

    async def _allowed(
        self, case: Case, items: Sequence[OrderItem], payer_id: str, on: str
    ) -> dict[str, int]:
        """The payer's allowed amount for each item, where the fee schedule holds one."""
        return allowed_amounts(items, payer_id, on, await self._store.fee_lines(case.tenant_id))

    async def _payer(self, case: Case) -> Payer | None:
        return next(
            (p for p in await self.payers.all(case.tenant_id) if p.payer_id == case.payer_id),
            None,
        )

    async def _first_authorization(
        self, case: Case, order: Order, payer: Payer | None
    ) -> Authorization | None:
        """The order's first authorization, as a draft. An order that was submitted before
        authorizations were recorded is taken over as pending, with its reference, so it is
        never submitted twice. None when the payer has no route."""
        channel = channel_of(payer.route if payer else "")
        reference = case.reference if case.waiting_for in ("authorization", AUTH_BY_FAX) else ""
        done = await self._store.get_action(case.tenant_id, action_key(case.id, "authorization"))
        if not reference and done is not None and done.state == "confirmed":
            reference = done.reference
        if channel is None and not reference:
            return None
        now = self._now()
        auth = Authorization(
            id=new_id(),
            tenant_id=case.tenant_id,
            case_id=case.id,
            order_id=order.id,
            kind="first",
            payer_id=case.payer_id,
            payer_name=payer.name if payer else "",
            channel=channel or "portal",
            status="pending" if reference else "drafted",
            created_at=now,
            updated_at=now,
            reference=reference,
            submitted_at=now if reference else None,
            next_check=case.wait_until if reference else None,
        )
        await self.auths.save(auth)
        return auth

    def _auth_key(self, case: Case, auth: Authorization, attempt: int) -> str:
        """The key of a submission. The first request keeps the key it always had, so an
        order submitted before authorizations were recorded is not submitted again."""
        if auth.kind == "first" and attempt == 0:
            return action_key(case.id, "authorization")
        return action_key(case.id, f"authorization:{auth.id}", attempt)

    async def _auth_log(
        self,
        case: Case,
        auth: Authorization,
        action: LogAction,
        result: str,
        *,
        channel: AuthChannel | None = None,
        status: AuthStatus | None = None,
        reference: str = "",
        contact: str = "",
        by: UUID | None = None,
        note: str = "",
        at: datetime | None = None,
        details: SubmissionDetails | None = None,
        callback_on: str = "",
        pages: Sequence[int] = (),
    ) -> None:
        more = details or SubmissionDetails()
        await self.auths.add_log(
            AuthLogLine(
                id=new_id(),
                tenant_id=case.tenant_id,
                case_id=case.id,
                authorization_id=auth.id,
                at=at or self._now(),
                channel=channel or auth.channel,
                action=action,
                result=result,
                status=status,
                reference=reference or auth.reference,
                contact=contact,
                by=by,
                note=note,
                portal=more.portal,
                units_requested=more.units_requested,
                documents=more.documents,
                document_pages=tuple(pages) if len(pages) == len(more.documents) else (),
                callback_on=callback_on,
            )
        )

    async def _callback_asked(self, case: Case, auth: Authorization) -> str:
        """The call back day the payer gave on the authorization's newest log line, when
        that line is a call with one. Empty otherwise: any line after the call (a check, the
        reminder itself) means it was dealt with."""
        lines = [
            line
            for line in await self.auths.log_for_case(case.tenant_id, case.id)
            if line.authorization_id == auth.id
        ]
        if not lines:
            return ""
        newest = max(lines, key=lambda line: line.at)
        return newest.callback_on if newest.action == "call" else ""

    async def _tries(self, case: Case, auth: Authorization, *actions: LogAction) -> int:
        """How many log lines of these kinds the authorization has: the attempt number of
        the next one."""
        lines = await self.auths.log_for_case(case.tenant_id, case.id)
        return sum(
            1 for line in lines if line.authorization_id == auth.id and line.action in actions
        )

    def _today(self, settings: Settings) -> date:
        return self._now().astimezone(zone(settings.time_zone)).date()

    async def _approved(
        self, case: Case, agent: IntakeAgent, order: Order, auths: Sequence[Authorization]
    ) -> Case:
        """The payer approved: the order keeps the number and end date of the approval in
        force, for older screens, the hand-over and the compliance monitor."""
        best = newest_approved(auths)
        if best is not None:
            ends = best.ends or order.authorization_expires
            await self._store.save_order(
                replace(
                    order,
                    authorization_number=best.number or order.authorization_number,
                    authorization_expires=ends,
                    expiry_alerted=order.expiry_alerted and ends == order.authorization_expires,
                )
            )
        lines = await self.auths.log_for_case(case.tenant_id, case.id)
        by_person = any(
            line.by is not None and line.status == "approved"
            for line in lines
            if best is not None and line.authorization_id == best.id
        )
        return await self._next(
            self._rate(case, "confirmed", "A person recorded the payer's approval.")
            if by_person
            else self._rate(case, "high", "The payer approved the authorization."),
            agent,
            "Authorization approved.",
        )

    async def _denied(
        self, case: Case, agent: IntakeAgent, auth: Authorization, payer: Payer | None
    ) -> Case:
        """A denial goes to a person with the answers. The payer's reason is sealed with
        the authorization and shown on the order page, never in the item's plain words."""
        choices = [RESUBMIT, APPEAL]
        if agent.settings.self_pay_allowed:
            choices.append(SELF_PAY)
        choices.append(CLOSE)
        who = payer.name if payer else auth.payer_name or "The payer"
        detail = f"{who} denied the authorization"
        detail += f" {auth.reference}." if auth.reference else "."
        if auth.appeal_by:
            deadline = date.fromisoformat(auth.appeal_by)
            left = appeal_days_left(self._today(agent.settings), deadline)
            detail += f" Appeal by {deadline:%b} {deadline.day}, {deadline.year}: "
            detail += f"{appeal_words(left).lower()}."
        detail += " The payer's reason is on the order page."
        return await self._ask(case, "denial", detail, choices)

    async def _submit(
        self,
        case: Case,
        agent: IntakeAgent,
        order: Order,
        payer: Payer | None,
        auth: Authorization,
    ) -> Case:
        """Send the authorization the way the payer takes it: through the portal, as a fax
        packet, or by a person on the phone. An appeal always goes as a packet."""
        who = payer.name if payer else "the payer"
        if auth.channel == "phone" and auth.kind != "appeal":
            return await self._ask_with_call(
                case,
                "authorization_call",
                f"{who} takes authorization requests by phone. Call, then record the call.",
                (RECORD_CALL, CLOSE),
                "payer_auth_status",
            )
        if auth.channel == "fax" or auth.kind == "appeal":
            return await self._send_packet(case, agent, order, payer, auth)
        service = _need(self._outside.authorization, "Prior authorization")
        what = f"Submit prior authorization to {who}"
        if may(agent.settings.level(case.owner), "submission") == "stop":
            await self._auth_log(
                case, auth, "held", f"Shadow: would now {what[:1].lower()}{what[1:]}."
            )
        gate = await self._permit(case, agent, "submission", what)
        if gate is not None:
            return gate
        attempt = await self._tries(case, auth, "submitted")
        key = self._auth_key(case, auth, attempt)
        route = payer.route if payer else "portal"
        done = await self._store.get_action(case.tenant_id, key)
        if done is not None and done.state == "confirmed":
            status = await asyncio.to_thread(service.status, route=route, reference=done.reference)
        elif done is not None and done.state == "started":
            # An earlier submission whose result is not known (the portal did not answer
            # in time): it may be at the payer. It is never sent again blindly.
            return await self._ask(
                case,
                "authorization_not_submitted",
                f"We do not know whether the authorization request reached {who}: the portal "
                "did not answer in time. It was not sent again. Look for it in the portal: "
                "if it is there, record it as sent with its reference; if not, submit it there "
                "and record it.",
                (SENT_BY_HAND, APPROVED_BY_HAND, RECORD_CALL, CLOSE),
            )
        else:
            await self._record(case, key, "authorization", "started")
            provider = await self.billing_provider(agent, case)
            # The branch's address, taxonomy and the submitter id, when the host knows them.
            # The servicing provider and the facility are left as the supplier itself.
            found = await self._billing_branch(agent, case)
            office = found if isinstance(found, BillingOffice) else BillingOffice()
            today = self._today(agent.settings)
            try:
                status = await asyncio.to_thread(
                    service.submit,
                    AuthorizationRequest(
                        route=route,
                        payer_id=case.payer_id,
                        member_id=case.value("member_id"),
                        first_name=case.value("patient_first_name"),
                        last_name=case.value("patient_last_name"),
                        birth_date=case.value("patient_dob"),
                        hcpcs=tuple(item.hcpcs for item in order.items),
                        diagnoses=tuple(
                            dict.fromkeys(d for item in order.items for d in item.diagnoses)
                        ),
                        provider_npi=provider.npi,
                        idempotency_key=key,
                        units=tuple(item.units for item in order.items),
                        from_date=today.isoformat(),
                        provider_name=provider.name,
                        provider_tax_id=provider.tax_id,
                        provider_address_line1=office.address_line1,
                        provider_address_line2=office.address_line2,
                        provider_city=office.city,
                        provider_state=office.state,
                        provider_zip=office.zip,
                        provider_phone=office.phone,
                        provider_taxonomy=office.taxonomy_code,
                        submitter_id=office.submitter_id,
                        to_date=request_ends(today, order.extras.length_of_need),
                    ),
                )
            except NoAnswer:
                # It may have reached the payer: the record stays "started", so the next
                # try asks a person instead of submitting again.
                raise
            except RequestIncomplete as error:
                # The payer's rules need details we do not hold. Nothing was sent, and
                # sending it unchanged would fail the same way: a person adds them first.
                # "Try again" submits afresh, since the record is "failed".
                await self._record(case, key, "authorization", "failed", problem=str(error))
                return await self._ask(
                    case,
                    "authorization_not_submitted",
                    f"The authorization request to {who} was not sent: the payer's rules need "
                    f"details we do not have. {missing_details(error.missing)} Then choose "
                    "Try again, or submit it in the portal and record it.",
                    (SENT_BY_HAND, RETRY, RECORD_CALL, CLOSE),
                )
            except OutsideSystemError as error:
                # Refused or not sent: nothing is at the payer, so a later try may submit.
                await self._record(case, key, "authorization", "failed", problem=str(error))
                raise
            await self._record(case, key, "authorization", "confirmed", status.reference)
            await self._auth_log(
                case,
                auth,
                "submitted",
                ("Resubmitted through the portal." if attempt else "Submitted through the portal.")
                + " No documents go with a portal request: it carries the codes and units.",
                status="submitted",
                reference=status.reference,
                details=SubmissionDetails(
                    portal="Availity" if route == "availity" else "Payer portal",
                    units_requested=_requested(order),
                ),
            )
            await self._say(
                case.tenant_id,
                case.id,
                case.owner,
                "done",
                "Authorization resubmitted." if attempt else "Authorization submitted.",
            )
        auth = move(
            auth,
            "submitted",
            self._now(),
            submitted_at=self._now(),
            reference=status.reference or auth.reference,
            checks=0,
            reply_filed=False,
            asked_doctor_at=None,
        )
        return await self._apply(case, agent, order, payer, auth, status)

    async def _apply(
        self,
        case: Case,
        agent: IntakeAgent,
        order: Order,
        payer: Payer | None,
        auth: Authorization,
        status: AuthorizationStatus,
    ) -> Case:
        """What the payer said, on the authorization, and what follows from it."""
        now = self._now()
        settings = agent.settings
        today = self._today(settings)
        if status.state == "review":
            # The payer answered, but not with a plain yes, no or "send more": approved in
            # part or changed, "contact us", cancelled, or a code we do not know. Code does
            # not guess; the request stays pending and a person reads the answer.
            auth = move(auth, "pending", now, next_check=None)
            await self.auths.save(auth)
            await self._say(
                case.tenant_id, case.id, case.owner, "flag", "The payer's answer needs a person."
            )
            who = payer.name if payer else "The payer"
            said = f" It said: {status.detail}" if status.detail else ""
            return await self._ask(
                case,
                "authorization_review",
                f"{who} answered, but not with a plain yes or no.{said} Read the answer in "
                "the portal, then record the decision.",
                (APPROVED_BY_HAND, RECORD_CALL, CHECK_AGAIN, CLOSE),
            )
        if status.state == "approved":
            auth = move(
                auth,
                "approved",
                now,
                number=status.number or auth.number,
                starts=status.starts or auth.starts,
                ends=status.expires or auth.ends,
                # A portal that says 0 units gives none: the table takes only a positive
                # number, and a refused save would take back the whole step.
                units=status.units if status.units is not None and status.units > 0 else auth.units,
                decided_on=today.isoformat(),
                next_check=None,
            )
        elif status.state == "denied":
            days = payer.appeal_days if payer else 60
            auth = move(
                auth,
                "denied",
                now,
                denial_reason=status.detail or auth.denial_reason,
                decided_on=today.isoformat(),
                appeal_by=appeal_deadline(today, days).isoformat(),
                next_check=None,
            )
        elif status.state == "more_info":
            auth = move(
                auth,
                "more_info",
                now,
                asked_for=status.detail or auth.asked_for,
                asked_doctor_at=None,
                reply_filed=False,
                next_check=None,
            )
        else:
            auth = move(
                auth,
                "pending",
                now,
                next_check=next_check(now, settings.auth_check_hours),
            )
        await self.auths.save(auth)
        auths = await self.auths.for_case(case.tenant_id, case.id)
        if auth.status == "approved":
            return await self._approved(case, agent, order, auths)
        if auth.status == "denied":
            await self._say(case.tenant_id, case.id, case.owner, "flag", "Authorization denied.")
            return await self._denied(case, agent, auth, payer)
        if auth.status == "more_info":
            await self._say(
                case.tenant_id, case.id, case.owner, "flag", "The payer needs more information."
            )
            return await self._more_info(case, agent, order, payer, auth)
        return await self._wait_payer(case, agent, auth, payer)

    async def _wait_payer(
        self, case: Case, agent: IntakeAgent, auth: Authorization, payer: Payer | None
    ) -> Case:
        """Wait for the next status check, or ask a person to call when the checks are used
        up."""
        settings = agent.settings
        if checks_used_up(auth.checks, settings.auth_check_limit):
            who = payer.name if payer else "the payer"
            return await self._ask_with_call(
                case,
                "authorization_no_answer",
                f"No decision from {who} after {auth.checks} status "
                f"check{'s' if auth.checks != 1 else ''}. Call the payer, then record the call.",
                (RECORD_CALL, CHECK_AGAIN, CLOSE),
                "payer_auth_status",
            )
        now = self._now()
        due = auth.next_check or next_check(now, settings.auth_check_hours)
        if auth.next_check is None:
            auth = replace(auth, next_check=due)
            await self.auths.save(auth)
        return self._wait(
            replace(case, reference=auth.reference),
            max(due - now, timedelta(0)),
            AUTH_BY_FAX if auth.channel == "fax" else "authorization",
        )

    async def _check(
        self,
        case: Case,
        agent: IntakeAgent,
        order: Order,
        payer: Payer | None,
        auth: Authorization,
    ) -> Case:
        """A submitted authorization. When its check is due, ask the portal; a fax or a
        phone request, or a portal that is not connected, cannot be asked, so the check is
        only counted. After the client's limit a person is asked to call."""
        now = self._now()
        if auth.next_check is not None and now < auth.next_check:
            return await self._wait_payer(case, agent, auth, payer)
        callback = await self._callback_asked(case, auth)
        if callback:
            # Logged first, so "Check the status again" goes on to a check, not this again.
            await self._auth_log(
                case, auth, "recorded", f"Call back day {callback}: a person was reminded."
            )
            who = payer.name if payer else "the payer"
            return await self._ask_with_call(
                case,
                "authorization_no_answer",
                f"{_first_upper(who)} asked for a call back on {callback}. Call the payer, "
                "then record the call.",
                (RECORD_CALL, CHECK_AGAIN, CLOSE),
                "payer_auth_status",
            )
        if checks_used_up(auth.checks, agent.settings.auth_check_limit):
            return await self._wait_payer(case, agent, auth, payer)
        service = self._outside.authorization
        auth = replace(auth, checks=auth.checks + 1)
        if auth.channel == "portal" and service is not None and auth.reference:
            route = payer.route if payer else "portal"
            status = await asyncio.to_thread(service.status, route=route, reference=auth.reference)
            state: AuthStatus = "pending" if status.state == "review" else status.state
            words = (
                "The payer's answer needs a person."
                if status.state == "review"
                else outcome_words(state, number=status.number, ends=status.expires)
            )
            await self._auth_log(
                case,
                auth,
                "checked",
                f"Portal check: {words}",
                status=state,
                reference=status.reference,
            )
            return await self._apply(case, agent, order, payer, auth, status)
        auth = replace(auth, next_check=next_check(now, agent.settings.auth_check_hours))
        await self.auths.save(auth)
        return await self._wait_payer(case, agent, auth, payer)

    # ---- more information for the payer ---------------------------------------------

    async def _more_info(
        self,
        case: Case,
        agent: IntakeAgent,
        order: Order,
        payer: Payer | None,
        auth: Authorization,
    ) -> Case:
        """The payer needs more before it decides. Intake asks the doctor for it with the
        order status form, and the authorization waits. When the doctor's reply is filed,
        a person is asked to resubmit, or at Automatic Intake resubmits itself."""
        settings = agent.settings
        if auth.reply_filed:
            go_ahead = AUTH_RESUBMIT in case.marks or (
                may(settings.level(case.owner), "submission") == "act"
            )
            if not go_ahead:
                return await self._ask(
                    case,
                    "authorization_more_info",
                    "The doctor's reply to what the payer asked for was filed. Resubmit to "
                    "the payer.",
                    (RESEND, ASK_DOCTOR, CLOSE),
                )
            # A person's "Resubmit to the payer" is their approval of this one submission.
            marks = case.marks - {AUTH_RESUBMIT}
            if AUTH_RESUBMIT in case.marks:
                marks = marks | {f"{APPROVED}{case.stage}"}
            case = replace(case, marks=marks)
            if auth.channel == "phone":
                return await self._ask_with_call(
                    case,
                    "authorization_call",
                    "The doctor's reply was filed. Call the payer with it, then record the call.",
                    (RECORD_CALL, CLOSE),
                    "payer_auth_status",
                )
            if auth.channel == "fax" or auth.kind == "appeal":
                return await self._send_packet(case, agent, order, payer, auth)
            return await self._submit(case, agent, order, payer, auth)
        if auth.asked_doctor_at is not None:
            # Woken by the end of the wait, with no reply filed.
            return await self._ask(
                case,
                "authorization_more_info",
                "No reply yet from the doctor to what the payer asked for.",
                (RESEND, ASK_DOCTOR, CLOSE),
            )
        return await self._ask_doctor_for_payer(case, agent, order, auth)

    async def _ask_doctor_for_payer(
        self, case: Case, agent: IntakeAgent, order: Order, auth: Authorization
    ) -> Case:
        settings = agent.settings
        wanted = (
            f"For the payer's prior authorization review: {auth.asked_for or 'see the payer'}",
        )
        if may(settings.level(case.owner), "doctor_request") == "stop":
            await self._auth_log(case, auth, "held", "Shadow: would now ask the doctor for more.")
            await self._log(case, "doctor", "fax", "doctor_request", "held")
            return await self._stop_shadow(case, "Ask the doctor for what the payer needs")
        gate = await self._channel_gate(
            case, agent, "doctor_request", "Ask the doctor for what the payer needs"
        )
        if gate is not None:
            return gate
        fax_number = case.value("physician_fax") or await self._directory_fax(case, order)
        if not fax_number:
            return await self._ask(
                case,
                "authorization_more_info",
                "The payer needs more information, but there is no fax number for the doctor. "
                "Add one on the order, then ask the doctor again.",
                (ASK_DOCTOR, RESEND, CLOSE),
            )
        doubt = await self._fax_doubt(case, order, fax_number)
        if doubt:
            return await self._confirm_fax(case, fax_number, doubt)
        if not case.form_reference:
            case = replace(case, form_reference=new_reference(secrets.token_bytes(5)))
            await self._store.save_case(case)
        wording, version = await self._wording(case.tenant_id, "doctor_request", "fax")
        request = messages.doctor_request(
            practice=settings.practice_name,
            callback_phone=settings.callback_phone,
            order_number=order.number,
            physician_name=order.physician_name,
            patient_initials=messages.initials(
                case.value("patient_first_name"), case.value("patient_last_name")
            ),
            patient_dob=case.value("patient_dob"),
            missing=wanted,
            prefilled=_on_file(case),
            reference=case.form_reference,
            template=wording,
        )
        attachment: Attachment | None = None
        if self._outside.forms is not None:
            form = self.status_form(
                replace(case, missing=wanted, checks=()), order, settings, fax_number
            )
            data = await asyncio.to_thread(self._outside.forms.pdf, form)
            attachment = Attachment(form_file_name(form.reference), "application/pdf", data)
        send = self._doctor_sender(settings.fax_gateway, fax_number, request, attachment)
        attempt = await self._tries(case, auth, "doctor_asked")
        reference = await self._once(
            case,
            f"auth_more:{auth.id}",
            attempt,
            send,
            send=self._fax_guard(
                "the request to the doctor's office", settings.fax_gateway, attachment
            ),
        )
        await self._log(
            case,
            "doctor",
            "fax",
            "doctor_request",
            "sent",
            provider_id=reference,
            template_version=version,
            key=f"auth_more:{auth.id}:{attempt}",
        )
        auth = replace(auth, asked_doctor_at=self._now(), reply_filed=False)
        await self.auths.save(auth)
        await self._auth_log(
            case, auth, "doctor_asked", "Asked the doctor for what the payer needs, by fax."
        )
        await self._say(
            case.tenant_id,
            case.id,
            case.owner,
            "done",
            "Asked the doctor for what the payer needs, with the order status form.",
        )
        return self._wait(case, timedelta(days=settings.doctor_reminder_days), AUTH_DOCTOR)

    # ---- the packet -----------------------------------------------------------------

    async def _packet(
        self, case: Case, order: Order, payer: Payer | None, auth: Authorization, settings: Settings
    ) -> tuple[str, bytes, int, int, tuple[tuple[str, ...], tuple[int, ...]]]:
        """The packet for this authorization: its file name, the PDF, how many pages it
        has, how many of them could not be drawn, and the document kinds it carries with
        the pages of each."""
        printer = self._outside.forms
        if printer is None:
            raise NotConnected("Printing the packet is not set up yet")
        # Each document's pages come from the fax they are on. A document filed from another
        # fax names it. One filed before that was kept names none, so for such a fax the
        # filed case's own documents are used, as before.
        sources = [PacketSource(d.fax_id or case.fax_id, (d,)) for d in case.documents]
        recorded = {d.fax_id for d in case.documents if d.fax_id is not None}
        if case.patient_id is not None:
            for other in await self._store.cases_of_patient(case.tenant_id, case.patient_id):
                if (
                    other.id != case.id
                    and other.filed_on == order.id
                    and other.fax_id not in recorded
                ):
                    sources.append(PacketSource(other.fax_id, other.documents))
        kinds = required_kinds(check.key for check in case.checks if check.kind == "document")
        parts = packet_parts(sources, kinds)
        pictures: list[bytes | None] = []
        files: dict[UUID, tuple[bytes, str] | None] = {}
        for part in parts:
            if part.fax_id not in files:
                files[part.fax_id] = await self._fax_file(case.tenant_id, part.fax_id)
            found = files[part.fax_id]
            for page in part.pages:
                pictures.append(await self._page_picture(found, page))
        appeal = auth.kind == "appeal"
        denied: Authorization | None = None
        if appeal and auth.linked_to is not None:
            denied = next(
                (
                    a
                    for a in await self.auths.for_case(case.tenant_id, case.id)
                    if a.id == auth.linked_to
                ),
                None,
            )
        today = self._today(settings)
        letter = ""
        if appeal:
            wording, _version = await self._wording(case.tenant_id, "appeal_letter", "document")
            first = case.value("patient_first_name")
            last = case.value("patient_last_name")
            decided = denied.decided_on if denied else ""
            letter = render_template(
                "appeal_letter",
                wording,
                {
                    "client_name": settings.practice_name,
                    "client_phone": settings.callback_phone,
                    "payer_name": payer.name if payer else auth.payer_name,
                    "patient_name": f"{first} {last}".strip(),
                    "patient_dob": case.value("patient_dob"),
                    "member_id": case.value("member_id"),
                    "order_number": order.number,
                    "hcpcs": ", ".join(item.hcpcs for item in order.items),
                    "denial_reference": denied.reference if denied else "",
                    "denial_date": _iso_words(decided),
                    "denial_reason": denied.denial_reason if denied else "",
                    "today": f"{today:%b} {today.day}, {today.year}",
                },
            )
        cover = packet_cover(
            appeal=appeal,
            client_name=settings.practice_name,
            client_phone=settings.callback_phone,
            client_fax=settings.return_fax,
            payer_name=payer.name if payer else auth.payer_name,
            payer_fax=_payer_fax(payer),
            reference=auth.reference or order.number,
            denial_reference=denied.reference if denied else "",
            date_text=f"{today:%b} {today.day}, {today.year}",
            patient_initials=messages.initials(
                case.value("patient_first_name"), case.value("patient_last_name")
            ),
            patient_dob=case.value("patient_dob"),
            member_id=case.value("member_id"),
            order_number=order.number,
            hcpcs=tuple(item.hcpcs for item in order.items),
            parts=parts,
            letter=letter,
            letter_pages=printer.letter_page_count(letter) if appeal else 0,
        )
        data = await asyncio.to_thread(printer.packet, cover, pictures)
        missing = sum(1 for picture in pictures if picture is None)
        return (
            packet_file_name(order.number, appeal),
            data,
            cover.page_count,
            missing,
            packet_documents(parts),
        )

    async def _handover_documents(self, case: Case, number: str) -> tuple[DmeDocument, ...]:
        """The case's documents as files for the client's system: only this patient's pages
        of each fax, cut out with the page editor. A document that cannot be cut is left
        out (the "what was done" list says how many went), never sent whole: a fax can hold
        other patients' pages."""
        return tuple(file for _document, file in await self._cut_documents(case, number))

    async def _cut_documents(self, case: Case, number: str) -> list[tuple[Document, DmeDocument]]:
        """Each of the case's documents with its file cut to this patient's pages."""
        editor = self._outside.editor
        if editor is None:
            return []
        # The client's folder for each kind of document, from its filing map.
        filing = (await self._agent(case.tenant_id)).settings.filing
        found: list[tuple[Document, DmeDocument]] = []
        for document in case.documents:
            source = await self._fax_file(case.tenant_id, document.fax_id or case.fax_id)
            if source is None or not document.pages:
                continue
            data, content_type = source
            try:
                cut = await asyncio.to_thread(editor.keep, data, content_type, pages=document.pages)
            except DocumentReadError:
                continue
            found.append(
                (
                    document,
                    DmeDocument(
                        name=f"{number}-{document.kind}-{len(found) + 1}.pdf",
                        content_type=cut.content_type,
                        data=cut.data,
                        kind=DOCUMENT_LABEL[document.kind],
                        folder=filed_under(filing, document.kind),
                    ),
                )
            )
        return found

    async def _keep_screens(self, case: Case, entry: DmeEntry | None) -> None:
        """Pictures of the client's system's screens, which can show patient data: kept only
        in the file store, beside the case's faxes. Never in logs or on the local disk."""
        if entry is None:
            return
        for number, data in enumerate(entry.screenshots, 1):
            try:
                await self._outside.files.put(
                    key=f"intake/{case.tenant_id}/cases/{case.id}/handover/screen-{number}.png",
                    data=data,
                    content_type="image/png",
                )
            except Exception as error:
                _log.warning("intake.handover_screen_not_kept", error=type(error).__name__)

    async def _fax_file(self, tenant_id: UUID, fax_id: UUID) -> tuple[bytes, str] | None:
        fax = await self._store.get_fax(tenant_id, fax_id)
        if fax is None:
            return None
        try:
            return await self._outside.files.get(key=fax.file_key), fax.content_type
        except Exception:
            return None

    async def _page_picture(self, found: tuple[bytes, str] | None, page: int) -> bytes | None:
        """One fax page as a PNG for a packet, or None when it cannot be drawn: no page
        pictures, a text fax, or a page that is not in the file."""
        pictures = self._outside.pages
        if found is None or pictures is None:
            return None
        data, content_type = found
        try:
            return await asyncio.to_thread(
                pictures.render, data, content_type, page, width=PAGE_WIDTH
            )
        except DocumentReadError, OutsideSystemError:
            return None

    async def packet_for(self, tenant_id: UUID, case_id: UUID) -> tuple[str, bytes]:
        """The packet of the order's current authorization, to download and send by hand."""
        agent = await self._agent(tenant_id)
        case = await self._case(tenant_id, case_id)
        order = await self._order_of(case)
        auths = await self.auths.for_case(tenant_id, case.id)
        auth = current(auths)
        if auth is None:
            payer = await self._payer(case)
            auth = Authorization(
                id=new_id(),
                tenant_id=tenant_id,
                case_id=case.id,
                order_id=order.id,
                kind="first",
                payer_id=case.payer_id,
                payer_name=payer.name if payer else "",
                channel="fax",
                status="drafted",
                created_at=self._now(),
                updated_at=self._now(),
            )
        try:
            name, data, _pages, _missing, _documents = await self._packet(
                case, order, await self._payer(case), auth, agent.settings
            )
        except NotConnected as error:
            raise ValidationError(str(error)) from error
        return name, data

    async def _send_packet(
        self,
        case: Case,
        agent: IntakeAgent,
        order: Order,
        payer: Payer | None,
        auth: Authorization,
    ) -> Case:
        """Fax the packet to the payer: a cover sheet and the documents the rules ask for,
        with the appeal letter for an appeal. A packet with a page that could not be drawn
        is not sent: a person checks it and sends it by hand."""
        settings = agent.settings
        appeal = auth.kind == "appeal"
        who = payer.name if payer else "the payer"
        fax_number = _payer_fax(payer)
        by_hand = (SENT_BY_HAND, RECORD_CALL, CLOSE)
        if not fax_number:
            return await self._ask(
                case,
                "authorization_not_submitted",
                f"There is no fax number for {who}'s "
                f"{'appeals' if appeal else 'authorizations'}. Add it in the payer list, or "
                "download the packet and send it yourself.",
                (*by_hand[:1], RETRY, *by_hand[1:]),
            )
        name, data, pages, missing, carried = await self._packet(case, order, payer, auth, settings)
        if missing:
            return await self._ask(
                case,
                "authorization_not_submitted",
                f"{missing} page{'s' if missing != 1 else ''} of the packet could not be added. "
                "Download the packet, check it, and send it yourself.",
                (*by_hand[:1], RETRY, *by_hand[1:]),
            )
        what = f"{'Send the appeal' if appeal else 'Fax the authorization packet'} to {who}"
        if may(settings.level(case.owner), "submission") == "stop":
            await self._auth_log(
                case,
                auth,
                "held",
                f"Shadow: would now {what[:1].lower()}{what[1:]}.",
                channel="fax",
            )
        gate = await self._permit(case, agent, "submission", what)
        if gate is not None:
            return gate
        request = messages.DoctorRequest(
            to_name=who,
            subject=(
                f"Appeal of a denied authorization, order {order.number}"
                if appeal
                else f"Prior authorization request, order {order.number}"
            ),
            body=(
                f"Please find attached {pages} pages: the cover sheet"
                f"{', the appeal letter' if appeal else ''} and the documents for order "
                f"{order.number}.\n\n{settings.practice_name}\n{settings.callback_phone}"
            ),
            prefilled=(),
        )
        attachment = Attachment(name, "application/pdf", data)
        send = self._doctor_sender(settings.fax_gateway, fax_number, request, attachment)
        attempt = await self._tries(case, auth, "fax_sent")
        sent_ref, fresh = await self._once_new(
            case,
            f"auth_packet:{auth.id}",
            attempt,
            send,
            send=self._fax_guard("the packet to the payer", settings.fax_gateway, attachment),
        )
        if fresh:
            # The order's messages and the outbox list the packet, with its pages.
            record = await self._log(
                case,
                "payer",
                "fax",
                "appeal_letter" if appeal else "authorization_packet",
                "sent",
                attempt=attempt,
                provider_id=sent_ref,
                key=f"auth_packet:{auth.id}",
                address=fax_number,
            )
            case = replace(case, doctor_request=case.doctor_request.with_pages(record.id, pages))
        now = self._now()
        auth = move(
            auth,
            "submitted",
            now,
            submitted_at=now,
            checks=0,
            next_check=next_check(now, settings.auth_check_hours),
            reply_filed=False,
            asked_doctor_at=None,
        )
        await self.auths.save(auth)
        await self._auth_log(
            case,
            auth,
            "fax_sent",
            f"{'Appeal' if appeal else 'Packet'} of {pages} pages faxed to the payer.",
            channel="fax",
            status="submitted",
            details=SubmissionDetails(units_requested=_requested(order), documents=carried[0]),
            pages=carried[1],
        )
        await self._say(
            case.tenant_id,
            case.id,
            case.owner,
            "done",
            "Appeal faxed to the payer." if appeal else "Authorization packet faxed to the payer.",
        )
        return await self._wait_payer(case, agent, auth, payer)

    # ---- what a person does on the order page ----------------------------------------

    async def record_call(
        self, tenant_id: UUID, case_id: UUID, record: CallRecord, *, by: UUID
    ) -> Case:
        """A person called the payer. The call updates the authorization like any other
        answer, and the order goes on from there."""
        case = await self._case(tenant_id, case_id)
        if case.state == "closed":
            raise ConflictError("this order is closed")
        await self._apply_call(case, record, by=by)
        return await self._resume_authorization(case, "a person recorded a call with the payer")

    async def _apply_call(self, case: Case, record: CallRecord, *, by: UUID) -> Authorization:
        agent = await self._agent(case.tenant_id)
        now = self._now()
        record = clean_call(record, now)
        # A call about an order whose authorization was decided is about a new request.
        auth = await self._working_authorization(case, "phone", renew=True)
        payer = await self._payer(case)
        settings = agent.settings
        day = record.called_at.astimezone(zone(settings.time_zone)).date()
        reference = record.reference or auth.reference
        if record.outcome == "approved":
            auth = move(
                auth,
                "approved",
                now,
                reference=reference,
                number=record.number or auth.number,
                starts=record.starts or auth.starts,
                ends=record.ends or auth.ends,
                units=record.units if record.units is not None else auth.units,
                decided_on=day.isoformat(),
                next_check=None,
            )
        elif record.outcome == "denied":
            auth = move(
                auth,
                "denied",
                now,
                reference=reference,
                denial_reason=record.reason,
                decided_on=day.isoformat(),
                appeal_by=appeal_deadline(day, payer.appeal_days if payer else 60).isoformat(),
                next_check=None,
            )
        elif record.outcome == "more_info":
            auth = move(
                auth,
                "more_info",
                now,
                reference=reference,
                asked_for=record.asked_for,
                asked_doctor_at=None,
                reply_filed=False,
                next_check=None,
            )
        else:
            # "Received by the payer" on a request already pending keeps it pending. A call
            # back day the payer gave is the next check: the order waits until then, and a
            # person is reminded to call (`_check`).
            due = (
                callback_due(record.callback_on, settings.time_zone)
                if record.callback_on
                else next_check(now, settings.auth_check_hours)
            )
            auth = move(
                auth,
                received_status(auth) if record.outcome == "submitted" else record.outcome,
                now,
                reference=reference,
                submitted_at=auth.submitted_at or record.called_at,
                checks=0,
                next_check=due,
            )
        await self.auths.save(auth)
        words = outcome_words(auth.status, number=auth.number, ends=auth.ends)
        await self._auth_log(
            case,
            auth,
            "call",
            f"{words} Call back on {record.callback_on}." if record.callback_on else words,
            channel="phone",
            status=auth.status,
            reference=reference,
            contact=record.contact,
            by=by,
            note=record.note,
            at=record.called_at,
            callback_on=record.callback_on,
        )
        await self._say(
            case.tenant_id,
            case.id,
            "prior_auth_assistant",
            "info",
            f"A person recorded a call with the payer: {outcome_words(auth.status).lower()}",
        )
        return auth

    async def _working_authorization(
        self, case: Case, channel: AuthChannel, *, renew: bool = False
    ) -> Authorization:
        """The authorization a person's answer is about: the current one, or a new first
        request when there is none yet. With `renew`, a decided one is not reopened: a
        new request is drafted after it, a renewal after an approval and a resubmission
        after a denial."""
        if case.order_id is None:
            raise ValidationError("there is no order to record this on")
        auth = current(await self.auths.for_case(case.tenant_id, case.id))
        if auth is not None and renew and auth.status in DECIDED:
            return await self._draft_after(case, auth, channel)
        if auth is not None:
            return auth
        payer = await self._payer(case)
        now = self._now()
        auth = Authorization(
            id=new_id(),
            tenant_id=case.tenant_id,
            case_id=case.id,
            order_id=case.order_id,
            kind="first",
            payer_id=case.payer_id,
            payer_name=payer.name if payer else "",
            channel=channel_of(payer.route if payer else "") or channel,
            status="drafted",
            created_at=now,
            updated_at=now,
        )
        await self.auths.save(auth)
        return auth

    async def _draft_after(
        self, case: Case, decided: Authorization, channel: AuthChannel
    ) -> Authorization:
        """A new request drafted after a decided one, linked to it."""
        now = self._now()
        auth = Authorization(
            id=new_id(),
            tenant_id=case.tenant_id,
            case_id=case.id,
            order_id=decided.order_id,
            kind=follow_up_kind(decided),
            payer_id=case.payer_id or decided.payer_id,
            payer_name=decided.payer_name,
            channel=channel,
            status="drafted",
            created_at=now,
            updated_at=now,
            linked_to=decided.id,
        )
        await self.auths.save(auth)
        return auth

    async def start_renewal(self, tenant_id: UUID, case_id: UUID, *, by: UUID) -> Case:
        """A person starts renewing the approved authorization of an order: a renewal is
        drafted after it. Then they log the submission or the call, as for any request."""
        case = await self._store.lock_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        if case.state == "closed":
            raise ConflictError("this order is closed")
        auths = await self.auths.for_case(tenant_id, case.id)
        working = current(auths)
        if working is not None and working.open:
            raise ConflictError(
                "A request to the payer is already open on this order. Log its submission "
                "or a call instead."
            )
        approved = newest_approved(auths)
        if approved is None:
            raise ValidationError("There is no approved authorization to renew.")
        payer = await self._payer(case)
        renewal = await self._draft_after(
            case, approved, channel_of(payer.route if payer else "") or approved.channel
        )
        await self._auth_log(case, renewal, "recorded", "A person started a renewal.", by=by)
        await self._say(
            tenant_id,
            case.id,
            "prior_auth_assistant",
            "info",
            "A person started a renewal of the authorization.",
        )
        return case

    async def record_submission(
        self,
        tenant_id: UUID,
        case_id: UUID,
        *,
        channel: str,
        submitted_at: datetime,
        reference: str,
        note: str = "",
        by: UUID,
        details: SubmissionDetails | None = None,
    ) -> Case:
        """A person submitted the authorization by hand, on the portal or by fax. Intake
        then checks on it like on one it sent. `details` are the portal, the units asked
        for and the documents that went."""
        case = await self._case(tenant_id, case_id)
        if case.state == "closed":
            raise ConflictError("this order is closed")
        await self._apply_submission(
            case, channel, submitted_at, reference, note, by=by, details=details
        )
        return await self._resume_authorization(case, "a person recorded a submission")

    async def _apply_submission(
        self,
        case: Case,
        channel: str,
        submitted_at: datetime,
        reference: str,
        note: str,
        *,
        by: UUID,
        details: SubmissionDetails | None = None,
    ) -> Authorization:
        now = self._now()
        if submitted_at > now + timedelta(minutes=5):
            raise ValidationError("the submission cannot be in the future")
        how = auth_channel(channel)
        more = clean_submission(details or SubmissionDetails(), channel=how, kinds=DOCUMENT_LABEL)
        agent = await self._agent(case.tenant_id)
        # A submission after a decision is a new request: a renewal or a resubmission.
        auth = await self._working_authorization(case, how, renew=True)
        if not auth.open:
            raise ValidationError(
                "This authorization already has a decision. Answer it on the order first."
            )
        auth = move(
            auth,
            received_status(auth),
            now,
            channel=how,
            reference=reference.strip()[:80] or auth.reference,
            submitted_at=submitted_at,
            checks=0,
            next_check=next_check(now, agent.settings.auth_check_hours),
            reply_filed=False,
            asked_doctor_at=None,
        )
        await self.auths.save(auth)
        await self._auth_log(
            case,
            auth,
            "recorded",
            f"Submitted by a person, by {CHANNEL_LABEL[how].lower()}"
            f"{f' on {more.portal}' if more.portal else ''}.",
            status=auth.status,
            by=by,
            note=note.strip()[:2000],
            at=submitted_at,
            details=more,
        )
        return auth

    async def check_now(self, tenant_id: UUID, case_id: UUID) -> Case:
        """Check the status of a submitted authorization now, without waiting for the
        next check."""
        case = await self._case(tenant_id, case_id)
        auth = current(await self.auths.for_case(tenant_id, case.id))
        if case.stage != "authorization" or auth is None or auth.status not in WAITING:
            raise ValidationError("There is no submitted authorization to check on this order.")
        await self.auths.save(replace(auth, next_check=self._now()))
        return await self._resume_authorization(case, "a person asked for a status check")

    async def _resume_authorization(self, case: Case, why: str) -> Case:
        """After a person's answer: an order at the authorization stage goes on from what
        the authorization now says. Its open items there no longer need an answer."""
        case = await self._case(case.tenant_id, case.id)
        if case.stage != "authorization" or case.state in ("done", "closed"):
            return case
        await self._withdraw(case, "authorization", why)
        case = replace(
            case,
            state="running",
            reason=None,
            detail="",
            wait_until=None,
            waiting_for="",
            retries=0,
            updated_at=self._now(),
        )
        await self._store.save_case(case)
        return await self.advance(case.tenant_id, case.id)

    async def _decide_authorization(
        self, case: Case, item: NeedsYou, resolution: Resolution, *, by: UUID
    ) -> Case | None:
        """A person's answer on an authorization item. None when the answer is not one of
        these."""
        action, values = resolution.action, resolution.values
        running = replace(
            case, state="running", reason=None, detail="", wait_until=None, waiting_for=""
        )
        if action == RECORD_CALL.key:
            await self._apply_call(case, _call_from(values, self._now()), by=by)
            return running
        if action == SENT_BY_HAND.key:
            when = _when_from(values.get("submitted_at", ""), self._now())
            await self._apply_submission(
                case,
                values.get("channel", "fax") or "fax",
                when,
                values.get("reference", ""),
                values.get("note", ""),
                by=by,
                details=SubmissionDetails(
                    portal=values.get("portal", ""),
                    units_requested=values.get("units_requested", ""),
                    documents=tuple(
                        kind.strip() for kind in values.get("documents", "").split(",") if kind
                    ),
                ),
            )
            return running
        auths = await self.auths.for_case(case.tenant_id, case.id)
        auth = current(auths)
        if item.reason == "denial" and action in (RESUBMIT.key, APPEAL.key):
            if auth is None or auth.status != "denied":
                raise ValidationError("there is no denied authorization to answer")
            now = self._now()
            appeal = action == APPEAL.key
            await self.auths.save(
                Authorization(
                    id=new_id(),
                    tenant_id=case.tenant_id,
                    case_id=case.id,
                    order_id=auth.order_id,
                    kind="appeal" if appeal else "resubmission",
                    payer_id=auth.payer_id,
                    payer_name=auth.payer_name,
                    channel="fax" if appeal else auth.channel,
                    status="drafted",
                    created_at=now,
                    updated_at=now,
                    linked_to=auth.id,
                )
            )
            await self._say(
                case.tenant_id,
                case.id,
                "prior_auth_assistant",
                "info",
                "A person chose to appeal the denial."
                if appeal
                else "A person chose to resubmit with more documents.",
            )
            # The person's choice is their approval of this one submission.
            return replace(running, marks=case.marks | {f"{APPROVED}authorization"})
        if item.reason == "denial" and action == SELF_PAY.key:
            agent = await self._agent(case.tenant_id)
            if not agent.settings.self_pay_allowed:
                raise ValidationError("Patient pays is switched off in Settings.")
            return replace(running, marks=case.marks | {AUTH_SELF_PAY}).rated(
                "authorization", "confirmed", "A person chose that the patient pays."
            )
        if item.reason == "authorization_more_info" and action == RESEND.key:
            if auth is None or auth.status != "more_info":
                raise ValidationError("the payer is not waiting for more information")
            await self.auths.save(replace(auth, reply_filed=True))
            return replace(running, marks=case.marks | {AUTH_RESUBMIT})
        if item.reason == "authorization_more_info" and action == ASK_DOCTOR.key:
            if auth is None or auth.status != "more_info":
                raise ValidationError("the payer is not waiting for more information")
            await self.auths.save(replace(auth, asked_doctor_at=None, reply_filed=False))
            return running
        if (
            item.reason in ("authorization_no_answer", "authorization_review")
            and action == CHECK_AGAIN.key
        ):
            if auth is None or auth.status not in WAITING:
                raise ValidationError("there is no submitted authorization to check")
            await self.auths.save(replace(auth, checks=0, next_check=self._now()))
            return running
        return None

    async def _record_approval(
        self, case: Case, order: Order, number: str, ends: str, *, by: UUID
    ) -> None:
        """A person recorded an approval on an item: it goes on the authorization too."""
        auth = await self._working_authorization(case, "phone")
        now = self._now()
        if auth.status != "approved":
            auth = move(
                auth,
                "approved",
                now,
                number=number or auth.number,
                ends=ends or auth.ends,
                decided_on=now.date().isoformat(),
                next_check=None,
            )
            await self.auths.save(auth)
            await self._auth_log(
                case,
                auth,
                "recorded",
                outcome_words("approved", number=auth.number, ends=auth.ends),
                status="approved",
                by=by,
            )
        # A blank answer keeps what the order already has.
        await self._store.save_order(
            replace(
                order,
                authorization_number=number or auth.number or order.authorization_number,
                authorization_expires=ends or auth.ends or order.authorization_expires,
            )
        )

    async def _registration(self, case: Case, agent: IntakeAgent) -> Case:
        if "registered" in case.marks:
            return await self._next(
                self._rate(case, "high", "The patient registered through the link."),
                agent,
                "Patient registered.",
            )
        settings = agent.settings
        choices = (Choice("registered", "The patient is registered"), RETRY, CLOSE)
        consent = await self.patients.consent(case.tenant_id, self._patient_id(case))
        channels = consent.channels()
        if not channels:
            return await self._ask(
                case,
                "patient_not_responding",
                "There is no consent and contact detail on file to send the registration link.",
                choices,
            )
        cancelled = f"{ATTEMPTS_CANCELLED}patient" in case.marks
        if case.waiting_for == "patient" and (
            cancelled or case.attempts > settings.patient_reminders
        ):
            return await self._ask_with_call(
                case,
                "patient_not_responding",
                "A person cancelled the remaining reminders to the patient."
                if cancelled
                else "No reply from the patient after the reminders.",
                choices,
                "patient_schedule",
            )
        await self._hold_in_shadow(case, agent, "registration_link", consent)
        gate = await self._permit(case, agent, "patient_message", "Send the registration link")
        if gate is not None:
            return gate
        # A person's "Try again" after no reply starts a new round with its own keys. The
        # first round keeps the keys it always had.
        again = _round(case, PATIENT_ROUND)
        sent = await self._send_patient(
            case,
            agent,
            "registration_link",
            consent,
            key=f"registration:r{again}:{case.attempts}"
            if again
            else f"registration:{case.attempts}",
            attempt=case.attempts,
        )
        await self._say(
            case.tenant_id,
            case.id,
            case.owner,
            "done" if sent else "info",
            self._sent_words(
                sent,
                agent.settings,
                "Registration reminder sent." if case.attempts else "Registration link sent.",
            )
            if sent
            else "The registration link was already sent. It was not sent again.",
        )
        return self._wait(
            replace(case, attempts=case.attempts + 1),
            timedelta(days=settings.patient_reminder_days),
            "patient",
        )

    # ---- GF11: the Configured checks stage -------------------------------------------------

    async def _configured(self, case: Case, agent: IntakeAgent) -> Case:
        """Run the organization's configured checks on the order, read only
        (`domain/configured_checks.py`). Shadow reports what would have stopped the order
        and goes on; Suggest and Automatic stop for a person on an open mandatory check and
        raise a non-blocking item for each advisory one. Items are raised once per finding,
        and closed when the finding passes or a person accepted it."""
        settings = agent.settings
        if not settings.runs(CHECKS_STAGE):
            # Switched off while an order waited here: its items close and it goes on.
            await self._withdraw(case, CHECKS_STAGE, "the Configured checks stage is off")
            return self._move(case, next_stage(case.stage, settings))
        port = self.configured_checks
        if port is None or case.order_id is None:
            why = "not connected here" if port is None else "the case has no order yet"
            await self._say(
                case.tenant_id, case.id, case.owner, "info", f"Configured checks: {why}."
            )
            return self._move(case, next_stage(case.stage, settings))
        results = await port.run(case.tenant_id, case.order_id, payer=await self._case_payer(case))
        level = settings.level(OWNER[CHECKS_STAGE])
        decision = decide(results.findings, level, case.marks)
        run = ConfiguredRun(
            at=self._now(),
            level=level,
            act=decision.act,
            findings=results.findings,
            accepted=tuple(f.key for f in decision.accepted),
            frozen=results.frozen,
            by_person=CONFIGURED_RERUN in case.marks,
            payer_fallback=results.payer_fallback,
        )
        case = replace(case, configured_checks=run, marks=case.marks - {CONFIGURED_RERUN})
        await self._configured_items(case, decision)
        if decision.act == "report":
            await self._say(
                case.tenant_id,
                case.id,
                case.owner,
                "shadow",
                f"Shadow: configured checks: {run.summary} The order was not stopped.",
            )
            return self._move(case, next_stage(case.stage, settings))
        if decision.act == "stop":
            names = "; ".join(f"{f.label} ({f.reference})" for f in decision.blocking[:5])
            await self._say(
                case.tenant_id,
                case.id,
                case.owner,
                "flag",
                f"Needs you: {REASON_LABEL['configured_check']}.",
            )
            return replace(
                case,
                state="needs_person",
                reason="configured_check",
                detail=f"Mandatory checks not met: {names}."[:1000],
                updated_at=self._now(),
            )
        level_said, why = configured_rating(decision)
        return await self._next(
            case.rated(CHECKS_STAGE, level_said, why),
            agent,
            f"Configured checks: {run.summary}",
        )

    async def _case_payer(self, case: Case) -> CasePayer | None:
        """The payer Intake matched on the case, for the configured checks to read when the
        patient has no policy on file (GF11's known gap). None: no payer was matched."""
        order = (
            await self._store.get_order(case.tenant_id, case.order_id) if case.order_id else None
        )
        payer_id = (order.payer_id if order is not None else "") or case.payer_id
        if not payer_id:
            return None
        return CasePayer(payer_id, case.value("payer_name"), case.value("member_id"))

    async def _configured_items(self, case: Case, decision: Decision) -> None:
        """One open "Needs you" item per open finding, never two: an item still open for
        the same finding is kept; one whose finding passes now, or was accepted, closes.
        At Shadow none is raised and any left open closes."""
        wanted: dict[tuple[str, NeedsReason], Finding] = (
            {}
            if decision.act == "report"
            else {
                (f.key, "configured_check" if f.mandatory else "configured_warning"): f
                for f in (*decision.blocking, *decision.warnings)
            }
        )
        now = self._now()
        kept: set[tuple[str, NeedsReason]] = set()
        for item in await self._store.items(case.tenant_id, case_id=case.id):
            if item.state != "open" or item.reason not in (
                "configured_check",
                "configured_warning",
            ):
                continue
            found = (finding_of(choice.seen for choice in item.choices), item.reason)
            if found in wanted and found not in kept:
                kept.add(found)
                continue
            await self._store.save_item(replace(item, state="withdrawn", resolved_at=now))
            await self._say(
                case.tenant_id,
                case.id,
                item.sub,
                "info",
                f'Closed "{REASON_LABEL[item.reason]}": the check passes now or was accepted.',
            )
        for (key, reason), finding in wanted.items():
            if (key, reason) in kept:
                continue
            ref = (finding_ref(key),)
            choices = tuple(Choice(k, label, seen=ref) for k, label in item_choices(finding))
            if finding.mandatory:
                choices = (*choices, Choice(CLOSE.key, CLOSE.label, seen=ref))
            await self._store.add_item(
                NeedsYou(
                    id=new_id(),
                    tenant_id=case.tenant_id,
                    case_id=case.id,
                    reason=reason,
                    sub=OWNER[CHECKS_STAGE],
                    stage=CHECKS_STAGE,
                    detail=item_words(finding),
                    choices=choices,
                    created_at=now,
                )
            )

    async def _configured_answer(
        self, case: Case, item: NeedsYou, resolution: Resolution, *, by: UUID
    ) -> Case:
        """A person's answer on a mandatory finding: "Fixed: check again" runs the checks
        again; "Accept and go on" keeps the person's reason as a sealed note and marks the
        finding accepted on this order. The stage then runs again and goes on only when no
        other mandatory finding is open."""
        key = finding_of(choice.seen for choice in item.choices)
        marks = set(case.marks)
        if resolution.action == CONFIGURED_ACCEPT and key:
            why = resolution.note.strip()
            if not why:
                raise ValidationError("say why the order may go on although the check is not met")
            await self._keep_reason(case, f"Configured check accepted ({key}): {why}", by)
            marks.add(f"{CONFIGURED_ACCEPTED}{key}")
        if case.stage != CHECKS_STAGE or case.state != "needs_person":
            # The order is no longer stopped here: the answer is kept, nothing moves.
            return replace(case, marks=frozenset(marks))
        return replace(
            case,
            state="running",
            reason=None,
            detail="",
            marks=frozenset(marks | {CONFIGURED_RERUN}),
            wait_until=None,
            retries=0,
        )

    async def _review(self, case: Case, agent: IntakeAgent) -> Case:
        if "reviewed" in case.marks:
            return await self._next(
                self._rate(case, "confirmed", "A person reviewed and approved the order."),
                agent,
                "Reviewed and approved.",
            )
        level = agent.settings.level("intake")
        if level == "shadow":
            return await self._stop_shadow(case, "Send the order for review")
        order = await self._order_of(case)
        gaps = claim_gaps(
            order,
            has_name_and_dob=bool(
                case.value("patient_first_name")
                and case.value("patient_last_name")
                and case.value("patient_dob")
            ),
            has_address=bool(case.value("patient_address") and case.value("patient_zip")),
            has_member_id=bool(case.value("member_id")),
            branch=await self.billing_provider(agent, case),
        )
        by_hand = sorted(
            m for m in case.marks if m.startswith("by_hand:") or m == "qualified_by_hand"
        )
        sure = overall(replace(case, steps=tuple(s for s in case.steps if s.stage != "review")))
        # A match decision that needs a person stops the order here, whatever else passed.
        undecided = (await self.matches.decisions(case, agent.settings)).blocking_words
        if not undecided and not stops_at_review(
            level, gaps=bool(gaps), by_hand=bool(by_hand), confidence=sure.level
        ):
            return await self._next(
                self._rate(case, "high", "Passed every check at high confidence."),
                agent,
                "Passed every check. No review needed.",
            )
        if gaps:
            detail = "A claim would still need: " + "; ".join(gaps) + "."
        elif by_hand:
            detail = "Complete. Some steps were done by a person; please check them."
        elif sure.level not in ("high", "confirmed"):
            detail = (
                f"Complete, but the order's confidence is {LABEL[sure.level]}. "
                f"{sure.reason} Please check it."
            )
        else:
            detail = "Complete and checked. Approve to continue."
        if undecided:
            detail = f"{undecided} {detail}"[:1000]
        return await self._ask(
            case, "ready_for_review", detail, (Choice("approve", "Approve"), CLOSE)
        )

    async def _time_requested(self, case: Case) -> Case:
        """The patient asked for a setup time on the secure link. An order waiting for its
        setup picks it up now. A time asked before, still waiting for a person, is replaced
        by the new one."""
        if case.state == "needs_person" and case.reason == "confirm_setup_time":
            await self._withdraw(case, case.stage, "the patient chose another time")
            case = replace(case, state="running", reason=None, detail="", updated_at=self._now())
            await self._store.save_case(case)
            return await self.advance(case.tenant_id, case.id)
        if case.state == "waiting" and case.waiting_for == "setup":
            case = replace(case, state="running", updated_at=self._now())
            await self._store.save_case(case)
            return await self.advance(case.tenant_id, case.id)
        return case

    async def _hold_stock(self, case: Case, agent: IntakeAgent) -> Case:
        """Hold stock for the order's lines before delivery (`application/stock.py`).
        Not enough stock stops only this step, with an item that names the item. In
        Shadow nothing is held."""
        stock = self.stock
        if stock is None:
            return case
        order = await self._order_of(case)
        plan = await stock_plan(self.catalogue, case, order)
        if not plan.lines and not plan.undecided:
            return replace(case, marks=case.marks | {STOCK_HELD})
        if agent.settings.level("scheduling_assistant") == "shadow":
            await self._say(
                case.tenant_id,
                case.id,
                case.owner,
                "info",
                f"Shadow: stock would be held for {len(plan.lines)} line(s).",
            )
            return case
        outcome = await stock.hold(case.tenant_id, order.id, plan.lines) if plan.lines else None
        case = replace(case, marks=case.marks | {STOCK_TRIED})
        short = outcome.short if outcome is not None else ()
        if short or plan.undecided:
            return await self._ask(
                case, "stock_short", short_words(short, plan.undecided), (RETRY, STOCK_SKIP, CLOSE)
            )
        await self._say(
            case.tenant_id,
            case.id,
            case.owner,
            "done",
            f"Stock held for {len(plan.lines)} line(s).",
        )
        return replace(case, marks=case.marks | {STOCK_HELD})

    async def _schedule(self, case: Case, agent: IntakeAgent) -> Case:
        if "setup_done" in case.marks:
            return await self._next(
                self._rate(case, "confirmed", "Staff marked the setup as done."),
                agent,
                "Setup done.",
            )
        if self.stock is not None and not case.marks & {STOCK_HELD, STOCK_SKIPPED}:
            case = await self._hold_stock(case, agent)
            if case.state != "running":
                return case
        booked = live(await self._store.appointments(case.tenant_id, case.id))
        if booked is not None and booked.status == "requested":
            # No scheduling system is connected: a person books the time and confirms it.
            zone_name = agent.settings.time_zone
            when = (
                f"{day_words(booked.starts_at, zone_name)}, "
                f"{time_words(booked.starts_at, booked.ends_at, zone_name)}"
            )
            return await self._ask(
                case,
                "confirm_setup_time",
                f"The patient asked for a {SETUP_LABEL[booked.kind].lower()} on {when}. "
                "Book it in your schedule, then confirm it here.",
                (CONFIRM_TIME, OTHER_TIME, CLOSE),
            )
        if booked is not None and booked.status == "confirmed":
            await self._courtesy(case, agent, "setup_confirmed")
            await self._plan_reminder(case, agent, booked)
            return self._wait(case, None, "setup")
        if case.waiting_for == "setup":
            return self._wait(case, None, "setup")
        consent = await self.patients.consent(case.tenant_id, self._patient_id(case))
        if consent.channels():
            await self._hold_in_shadow(case, agent, "order_confirmed", consent)
            gate = await self._permit(
                case, agent, "patient_message", "Tell the patient the order is ready"
            )
            if gate is not None:
                return gate
            sent = await self._send_patient(
                case, agent, "order_confirmed", consent, key="confirmed"
            )
            await self._say(
                case.tenant_id,
                case.id,
                case.owner,
                "done",
                self._sent_words(sent, agent.settings, "Patient told the order is ready."),
            )
        else:
            await self._say(
                case.tenant_id,
                case.id,
                case.owner,
                "flag",
                "No consent on file: book the setup by phone.",
            )
        return self._wait(case, None, "setup")

    async def _handover(self, case: Case, agent: IntakeAgent) -> Case:
        gate = await self._permit(
            case, agent, "handover", "Enter the finished order in your system"
        )
        if gate is not None:
            return gate
        stop = agent.settings.stop()
        if stop is not None and stop.scope != "order":
            # GF15: the patient (and the documents) only; a person makes the order there.
            return await self._hand_over_part(case, agent, stop.scope)
        order = await self._order_of(case)
        system = _need(self._outside.dme, "Your order system")
        record = DmeOrder(
            first_name=case.value("patient_first_name"),
            last_name=case.value("patient_last_name"),
            birth_date=case.value("patient_dob"),
            member_id=case.value("member_id"),
            payer_id=order.payer_id,
            physician_npi=order.physician_npi,
            lines=tuple(
                DmeOrderLine(item.hcpcs, item.units, item.diagnoses) for item in order.items
            ),
            authorization_number=order.authorization_number,
            same_or_similar=order.same_similar,
        )
        # The newest insurance verification note saved on the order goes with it.
        verification = [
            note.text
            for note in await self._store.notes(case.tenant_id, case_id=case.id)
            if note.kind == VERIFICATION_NOTE
        ]
        if verification:
            record = replace(record, notes=(verification[0],))
        # A connector that says what it did also takes the order's documents.
        reports = system if isinstance(system, DmeEntryReport) else None
        if reports is not None:
            record = replace(record, documents=await self._handover_documents(case, order.number))
        tenant = case.tenant_id
        try:
            external = await self._once(
                case,
                "handover",
                0,
                lambda key: system.enter_order(record, idempotency_key=key, tenant_id=tenant),
            )
        finally:
            entry = reports.entry(action_key(case.id, "handover", 0)) if reports else None
            await self._keep_screens(case, entry)
        back = await asyncio.to_thread(system.read_order, external, tenant_id=tenant)
        matched = back == record
        if entry is not None:
            await self._say(
                case.tenant_id, case.id, "intake", "done", _handover_done(entry, matched)
            )
        # What was done is kept on the order for the case page, also when it read back
        # differently: then the order stays open and the card says what differed.
        done = _handover_record(entry, external, record, back, matched=matched, at=self._now())
        order = replace(order, extras=replace(order.extras, handover=done))
        if not matched:
            await self._store.save_order(order)
            return await self._ask(
                case,
                "system_problem",
                "The order read back from your system does not match what was sent.",
                (RETRY, BY_HAND, CLOSE),
            )
        await self._store.save_order(
            replace(order, external_id=external, state="done", closed_at=self._now())
        )
        await self._say(
            case.tenant_id,
            case.id,
            "intake",
            "done",
            f"Order {order.number} entered and read back.",
        )
        case = self._rate(case, "high", "Entered in your system and read back the same.")
        return replace(
            self._move(case, "done"),
            wait_until=self._now() + timedelta(days=agent.settings.follow_up_days),
            waiting_for="follow_up",
        )

    async def _hand_over_part(self, case: Case, agent: IntakeAgent, scope: HandoverScope) -> Case:
        """GF15: Hand over gives the client's order system the patient (found or added), and
        for `patient_and_documents` the order's documents on that patient, through GF16's
        operations. No order is entered there: a person makes it (the endpoint's task).

        Each step has a key built from the case (`case:<id>:patient`,
        `case:<id>:document:<document>`), and `integrations` keeps the ids it got: asking
        again after a person settled a problem never adds a second patient nor files a
        document twice. A step only a person can settle, or one switched off, stops the
        order with an item (and `integrations` raises its own on the record); a failure is
        tried again later, then asked of a person."""
        port = self.order_system
        if port is None:
            return await self._ask(
                case,
                "order_system_off",
                "Your order system's patient and document steps are not connected here: "
                "add the patient there by hand, or connect them and try again.",
                (RETRY, BY_HAND, CLOSE),
            )
        if case.patient_id is None:
            raise ConflictError("the case has no patient yet")
        order = await self._order_of(case)
        tenant = case.tenant_id
        patient = await port.ensure_patient(
            tenant, self._handover_patient(case, order), key=f"case:{case.id}:patient"
        )
        if patient.state != "done":
            return await self._order_system_stop(case, "The patient", patient)
        files = 0
        if scope == "patient_and_documents":
            for document, file in await self._cut_documents(case, order.number):
                document_id = uuid5(
                    case.id, f"{document.fax_id or case.fax_id}:{document.kind}:{document.pages}"
                )
                filed = await port.upload_document(
                    tenant,
                    case.patient_id,
                    HandoverFile(
                        document_id=document_id,
                        name=file.name,
                        content_type=file.content_type,
                        data=file.data,
                        kind=file.kind,
                        folder=file.folder,
                    ),
                    key=f"case:{case.id}:document:{document_id}",
                )
                if filed.state != "done":
                    return await self._order_system_stop(case, "A document", filed)
                files += 1
        found = "added to" if patient.created else "found in"
        said = f"Patient {found} your order system"
        if scope == "patient_and_documents":
            said += f"; {files} document{'' if files == 1 else 's'} put on the patient there"
        await self._say(case.tenant_id, case.id, "intake", "done", f"{said}.")
        case = self._rate(case, "high", f"{said}.")
        run = EndpointRun(
            stopped_at="handover",
            last="handover",
            scope=scope,
            at=self._now(),
            patient_ref=patient.external_id,
            patient_created=patient.created,
            files=files,
        )
        return replace(self._move(case, "done"), endpoint=run)

    def _handover_patient(self, case: Case, order: Order) -> HandoverPatient:
        assert case.patient_id is not None
        values = {
            name: case.value(field)
            for name, field in (
                ("patient.phone", "patient_phone"),
                ("patient.address", "patient_address"),
                ("patient.city", "patient_city"),
                ("patient.state", "patient_state"),
                ("patient.zip", "patient_zip"),
            )
            if case.value(field)
        }
        return HandoverPatient(
            patient_id=case.patient_id,
            first_name=case.value("patient_first_name"),
            last_name=case.value("patient_last_name"),
            birth_date=case.value("patient_dob"),
            member_id=case.value("member_id"),
            payer_id=order.payer_id or case.payer_id,
            values=values,
        )

    async def _order_system_stop(self, case: Case, what: str, step: HandoverStep) -> Case:
        """A step of the client's order system did not go through. A failure is tried again
        later (1, 5, 30, 120 minutes), then asked of a person; a step only a person can
        settle, or one that is off, is asked at once."""
        problem = step.problem or "the order system did not say why"
        if step.state == "failed" and case.retries < len(RETRY_AFTER):
            return replace(
                self._wait(case, RETRY_AFTER[case.retries], case.waiting_for, after_failure=True),
                retries=case.retries + 1,
            )
        reason: NeedsReason = (
            "order_system_match"
            if step.state == "person"
            else "order_system_off"
            if step.state == "off"
            else "order_system_failed"
        )
        return await self._ask(
            case, reason, f"{what} in your order system: {problem}"[:1000], (RETRY, BY_HAND, CLOSE)
        )

    async def _at_endpoint(self, case: Case, agent: IntakeAgent, last: Stage) -> Case:
        """GF15: the order reached Done with the organization's endpoint on. The case keeps
        where it stopped; the person's task, if the endpoint names one, becomes a "Needs
        you" item for its role (never two: a case whose task was raised keeps it)."""
        stop = agent.settings.stop()
        if stop is None:
            return case
        run = case.endpoint
        if run is not None and (run.task_item is not None or not stop.task):
            return case
        if run is None:
            run = EndpointRun(
                stopped_at=stop.stop_after, last=last, scope=stop.scope, at=self._now()
            )
        else:
            run = replace(run, stopped_at=stop.stop_after, last=last)
        task = stop.task
        if task is not None:
            item_id = new_id()
            detail = f"{task.label}."
            if task.instructions:
                detail += f" {task.instructions}"
            if task.role:
                detail += f" For the {task.role} role."
            await self._store.add_item(
                NeedsYou(
                    id=item_id,
                    tenant_id=case.tenant_id,
                    case_id=case.id,
                    reason="endpoint_task",
                    sub="intake",
                    stage="done",
                    detail=detail[:1000],
                    choices=(Choice("done", "Done"),),
                    created_at=self._now(),
                    assigned_role=task.role,
                    due_at=self._now() + timedelta(hours=task.due_hours)
                    if task.due_hours
                    else None,
                )
            )
            run = replace(run, task_label=task.label, task_role=task.role, task_item=item_id)
        case = replace(case, endpoint=run)
        await self._say(case.tenant_id, case.id, "intake", "info", f"{run.words}.")
        if task is not None:
            await self._say(
                case.tenant_id,
                case.id,
                "intake",
                "flag",
                f"Needs you: {REASON_LABEL['endpoint_task']}: {task_words(task)}.",
            )
        return case

    async def _follow_up(self, case: Case) -> None:
        agent = await self._agent(case.tenant_id)
        cleared = replace(case, wait_until=None, waiting_for="")
        if case.shadow:
            # Stopped in Shadow: nothing was delivered, so there is nothing to follow up.
            await self._store.save_case(cleared)
            return
        if (
            case.patient_id
            and may(agent.settings.level("scheduling_assistant"), "patient_message") == "act"
        ):
            consent = await self.patients.consent(case.tenant_id, case.patient_id)
            if consent.channels() and self._messaging.connected():
                try:
                    sent = await self._send_patient(
                        case, agent, "follow_up", consent, key="follow_up"
                    )
                    await self._say(
                        case.tenant_id,
                        case.id,
                        "scheduling_assistant",
                        "done",
                        self._sent_words(sent, agent.settings, "Follow-up sent."),
                    )
                except OutsideSystemError:
                    pass
        await self._store.save_case(cleared)

    # ---- the client's own process ---------------------------------------------------
    #
    # What the process says is decided in `application/process.py`; here it is carried
    # out through the usual paths: `_ask` for a person, `_send_patient` for a message, the
    # case marks for what a rule set. An order with no approved process only gets the
    # time it entered each step recorded.

    def _why(self, applied: Applied, rule: str) -> str:
        """How an activity line names what changed a decision: the rule, the process, its
        version and the rule set's id."""
        name = f" '{applied.name}'" if applied.name else ""
        return (
            f"your rule '{rule}' (process{name}, version {applied.version}, "
            f"rule set {applied.rule_set_id})"
        )

    async def _follow(self, case: Case, plan: Plan) -> Case:
        """Keep on the case the process it follows now, and say when that changes."""
        process_id, version, name = process_ref(plan.applied)
        if (case.process_id, case.process_version) == (process_id, version):
            return case
        case = replace(case, process_id=process_id, process_version=version, process_name=name)
        if plan.applied is not None:
            await self._say(
                case.tenant_id,
                case.id,
                "intake",
                "process",
                f"This order follows {plan.applied.words()}, rule set {plan.applied.rule_set_id}.",
            )
        elif case.entered:
            await self._say(
                case.tenant_id,
                case.id,
                "intake",
                "process",
                "No process of yours fits this order any more: the built-in process applies.",
            )
        return case

    async def _enter(self, case: Case, plan: Plan, agent: IntakeAgent) -> Case:
        """Before a step runs: the rules on entering it, then the custom steps due before
        it. The case comes back running at the same stage when the step may run, moved on
        when the step is skipped or switched off, or waiting on a person. `agent` has the
        client's own Intake settings."""
        stage = case.stage
        applied = plan.applied
        if applied is None or stage not in STEP_STAGES:
            return replace(case, entered=stage, step_since=self._now(), custom_step="")
        facts = await self.processes.facts(case, plan)
        for fired in self.processes.fired(plan, "entering", stage, facts, case):
            case, stopped = await self._carry_out(case, plan, fired)
            if stopped:
                return case
        # Recompute with what the rules marked: a step skipped is off now.
        plan = await self.processes.plan(case, agent)
        settings = plan.agent.settings
        if stage != "review" and not settings.runs(stage):
            return self._move(case, next_stage(stage, settings))
        while (custom := self.processes.next_custom(plan, case, facts)) is not None:
            if custom.kind == "person_task":
                return await self._open_custom(case, custom, applied)
            if custom.kind in BLOCK_KINDS:
                waits = await self._open_block(case, custom, applied, settings)
                if waits is not None:
                    return waits
                case = replace(case, marks=case.marks | {f"{CUSTOM_DONE}{custom.key}"})
                continue
            await self._process_message(
                case,
                plan.agent,
                cast(PatientKind, custom.template),
                key=f"process:custom:{custom.key}",
                why=f"your custom step '{custom.label}' ({applied.words()})",
            )
            case = replace(case, marks=case.marks | {f"{CUSTOM_DONE}{custom.key}"})
        return replace(case, entered=stage, step_since=self._now(), custom_step="")

    async def _finished(self, case: Case, plan: Plan, finished: Stage) -> Case:
        """After a step moved the order on: the rules on finishing it."""
        if plan.applied is None or finished not in STEP_STAGES or case.state == "closed":
            return case
        facts = await self.processes.facts(case, plan)
        for fired in self.processes.fired(plan, "finished", finished, facts, case):
            case, stopped = await self._carry_out(case, plan, fired)
            if stopped:
                return case
        return case

    async def _open_block(
        self, case: Case, custom: CustomStep, applied: Applied, settings: Settings
    ) -> Case | None:
        """A block of the agent builder. A wait block waits. A browser agent block follows
        the step's level (`_agent_block`). A voice call block is gated by the step's
        autonomy level like any outside effect: at Shadow it is only noted; otherwise it
        opens a task for a person, because calls from a process step are not switched on
        yet. None: the order goes on."""
        done = f"{CUSTOM_DONE}{custom.key}"
        if custom.kind == "wait":
            hours = custom.wait_hours or 1
            waited = replace(case, marks=case.marks | {done}, step_since=self._now())
            return self._wait(waited, timedelta(hours=hours), "process_wait")
        if custom.kind == "browser_agent":
            return await self._agent_block(case, custom, applied, settings)
        effect: Effect = (
            "patient_message" if custom.voice_purpose == "patient_schedule" else "lookup"
        )
        level = settings.level(OWNER[case.stage])
        if level == "shadow" or may(level, effect) == "stop":
            await self._say(
                case.tenant_id,
                case.id,
                case.owner,
                "process",
                f"Shadow: {block_words(custom)} would happen here; nothing was run. "
                f"From {applied.words()}.",
            )
            return None
        task = replace(
            custom,
            label=_first_upper(block_words(custom)[:200]),
            instructions=(
                custom.instructions
                + (" " if custom.instructions else "")
                + "Do this in the website or on the phone, then mark it done."
            ).strip(),
        )
        return await self._open_custom(case, task, applied)

    async def _agent_block(
        self, case: Case, custom: CustomStep, applied: Applied, settings: Settings
    ) -> Case | None:
        """A browser agent block (owner decision, 1 Dec 2026), through `agent_gate`, which
        asks `may` like any outside effect. Shadow never runs the agent: it records what it
        would have done. Suggest waits for a person to press Run. Automatic runs it alone,
        but only its approved, switched-on version; otherwise it waits for a person, with
        the reason. A person's Run runs the approved version too. The run is kept once per
        block and order (`_once`-style key): one that finished is never run again, and one
        whose result is not known is never run again blindly for an agent that saves.
        None: the order goes on."""
        level = settings.level(OWNER[case.stage])
        agents = self._outside.process_agents
        agent_id = UUID(custom.agent_id)
        standing = await agents.standing(case.tenant_id, agent_id) if agents is not None else None
        decision = agent_gate(level, standing)
        if decision.gate == "record":
            await self._say(
                case.tenant_id,
                case.id,
                case.owner,
                "process",
                f"Shadow: {block_words(custom)} would happen here; nothing was run. "
                f"From {applied.words()}.",
            )
            return None
        pressed = f"{AGENT_GO}{custom.key}" in case.marks
        if decision.gate == "ask" and not pressed:
            return await self._agent_waits(case, custom, applied, decision.reason)
        kind = f"process_agent:{custom.key}"
        key = action_key(case.id, kind)
        earlier = await self._store.get_action(case.tenant_id, key)
        if earlier is not None and earlier.state == "confirmed":
            # Already run for this order: a repeat does nothing.
            return None
        if earlier is not None and earlier.state == "started" and custom.agent_writes:
            return await self._agent_waits(
                case,
                custom,
                applied,
                "an earlier run may have saved in the website; check there before doing it again",
                can_run=False,
            )
        if agents is None:
            return await self._agent_waits(
                case, custom, applied, "browser agents are not switched on here"
            )
        inputs = {name: case.value(source) for name, source in custom.agent_inputs}
        missing = [source for name, source in custom.agent_inputs if not inputs[name].strip()]
        if missing:
            return await self._agent_waits(
                case, custom, applied, f"the order has no {', '.join(missing)} to give the agent"
            )
        await self._record(case, key, kind, "started")
        result = await agents.run(case.tenant_id, agent_id, case_id=case.id, inputs=inputs)
        if result.outcome == "unknown":
            # It may have saved: the record stays "started", so it is never run again blindly.
            await self._record(case, key, kind, "started", problem=result.problem)
            return await self._agent_waits(
                case,
                custom,
                applied,
                f"the run stopped after a step that saves, so it may have saved ({result.problem})",
                can_run=False,
            )
        if result.outcome != "done":
            await self._record(case, key, kind, "failed", problem=result.problem)
            return await self._agent_waits(
                case, custom, applied, f"the run did not finish ({result.problem})"
            )
        await self._record(case, key, kind, "confirmed", result.run_id)
        who = "after a person pressed Run" if pressed else "by itself"
        await self._say(
            case.tenant_id,
            case.id,
            case.owner,
            "process",
            f'Ran the browser agent "{custom.agent_name}" version {result.version} {who} '
            f"(run {result.run_id[:8]}). From {applied.words()}.",
        )
        return None

    async def _agent_waits(
        self,
        case: Case,
        custom: CustomStep,
        applied: Applied,
        reason: str = "",
        *,
        can_run: bool = True,
    ) -> Case:
        """A browser agent block waits for a person: Run (the approved version), Done (done
        by hand) or Skip. The reason, when Automatic could not run it, is on the item."""
        why = f" It did not run by itself: {reason}." if reason else ""
        task = replace(
            custom,
            label=_first_upper(block_words(custom)[:200]),
            instructions=(
                custom.instructions
                + (" " if custom.instructions else "")
                + (
                    f'Press "{AGENT_RUN}" to run the agent, or do it in the website and mark '
                    "it done."
                    if can_run
                    else "Do it in the website, then mark it done."
                )
                + why
            ).strip(),
        )
        # A new press of Run is needed: an earlier one is used up.
        case = replace(case, marks=case.marks - {f"{AGENT_GO}{custom.key}"})
        choices = (Choice("run", AGENT_RUN),) if can_run else ()
        return await self._open_custom(case, task, applied, first=choices)

    async def _open_custom(
        self, case: Case, custom: CustomStep, applied: Applied, *, first: tuple[Choice, ...] = ()
    ) -> Case:
        """A custom step for a person: a "Needs you" item with the client's instructions.
        The order waits until a person marks it done or skips it with a reason."""
        detail = f"{custom.label}."
        if custom.instructions:
            detail += f" {custom.instructions}"
        if custom.role:
            detail += f" For the {custom.role} role."
        detail += f" From {applied.words()}."
        case = replace(case, custom_step=custom.key, step_since=self._now())
        return await self._ask(
            case,
            "custom_step",
            detail[:1000],
            (*first, Choice("done", "Done"), Choice("skip", "Skip, with a reason"), CLOSE),
        )

    async def _carry_out(self, case: Case, plan: Plan, fired: Fired) -> tuple[Case, bool]:
        """Do one action a rule fired, through the usual paths. True when the order now
        waits on a person."""
        assert plan.applied is not None
        rule, action = fired.rule, fired.action
        why = self._why(plan.applied, rule.name)
        case = replace(case, marks=case.marks | {fired_mark(rule, rule.step)})
        sub = case.owner

        async def say(text: str, kind: ActivityKind = "process") -> None:
            await self._say(case.tenant_id, case.id, sub, kind, f"{text}: {why}.")

        if action.kind == "skip_step":
            target = action.step or rule.step
            skipped = {target, "documents"} if target == "qualify" else {target}
            case = replace(case, marks=case.marks | {f"{SKIP}{s}" for s in skipped})
            await say(f"Skipped {STAGE_LABEL[target]}")
            return case, False
        if action.kind == "set_autonomy" and action.level is not None:
            target = action.step or rule.step
            prefix = f"{LEVEL}{target}:"
            kept = frozenset(m for m in case.marks if not m.startswith(prefix))
            case = replace(case, marks=kept | {f"{prefix}{action.level}"})
            await say(
                f"{STAGE_LABEL[target]} asked to run at {action.level} for this order, within "
                "the levels your settings allow"
            )
            return case, False
        if action.kind in ("set_board_status", "stop_for_person") and action.board_status:
            keys = {status.key for status in plan.agent.settings.statuses}
            if action.board_status in keys:
                case = replace(case, board=action.board_status)
                await say(f"Moved to the board status '{action.board_status}'")
            else:
                await say(
                    f"'{action.board_status}' is not one of your board statuses, so the order "
                    "stays in its usual column",
                    "flag",
                )
        if action.kind == "stop_for_person":
            await say(f'Stopped for a person: "{action.reason}"')
            stopped = await self._ask(
                case,
                "process_stop",
                f"{action.reason}. From {why}.",
                (Choice("go_on", "Go on"), CLOSE),
            )
            return stopped, True
        if action.kind == "hold_order":
            await say(f'Order held: "{action.reason}"')
            held = await self._ask(
                case,
                "order_on_hold",
                f"{action.reason}. From {why}.",
                (Choice("release", "Release the hold"), CLOSE),
            )
            return held, True
        if action.kind == "assign_to_role":
            case = replace(case, assigned_role=action.role)
            await say(f"Assigned to the {action.role} role")
        elif action.kind == "set_priority" and action.priority is not None:
            case = replace(case, priority=action.priority)
            await say(f"Priority set to {action.priority}")
        elif action.kind == "offer_self_pay":
            case = replace(case, marks=case.marks | {PROCESS_SELF_PAY})
            await say('"The patient pays" is offered if the payer denies the authorization')
        elif action.kind == "add_task":
            await self._raise_seen(case, "process_task", f"{action.task}. From {why}.")
            await say(f'Task added: "{action.task}"')
        elif action.kind == "send_message":
            await self._process_message(
                case,
                plan.agent,
                cast(PatientKind, action.template),
                key=f"process:{rule.key}:{rule.step}",
                why=why,
            )
        return case, False

    async def _raise_seen(self, case: Case, reason: NeedsReason, detail: str) -> None:
        """A "Needs you" item for a person to see while the order goes on."""
        if await self._open_item(case, case.stage, reason) is not None and reason != "process_task":
            return
        await self._store.add_item(
            NeedsYou(
                id=new_id(),
                tenant_id=case.tenant_id,
                case_id=case.id,
                reason=reason,
                sub=case.owner,
                stage=case.stage,
                detail=detail[:1000],
                choices=(Choice("done", "Done"),),
                created_at=self._now(),
            )
        )

    async def _process_message(
        self, case: Case, agent: IntakeAgent, kind: PatientKind, *, key: str, why: str
    ) -> None:
        """A message the client's process sends the patient, through the one sending path:
        Shadow holds it, the consent gate and do-not-contact refuse it, and outside the
        contact hours it waits. Sent once for each rule or custom step. It never stops the
        order: what stops it is said in the activity and on the timeline."""
        label = MESSAGE_LABEL[kind]
        sub = SENDER[kind]
        if case.patient_id is None:
            await self._say(
                case.tenant_id,
                case.id,
                sub,
                "process",
                f'"{label}" was not sent: there is no patient on the order yet. From {why}.',
            )
            return
        known = await self._store.messages(case.tenant_id, case.id)
        if any(m.key.startswith(f"{key}:") and m.status in ASKED for m in known):
            return
        # The stricter of the sender's level and the level of the step the order is at.
        levels: list[Autonomy] = [agent.settings.level(sub), agent.settings.level(case.owner)]
        level = min(levels, key=lambda found: RANK[found])
        consent = await self.patients.consent(case.tenant_id, case.patient_id)
        if may(level, "patient_message") == "stop":
            for channel in consent.channels() or ("text",):
                await self._log(case, "patient", channel, kind, "held", key=f"{key}:{channel}")
            await self._say(
                case.tenant_id,
                case.id,
                sub,
                "shadow",
                f'Shadow: would now tell the patient "{label}". From {why}.',
            )
            return
        if not consent.channels():
            await self._log(case, "patient", "text", kind, "no_consent", key=f"{key}:text")
            await self._say(
                case.tenant_id,
                case.id,
                sub,
                "process",
                f'"{label}" was not sent: there is no consent on file to message the patient. '
                f"From {why}.",
            )
            return
        if not self._messaging.connected():
            for channel in consent.channels():
                await self._log(case, "patient", channel, kind, "not_connected")
            await self._say(
                case.tenant_id,
                case.id,
                sub,
                "process",
                f'"{label}" was not sent: patient messaging is not connected. From {why}.',
            )
            return
        try:
            sent = await self._send_patient(case, agent, kind, consent, key=key)
        except OutsideSystemError:
            await self._say(
                case.tenant_id, case.id, sub, "flag", f'"{label}" could not be sent. From {why}.'
            )
            return
        await self._say(
            case.tenant_id,
            case.id,
            sub,
            "process",
            self._sent_words(sent, agent.settings, f'Patient told: "{label}". From {why}.'),
        )

    async def time_limits(self, tenant_id: UUID, *, checkpoint: Checkpoint | None = None) -> int:
        """The background pass over open orders that follow a process of the client's: a
        step or custom step over its time limit raises one "Needs you" item, and rules
        that fire after waiting in a step are carried out. With a checkpoint each order is
        its own unit. Returns how many orders something was done for.

        On the built-in process nothing is timed, unless the organization switched on
        "overdue on the built-in process" (audit C0264): then a step past its hours raises
        one "Needs you" item for each visit of the step, the same item as a time limit."""
        agent = await self._store.agent(tenant_id)
        if agent is None:
            return 0
        done = 0
        cases = [
            case
            for case in await self._store.work_cases(tenant_id, finished_limit=0)
            if case.state in ("running", "waiting", "needs_person")
        ]
        # Every open order's plan at once: its order and process were read one order at a
        # time before, four queries for each open order on every pass.
        plans = await self.processes.plans(cases, agent)
        accuracy = await self.accuracy_settings(tenant_id)
        for case in cases:
            plan = plans[case.id]
            if plan.applied is None:
                # No process of the client's fits: nothing fires. A step is timed only
                # when the organization switched on the built-in process's times.
                if accuracy.builtin_overdue:

                    async def builtin(case: Case = case) -> bool:
                        return await self._builtin_time_check(case, accuracy)

                    if await isolated(checkpoint, "case_time", case.id, builtin):
                        done += 1
                continue

            async def one(case: Case = case, plan: Plan = plan) -> bool:
                return await self._time_check(case, plan)

            if await isolated(checkpoint, "case_time", case.id, one):
                done += 1
        return done

    async def _time_check(self, case: Case, plan: Plan) -> bool:
        if plan.applied is None:
            return False
        acted = False
        over = self.processes.over_time(plan, case)
        if over is not None:
            what, limit = over
            custom = plan.applied.process.custom(case.custom_step) if case.custom_step else None
            name = f"'{custom.label}'" if custom is not None else STAGE_LABEL[case.stage]
            detail = f"{name} has taken over {limit} hours, the limit in {plan.applied.words()}."
            await self._raise_seen(case, "step_over_time", detail)
            await self._say(case.tenant_id, case.id, case.owner, "flag", f"Needs you: {detail}")
            case = replace(case, marks=case.marks | {f"{OVER_TIME}{what}"})
            acted = True
        if case.state in ("running", "waiting"):
            facts = await self.processes.facts(case, plan)
            for fired in self.processes.fired(plan, "waiting_hours", case.stage, facts, case):
                case, stopped = await self._carry_out(case, plan, fired)
                acted = True
                if stopped:
                    break
        if acted:
            await self._store.save_case(replace(case, updated_at=self._now()))
        return acted

    async def _builtin_time_check(self, case: Case, accuracy: AccuracySettings) -> bool:
        """One order on the built-in process: past its step's hours, one "Needs you" item
        for this visit of the step. Nothing else changes: the order goes on as before."""
        limit = builtin_over(
            accuracy,
            stage=case.stage,
            state=case.state,
            hours=hours_since(case.step_since, self._now()),
        )
        mark = f"{BUILTIN_OVER}{episode_key(case.stage, case.step_since)}"
        if limit is None or mark in case.marks:
            return False
        detail = (
            f"{STAGE_LABEL[case.stage]} has taken over {limit} hours, the time your "
            "organization set for this step of the built-in process."
        )
        await self._raise_seen(case, "step_over_time", detail)
        await self._say(case.tenant_id, case.id, case.owner, "flag", f"Needs you: {detail}")
        await self._store.save_case(
            replace(case, marks=case.marks | {mark}, updated_at=self._now())
        )
        return True

    async def delay_notices(self, tenant_id: UUID, *, checkpoint: Checkpoint | None = None) -> int:
        """The background pass that tells patients of a delay, when the organization
        switched the delay notice on (audit C0262): an order that has waited at one step
        for the organization's days gets one patient message for that delay. It goes only
        through the one sending path (`_process_message`): Shadow holds it, the consent gate
        and do-not-contact refuse it, outside the contact hours it waits, and at Suggest a
        channel whose send permission is off waits for a person. Never twice for one delay;
        the order itself never changes step. Returns how many orders it was drafted for."""
        accuracy = await self.accuracy_settings(tenant_id)
        if not accuracy.delay_notice:
            return 0
        agent = await self._store.agent(tenant_id)
        if agent is None:
            return 0
        done = 0
        for case in await self._store.work_cases(tenant_id, finished_limit=0):
            if not self._is_delayed(case, accuracy):
                continue

            async def one(case: Case = case, agent: IntakeAgent = agent) -> bool:
                return await self._delay_notice(case, agent, accuracy)

            if await isolated(checkpoint, "case_delay", case.id, one):
                done += 1
        return done

    async def delivery_follow_ups(
        self, tenant_id: UUID, *, checkpoint: Checkpoint | None = None
    ) -> int:
        """The background pass that asks patients how it is going after delivery, when the
        organization switched the delivery follow-up on (audit C0299 and C0319): an order
        delivered the organization's days ago gets one patient message with the feedback
        link, once. It goes only through the one sending path (`_process_message`), so
        Shadow holds it, the consent gate refuses it, outside the contact hours it waits
        and at Suggest a channel without send permission waits for a person. The order
        never changes. Returns how many orders it was drafted for."""
        accuracy = await self.accuracy_settings(tenant_id)
        if not accuracy.delivery_follow_up or self.deliveries is None:
            return 0
        agent = await self._store.agent(tenant_id)
        if agent is None:
            return 0
        finished = [
            case
            for case in await self._store.work_cases(tenant_id, finished_limit=500)
            if case.state == "done" and case.order_id is not None and case.patient_id is not None
        ]
        when = await self.deliveries.delivered_at(
            tenant_id, [case.order_id for case in finished if case.order_id is not None]
        )
        done = 0
        for case in finished:
            if case.order_id is None or not self._follow_up_due(case, when, accuracy):
                continue

            async def one(case: Case = case, agent: IntakeAgent = agent) -> bool:
                return await self._delivery_follow_up(case, agent, accuracy, when)

            if await isolated(checkpoint, "case_follow_up", case.id, one):
                done += 1
        return done

    def _follow_up_due(
        self, case: Case, when: dict[UUID, datetime], accuracy: AccuracySettings
    ) -> bool:
        if case.order_id is None:
            return False
        return follow_up_due(
            accuracy,
            delivered_at=when.get(case.order_id),
            now=self._now(),
            has_patient=case.patient_id is not None,
            asked=f"{FOLLOW_UP_ASKED}{case.order_id}" in case.marks,
        )

    async def _delivery_follow_up(
        self,
        case: Case,
        agent: IntakeAgent,
        accuracy: AccuracySettings,
        when: dict[UUID, datetime],
    ) -> bool:
        fresh = await self._store.lock_case(case.tenant_id, case.id)
        if fresh is None or not self._follow_up_due(fresh, when, accuracy):
            return False
        # Kept first: whatever the sending path decides, the patient is never asked twice.
        asked = replace(
            fresh,
            marks=fresh.marks | {f"{FOLLOW_UP_ASKED}{fresh.order_id}"},
            updated_at=self._now(),
        )
        await self._store.save_case(asked)
        await self._process_message(
            asked,
            agent,
            "follow_up",
            key=f"delivery_follow_up:{fresh.order_id}",
            why=(
                "the delivery follow-up: the order was delivered "
                f"{accuracy.delivery_follow_up_days} "
                f"day{'s' if accuracy.delivery_follow_up_days != 1 else ''} ago or more"
            ),
        )
        return True

    def _is_delayed(self, case: Case, accuracy: AccuracySettings) -> bool:
        if f"{DELAY_TOLD}{episode_key(case.stage, case.step_since)}" in case.marks:
            return False
        return delayed(
            accuracy,
            stage=case.stage,
            state=case.state,
            waiting_for=case.waiting_for,
            hours=hours_since(case.step_since, self._now()),
            has_patient=case.patient_id is not None,
        )

    async def _delay_notice(
        self, case: Case, agent: IntakeAgent, accuracy: AccuracySettings
    ) -> bool:
        fresh = await self._store.lock_case(case.tenant_id, case.id)
        if fresh is None or not self._is_delayed(fresh, accuracy):
            return False
        episode = episode_key(fresh.stage, fresh.step_since)
        # Kept first: whatever the sending path decides (sent, held, waiting for the
        # contact hours, refused), this delay is never drafted again.
        told = replace(
            fresh, marks=fresh.marks | {f"{DELAY_TOLD}{episode}"}, updated_at=self._now()
        )
        await self._store.save_case(told)
        await self._process_message(
            told,
            agent,
            "order_delayed",
            key=f"delay:{episode}",
            why=(
                f"the delay notice: the order has waited at {STAGE_LABEL[fresh.stage]} for "
                f"{accuracy.delay_notice_days} day{'s' if accuracy.delay_notice_days != 1 else ''}"
                " or more"
            ),
        )
        return True

    # ---- helpers ------------------------------------------------------------------

    async def _agent(self, tenant_id: UUID) -> IntakeAgent:
        agent = await self._store.agent(tenant_id)
        if agent is None:
            raise NotFoundError("the Intake employee is not hired")
        return agent

    async def _case(self, tenant_id: UUID, case_id: UUID) -> Case:
        case = await self._store.get_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        return case

    def _patient_id(self, case: Case) -> UUID:
        if case.patient_id is None:
            raise ConflictError("the case has no patient yet")
        return case.patient_id

    async def _order_of(self, case: Case) -> Order:
        order = (
            await self._store.get_order(case.tenant_id, case.order_id) if case.order_id else None
        )
        if order is None:
            raise ConflictError("the case has no order yet")
        return order

    def _rate(self, case: Case, level: Confidence, reason: str) -> Case:
        """Record how sure the current stage is. What a person settled for this stage
        stays: a person's word is not replaced by the AI's."""
        return self._rate_stage(case, case.stage, level, reason)

    def _rate_stage(self, case: Case, stage: Stage, level: Confidence, reason: str) -> Case:
        """`_rate` for a named stage, such as one checked ahead of its turn."""
        kept = case.step(stage)
        if kept is not None and kept.level == "confirmed":
            return case
        return case.rated(stage, level, reason)

    def _move(self, case: Case, stage: Stage) -> Case:
        return replace(
            case,
            # A person's approval of a step is used by that step only.
            marks=_without_approval(case),
            stage=stage,
            state="done" if stage == "done" else "running",
            reason=None,
            detail="",
            wait_until=None,
            waiting_for="",
            attempts=0,
            retries=0,
            reference="",
            updated_at=self._now(),
        )

    async def _next(self, case: Case, agent: IntakeAgent, said: str) -> Case:
        if said:
            await self._say(case.tenant_id, case.id, case.owner, "done", said)
        return self._move(case, next_stage(case.stage, agent.settings))

    def _wait(
        self, case: Case, delay: timedelta | None, what: str, *, after_failure: bool = False
    ) -> Case:
        """The case waits. After a step that went through, its failed tries start again
        from none and a person's approval of it is used up, so the next reminder asks
        again. A wait after a failure keeps both."""
        return replace(
            case,
            state="waiting",
            wait_until=self._now() + delay if delay is not None else None,
            waiting_for=what,
            updated_at=self._now(),
            retries=case.retries if after_failure else 0,
            marks=case.marks if after_failure else _without_approval(case),
        )

    async def _ask(
        self,
        case: Case,
        reason: NeedsReason,
        detail: str,
        choices: Sequence[Choice],
        *,
        assigned_to: UUID | None = None,
    ) -> Case:
        # The same question already open, raised while the order waited for documents, is
        # not asked twice.
        if await self._open_item(case, case.stage, reason) is None:
            await self._store.add_item(
                NeedsYou(
                    id=new_id(),
                    tenant_id=case.tenant_id,
                    case_id=case.id,
                    reason=reason,
                    sub=case.owner,
                    stage=case.stage,
                    detail=detail,
                    choices=tuple(choices),
                    created_at=self._now(),
                    assigned_to=assigned_to,
                )
            )
        await self._say(
            case.tenant_id, case.id, case.owner, "flag", f"Needs you: {REASON_LABEL[reason]}."
        )
        return replace(
            case, state="needs_person", reason=reason, detail=detail, updated_at=self._now()
        )

    async def _ask_with_call(
        self,
        case: Case,
        reason: NeedsReason,
        detail: str,
        choices: Sequence[Choice],
        purpose: CallPurpose,
    ) -> Case:
        """`_ask`, with "Call ... with Voice AI" after the first choice when the client uses
        that call (`application/calls.py`). The calls service queues the call by itself only
        at Automatic."""
        offered = self.calls is not None and await self.calls.offered(case, purpose)
        if offered:
            choices = (choices[0], CALL_CHOICE[purpose], *choices[1:])
        asked = await self._ask(case, reason, detail, choices)
        if offered and self.calls is not None:
            await self.calls.automatic(asked, purpose)
        return asked

    async def _retry_later(self, case: Case, problem: str) -> Case:
        if case.retries >= len(RETRY_AFTER):
            return await self._ask(case, "system_problem", problem[:500], (RETRY, BY_HAND, CLOSE))
        return replace(
            self._wait(case, RETRY_AFTER[case.retries], case.waiting_for, after_failure=True),
            retries=case.retries + 1,
        )

    async def _stop_shadow(self, case: Case, would: str) -> Case:
        await self._say(
            case.tenant_id,
            case.id,
            case.owner,
            "shadow",
            f"Shadow: would now {would[:1].lower()}{would[1:]}.",
        )
        # No wait is kept: the pass must not pick the case up again, and the follow-up
        # after a delivery must never go for an order stopped before it.
        return replace(
            case,
            state="done",
            shadow=True,
            detail=f"Stopped in shadow before: {would}.",
            wait_until=None,
            waiting_for="",
            updated_at=self._now(),
        )

    async def _permit(
        self, case: Case, agent: IntakeAgent, effect: Effect, what: str
    ) -> Case | None:
        """None when the step may go ahead; otherwise the case, stopped or waiting on a person.
        Shadow is checked first: an approval given before the level was lowered to Shadow
        never lets a write through."""
        permission = may(agent.settings.level(case.owner), effect)
        if permission == "stop":
            return await self._stop_shadow(case, what)
        if permission == "act":
            return await self._channel_gate(case, agent, effect, what)
        if f"{APPROVED}{case.stage}" in case.marks:
            return None
        return await self._ask(
            case, "approve_step", f"{what}.", (Choice("approve", "Approve"), BY_HAND, CLOSE)
        )

    async def _record(
        self, case: Case, key: str, kind: str, state: str, reference: str = "", problem: str = ""
    ) -> None:
        await self._store.save_action(
            OutsideAction(
                key=key,
                tenant_id=case.tenant_id,
                case_id=case.id,
                kind=kind,
                state="confirmed"
                if state == "confirmed"
                else "failed"
                if state == "failed"
                else "started",
                started_at=self._now(),
                reference=reference,
                problem=problem[:500],
            )
        )

    async def _delivery_unknown(self, case: Case, key: str, what: str) -> DeliveryUnknown:
        """A "Delivery unknown" item for a person, once per stage, naming the sends it is
        about (in its choices). The send is not repeated until a person answers."""
        found = await self._open_item(case, case.stage, "delivery_unknown")
        if found is None:
            await self._store.add_item(
                NeedsYou(
                    id=new_id(),
                    tenant_id=case.tenant_id,
                    case_id=case.id,
                    reason="delivery_unknown",
                    sub=case.owner,
                    stage=case.stage,
                    detail=f"We do not know whether {what} arrived: the service did not answer "
                    "in time. It was not sent again. Please check, then say whether it arrived.",
                    choices=(replace(DELIVERED, seen=(key,)), SEND_AGAIN),
                    created_at=self._now(),
                )
            )
            await self._say(
                case.tenant_id, case.id, case.owner, "flag", "Needs you: Delivery unknown."
            )
        elif key not in found.choices[0].seen:
            first = found.choices[0]
            await self._store.save_item(
                replace(
                    found,
                    choices=(replace(first, seen=(*first.seen, key)), *found.choices[1:]),
                )
            )
        return DeliveryUnknown(f"Delivery unknown: {what}")

    async def _once(
        self,
        case: Case,
        kind: str,
        attempt: int,
        do: Callable[[str], str],
        *,
        send: SendGuard | None = None,
    ) -> str:
        """Do an outside write once. A repeat with the same key returns the first result."""
        reference, _fresh = await self._once_new(case, kind, attempt, do, send=send)
        return reference

    async def _once_new(
        self,
        case: Case,
        kind: str,
        attempt: int,
        do: Callable[[str], str],
        *,
        send: SendGuard | None = None,
    ) -> tuple[str, bool]:
        """`_once`, and whether the write was done now. False for a repeat.

        With `send` (a fax or an email) a send whose result is not known is never sent
        again blindly: the earlier send is looked up where the port can answer, and
        otherwise a person is asked whether it arrived ("Delivery unknown")."""
        key = action_key(case.id, kind, attempt)
        earlier = await self._store.get_action(case.tenant_id, key)
        if earlier is not None and earlier.state == "confirmed":
            return earlier.reference, False
        if send is not None and earlier is not None and earlier.state == "started":
            found = await asyncio.to_thread(send.lookup, key) if send.lookup else None
            if found:
                await self._record(case, key, kind, "confirmed", found)
                return found, False
            if send.lookup is None:
                raise await self._delivery_unknown(case, key, send.what)
            # The port says it never went: it is safe to send.
        await self._record(case, key, kind, "started")
        try:
            reference = await asyncio.to_thread(do, key)
        except NoAnswer as error:
            if send is None:
                await self._record(case, key, kind, "failed", problem=str(error))
                raise
            # Timed out: it may have gone. The record stays "started" (result unknown), so
            # the next try looks it up first, or asks a person where it cannot.
            await self._record(case, key, kind, "started", problem=f"Delivery unknown: {error}")
            if send.lookup is not None:
                raise
            raise await self._delivery_unknown(case, key, send.what) from error
        except OutsideSystemError as error:
            await self._record(case, key, kind, "failed", problem=str(error))
            raise
        await self._record(case, key, kind, "confirmed", reference)
        return reference, True

    # ---- messages and their record ------------------------------------------------

    async def _wording(self, tenant_id: UUID, kind: MessageKind, channel: str) -> tuple[str, int]:
        """The client's wording for this message and its version. Empty and 0 for the
        built-in wording."""
        template = await self._store.template(tenant_id, kind, channel)
        if template is None:
            return "", 0
        return template.body, template.version

    async def _log(
        self,
        case: Case,
        audience: Literal["doctor", "patient", "payer"],
        channel: MessageChannel,
        kind: MessageKind,
        status: MessageStatus,
        *,
        attempt: int = 0,
        final: bool = False,
        provider_id: str = "",
        template_version: int = 0,
        problem: str = "",
        key: str = "",
        send_at: datetime | None = None,
        by: UUID | None = None,
        address: str = "",
    ) -> SentMessage:
        """Record a message on the order's timeline. The words are not kept. `address` is
        the fax number of a doctor's office or a payer, a business contact."""
        now = self._now()
        message = SentMessage(
            id=new_id(),
            tenant_id=case.tenant_id,
            case_id=case.id,
            audience=audience,
            channel=channel,
            kind=kind,
            status=status,
            created_at=now,
            send_at=send_at,
            sent_at=now if status in ("queued", "sent", "delivered") else None,
            provider_id=provider_id,
            template_version=template_version,
            attempt=attempt,
            key=key,
            scheduled_by=by,
            problem=problem[:500],
            final=final,
            contact_id=case.patient_id if audience == "patient" else None,
            address=address if audience != "patient" else "",
        )
        await self._store.add_message(message)
        if audience == "doctor" and status in ("queued", "sent", "delivered"):
            # The request (or reminder) left for the doctor's office. The fax number is a
            # business number, but it is not needed: the case and the round are.
            self._tell(
                case.tenant_id,
                DOCTOR_REQUEST_SENT,
                record_type="intake_case",
                record_id=case.id,
                by=by,
                employee="" if by else "intake",
                code=str(kind),
                outcome=str(status),
                attributes={
                    "channel": str(channel),
                    "attempt": attempt,
                    "final": final,
                    "template_version": template_version,
                },
            )
        return message

    async def _settle(
        self, message: SentMessage, status: MessageStatus, **changes: Any
    ) -> SentMessage:
        """A message on the timeline gets its outcome."""
        sending = status in ("queued", "sent", "delivered")
        settled = replace(
            message,
            status=status,
            sent_at=self._now() if sending else message.sent_at,
            **changes,
        )
        await self._store.save_message(settled)
        if settled.audience == "doctor" and sending and message.status not in SENT_STATES:
            # A request that waited (scheduled, held) and has now left.
            self._tell(
                settled.tenant_id,
                DOCTOR_REQUEST_SENT,
                record_type="intake_case",
                record_id=settled.case_id,
                by=settled.scheduled_by,
                employee="" if settled.scheduled_by else "intake",
                code=str(settled.kind),
                outcome=str(status),
                attributes={
                    "channel": str(settled.channel),
                    "attempt": settled.attempt,
                    "final": settled.final,
                    "template_version": settled.template_version,
                },
            )
        return settled

    def _delivery(self, provider_id: str) -> MessageStatus:
        """What the provider said when it took the message. "Sent" when it says nothing."""
        return self._messaging.delivery_state(provider_id) or "sent"

    def _sent_words(self, sent: Sequence[SentMessage], settings: Settings, done: str) -> str:
        """The activity line for a patient message: sent, refused by the consent gate, or
        waiting for the contact hours or the quiet hours."""
        blocked = [message for message in sent if message.status == "blocked"]
        if sent and len(blocked) == len(sent):
            return f'"{MESSAGE_LABEL[blocked[0].kind]}" was not sent: {blocked[0].problem}.'
        held = [message for message in sent if message.status == "held" and message.problem]
        if sent and len(held) == len(sent):
            why = held[0].problem
            return f'"{MESSAGE_LABEL[held[0].kind]}" {why[:1].lower()}{why[1:]}'
        waiting = [message for message in sent if message.status == "scheduled"]
        if waiting and waiting[0].send_at is not None:
            return (
                f'"{MESSAGE_LABEL[waiting[0].kind]}" waits for the contact hours. It goes on '
                f"{_clock_words(waiting[0].send_at, settings)}."
            )
        return done

    async def _hold_in_shadow(
        self, case: Case, agent: IntakeAgent, kind: PatientKind, consent: messages.Consent
    ) -> None:
        """At Shadow a patient message is never sent. The timeline says it was held."""
        if may(agent.settings.level(case.owner), "patient_message") != "stop":
            return
        for channel in consent.channels() or ("text",):
            await self._log(case, "patient", channel, kind, "held")

    async def _send_patient(
        self,
        case: Case,
        agent: IntakeAgent,
        kind: PatientKind,
        consent: messages.Consent,
        *,
        key: str,
        attempt: int = 0,
        by_person: bool = False,
    ) -> list[SentMessage]:
        """Send a patient message on every channel the patient agreed to. Outside the
        contact hours it waits on the timeline for the next start, and the pass sends it
        then. A failure is recorded, then raised, so the step is retried as before.

        At Suggest a channel whose send permission is off is not sent by Intake: the
        message is kept as held, waiting for a person, unless a person asked for it or
        approved this step (approved safety change 3)."""
        settings = agent.settings
        channels: tuple[Literal["text", "email"], ...] = consent.channels()
        if not by_person and f"{APPROVED}{case.stage}" not in case.marks:
            accuracy = await self.accuracy_settings(case.tenant_id)
            level = settings.level(case.owner)
            paused: list[Literal["text", "email"]] = [
                c for c in channels if waits_for_person(level, patient_channel(c), accuracy)
            ]
            if paused:
                held: list[SentMessage] = []
                for off in paused:
                    row_key = f"{key}:{off}"
                    known = await self._store.messages(case.tenant_id, case.id)
                    if any(m.key == row_key and m.status == "held" for m in known):
                        continue
                    held.append(
                        await self._log(
                            case,
                            "patient",
                            off,
                            kind,
                            "held",
                            attempt=attempt,
                            key=row_key,
                            problem=f"Waits for a person: the patient {off} permission is "
                            "off at Suggest.",
                        )
                    )
                channels = tuple(c for c in consent.channels() if c not in paused)
                if not channels:
                    return held
        if not self._messaging.connected():
            for channel in channels:
                await self._log(case, "patient", channel, kind, "not_connected", attempt=attempt)
            raise NotConnected("Patient messaging is not connected yet")
        opening = next_open(
            self._now(), settings.contact_start, settings.contact_end, settings.time_zone
        )
        known = await self._store.messages(case.tenant_id, case.id) if opening else []
        done: list[SentMessage] = []
        failure: OutsideSystemError | None = None
        for channel in channels:
            row_key = f"{key}:{channel}"
            if opening is not None:
                waiting = next(
                    (m for m in known if m.key == row_key and m.status == "scheduled"), None
                )
                done.append(
                    waiting
                    or await self._log(
                        case,
                        "patient",
                        channel,
                        kind,
                        "scheduled",
                        attempt=attempt,
                        key=row_key,
                        send_at=opening,
                    )
                )
                continue
            try:
                sent = await self._deliver(
                    case, agent, kind, channel, consent, key=row_key, attempt=attempt
                )
            except OutsideSystemError as error:
                # A failed text must not stop the email: every channel is tried first.
                failure = failure or error
                continue
            if sent is not None:
                done.append(sent)
        if failure is not None:
            # Raised after every channel was tried, so the step is retried as before. A
            # channel that went has its key and is not sent again then.
            raise failure
        return done

    async def _deliver(
        self,
        case: Case,
        agent: IntakeAgent,
        kind: PatientKind,
        channel: Literal["text", "email"],
        consent: messages.Consent,
        *,
        key: str,
        attempt: int,
        row: SentMessage | None = None,
    ) -> SentMessage | None:
        """Send one patient message now, through `messaging`, and record what happened.
        None when the same key was sent before and there is no row to update. `messaging`
        asks the patient's consent again: a refusal comes back `blocked`, and a message
        during its quiet hours comes back `scheduled` for when they end; neither is a send,
        so the key stays open for the next try."""
        if not self._messaging.connected():
            raise NotConnected("Patient messaging is not connected yet")
        wording, version = await self._wording(case.tenant_id, kind, channel)
        action = action_key(case.id, key, 0)
        earlier = await self._store.get_action(case.tenant_id, action)
        if earlier is not None and earlier.state == "confirmed":
            # Sent before: the row only gets its outcome.
            if row is None:
                return None
            return await self._settle(
                row,
                self._delivery(earlier.reference),
                provider_id=earlier.reference,
                template_version=version,
            )
        if earlier is not None and earlier.state == "started":
            # An earlier send of this message timed out, or its result is not known. The
            # provider cannot be asked by key, so a person is asked; it is not sent again.
            raise await self._delivery_unknown(case, action, PATIENT_MESSAGE_WORDS)
        purpose = LINK_PURPOSE.get(kind)
        body = await self.patient_words(
            case,
            agent,
            kind,
            wording,
            attempt=attempt,
            link=self.patient_link(case, agent, purpose) if purpose else "",
        )
        message_id = row.id if row is not None else new_id()
        await self._record(case, action, key, "started")
        try:
            sent = await self._messaging.send(
                Outgoing(
                    tenant_id=case.tenant_id,
                    channel=channel,
                    contact_id=case.patient_id,
                    address=consent.address(channel),
                    body=body,
                    purpose=PURPOSE[kind],
                    module=TEMPLATE_OWNER,
                    idempotency_key=action,
                    record_type=CASE_RECORD,
                    record_id=case.id,
                    template_key=kind,
                    template_version=version,
                    audience="patient",
                    employee=SENDER[kind],
                    sent_by=row.scheduled_by if row is not None else None,
                    message_id=message_id,
                    key=key,
                    attempt=attempt,
                    keep_words=False,
                )
            )
        except NoAnswer as error:
            # Timed out: it may have gone. The record stays "started" (result unknown).
            await self._record(case, action, key, "started", problem=f"Delivery unknown: {error}")
            raise await self._delivery_unknown(case, action, PATIENT_MESSAGE_WORDS) from error
        except OutsideSystemError as error:
            # `messaging` kept the failure on the message.
            await self._record(case, action, key, "failed", problem=str(error))
            raise
        if sent.status in ASKED:
            await self._record(case, action, key, "confirmed", sent.provider_ref)
        else:
            await self._record(case, action, key, "failed", problem=sent.problem)
        return await self._store.get_message(case.tenant_id, message_id)

    async def _courtesy(self, case: Case, agent: IntakeAgent, kind: PatientKind) -> None:
        """A courtesy message to the patient: sent once per order, only with recorded
        consent. It never raises a "Needs you" item: what stops it is said in the activity
        and on the timeline."""
        if case.patient_id is None:
            return
        # Once per order: a row that failed did not go, so it does not count, and the
        # message is tried again the next time.
        known = await self._store.messages(case.tenant_id, case.id)
        if any(m.kind == kind and m.status != "failed" for m in known):
            return
        sub = SENDER[kind]
        label = MESSAGE_LABEL[kind]
        consent = await self.patients.consent(case.tenant_id, case.patient_id)
        if may(agent.settings.level(sub), "patient_message") == "stop":
            for channel in consent.channels() or ("text",):
                await self._log(case, "patient", channel, kind, "held")
            await self._say(
                case.tenant_id,
                case.id,
                sub,
                "shadow",
                f'Shadow: would now tell the patient "{label}".',
            )
            return
        if not consent.channels():
            await self._log(case, "patient", "text", kind, "no_consent")
            await self._say(
                case.tenant_id,
                case.id,
                sub,
                "info",
                f'"{label}" was not sent: there is no consent on file to message the patient.',
            )
            return
        if not self._messaging.connected():
            for channel in consent.channels():
                await self._log(case, "patient", channel, kind, "not_connected")
            await self._say(
                case.tenant_id,
                case.id,
                sub,
                "info",
                f'"{label}" was not sent: patient messaging is not connected.',
            )
            return
        try:
            sent = await self._send_patient(case, agent, kind, consent, key=kind)
        except OutsideSystemError:
            await self._say(case.tenant_id, case.id, sub, "flag", f'"{label}" could not be sent.')
            return
        await self._say(
            case.tenant_id,
            case.id,
            sub,
            "done",
            self._sent_words(sent, agent.settings, f'Patient told: "{label}".'),
        )

    async def patient_words(
        self,
        case: Case,
        agent: IntakeAgent,
        kind: PatientKind,
        wording: str,
        *,
        attempt: int,
        link: str,
    ) -> str:
        """The words of a patient message as they go: the client's wording (or the built-in
        one) with the patient's first name, the link, a booked setup time and, for the
        follow-up, the client's review page. Also what the message preview shows."""
        settings = agent.settings
        # Only a booked time goes in a message: one the patient asked for may still change.
        booked = live(await self._store.appointments(case.tenant_id, case.id))
        confirmed = booked if booked is not None and booked.status == "confirmed" else None
        return messages.patient_message(
            kind,
            wording,
            practice=settings.practice_name,
            callback_phone=settings.callback_phone,
            first_name=case.written("patient_first_name"),
            link=link,
            reminder=attempt,
            appointment_date=day_words(confirmed.starts_at, settings.time_zone)
            if confirmed
            else "",
            appointment_time=time_words(confirmed.starts_at, confirmed.ends_at, settings.time_zone)
            if confirmed
            else "",
            review_link=settings.review_url,
        )

    async def wording(self, tenant_id: UUID, kind: MessageKind, channel: str) -> tuple[str, int]:
        """The client's wording for a message and its version; empty and 0 for built-in."""
        return await self._wording(tenant_id, kind, channel)

    def texting_ready(self) -> bool:
        """Whether a text to a patient can go: a text and email provider is connected."""
        return self._messaging.connected()

    def patient_link(self, case: Case, agent: IntakeAgent, purpose: str) -> str:
        """A signed link for the patient that works for the client's number of days."""
        expires = self._now() + timedelta(days=agent.settings.patient_link_days)
        return self._outside.link(case.tenant_id, case.id, purpose, expires)

    async def _plan_reminder(self, case: Case, agent: IntakeAgent, booked: Appointment) -> None:
        """When the patient ticked "text me a reminder the day before", put one reminder on
        the timeline for the day before a confirmed setup. The pass sends it inside the
        contact hours and checks consent and the level then. Its key names the
        appointment, so it is planned once, and a changed time never gets the old one's."""
        if not booked.reminder or case.patient_id is None:
            return
        key = f"{SETUP_REMINDER}{booked.id}"
        known = await self._store.messages(case.tenant_id, case.id)
        if any(m.key.startswith(key) for m in known):
            return
        settings = agent.settings
        send_at = day_before(
            booked.starts_at,
            self._now(),
            settings.contact_start,
            settings.contact_end,
            settings.time_zone,
        )
        if send_at is None:
            await self._say(
                case.tenant_id,
                case.id,
                "scheduling_assistant",
                "info",
                "The setup is too soon for a reminder the day before. None was planned.",
            )
            return
        consent = await self.patients.consent(case.tenant_id, case.patient_id)
        for channel in consent.channels() or ("text",):
            await self._log(
                case,
                "patient",
                channel,
                "setup_reminder",
                "scheduled",
                key=f"{key}:{channel}",
                send_at=send_at,
            )
        await self._say(
            case.tenant_id,
            case.id,
            "scheduling_assistant",
            "info",
            f'"{MESSAGE_LABEL["setup_reminder"]}" is planned for '
            f"{_clock_words(send_at, settings)}.",
        )

    async def _reminder_stale(self, case: Case, message: SentMessage) -> str:
        """Why a planned setup reminder must not go, or "" when it still should. Its setup
        must still be the confirmed one, with the tick, not yet done, and it must still be
        the day before."""
        booked = live(await self._store.appointments(case.tenant_id, case.id))
        wanted = message.key.removeprefix(SETUP_REMINDER).split(":", 1)[0]
        if booked is None or str(booked.id) != wanted or booked.status != "confirmed":
            return "The setup time changed or was cancelled."
        if not booked.reminder:
            return "The patient no longer asked for a reminder."
        if "setup_done" in case.marks or case.state == "done":
            return "The setup is done."
        agent = await self._agent(case.tenant_id)
        if not still_day_before(
            booked.starts_at, self._now(), agent.settings.contact_end, agent.settings.time_zone
        ):
            return "Too late for a reminder the day before."
        return ""

    async def deliver_due(self, tenant_id: UUID, *, checkpoint: Checkpoint | None = None) -> int:
        """Send the scheduled messages whose time has come. With a checkpoint each message
        is its own unit."""
        due = await self._store.due_messages(tenant_id, self._now())
        for message in due:

            async def one(message: SentMessage = message) -> None:
                await self._deliver_scheduled(message)

            await isolated(checkpoint, "message", message.id, one)
        return len(due)

    async def _setup_booked(self, case: Case) -> bool:
        booked = live(await self._store.appointments(case.tenant_id, case.id))
        return booked is not None and booked.status == "confirmed"

    async def _deliver_scheduled(self, message: SentMessage) -> SentMessage:
        """A scheduled message whose time came. Consent, the team member's level and the
        contact hours are checked again now, not when it was scheduled."""
        agent = await self._agent(message.tenant_id)
        settings = agent.settings
        case = await self._store.get_case(message.tenant_id, message.case_id)
        kinds: dict[str, PatientKind] = {known: known for known in PATIENT_KINDS}
        kind = kinds.get(message.kind)
        if case is None or kind is None or case.state == "closed" or case.patient_id is None:
            return await self._settle(message, "cancelled", problem="The order was closed.")
        if message.key.startswith(SETUP_REMINDER):
            stale = await self._reminder_stale(case, message)
            if stale:
                return await self._settle(message, "cancelled", problem=stale)
        elif kind in SETUP_KINDS and not await self._setup_booked(case):
            # A person scheduled it, and the booked time was cancelled since.
            return await self._settle(
                message, "cancelled", problem="There is no booked setup time."
            )
        sub, label = SENDER[kind], MESSAGE_LABEL[kind]
        if may(settings.level(sub), "patient_message") == "stop":
            await self._say(
                case.tenant_id,
                case.id,
                sub,
                "shadow",
                f'Shadow: would now tell the patient "{label}".',
            )
            return await self._settle(message, "held")
        consent = await self.patients.consent(case.tenant_id, case.patient_id)
        channel: Literal["text", "email"] = "email" if message.channel == "email" else "text"
        if message.scheduled_by is None and waits_for_person(
            settings.level(sub),
            patient_channel(channel),
            await self.accuracy_settings(case.tenant_id),
        ):
            # Intake scheduled it, and at Suggest this channel now waits for a person.
            await self._say(
                case.tenant_id,
                case.id,
                sub,
                "info",
                f'"{label}" waits for a person: the patient {channel} permission is off at '
                "Suggest. Send it from the order's messages.",
            )
            return await self._settle(
                message,
                "held",
                problem=f"Waits for a person: the patient {channel} permission is off at Suggest.",
            )
        if not consent.allows(channel):
            await self._say(
                case.tenant_id,
                case.id,
                sub,
                "info",
                f'"{label}" was not sent: there is no consent on file to {_verb(channel)} the '
                "patient.",
            )
            return await self._settle(message, "no_consent")
        opening = next_open(
            self._now(), settings.contact_start, settings.contact_end, settings.time_zone
        )
        if opening is not None:
            return await self._settle(message, "scheduled", send_at=opening)
        if not self._messaging.connected():
            await self._say(
                case.tenant_id,
                case.id,
                sub,
                "info",
                f'"{label}" was not sent: patient messaging is not connected.',
            )
            return await self._settle(message, "not_connected")
        try:
            sent = await self._deliver(
                case,
                agent,
                kind,
                channel,
                consent,
                key=message.key,
                attempt=message.attempt,
                row=message,
            )
        except OutsideSystemError:
            await self._say(case.tenant_id, case.id, sub, "flag", f'"{label}" could not be sent.')
            return await self._store.get_message(message.tenant_id, message.id) or message
        if sent is not None and sent.status == "blocked":
            await self._say(
                case.tenant_id, case.id, sub, "info", f'"{label}" was not sent: {sent.problem}.'
            )
            return sent
        if sent is not None and sent.status == "scheduled":
            await self._say(
                case.tenant_id, case.id, sub, "info", self._sent_words([sent], settings, "")
            )
            return sent
        await self._say(case.tenant_id, case.id, sub, "done", f'Patient told: "{label}".')
        return sent or message

    async def send_later(
        self,
        tenant_id: UUID,
        case_id: UUID,
        kind: PatientKind,
        channel: Literal["text", "email"],
        when: datetime | None,
        *,
        by: UUID,
        attempt: int = 0,
    ) -> SentMessage:
        """A person sends a patient message now, or at a time they pick. The pass sends a
        scheduled one when its time comes, checking consent and the level again then.
        `attempt` above 0 sends it as a reminder ("Send reminder now")."""
        agent = await self._agent(tenant_id)
        settings = agent.settings
        case = await self._case(tenant_id, case_id)
        if case.state == "closed":
            raise ConflictError("this order is closed")
        patient_id = self._patient_id(case)
        sub, label = SENDER[kind], MESSAGE_LABEL[kind]
        if kind in SETUP_KINDS and not await self._setup_booked(case):
            raise ValidationError(
                f'"{label}" names the booked setup time, and this order has none. Confirm a '
                "setup time first."
            )
        if may(settings.level(sub), "patient_message") == "stop":
            name = next(member.name for member in TEAM if member.key == sub)
            raise ValidationError(
                f"{name} is at Shadow, so it sends no messages. Contact the patient yourself."
            )
        consent = await self.patients.consent(tenant_id, patient_id)
        if not consent.allows(channel):
            raise ValidationError(f"There is no recorded consent to {_verb(channel)} this patient.")
        if not self._messaging.connected():
            raise ValidationError("Patient messaging is not connected yet.")
        now = self._now()
        hours = (settings.contact_start, settings.contact_end, settings.time_zone)
        if when is None:
            send_at = next_open(now, *hours) or now
        else:
            if when.tzinfo is None:
                raise ValidationError("give the time with its time zone")
            if when <= now:
                raise ValidationError("choose a time in the future")
            if when - now > timedelta(days=90):
                raise ValidationError("choose a time within the next 90 days")
            if not inside(when, *hours):
                raise ValidationError(
                    f"choose a time between {settings.contact_start} and "
                    f"{settings.contact_end}, your contact hours ({settings.time_zone})"
                )
            send_at = when
        message_id = new_id()
        message = SentMessage(
            id=message_id,
            tenant_id=tenant_id,
            case_id=case.id,
            audience="patient",
            channel=channel,
            kind=kind,
            status="scheduled",
            created_at=now,
            send_at=send_at,
            key=f"person:{message_id}:{channel}",
            scheduled_by=by,
            contact_id=patient_id,
            attempt=attempt,
        )
        await self._store.add_message(message)
        if send_at <= now:
            return await self._deliver_scheduled(message)
        await self._say(
            tenant_id,
            case.id,
            sub,
            "info",
            f'A person scheduled "{label}" for {_clock_words(send_at, settings)}.',
        )
        return message

    async def send_new_link(self, tenant_id: UUID, case_id: UUID, *, by: UUID) -> None:
        """A person sends the patient a fresh link, for the step the order is at, on every
        channel the patient agreed to. It goes as any patient message a person sends:
        consent and the level are checked now and when it goes, inside the contact hours,
        and it is on the timeline. A closed order gets no link: its links do not work."""
        case = await self._case(tenant_id, case_id)
        if case.state == "closed":
            raise ConflictError("this order is closed, so its links do not work")
        kind = link_kind(case)
        consent = await self.patients.consent(tenant_id, self._patient_id(case))
        channels = consent.channels()
        if not channels:
            raise ValidationError("There is no recorded consent to message this patient.")
        for channel in channels:
            await self.send_later(tenant_id, case_id, kind, channel, None, by=by)
        await self._say(
            tenant_id,
            case_id,
            SENDER[kind],
            "info",
            f'A person sent the patient a new link: "{MESSAGE_LABEL[kind]}".',
        )

    async def cancel_message(
        self, tenant_id: UUID, case_id: UUID, message_id: UUID, *, by: UUID
    ) -> SentMessage:
        """Stop a scheduled message before it goes."""
        message = await self._store.get_message(tenant_id, message_id)
        if message is None or message.case_id != case_id:
            raise NotFoundError("message not found")
        if message.status != "scheduled":
            raise ConflictError("This message is no longer waiting to go.")
        cancelled = await self._settle(message, "cancelled", problem="Cancelled by a person.")
        await self._say(
            tenant_id,
            case_id,
            "scheduling_assistant",
            "info",
            f'A person cancelled "{MESSAGE_LABEL[message.kind]}" before it went.',
        )
        return cancelled

    async def delivery_update(
        self, tenant_id: UUID, provider_id: str, state: DeliveryState
    ) -> SentMessage | None:
        """A provider's later delivery report on an Intake message.

        `messaging` receives the provider's signed status callbacks and records them on the
        message; the background pass (`delivery_reports`) brings each report on an Intake
        message here. A message already failed or delivered is not moved back. A failed
        delivery is raised to a person before any retry when the organization has delivery
        review on (`_delivery_problem`)."""
        message = await self._store.message_by_provider(tenant_id, provider_id)
        if message is None:
            return None
        if message.status not in ("failed", "delivered", "cancelled"):
            message = await self._settle(message, state)
        if message.status == "failed":
            await self._delivery_problem(message, "failed")
        return message

    async def cancel_attempts(
        self, tenant_id: UUID, case_id: UUID, who: str, reason: str, *, by: UUID
    ) -> Case:
        """A person cancels the remaining attempts to the doctor or the patient, with a
        reason kept as a sealed note. Nothing more is sent to them on this round: the
        reminders waiting are cancelled, and the order goes to a person at once ("Doctor
        not responding" or "Patient not responding"), where "Try again" starts a new
        round."""
        if who not in ("doctor", "patient"):
            raise ValidationError("cancel the attempts to the doctor or to the patient")
        why = " ".join(reason.split())
        if not why:
            raise ValidationError("give the reason to cancel the remaining attempts")
        case = await self._store.lock_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        if case.state in ("done", "closed"):
            raise ConflictError("this order is closed")
        if who == "doctor" and not (case.stage == "documents" and case.waiting_for == "doctor"):
            raise ConflictError("This order is not waiting on the doctor.")
        cancelled = 0
        if who == "patient":
            for message in await self._store.messages(tenant_id, case.id):
                if message.audience == "patient" and message.status == "scheduled":
                    await self._settle(
                        message, "cancelled", problem="Attempts cancelled by a person."
                    )
                    cancelled += 1
        mark = f"{ATTEMPTS_CANCELLED}{who}"
        waiting = case.state == "waiting" and case.waiting_for == who
        case = replace(
            case,
            marks=case.marks | {mark},
            wait_until=self._now() if waiting else case.wait_until,
            updated_at=self._now(),
        )
        await self._store.save_case(case)
        await self._keep_reason(case, f"Remaining attempts to the {who} cancelled: {why}", by)
        tail = (
            f" {cancelled} waiting message{'s' if cancelled != 1 else ''} cancelled."
            if cancelled
            else ""
        )
        await self._say(
            tenant_id,
            case.id,
            case.owner,
            "info",
            f"A person cancelled the remaining attempts to the {who}.{tail}",
        )
        return case

    async def delivery_reports(
        self, tenant_id: UUID, *, checkpoint: Checkpoint | None = None
    ) -> int:
        """On the background pass: the delivery reports `messaging` recorded on the
        messages of orders still waiting on a doctor or a patient. A failed delivery, or a
        text with no report after the organization's hours, is raised to a person once and
        holds the next attempt (`delivery_review`). Returns how many were raised. Only
        reads and raises items: nothing is sent."""
        accuracy = await self.accuracy_settings(tenant_id)
        if not accuracy.delivery_review or await self._store.agent(tenant_id) is None:
            return 0
        raised = 0
        cutoff = self._now() - timedelta(hours=accuracy.unknown_after_hours)
        for case in await self._store.work_cases(tenant_id, finished_limit=0):
            if case.state != "waiting" or case.waiting_for not in ("doctor", "patient"):
                continue

            async def one(case: Case = case) -> int:
                count = 0
                for message in await self._store.messages(tenant_id, case.id):
                    if f"{DELIVERY_SEEN}{message.id}" in case.marks:
                        continue
                    if message.status == "failed" and message.sent_at is not None:
                        count += await self._delivery_problem(message, "failed")
                    elif (
                        message.channel == "text"
                        and message.status in ("queued", "sent")
                        and message.sent_at is not None
                        and message.sent_at < cutoff
                    ):
                        count += await self._delivery_problem(message, "unknown")
                return count

            found = await isolated(checkpoint, "delivery", case.id, one)
            raised += found or 0
        return raised

    async def _delivery_problem(self, message: SentMessage, what: str) -> int:
        """Raise one failed or unknown delivery to a person, once, and hold the next attempt
        to that audience until a person checks it. 1 when raised, else 0."""
        if not (await self.accuracy_settings(message.tenant_id)).delivery_review:
            return 0
        case = await self._store.lock_case(message.tenant_id, message.case_id)
        if case is None or case.state in ("done", "closed"):
            return 0
        if f"{DELIVERY_SEEN}{message.id}" in case.marks:
            return 0
        audience = "doctor" if message.audience == "doctor" else "patient"
        case = replace(
            case,
            marks=case.marks | {f"{DELIVERY_SEEN}{message.id}", f"{HELD}{audience}:{message.id}"},
        )
        await self._store.save_case(case)
        said = "failed" if what == "failed" else "has no delivery report"
        to = "fax to the doctor" if audience == "doctor" else f"{message.channel} to the patient"
        detail = (
            f"The {to} (attempt {message.attempt + 1}) {said}. The next attempt waits until a "
            "person checks the number or address."
        )
        if await self._open_item(case, case.stage, "delivery_failed") is None:
            await self._store.add_item(
                NeedsYou(
                    id=new_id(),
                    tenant_id=case.tenant_id,
                    case_id=case.id,
                    reason="delivery_failed",
                    sub=case.owner,
                    stage=case.stage,
                    detail=detail,
                    choices=(DELIVERY_CHECKED, CLOSE),
                    created_at=self._now(),
                )
            )
        await self._say(case.tenant_id, case.id, case.owner, "flag", f"Needs you: {detail}")
        return 1

    async def _find_opportunities(self, case: Case, order: Order) -> None:
        diagnoses = {code for item in order.items for code in item.diagnoses}
        for rule in await self._store.opportunity_rules(case.tenant_id):
            prefix = normalise("code", rule.icd_prefix)
            if prefix and any(code.startswith(prefix) for code in diagnoses):
                await self._store.add_opportunity(
                    Opportunity(
                        id=new_id(),
                        tenant_id=case.tenant_id,
                        case_id=case.id,
                        patient_id=order.patient_id,
                        suggestion=rule.suggestion,
                        created_at=self._now(),
                    )
                )
                await self._say(
                    case.tenant_id,
                    case.id,
                    "opportunity_finder",
                    "info",
                    "A sales opportunity was found.",
                )

    async def _keep_verification_note(self, case: Case, by: UUID | None) -> Case:
        """Save the insurance verification note coverage wrote for the case's eligibility
        check as a note on the order (sealed, like every order note), once per check, and
        say so on the activity with no patient detail. Nothing is saved when the checks
        give no note. `by` is the person who approved it; None for the AI employee."""
        check_id = case.coverage.check_id if case.coverage is not None else None
        notes = self._checks if isinstance(self._checks, EligibilityNotes) else None
        if check_id is None or notes is None:
            return case
        mark = f"{VERIFICATION_MARK}{check_id}"
        if mark in case.marks:
            return case
        text = (await notes.verification_note(case.tenant_id, check_id)).strip()
        if not text:
            return case
        now = self._now()
        who = by or INTAKE_EMPLOYEE
        await self._store.add_note(
            Note(
                id=new_id(),
                tenant_id=case.tenant_id,
                case_id=case.id,
                kind=VERIFICATION_NOTE,
                reason="",
                severity="",
                text=text[:4000],
                created_by=who,
                created_at=now,
                state="closed",
                closed_at=now,
                closed_by=who,
            )
        )
        await self._say(
            case.tenant_id,
            case.id,
            "eligibility_checker",
            "done",
            "Insurance verification note saved to the order"
            + (" after a person approved the eligibility result." if by else "."),
        )
        return replace(case, marks=case.marks | {mark})

    async def _say(
        self, tenant_id: UUID, case_id: UUID | None, sub: SubEmployee, kind: ActivityKind, text: str
    ) -> None:
        await self._store.add_activity(
            Activity(
                id=new_id(),
                tenant_id=tenant_id,
                case_id=case_id,
                at=self._now(),
                sub=sub,
                kind=kind,
                text=text,
            )
        )
