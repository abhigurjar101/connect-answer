"""Calls the Intake employee makes with Voice AI: to a patient to book the setup, and to a
payer's provider line for benefits or for the status of an authorization.

Code decides everything here. The scripts are fixed text held in code, each with its own
version; nothing a client or a browser sends becomes words the assistant says. After a call
the model proposes what was said, as values with the words that prove them; code keeps a
value only when its quote is in the transcript, spoken by the person called, and holds the
value. A value that is not proven is left empty, and the call goes to a person.

A patient call says nothing about the order before the patient has given their name and
date of birth, and even then it never names a product, a diagnosis or an insurer (the same
rule as patient texts). The assistant is never told the patient's details: it asks for
them, and code compares what was said with the record after the call.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, time, timedelta
from typing import Literal, get_args
from uuid import UUID

from connect.modules.intake.domain.case import Choice
from connect.modules.intake.domain.contact_hours import check_hours, clock, inside, zone
from connect.modules.intake.domain.fields import FieldKind, normalise, supports, words
from connect.platform.common.errors import ValidationError

CallPurpose = Literal["patient_schedule", "payer_benefits", "payer_auth_status"]
CALL_PURPOSES: tuple[CallPurpose, ...] = get_args(CallPurpose)
PURPOSE_LABEL: dict[CallPurpose, str] = {
    "patient_schedule": "Patient: book the setup",
    "payer_benefits": "Payer: benefits",
    "payer_auth_status": "Payer: authorization status",
}

CallState = Literal["queued", "placed", "answered", "no_answer", "failed", "cancelled"]
CALL_STATES: tuple[CallState, ...] = get_args(CallState)
STATE_LABEL: dict[CallState, str] = {
    "queued": "Waiting to call",
    "placed": "Calling",
    "answered": "Answered",
    "no_answer": "No answer",
    "failed": "Failed",
    "cancelled": "Not made",
}
CallReview = Literal["none", "open", "applied", "confirmed", "corrected", "discarded"]
CALL_REVIEWS: tuple[CallReview, ...] = get_args(CallReview)
REVIEW_LABEL: dict[CallReview, str] = {
    "none": "",
    "open": "Needs you",
    "applied": "Applied by the AI",
    "confirmed": "Confirmed by a person",
    "corrected": "Corrected by a person",
    "discarded": "Discarded",
}

AI_CALL_PREFIX = "ai_call:"
"""Choice keys on a "Needs you" item that ask Voice AI to call: `ai_call:<purpose>`."""
CALL_CHOICE: dict[CallPurpose, Choice] = {
    "patient_schedule": Choice(
        f"{AI_CALL_PREFIX}patient_schedule", "Call the patient with Voice AI"
    ),
    "payer_benefits": Choice(f"{AI_CALL_PREFIX}payer_benefits", "Call the payer with Voice AI"),
    "payer_auth_status": Choice(
        f"{AI_CALL_PREFIX}payer_auth_status", "Call the payer with Voice AI"
    ),
}
PURPOSE_OF_REASON: dict[str, CallPurpose] = {
    "patient_not_responding": "patient_schedule",
    "insurance_problem": "payer_benefits",
    "authorization_call": "payer_auth_status",
    "authorization_no_answer": "payer_auth_status",
}
"""The "Needs you" item a call answers. A call is made only while that item is open."""


def purpose_of_choice(key: str) -> CallPurpose | None:
    if not key.startswith(AI_CALL_PREFIX):
        return None
    wanted = key.removeprefix(AI_CALL_PREFIX)
    return next((purpose for purpose in CALL_PURPOSES if purpose == wanted), None)


def is_patient(purpose: CallPurpose) -> bool:
    return purpose == "patient_schedule"


# ---- Medicare's supplier call rule ------------------------------------------------------

SUPPLIER_RULE_MONTHS = 15
"""42 U.S.C. 1395m(a)(17): a supplier may call a Medicare beneficiary it furnished a covered
item to in this many months before."""
SUPPLIER_RULE_REFUSED = (
    "Medicare's supplier call rule: no written permission, no item delivered, and nothing "
    "delivered in the last 15 months."
)

SupplierCallBasis = Literal["not_medicare", "written", "furnished", "recent", "refused"]


@dataclass(frozen=True, slots=True)
class Delivered:
    """One of the patient's orders that was delivered, and when."""

    order_id: UUID
    at: datetime


@dataclass(frozen=True, slots=True)
class SupplierCallCheck:
    basis: SupplierCallBasis
    """Why the call may go (`not_medicare`, `written`, `furnished`, `recent`), or `refused`."""

    @property
    def allowed(self) -> bool:
        return self.basis != "refused"

    @property
    def reason(self) -> str:
        return SUPPLIER_RULE_REFUSED if self.basis == "refused" else ""


def months_before(now: datetime, months: int) -> datetime:
    """The same day and time `months` calendar months earlier (the last day of a shorter
    month)."""
    index = now.year * 12 + (now.month - 1) - months
    year, month = divmod(index, 12)
    month += 1
    for day in range(now.day, 27, -1):
        try:
            return now.replace(year=year, month=month, day=day)
        except ValueError:
            continue
    return now.replace(year=year, month=month, day=min(now.day, 28))


def supplier_call_check(
    *,
    medicare: bool,
    written_permission: bool,
    order_id: UUID | None,
    delivered: Sequence[Delivered],
    now: datetime,
) -> SupplierCallCheck:
    """Medicare's supplier call rule (42 U.S.C. 1395m(a)(17)) for a call to a patient. A
    patient who is not a Medicare beneficiary is not under it. A Medicare beneficiary may be
    called only (a) with their written permission to be contacted, (b) about an item the
    supplier already delivered to them (the call's order was delivered), or (c) when the
    supplier delivered them a covered item in the last 15 months."""
    if not medicare:
        return SupplierCallCheck("not_medicare")
    if written_permission:
        return SupplierCallCheck("written")
    if order_id is not None and any(d.order_id == order_id for d in delivered):
        return SupplierCallCheck("furnished")
    since = months_before(now, SUPPLIER_RULE_MONTHS)
    if any(since <= d.at <= now for d in delivered):
        return SupplierCallCheck("recent")
    return SupplierCallCheck("refused")


# ---- settings ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CallSettings:
    """One client's Voice AI calls. Every purpose is off until the client turns it on."""

    patient_schedule: bool = False
    payer_benefits: bool = False
    payer_auth_status: bool = False
    call_start: str = "09:00"
    call_end: str = "17:00"
    """Calls are placed only between these times, in the client's time zone. A patient call
    must also be inside the client's patient contact hours."""
    per_day: int = 2
    """A call never goes for the same purpose to the same number more than this many times
    in a day (the client's day)."""
    retries: int = 2
    """Tries after an unanswered or failed call before it becomes a person's job."""
    retry_minutes: int = 60
    caller_number_id: str = ""
    """The voice provider's id of the number calls come from. Empty: the platform's number
    (`vapi_phone_number_id`)."""

    def on(self, purpose: CallPurpose) -> bool:
        if purpose == "patient_schedule":
            return self.patient_schedule
        if purpose == "payer_benefits":
            return self.payer_benefits
        return self.payer_auth_status


def clean_call_settings(settings: CallSettings) -> CallSettings:
    check_hours(settings.call_start, settings.call_end, "UTC")
    if not 1 <= settings.per_day <= 5:
        raise ValidationError("calls a day to one number must be between 1 and 5")
    if not 0 <= settings.retries <= 5:
        raise ValidationError("tries after no answer must be between 0 and 5")
    if not 15 <= settings.retry_minutes <= 1440:
        raise ValidationError("minutes between tries must be between 15 and 1440")
    number_id = settings.caller_number_id.strip()
    if len(number_id) > 100 or not re.fullmatch(r"[A-Za-z0-9_-]*", number_id):
        raise ValidationError("the caller number id is letters, digits, - and _ only")
    return replace(settings, caller_number_id=number_id)


def settings_from(data: Mapping[str, object]) -> CallSettings:
    """Settings from what was stored. Anything missing or of the wrong type is the default."""
    base = CallSettings()

    def flag(name: str, default: bool) -> bool:
        value = data.get(name)
        return value if isinstance(value, bool) else default

    def number(name: str, default: int) -> int:
        value = data.get(name)
        return value if isinstance(value, int) and not isinstance(value, bool) else default

    def text(name: str, default: str) -> str:
        value = data.get(name)
        return value if isinstance(value, str) else default

    return CallSettings(
        patient_schedule=flag("patient_schedule", base.patient_schedule),
        payer_benefits=flag("payer_benefits", base.payer_benefits),
        payer_auth_status=flag("payer_auth_status", base.payer_auth_status),
        call_start=text("call_start", base.call_start),
        call_end=text("call_end", base.call_end),
        per_day=number("per_day", base.per_day),
        retries=number("retries", base.retries),
        retry_minutes=number("retry_minutes", base.retry_minutes),
        caller_number_id=text("caller_number_id", base.caller_number_id),
    )


def settings_data(settings: CallSettings) -> dict[str, object]:
    return {
        "patient_schedule": settings.patient_schedule,
        "payer_benefits": settings.payer_benefits,
        "payer_auth_status": settings.payer_auth_status,
        "call_start": settings.call_start,
        "call_end": settings.call_end,
        "per_day": settings.per_day,
        "retries": settings.retries,
        "retry_minutes": settings.retry_minutes,
        "caller_number_id": settings.caller_number_id,
    }


# ---- when a call may go ----------------------------------------------------------------


def call_opens(
    now: datetime,
    settings: CallSettings,
    time_zone: str,
    *,
    patient_hours: tuple[str, str] | None = None,
) -> datetime | None:
    """None when a call may go now. Otherwise the next time it may, in UTC: inside the call
    hours and, for a patient, inside the patient contact hours too."""
    start, end = clock(settings.call_start), clock(settings.call_end)
    if patient_hours is not None:
        start = max(start, clock(patient_hours[0]))
        end = min(end, clock(patient_hours[1]))
        if start >= end:
            raise ValidationError("the call hours and the patient contact hours do not overlap")
    opens, closes = f"{start:%H:%M}", f"{end:%H:%M}"
    if inside(now, opens, closes, time_zone):
        return None
    where = zone(time_zone)
    local = now.astimezone(where)
    day = local.date() if local.time() < start else local.date() + timedelta(days=1)
    return datetime.combine(day, start, tzinfo=where).astimezone(UTC)


def day_start(now: datetime, time_zone: str) -> datetime:
    """Midnight of the client's day, in UTC, for the daily limit."""
    local = now.astimezone(zone(time_zone))
    return datetime.combine(local.date(), time(0, 0), tzinfo=local.tzinfo).astimezone(UTC)


def number_key(tenant_id: UUID, number: str) -> str:
    """A fingerprint of a number for counting calls to it, so a patient's number is never
    kept in a plain column."""
    digits = re.sub(r"\D", "", number)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return hashlib.sha256(f"{tenant_id}:{digits}".encode()).hexdigest()


def masked(number: str) -> str:
    """A patient's number as shown: the last four digits only."""
    digits = re.sub(r"\D", "", number)
    return f"***-***-{digits[-4:]}" if len(digits) >= 4 else "***"


def dialable(number: str) -> str:
    """A US number in E.164, or empty when it is not 10 digits."""
    digits = re.sub(r"\D", "", number)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return f"+1{digits}" if len(digits) == 10 else ""


def retry_at(attempt: int, settings: CallSettings, now: datetime) -> datetime | None:
    """When an unanswered or failed call is tried again, or None when the tries are used up.
    `attempt` is the number of the call that was not answered, from 1."""
    if attempt > settings.retries:
        return None
    return now + timedelta(minutes=settings.retry_minutes)


# ---- the scripts -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FieldDef:
    name: str
    label: str
    kind: FieldKind
    required: bool = False


@dataclass(frozen=True, slots=True)
class Script:
    """What the assistant is told for one purpose. Fixed text with numbered places that only
    code fills (`{practice}`, `{options}` and so on)."""

    purpose: CallPurpose
    version: str
    first_message: str
    instructions: str
    fields: tuple[FieldDef, ...]


PATIENT_SCRIPT = Script(
    purpose="patient_schedule",
    version="patient_schedule.v1",
    first_message=(
        "Hello, this is the automated scheduling assistant for {practice}. "
        "This call may be recorded. Before I go on, please tell me your full name "
        "and your date of birth."
    ),
    instructions=(
        "You are an automated scheduling assistant calling for {practice}. Your only job is "
        "to book a visit time.\n"
        "Rules you must follow:\n"
        "1. Say nothing about why you are calling until the person has told you their full "
        "name and date of birth. If they will not, thank them, say the office will call "
        "back, and end the call.\n"
        "2. You do not know the person's details. Never guess them, never read any back, "
        "and never say whether they are right.\n"
        "3. Never talk about medical matters, equipment, health conditions, insurance, "
        "prices or money. If asked, say the office will answer that and give the office "
        "number {callback}.\n"
        "4. Offer only these times, one or two at a time:\n{options}\n"
        "5. When the person picks a time, read it back exactly as written above and ask "
        "'Is that right?'. Wait for a yes.\n"
        "6. Ask the person to say the street address and ZIP code for the visit. Do not "
        "read an address to them.\n"
        "7. If you reach voicemail, leave only this message: '{voicemail}' Then end the call.\n"
        "8. Thank the person and end the call."
    ),
    fields=(
        FieldDef("spoken_name", "Name said", "name", required=True),
        FieldDef("spoken_dob", "Date of birth said", "date", required=True),
        FieldDef("chosen_time", "Time chosen", "text", required=True),
        FieldDef("address", "Address said", "text"),
    ),
)

PAYER_BENEFITS_SCRIPT = Script(
    purpose="payer_benefits",
    version="payer_benefits.v1",
    first_message=(
        "Hello, this is an automated assistant calling for {practice}, a medical equipment "
        "provider, NPI {npi}, to verify a member's eligibility and benefits."
    ),
    instructions=(
        "You are an automated assistant calling a health plan's provider line for "
        "{practice}, a medical equipment provider. You verify one member's eligibility and "
        "benefits for durable medical equipment.\n"
        "Details you may give when asked, and only these:\n"
        "- Provider: {practice}, NPI {npi}{tax_id_line}\n"
        "- Member ID: {member_id}\n"
        "- Member name: {member_name}\n"
        "- Member date of birth: {member_dob}\n"
        "- Equipment codes: {hcpcs}\n"
        "Phone menu notes for this plan: {ivr_notes}\n"
        "Ask for, and have the representative say clearly:\n"
        "1. Their first name.\n"
        "2. Whether the coverage is active today.\n"
        "3. The coinsurance for durable medical equipment, the deductible left and the "
        "out-of-pocket left.\n"
        "4. A reference number for this call.\n"
        "Repeat each answer back to confirm it. Never invent an answer. If the plan cannot "
        "find the member, ask what it needs and end the call politely."
    ),
    fields=(
        FieldDef("spoke_to", "Spoke to", "name", required=True),
        FieldDef("active", "Coverage active", "answer", required=True),
        FieldDef("reference", "Call reference", "identifier", required=True),
        FieldDef("coinsurance", "Coinsurance (%)", "text"),
        FieldDef("deductible", "Deductible left ($)", "text"),
        FieldDef("out_of_pocket", "Out-of-pocket left ($)", "text"),
    ),
)

PAYER_AUTH_SCRIPT = Script(
    purpose="payer_auth_status",
    version="payer_auth_status.v1",
    first_message=(
        "Hello, this is an automated assistant calling for {practice}, a medical equipment "
        "provider, NPI {npi}, about the status of a prior authorization."
    ),
    instructions=(
        "You are an automated assistant calling a health plan's provider line for "
        "{practice}, a medical equipment provider, about one prior authorization request.\n"
        "Details you may give when asked, and only these:\n"
        "- Provider: {practice}, NPI {npi}{tax_id_line}\n"
        "- Authorization reference: {reference}\n"
        "- Member ID: {member_id}\n"
        "- Member name: {member_name}\n"
        "- Member date of birth: {member_dob}\n"
        "- Equipment codes: {hcpcs}\n"
        "Phone menu notes for this plan: {ivr_notes}\n"
        "Ask for, and have the representative say clearly:\n"
        "1. Their first name.\n"
        "2. The status: approved, denied, pending, or more information needed.\n"
        "3. If approved: the approval number, the start and end dates and the approved units.\n"
        "4. If denied: the reason. If more information is needed: what is needed.\n"
        "5. A reference number for this call.\n"
        "Repeat each answer back to confirm it. Never invent an answer."
    ),
    fields=(
        FieldDef("spoke_to", "Spoke to", "name", required=True),
        FieldDef("outcome", "Status", "text", required=True),
        FieldDef("reference", "Call reference", "identifier"),
        FieldDef("number", "Approval number", "identifier"),
        FieldDef("starts", "Starts", "date"),
        FieldDef("ends", "Ends", "date"),
        FieldDef("units", "Units", "months"),
        FieldDef("reason", "Denial reason", "text"),
        FieldDef("asked_for", "Asked for", "text"),
    ),
)

SCRIPTS: dict[CallPurpose, Script] = {
    "patient_schedule": PATIENT_SCRIPT,
    "payer_benefits": PAYER_BENEFITS_SCRIPT,
    "payer_auth_status": PAYER_AUTH_SCRIPT,
}

PATIENT_FORBIDDEN = (
    "cpap",
    "bipap",
    "oxygen",
    "wheelchair",
    "walker",
    "nebulizer",
    "diabetes",
    "diabetic",
    "apnea",
    "copd",
    "diagnosis",
    "prescription",
    "medicare",
    "medicaid",
    "insurer",
    "authorization",
    "hcpcs",
    "member id",
    "equipment",
    "{hcpcs}",
    "{member",
)
"""Words a patient call's own text must never hold. The script tells the assistant not to
talk about insurance or equipment, so those two general words appear there only in that
negative rule, which `patient_words_ok` allows."""


def patient_words_ok(text: str) -> bool:
    """Whether a patient call's words hold nothing clinical: no product, no diagnosis and
    no insurer. The one rule that forbids the assistant those topics is taken out first."""
    lowered = text.casefold()
    rule = lowered.find("never talk about")
    if rule >= 0:
        end = lowered.find("\n", rule)
        lowered = lowered[:rule] + lowered[end if end >= 0 else len(lowered) :]
    return not any(word in lowered for word in PATIENT_FORBIDDEN)


@dataclass(frozen=True, slots=True)
class SlotOption:
    starts_at: datetime
    ends_at: datetime
    words: str
    """As offered and as the assistant must read it back: `Tuesday, December 1, 10:00 AM
    to 12:00 PM`."""


def fill(template: str, places: Mapping[str, str]) -> str:
    """The script with its places filled. A place with no value says `not given`."""
    out = template
    for key, value in places.items():
        # Spaces are tidied within each line; the lines of a list stay apart.
        lines = [" ".join(line.split()) for line in value.splitlines()]
        kept = "\n".join(line for line in lines if line)
        out = out.replace("{" + key + "}", kept or "not given")
    return re.sub(r"\{[a-z_]+\}", "not given", out)


PATIENT_VOICEMAIL = "This is {practice} calling to set up a visit. Please call us at {callback}."
"""The built-in voicemail, used when the organization has no default voicemail script."""

PATIENT_IDENTITY_ASK = (
    "This call may be recorded. Before I go on, please tell me your full name and your "
    "date of birth."
)
"""Said after an organization's own opening words: the identity check always comes first."""


def patient_call_words(
    *,
    practice: str,
    callback: str,
    options: Sequence[SlotOption],
    opening: str = "",
    voicemail: str = "",
) -> tuple[str, str]:
    """The first words and the instructions for a patient call. Only the practice's name,
    its number and the free times go in; nothing about the patient or the order.

    `opening` and `voicemail` are the organization's own default voice scripts (Messaging,
    Voice scripts), already filled. The opening is followed by the recording notice and
    the identity question, which are never left out. Words that would hold anything
    clinical are not used: the built-in words are said instead."""
    own_opening = " ".join(opening.split())[:600]
    own_voicemail = " ".join(voicemail.replace("'", "").split())[:600]
    if own_opening and not patient_words_ok(own_opening):
        own_opening = ""
    if own_voicemail and not patient_words_ok(own_voicemail):
        own_voicemail = ""
    places = {
        # Filled first, so the built-in voicemail's own places are filled after it.
        "voicemail": own_voicemail or PATIENT_VOICEMAIL,
        "practice": practice or "your provider's office",
        "callback": callback,
        "options": "\n".join(f"   - {option.words}" for option in options),
    }
    if own_opening:
        first = f"{own_opening} {PATIENT_IDENTITY_ASK}"
    else:
        first = fill(PATIENT_SCRIPT.first_message, places)
    told = fill(PATIENT_SCRIPT.instructions, places)
    if not patient_words_ok(first) or not patient_words_ok(told):
        raise ValidationError("the patient call's words must hold nothing clinical")
    return first, told


@dataclass(frozen=True, slots=True)
class PayerCallFacts:
    """What a payer's phone menu or representative needs to find the member and the
    request. Business details and the member's identifiers; they go only to the payer."""

    practice: str
    npi: str
    tax_id: str
    member_id: str
    member_name: str
    member_dob: str
    hcpcs: tuple[str, ...]
    reference: str = ""
    ivr_notes: str = ""


def payer_call_words(purpose: CallPurpose, facts: PayerCallFacts) -> tuple[str, str]:
    script = SCRIPTS[purpose]
    places = {
        "practice": facts.practice or "a medical equipment provider",
        "npi": facts.npi,
        "tax_id_line": f", tax ID {facts.tax_id}" if facts.tax_id else "",
        "member_id": facts.member_id,
        "member_name": facts.member_name,
        "member_dob": facts.member_dob,
        "hcpcs": ", ".join(facts.hcpcs),
        "reference": facts.reference,
        "ivr_notes": facts.ivr_notes[:500] or "none",
    }
    return fill(script.first_message, places), fill(script.instructions, places)


def payer_facts_missing(purpose: CallPurpose, facts: PayerCallFacts) -> list[str]:
    missing = [
        label
        for label, value in (
            ("the billing NPI", facts.npi),
            ("the member ID", facts.member_id),
            ("the patient's date of birth", facts.member_dob),
        )
        if not value
    ]
    if purpose == "payer_auth_status" and not facts.reference:
        missing.append("the authorization reference")
    return missing


# ---- the transcript and what it proves -------------------------------------------------

Speaker = Literal["assistant", "callee"]


@dataclass(frozen=True, slots=True)
class Turn:
    speaker: Speaker
    text: str


@dataclass(frozen=True, slots=True)
class Proposed:
    """One value the model proposed, with the words it says prove it."""

    name: str
    value: str
    quote: str


@dataclass(frozen=True, slots=True)
class Checked:
    name: str
    label: str
    value: str
    """The proposed value; kept only when `proven`."""
    quote: str
    proven: bool
    why: str = ""


@dataclass(frozen=True, slots=True)
class CallResult:
    """What a call came to, after code checked every proposed value."""

    values: tuple[Checked, ...] = ()
    problems: tuple[str, ...] = ()
    """Why the result needs a person, in plain words. Empty when it is fully proven."""

    @property
    def proven(self) -> bool:
        return not self.problems

    def value(self, name: str) -> str:
        return next((c.value for c in self.values if c.name == name and c.proven), "")

    def as_values(self) -> dict[str, str]:
        return {c.name: c.value for c in self.values if c.proven}


def _in_turns(turns: Sequence[Turn], quote: str, speaker: Speaker) -> int | None:
    """The index of the first turn by `speaker` that holds `quote` (compared as words)."""
    wanted = words(quote)
    if not wanted:
        return None
    for index, turn in enumerate(turns):
        if turn.speaker == speaker and f" {wanted} " in f" {words(turn.text)} ":
            return index
    return None


_OUTCOME_WORDS: dict[str, tuple[str, ...]] = {
    "approved": ("approved", "approval"),
    "denied": ("denied", "denial", "not approved"),
    "pending": ("pending", "under review", "in review", "still reviewing"),
    "more_info": ("more information", "additional information", "need more", "needs more"),
    "submitted": ("received", "on file"),
}
OUTCOMES: tuple[str, ...] = tuple(_OUTCOME_WORDS)
_YES = ("yes", "correct", "that's right", "that is right", "right", "sounds good", "yeah")
_MONEY = re.compile(r"\d[\d,]*(?:\.\d{1,2})?")


def _supports(defn: FieldDef, value: str, quote: str) -> tuple[bool, str]:
    if defn.name == "outcome":
        if value not in _OUTCOME_WORDS:
            return False, "not a status code knows"
        said = words(quote)
        ok = any(f" {w} " in f" {said} " for w in _OUTCOME_WORDS[value])
        return ok, "" if ok else "the quote does not say this status"
    if defn.name in ("coinsurance", "deductible", "out_of_pocket"):
        digits = value.replace("$", "").replace("%", "").replace(",", "").strip()
        found = {m.replace(",", "") for m in _MONEY.findall(quote)}
        bare = {f.split(".")[0] if f.endswith((".00", ".0")) else f for f in found}
        ok = bool(digits) and (digits in found or digits in bare)
        return ok, "" if ok else "the quote does not hold this amount"
    normal = normalise(defn.kind, value)
    if not normal:
        return False, "the value is not readable"
    ok = supports(defn.kind, quote, normal)
    return ok, "" if ok else "the quote does not hold this value"


def check_result(
    purpose: CallPurpose, turns: Sequence[Turn], proposed: Sequence[Proposed]
) -> CallResult:
    """Keep each proposed value only when its quote was said by the person called and holds
    the value. A chosen setup time is proven differently: the assistant read the time back
    and the person said yes in the next turn. Required values that are missing or unproven
    make the result one for a person."""
    script = SCRIPTS[purpose]
    by_name = {defn.name: defn for defn in script.fields}
    checked: list[Checked] = []
    problems: list[str] = []
    seen: set[str] = set()
    for item in proposed:
        defn = by_name.get(item.name)
        if defn is None or item.name in seen or not item.value.strip():
            continue
        seen.add(item.name)
        value, quote = item.value.strip()[:500], item.quote.strip()[:1000]
        if defn.name == "chosen_time":
            at = _in_turns(turns, quote, "assistant")
            agreed = (
                at is not None
                and at + 1 < len(turns)
                and turns[at + 1].speaker == "callee"
                and any(f" {w} " in f" {words(turns[at + 1].text)} " for w in _YES)
            )
            fits = words(value) in words(quote)
            ok = agreed and fits
            why = "" if ok else "the time was not read back and agreed"
        else:
            if _in_turns(turns, quote, "callee") is None:
                ok, why = False, "these words were not said by the person called"
            else:
                ok, why = _supports(defn, value, quote)
        checked.append(Checked(defn.name, defn.label, value, quote, ok, why))
        if not ok:
            problems.append(f"{defn.label}: {why}.")
    for defn in script.fields:
        proven = any(c.name == defn.name and c.proven for c in checked)
        if defn.required and not proven and defn.name not in seen:
            problems.append(f"{defn.label}: not found in the call.")
    if purpose == "payer_auth_status":
        outcome = next((c.value for c in checked if c.name == "outcome" and c.proven), "")
        needs = {"denied": "reason", "more_info": "asked_for", "approved": "number"}.get(outcome)
        if needs and not any(c.name == needs and c.proven for c in checked):
            problems.append(f"{by_name[needs].label}: needed for this status and not proven.")
    return CallResult(tuple(checked), tuple(problems))


# ---- the patient's identity, the time and the address ------------------------------


def identity_matches(result: CallResult, *, first: str, last: str, dob: str) -> bool:
    """Whether the name and date of birth the patient said match the record. Code decides:
    every word of the first and last name on file must be in the name said, and the dates
    must be the same day."""
    said_name = set(words(result.value("spoken_name")).split())
    wanted = words(f"{first} {last}").split()
    said_dob = normalise("date", result.value("spoken_dob"))
    return bool(wanted) and all(w in said_name for w in wanted) and bool(dob) and said_dob == dob


def chosen_option(result: CallResult, options: Sequence[SlotOption]) -> SlotOption | None:
    said = words(result.value("chosen_time"))
    if not said:
        return None
    found = [option for option in options if words(option.words) == said]
    return found[0] if len(found) == 1 else None


def address_matches(said: str, *, street: str, zip_code: str) -> bool:
    """The address said holds the street number, the first word of the street name and the
    ZIP code on file."""
    have = words(said)
    parts = words(street).split()
    if not have or len(parts) < 2 or not zip_code:
        return False
    tokens = set(have.split())
    return parts[0] in tokens and parts[1] in tokens and zip_code[:5] in have.replace(" ", "")


# ---- what a payer call becomes -----------------------------------------------------


def call_record_values(result: CallResult, corrected: Mapping[str, str]) -> dict[str, str]:
    """The answers for the existing "Record a call" path: proven values, then a person's
    corrections over them."""
    values = result.as_values()
    values.update({k: v for k, v in corrected.items() if k in _AUTH_KEYS})
    mapped = {
        "contact": values.get("spoke_to", ""),
        "reference": values.get("reference", ""),
        "outcome": values.get("outcome", ""),
        "number": values.get("number", ""),
        "starts": normalise("date", values.get("starts", "")),
        "ends": normalise("date", values.get("ends", "")),
        "units": values.get("units", ""),
        "reason": values.get("reason", ""),
        "asked_for": values.get("asked_for", ""),
    }
    return mapped


_AUTH_KEYS = frozenset(f.name for f in PAYER_AUTH_SCRIPT.fields)
_BENEFIT_KEYS = frozenset(f.name for f in PAYER_BENEFITS_SCRIPT.fields)


def phone_check_values(
    result: CallResult, corrected: Mapping[str, str], called_on: str
) -> dict[str, str]:
    """The answers for the existing "Verified by phone" path."""
    values = result.as_values()
    values.update({k: v for k, v in corrected.items() if k in _BENEFIT_KEYS})
    active = normalise("answer", values.get("active", ""))
    return {
        "spoke_to": values.get("spoke_to", ""),
        "reference": values.get("reference", ""),
        "date": called_on,
        "active": active,
        "coinsurance": values.get("coinsurance", "").replace("%", "").strip(),
        "deductible": values.get("deductible", "").replace("$", "").strip(),
        "out_of_pocket": values.get("out_of_pocket", "").replace("$", "").strip(),
    }


def corrected_values(purpose: CallPurpose, values: Mapping[str, str]) -> dict[str, str]:
    """A person's corrections, kept only for the fields of this purpose."""
    names = {f.name for f in SCRIPTS[purpose].fields}
    return {k: " ".join(v.split())[:500] for k, v in values.items() if k in names}


@dataclass(frozen=True, slots=True)
class VoiceCall:
    """One call the Intake employee made or will make. Each try is its own call."""

    id: UUID
    tenant_id: UUID
    case_id: UUID
    purpose: CallPurpose
    state: CallState
    attempt: int
    to_label: str
    """Whom it goes to, as shown: the payer's name and number, or a patient's masked
    number."""
    number_key: str
    script_version: str
    created_at: datetime
    updated_at: datetime
    review: CallReview = "none"
    due_at: datetime | None = None
    placed_at: datetime | None = None
    ended_at: datetime | None = None
    provider_call_id: str = ""
    requested_by: UUID | None = None
    decided_by: UUID | None = None
    outcome: str = ""
    """What happened, in plain words with no patient detail."""
    to_number: str = ""
    """The number dialled. Sealed where it is stored."""
    turns: tuple[Turn, ...] = ()
    """The transcript. Sealed."""
    recording: str = ""
    """The provider's reference to the recording. Sealed."""
    result: CallResult = field(default_factory=CallResult)
    """The checked values with their quotes. Sealed."""
    corrected: Mapping[str, str] = field(default_factory=dict[str, str])
    """A person's corrections. Sealed."""
    options: tuple[SlotOption, ...] = ()
    """For a patient call: the times offered."""
