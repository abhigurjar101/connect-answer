"""An order case: one patient's order from one fax, and everything that happens to it."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from connect.modules.intake.domain.confidence import (
    LABEL,
    LEVELS,
    Calibration,
    Confidence,
    OrderConfidence,
    StepConfidence,
    lowest,
)
from connect.modules.intake.domain.configured_checks import ConfiguredRun
from connect.modules.intake.domain.doctor_request import RequestEdits
from connect.modules.intake.domain.drafts import IndexDraft
from connect.modules.intake.domain.endpoint import EndpointRun
from connect.modules.intake.domain.fields import BY_NAME
from connect.modules.intake.domain.order_checks import ChecksRun, SameSimilarResult
from connect.modules.intake.domain.orders import Document, DocumentKind, FaxKind
from connect.modules.intake.domain.rules import AppliedTree, Coverage, RequirementKind
from connect.modules.intake.domain.workflow import (
    OWNER,
    STAGE_LABEL,
    CaseState,
    NeedsReason,
    Stage,
    SubEmployee,
)

FaxSource = Literal["email", "upload", "fax", "parachute", "typed"]
"""`email`: a fax mailbox; `upload`: added by hand; `fax`: a fax vendor (eFax, Faxage);
`parachute`: an order pulled from Parachute Health; `typed`: fields a person typed in, with
no source document (its file is a one-line note)."""
FaxState = Literal["received", "sorted", "failed", "rejected", "merged", "copy"]
"""`copy`: set aside because it looks like a copy of an earlier fax (`copy_of`). It waits
for a person to say it is not one; it is never dropped."""


@dataclass(frozen=True, slots=True)
class Fax:
    id: UUID
    tenant_id: UUID
    source: FaxSource
    sender: str
    file_key: str
    content_type: str
    received_at: datetime
    state: FaxState = "received"
    page_count: int = 0
    problem: str = ""
    priority: str = ""
    tag: str = ""
    comment: str = ""
    assigned_to: UUID | None = None
    reject_reason: str = ""
    version: int = 1
    """The version of the file the fax uses now. Page edits add versions."""
    split_from: UUID | None = None
    """The fax these pages were split from."""
    merged_into: UUID | None = None
    """For a fax whose pages were added to another: that fax."""
    size_bytes: int | None = None
    """The size of the file as it arrived, when known. The file itself is a document of the
    shared `documents` module since wave 1, step 7, with the fax's own id."""
    sha256: str = ""
    subject: str = ""
    """The subject of the email the fax came in, when it came by email. Sealed where kept:
    a cover note may name a patient."""
    cover_note: str = ""
    """The text of that email's body, read as the fax's cover note. Sealed where kept."""
    first_pages: str = ""
    """A fingerprint of the words on the first pages (`inbox.first_pages_print`), for
    finding a near copy. Empty until the fax is read."""
    copy_of: UUID | None = None
    """The earlier fax this one looked like a copy of, when it was set aside as one."""
    copy_cleared: bool = False
    """A person said this fax is not a copy: it is not checked for one again."""


ValueSource = Literal["ai", "person"]


@dataclass(frozen=True, slots=True)
class ReadValue:
    """A value on a case, with where it came from on the fax and how sure code is of it."""

    name: str
    value: str
    raw: str
    source: ValueSource
    page: int = 0
    quote: str = ""
    box: tuple[float, float, float, float] | None = None
    confidence: Confidence = "confirmed"
    why: str = ""
    """The reason for the confidence, in plain words."""
    ocr: float | None = None
    """The document reader's score for the line the value is on, when it gave one."""
    was: Confidence | None = None
    """For a value a person set: the level the AI's reading had before. None when the AI
    had nothing for this field."""
    changed: bool = False
    """True when the person's value is not what the AI read."""
    fax_id: UUID | None = None
    """The fax `page` is on, when it is not the case's own fax: a value filed on the order
    from a later fax. None for the case's own fax."""


AttemptResult = Literal["active", "not_found", "inactive", "no_answer", "error"]

ATTEMPT_LABEL: dict[AttemptResult, str] = {
    "active": "Coverage active",
    "not_found": "Subscriber not found",
    "inactive": "Coverage inactive",
    "no_answer": "Payer did not answer",
    "error": "Error",
}


@dataclass(frozen=True, slots=True)
class EligibilityAttempt:
    """One payer tried for the patient's coverage, and what came back."""

    payer_id: str
    payer_name: str
    score: float
    """How close the payer's name is to the one on the fax, 0 to 1. 1 for a payer a
    person chose."""
    result: AttemptResult
    reasons: str = ""
    """What the match rests on, such as "Name + state + member ID prefix XQB". Empty for
    a payer a person chose, and for tries kept before the reasons were."""


AHEAD_VALID = timedelta(days=30)
"""A check run while waiting for documents is used for this long, then run again."""


@dataclass(frozen=True, slots=True)
class AheadCheck:
    """A check run while the order waited for the doctor, before its own stage."""

    stage: Stage
    at: datetime
    ok: bool
    """False when the check found something a person must look at."""
    detail: str = ""
    payer_id: str | None = None
    """The payer the check was run for. None on a check kept before this was recorded."""
    member_id: str | None = None
    """The member ID the check was run for. None on a check kept before this was recorded."""

    def for_same(self, payer_id: str, member_id: str) -> bool:
        """Whether the check was run for this payer and member. A check kept before they
        were recorded counts, as it did then."""
        same_payer = self.payer_id is None or self.payer_id == payer_id
        same_member = self.member_id is None or self.member_id == member_id
        return same_payer and same_member


def requirement_id(kind: str, key: str) -> str:
    """One requirement, the same for every product that asks for it: `kind:key`."""
    return f"{kind}:{key}"


@dataclass(frozen=True, slots=True)
class RuleCheck:
    """One requirement as Intake judged it at the last qualification, before any mark a
    person made."""

    kind: RequirementKind
    key: str
    label: str
    hcpcs: tuple[str, ...]
    """The products that ask for it."""
    passed: bool
    result: str = ""
    """pass, fail or needs_review. Empty on a check kept before there were three results:
    then `passed` says pass or fail."""
    why: str = ""
    """For a typed criterion: what the value was compared with, or the question a person
    answers. Empty for a check of presence."""
    counts: bool = True
    """False when the order does not need it although it is not met: an "any of these"
    block it is in is met another way. True on a check kept before blocks."""

    @property
    def id(self) -> str:
        return requirement_id(self.kind, self.key)

    @property
    def outcome(self) -> str:
        """pass, fail or needs_review."""
        if self.result in ("pass", "fail", "needs_review"):
            return self.result
        return "pass" if self.passed else "fail"


@dataclass(frozen=True, slots=True)
class RuleMark:
    """A person marked a requirement as met or not met. Intake never overwrites it."""

    requirement: str
    """`requirement_id` of the requirement."""
    passed: bool
    note: str
    """Why, in a few words. Required."""
    by: UUID
    at: datetime


@dataclass(frozen=True, slots=True)
class PageClass:
    """A person said what document a page is. The sorter never changes it."""

    page: int
    kind: DocumentKind
    by: UUID
    at: datetime


@dataclass(frozen=True, slots=True)
class Case:
    id: UUID
    tenant_id: UUID
    fax_id: UUID
    number: str
    part: int
    """Which patient on the fax this case is for, starting at 1."""
    kind: FaxKind
    documents: tuple[Document, ...]
    stage: Stage
    state: CaseState
    created_at: datetime
    updated_at: datetime
    reason: NeedsReason | None = None
    detail: str = ""
    values: tuple[ReadValue, ...] = ()
    patient_id: UUID | None = None
    order_id: UUID | None = None
    filed_on: UUID | None = None
    """The order this fax was filed on, when it was for an order already open."""
    payer_id: str = ""
    coverage: Coverage | None = None
    share_cents: int | None = None
    wait_until: datetime | None = None
    waiting_for: str = ""
    attempts: int = 0
    retries: int = 0
    """Failed tries of the current step against an outside system."""
    """Requests or reminders sent in the current stage."""
    reference: str = ""
    """The outside reference of the current stage: a fax id, a submission id."""
    marks: frozenset[str] = frozenset()
    """Things a person settled, so the case does not ask twice."""
    missing: tuple[str, ...] = ()
    """What the doctor was asked for."""
    shadow: bool = False
    """True when the case stopped because its sub-employee is in shadow."""
    assigned_to: UUID | None = None
    """The person who took this order, if anyone."""
    steps: tuple[StepConfidence, ...] = ()
    """How sure each finished stage was, in the order they finished."""
    eligibility_tries: tuple[EligibilityAttempt, ...] = ()
    """The payers tried at the last eligibility check, best match first."""
    ahead: tuple[AheadCheck, ...] = ()
    """Checks run while the order waited for documents."""
    checks: tuple[RuleCheck, ...] = ()
    """Each requirement as Intake judged it at the last qualification."""
    rule_trees: tuple[AppliedTree, ...] = ()
    """Each rule set's blocks per product at the last qualification, with the version
    used. Empty on a case qualified before blocks: its checks are one list."""
    rule_marks: tuple[RuleMark, ...] = ()
    """Requirements a person marked as met or not met."""
    classified: tuple[PageClass, ...] = ()
    """Pages a person classified by hand."""
    form_reference: str = ""
    """The reference on the order status form sent to the doctor. Opaque and random: it
    says nothing about the patient or the order. Empty until the first form."""
    process_id: UUID | None = None
    """The client's process the case followed when it last moved: an approved rule set of
    the kind `process`. None for the built-in process."""
    process_version: int = 0
    process_name: str = ""
    entered: str = ""
    """The stage whose entry was last handled (custom steps before it, rules on entering
    it). A stage different from `stage` is handled before the step runs."""
    step_since: datetime | None = None
    """When the case entered its current stage. None on a case from before it was kept."""
    custom_step: str = ""
    """The key of the client's custom step the case waits at, within its stage."""
    priority: str = ""
    """low, normal, high or urgent, when a client's process set one."""
    assigned_role: str = ""
    """The role a client's process assigned the order to, when it did."""
    board: str = ""
    """The board status a client's process moved the order to, when it did."""
    eligibility_facts: Mapping[str, object] = field(default_factory=dict[str, object])
    """Coverage's named facts of the eligibility check the case used. Sealed where kept."""
    doctor_request: RequestEdits = field(default_factory=RequestEdits)
    """What a person changed on the request to the doctor: documents added or removed, the
    cover note, a skip with its reason. Sealed with the rest of the case."""
    checks_run: ChecksRun | None = None
    """The last run of qualification and the Rx checks: the matrix, the rule set versions
    and the Rx checklist. None before the first run since they were kept."""
    same_similar_check: SameSimilarResult | None = None
    """The last Same or Similar check, with its source, time, codes and look-back."""
    index_draft: IndexDraft | None = None
    configured_checks: ConfiguredRun | None = None
    """GF11: the last run of the Configured checks stage, with what each configured check
    said. None when the stage never ran on the case (it is off by default). Sealed."""
    endpoint: EndpointRun | None = None
    """GF15: where the AI's part stopped and the person's task after it. None when the
    organization's endpoint was off when the case finished (every case before GF15)."""
    """A person's partly confirmed fields for a "Needs you" item ("Save draft"). Sealed."""

    @property
    def owner(self) -> SubEmployee:
        return OWNER[self.stage]

    def mark(self, requirement: str) -> RuleMark | None:
        return next((m for m in self.rule_marks if m.requirement == requirement), None)

    @property
    def marked(self) -> dict[str, bool]:
        """What a person decided, by requirement id."""
        return {mark.requirement: mark.passed for mark in self.rule_marks}

    def checked_ahead(self, stage: Stage, now: datetime) -> AheadCheck | None:
        """The check run ahead for this stage, while it is recent enough to use and was run
        for the payer and member the order has now."""
        found = next((check for check in self.ahead if check.stage == stage), None)
        if found is None or now - found.at > AHEAD_VALID:
            return None
        if not found.for_same(self.payer_id, self.value("member_id")):
            return None
        return found

    def ahead_check(self, stage: Stage, at: datetime, ok: bool, detail: str = "") -> AheadCheck:
        """A check run ahead now, for the payer and member the order has now."""
        return AheadCheck(stage, at, ok, detail, self.payer_id, self.value("member_id"))

    def with_ahead(self, check: AheadCheck) -> Case:
        kept = tuple(item for item in self.ahead if item.stage != check.stage)
        return replace(self, ahead=(*kept, check))

    def value(self, name: str) -> str:
        return next((item.value for item in self.values if item.name == name), "")

    def written(self, name: str) -> str:
        """The value as it is written on the fax, for showing to a person."""
        return next((item.raw or item.value for item in self.values if item.name == name), "")

    def all(self, name: str) -> tuple[str, ...]:
        return tuple(item.value for item in self.values if item.name == name)

    @property
    def field_names(self) -> frozenset[str]:
        return frozenset(item.name for item in self.values)

    def level(self, name: str) -> Confidence | None:
        """The confidence of a field: the weakest of its values. None when it was not read."""
        return lowest(item.confidence for item in self.values if item.name == name)

    def step(self, stage: Stage) -> StepConfidence | None:
        return next((step for step in self.steps if step.stage == stage), None)

    def rated(self, stage: Stage, level: Confidence, reason: str) -> Case:
        """This case with the confidence of a stage recorded. A stage run again replaces
        what it said before."""
        kept = tuple(step for step in self.steps if step.stage != stage)
        return replace(self, steps=(*kept, StepConfidence(stage, level, reason)))


def _label(name: str) -> str:
    spec = BY_NAME.get(name)
    return spec.label if spec else name.removeprefix("finding:")


def fields_level(
    case: Case, names: Iterable[str], what: str, made: str = "was made from"
) -> tuple[Confidence, str]:
    """The confidence of a decision built from these fields: the weakest of them.

    `what` names the decision at the start of the reason, such as "The new patient", and
    `made` says how it used the fields."""
    levels: dict[str, Confidence] = {}
    for name in names:
        level = case.level(name)
        if level is not None:
            levels[name] = level
    weakest = lowest(levels.values())
    if weakest is None:
        return "high", f"{what} uses no field read from the fax."
    if weakest == "confirmed":
        return "confirmed", f"{what} {made} fields a person confirmed."
    if weakest == "high":
        return "high", f"{what} {made} fields read twice or confirmed by a person."
    weak = sorted(_label(name) for name, level in levels.items() if level == weakest)
    return weakest, (
        f"{what} {made} a field at {LABEL[weakest].lower()} confidence: {', '.join(weak)}."
    )


def field_levels(case: Case) -> dict[str, Confidence]:
    """Each field on the case and its confidence: the weakest of its values."""
    found: dict[str, Confidence] = {}
    for item in case.values:
        before = found.get(item.name)
        if before is None:
            found[item.name] = item.confidence
        else:
            found[item.name] = lowest((before, item.confidence)) or before
    return found


def read_level(case: Case) -> tuple[Confidence, str]:
    """The confidence of the reading as a whole: high when every field is high or
    confirmed, otherwise the weakest field, named."""
    levels = field_levels(case)
    weakest = lowest(levels.values())
    if weakest is None:
        return "high", "No field was read."
    if weakest in ("high", "confirmed"):
        return "high", "Every field was read twice and agrees, or a person confirmed it."
    weak = sorted(_label(name) for name, level in levels.items() if level == weakest)
    count = len(weak)
    return weakest, (
        f"{count} field{'s' if count != 1 else ''} at {LABEL[weakest].lower()} confidence: "
        f"{', '.join(weak)}."
    )


def overall(case: Case) -> OrderConfidence:
    """The order's confidence: the weakest of its critical fields and its recorded steps.
    A person's confirmation counts as the strongest."""
    levels = field_levels(case)
    counts: dict[Confidence, int] = dict.fromkeys(LEVELS, 0)
    for level in levels.values():
        counts[level] += 1
    parts: list[tuple[Confidence, str]] = [
        (level, f"{_label(name)} is at {LABEL[level].lower()} confidence.")
        for name, level in levels.items()
        if name in BY_NAME and BY_NAME[name].critical
    ]
    parts.extend((step.level, f"{STAGE_LABEL[step.stage]}: {step.reason}") for step in case.steps)
    weakest = lowest(level for level, _why in parts)
    if weakest is None:
        weakest, reason = "low", "Nothing has been checked yet."
    elif weakest == "confirmed":
        reason = "A person confirmed every critical field and every step."
    elif weakest == "high":
        reason = "Every critical field and every step is high or confirmed."
    else:
        weak = [why for level, why in parts if level == weakest]
        reason = weak[0] + (f" And {len(weak) - 1} more." if len(weak) > 1 else "")
    return OrderConfidence(
        weakest,
        reason,
        high=counts["high"],
        medium=counts["medium"],
        low=counts["low"],
        confirmed=counts["confirmed"],
    )


CALIBRATED: tuple[Confidence, ...] = ("high", "medium", "low")
"""The levels the AI gives, in the order the calibration shows them."""


@dataclass(frozen=True, slots=True)
class FieldTally:
    """What one order adds to the Numbers page: for each level the AI gave (high, medium,
    low) how many of its fields got it and how many a person changed, and how many fields
    a person set or confirmed. Kept in a plain column beside the sealed values (t_0061),
    so the numbers are added up by the database without opening any order."""

    fields: tuple[int, int, int] = (0, 0, 0)
    changed: tuple[int, int, int] = (0, 0, 0)
    person: int = 0


def field_tally(case: Case) -> FieldTally:
    """A field a person set counts at the level the AI had given it, when the AI had read
    it; a field read more than once counts once, at its weakest level."""
    seen: dict[str, tuple[Confidence, bool]] = {}
    for item in case.values:
        level = item.was if item.source == "person" else item.confidence
        if level is None or level == "confirmed":
            continue
        before = seen.get(item.name)
        if before is None:
            seen[item.name] = (level, item.changed)
        else:
            seen[item.name] = (lowest((before[0], level)) or level, before[1] or item.changed)
    fields = [0, 0, 0]
    changed = [0, 0, 0]
    for level, was_changed in seen.values():
        at = CALIBRATED.index(level)
        fields[at] += 1
        changed[at] += int(was_changed)
    return FieldTally(
        (fields[0], fields[1], fields[2]),
        (changed[0], changed[1], changed[2]),
        len({value.name for value in case.values if value.source == "person"}),
    )


def calibration(cases: Iterable[Case]) -> tuple[Calibration, ...]:
    """For each level the AI gives, how many fields got it and how many a person changed.

    A field a person set counts at the level the AI had given it, when the AI had read it.
    """
    return calibration_of(field_tally(case) for case in cases)


def calibration_of(tallies: Iterable[FieldTally]) -> tuple[Calibration, ...]:
    """The calibration from each order's tally, as `calibration` gives it from the orders."""
    fields: dict[Confidence, int] = {"high": 0, "medium": 0, "low": 0}
    changed: dict[Confidence, int] = {"high": 0, "medium": 0, "low": 0}
    for tally in tallies:
        for at, level in enumerate(CALIBRATED):
            fields[level] += tally.fields[at]
            changed[level] += tally.changed[at]
    total = sum(fields.values())
    return tuple(
        Calibration(
            level=level,
            fields=fields[level],
            share_percent=round(100 * fields[level] / total) if total else 0,
            changed=changed[level],
            changed_percent=round(100 * changed[level] / fields[level]) if fields[level] else None,
        )
        for level in ("high", "medium", "low")
    )


ItemState = Literal["open", "resolved", "withdrawn"]


@dataclass(frozen=True, slots=True)
class Choice:
    key: str
    label: str
    confidence: Confidence | None = None
    """For a field to confirm: how sure the readings were of it."""
    why: str = ""
    seen: tuple[str, ...] = ()
    """For a field to confirm: the values the readings gave, normalised."""


@dataclass(frozen=True, slots=True)
class NeedsYou:
    """One thing waiting on a person."""

    id: UUID
    tenant_id: UUID
    case_id: UUID
    reason: NeedsReason
    sub: SubEmployee
    stage: Stage
    detail: str
    choices: tuple[Choice, ...]
    created_at: datetime
    state: ItemState = "open"
    assigned_to: UUID | None = None
    resolved_at: datetime | None = None
    resolved_by: UUID | None = None
    resolution: str = ""
    assigned_role: str = ""
    """A role anyone holding may act for (GF15: the endpoint task's owner role)."""
    due_at: datetime | None = None
    """When a person should have acted (GF15: the endpoint task's due time)."""


@dataclass(frozen=True, slots=True)
class Resolution:
    """What a person decided on a "Needs you" item."""

    action: str
    values: Mapping[str, str] = field(default_factory=dict[str, str])
    note: str = ""


ActivityKind = Literal["done", "flag", "info", "shadow", "process"]
"""`process`: a line a client's own process caused, naming the rule and the version."""


@dataclass(frozen=True, slots=True)
class Activity:
    """One line of the live activity list. It carries no patient detail."""

    id: UUID
    tenant_id: UUID
    case_id: UUID | None
    at: datetime
    sub: SubEmployee
    kind: ActivityKind
    text: str


ActionState = Literal["started", "confirmed", "failed"]


@dataclass(frozen=True, slots=True)
class OutsideAction:
    """A write to a system outside Connect Answer. The key makes a repeat harmless."""

    key: str
    tenant_id: UUID
    case_id: UUID
    kind: str
    state: ActionState
    started_at: datetime
    reference: str = ""
    problem: str = ""


def action_key(case_id: UUID, kind: str, attempt: int = 0) -> str:
    """The same step on the same case always gives the same key."""
    return f"{case_id}:{kind}:{attempt}"


NoteState = Literal["open", "closed"]


@dataclass(frozen=True, slots=True)
class Note:
    """A note on an order. With a date it is a task: something still needed, and by when."""

    id: UUID
    tenant_id: UUID
    case_id: UUID
    kind: str
    reason: str
    severity: str
    text: str
    created_by: UUID
    created_at: datetime
    state: NoteState = "open"
    assigned_to: UUID | None = None
    needed_by: str = ""
    """ISO date the thing is needed by, or empty."""
    closed_at: datetime | None = None
    closed_by: UUID | None = None
