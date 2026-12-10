"""Intake accuracy: the safety switches beside the workflow settings (master prompt v4,
sections 10 and 11; workstream 7).

- The send permission per channel (approved safety change 3): at Suggest, Intake sends a
  request to the doctor or a message to the patient itself only when that channel's
  permission is on. Off, the send waits for a person's approval. Shadow and Automatic are
  not changed by it.
- Conflicting benefits on an eligibility answer: a named flag, a warning by default; a
  client may make it block.
- The wrong-patient hard stop: a name or date of birth that differs across the documents
  of one order stops it for a person, escalated.
- A failed or unknown delivery goes to a person before any retry.
- Before a fax to a doctor: no line without its comment, and the fax number must be the
  one on file for the doctor (a person may override with a reason).
- An NPI problem that is ours to fix (not in our list, ambiguous, approval pending, read
  uncertainly) never becomes a request to the doctor.
- Attempts 1 of 3: what the screens show, and what happens after the last attempt.
- The delay notice (wave 3, audit C0262): with permission, the patient is told once when
  the order has waited at one step for the organization's number of days.
- Overdue on the built-in process (wave 3, audit C0264): an order past its step's hours
  raises one "Needs you" item, as a time limit does on a client's own process.

Existing organizations keep today's behavior (`legacy`): every send channel on, every new
stop off. An organization that hires Intake from now on starts with `new_organization`:
send channels off, the stops on. The delay notice and the built-in overdue items are off
for every organization, old or new, until it switches them on. Pure: nothing here reaches
outside.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Literal, cast, get_args
from uuid import UUID

from connect.modules.intake.domain.fields import normalise, words
from connect.modules.intake.domain.workflow import STAGES, Stage
from connect.platform.common.errors import ValidationError

SendChannel = Literal["doctor_fax", "patient_text", "patient_email", "patient_call"]
SEND_CHANNELS: tuple[SendChannel, ...] = get_args(SendChannel)
SEND_CHANNEL_LABEL: dict[SendChannel, str] = {
    "doctor_fax": "Doctor request (fax)",
    "patient_text": "Patient text",
    "patient_email": "Patient email",
    "patient_call": "Patient call",
}

BenefitsMode = Literal["warn", "block"]
AfterLastAttempt = Literal["ask_person", "close_order"]
WhoMayCancel = Literal["anyone", "admin"]

UNKNOWN_HOURS_MIN = 1
UNKNOWN_HOURS_MAX = 72

DELAY_DAYS_MIN = 1
DELAY_DAYS_MAX = 60
DELAY_DAYS = 7
FOLLOW_UP_DAYS = 3
"""Days after delivery before the patient is asked how it is going (starter value, needs
your review)."""
"""Days an order waits at one step before the patient is told of the delay (starter value,
needs your review)."""
STEP_HOURS_MAX = 2160
"""The longest time a step of the built-in process may be given: 90 days. 0 is no limit."""

TIMED_STAGES: tuple[Stage, ...] = tuple(
    stage for stage in STAGES if stage not in ("done", "checks")
)
"""The steps of the built-in process that may have a time. GF11: the Configured checks
stage (off by default) has none yet, so the hours an organization sees are as before."""
BUILTIN_HOURS: dict[Stage, int] = {
    "sort": 4,
    "read": 8,
    "patient": 8,
    "order": 8,
    "qualify": 24,
    "documents": 168,
    "eligibility": 24,
    "same_similar": 24,
    "authorization": 120,
    "registration": 72,
    "review": 24,
    "schedule": 72,
    "handover": 48,
}
"""Starter hours for each step of the built-in process before an order counts as overdue.
Starter values, needs your review: the organization sets its own."""

DELAY_QUIET_STAGES: frozenset[str] = frozenset({"sort", "read", "done"})
"""Steps whose wait the patient is never told about: the fax is still being read."""
DELAY_STATES: frozenset[str] = frozenset({"waiting", "needs_person"})
"""An order counts as delayed only while it waits (on the doctor, the payer, a check) or
is stopped for a person; never while it is moving."""


@dataclass(frozen=True, slots=True)
class AccuracySettings:
    """One client's accuracy switches. `legacy()` is what an organization without a saved
    row has: today's behavior."""

    send_allowed: frozenset[SendChannel] = frozenset(SEND_CHANNELS)
    """The channels Intake sends on by itself at Suggest."""
    conflicting_benefits: BenefitsMode = "warn"
    wrong_patient_stop: bool = False
    delivery_review: bool = False
    """A failed delivery, or a text with no delivery report after `unknown_after_hours`,
    goes to a person before the next attempt."""
    unknown_after_hours: int = 24
    fax_checks: bool = False
    """Before a fax to a doctor: every line has its comment, and the number is the one on
    file for the doctor."""
    internal_npi_no_fax: bool = False
    """An NPI problem that is ours to fix is never asked of the doctor."""
    after_last_attempt: AfterLastAttempt = "ask_person"
    who_may_cancel: WhoMayCancel = "anyone"
    payer_guess_review: bool = False
    """Wave 3 (C0216): a payer matched below certainty (not the payer's exact name or one of
    its other names) puts the new order in front of a person at Review. Off for every
    organization until switched on."""
    delay_notice: bool = False
    """With permission, the patient is told once when the order has waited at one step for
    `delay_notice_days` (audit C0262). Off for every organization until it switches it on."""
    delay_notice_days: int = DELAY_DAYS
    delivery_follow_up: bool = False
    """With permission, the patient is asked once, `delivery_follow_up_days` after the order
    was delivered, how the equipment is going and for their feedback (audit C0299 and
    C0319). Off for every organization until it switches it on."""
    delivery_follow_up_days: int = FOLLOW_UP_DAYS
    builtin_overdue: bool = False
    """An order on the built-in process past its step's hours raises one "Needs you" item
    each time it enters the step (audit C0264). Off until the organization switches it on."""
    builtin_hours: tuple[tuple[Stage, int], ...] = tuple(BUILTIN_HOURS.items())
    """Hours for each step of the built-in process; 0 is no limit for that step."""
    saved: bool = False
    """False for the defaults of an organization that never saved them."""
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    def allows(self, channel: SendChannel) -> bool:
        return channel in self.send_allowed

    def step_hours(self, stage: str) -> int:
        """The hours a step of the built-in process may take; 0 is no limit."""
        return next((hours for key, hours in self.builtin_hours if key == stage), 0)


def legacy() -> AccuracySettings:
    """An organization live before these switches: exactly today's behavior."""
    return AccuracySettings()


def new_organization(now: datetime | None = None, by: UUID | None = None) -> AccuracySettings:
    """An organization that hires Intake from now on: sends wait for a person at Suggest
    until it switches a channel on, and the new stops are on."""
    return AccuracySettings(
        send_allowed=frozenset(),
        conflicting_benefits="warn",
        wrong_patient_stop=True,
        delivery_review=True,
        fax_checks=True,
        internal_npi_no_fax=True,
        saved=True,
        updated_at=now,
        updated_by=by,
    )


def clean_accuracy(settings: AccuracySettings) -> AccuracySettings:
    unknown = settings.send_allowed - frozenset(SEND_CHANNELS)
    if unknown:
        raise ValidationError(f"unknown send channel: {sorted(unknown)[0]}")
    if settings.conflicting_benefits not in get_args(BenefitsMode):
        raise ValidationError("conflicting benefits either warn or block")
    if settings.after_last_attempt not in get_args(AfterLastAttempt):
        raise ValidationError("after the last attempt: ask a person or close the order")
    if settings.who_may_cancel not in get_args(WhoMayCancel):
        raise ValidationError("attempts may be cancelled by anyone or by an administrator")
    if not UNKNOWN_HOURS_MIN <= settings.unknown_after_hours <= UNKNOWN_HOURS_MAX:
        raise ValidationError(
            f"hours before a delivery counts as unknown must be {UNKNOWN_HOURS_MIN} to "
            f"{UNKNOWN_HOURS_MAX}"
        )
    if not DELAY_DAYS_MIN <= settings.delay_notice_days <= DELAY_DAYS_MAX:
        raise ValidationError(
            f"days before the patient is told of a delay must be {DELAY_DAYS_MIN} to "
            f"{DELAY_DAYS_MAX}"
        )
    if not DELAY_DAYS_MIN <= settings.delivery_follow_up_days <= DELAY_DAYS_MAX:
        raise ValidationError(
            f"days after delivery before the patient is asked must be {DELAY_DAYS_MIN} to "
            f"{DELAY_DAYS_MAX}"
        )
    hours: dict[str, int] = {}
    for stage, value in settings.builtin_hours:
        if stage not in TIMED_STAGES:
            raise ValidationError(f"{stage} is not a step that can have a time")
        if not 0 <= value <= STEP_HOURS_MAX:
            raise ValidationError(f"hours for a step must be 0 to {STEP_HOURS_MAX}")
        hours[stage] = value
    full = tuple((stage, hours.get(stage, BUILTIN_HOURS[stage])) for stage in TIMED_STAGES)
    return replace(settings, builtin_hours=full)


def hours_of(data: object) -> tuple[tuple[Stage, int], ...]:
    """Hours per step from a saved mapping. A step not given, or given a value that is not
    a whole number of hours in range, keeps its starter hours."""
    given = cast(Mapping[str, Any], data) if isinstance(data, Mapping) else {}
    found: list[tuple[Stage, int]] = []
    for stage in TIMED_STAGES:
        value = given.get(stage)
        hours = value if isinstance(value, int) and not isinstance(value, bool) else -1
        found.append((stage, hours if 0 <= hours <= STEP_HOURS_MAX else BUILTIN_HOURS[stage]))
    return tuple(found)


# ---- the delay notice and the built-in process's times -----------------------------------


def hours_since(since: datetime | None, now: datetime) -> float | None:
    if since is None:
        return None
    return (now - since).total_seconds() / 3600


def builtin_over(
    settings: AccuracySettings, *, stage: str, state: str, hours: float | None
) -> int | None:
    """The hours an order on the built-in process is over at its step, when the switch is
    on and it is; None otherwise. Only an open order counts, as on a client's process."""
    if not settings.builtin_overdue or hours is None:
        return None
    if state not in ("running", "waiting", "needs_person"):
        return None
    limit = settings.step_hours(stage)
    if limit <= 0 or hours < limit:
        return None
    return limit


def delayed(
    settings: AccuracySettings,
    *,
    stage: str,
    state: str,
    waiting_for: str,
    hours: float | None,
    has_patient: bool,
) -> bool:
    """Whether the patient would be told of a delay now: the switch is on, the order has a
    patient, and it has waited at one step (not on the patient, not while the fax is read)
    for the organization's days."""
    if not settings.delay_notice or not has_patient or hours is None:
        return False
    if state not in DELAY_STATES or stage in DELAY_QUIET_STAGES or waiting_for == "patient":
        return False
    return hours >= settings.delay_notice_days * 24


def episode_key(stage: str, since: datetime | None) -> str:
    """One delay or one visit of a step: the step and when the order entered it."""
    return f"{stage}:{since.strftime('%Y%m%dT%H%M%S') if since else 'unknown'}"


FOLLOW_UP_ASKED = "delivery_follow_up:"
"""Mark `delivery_follow_up:<order id>`: the patient was asked once how the delivered
equipment is going. Never twice for one order."""


def follow_up_due(
    settings: AccuracySettings,
    *,
    delivered_at: datetime | None,
    now: datetime,
    has_patient: bool,
    asked: bool,
) -> bool:
    """Whether the patient is asked now: the switch is on, the order was delivered at least
    the organization's days ago, it has a patient, and the patient was not asked yet."""
    if not settings.delivery_follow_up or asked or not has_patient or delivered_at is None:
        return False
    return (now - delivered_at).total_seconds() >= settings.delivery_follow_up_days * 86400


DELAY_TOLD = "delay_notice:"
"""Mark `delay_notice:<stage>:<entered>`: the delay notice was drafted for this visit of the
step (sent, held, waiting for the contact hours, or refused by the consent gate). Never
twice for one delay."""
BUILTIN_OVER = "builtin:over_time:"
"""Mark `builtin:over_time:<stage>:<entered>`: the built-in step's time was passed and said
for this visit of the step."""


def accuracy_json(settings: AccuracySettings) -> dict[str, Any]:
    return {
        "send_allowed": sorted(settings.send_allowed),
        "conflicting_benefits": settings.conflicting_benefits,
        "wrong_patient_stop": settings.wrong_patient_stop,
        "delivery_review": settings.delivery_review,
        "unknown_after_hours": settings.unknown_after_hours,
        "fax_checks": settings.fax_checks,
        "internal_npi_no_fax": settings.internal_npi_no_fax,
        "after_last_attempt": settings.after_last_attempt,
        "who_may_cancel": settings.who_may_cancel,
        "payer_guess_review": settings.payer_guess_review,
        "delay_notice": settings.delay_notice,
        "delay_notice_days": settings.delay_notice_days,
        "delivery_follow_up": settings.delivery_follow_up,
        "delivery_follow_up_days": settings.delivery_follow_up_days,
        "builtin_overdue": settings.builtin_overdue,
        "builtin_hours": dict(settings.builtin_hours),
    }


def accuracy_of(
    data: Mapping[str, Any], *, updated_at: datetime | None = None, updated_by: UUID | None = None
) -> AccuracySettings:
    """A saved row. A key it does not have keeps today's behavior."""
    base = legacy()
    allowed = data.get("send_allowed")
    channels = (
        frozenset[SendChannel](c for c in SEND_CHANNELS if c in cast(list[Any], allowed))
        if isinstance(allowed, list)
        else base.send_allowed
    )
    benefits = data.get("conflicting_benefits")
    after = data.get("after_last_attempt")
    who = data.get("who_may_cancel")
    hours = data.get("unknown_after_hours")
    days = data.get("delay_notice_days")
    follow = data.get("delivery_follow_up_days")
    return AccuracySettings(
        send_allowed=channels,
        conflicting_benefits="block" if benefits == "block" else "warn",
        wrong_patient_stop=data.get("wrong_patient_stop") is True,
        delivery_review=data.get("delivery_review") is True,
        unknown_after_hours=(
            hours
            if isinstance(hours, int) and UNKNOWN_HOURS_MIN <= hours <= UNKNOWN_HOURS_MAX
            else base.unknown_after_hours
        ),
        fax_checks=data.get("fax_checks") is True,
        internal_npi_no_fax=data.get("internal_npi_no_fax") is True,
        after_last_attempt="close_order" if after == "close_order" else "ask_person",
        who_may_cancel="admin" if who == "admin" else "anyone",
        payer_guess_review=data.get("payer_guess_review") is True,
        delay_notice=data.get("delay_notice") is True,
        delay_notice_days=(
            days
            if isinstance(days, int) and DELAY_DAYS_MIN <= days <= DELAY_DAYS_MAX
            else base.delay_notice_days
        ),
        delivery_follow_up=data.get("delivery_follow_up") is True,
        delivery_follow_up_days=(
            follow
            if isinstance(follow, int) and DELAY_DAYS_MIN <= follow <= DELAY_DAYS_MAX
            else base.delivery_follow_up_days
        ),
        builtin_overdue=data.get("builtin_overdue") is True,
        builtin_hours=hours_of(data.get("builtin_hours")),
        saved=True,
        updated_at=updated_at,
        updated_by=updated_by,
    )


def changed_keys(before: AccuracySettings, after: AccuracySettings) -> tuple[str, ...]:
    """The switches that differ, by name, for the audit entry."""
    old, new = accuracy_json(before), accuracy_json(after)
    return tuple(key for key in new if old.get(key) != new.get(key))


# ---- the send permission at Suggest --------------------------------------------------


def patient_channel(channel: str) -> SendChannel:
    """The send permission a patient message on this channel needs."""
    return "patient_email" if channel == "email" else "patient_text"


def waits_for_person(level: str, channel: SendChannel, settings: AccuracySettings) -> bool:
    """Whether a send Intake would make itself now waits for a person instead: only at
    Suggest, and only when the channel's permission is off. Calls already wait for a
    person at Suggest, so `patient_call` changes nothing there."""
    return level == "suggest" and channel != "patient_call" and not settings.allows(channel)


# ---- previews before a switch ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OpenWork:
    """What a preview needs to know about one open order, with no patient data."""

    case_id: UUID
    number: str
    level: str
    """The level of the team member that owns its step."""
    waiting_on_doctor: bool = False
    patient_sends_ahead: tuple[str, ...] = ()
    """Channels of patient messages Intake would still send itself (scheduled, reminders)."""
    patient_conflict: bool = False
    benefit_conflicts: int = 0
    stage: str = ""
    state: str = ""
    waiting_for: str = ""
    hours_in_step: float | None = None
    """Hours since the order entered its current step; None when not known."""
    has_patient: bool = False
    builtin: bool = False
    """The order follows the built-in process (no process of the client's fits)."""
    delay_told: bool = False
    """The patient was already told of the delay at this visit of the step."""
    overdue_said: bool = False
    """The built-in step's time was already said at this visit of the step."""


@dataclass(frozen=True, slots=True)
class PreviewLine:
    key: str
    label: str
    count: int
    numbers: tuple[str, ...]
    """Up to 20 order numbers, so a person can open them."""
    words: str


def preview(
    before: AccuracySettings, after: AccuracySettings, work: Sequence[OpenWork]
) -> tuple[PreviewLine, ...]:
    """What the change would do to the open orders: "these N sends would now wait for a
    person", "these N open orders would now stop". Nothing is changed."""
    lines: list[PreviewLine] = []

    def add(key: str, label: str, found: Sequence[OpenWork], said: str) -> None:
        numbers = tuple(w.number or str(w.case_id)[:8] for w in found)
        lines.append(PreviewLine(key, label, len(found), numbers[:20], said))

    for channel in SEND_CHANNELS:
        if channel == "patient_call" or before.allows(channel) == after.allows(channel):
            continue
        if channel == "doctor_fax":
            found = [w for w in work if w.level == "suggest" and w.waiting_on_doctor]
        else:
            wanted = "email" if channel == "patient_email" else "text"
            found = [w for w in work if w.level == "suggest" and wanted in w.patient_sends_ahead]
        label = SEND_CHANNEL_LABEL[channel]
        if after.allows(channel):
            said = (
                f"{len(found)} send{'s' if len(found) != 1 else ''} would now go without a person."
            )
        else:
            said = f"{len(found)} send{'s' if len(found) != 1 else ''} would now wait for a person."
        add(channel, label, found, said)
    if after.wrong_patient_stop and not before.wrong_patient_stop:
        found = [w for w in work if w.patient_conflict]
        add(
            "wrong_patient_stop",
            "Wrong patient hard stop",
            found,
            f"{len(found)} open order{'s' if len(found) != 1 else ''} would now stop.",
        )
    if after.conflicting_benefits == "block" and before.conflicting_benefits != "block":
        found = [w for w in work if w.benefit_conflicts]
        add(
            "conflicting_benefits",
            "Conflicting benefits block",
            found,
            f"{len(found)} open order{'s' if len(found) != 1 else ''} would now stop.",
        )
    if after.payer_guess_review and not before.payer_guess_review:
        add(
            "payer_guess_review",
            "Payer best guess goes to a person",
            (),
            "Open orders are not changed. A new order whose payer Intake matches below "
            "certainty would now stop at Review for a person to confirm the payer.",
        )
    if after.delay_notice and (
        not before.delay_notice or before.delay_notice_days != after.delay_notice_days
    ):
        found = [
            w
            for w in work
            if not w.delay_told
            and delayed(
                after,
                stage=w.stage,
                state=w.state,
                waiting_for=w.waiting_for,
                hours=w.hours_in_step,
                has_patient=w.has_patient,
            )
        ]
        add(
            "delay_notice",
            "Delay notice to the patient",
            found,
            f"{len(found)} patient{'s' if len(found) != 1 else ''} would now be told their "
            "order is delayed (with their permission, within your contact hours).",
        )
    if after.builtin_overdue and (
        not before.builtin_overdue or before.builtin_hours != after.builtin_hours
    ):
        found = [
            w
            for w in work
            if w.builtin
            and not w.overdue_said
            and builtin_over(after, stage=w.stage, state=w.state, hours=w.hours_in_step) is not None
        ]
        add(
            "builtin_overdue",
            "Overdue on the built-in process",
            found,
            f"{len(found)} open order{'s' if len(found) != 1 else ''} would now get a "
            '"Needs you" item for being past the time at their step.',
        )
    return tuple(lines)


# ---- conflicting benefits ---------------------------------------------------------------

BENEFIT_CONFLICTS_FACT = "intake.benefit_conflicts"
"""Where the conflicts found are kept among the case's eligibility facts."""


@dataclass(frozen=True, slots=True)
class BenefitsSeen:
    """The eligibility answer Intake used, as plain values (`Coverage`), and coverage's
    named facts for the same check (read only)."""

    active: bool
    covered: bool | None = None
    in_network: bool | None = None
    deductible_remaining_cents: int | None = None
    out_of_pocket_remaining_cents: int | None = None
    copay_cents: int | None = None
    coinsurance_percent: float | None = None


def _yes_no(value: object) -> bool | None:
    if value in ("yes", True):
        return True
    if value in ("no", False):
        return False
    return None


def benefit_conflicts(seen: BenefitsSeen, facts: Mapping[str, object]) -> tuple[str, ...]:
    """Where the benefits on one answer disagree with each other, in plain words. Empty
    when nothing disagrees. An unknown never counts as a conflict."""
    found: list[str] = []
    covered = _yes_no(facts.get("eligibility.covered"))
    if seen.active and seen.covered is not None and covered is not None and seen.covered != covered:
        found.append(
            "The payer's answer says the items are "
            f"{'covered' if seen.covered else 'not covered'}, but its coverage details say "
            f"{'covered' if covered else 'not covered'}."
        )
    if seen.active and seen.covered is False and covered is None:
        found.append("The plan is active, but the items are not covered.")
    network = _yes_no(facts.get("eligibility.in_network"))
    if seen.in_network is not None and network is not None and seen.in_network != network:
        found.append("The payer's answer and its coverage details disagree on the network.")
    if _yes_no(facts.get("eligibility.right_payer")) is False:
        found.append("Another payer is to be billed first (coordination of benefits).")
    elif facts.get("eligibility.other_coverage") is True:
        found.append("The payer reports other coverage for the patient.")
    if _yes_no(facts.get("eligibility.identity_matches")) is False:
        found.append("The patient the payer returned does not match the one asked.")
    deductible = seen.deductible_remaining_cents
    out_of_pocket = seen.out_of_pocket_remaining_cents
    if deductible is not None and out_of_pocket is not None and deductible > out_of_pocket:
        found.append("The deductible left is more than the out-of-pocket limit left.")
    if seen.coinsurance_percent is not None and not 0 <= seen.coinsurance_percent <= 100:
        found.append("The coinsurance is not a percent from 0 to 100.")
    found.extend(family_conflicts(facts))
    changes = facts.get("eligibility.changes")
    if isinstance(changes, list) and "coverage_ended" in cast(list[Any], changes) and seen.active:
        found.append("The plan is active, but a change since the last answer says it ended.")
    return tuple(dict.fromkeys(found))


def _cents(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def family_conflicts(facts: Mapping[str, object]) -> tuple[str, ...]:
    """Where the individual and family deductibles on one answer disagree (wave 2,
    workstream 15): an amount left above its total, or an individual deductible above the
    family's. A figure not given is never a conflict."""
    found: list[str] = []
    mine_left = _cents(facts.get("eligibility.deductible_remaining_minor"))
    mine_total = _cents(facts.get("eligibility.deductible_total_minor"))
    ours_left = _cents(facts.get("eligibility.family_deductible_remaining_minor"))
    ours_total = _cents(facts.get("eligibility.family_deductible_total_minor"))
    if mine_left is not None and mine_total is not None and mine_left > mine_total:
        found.append("The individual deductible left is more than the individual deductible.")
    if ours_left is not None and ours_total is not None and ours_left > ours_total:
        found.append("The family deductible left is more than the family deductible.")
    if mine_total is not None and ours_total is not None and mine_total > ours_total:
        found.append("The individual deductible is more than the family deductible.")
    return tuple(found)


def conflicts_of(facts: Mapping[str, object]) -> tuple[str, ...]:
    kept = facts.get(BENEFIT_CONFLICTS_FACT)
    if not isinstance(kept, list):
        return ()
    return tuple(str(item) for item in cast(list[Any], kept))


# ---- the wrong patient -------------------------------------------------------------------

PATIENT_FIELDS: tuple[tuple[str, str], ...] = (
    ("patient_first_name", "first name"),
    ("patient_last_name", "last name"),
    ("patient_dob", "date of birth"),
)


@dataclass(frozen=True, slots=True)
class PatientReading:
    """One reading of a patient field, with the document it is on (empty: none known)."""

    name: str
    value: str
    document: str = ""
    page: int = 0


def _same(name: str, a: str, b: str) -> bool:
    if name == "patient_dob":
        first, second = normalise("date", a), normalise("date", b)
        if first and second:
            return first == second
        return re.sub(r"\D", "", a) == re.sub(r"\D", "", b)
    return words(a) == words(b)


def patient_mismatch(
    readings: Iterable[PatientReading], on_file: tuple[str, str, str] | None = None
) -> tuple[str, ...]:
    """The patient fields that differ across the documents of one order (or from the
    patient on file), in plain words. Empty when every reading agrees."""
    by_name: dict[str, list[PatientReading]] = {}
    for reading in readings:
        if reading.value.strip():
            by_name.setdefault(reading.name, []).append(reading)
    found: list[str] = []
    for index, (name, label) in enumerate(PATIENT_FIELDS):
        seen = by_name.get(name, [])
        distinct: list[PatientReading] = []
        for reading in seen:
            if not any(_same(name, reading.value, other.value) for other in distinct):
                distinct.append(reading)
        if len(distinct) > 1:
            where = "; ".join(
                f"{r.document or 'a document'} page {r.page}" if r.page else (r.document or "typed")
                for r in distinct[:3]
            )
            found.append(f"The patient's {label} differs across the documents ({where}).")
        elif (
            distinct
            and on_file is not None
            and on_file[index].strip()
            and not _same(name, distinct[0].value, on_file[index])
        ):
            found.append(
                f"The patient's {label} on the documents differs from the patient on file."
            )
    return tuple(found)


def mismatch_key(problems: Sequence[str]) -> str:
    """A short key for one set of problems, so a person's "same patient" answer holds only
    for what they looked at."""
    return hashlib.sha1("|".join(problems).encode()).hexdigest()[:10]


# ---- before a fax goes to a doctor ---------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FaxLine:
    key: str
    what: str
    why: str


@dataclass(frozen=True, slots=True)
class FaxCheck:
    problems: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.problems


def _digits(text: str) -> str:
    found = re.sub(r"\D", "", text)
    return found[1:] if len(found) == 11 and found.startswith("1") else found


def fax_check(
    lines: Sequence[FaxLine],
    *,
    fax_number: str,
    on_file_fax: str,
    doctor_known: bool,
) -> FaxCheck:
    """What stops a fax to a doctor before it goes: a line with no comment (the exact
    deficiency), and a number that is not the one on file for the doctor. A doctor with no
    fax on file stops nothing here: the fax number check that already runs decides."""
    problems: list[str] = []
    if not lines:
        problems.append("The request has no line: nothing specific would be asked.")
    empty = [line.what or line.key for line in lines if not line.why.strip()]
    if empty:
        problems.append(
            "These lines have no comment saying exactly what is missing: " + ", ".join(empty) + "."
        )
    if doctor_known and on_file_fax and _digits(on_file_fax) != _digits(fax_number):
        problems.append(
            f"The fax number {fax_number} is not the one on file for the doctor ({on_file_fax})."
        )
    return FaxCheck(tuple(problems))


# ---- attempts 1 of 3 ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Attempts:
    done: int
    total: int
    cancelled: bool = False

    @property
    def words(self) -> str:
        if self.done == 0:
            return f"Not sent yet (up to {self.total} attempt{'s' if self.total != 1 else ''})"
        shown = min(self.done, self.total)
        tail = ", the rest cancelled" if self.cancelled else ""
        return f"Attempt {shown} of {self.total}{tail}"

    @property
    def used_up(self) -> bool:
        return self.done >= self.total


def attempts(done: int, reminders: int, *, cancelled: bool = False) -> Attempts:
    """The first send and its reminders, counted as attempts: 2 reminders is 3 attempts."""
    return Attempts(max(done, 0), max(reminders, 0) + 1, cancelled)


@dataclass(frozen=True, slots=True)
class CaseAccuracy:
    """The case page's accuracy panel: nothing here is a score."""

    npi_reason: str = ""
    npi_words: str = ""
    npi_internal: bool = False
    benefit_conflicts: tuple[str, ...] = ()
    benefits_mode: BenefitsMode = "warn"
    patient_problems: tuple[str, ...] = ()
    patient_stop: bool = False
    doctor_attempts: Attempts | None = None
    patient_attempts: tuple[tuple[str, Attempts], ...] = ()
    delivery_holds: tuple[str, ...] = ()
    send_waiting: tuple[SendChannel, ...] = ()
    """Channels whose sends wait for a person at this order's level."""


def with_send(settings: AccuracySettings, channel: SendChannel, on: bool) -> AccuracySettings:
    allowed = settings.send_allowed | {channel} if on else settings.send_allowed - {channel}
    return replace(settings, send_allowed=frozenset(allowed))
