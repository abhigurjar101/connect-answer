"""The business answers an eligibility check gives, read by code from the payer's whole
answer (`document.CoverageDocument`). Staff and the AI employee read these, never the raw
answer.

Each answer has a certainty (`yes`, `no` or `unknown`), the words of the answer, the reasons,
and where in the payer's answer it came from:

| Code | Question |
|---|---|
| covered | Covered on the date of service? |
| payer | Right payer to bill? |
| items | Is each ordered item covered? |
| before_delivery | Is anything needed before delivery (authorization, referral)? |
| patient_owes | What will the patient owe? |
| in_network | Are we in network? |
| line_choice | Is the payer's line for each item clear? |
| identity | Does the patient match what we sent? |

Rules a client can change (with defaults here): which service types an order's items ask
for, which keywords in a payer's notes name an item category, which product codes belong to
a category, extra note patterns, and which questions must be known before an answer is used
by itself. Nothing here is a guess: a number the answer does not support is "unknown" with
the reason. No model decides any of it, and it is never gated by organization type.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from typing import Literal, get_args

from connect.modules.coverage.domain.answer import IdentityCheck, identity_checks
from connect.modules.coverage.domain.document import (
    ACTIVE_CODES,
    INACTIVE_CODES,
    NON_COVERED_CODE,
    SELF,
    Benefit,
    CoverageDocument,
    Entry,
    Network,
    Plan,
    cents_of,
    decimal_of,
    open_end,
)
from connect.modules.coverage.domain.notes import NoteReading, NoteRule, read_note
from connect.platform.common.errors import ValidationError

VERDICT_VERSION = 1
Certainty = Literal["yes", "no", "unknown"]
QuestionCode = Literal[
    "covered",
    "payer",
    "items",
    "before_delivery",
    "patient_owes",
    "in_network",
    "line_choice",
    "identity",
]
QUESTION_CODES: tuple[QuestionCode, ...] = get_args(QuestionCode)
QUESTIONS: dict[QuestionCode, str] = {
    "covered": "Covered on the date of service?",
    "payer": "Right payer to bill?",
    "items": "Is each ordered item covered?",
    "before_delivery": "Anything needed before delivery?",
    "patient_owes": "What will the patient owe?",
    "in_network": "Are we in network?",
    "line_choice": "Is the payer's line for each item clear?",
    "identity": "Does the patient match?",
}
DEFAULT_REQUIRED: tuple[QuestionCode, ...] = ("covered", "items", "before_delivery")
Mode = Literal["purchase", "rental", ""]
PLAN_TYPE = "30"
EQUIPMENT_TYPES: tuple[str, ...] = ("12", "18", "DM")
"""Durable medical equipment purchase, rental, and durable medical equipment."""
WAITING_TYPE = "32"
OTHER = "other_dme"

DEFAULT_SERVICE_TYPE_MAP: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("*", ("30", "DM")),
    ("purchase", ("12",)),
    ("rental", ("18",)),
)
"""Service types asked for an order: `*` for every order, then by the item's mode, by its
category, or by `category:mode`. A client may change the table."""

DEFAULT_NOTE_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("diabetic", ("DIABETIC", "DIABETES", "GLUCOSE", "TEST STRIP", "LANCET", "INSULIN", "CGM")),
    (
        "motorized_wheelchair",
        (
            "MOTORIZED",
            "POWER WHEELCHAIR",
            "POWER WHEEL CHAIR",
            "POWER MOBILITY",
            "POWER OPERATED",
            "SCOOTER",
        ),
    ),
    ("manual_wheelchair", ("MANUAL WHEELCHAIR", "MANUAL WHEEL CHAIR")),
    ("oxygen", ("OXYGEN", "CONCENTRATOR")),
    ("respiratory", ("CPAP", "BIPAP", "BI-PAP", "SLEEP APNEA", "NEBULIZER", "VENTILATOR")),
    ("hospital_bed", ("HOSPITAL BED",)),
    ("orthotics", ("ORTHOTIC", "BRACE")),
    ("prosthetics", ("PROSTHETIC",)),
    (OTHER, ("OTHER DME", "ALL OTHER", "OTHER DURABLE", "OTHER EQUIPMENT")),
)
"""Words in a payer's note that name an item category."""

DEFAULT_CODE_CATEGORIES: tuple[tuple[str, str, str], ...] = (
    ("A4206", "A4259", "diabetic"),
    ("A9276", "A9278", "diabetic"),
    ("E0607", "E0607", "diabetic"),
    ("E0784", "E0784", "diabetic"),
    ("E2100", "E2101", "diabetic"),
    ("K0553", "K0554", "diabetic"),
    ("E1230", "E1230", "motorized_wheelchair"),
    ("E2300", "E2399", "motorized_wheelchair"),
    ("K0800", "K0899", "motorized_wheelchair"),
    ("E1050", "E1229", "manual_wheelchair"),
    ("E1231", "E1298", "manual_wheelchair"),
    ("K0001", "K0009", "manual_wheelchair"),
    ("E0424", "E0444", "oxygen"),
    ("E1390", "E1392", "oxygen"),
    ("K0738", "K0738", "oxygen"),
    ("A7027", "A7046", "respiratory"),
    ("E0470", "E0484", "respiratory"),
    ("E0550", "E0601", "respiratory"),
    ("E0250", "E0373", "hospital_bed"),
    ("L0100", "L4999", "orthotics"),
    ("L5000", "L9999", "prosthetics"),
)
"""Product codes (HCPCS) by category, first to last code. A client adds its own codes."""

_CATEGORY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_CODE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,19}\*?$")
_SERVICE = re.compile(r"^[A-Z0-9]{1,3}$")
SUPPLEMENT_CODES = frozenset({"SP"})
MEDICARE_SECONDARY_CODES = frozenset({"12", "13", "14", "15", "16", "41", "42", "43", "47"})
"""X12 insurance types that say Medicare pays second: another plan pays first."""
REPLACING_CODES = frozenset({"HN"})
"""X12 HMO Medicare risk: a plan that replaces traditional Medicare."""
_REPLACING_WORDS = ("medicare advantage", "medicare replacement", "medicare risk")
_SUPPLEMENT_WORDS = ("supplement", "medigap")


# ---- the rules a client can change --------------------------------------------------------


@dataclass(frozen=True, slots=True)
class VerdictRules:
    required: tuple[QuestionCode, ...] = DEFAULT_REQUIRED
    service_type_map: tuple[tuple[str, tuple[str, ...]], ...] = DEFAULT_SERVICE_TYPE_MAP
    note_keywords: tuple[tuple[str, tuple[str, ...]], ...] = DEFAULT_NOTE_KEYWORDS
    code_categories: tuple[tuple[str, str], ...] = ()
    """The client's own: a code, or a prefix ending in `*`, to a category. They win."""
    note_rules: tuple[NoteRule, ...] = ()

    def keywords(self, category: str) -> tuple[str, ...]:
        return next((words for name, words in self.note_keywords if name == category), ())


def question_code(value: object) -> QuestionCode:
    for code in QUESTION_CODES:
        if code == value:
            return code
    raise ValidationError(f"{value} is not a question an eligibility check answers")


def clean_rules(rules: VerdictRules) -> VerdictRules:
    """What a client set, checked: known questions, X12 codes, plain categories and words."""
    required = tuple(dict.fromkeys(question_code(code) for code in rules.required))
    mapping: list[tuple[str, tuple[str, ...]]] = []
    for key, codes in rules.service_type_map[:40]:
        key = key.strip().lower()
        if not key or len(key) > 60:
            raise ValidationError("a service type rule names a category or a mode")
        cleaned = tuple(dict.fromkeys(c.strip().upper() for c in codes if c.strip()))
        if not cleaned or len(cleaned) > 10 or not all(_SERVICE.match(c) for c in cleaned):
            raise ValidationError("service types are X12 codes such as 12, 18, 30 or DM")
        mapping.append((key, cleaned))
    if len(rules.service_type_map) > 40:
        raise ValidationError("at most 40 service type rules")
    keywords: list[tuple[str, tuple[str, ...]]] = []
    for category, words in rules.note_keywords[:40]:
        category = category.strip().lower()
        if not _CATEGORY.match(category):
            raise ValidationError("a category is lower case letters, digits and _")
        cleaned_words = tuple(
            dict.fromkeys(" ".join(w.upper().split())[:60] for w in words if w.strip())
        )
        if len(cleaned_words) > 40:
            raise ValidationError("at most 40 keywords for a category")
        keywords.append((category, cleaned_words))
    if len(rules.note_keywords) > 40:
        raise ValidationError("at most 40 keyword categories")
    categories: list[tuple[str, str]] = []
    for code, category in rules.code_categories[:500]:
        code = code.strip().upper()
        category = category.strip().lower()
        if not _CODE.match(code) or not _CATEGORY.match(category):
            raise ValidationError(
                "a code rule is a product code (or a prefix and *) and a category"
            )
        categories.append((code, category))
    if len(rules.code_categories) > 500:
        raise ValidationError("at most 500 code rules")
    return replace(
        rules,
        required=required,
        service_type_map=tuple(mapping),
        note_keywords=tuple(keywords),
        code_categories=tuple(categories),
    )


def category_of(code: str, rules: VerdictRules) -> str:
    """An item's category by its product code: the client's own rules first (the longest
    match), then the default ranges, else other equipment."""
    code = code.strip().upper()
    if not code:
        return OTHER
    best = ""
    found = ""
    for rule, category in rules.code_categories:
        if rule.endswith("*"):
            if code.startswith(rule[:-1]) and len(rule) > len(best):
                best, found = rule, category
        elif rule == code:
            return category
    if found:
        return found
    for first, last, category in DEFAULT_CODE_CATEGORIES:
        if len(code) == len(first) and code[0] == first[0] and first <= code <= last:
            return category
    return OTHER


def mode_of(price_type: str) -> Mode:
    words = price_type.strip().casefold()
    if "rent" in words or words in ("rr", "monthly"):
        return "rental"
    if any(w in words for w in ("purchase", "sale", "buy", "new", "nu")):
        return "purchase"
    return ""


def _map_types(category: str, mode: Mode, rules: VerdictRules) -> tuple[str, ...]:
    keys = ["*"]
    keys += [mode] if mode else ["purchase", "rental"]
    keys += [category, *([f"{category}:{mode}"] if mode else [])]
    found: list[str] = []
    table = dict(rules.service_type_map)
    for key in keys:
        found += table.get(key, ())
    return tuple(dict.fromkeys(found))


@dataclass(frozen=True, slots=True)
class OrderLine:
    """One thing the check is about: an order's item, or a kind of equipment when there is
    no order."""

    key: str
    code: str = ""
    mode: Mode = ""
    quantity: int = 1
    allowed_cents: int | None = None
    """The allowed amount for the whole quantity, from the fee schedule. None: no price."""
    category: str = ""
    """Empty: read from the code."""


def service_types_for(lines: Sequence[OrderLine], rules: VerdictRules) -> tuple[str, ...]:
    """The service types to ask for these items: the plan's and the equipment's."""
    found: list[str] = []
    for line in lines:
        found += _map_types(line.category or category_of(line.code, rules), line.mode, rules)
    if not lines:
        found += dict(rules.service_type_map).get("*", ())
    return tuple(dict.fromkeys(found))[:10]


# ---- what a check comes back with ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Answer:
    code: QuestionCode
    certainty: Certainty
    value: str
    reasons: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()
    """Where in the payer's answer it came from."""
    check: str = ""
    """What a person checks when it is not known."""
    phone: str = ""
    """Whom to call about it, when the answer names one."""

    @property
    def question(self) -> str:
        return QUESTIONS[self.code]


@dataclass(frozen=True, slots=True)
class Vendor:
    """Who handles an authorization, as the payer's answer names them."""

    name: str
    phone: str = ""
    where: str = ""


@dataclass(frozen=True, slots=True)
class Candidate:
    """One of the payer's lines that may apply to an item, for a person to pick."""

    where: str
    group: str
    network: str
    amount: str
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Terms:
    """What the payer's chosen lines say for one item in one network bucket."""

    network: Literal["in", "out", "any"]
    coinsurance_percent: Decimal | None = None
    copay_cents: int | None = None
    deductible_applies: bool = True
    sources: tuple[str, ...] = ()
    unknown: str = ""
    """Why no terms could be read, when none could."""


@dataclass(frozen=True, slots=True)
class LineEstimate:
    network: Literal["in", "out", "any"]
    allowed_cents: int | None = None
    deductible_cents: int | None = None
    coinsurance_cents: int | None = None
    copay_cents: int | None = None
    patient_cents: int | None = None
    payer_cents: int | None = None
    unknown: str = ""
    """Why there is no number, when there is none."""


@dataclass(frozen=True, slots=True)
class LineVerdict:
    key: str
    code: str
    category: str
    mode: Mode
    quantity: int = 1
    service_types: tuple[str, ...] = ()
    """The equipment benefits read for it."""
    covered: Certainty = "unknown"
    covered_words: str = ""
    covered_sources: tuple[str, ...] = ()
    authorization: Certainty = "unknown"
    authorization_words: str = ""
    authorization_sources: tuple[str, ...] = ()
    vendor: Vendor | None = None
    referral: Certainty = "unknown"
    limits: tuple[str, ...] = ()
    waiting: tuple[str, ...] = ()
    places: tuple[str, ...] = ()
    choice: Certainty = "yes"
    """`unknown` when the payer's lines differ by notes and none clearly fits: a person picks."""
    choice_words: str = ""
    candidates: tuple[Candidate, ...] = ()
    terms: tuple[Terms, ...] = ()
    estimates: tuple[LineEstimate, ...] = ()
    allowed_cents: int | None = None


PayerKind = Literal["asked", "responding", "medicare", "primary", "replacing", "other"]


@dataclass(frozen=True, slots=True)
class PayerStep:
    position: int
    payer: str
    payer_id: str = ""
    why: str = ""
    where: str = ""
    kind: PayerKind = "asked"


SuggestionState = Literal["open", "accepted", "dismissed"]


@dataclass(frozen=True, slots=True)
class Suggestion:
    """A correction code proposes to the contact or the policy. Only a person accepts it."""

    index: int
    field: str
    record: Literal["contact", "policy"]
    current: str
    proposed: str
    why: str
    where: str = ""
    state: SuggestionState = "open"
    decided_by: str = ""
    decided_at: str = ""


@dataclass(frozen=True, slots=True)
class Money:
    """The deductible or out-of-pocket for one level and network, merged across the
    payer's buckets and entries."""

    kind: Literal["deductible", "out_of_pocket"]
    level: str
    network: Literal["in", "out", "any"]
    total_cents: int | None = None
    remaining_cents: int | None = None
    met_cents: int | None = None
    sources: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ConfidenceReason:
    code: str
    passed: bool
    weight: int
    words: str


@dataclass(frozen=True, slots=True)
class Verdict:
    version: int = VERDICT_VERSION
    questions: tuple[Answer, ...] = ()
    lines: tuple[LineVerdict, ...] = ()
    payer_order: tuple[PayerStep, ...] = ()
    other_coverage: bool | None = None
    suggestions: tuple[Suggestion, ...] = ()
    readings: tuple[NoteReading, ...] = ()
    money: tuple[Money, ...] = ()
    estimate_rule_version: int | None = None
    estimate_range: bool = False
    patient_low_cents: int | None = None
    patient_high_cents: int | None = None
    score: int | None = None
    reasons: tuple[ConfidenceReason, ...] = ()
    what_to_check: tuple[str, ...] = ()
    required: tuple[QuestionCode, ...] = DEFAULT_REQUIRED
    phone: str = ""
    """The payer's phone, when the answer gives one."""
    manual: bool = False

    def answer(self, code: QuestionCode) -> Answer | None:
        return next((a for a in self.questions if a.code == code), None)

    def certainty(self, code: QuestionCode) -> Certainty:
        found = self.answer(code)
        return found.certainty if found else "unknown"

    def required_unknown(self) -> tuple[Answer, ...]:
        return tuple(
            a for a in self.questions if a.code in self.required and a.certainty == "unknown"
        )


@dataclass(frozen=True, slots=True)
class VerdictInput:
    document: CoverageDocument
    service_date: date
    service_types: tuple[str, ...]
    sent: Mapping[str, str]
    asked_payer_id: str
    asked_payer_name: str
    lines: tuple[OrderLine, ...] = ()
    rules: VerdictRules = field(default_factory=VerdictRules)
    picks: Mapping[str, str] = field(default_factory=dict[str, str])
    """The payer's line a person picked by hand for an order line: line key -> the line's
    place in the payer's answer (a candidate's `where`)."""


# ---- reading ---------------------------------------------------------------------------


def _mentions(texts: Sequence[str], words: Sequence[str]) -> bool:
    upper = " ".join(texts).upper()
    return any(re.search(rf"(?<![A-Z]){re.escape(w)}(?![A-Z])", upper) for w in words if w)


def _named_categories(texts: Sequence[str], rules: VerdictRules) -> set[str]:
    return {name for name, words in rules.note_keywords if _mentions(texts, words)}


def _amount_words(entry: Entry) -> str:
    if entry.percent:
        number = decimal_of(entry.amount)
        if number is not None:
            return f"{_percent(number):g}%"
    cents = cents_of(entry.amount or entry.total or entry.remaining)
    if cents is not None:
        return f"${cents / 100:,.2f}"
    return entry.amount or entry.status or entry.description or "no amount"


def _percent(fraction: Decimal) -> Decimal:
    """A payer's percent as a percent: a fraction (.3) becomes 30; 30 stays 30."""
    return (fraction * 100 if fraction <= 1 else fraction).normalize()


def _readings(
    document: CoverageDocument, plan: Plan | None, rules: VerdictRules
) -> tuple[NoteReading, ...]:
    if plan is None:
        return ()
    found: list[NoteReading] = []
    for note in plan.notes:
        found.append(read_note(note.text, note.where, rules.note_rules))
    for benefit in plan.benefits:
        for note in benefit.notes:
            found.append(read_note(note.text, note.where, rules.note_rules))
        for entry in benefit.entries:
            for index, text in enumerate(entry.notes):
                found.append(read_note(text, entry.note_where(index), rules.note_rules))
    for payer in plan.additional_payers:
        for index, text in enumerate(payer.notes):
            where = f"{payer.where}.payerNotes[{index}]" if payer.where else ""
            found.append(read_note(text, where, rules.note_rules))
    return tuple(found)


def _reading(readings: Sequence[NoteReading], where: str) -> NoteReading | None:
    return next((r for r in readings if r.where == where), None)


def _entry_readings(
    entry: Entry, readings: Sequence[NoteReading], rules: VerdictRules
) -> tuple[NoteReading, ...]:
    found: list[NoteReading] = []
    for index, text in enumerate(entry.notes):
        known = _reading(readings, entry.note_where(index)) if entry.where else None
        found.append(known or read_note(text, entry.note_where(index), rules.note_rules))
    return tuple(found)


def _in_range(day: str, start: str, end: str) -> tuple[bool, str]:
    if start and start[:10] > day:
        return False, f"starts on {start[:10]}"
    if not open_end(end) and end[:10] < day:
        return False, f"ended on {end[:10]}"
    return True, ""


def _covered(plan: Plan | None, plan_index: int, day: date) -> Answer:
    if plan is None:
        return Answer(
            "covered",
            "unknown",
            "The payer returned no plan.",
            ("No plan was in the payer's answer.",),
            check="Ask the payer whether the member has coverage on the date of service.",
        )
    where = plan.where or f"plans[{plan_index}]"
    sources = [f"{where}.statusCode"]
    if plan.status_code in INACTIVE_CODES:
        return Answer(
            "covered",
            "no",
            f"Not covered: the plan is {plan.status.lower() or 'inactive'}.",
            (f"The plan's status is {plan.status or plan.status_code}.",),
            tuple(sources),
        )
    if plan.status_code not in ACTIVE_CODES:
        return Answer(
            "covered",
            "unknown",
            "The payer did not say whether the plan is active.",
            (f"The plan's status is {plan.status or plan.status_code or 'not given'}.",),
            tuple(sources),
            check="Ask the payer whether the plan is active on the date of service.",
        )
    text = day.isoformat()
    ends: list[str] = []
    for what, start, end, _name in plan.dates.ranges():
        inside, why = _in_range(text, start, end)
        sources.append(f"{where}.{what}")
        if not inside:
            return Answer(
                "covered",
                "no",
                f"Not covered on {text}: the {what} dates say it {why}.",
                (f"The {what} {why}.",),
                tuple(sources),
            )
        if not open_end(end):
            ends.append(end[:10])
    until = f"until {min(ends)}" if ends else "with no end date"
    return Answer(
        "covered",
        "yes",
        f"Active on {text}, {until}.",
        ("The plan is active and the date of service is inside every date range given.",),
        tuple(sources),
    )


def _is_replacing(code: str, words: str) -> bool:
    text = words.casefold()
    return code in REPLACING_CODES or any(w in text for w in _REPLACING_WORDS)


def _payer(
    document: CoverageDocument,
    plan: Plan | None,
    asked_id: str,
    asked_name: str,
    rules: VerdictRules,
) -> tuple[Answer, tuple[PayerStep, ...], bool | None]:
    payer = document.payer
    asked_id = asked_id or payer.payer_id
    asked_label = asked_name or payer.name or asked_id
    reasons: list[str] = []
    sources: list[str] = []
    certainty: Certainty = "yes"
    order: list[PayerStep] = [PayerStep(1, asked_label, asked_id, "The payer asked.")]
    where = payer.where or "payer"
    responding = payer.response_payer_id
    if responding and responding.upper() != asked_id.upper():
        certainty = "unknown"
        name = payer.response_name or responding
        reasons.append(f"{name} answered, not the payer asked; bill the one that answered.")
        sources.append(f"{where}.responsePayerId")
        order = [
            PayerStep(
                1,
                name,
                responding,
                "This payer answered for the member.",
                f"{where}.responsePayerId",
                "responding",
            ),
            PayerStep(2, asked_label, asked_id, "Asked, but another payer answered."),
        ]
    if payer.third_party_administrator:
        reasons.append(f"Administered by {payer.third_party_administrator}.")
        sources.append(f"{where}.thirdPartyAdministrator")
    other: bool | None = False
    if plan is not None:
        kind = plan.insurance_type_code
        words = plan.insurance_type
        if kind in SUPPLEMENT_CODES or any(w in words.casefold() for w in _SUPPLEMENT_WORDS):
            certainty = "no"
            reasons.append("This plan is a supplement: Medicare normally pays first.")
            sources.append(f"{plan.where}.insuranceTypeCode")
            order = [
                PayerStep(
                    1,
                    "Medicare",
                    "",
                    "The plan asked is a supplement to Medicare.",
                    kind="medicare",
                ),
                PayerStep(
                    2,
                    asked_label,
                    asked_id,
                    "A supplement pays after Medicare.",
                    f"{plan.where}.insuranceTypeCode",
                ),
            ]
            other = True
        elif kind in MEDICARE_SECONDARY_CODES:
            certainty = "no"
            reasons.append(f"The payer says Medicare pays second here ({words or kind}).")
            sources.append(f"{plan.where}.insuranceTypeCode")
            order = [
                PayerStep(
                    1,
                    "The primary plan",
                    "",
                    "Medicare is secondary for this member.",
                    kind="primary",
                ),
                PayerStep(2, asked_label, asked_id, f"Medicare secondary: {words or kind}."),
            ]
            other = True
        elif _is_replacing(kind, words):
            reasons.append("This plan replaces traditional Medicare; bill it, not Medicare.")
            sources.append(f"{plan.where}.insuranceTypeCode")
        found_payers: list[PayerStep] = []
        for payer_row in plan.additional_payers:
            notes = [
                read_note(text, f"{payer_row.where}.payerNotes[{i}]", rules.note_rules)
                for i, text in enumerate(payer_row.notes)
            ]
            says_none = any(r.has("no_other_coverage") for r in notes)
            named = bool(payer_row.name or payer_row.payer_id)
            if says_none and not named:
                reasons.append("The payer notes the member has no other coverage.")
                sources.append(payer_row.where)
                continue
            if not named and not payer_row.insurance_type:
                reasons.append("An additional payer entry names no payer; its notes are shown.")
                sources.append(payer_row.where)
                continue
            label = payer_row.name or payer_row.payer_id or payer_row.insurance_type
            if _is_replacing(
                payer_row.insurance_type_code, f"{payer_row.insurance_type} {payer_row.name}"
            ):
                certainty = "no"
                reasons.append(f"{label} replaces the payer asked.")
                sources.append(payer_row.where)
                order = [
                    PayerStep(
                        1,
                        label,
                        payer_row.payer_id,
                        "The payer says this plan replaces the payer asked.",
                        payer_row.where,
                        "replacing",
                    ),
                    PayerStep(
                        2, asked_label, asked_id, "Replaced: it may not pay for this service."
                    ),
                ]
                other = True
                continue
            other = True
            if certainty == "yes":
                certainty = "unknown"
            reasons.append(f"Other coverage: {label}.")
            sources.append(payer_row.where)
            found_payers.append(
                PayerStep(
                    0,
                    label,
                    payer_row.payer_id,
                    "Found as other coverage. A person decides who pays first.",
                    payer_row.where,
                    "other",
                )
            )
        for step in found_payers:
            order.append(replace(step, position=len(order) + 1))
    cob = document.supplemental.eligible_for_cob
    if cob and other is False:
        other = None
        if certainty == "yes":
            certainty = "unknown"
        reasons.append("The payer flags coordination of benefits but names no other payer.")
        sources.append(f"{document.supplemental.where or 'supplementalInformation'}.eligibleForCOB")
    value = {
        "yes": f"Bill {asked_label}.",
        "no": f"Bill {order[0].payer} first.",
        "unknown": "A person confirms the payer order.",
    }[certainty]
    if not reasons:
        reasons.append("The payer asked answered and named no other payer.")
    return (
        Answer(
            "payer",
            certainty,
            value,
            tuple(reasons),
            tuple(s for s in sources if s),
            check="" if certainty == "yes" else "Confirm which payer is billed first.",
        ),
        tuple(order),
        other,
    )


def _line_benefits(
    plan: Plan, line: OrderLine, category: str, rules: VerdictRules
) -> tuple[Benefit, ...]:
    types = [t for t in _map_types(category, line.mode, rules) if t != PLAN_TYPE]
    preferred = [t for t in types if t in ("12", "18")] + [
        t for t in types if t not in ("12", "18")
    ]
    found: list[Benefit] = []
    for code in preferred:
        found += plan.benefits_for(code)
    return tuple(found)


def _buckets(benefits: Sequence[Benefit]) -> frozenset[Network]:
    found: set[Network] = set()
    for benefit in benefits:
        found |= benefit.networks
    return frozenset(found)


def _network(
    plan: Plan | None, benefits: Sequence[Benefit], readings: Sequence[NoteReading]
) -> Answer:
    flags = [
        r
        for r in readings
        if r.has("participating") or r.has("not_participating") or r.has("participation_unknown")
    ]
    sources = tuple(r.where for r in flags if r.where)
    if any(r.has("not_participating") for r in flags):
        return Answer(
            "in_network",
            "no",
            "Out of network.",
            ("The payer's note says the provider is not participating.",),
            sources,
        )
    if any(r.has("participation_unknown") for r in flags):
        return Answer(
            "in_network",
            "unknown",
            "The payer could not say.",
            ("The payer's note says it could not determine the provider's participation.",),
            sources,
            check="Ask the payer whether the provider is in network for this plan.",
        )
    if any(r.has("participating") for r in flags):
        return Answer(
            "in_network",
            "yes",
            "In network.",
            ("The payer's note says the provider is participating.",),
            sources,
        )
    buckets = _buckets(benefits) or (_buckets(plan.benefits) if plan else frozenset())
    if not buckets:
        return Answer(
            "in_network",
            "unknown",
            "The payer gave no network amounts.",
            ("No benefit amounts came back.",),
            check="Ask the payer whether the provider is in network.",
        )
    if buckets <= {"none", "not_applicable"}:
        return Answer(
            "in_network",
            "yes",
            "No network split.",
            ("The plan reports one set of amounts for every provider.",),
        )
    if "in" in buckets and "out" not in buckets:
        return Answer(
            "in_network", "yes", "In network.", ("The payer gave only in-network amounts.",)
        )
    if "out" in buckets and "in" not in buckets:
        return Answer(
            "in_network", "no", "Out of network.", ("The payer gave only out-of-network amounts.",)
        )
    return Answer(
        "in_network",
        "unknown",
        "The payer gave in- and out-of-network amounts and did not say which applies.",
        ("Both network buckets are filled and no note says whether the provider participates.",),
        check="Ask the payer whether the provider is in network for this plan.",
    )


def _bucket_networks(network: Literal["in", "out", "any"]) -> tuple[Network, ...]:
    return ("none", "not_applicable") if network == "any" else (network,)


def _choose(
    entries: Sequence[Entry], category: str, rules: VerdictRules
) -> tuple[Entry | None, bool, str]:
    """The payer's line for an item among lines that differ only by notes. (entry, clear,
    why). Never the first one silently."""
    if not entries:
        return None, True, ""
    if len(entries) == 1:
        return entries[0], True, "The payer gave one line."
    amounts = {(_amount_words(e), e.authorization_required) for e in entries}
    mine = (
        [e for e in entries if _mentions(e.notes, rules.keywords(category))]
        if category != OTHER
        else []
    )
    if len(mine) == 1:
        return mine[0], True, f"The payer's note on this line names {category.replace('_', ' ')}."
    if len(mine) > 1 and len({_amount_words(e) for e in mine}) == 1:
        return mine[0], True, "Several lines name this kind of item and give the same amount."
    if not mine:
        specific = {name for name, _w in rules.note_keywords if name != OTHER}
        generic = [
            e
            for e in entries
            if _mentions(e.notes, rules.keywords(OTHER))
            or not (_named_categories(e.notes, rules) & specific)
        ]
        if len(generic) == 1:
            return generic[0], True, "The payer's line for other equipment applies."
    if len(amounts) == 1:
        return entries[0], True, "Every line the payer gave says the same."
    return None, False, "The payer's lines differ by notes and none clearly fits this item."


def _terms(
    benefits: Sequence[Benefit],
    network: Literal["in", "out", "any"],
    category: str,
    rules: VerdictRules,
    readings: Sequence[NoteReading],
    picked: str = "",
) -> tuple[Terms, list[Entry], list[Entry], bool, str]:
    """(terms, chosen entries, candidates, clear, why) for one network. A line a person
    picked by hand (`picked`, its place in the answer) is taken when it is among them."""
    nets = _bucket_networks(network)
    chosen: list[Entry] = []
    candidates: list[Entry] = []
    clear = True
    why = ""
    values: dict[str, Entry | None] = {"coinsurance": None, "copay": None}
    for group in ("coinsurance", "copay"):
        for benefit in benefits:
            entries = [
                e
                for e in benefit.entries
                if e.group == group and e.network in nets and e.level != "family"
            ]
            if not entries:
                continue
            forced = next((e for e in entries if picked and e.where == picked), None)
            if forced is not None:
                entry, ok, words = forced, True, "A person picked the payer's line."
                candidates += entries  # kept so the pick can be changed
            else:
                entry, ok, words = _choose(entries, category, rules)
            if ok and entry is not None:
                values[group] = entry
                chosen.append(entry)
                why = why or words
            elif not ok:
                clear = False
                candidates += entries
                why = words
            break
    coinsurance = values["coinsurance"]
    copay = values["copay"]
    percent = None
    if coinsurance is not None:
        number = decimal_of(coinsurance.amount)
        percent = _percent(number) if number is not None and 0 <= number <= 100 else None
    copay_cents = cents_of(copay.amount) if copay is not None else None
    after = False
    waived = False
    for entry in chosen:
        for reading in _entry_readings(entry, readings, rules):
            after = after or reading.has("after_deductible")
            waived = waived or reading.has("deductible_waived")
    unknown = ""
    if percent is None and copay_cents is None:
        unknown = (
            "The payer's lines differ by notes; a person picks the line first."
            if not clear
            else "The payer gave no co-insurance or co-payment for this item."
        )
    return (
        Terms(
            network=network,
            coinsurance_percent=percent,
            copay_cents=copay_cents,
            deductible_applies=after or not waived,
            sources=tuple(e.where for e in chosen if e.where),
            unknown=unknown,
        ),
        chosen,
        candidates,
        clear,
        why,
    )


def _applies(entry: Entry, category: str, rules: VerdictRules) -> bool:
    """Whether an entry with notes speaks about this item: it names its category, or names
    no category at all."""
    named = _named_categories(entry.notes, rules)
    return not named or category in named or (category == OTHER and OTHER in named)


def _line(
    plan: Plan,
    line: OrderLine,
    rules: VerdictRules,
    readings: Sequence[NoteReading],
    networks: tuple[Literal["in", "out", "any"], ...],
    picked: str = "",
) -> LineVerdict:
    category = line.category or category_of(line.code, rules)
    benefits = _line_benefits(plan, line, category, rules)
    types = tuple(dict.fromkeys(b.service_type for b in benefits))
    base = LineVerdict(
        key=line.key,
        code=line.code,
        category=category,
        mode=line.mode,
        quantity=line.quantity,
        service_types=types,
        allowed_cents=line.allowed_cents,
    )
    asked = ", ".join(t for t in _map_types(category, line.mode, rules) if t != PLAN_TYPE)
    if not benefits:
        return replace(
            base,
            covered="unknown",
            covered_words=f"The payer returned no equipment benefit ({asked or 'none asked'}).",
            authorization_words="No equipment benefit came back to read.",
            terms=tuple(Terms(n, unknown="No equipment benefit came back.") for n in networks),
        )
    # Covered?
    covered: Certainty = "unknown"
    words = "The payer named the benefit but said nothing about it."
    sources: list[str] = []
    for benefit in benefits:
        if benefit.status_code in INACTIVE_CODES or benefit.status_code == NON_COVERED_CODE:
            covered, words = (
                "no",
                f"Not covered: {benefit.name or benefit.service_type} is "
                f"{benefit.status.lower() or 'not covered'}.",
            )
            sources.append(f"{benefit.where}.statusCode")
            break
        for entry in benefit.entries:
            if entry.group == "non_covered" and _applies(entry, category, rules):
                covered = "no"
                what = "; ".join(entry.notes) or entry.description or benefit.name
                words = f"Not covered: {what}."
                sources.append(entry.where)
                break
            for reading in _entry_readings(entry, readings, rules):
                if reading.has("not_covered") and _applies(entry, category, rules):
                    detail = reading.detail("not_covered")
                    if (
                        not detail
                        or category in _named_categories([detail], rules)
                        or not _named_categories([detail], rules)
                    ):
                        covered = "no"
                        words = f"Not covered: {reading.text}"
                        sources.append(reading.where)
                        break
            if covered == "no":
                break
        if covered == "no":
            break
    if covered != "no":
        for benefit in benefits:
            active = benefit.status_code in ACTIVE_CODES or any(
                e.group == "status" and e.status_code in ACTIVE_CODES for e in benefit.entries
            )
            amounts = any(
                e.group in ("coinsurance", "copay", "deductible", "out_of_pocket")
                for e in benefit.entries
            )
            if active or amounts:
                covered = "yes"
                as_what = {"12": "a purchase", "18": "a rental", "DM": "equipment"}.get(
                    benefit.service_type, benefit.name
                )
                words = f"Covered as {as_what} ({benefit.service_type} {benefit.name}).".replace(
                    " )", ")"
                )
                sources.append(
                    f"{benefit.where}.statusCode"
                    if active and benefit.status_code
                    else benefit.where
                )
                break
    # The payer's lines and terms, per network.
    all_terms: list[Terms] = []
    chosen: list[Entry] = []
    candidates: list[Entry] = []
    clear = True
    choice_words = ""
    for network in networks:
        terms, taken, maybe, ok, why = _terms(benefits, network, category, rules, readings, picked)
        all_terms.append(terms)
        chosen += taken
        candidates += maybe
        clear = clear and ok
        choice_words = choice_words or why
    # Before delivery: authorization, referral, limits, waiting, place of service.
    nets: set[Network] = set()
    for network in networks:
        nets |= set(_bucket_networks(network))
    looked = list(chosen) if clear else list(candidates) + list(chosen)
    for benefit in benefits:
        looked += [
            e
            for e in benefit.entries
            if e.group in ("status", "description")
            and e.network in nets
            and _applies(e, category, rules)
        ]
    said: list[bool | None] = []
    auth_sources: list[str] = []
    vendor: Vendor | None = None
    referral: Certainty = "unknown"
    for entry in looked:
        if entry.authorization_unknown:
            said.append(None)
            auth_sources.append(entry.where)
        elif entry.authorization_required is not None:
            said.append(entry.authorization_required)
            auth_sources.append(entry.where)
        for reading in _entry_readings(entry, readings, rules):
            if reading.has("authorization_required"):
                said.append(True)
                auth_sources.append(reading.where)
                named = reading.detail("authorization_vendor")
                if named and vendor is None:
                    vendor = Vendor(named, "", reading.where)
            elif reading.has("authorization_not_required"):
                said.append(False)
                auth_sources.append(reading.where)
            if reading.has("referral_required"):
                referral = "yes"
        for contact in entry.vendors:
            if entry.authorization_required or vendor is None or not vendor.phone:
                vendor = Vendor(
                    contact.name or (vendor.name if vendor else ""), contact.phone, contact.where
                )
    for benefit in benefits:
        for note in benefit.notes:
            reading = _reading(readings, note.where) or read_note(
                note.text, note.where, rules.note_rules
            )
            if reading.has("authorization_required") and _applies(
                Entry("description", "none", notes=(note.text,)), category, rules
            ):
                said.append(True)
                auth_sources.append(note.where)
            if reading.has("referral_required"):
                referral = "yes"
    if True in said:
        authorization: Certainty = "yes"
        who = f" through {vendor.name}" if vendor and vendor.name else ""
        phone = f" ({vendor.phone})" if vendor and vendor.phone else ""
        auth_words = f"Authorization required{who}{phone}."
    elif said and None not in said:
        authorization = "no"
        auth_words = "No authorization required."
    else:
        authorization = "unknown"
        auth_words = "The payer did not say whether authorization is required."
    if not clear and len({s for s in said if s is not None}) > 1:
        authorization = "unknown"
        auth_words = "The payer's lines differ on authorization; a person picks the line first."
    limits: list[str] = []
    places: list[str] = []
    for benefit in benefits:
        for entry in benefit.entries:
            if entry.network not in nets and entry.network not in ("none", "not_applicable"):
                continue
            if entry.group == "limitation" and _applies(entry, category, rules):
                parts = [
                    entry.quantity,
                    entry.quantity_qualifier,
                    entry.total_period or entry.amount_period,
                    entry.description,
                    *entry.notes,
                ]
                text = " ".join(p for p in parts if p)
                if text and text not in limits:
                    limits.append(text)
            elif entry.quantity and entry in looked:
                text = " ".join(
                    p for p in (entry.quantity, entry.quantity_qualifier, entry.amount_period) if p
                )
                if text not in limits:
                    limits.append(text)
    for entry in chosen:
        if entry.place_of_service:
            text = (
                f"{entry.place_of_service} ({entry.place_of_service_code})"
                if entry.place_of_service_code
                else entry.place_of_service
            )
            if text not in places:
                places.append(text)
    waiting: list[str] = []
    for benefit in plan.benefits_for(WAITING_TYPE):
        for entry in benefit.entries:
            text = " ".join(
                p
                for p in (
                    entry.description,
                    entry.quantity,
                    entry.quantity_qualifier,
                    entry.amount_period,
                    *entry.notes,
                )
                if p
            )
            if text:
                waiting.append(text)
        waiting += [n.text for n in benefit.notes]
    for benefit in benefits:
        for entry in benefit.entries:
            if entry.group == "pre_existing":
                text = (
                    " ".join(p for p in (entry.description, *entry.notes) if p)
                    or "Pre-existing conditions apply."
                )
                waiting.append(text)
    seen: set[str] = set()
    unique_candidates: list[Candidate] = []
    for entry in candidates:
        if entry.where in seen:
            continue
        seen.add(entry.where)
        unique_candidates.append(
            Candidate(entry.where, entry.group, entry.network, _amount_words(entry), entry.notes)
        )
    return replace(
        base,
        covered=covered,
        covered_words=words,
        covered_sources=tuple(s for s in sources if s),
        authorization=authorization,
        authorization_words=auth_words,
        authorization_sources=tuple(dict.fromkeys(s for s in auth_sources if s)),
        vendor=vendor,
        referral=referral,
        limits=tuple(limits[:10]),
        waiting=tuple(dict.fromkeys(waiting))[:10],
        places=tuple(places[:5]),
        choice="yes" if clear else "unknown",
        choice_words=choice_words,
        candidates=tuple(unique_candidates[:20]),
        terms=tuple(all_terms),
    )


def money_of(benefits: Sequence[Benefit]) -> tuple[Money, ...]:
    """Deductible and out-of-pocket merged by level across buckets and entries. A plan with
    no network split gives totals in one bucket and what is left in another: they are one
    figure. A year-to-date amount is what has been met."""
    found: dict[tuple[str, str, str], dict[str, object]] = {}
    for benefit in benefits:
        for entry in benefit.entries:
            if entry.group not in ("deductible", "out_of_pocket"):
                continue
            network = "any" if entry.network in ("none", "not_applicable") else entry.network
            key = (entry.group, entry.level or "individual", network)
            slot = found.setdefault(key, {"sources": []})
            sources = slot["sources"]
            assert isinstance(sources, list)
            sources.append(entry.where)
            if entry.total and slot.get("total") is None:
                slot["total"] = cents_of(entry.total)
            if entry.remaining and slot.get("remaining") is None:
                slot["remaining"] = cents_of(entry.remaining)
            if entry.amount:
                code = entry.amount_period_code
                period = entry.amount_period.casefold()
                cents = cents_of(entry.amount)
                if code == "24" or "year to date" in period:
                    slot.setdefault("met", cents)
                elif code == "29" or "remaining" in period:
                    if slot.get("remaining") is None:
                        slot["remaining"] = cents
                elif slot.get("total") is None:
                    slot["total"] = cents
    figures: list[Money] = []
    for (kind, level, network), slot in found.items():
        total = slot.get("total")
        remaining = slot.get("remaining")
        met = slot.get("met")
        total = total if isinstance(total, int) else None
        remaining = remaining if isinstance(remaining, int) else None
        met = met if isinstance(met, int) else None
        if remaining is None and total is not None and met is not None:
            remaining = max(0, total - met)
        if met is None and total is not None and remaining is not None:
            met = max(0, total - remaining)
        sources = slot["sources"]
        assert isinstance(sources, list)
        figures.append(
            Money(
                kind="deductible" if kind == "deductible" else "out_of_pocket",
                level=level,
                network="in" if network == "in" else "out" if network == "out" else "any",
                total_cents=total,
                remaining_cents=remaining,
                met_cents=met,
                sources=tuple(str(s) for s in sources if s),
            )
        )
    return tuple(figures)


def figure(
    money: Sequence[Money], kind: str, network: str, level: str = "individual"
) -> Money | None:
    for wanted in (network, "any"):
        for found in money:
            if found.kind == kind and found.level == level and found.network == wanted:
                return found
    return None


DeductibleBasis = Literal["individual", "family", ""]


def deductible_left(money: Sequence[Money], network: str) -> tuple[int | None, DeductibleBasis]:
    """The deductible the patient still has to meet, and what it rests on (wave 2,
    workstream 15). A family deductible met covers each member, so the smaller of the two
    amounts left applies when the payer gives both. With only the individual amount, that
    amount applies; with only the family amount, a met family deductible (zero left) applies,
    and any other family amount says nothing of the individual's: unknown. A missing figure
    is never read as zero."""
    individual = figure(money, "deductible", network)
    family = figure(money, "deductible", network, level="family")
    mine = individual.remaining_cents if individual is not None else None
    ours = family.remaining_cents if family is not None else None
    if mine is not None and ours is not None:
        return (ours, "family") if ours < mine else (mine, "individual")
    if mine is not None:
        return mine, "individual"
    if ours == 0:
        return 0, "family"
    return None, ""


def _key(text: str) -> str:
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def _identity(
    document: CoverageDocument, plan: Plan | None, sent: Mapping[str, str]
) -> tuple[Answer, tuple[Suggestion, ...], tuple[IdentityCheck, ...]]:
    from connect.modules.coverage.domain.answer import Person, Traced

    patient = document.patient
    subscriber = document.subscriber
    where = patient.where or "patient"
    member_id = patient.member_id or subscriber.member_id
    member_where = (
        f"{where}.memberId" if patient.member_id else f"{subscriber.where or 'subscriber'}.memberId"
    )

    def traced(value: str, at: str) -> Traced[str] | None:
        return Traced(value, at) if value else None

    person = Person(
        member_id=traced(member_id, member_where),
        first_name=traced(patient.first_name, f"{where}.firstName"),
        last_name=traced(patient.last_name, f"{where}.lastName"),
        birth_date=traced(patient.birth_date, f"{where}.birthDate"),
    )
    checks = list(identity_checks(sent, person))
    if plan is not None and plan.group_number and sent.get("group_number", "").strip():
        same = sent["group_number"].strip().upper().replace(
            " ", ""
        ) == plan.group_number.upper().replace(" ", "")
        checks.append(
            IdentityCheck(
                "group_number",
                sent["group_number"].strip(),
                plan.group_number,
                same,
                f"{plan.where}.groupNumber",
            )
        )
    relationship = patient.relationship_code or SELF
    sub_where = subscriber.where or "subscriber"
    suggestions: list[Suggestion] = []
    if relationship != SELF:
        for name, value, at in (
            ("subscriber_first_name", subscriber.first_name, f"{sub_where}.firstName"),
            ("subscriber_last_name", subscriber.last_name, f"{sub_where}.lastName"),
            ("subscriber_birth_date", subscriber.birth_date, f"{sub_where}.birthDate"),
            ("subscriber_member_id", subscriber.member_id, f"{sub_where}.memberId"),
        ):
            if not value:
                continue
            given = sent.get(name, "").strip()
            if given:
                checks.append(IdentityCheck(name, given, value, _key(given) == _key(value), at))
            else:
                suggestions.append(
                    Suggestion(
                        0,
                        name,
                        "policy",
                        "",
                        value,
                        f"The patient is the subscriber's "
                        f"{patient.relationship.lower() or 'dependant'}; "
                        "record the subscriber on the policy.",
                        at,
                    )
                )
    for check in checks:
        if check.matches:
            continue
        record: Literal["contact", "policy"] = (
            "contact" if check.field in ("first_name", "last_name", "birth_date") else "policy"
        )
        suggestions.append(
            Suggestion(
                0,
                check.field,
                record,
                check.sent,
                check.returned,
                "The payer's records differ from ours.",
                check.where,
            )
        )
    suggestions = [replace(s, index=i) for i, s in enumerate(suggestions)]
    differences = [c for c in checks if not c.matches]
    reasons: list[str] = []
    sources = [c.where for c in checks if c.where]
    if relationship != SELF:
        reasons.append(
            f"The patient is not the subscriber ({patient.relationship or relationship}); "
            "compared with the patient."
        )
        sources.append(f"{where}.subscriberRelationshipCode")
    if patient.update_your_records:
        reasons.append("The payer says its records for this person differ from what was sent.")
        sources.append(f"{where}.updateYourRecords")
    if differences:
        reasons.append(
            "Differs: " + ", ".join(d.field.replace("_", " ") for d in differences) + "."
        )
    if not checks:
        return (
            Answer(
                "identity",
                "unknown",
                "Nothing to compare.",
                tuple(reasons) or ("The payer returned no patient details to compare.",),
                tuple(sources),
                check="Confirm the patient's name, birth date and member id with the payer.",
            ),
            tuple(suggestions),
            (),
        )
    if differences or patient.update_your_records:
        return (
            Answer(
                "identity",
                "no",
                "The payer's details differ from ours."
                if differences
                else "The payer asks to update our records.",
                tuple(reasons),
                tuple(sources),
                check=(
                    "The payer has a different "
                    + ", ".join(d.field.replace("_", " ") for d in differences)
                    + "; accept or dismiss each suggestion."
                    if differences
                    else "The payer asks to update our records; compare the patient's details."
                ),
            ),
            tuple(suggestions),
            tuple(checks),
        )
    reasons.append("Name, birth date and member id match what was sent.")
    return (
        Answer("identity", "yes", "Matches.", tuple(reasons), tuple(sources)),
        tuple(suggestions),
        tuple(checks),
    )


def read_verdict(given: VerdictInput) -> Verdict:
    """Every business answer but the estimate's numbers, which billing's rule computes
    (`estimate_asks`, then `with_estimates`), and the score (`scored`)."""
    document = given.document
    rules = given.rules
    picked = document.plan(given.service_types)
    plan_index, plan = picked if picked is not None else (0, None)
    readings = _readings(document, plan, rules)
    covered = _covered(plan, plan_index, given.service_date)
    payer, order, other = _payer(
        document, plan, given.asked_payer_id, given.asked_payer_name, rules
    )
    identity, suggestions, _checks = _identity(document, plan, given.sent)
    lines = given.lines or tuple(
        OrderLine(
            key=f"service:{code}",
            mode="purchase" if code == "12" else "rental" if code == "18" else "",
            category=OTHER,
        )
        for code in given.service_types
        if code in EQUIPMENT_TYPES
    )
    phone = ""
    if plan is not None and plan.payer_contacts:
        phone = plan.payer_contacts[0].phone
    if plan is None:
        unknown = Answer(
            "items",
            "unknown",
            "No plan came back.",
            check="Ask the payer about the items.",
            phone=phone,
        )
        return Verdict(
            questions=(
                covered,
                payer,
                unknown,
                replace(unknown, code="before_delivery"),
                replace(unknown, code="patient_owes"),
                replace(unknown, code="in_network"),
                Answer("line_choice", "yes", "Nothing to choose."),
                identity,
            ),
            payer_order=order,
            other_coverage=other,
            suggestions=suggestions,
            readings=readings,
            required=rules.required,
            phone=phone,
        )
    line_benefits: list[Benefit] = []
    for line in lines:
        line_benefits += _line_benefits(
            plan, line, line.category or category_of(line.code, rules), rules
        )
    network = _network(plan, line_benefits, readings)
    no_split = _buckets(line_benefits or list(plan.benefits)) <= {"none", "not_applicable"}
    networks: tuple[Literal["in", "out", "any"], ...]
    if no_split:
        networks = ("any",)
    elif network.certainty == "yes":
        networks = ("in",)
    elif network.certainty == "no":
        networks = ("out",)
    else:
        networks = ("in", "out")
    verdict_lines = tuple(
        _line(plan, line, rules, readings, networks, given.picks.get(line.key, ""))
        for line in lines
    )
    plan_benefits = plan.benefits_for(PLAN_TYPE) or plan.benefits
    money = money_of(plan_benefits)
    # Items.
    if not verdict_lines:
        items = Answer(
            "items",
            "unknown",
            "Nothing was ordered and no equipment was asked about.",
            ("Ask with an order, or with service types 12, 18 or DM.",),
            check="Name the order or the equipment to check.",
            phone=phone,
        )
    else:
        states = [line.covered for line in verdict_lines]
        certainty: Certainty = (
            "no" if "no" in states else "unknown" if "unknown" in states else "yes"
        )
        named = [line.code or line.category.replace("_", " ") for line in verdict_lines]
        value = {
            "yes": "Every item is covered.",
            "no": "Not covered: "
            + ", ".join(n for n, s in zip(named, states, strict=True) if s == "no")
            + ".",
            "unknown": "Not known for: "
            + ", ".join(n for n, s in zip(named, states, strict=True) if s == "unknown")
            + ".",
        }[certainty]
        items = Answer(
            "items",
            certainty,
            value,
            tuple(
                f"{n}: {line.covered_words}" for n, line in zip(named, verdict_lines, strict=True)
            ),
            tuple(s for line in verdict_lines for s in line.covered_sources),
            check=""
            if certainty == "yes"
            else "Ask the payer whether each item is covered (purchase or rental).",
            phone=phone,
        )
    # Before delivery.
    if not verdict_lines:
        before = Answer(
            "before_delivery",
            "unknown",
            "Nothing to deliver was named.",
            check="Name the order to check.",
            phone=phone,
        )
    else:
        auths = [line.authorization for line in verdict_lines]
        needed = [line for line in verdict_lines if line.authorization == "yes"]
        certainty = "yes" if needed else "unknown" if "unknown" in auths else "no"
        vendor = next((line.vendor for line in needed if line.vendor is not None), None)
        if needed:
            value = "Authorization needed for " + ", ".join(
                line.code or line.category.replace("_", " ") for line in needed
            )
            if vendor is not None:
                value += f" through {vendor.name}" if vendor.name else ""
                value += f" ({vendor.phone})" if vendor.phone else ""
            value += "."
        elif certainty == "no":
            value = "Nothing needed before delivery."
        else:
            value = "The payer did not say whether authorization is needed."
        extra: list[str] = []
        for line in verdict_lines:
            label = line.code or line.category.replace("_", " ")
            if line.referral == "yes":
                extra.append(f"{label}: referral required.")
            extra += [f"{label}: limit {x}." for x in line.limits]
            extra += [f"{label}: waiting period {x}." for x in line.waiting]
            extra += [f"{label}: only at {x}." for x in line.places]
        before = Answer(
            "before_delivery",
            certainty,
            value,
            tuple(
                f"{line.code or line.category.replace('_', ' ')}: {line.authorization_words}"
                for line in verdict_lines
            )
            + tuple(extra),
            tuple(s for line in verdict_lines for s in line.authorization_sources),
            check=""
            if certainty != "unknown"
            else "Ask the payer whether the items need authorization.",
            phone=(vendor.phone if vendor and vendor.phone else phone),
        )
    # Line choice.
    unclear = [line for line in verdict_lines if line.choice != "yes"]
    choice = Answer(
        "line_choice",
        "unknown" if unclear else "yes",
        "A person picks the payer's line for: "
        + ", ".join(line.code or line.category for line in unclear)
        + "."
        if unclear
        else "Clear.",
        tuple(
            f"{line.code or line.category}: {line.choice_words}"
            for line in verdict_lines
            if line.choice_words
        ),
        tuple(c.where for line in unclear for c in line.candidates),
        check="Pick the payer's line that applies to each item shown." if unclear else "",
    )
    owes = Answer(
        "patient_owes",
        "unknown",
        "Not estimated yet.",
        check="Ask the payer for the deductible left and the co-insurance for the items.",
        phone=phone,
    )
    return Verdict(
        questions=(covered, payer, items, before, owes, network, choice, identity),
        lines=verdict_lines,
        payer_order=order,
        other_coverage=other,
        suggestions=suggestions,
        readings=readings,
        money=money,
        required=rules.required,
        phone=phone,
    )


# ---- the patient's estimate ----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EstimateLineAsk:
    key: str
    code: str
    allowed_cents: int
    coinsurance_percent: float | None
    copay_cents: int | None
    deductible_applies: bool


@dataclass(frozen=True, slots=True)
class EstimateAsk:
    """What billing's approved `patient_share` rule computes one network's estimate from."""

    network: Literal["in", "out", "any"]
    lines: tuple[EstimateLineAsk, ...]
    deductible_remaining_cents: int | None
    out_of_pocket_remaining_cents: int | None


@dataclass(frozen=True, slots=True)
class EstimateLineAnswer:
    key: str
    allowed_cents: int
    deductible_cents: int
    coinsurance_cents: int
    copay_cents: int
    patient_cents: int
    payer_cents: int


@dataclass(frozen=True, slots=True)
class EstimateAnswer:
    rule_version: int | None
    lines: tuple[EstimateLineAnswer, ...]


def estimate_asks(verdict: Verdict) -> tuple[tuple[EstimateAsk | None, dict[str, str]], ...]:
    """For each network the estimate needs: what to compute (None when nothing can be),
    and, by line, why a line has no number."""
    networks: list[Literal["in", "out", "any"]] = []
    for line in verdict.lines:
        for terms in line.terms:
            if terms.network not in networks:
                networks.append(terms.network)
    found: list[tuple[EstimateAsk | None, dict[str, str]]] = []
    for network in networks:
        left, _basis = deductible_left(verdict.money, network)
        out_of_pocket = figure(verdict.money, "out_of_pocket", network)
        lines: list[EstimateLineAsk] = []
        why: dict[str, str] = {}
        for line in verdict.lines:
            terms = next((t for t in line.terms if t.network == network), None)
            if line.covered == "no":
                why[line.key] = "Not covered: the payer pays nothing."
                continue
            if terms is None or terms.unknown:
                why[line.key] = terms.unknown if terms else "No terms for this network."
                continue
            if line.allowed_cents is None:
                why[line.key] = "No price for this item in the fee schedule."
                continue
            if terms.deductible_applies and left is None:
                why[line.key] = "The payer did not give the deductible left."
                continue
            lines.append(
                EstimateLineAsk(
                    key=line.key,
                    code=line.code,
                    allowed_cents=line.allowed_cents,
                    coinsurance_percent=float(terms.coinsurance_percent)
                    if terms.coinsurance_percent is not None
                    else None,
                    copay_cents=terms.copay_cents,
                    deductible_applies=terms.deductible_applies,
                )
            )
        ask = (
            EstimateAsk(
                network=network,
                lines=tuple(lines),
                deductible_remaining_cents=left,
                out_of_pocket_remaining_cents=out_of_pocket.remaining_cents
                if out_of_pocket
                else None,
            )
            if lines
            else None
        )
        found.append((ask, why))
    return tuple(found)


def with_estimates(
    verdict: Verdict,
    computed: Sequence[
        tuple[Literal["in", "out", "any"], EstimateAnswer | None, Mapping[str, str]]
    ],
) -> Verdict:
    """The estimate's numbers on each line, and the answer "what will the patient owe"."""
    by_line: dict[str, list[LineEstimate]] = {}
    totals: list[int | None] = []
    version: int | None = None
    for network, answer, why in computed:
        if answer is not None and answer.rule_version is not None:
            version = answer.rule_version
        known = {line.key: line for line in answer.lines} if answer else {}
        whole: int | None = 0
        for line in verdict.lines:
            found = known.get(line.key)
            if found is not None:
                by_line.setdefault(line.key, []).append(
                    LineEstimate(
                        network,
                        found.allowed_cents,
                        found.deductible_cents,
                        found.coinsurance_cents,
                        found.copay_cents,
                        found.patient_cents,
                        found.payer_cents,
                    )
                )
                whole = None if whole is None else whole + found.patient_cents
            else:
                reason = why.get(line.key, "Not estimated.")
                by_line.setdefault(line.key, []).append(
                    LineEstimate(network, line.allowed_cents, unknown=reason)
                )
                if line.covered == "no" and line.allowed_cents is not None:
                    whole = None if whole is None else whole + line.allowed_cents
                else:
                    whole = None
        totals.append(whole)
    lines = tuple(
        replace(line, estimates=tuple(by_line.get(line.key, ()))) for line in verdict.lines
    )
    ranged = len(totals) > 1
    known_totals = [t for t in totals if t is not None]
    low = min(known_totals) if known_totals and len(known_totals) == len(totals) else None
    high = max(known_totals) if known_totals and len(known_totals) == len(totals) else None
    phone = verdict.phone
    if not verdict.lines:
        deductible = figure(verdict.money, "deductible", "in")
        if deductible is not None and deductible.remaining_cents is not None:
            owes = Answer(
                "patient_owes",
                "yes",
                f"Deductible left ${deductible.remaining_cents / 100:,.2f}; "
                "nothing ordered to estimate.",
                ("The payer gave the deductible left.",),
                deductible.sources,
            )
        else:
            owes = Answer(
                "patient_owes",
                "unknown",
                "Nothing ordered, and no deductible left given.",
                check="Name the order to estimate.",
                phone=phone,
            )
    elif low is None:
        reasons = sorted({e.unknown for line in lines for e in line.estimates if e.unknown})
        owes = Answer(
            "patient_owes",
            "unknown",
            "Not known: " + " ".join(reasons) if reasons else "Not known.",
            tuple(reasons),
            tuple(s for line in lines for t in line.terms for s in t.sources),
            check="Ask the payer for the deductible left and the co-insurance or "
            "co-payment for each item.",
            phone=phone,
        )
    elif ranged and low != high and high is not None:
        owes = Answer(
            "patient_owes",
            "unknown",
            f"Between ${low / 100:,.2f} and ${high / 100:,.2f}: in or out of network is not known.",
            ("The estimate is a range until the network is known.",),
            tuple(s for line in lines for t in line.terms for s in t.sources),
            check="Ask the payer whether the provider is in network.",
            phone=phone,
        )
    else:
        owes = Answer(
            "patient_owes",
            "yes",
            f"About ${low / 100:,.2f}.",
            (
                "Estimated by the approved patient share rule"
                + (f" version {version}" if version is not None else " (the default rule)")
                + " from the payer's deductible, co-insurance and co-payment.",
            ),
            tuple(s for line in lines for t in line.terms for s in t.sources),
        )
    questions = tuple(owes if q.code == "patient_owes" else q for q in verdict.questions)
    return replace(
        verdict,
        questions=questions,
        lines=lines,
        estimate_rule_version=version,
        estimate_range=ranged and low != high,
        patient_low_cents=low,
        patient_high_cents=high,
    )


# ---- confidence -------------------------------------------------------------------------

WEIGHTS: dict[str, int] = {
    "covered": 25,
    "identity": 15,
    "payer": 15,
    "items": 15,
    "before_delivery": 10,
    "line_choice": 5,
    "in_network": 5,
    "patient_owes": 5,
    "answer_fresh": 5,
}


def scored(verdict: Verdict, *, fresh: bool) -> Verdict:
    """The confidence, 0 to 100, from how sure each answer is, with named reasons, and
    exactly what a person checks."""
    reasons: list[ConfidenceReason] = []
    scored_codes: tuple[QuestionCode, ...] = (
        "covered",
        "identity",
        "payer",
        "items",
        "before_delivery",
        "line_choice",
        "in_network",
        "patient_owes",
    )
    for code in scored_codes:
        answer = verdict.answer(code)
        certainty = answer.certainty if answer else "unknown"
        passed = certainty in ("yes", "no") if code == "before_delivery" else certainty == "yes"
        words = f"{QUESTIONS[code]} {answer.value if answer else 'Not answered.'}"
        reasons.append(ConfidenceReason(code, passed, WEIGHTS[code], words))
    reasons.append(
        ConfidenceReason(
            "answer_fresh",
            fresh,
            WEIGHTS["answer_fresh"],
            "The answer is fresh." if fresh else "The answer is older than the freshness window.",
        )
    )
    checks: list[str] = []
    for answer in verdict.questions:
        if answer.certainty == "unknown" and answer.code in verdict.required:
            words = f"{answer.question} {answer.check or answer.value}"
            if answer.phone:
                words += f" Call {answer.phone}."
            checks.append(words)
    for answer in verdict.questions:
        if answer.code in verdict.required:
            continue
        if answer.certainty != "yes" and answer.code not in ("before_delivery",) and answer.check:
            checks.append(f"{answer.question} {answer.check}")
    return replace(
        verdict,
        score=sum(r.weight for r in reasons if r.passed),
        reasons=tuple(reasons),
        what_to_check=tuple(checks),
    )


def manual_verdict(active: bool, authorization: bool | None, day: date) -> Verdict:
    """What a person recorded, as business answers: covered and authorization from them;
    the rest unknown."""
    covered = Answer(
        "covered",
        "yes" if active else "no",
        f"{'Active' if active else 'Not active'} on {day.isoformat()}, recorded by a person.",
        ("A person checked another way and recorded it.",),
        ("manual",),
    )
    before = Answer(
        "before_delivery",
        "unknown" if authorization is None else "yes" if authorization else "no",
        "Not recorded."
        if authorization is None
        else "Authorization required."
        if authorization
        else "No authorization required.",
        sources=("manual",) if authorization is not None else (),
    )
    unknown = tuple(
        Answer(code, "unknown", "Not recorded by hand.")
        for code in ("payer", "items", "patient_owes", "in_network", "identity")
    )
    return Verdict(
        questions=(
            covered,
            *unknown[:2],
            before,
            *unknown[2:],
            Answer("line_choice", "yes", "Nothing to choose."),
        ),
        manual=True,
    )
