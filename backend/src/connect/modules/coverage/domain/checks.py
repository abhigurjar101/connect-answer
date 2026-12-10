"""An eligibility check: asking a payer, through a provider, whether a person is covered for a
service on a day, and what the payer said.

A check moves through states by the move table below, and every move is kept. Whether an
answer can be used, how sure code is of it, what changed since the last answer and in which
order the person's plans pay are decided here, by code: no model decides any of it.

The member's details sent, the answer and the provider's raw answer hold patient data: they
are sealed where they are stored and never logged. Logs carry ids, the payer's id, status
codes and counts only.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Literal, get_args
from uuid import UUID

from connect.modules.coverage.domain.answer import NormalisedAnswer
from connect.modules.coverage.domain.document import CoverageDocument
from connect.modules.coverage.domain.notes import NoteRule
from connect.modules.coverage.domain.notes import clean_rules as clean_note_rules
from connect.modules.coverage.domain.verdict import (
    DEFAULT_NOTE_KEYWORDS,
    DEFAULT_REQUIRED,
    DEFAULT_SERVICE_TYPE_MAP,
    ConfidenceReason,
    QuestionCode,
    Verdict,
    VerdictRules,
    clean_rules,
)
from connect.platform.common.errors import ConflictError, ValidationError

CheckState = Literal[
    "requested",
    "waiting_for_details",
    "queued",
    "in_progress",
    "complete",
    "payer_error",
    "rejected",
    "needs_person",
    "cancelled",
]
CHECK_STATES: tuple[CheckState, ...] = get_args(CheckState)
OPEN_STATES: frozenset[CheckState] = frozenset(
    {"requested", "waiting_for_details", "queued", "in_progress", "payer_error", "needs_person"}
)
SENDABLE: frozenset[CheckState] = frozenset({"queued", "in_progress", "payer_error"})
"""States the runner moves on by itself: send, poll, or try again."""

MOVES: dict[CheckState, frozenset[CheckState]] = {
    "requested": frozenset({"waiting_for_details", "queued", "needs_person", "cancelled"}),
    "waiting_for_details": frozenset({"queued", "needs_person", "cancelled"}),
    "queued": frozenset(
        {"in_progress", "complete", "payer_error", "rejected", "needs_person", "cancelled"}
    ),
    "in_progress": frozenset({"complete", "payer_error", "rejected", "needs_person", "cancelled"}),
    "payer_error": frozenset(
        {"queued", "in_progress", "complete", "rejected", "needs_person", "cancelled"}
    ),
    "rejected": frozenset({"waiting_for_details", "queued", "needs_person", "cancelled"}),
    "needs_person": frozenset({"queued", "complete", "cancelled"}),
    "complete": frozenset(),
    "cancelled": frozenset(),
}
"""A complete or cancelled check never moves again: a new answer is a new check. A
rejected check moves to `queued` only when its request changed (see `retry_from`)."""

Reason = Literal[
    "asked",
    "batch",
    "intake",
    "before_delivery",
    "before_appointment",
    "monthly_rental",
    "monthly_resupply",
    "policy_changed",
    "stale",
    "other_policy",
]
REASONS: tuple[Reason, ...] = get_args(Reason)

Decision = Literal["", "clear", "unclear", "manual_needed", "manual", "accepted", "not_usable"]
"""`clear`: code may use the answer by itself. `unclear`: a person looks first.
`manual_needed`: the payer cannot be asked through the provider, or kept failing.
`manual`: a person checked another way and recorded it. `accepted` and `not_usable`: a
person resolved an unclear answer."""
DECISIONS: tuple[Decision, ...] = get_args(Decision)
USABLE: frozenset[Decision] = frozenset({"clear", "manual", "accepted"})

ManualHow = Literal["phone", "portal", "fax", "other"]
MANUAL_HOWS: tuple[ManualHow, ...] = get_args(ManualHow)

DEFAULT_SERVICE_TYPES: tuple[str, ...] = ("30", "DM", "12", "18")
"""The plan's general coverage, then durable medical equipment, its purchase and rental."""
_SERVICE_TYPE = re.compile(r"^[A-Z0-9]{1,3}$")
_NOT_ALNUM = re.compile(r"[^A-Z0-9]")
_NPI = re.compile(r"^\d{10}$")

POLL_SECONDS: tuple[int, ...] = (2, 2, 2, 4, 8, 15, 30, 60)
POLL_MIN = timedelta(seconds=2)
POLL_MAX = timedelta(minutes=5)
"""When the provider says when to look again (`etaDate`), it is followed within these."""
MAX_POLLS = 40
"""A check still in progress after this many looks is tried again later as a payer error."""
RETRY_MINUTES: tuple[int, ...] = (1, 5, 15, 60, 240)
MAINTENANCE_MINUTES: tuple[int, ...] = (30, 60, 120, 240, 480)
BUDGET_WAIT = timedelta(minutes=1)
"""How long a check waits when no provider call may be made now."""


# ---- what is sent ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MemberAsk:
    """The person's details sent to the payer. Sealed."""

    member_id: str = ""
    first_name: str = ""
    last_name: str = ""
    birth_date: str = ""
    gender: str = ""
    group_number: str = ""
    subscriber_member_id: str = ""
    subscriber_first_name: str = ""
    subscriber_last_name: str = ""
    subscriber_birth_date: str = ""
    subscriber_relationship: str = ""

    def fields(self) -> dict[str, str]:
        return {
            name: " ".join(str(getattr(self, name)).split())
            for name in MemberAsk.__dataclass_fields__
            if str(getattr(self, name)).strip()
        }


def identifier_key(text: str) -> str:
    return _NOT_ALNUM.sub("", text.upper())


def clean_service_types(values: Sequence[str]) -> tuple[str, ...]:
    found = tuple(dict.fromkeys(v.strip().upper() for v in values if v.strip()))
    if not found:
        return DEFAULT_SERVICE_TYPES
    if len(found) > 10 or not all(_SERVICE_TYPE.match(v) for v in found):
        raise ValidationError("service types are X12 codes such as 12, 18 or 30, at most 10")
    return found


def check_material(
    source_payer_id: str, member_id: str, service_types: Sequence[str], service_date: date
) -> str:
    """What makes two checks the same: the member, the payer, the service types and the day
    of service. Kept only as a keyed fingerprint."""
    return "|".join(
        (
            source_payer_id.strip().upper(),
            identifier_key(member_id),
            ",".join(sorted(service_types)),
            service_date.isoformat(),
        )
    )


def member_material(source_payer_id: str, member_id: str) -> str:
    """The member at a payer, whatever the day: how the previous answer is found."""
    return f"{source_payer_id.strip().upper()}|{identifier_key(member_id)}"


# ---- the payer's requirements ------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Requirement:
    name: str
    required: bool = False
    label: str = ""
    pattern: str = ""
    max_length: int = 0
    values: tuple[str, ...] = ()
    known: bool = True


@dataclass(frozen=True, slots=True)
class Requirements:
    payer_id: str
    fields: tuple[Requirement, ...]
    alternatives: tuple[tuple[str, ...], ...] = ()
    service_types: tuple[str, ...] = ()
    from_provider: bool = False
    """False when the provider gave no rules for the payer and the defaults apply."""


DEFAULT_REQUIREMENTS: tuple[Requirement, ...] = (
    Requirement("member_id", True, "Member ID"),
    Requirement("first_name", True, "Patient first name"),
    Requirement("last_name", True, "Patient last name"),
    Requirement("birth_date", True, "Patient date of birth"),
    Requirement("provider_npi", True, "Provider NPI"),
)
LABELS: dict[str, str] = {
    "member_id": "Member ID",
    "first_name": "Patient first name",
    "last_name": "Patient last name",
    "birth_date": "Patient date of birth",
    "gender": "Patient gender",
    "group_number": "Group number",
    "provider_npi": "Provider NPI",
    "provider_name": "Provider name",
    "service_date": "Date of service",
    "subscriber_member_id": "Subscriber member ID",
    "subscriber_first_name": "Subscriber first name",
    "subscriber_last_name": "Subscriber last name",
    "subscriber_birth_date": "Subscriber date of birth",
    "subscriber_relationship": "Relationship to the subscriber",
}

MissingWhy = Literal["missing", "invalid", "too_long", "not_allowed", "unsupported"]


@dataclass(frozen=True, slots=True)
class Missing:
    """One thing wrong with a request before it is sent: which field and why."""

    field: str
    label: str
    why: MissingWhy

    def words(self) -> str:
        return {
            "missing": f"{self.label} is missing",
            "invalid": f"{self.label} is not in the form the payer takes",
            "too_long": f"{self.label} is longer than the payer takes",
            "not_allowed": f"{self.label} is not a value the payer takes",
            "unsupported": f"the payer needs {self.label}, which Connect Answer cannot send yet",
        }[self.why]


def default_requirements(payer_id: str) -> Requirements:
    return Requirements(payer_id=payer_id, fields=DEFAULT_REQUIREMENTS)


def validate_request(
    fields: Mapping[str, str], service_types: Sequence[str], rules: Requirements
) -> tuple[Missing, ...]:
    """Exactly what is missing or wrong, by the payer's rules, so a request that would be
    rejected is never sent. A required field Connect Answer cannot send is `unsupported`:
    a person checks another way."""
    found: list[Missing] = []
    for rule in rules.fields:
        label = rule.label or LABELS.get(rule.name, rule.name)
        value = fields.get(rule.name, "").strip()
        if not value:
            if rule.required:
                found.append(Missing(rule.name, label, "missing" if rule.known else "unsupported"))
            continue
        if rule.max_length and len(value) > rule.max_length:
            found.append(Missing(rule.name, label, "too_long"))
        elif rule.pattern:
            try:
                if not re.fullmatch(rule.pattern, value):
                    found.append(Missing(rule.name, label, "invalid"))
            except re.error:
                pass
        elif rule.values and value not in rule.values:
            found.append(Missing(rule.name, label, "not_allowed"))
    if rules.alternatives and not any(
        all(fields.get(name, "").strip() for name in combo) for combo in rules.alternatives
    ):
        smallest = min(
            rules.alternatives,
            key=lambda combo: sum(1 for name in combo if not fields.get(name, "").strip()),
        )
        listed = {m.field for m in found}
        found += [
            Missing(name, LABELS.get(name, name), "missing")
            for name in smallest
            if not fields.get(name, "").strip() and name not in listed
        ]
    npi = fields.get("provider_npi", "").strip()
    if npi and not _NPI.match(npi) and "provider_npi" not in {m.field for m in found}:
        found.append(Missing("provider_npi", LABELS["provider_npi"], "invalid"))
    if rules.service_types:
        for code in service_types:
            if code not in rules.service_types:
                found.append(Missing("service_type", f"Service type {code}", "not_allowed"))
    return tuple(found)


# ---- the check ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Difference:
    """What changed since the last answer for the same member at the same payer."""

    code: Literal[
        "coverage_ended",
        "coverage_started",
        "plan_changed",
        "deductible_reset",
        "authorization_now_required",
    ]
    before: str
    after: str


@dataclass(frozen=True, slots=True)
class PlanOrder:
    position: int
    payer: str
    payer_id: str = ""
    why: str = ""


@dataclass(frozen=True, slots=True)
class LinePick:
    """The payer's line a person picked by hand for an order line, when the payer's lines
    differed only by notes and none clearly fitted. A new pick for the same line replaces it
    on the check; every pick stays in the check's history."""

    line_key: str
    where: str
    """The picked line's place in the payer's answer: one of the line's candidates."""
    by: UUID
    at: datetime


def current_picks(picks: Sequence[LinePick]) -> dict[str, str]:
    """Line key -> the place of the line picked last for it."""
    return {pick.line_key: pick.where for pick in sorted(picks, key=lambda p: p.at)}


@dataclass(frozen=True, slots=True)
class Proposal:
    """The order in which the person's plans would pay, proposed by code. Only a person
    confirms it; code never reorders policies."""

    order: tuple[PlanOrder, ...]
    confirmed_order: tuple[str, ...] = ()
    confirmed_by: UUID | None = None
    confirmed_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ManualCheck:
    """A person checked another way (phone, portal) and recorded what the payer said."""

    by: UUID
    at: datetime
    how: ManualHow
    checked_on: date
    spoke_to: str = ""
    reference: str = ""
    note: str = ""


@dataclass(frozen=True, slots=True)
class Check:
    id: UUID
    tenant_id: UUID
    state: CheckState
    payer_id: str
    """The client's payer (`coverage_payers`)."""
    source_payer_id: str
    """The provider's id for the payer."""
    source: str
    """The provider asked (`availity`, `fake`)."""
    service_types: tuple[str, ...]
    service_date: date
    requested_at: datetime
    updated_at: datetime
    member: MemberAsk = field(default_factory=MemberAsk)
    provider_npi: str = ""
    provider_name: str = ""
    contact_id: UUID | None = None
    policy_id: UUID | None = None
    order_id: UUID | None = None
    branch_id: UUID | None = None
    batch_id: UUID | None = None
    asked_for_type: str = ""
    asked_for_id: UUID | None = None
    """The record the check was made for, as (type, id) with no key: an Intake case is
    (`intake_case`, its id)."""
    reason: Reason = "asked"
    requested_by: UUID | None = None
    forced: bool = False
    attempts: int = 0
    polls: int = 0
    next_try_at: datetime | None = None
    reference: str = ""
    status_code: str = ""
    missing: tuple[Missing, ...] = ()
    problems: tuple[str, ...] = ()
    """What the provider said was wrong, as `field:code`."""
    answer: NormalisedAnswer | None = None
    raw: str = ""
    result_id: UUID | None = None
    confidence: int | None = None
    reasons: tuple[ConfidenceReason, ...] = ()
    decision: Decision = ""
    work_item_id: UUID | None = None
    manual: ManualCheck | None = None
    previous_check_id: UUID | None = None
    differences: tuple[Difference, ...] = ()
    proposal: Proposal | None = None
    share_estimate_id: UUID | None = None
    simulated: bool = False
    completed_at: datetime | None = None
    calls: int = 0
    """Provider calls made for this check, sign-in and polling included."""
    document: CoverageDocument | None = None
    """The payer's whole answer in neutral terms. Sealed."""
    verdict: Verdict | None = None
    """The business answers code read from it. Sealed."""
    provider_expires_at: datetime | None = None
    """When the provider drops its copy of the answer: a poll after it asks anew. Our own
    answer is kept regardless."""
    note: str = ""
    """A plain-words note on the check's last step. Never patient data."""
    line_picks: tuple[LinePick, ...] = ()
    """The payer's lines a person picked by hand, oldest first."""

    @property
    def open(self) -> bool:
        return self.state in OPEN_STATES

    @property
    def usable(self) -> bool:
        return self.state == "complete" and self.decision in USABLE


@dataclass(frozen=True, slots=True)
class CheckMove:
    id: UUID
    tenant_id: UUID
    check_id: UUID
    at: datetime
    to_state: CheckState
    from_state: CheckState | None = None
    by: UUID | None = None
    why: str = ""


def may_move(before: CheckState, after: CheckState) -> bool:
    return after in MOVES[before]


def moved(check: Check, to: CheckState, at: datetime) -> Check:
    if check.state == to:
        return replace(check, updated_at=at)
    if not may_move(check.state, to):
        raise ConflictError(f"a check that is {words_of(check.state)} cannot be {words_of(to)}")
    return replace(check, state=to, updated_at=at)


def words_of(state: CheckState) -> str:
    return state.replace("_", " ")


def next_poll(polls: int, eta: datetime | None = None, now: datetime | None = None) -> timedelta:
    """When to look again: when the provider said (within two seconds and five minutes),
    else every couple of seconds, then less often."""
    if eta is not None and now is not None:
        return min(max(eta - now, POLL_MIN), POLL_MAX)
    return timedelta(seconds=POLL_SECONDS[min(polls, len(POLL_SECONDS) - 1)])


def next_retry(attempts: int, *, maintenance: bool) -> timedelta:
    steps = MAINTENANCE_MINUTES if maintenance else RETRY_MINUTES
    return timedelta(minutes=steps[min(max(attempts - 1, 0), len(steps) - 1)])


# ---- the organization's settings ---------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EligibilitySettings:
    tenant_id: UUID
    threshold: int = 90
    """The confidence (0 to 100) at or above which an answer is used by itself."""
    freshness_hours: int = 24
    """A stored answer this young is reused instead of asking again."""
    daily_cap: int = 300
    """Provider calls the organization may use in a day; more wait for the next day."""
    days_before: int = 2
    """Days before a delivery or appointment to check again. 0: not checked."""
    monthly: bool = True
    """Check active rentals and resupply enrolments at the start of each month."""
    on_policy_change: bool = True
    check_other_policy: bool = False
    """When another plan is found and the person has that policy, check it too."""
    service_types: tuple[str, ...] = DEFAULT_SERVICE_TYPES
    max_attempts: int = 5
    """Tries for communication errors and payer maintenance before a person checks."""
    required_questions: tuple[QuestionCode, ...] = DEFAULT_REQUIRED
    """Questions that must be known for an answer to be used by itself."""
    service_type_map: tuple[tuple[str, tuple[str, ...]], ...] = DEFAULT_SERVICE_TYPE_MAP
    """Which service types an order's items ask for (see `verdict.DEFAULT_SERVICE_TYPE_MAP`)."""
    note_keywords: tuple[tuple[str, tuple[str, ...]], ...] = DEFAULT_NOTE_KEYWORDS
    """Words in a payer's note that name an item category."""
    code_categories: tuple[tuple[str, str], ...] = ()
    """The organization's own product codes (or prefixes ending in *) by category."""
    note_rules: tuple[NoteRule, ...] = ()
    """The organization's own note patterns, beside the defaults."""
    submitter_id: str = ""
    """The submitter id a payer may ask for, when it asks."""
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    def rules(self) -> VerdictRules:
        return VerdictRules(
            required=self.required_questions,
            service_type_map=self.service_type_map,
            note_keywords=self.note_keywords,
            code_categories=self.code_categories,
            note_rules=self.note_rules,
        )


def clean_settings(found: EligibilitySettings) -> EligibilitySettings:
    def between(value: int, low: int, high: int, what: str) -> int:
        if not low <= value <= high:
            raise ValidationError(f"{what} is between {low} and {high}")
        return value

    rules = clean_rules(found.rules())
    submitter = found.submitter_id.strip()
    if len(submitter) > 80 or (submitter and not re.fullmatch(r"[A-Za-z0-9_.-]+", submitter)):
        raise ValidationError("the submitter id is letters and digits, at most 80")
    return replace(
        found,
        required_questions=rules.required,
        service_type_map=rules.service_type_map,
        note_keywords=rules.note_keywords,
        code_categories=rules.code_categories,
        note_rules=clean_note_rules(found.note_rules),
        submitter_id=submitter,
        threshold=between(found.threshold, 0, 100, "the confidence needed"),
        freshness_hours=between(found.freshness_hours, 1, 720, "the hours an answer stays fresh"),
        daily_cap=between(found.daily_cap, 1, 100000, "the daily provider calls"),
        days_before=between(found.days_before, 0, 30, "the days before a delivery"),
        max_attempts=between(found.max_attempts, 1, 10, "the tries before a person checks"),
        service_types=clean_service_types(found.service_types),
    )


# ---- the decision ------------------------------------------------------------------------


def decide(answer: NormalisedAnswer, verdict: Verdict | None, threshold: int) -> Decision:
    """Clear only when coverage is active on the day, the confidence reaches the threshold,
    and no question the organization requires is unknown."""
    if answer.coverage != "active" or verdict is None or verdict.score is None:
        return "unclear"
    if verdict.required_unknown():
        return "unclear"
    return "clear" if verdict.score >= threshold else "unclear"


def what_to_check(reasons: Sequence[ConfidenceReason]) -> list[str]:
    return [reason.words for reason in reasons if not reason.passed]


# ---- what changed, and who pays first ----------------------------------------------------


def differences(before: NormalisedAnswer, after: NormalisedAnswer) -> tuple[Difference, ...]:
    found: list[Difference] = []
    if before.coverage == "active" and after.coverage == "inactive":
        found.append(Difference("coverage_ended", "active", "inactive"))
    if before.coverage == "inactive" and after.coverage == "active":
        found.append(Difference("coverage_started", "inactive", "active"))
    plan_before = " ".join(
        x.value for x in (before.plan_name, before.group_number) if x is not None
    )
    plan_after = " ".join(x.value for x in (after.plan_name, after.group_number) if x is not None)
    if plan_before and plan_after and plan_before.casefold() != plan_after.casefold():
        found.append(Difference("plan_changed", plan_before, plan_after))
    left_before = before.remaining_cents("deductible")
    left_after = after.remaining_cents("deductible")
    if left_before is not None and left_after is not None and left_after > left_before:
        found.append(Difference("deductible_reset", str(left_before), str(left_after)))
    was = before.authorization_required.value if before.authorization_required else False
    now_required = after.authorization_required.value if after.authorization_required else False
    if now_required and not was:
        found.append(Difference("authorization_now_required", "no", "yes"))
    return tuple(found)


def propose_order(verdict: Verdict | None) -> Proposal | None:
    """When another payer may come first: the order code proposes, for a person to confirm."""
    if verdict is None:
        return None
    payer = verdict.answer("payer")
    if len(verdict.payer_order) <= 1 and (payer is None or payer.certainty == "yes"):
        return None
    return Proposal(
        order=tuple(
            PlanOrder(step.position, step.payer, step.payer_id, step.why)
            for step in verdict.payer_order
        )
    )
