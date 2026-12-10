"""Claim line narratives and modifier suggestions (master prompt v4, workstream 15, release C).

Billing staff report that missing or wrong narratives and modifiers cause most of their
open denials (their estimate, not measured). This proposes, per claim line, the narrative a
payer needs and the modifiers that fit, each with its reason, from facts already kept or
recorded by a person. It never invents a fact: a template that needs a fact nobody recorded
proposes nothing and names the missing fact, so a person can find it.

The rules, in plain words:

- **Off by default.** Each organization chooses `off`, `suggest` or `auto`. Off: nothing is
  proposed, nothing is checked, every claim is sent exactly as before.
- **Suggest:** proposals are listed on the claim; a person accepts or sets each aside. Only
  an accepted proposal changes a line, and only on a draft claim.
- **Auto:** a complete proposal (no missing fact, no conflict, room for the modifier) is
  applied to a draft claim's line when the claim is made or made ready. Nothing else.
- **Narrative templates** are the rule kind `claim_narrative` and **modifier rules** the kind
  `claim_modifiers`, owned by billing and kept by `rules`: versioned, scoped by item code and
  payer, and used only once the organization's approver approves a version. The platform's
  starter versions are drafts marked "needs your review".
- **Built in** are only the modifiers that follow from the line itself: RR on a rental line
  with no rental modifier, NU on a purchase of new equipment, UE on a purchase of used
  equipment (when a person recorded which). KX, GA, GZ and every payer's own modifier come
  only from the organization's approved rules.
- A narrative is sent as the line's note (NTE), which holds 80 characters; a longer one is
  flagged, never cut.
- The scrub checks `line_narrative` and `line_modifiers` are warnings, judged only when the
  organization's mode is not off. A payer's `claim_scrub` rule set can make either an error.

Nothing here is a clinical judgement: insulin treatment, documentation met and an ABN on
file are facts a person records from the patient's documents ("yes", "no" or not known).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal, cast, get_args
from uuid import UUID

from connect.modules.billing.domain.claims import RENTAL_MODIFIERS
from connect.modules.billing.domain.pricing import PURCHASE, RENTAL
from connect.platform.common.errors import ValidationError

OWNER = "billing"

Mode = Literal["off", "suggest", "auto"]
MODES: tuple[Mode, ...] = get_args(Mode)
MODE_LABEL: dict[Mode, str] = {
    "off": "Off: nothing is proposed or checked",
    "suggest": "Suggest: a person accepts each proposal",
    "auto": "Apply: complete proposals are applied to draft claims",
}

Situation = Literal[
    "", "new_setup", "existing_owner", "supplier_transfer", "replacement", "resupply"
]
SITUATIONS: tuple[Situation, ...] = get_args(Situation)
SITUATION_LABEL: dict[Situation, str] = {
    "": "Not known",
    "new_setup": "New setup of new equipment",
    "existing_owner": "Patient already owns the base equipment",
    "supplier_transfer": "New to us; equipment from another supplier",
    "replacement": "Replacement of the base equipment",
    "resupply": "Resupply",
}

BaseSource = Literal["", "our_delivery", "patient_reported", "prior_supplier", "document"]
BASE_SOURCES: tuple[BaseSource, ...] = get_args(BaseSource)
BASE_SOURCE_LABEL: dict[BaseSource, str] = {
    "": "Not known",
    "our_delivery": "Our delivery",
    "patient_reported": "Patient reported",
    "prior_supplier": "Prior supplier",
    "document": "A document",
}

Condition = Literal["", "new", "used"]
CONDITIONS: tuple[Condition, ...] = get_args(Condition)

Tri = Literal["", "yes", "no"]
"""A documented fact: yes, no, or not known (empty). Not known is never read as no."""
TRIS: tuple[Tri, ...] = get_args(Tri)

TRI_FACTS: tuple[str, ...] = (
    "documentation_met",
    "abn_on_file",
    "expected_denial",
    "insulin_treated",
)
"""The yes/no facts a rule may test, as a person records them from the documents."""
TRI_FACT_LABEL: dict[str, str] = {
    "documentation_met": "The payer's documentation requirements are met",
    "abn_on_file": "A signed ABN is on file",
    "expected_denial": "The payer is expected to deny the item",
    "insulin_treated": "The patient is insulin treated",
}

MAX_NOTE = 80
"""A line note (NTE) holds 80 characters."""
MAX_SERIAL = 60
MAX_PERIOD = 40
MAX_TEMPLATES = 30
MAX_RULES = 40
MAX_LABEL = 120
MAX_REASON = 300
MAX_TEMPLATE_TEXT = 300
MAX_LIST = 50
MAX_MODIFIERS = 4

_CODE = re.compile(r"^[A-Z0-9]{1,10}$")
_MODIFIER = re.compile(r"^[A-Z0-9]{2}$")
_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")

NARRATIVE_RULES = "claim_narrative"
"""The kind of rule set, owned by billing, that holds the narrative templates."""
MODIFIER_RULES = "claim_modifiers"
"""The kind of rule set, owned by billing, that holds the modifier rules."""
CODING_SCOPE = ("code", "payer_id")
"""An item code is the most telling: a template for a code and a payer wins over either."""

PLACEHOLDERS: dict[str, str] = {
    "code": "The line's item code",
    "service_from": "The line's first service day",
    "rental_month": "The rental month of the line",
    "order_type": "The order's type",
    "situation": "The situation in words",
    "base_code": "The base equipment's item code",
    "base_serial": "The base equipment's serial number",
    "base_acquired": "When the base equipment was acquired: the date, else the period",
    "base_source": "Where the base equipment fact came from",
    "insulin_treated": "Insulin treated or not, from the documents",
}
"""What a template may name in braces, such as `{base_serial}`."""


# ---- the facts of an order ----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CodingFacts:
    """What a person recorded (or confirmed from history) for an order's narratives and
    modifiers. Sealed where it is kept: it may hold clinical facts."""

    tenant_id: UUID
    order_id: UUID
    situation: Situation = ""
    base_code: str = ""
    base_serial: str = ""
    base_acquired_on: date | None = None
    base_acquired_period: str = ""
    """Only when the exact day is not known, in the words of the source ("about 2019")."""
    base_source: BaseSource = ""
    item_condition: Condition = ""
    documentation_met: Tri = ""
    abn_on_file: Tri = ""
    expected_denial: Tri = ""
    insulin_treated: Tri = ""
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    def tri(self, name: str) -> Tri:
        return cast(Tri, getattr(self, name)) if name in TRI_FACTS else ""

    def data(self) -> dict[str, Any]:
        return {
            "situation": self.situation,
            "base_code": self.base_code,
            "base_serial": self.base_serial,
            "base_acquired_on": self.base_acquired_on.isoformat()
            if self.base_acquired_on
            else None,
            "base_acquired_period": self.base_acquired_period,
            "base_source": self.base_source,
            "item_condition": self.item_condition,
            **{name: getattr(self, name) for name in TRI_FACTS},
        }


def _choice[T: str](value: object, choices: Sequence[T], what: str) -> T:
    for choice in choices:
        if choice == (value or ""):
            return choice
    raise ValidationError(f"{value} is not a {what}")


def mode_of(value: object) -> Mode:
    for mode in MODES:
        if mode == value:
            return mode
    raise ValidationError("choose off, suggest or auto")


def tri_of(value: object) -> Tri:
    return _choice(value, TRIS, "yes, no or empty answer")


def clean_code(value: object) -> str:
    code = "".join(str(value or "").split()).upper()
    if code and not _CODE.match(code):
        raise ValidationError(f"{code[:12]} is not an item code")
    return code


def clean_facts(facts: CodingFacts, today: date) -> CodingFacts:
    serial = " ".join(facts.base_serial.split())
    period = " ".join(facts.base_acquired_period.split())
    if len(serial) > MAX_SERIAL:
        raise ValidationError(f"a serial number is at most {MAX_SERIAL} characters")
    if len(period) > MAX_PERIOD:
        raise ValidationError(f"the acquisition period is at most {MAX_PERIOD} characters")
    if facts.base_acquired_on is not None and facts.base_acquired_on > today:
        raise ValidationError("the base equipment cannot have been acquired in the future")
    return CodingFacts(
        tenant_id=facts.tenant_id,
        order_id=facts.order_id,
        situation=_choice(facts.situation, SITUATIONS, "situation"),
        base_code=clean_code(facts.base_code),
        base_serial=serial,
        base_acquired_on=facts.base_acquired_on,
        base_acquired_period="" if facts.base_acquired_on is not None else period,
        base_source=_choice(facts.base_source, BASE_SOURCES, "source of the base equipment"),
        item_condition=_choice(facts.item_condition, CONDITIONS, "new or used choice"),
        documentation_met=tri_of(facts.documentation_met),
        abn_on_file=tri_of(facts.abn_on_file),
        expected_denial=tri_of(facts.expected_denial),
        insulin_treated=tri_of(facts.insulin_treated),
        updated_at=facts.updated_at,
        updated_by=facts.updated_by,
    )


def facts_from(tenant_id: UUID, order_id: UUID, data: Mapping[str, Any]) -> CodingFacts:
    """The facts as kept (a sealed JSON object), read back. Unknown names are ignored."""
    acquired = data.get("base_acquired_on")
    return CodingFacts(
        tenant_id=tenant_id,
        order_id=order_id,
        situation=cast(Situation, data.get("situation") or ""),
        base_code=str(data.get("base_code") or ""),
        base_serial=str(data.get("base_serial") or ""),
        base_acquired_on=date.fromisoformat(acquired) if isinstance(acquired, str) else None,
        base_acquired_period=str(data.get("base_acquired_period") or ""),
        base_source=cast(BaseSource, data.get("base_source") or ""),
        item_condition=cast(Condition, data.get("item_condition") or ""),
        documentation_met=cast(Tri, data.get("documentation_met") or ""),
        abn_on_file=cast(Tri, data.get("abn_on_file") or ""),
        expected_denial=cast(Tri, data.get("expected_denial") or ""),
        insulin_treated=cast(Tri, data.get("insulin_treated") or ""),
    )


@dataclass(frozen=True, slots=True)
class FoundEquipment:
    """Base equipment found in the patient's own history: an earlier delivered order's item.
    Shown to a person to confirm; never recorded on its own."""

    order_id: UUID
    order_number: str
    code: str
    serial: str = ""
    delivered_on: date | None = None


# ---- rules: when a template or a modifier applies -----------------------------------------


@dataclass(frozen=True, slots=True)
class When:
    """Every list that is not empty must hold the line's value; every fact named must have
    the value given. Nothing named: always."""

    situations: tuple[str, ...] = ()
    price_types: tuple[str, ...] = ()
    order_types: tuple[str, ...] = ()
    service_kinds: tuple[str, ...] = ()
    """From the order type's profile (t_0095): equipment or service."""
    plans: tuple[str, ...] = ()
    """The plan number the claim is routed by (t_0095)."""
    facts: Mapping[str, str] = field(default_factory=dict[str, str])

    def data(self) -> dict[str, Any]:
        found: dict[str, Any] = {}
        for name in ("situations", "price_types", "order_types", "service_kinds", "plans"):
            if getattr(self, name):
                found[name] = list(getattr(self, name))
        if self.facts:
            found["facts"] = dict(self.facts)
        return found


@dataclass(frozen=True, slots=True)
class Template:
    key: str
    label: str
    text: str
    when: When = field(default_factory=When)


@dataclass(frozen=True, slots=True)
class NarrativeRules:
    templates: tuple[Template, ...] = ()
    required: bool = False
    """The payer needs a narrative on this code: the scrub warns when a line has none."""
    starter: bool = False
    """Copied from the platform's starter: needs the organization's review until approved."""


@dataclass(frozen=True, slots=True)
class ModifierRule:
    modifier: str
    reason: str
    when: When = field(default_factory=When)


@dataclass(frozen=True, slots=True)
class ModifierRules:
    rules: tuple[ModifierRule, ...] = ()
    starter: bool = False


def _strings(value: object, what: str, *, upper: bool = False) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list | tuple):
        raise ValidationError(f"{what} is a list")
    found: list[str] = []
    for item in cast(Sequence[object], value):
        text = " ".join(str(item or "").split())
        text = text.upper() if upper else text
        if not text:
            continue
        if len(text) > 60:
            raise ValidationError(f"a value of {what} is at most 60 characters")
        if text not in found:
            found.append(text)
    if len(found) > MAX_LIST:
        raise ValidationError(f"{what} names at most {MAX_LIST} values")
    return tuple(found)


def clean_when(raw: object) -> When:
    if raw is None:
        return When()
    if not isinstance(raw, Mapping):
        raise ValidationError("`when` is an object")
    data = cast(Mapping[str, Any], raw)
    unknown = set(data) - {
        "situations",
        "price_types",
        "order_types",
        "service_kinds",
        "plans",
        "facts",
    }
    if unknown:
        raise ValidationError(f"`when` cannot name {', '.join(sorted(unknown))}")
    situations = _strings(data.get("situations"), "situations")
    for situation in situations:
        _choice(situation, SITUATIONS[1:], "situation")
    facts_raw = data.get("facts") or {}
    if not isinstance(facts_raw, Mapping):
        raise ValidationError("`facts` is an object of yes or no answers")
    facts: dict[str, str] = {}
    for name, value in cast(Mapping[str, object], facts_raw).items():
        if name == "item_condition":
            facts[name] = _choice(value, CONDITIONS[1:], "new or used choice")
            continue
        if name not in TRI_FACTS:
            raise ValidationError(f"{name} is not a fact a rule can test")
        facts[name] = _choice(value, TRIS[1:], "yes or no answer")
    return When(
        situations=situations,
        price_types=_strings(data.get("price_types"), "price types", upper=True),
        order_types=_strings(data.get("order_types"), "order types", upper=True),
        service_kinds=_strings(data.get("service_kinds"), "service kinds"),
        plans=_strings(data.get("plans"), "plans", upper=True),
        facts=facts,
    )


def _text(value: object, what: str, limit: int) -> str:
    text = " ".join(str(value or "").split())
    if not text:
        raise ValidationError(f"write the {what}")
    if len(text) > limit:
        raise ValidationError(f"the {what} is at most {limit} characters")
    return text


def clean_template_text(value: object) -> str:
    text = _text(value, "template text", MAX_TEMPLATE_TEXT)
    for name in _PLACEHOLDER.findall(text):
        if name not in PLACEHOLDERS:
            raise ValidationError(f"{{{name}}} is not a fact a template can use")
    if "{" in _PLACEHOLDER.sub("", text) or "}" in _PLACEHOLDER.sub("", text):
        raise ValidationError("a brace in a template names a fact, such as {base_serial}")
    return text


def parse_narrative_rules(body: Mapping[str, Any]) -> NarrativeRules:
    raw = body.get("templates")
    if not isinstance(raw, list) or not raw:
        raise ValidationError("name at least one template")
    if len(cast(list[object], raw)) > MAX_TEMPLATES:
        raise ValidationError(f"a rule set has at most {MAX_TEMPLATES} templates")
    templates: list[Template] = []
    for item in cast(list[object], raw):
        if not isinstance(item, Mapping):
            raise ValidationError("a template is an object")
        data = cast(Mapping[str, Any], item)
        key = str(data.get("key") or "").strip()
        if not _KEY.match(key):
            raise ValidationError(f"{key[:40]} is not a template key: small letters and _")
        if any(t.key == key for t in templates):
            raise ValidationError(f"the template key {key} is used twice")
        templates.append(
            Template(
                key=key,
                label=_text(data.get("label"), "template's name", MAX_LABEL),
                text=clean_template_text(data.get("text")),
                when=clean_when(data.get("when")),
            )
        )
    return NarrativeRules(
        templates=tuple(templates),
        required=bool(body.get("required", False)),
        starter=bool(body.get("starter", False)),
    )


def narrative_body(rules: NarrativeRules) -> dict[str, Any]:
    return {
        "templates": [
            {"key": t.key, "label": t.label, "text": t.text, "when": t.when.data()}
            for t in rules.templates
        ],
        "required": rules.required,
        "starter": rules.starter,
    }


def clean_narrative_rules(body: Mapping[str, Any]) -> dict[str, Any]:
    """The body of a `claim_narrative` rule set, cleaned."""
    return narrative_body(parse_narrative_rules(body))


def parse_modifier_rules(body: Mapping[str, Any]) -> ModifierRules:
    raw = body.get("rules")
    if not isinstance(raw, list) or not raw:
        raise ValidationError("name at least one modifier rule")
    if len(cast(list[object], raw)) > MAX_RULES:
        raise ValidationError(f"a rule set has at most {MAX_RULES} modifier rules")
    rules: list[ModifierRule] = []
    for item in cast(list[object], raw):
        if not isinstance(item, Mapping):
            raise ValidationError("a modifier rule is an object")
        data = cast(Mapping[str, Any], item)
        modifier = "".join(str(data.get("modifier") or "").split()).upper()
        if not _MODIFIER.match(modifier):
            raise ValidationError(f"{modifier[:8]} is not a modifier: two letters or digits")
        rules.append(
            ModifierRule(
                modifier=modifier,
                reason=_text(data.get("reason"), "reason", MAX_REASON),
                when=clean_when(data.get("when")),
            )
        )
    return ModifierRules(rules=tuple(rules), starter=bool(body.get("starter", False)))


def modifier_body(rules: ModifierRules) -> dict[str, Any]:
    return {
        "rules": [
            {"modifier": r.modifier, "reason": r.reason, "when": r.when.data()} for r in rules.rules
        ],
        "starter": rules.starter,
    }


def clean_modifier_rules(body: Mapping[str, Any]) -> dict[str, Any]:
    """The body of a `claim_modifiers` rule set, cleaned."""
    return modifier_body(parse_modifier_rules(body))


def clean_scope_value(name: str, value: str) -> str:
    return clean_code(value) if name == "code" else value.strip()


_WHEN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "situations": {"type": "array", "items": {"enum": list(SITUATIONS[1:])}},
        "price_types": {"type": "array", "items": {"type": "string"}},
        "order_types": {"type": "array", "items": {"type": "string"}},
        "service_kinds": {"type": "array", "items": {"enum": ["equipment", "service"]}},
        "plans": {"type": "array", "items": {"type": "string"}},
        "facts": {
            "type": "object",
            "properties": {
                **{name: {"enum": ["yes", "no"]} for name in TRI_FACTS},
                "item_condition": {"enum": ["new", "used"]},
            },
        },
    },
}
NARRATIVE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["templates"],
    "properties": {
        "templates": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["key", "label", "text"],
                "properties": {
                    "key": {"type": "string"},
                    "label": {"type": "string"},
                    "text": {
                        "type": "string",
                        "description": "Facts in braces: " + ", ".join(sorted(PLACEHOLDERS)),
                    },
                    "when": _WHEN_SCHEMA,
                },
            },
        },
        "required": {"type": "boolean"},
        "starter": {"type": "boolean"},
    },
}
MODIFIER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["rules"],
    "properties": {
        "rules": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["modifier", "reason"],
                "properties": {
                    "modifier": {"type": "string", "pattern": "^[A-Z0-9]{2}$"},
                    "reason": {"type": "string"},
                    "when": _WHEN_SCHEMA,
                },
            },
        },
        "starter": {"type": "boolean"},
    },
}


# ---- the platform's starter versions (needs DME billing review) ---------------------------


STARTER_NOTE = "Platform starter: needs your review before it is used."


def starter_narratives() -> dict[str, Any]:
    """Starter wording for an organization to review. Not an approved policy: whether a
    payer needs a narrative, and its words, are the organization's billing lead's to decide."""
    return {
        "templates": [
            {
                "key": "base_equipment_owned",
                "label": "Supplies for base equipment the patient owns",
                "text": "PT OWNS {base_code} SN {base_serial} ACQ {base_acquired}",
                "when": {"situations": ["existing_owner", "resupply"]},
            },
            {
                "key": "supplier_transfer",
                "label": "New to us, base equipment from another supplier",
                "text": "NEW SUPPLIER PT OWNS {base_code} SN {base_serial} ACQ {base_acquired}",
                "when": {"situations": ["supplier_transfer"]},
            },
            {
                "key": "replacement",
                "label": "Replacement of base equipment",
                "text": "REPLACES {base_code} SN {base_serial} ACQ {base_acquired}",
                "when": {"situations": ["replacement"]},
            },
            {
                "key": "cgm_insulin",
                "label": "CGM supplies with documented insulin treatment",
                "text": "PT IS {insulin_treated}",
                "when": {"facts": {"insulin_treated": "yes"}},
            },
        ],
        "required": False,
        "starter": True,
    }


def starter_modifiers() -> dict[str, Any]:
    """Starter modifier rules for an organization to review. Which payers take KX, GA or GZ
    and when is the organization's billing lead's to decide; none of this is approved."""
    return {
        "rules": [
            {
                "modifier": "KX",
                "reason": "The documentation requirements are recorded as met.",
                "when": {"facts": {"documentation_met": "yes"}},
            },
            {
                "modifier": "GA",
                "reason": "A denial is expected and a signed ABN is on file.",
                "when": {"facts": {"expected_denial": "yes", "abn_on_file": "yes"}},
            },
            {
                "modifier": "GZ",
                "reason": "A denial is expected and no signed ABN is on file.",
                "when": {"facts": {"expected_denial": "yes", "abn_on_file": "no"}},
            },
        ],
        "starter": True,
    }


# ---- proposing ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LineContext:
    """One claim line and what is known around it."""

    line_id: UUID
    number: int
    code: str
    price_type: str = ""
    modifiers: tuple[str, ...] = ()
    service_from: date | None = None
    rental_month: int | None = None
    payer_id: str = ""
    plan: str = ""
    order_type: str = ""
    service_kind: str = ""
    facts: CodingFacts | None = None


def matches(when: When, line: LineContext) -> tuple[bool, tuple[str, ...]]:
    """Whether the line meets `when`, and the facts that are not known (then it does not)."""
    facts = line.facts
    situation = facts.situation if facts else ""
    checks = (
        (when.situations, situation),
        (when.price_types, line.price_type.upper()),
        (when.order_types, line.order_type.upper()),
        (when.service_kinds, line.service_kind),
        (when.plans, line.plan.upper()),
    )
    for wanted, value in checks:
        if wanted and value not in wanted:
            return False, ()
    unknown: list[str] = []
    for name, wanted in when.facts.items():
        have = (
            (facts.item_condition if facts else "")
            if name == "item_condition"
            else (facts.tri(name) if facts else "")
        )
        if not have:
            unknown.append(name)
        elif have != wanted:
            return False, ()
    return not unknown, tuple(unknown)


def _day(value: date | None) -> str:
    return value.strftime("%m/%d/%Y") if value else ""


def fact_value(name: str, line: LineContext) -> str:
    facts = line.facts
    match name:
        case "code":
            return line.code
        case "service_from":
            return _day(line.service_from)
        case "rental_month":
            return str(line.rental_month) if line.rental_month else ""
        case "order_type":
            return line.order_type
        case "situation":
            return SITUATION_LABEL[facts.situation].upper() if facts and facts.situation else ""
        case "base_code":
            return facts.base_code if facts else ""
        case "base_serial":
            return facts.base_serial if facts else ""
        case "base_acquired":
            if facts is None:
                return ""
            return _day(facts.base_acquired_on) or facts.base_acquired_period.upper()
        case "base_source":
            return (
                BASE_SOURCE_LABEL[facts.base_source].upper() if facts and facts.base_source else ""
            )
        case "insulin_treated":
            if facts is None or not facts.insulin_treated:
                return ""
            return "INSULIN TREATED" if facts.insulin_treated == "yes" else "NOT INSULIN TREATED"
        case _:
            return ""


def render(text: str, line: LineContext) -> tuple[str, tuple[str, ...]]:
    """The template with its facts filled in, or empty and the facts nobody recorded."""
    missing = tuple(dict.fromkeys(n for n in _PLACEHOLDER.findall(text) if not fact_value(n, line)))
    if missing:
        return "", missing
    return " ".join(_PLACEHOLDER.sub(lambda m: fact_value(m.group(1), line), text).split()), ()


@dataclass(frozen=True, slots=True)
class RuleRef:
    """The rule set version a proposal came from."""

    rule_set_id: UUID
    version: int


@dataclass(frozen=True, slots=True)
class NarrativeProposal:
    template_key: str
    label: str
    text: str
    """Empty when a fact is missing."""
    missing: tuple[str, ...] = ()
    rule: RuleRef | None = None

    @property
    def too_long(self) -> bool:
        return len(self.text) > MAX_NOTE

    @property
    def complete(self) -> bool:
        return bool(self.text) and not self.missing and not self.too_long

    @property
    def reason(self) -> str:
        if self.missing:
            return f"Template '{self.label}' needs: {', '.join(self.missing)}"
        if self.too_long:
            return f"Template '{self.label}': longer than the {MAX_NOTE} characters a note holds"
        return f"Template '{self.label}'"


ModifierSource = Literal["built_in", "rule"]


@dataclass(frozen=True, slots=True)
class ModifierProposal:
    modifier: str
    reason: str
    source: ModifierSource
    rule: RuleRef | None = None
    conflict: str = ""
    """Why it cannot be applied as it is (two modifiers that exclude each other, no room)."""

    @property
    def complete(self) -> bool:
        return not self.conflict


@dataclass(frozen=True, slots=True)
class LineProposals:
    line_id: UUID
    number: int
    code: str
    narrative: NarrativeProposal | None = None
    modifiers: tuple[ModifierProposal, ...] = ()
    missing: tuple[str, ...] = ()
    """Facts a rule needs that nobody recorded: the rule proposes nothing until they are."""
    narrative_required: bool = False


EXCLUSIVE: tuple[frozenset[str], ...] = (frozenset({"GA", "GZ"}), frozenset({"NU", "UE", "RR"}))
"""Modifiers that cannot sit on one line together."""


def narrative_for(
    rules: NarrativeRules | None, line: LineContext, rule: RuleRef | None = None
) -> tuple[NarrativeProposal | None, tuple[str, ...]]:
    """The first template that applies, rendered; and the facts other templates lacked."""
    if rules is None:
        return None, ()
    unknown: list[str] = []
    for template in rules.templates:
        applies, missing = matches(template.when, line)
        if not applies:
            unknown.extend(missing)
            continue
        text, lacking = render(template.text, line)
        return NarrativeProposal(template.key, template.label, text, lacking, rule), ()
    return None, tuple(dict.fromkeys(unknown))


def built_in_modifiers(line: LineContext) -> tuple[list[ModifierProposal], list[str]]:
    found: list[ModifierProposal] = []
    missing: list[str] = []
    have = set(line.modifiers)
    price_type = line.price_type.upper()
    if price_type == RENTAL and not (have & RENTAL_MODIFIERS):
        found.append(
            ModifierProposal(
                "RR", "A rental line with no rental modifier: RR marks a rental.", "built_in"
            )
        )
    if price_type == PURCHASE:
        condition = line.facts.item_condition if line.facts else ""
        if condition == "new" and "NU" not in have:
            found.append(ModifierProposal("NU", "A purchase of new equipment.", "built_in"))
        elif condition == "used" and "UE" not in have:
            found.append(ModifierProposal("UE", "A purchase of used equipment.", "built_in"))
        elif not condition and not ({"NU", "UE"} & have):
            missing.append("item_condition")
    return found, missing


def propose(
    line: LineContext,
    narratives: NarrativeRules | None,
    modifiers: ModifierRules | None,
    *,
    narrative_rule: RuleRef | None = None,
    modifier_rule: RuleRef | None = None,
) -> LineProposals:
    """Every proposal for one line, each with its reason. Pure: reads nothing, writes nothing."""
    narrative, narrative_missing = narrative_for(narratives, line, narrative_rule)
    found, missing = built_in_modifiers(line)
    missing.extend(narrative_missing)
    have = set(line.modifiers)
    if modifiers is not None:
        for rule in modifiers.rules:
            if rule.modifier in have or any(p.modifier == rule.modifier for p in found):
                continue
            applies, unknown = matches(rule.when, line)
            missing.extend(unknown)
            if applies:
                found.append(ModifierProposal(rule.modifier, rule.reason, "rule", modifier_rule))
    codes = {p.modifier for p in found} | have
    room = MAX_MODIFIERS - len(have)
    checked: list[ModifierProposal] = []
    for index, proposal in enumerate(found):
        conflict = ""
        for group in EXCLUSIVE:
            if proposal.modifier in group and len(codes & group) > 1:
                others = sorted((codes & group) - {proposal.modifier})
                conflict = f"cannot sit with {', '.join(others)} on one line"
        if not conflict and index >= room:
            conflict = f"the line already has {len(have)} of {MAX_MODIFIERS} modifiers"
        checked.append(
            ModifierProposal(
                proposal.modifier, proposal.reason, proposal.source, proposal.rule, conflict
            )
        )
    return LineProposals(
        line_id=line.line_id,
        number=line.number,
        code=line.code,
        narrative=narrative,
        modifiers=tuple(checked),
        missing=tuple(dict.fromkeys(missing)),
        narrative_required=narratives.required if narratives is not None else False,
    )


# ---- what the scrub reads -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LineCheck:
    """One line, as the scrub checks `line_narrative` and `line_modifiers` read it."""

    narrative_required: bool = False
    narrative_present: bool = False
    narrative_too_long: bool = False
    narrative_missing: tuple[str, ...] = ()
    open_modifiers: tuple[tuple[str, str], ...] = ()
    """Modifiers proposed and neither on the line nor set aside: (modifier, reason)."""


def line_check(
    proposals: LineProposals,
    *,
    narrative: str,
    dismissed: frozenset[str],
) -> LineCheck:
    """`narrative` is what the line sends today (an accepted narrative, else the fee line's
    claim note); `dismissed` the modifiers a person set aside on this line."""
    proposed = proposals.narrative
    return LineCheck(
        narrative_required=proposals.narrative_required,
        narrative_present=bool(narrative.strip()),
        narrative_too_long=len(narrative) > MAX_NOTE,
        narrative_missing=proposed.missing if proposed is not None and not narrative else (),
        open_modifiers=tuple(
            (p.modifier, p.reason) for p in proposals.modifiers if p.modifier not in dismissed
        ),
    )


# ---- denials the payer gave for a narrative or a modifier ---------------------------------


MODIFIER_DENIAL_REASONS: frozenset[str] = frozenset({"4"})
"""CARC 4: the procedure code is inconsistent with the modifier, or a modifier is missing."""
NARRATIVE_DENIAL_REASONS: frozenset[str] = frozenset({"16", "M124", "N350"})
"""CARC 16 (the claim lacks information) and remark codes about a missing description.
A starting list that needs DME billing review: a reason can have more than one cause."""


def denial_kind(reason: str) -> str:
    """`modifier`, `narrative` or empty, for a reason code such as `CO-4`."""
    number = reason.strip().upper().split("-")[-1]
    if number in MODIFIER_DENIAL_REASONS:
        return "modifier"
    if number in NARRATIVE_DENIAL_REASONS:
        return "narrative"
    return ""
