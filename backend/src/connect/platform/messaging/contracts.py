"""Event names shared by publishers and consumers."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class EventContract:
    type: str
    version: int


TENANT_CREATED = EventContract(type="tenant.created", version=1)
MEMBERSHIP_ADDED = EventContract(type="tenant.membership_added", version=1)
EMAIL_REQUESTED = EventContract(type="platform.email_requested", version=1)
# Names the invitation, never its token. The worker creates the token when it sends.
INVITATION_REQUESTED = EventContract(type="tenant.invitation_requested", version=1)
GO_LIVE_REQUESTED = EventContract(type="tenant.go_live_requested", version=1)
ORGANIZATION_INVITATION_REQUESTED = EventContract(
    type="platform.organization_invitation_requested", version=1
)

# Account events name the user, never a token. The worker's handler creates the token
# when it sends the email.
VERIFICATION_REQUESTED = EventContract(type="identity.verification_requested", version=1)
PASSWORD_RESET_REQUESTED = EventContract(type="identity.password_reset_requested", version=1)
DUPLICATE_REGISTRATION = EventContract(type="identity.duplicate_registration", version=1)
PASSWORD_CHANGED = EventContract(type="identity.password_changed", version=1)

# Business events Connect Intelligence keeps (master prompt v4 §16.4). Each names ids and
# codes only, never a patient's details: who acted, which record, the outcome and reason
# codes, and the versions of the check, rule or workflow that applied. The owner module
# appends one to its outbox in the transaction that made the change; the intelligence
# handler keeps it once (the inbox) in the organization's `intelligence_events`.
FIELD_CORRECTED = EventContract(type="intake.field_corrected", version=1)
FIELD_CONFIRMED = EventContract(type="intake.field_confirmed", version=1)
CHECK_FAILED = EventContract(type="orders.check_failed", version=1)
CHECK_OVERRIDDEN = EventContract(type="orders.check_overridden", version=1)
NEEDS_YOU_OPENED = EventContract(type="workqueue.item_opened", version=1)
NEEDS_YOU_RESOLVED = EventContract(type="workqueue.item_resolved", version=1)
ELIGIBILITY_RESULT = EventContract(type="coverage.eligibility_result", version=1)
CLAIM_DENIED = EventContract(type="billing.claim_denied", version=1)
CLAIM_PAID = EventContract(type="billing.claim_paid", version=1)
LEAD_RECEIVED = EventContract(type="acquisition.lead_received", version=1)
PATIENT_CONTACTED = EventContract(type="messaging.patient_contacted", version=1)
COMMUNICATION_FAILED = EventContract(type="messaging.communication_failed", version=1)
RULE_APPROVED = EventContract(type="rules.rule_approved", version=1)
WORKFLOW_APPROVED = EventContract(type="workflows.workflow_approved", version=1)
RECORD_MOVED = EventContract(type="workflows.record_moved", version=1)
# A claim line's narrative or modifier: a proposal decided (accepted, applied, set aside) or a
# payer's denial for a missing narrative or modifier (workstream 15). Codes only.
CLAIM_LINE_CODING = EventContract(type="billing.claim_line_coding", version=1)
# Emitted by the owner modules where the fact happens (`business_events.py`).
NPI_CORRECTED = EventContract(type="intake.npi_corrected", version=1)
DOCTOR_REQUEST_SENT = EventContract(type="intake.doctor_request_sent", version=1)
DOCTOR_REQUEST_ANSWERED = EventContract(type="intake.doctor_request_answered", version=1)
FAX_RECEIVED = EventContract(type="intake.fax_received", version=1)
# Not `orders.order_status_changed`: that one is the order types' own event and handler.
ORDER_MOVED = EventContract(type="orders.status_moved", version=1)
LEAD_CONTACTED = EventContract(type="acquisition.lead_contacted", version=1)
LEAD_CONVERTED = EventContract(type="acquisition.lead_converted", version=1)
NOTE_COMPLETED = EventContract(type="scribe.note_completed", version=1)
# The resupply AI employee: a cycle due, the patient contacted, confirmed, declined, or no
# answer after the last ask. Ids and codes only (the cycle, the channel, the item codes).
RESUPPLY_DUE = EventContract(type="resupply.due", version=1)
RESUPPLY_CONTACTED = EventContract(type="resupply.contacted", version=1)
RESUPPLY_CONFIRMED = EventContract(type="resupply.confirmed", version=1)
RESUPPLY_DECLINED = EventContract(type="resupply.declined", version=1)
RESUPPLY_NO_ANSWER = EventContract(type="resupply.no_answer", version=1)
# Connect Intelligence's live work (wave 3): a step a person did by hand that a capability
# could do (an eligibility lookup at a payer's website or by phone, an authorization asked
# through a portal, a record moved by hand), a question asked of the organization's
# knowledge that found no source, and a person correcting a result (billing, eligibility,
# Scribe or any other area) with a reason category and the reader, model and prompt
# versions. Codes, ids and hashes only.
MANUAL_STEP = EventContract(type="operations.manual_step", version=1)
QUESTION_UNANSWERED = EventContract(type="knowledge.question_unanswered", version=1)
CORRECTION_RECORDED = EventContract(type="feedback.correction_recorded", version=1)

INTELLIGENCE_EVENTS: tuple[EventContract, ...] = (
    FIELD_CORRECTED,
    FIELD_CONFIRMED,
    CHECK_FAILED,
    CHECK_OVERRIDDEN,
    NEEDS_YOU_OPENED,
    NEEDS_YOU_RESOLVED,
    ELIGIBILITY_RESULT,
    CLAIM_DENIED,
    CLAIM_PAID,
    LEAD_RECEIVED,
    PATIENT_CONTACTED,
    COMMUNICATION_FAILED,
    RULE_APPROVED,
    WORKFLOW_APPROVED,
    RECORD_MOVED,
    CLAIM_LINE_CODING,
    NPI_CORRECTED,
    DOCTOR_REQUEST_SENT,
    DOCTOR_REQUEST_ANSWERED,
    FAX_RECEIVED,
    ORDER_MOVED,
    LEAD_CONTACTED,
    LEAD_CONVERTED,
    NOTE_COMPLETED,
    RESUPPLY_DUE,
    RESUPPLY_CONTACTED,
    RESUPPLY_CONFIRMED,
    RESUPPLY_DECLINED,
    RESUPPLY_NO_ANSWER,
    MANUAL_STEP,
    QUESTION_UNANSWERED,
    CORRECTION_RECORDED,
)
"""Every business event the intelligence handler keeps, by name and version."""
