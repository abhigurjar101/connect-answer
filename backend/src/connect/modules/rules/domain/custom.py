"""Custom checks a client builds without a code release, from approved building blocks.

A custom check is a rule set of the kind `custom_check`, owned by `rules`: written as a
draft in the Check Studio and approved by the organization's approver through the rule
set flow, like any other rule. Its body is structured data, never code: building blocks
over named fields from a fixed list (`FIELDS`). Each approved version is kept; the newest
in force applies.

- `date_compare`: one date before, after, on or within some days of another.
- `number_calc`: a sum, difference or product of number fields compared with a number.
- `field_compare`: one field equal to (or different from) another, for example the same
  value read from two documents.

Wave 2 (master prompt v4, workstream 15) adds, beside them:

- `field_present`: a field is filled in (or is empty).
- `field_equals`: a field equals one of the values the check names (or none of them).
- `count`: how many of the order's items (optionally only some item codes), or of its
  documents (optionally only some kinds), compared with a number.
- `name_match`: two names, for example the patient's name on the prescription and on the
  patient's record, the same once case, punctuation, accents and spacing are set aside.

A check may join up to eight blocks with `all` (every block passes) or `any` (one does),
instead of one block. A check may name the status move it runs on (`runs_on`): it then
runs in the order checks of that move at its severity, an error stopping the move like any
other order check. With no `runs_on` it is shown on the order only, as before.

A value that is missing is never read as a pass: the result is "needs review" for a person.
The result says which fields it read, never their values, so no PHI leaves the check.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal, cast, get_args

from connect.modules.rules.domain.rules import RuleKind
from connect.modules.rules.domain.scope_keys import (
    DELIVERY_TYPE,
    PATIENT_COUNTY,
    PATIENT_STATE,
    PAYER_CLASS,
    unknown_keys,
    with_shared,
)
from connect.platform.common.errors import ValidationError

OWNER = "rules"
CUSTOM_CHECK = "custom_check"
CUSTOM_SCOPE: tuple[str, ...] = with_shared(
    (
        "check",
        "hcpcs",
        "payer_id",
        "order_type",
        "plan_id",
        "contract_id",
        "branch_id",
    )
)
"""The check's own key (each custom check is versioned on its own) and where it applies.
Wave 3 adds a payer's plan (its code), a contract (its id) and a branch (its id), after the
others so a set naming the first keys ranks as before. GF1 appends the shared keys (payer
class, the patient's home state and county, the delivery type) after those."""
CUSTOM_REQUIRED: tuple[str, ...] = ("check",)

FieldType = Literal["date", "number", "text"]
BlockType = Literal[
    "date_compare",
    "number_calc",
    "field_compare",
    "field_present",
    "field_equals",
    "count",
    "name_match",
]
BLOCK_TYPES: tuple[BlockType, ...] = get_args(BlockType)
BLOCK_LABEL: dict[str, str] = {
    "date_compare": "Date comparison",
    "number_calc": "Number calculation",
    "field_compare": "Field comparison across documents",
    "field_present": "Field is filled in",
    "field_equals": "Field equals a value",
    "count": "Count of items or documents",
    "name_match": "Name matches across documents",
}
DateOp = Literal["before", "on_or_before", "after", "on_or_after", "within_days"]
DATE_OPS: tuple[DateOp, ...] = get_args(DateOp)
CalcOp = Literal["sum", "difference", "product"]
CALC_OPS: tuple[CalcOp, ...] = get_args(CalcOp)
CompareOp = Literal["at_most", "at_least", "equals"]
COMPARE_OPS: tuple[CompareOp, ...] = get_args(CompareOp)
MatchOp = Literal["equal", "equal_ignoring_case", "different"]
MATCH_OPS: tuple[MatchOp, ...] = get_args(MatchOp)
JoinOp = Literal["all", "any"]
JOIN_OPS: tuple[JoinOp, ...] = get_args(JoinOp)
CountOf = Literal["order.items", "documents"]
COUNT_OF: tuple[CountOf, ...] = get_args(CountOf)
COUNT_LABEL: dict[str, str] = {
    "order.items": "Items on the order (each line once, whatever its quantity)",
    "documents": "Documents on the order",
}
RUNS_ON: tuple[str, ...] = ("open", "on_hold", "done", "cancelled")
"""The status moves a custom check may run on (the order statuses)."""
TRIGGER_EVENTS: tuple[str, ...] = ("order_moved", "claim_ready")
"""Events a custom check may also run on (wave 3): any status move of an order, and a claim
of the order made ready. A run on an event is recorded for review; it never stops or
changes anything."""
TRIGGER_SCHEDULES: tuple[str, ...] = ("daily", "weekly")
"""Schedules a custom check may also run on, over the organization's open orders, recorded
for review only."""
MAX_TRIGGERS = 4
MAX_TIMEOUT = 120
MAX_RETRY = 3
Outcome = Literal["pass", "fail", "needs_review"]
Severity = Literal["warning", "error"]

DOCUMENT_KINDS: tuple[str, ...] = (
    "prescription",
    "cmn",
    "chart_notes",
    "study",
    "face_sheet",
    "insurance",
    "signed_form",
)
DOCUMENT_FIELDS: dict[str, FieldType] = {
    "patient_first_name": "text",
    "patient_last_name": "text",
    "patient_dob": "date",
    "member_id": "text",
    "group_number": "text",
    "physician_npi": "text",
    "physician_name": "text",
    "pcp_npi": "text",
    "signed_date": "date",
    "order_date": "date",
}
"""Intake's field names (`intake/domain/fields.py`) a document's value is read under."""

FIELDS: dict[str, tuple[FieldType, str]] = {
    "order.order_date": ("date", "The order date"),
    "order.needed_date": ("date", "The day the order is needed"),
    "order.item_count": ("number", "How many items the order has"),
    "order.item_quantity_total": ("number", "The quantity of all items together"),
    "order.charge_total_cents": ("number", "The order's charges, in cents"),
    "intake.signed_date": ("date", "The signature date Intake read from the prescription"),
    "intake.authorization_expires": ("date", "When the authorization Intake found ends"),
    "delivery.delivered_on": ("date", "The day the order was delivered"),
    "today": ("date", "Today"),
    "patient.first_name": ("text", "The patient's first name on the patient's record"),
    "patient.last_name": ("text", "The patient's last name on the patient's record"),
    "patient.dob": ("date", "The patient's date of birth on the patient's record"),
    "order.prescriber_npi": ("text", "The ordering doctor's NPI on the order"),
    "order.order_type": ("text", "The order's type (its code)"),
    # GF1: the payer's class and the patient facts, worked out when the check runs.
    "payer.class": ("text", "The payer's class (a code of your payer class list)"),
    "patient.age_years": (
        "number",
        "The patient's age in whole years on the service date (delivered, else needed,"
        " else order date)",
    ),
    "patient.state": ("text", "The two-letter state of the patient's home address"),
    "patient.county": ("text", "The county of the patient's home address"),
    "patient.zip": ("text", "The first five digits of the patient's home ZIP code"),
    "delivery.type": ("text", "How the order reaches the patient (courier, shipment, pickup)"),
    **{
        f"documents.{kind}.{name}": (kind_type, f"{name.replace('_', ' ')} on the {kind}")
        for kind in DOCUMENT_KINDS
        for name, kind_type in DOCUMENT_FIELDS.items()
    },
}
"""Every field a building block may read, with its type and a plain-English name."""

MAX_LABEL = 200
MAX_TERMS = 8
MAX_BLOCKS = 8
MAX_VALUES = 20
_KEY = re.compile(r"^[a-z][a-z0-9_]{1,59}$")

Value = str | float | date | tuple[str, ...] | None
"""A field's value. The counts read lists the host gives under `COUNT_OF`'s names: the
item codes of the order's lines and the kinds of its documents."""


@dataclass(frozen=True, slots=True)
class CustomResult:
    key: str
    label: str
    outcome: Outcome
    severity: Severity
    detail: str
    fields: tuple[str, ...]


def _text(value: object, what: str, limit: int = MAX_LABEL) -> str:
    text = " ".join(str(value or "").split())
    if not text:
        raise ValidationError(f"name the {what}")
    if len(text) > limit:
        raise ValidationError(f"the {what} is at most {limit} characters")
    return text


def _field(value: object, want: FieldType | None = None) -> str:
    name = str(value or "").strip()
    if name not in FIELDS:
        raise ValidationError(f"{name or 'a field'} is not a field a check can read")
    if want is not None and FIELDS[name][0] != want:
        raise ValidationError(f"{name} is not a {want}")
    return name


def _choice(value: object, choices: tuple[str, ...], what: str) -> str:
    text = str(value or "").strip()
    if text not in choices:
        raise ValidationError(f"choose the {what}: {', '.join(choices)}")
    return text


def _number(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValidationError(f"the {what} is a number")
    try:
        return float(value)
    except ValueError:
        raise ValidationError(f"the {what} is a number") from None


def _clean_values(name: str, raw: object) -> list[str]:
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list) or not raw:
        raise ValidationError("name the values the field may equal")
    values = list(
        dict.fromkeys(_text(v, "value", 100) for v in cast(list[Any], raw) if str(v).strip())
    )
    if not values:
        raise ValidationError("name the values the field may equal")
    if len(values) > MAX_VALUES:
        raise ValidationError(f"at most {MAX_VALUES} values")
    if FIELDS[name][0] == "date":
        for v in values:
            if _date(v) is None:
                raise ValidationError(f"{v} is not a date (YYYY-MM-DD)")
    if FIELDS[name][0] == "number":
        for v in values:
            _number(v, "value")
    return values


def _clean_count(block: Mapping[str, Any]) -> dict[str, Any]:
    of = _choice(block.get("of"), COUNT_OF, "what to count")
    raw_codes = block.get("codes") or []
    if not isinstance(raw_codes, list):
        raise ValidationError("the codes are a list")
    codes = list(
        dict.fromkeys(
            str(c).strip().upper() if of == "order.items" else str(c).strip().lower()
            for c in cast(list[Any], raw_codes)
            if str(c).strip()
        )
    )
    if len(codes) > MAX_VALUES:
        raise ValidationError(f"at most {MAX_VALUES} codes")
    if of == "documents":
        for c in codes:
            if c not in DOCUMENT_KINDS:
                raise ValidationError(f"{c} is not a document kind")
    value = _number(block.get("value"), "value to compare with")
    if value < 0 or value != int(value):
        raise ValidationError("a count is compared with a whole number")
    return {
        "type": "count",
        "of": of,
        "codes": codes,
        "compare": _choice(block.get("compare"), COMPARE_OPS, "comparison"),
        "value": int(value),
    }


def clean_block(block: Mapping[str, Any]) -> dict[str, Any]:
    kind = _choice(block.get("type"), BLOCK_TYPES, "building block")
    if kind == "date_compare":
        op = _choice(block.get("op"), DATE_OPS, "comparison")
        cleaned: dict[str, Any] = {
            "type": kind,
            "left": _field(block.get("left"), "date"),
            "op": op,
            "right": _field(block.get("right"), "date"),
        }
        if op == "within_days":
            days = int(_number(block.get("days"), "number of days"))
            if not 0 <= days <= 3650:
                raise ValidationError("the days are 0 to 3650")
            cleaned["days"] = days
        return cleaned
    if kind == "number_calc":
        terms = block.get("terms")
        if not isinstance(terms, list) or not terms:
            raise ValidationError("name the number fields to work with")
        named = [_field(t, "number") for t in cast(list[Any], terms)]
        if len(named) > MAX_TERMS:
            raise ValidationError(f"at most {MAX_TERMS} fields")
        return {
            "type": kind,
            "terms": named,
            "calc": _choice(block.get("calc") or "sum", CALC_OPS, "calculation"),
            "compare": _choice(block.get("compare"), COMPARE_OPS, "comparison"),
            "value": _number(block.get("value"), "value to compare with"),
        }
    if kind == "field_present":
        return {
            "type": kind,
            "field": _field(block.get("field")),
            "present": block.get("present", True) is not False,
        }
    if kind == "field_equals":
        name = _field(block.get("field"))
        return {
            "type": kind,
            "field": name,
            "values": _clean_values(name, block.get("values")),
            "match": _choice(block.get("match") or "equal", MATCH_OPS, "match"),
        }
    if kind == "count":
        return _clean_count(block)
    if kind == "name_match":
        left = _field(block.get("left"), "text")
        right = _field(block.get("right"), "text")
        if left == right:
            raise ValidationError("compare two different fields")
        return {"type": kind, "left": left, "right": right}
    left = _field(block.get("left"))
    right = _field(block.get("right"))
    if FIELDS[left][0] != FIELDS[right][0]:
        raise ValidationError("compare two fields of the same type")
    if left == right:
        raise ValidationError("compare two different fields")
    return {
        "type": kind,
        "left": left,
        "right": right,
        "match": _choice(block.get("match") or "equal", MATCH_OPS, "match"),
    }


def clean_custom_check(body: Mapping[str, Any]) -> dict[str, Any]:
    """The body of a `custom_check` rule set, cleaned: one `block`, or up to eight `blocks`
    joined by `all` or `any`; and, when given, the status move it runs on."""
    key = str(body.get("key") or "").strip()
    if not _KEY.match(key):
        raise ValidationError("a check's key is lowercase letters, digits and _ (2 to 60)")
    stage = body.get("stage")
    if not isinstance(stage, int) or isinstance(stage, bool) or not 1 <= stage <= 7:
        raise ValidationError("a stage is 1 to 7")
    block = body.get("block")
    blocks = body.get("blocks")
    cleaned: dict[str, Any] = {
        "key": key,
        "label": _text(body.get("label"), "check"),
        "stage": stage,
        "severity": _choice(body.get("severity") or "warning", ("warning", "error"), "severity"),
    }
    if blocks is not None and block is None:
        if not isinstance(blocks, list) or not blocks:
            raise ValidationError("choose at least one building block")
        listed = cast(list[Any], blocks)
        if len(listed) > MAX_BLOCKS:
            raise ValidationError(f"at most {MAX_BLOCKS} building blocks")
        if not all(isinstance(b, dict) for b in listed):
            raise ValidationError("each building block is an object")
        cleaned["blocks"] = [clean_block(cast(dict[str, Any], b)) for b in listed]
        cleaned["join"] = _choice(body.get("join") or "all", JOIN_OPS, "join (all or any)")
    elif isinstance(block, dict):
        cleaned["block"] = clean_block(cast(dict[str, Any], block))
    else:
        raise ValidationError("choose a building block")
    when = str(body.get("runs_on") or "").strip()
    if when:
        cleaned["runs_on"] = _choice(when, RUNS_ON, "status move it runs on")
    cleaned.update(_clean_execution(body))
    cleaned["description"] = " ".join(str(body.get("description") or "").split())[:1000]
    cleaned["cloned_from"] = str(body.get("cloned_from") or "")[:80]
    return cleaned


def _clean_triggers(raw: object) -> list[dict[str, str]]:
    if not isinstance(raw, list):
        raise ValidationError("the triggers are a list")
    listed = cast(list[Any], raw)
    if len(listed) > MAX_TRIGGERS:
        raise ValidationError(f"at most {MAX_TRIGGERS} triggers")
    found: list[dict[str, str]] = []
    for entry in listed:
        if not isinstance(entry, dict):
            raise ValidationError("each trigger names an event or a schedule")
        item = cast(dict[str, Any], entry)
        if item.get("event"):
            trigger = {"event": _choice(item.get("event"), TRIGGER_EVENTS, "event")}
        elif item.get("schedule"):
            trigger = {"schedule": _choice(item.get("schedule"), TRIGGER_SCHEDULES, "schedule")}
        else:
            raise ValidationError("each trigger names an event or a schedule")
        if trigger not in found:
            found.append(trigger)
    return found


def _whole(value: object, what: str, low: int, high: int) -> int:
    number = _number(value, what)
    if number != int(number) or not low <= number <= high:
        raise ValidationError(f"the {what} is a whole number from {low} to {high}")
    return int(number)


def _clean_execution(body: Mapping[str, Any]) -> dict[str, Any]:
    """Wave 3's optional parts of a check's definition, kept only when given, so a body
    written before them is cleaned exactly as before: the events and schedules it also runs
    on, how long one run may take, how many times a run that could not finish is tried
    again, and whether a failure on an event or a schedule raises a "Needs you" item."""
    found: dict[str, Any] = {}
    if body.get("triggers") not in (None, []):
        found["triggers"] = _clean_triggers(body.get("triggers"))
    if body.get("timeout_seconds") is not None:
        found["timeout_seconds"] = _whole(
            body.get("timeout_seconds"), "time limit in seconds", 1, MAX_TIMEOUT
        )
    if body.get("retry") is not None:
        found["retry"] = _whole(body.get("retry"), "number of retries", 0, MAX_RETRY)
    if body.get("escalate") is not None:
        found["escalate"] = body.get("escalate") is True
    return found


def triggers_of(body: Mapping[str, Any]) -> tuple[dict[str, str], ...]:
    """The events and schedules the check also runs on (empty: none)."""
    return tuple(cast(list[dict[str, str]], body.get("triggers") or []))


def runs_on_event(body: Mapping[str, Any], event: str) -> bool:
    return any(t.get("event") == event for t in triggers_of(body))


def runs_on_schedule(body: Mapping[str, Any], schedule: str) -> bool:
    return any(t.get("schedule") == schedule for t in triggers_of(body))


_BLOCK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["type"],
    "properties": {
        "type": {"enum": list(BLOCK_TYPES)},
        "left": {"enum": list(FIELDS)},
        "right": {"enum": list(FIELDS)},
        "field": {"enum": list(FIELDS)},
        "op": {"enum": list(DATE_OPS)},
        "days": {"type": "integer"},
        "terms": {"type": "array", "items": {"enum": list(FIELDS)}},
        "calc": {"enum": list(CALC_OPS)},
        "compare": {"enum": list(COMPARE_OPS)},
        "value": {"type": "number"},
        "match": {"enum": list(MATCH_OPS)},
        "present": {"type": "boolean"},
        "values": {"type": "array", "items": {"type": "string"}},
        "of": {"enum": list(COUNT_OF)},
        "codes": {"type": "array", "items": {"type": "string"}},
    },
}

CUSTOM_CHECK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["key", "label", "stage"],
    "properties": {
        "key": {"type": "string", "pattern": _KEY.pattern},
        "label": {"type": "string"},
        "stage": {"type": "integer", "minimum": 1, "maximum": 7},
        "severity": {"enum": ["warning", "error"]},
        "description": {"type": "string"},
        "block": _BLOCK_SCHEMA,
        "blocks": {"type": "array", "maxItems": MAX_BLOCKS, "items": _BLOCK_SCHEMA},
        "join": {"enum": list(JOIN_OPS)},
        "runs_on": {"enum": list(RUNS_ON)},
        "triggers": {
            "type": "array",
            "maxItems": MAX_TRIGGERS,
            "items": {
                "type": "object",
                "properties": {
                    "event": {"enum": list(TRIGGER_EVENTS)},
                    "schedule": {"enum": list(TRIGGER_SCHEDULES)},
                },
            },
        },
        "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": MAX_TIMEOUT},
        "retry": {"type": "integer", "minimum": 0, "maximum": MAX_RETRY},
        "escalate": {"type": "boolean"},
    },
}


def _date(value: object) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _num(value: Value) -> float | None:
    if isinstance(value, bool) or value is None or isinstance(value, (date, tuple)):
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _missing(names: list[str]) -> str:
    return "not known: " + ", ".join(names)


def _filled(value: Value) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, tuple):
        return bool(value)
    return True


def _equal(name: str, value: Value, wanted: str, match: str) -> bool:
    kind = FIELDS[name][0]
    if kind == "date":
        got = _date(value)
        return got is not None and got == _date(wanted)
    if kind == "number":
        got = _num(value)
        try:
            return got is not None and abs(got - float(wanted)) < 1e-9
        except ValueError:
            return False
    a, b = str(value).strip(), wanted.strip()
    if match in ("equal_ignoring_case", "different"):
        return " ".join(a.lower().split()) == " ".join(b.lower().split())
    return a == b


_NAME_NOISE = re.compile(r"[^a-z0-9 ]+")
_SUFFIXES = frozenset({"jr", "sr", "ii", "iii", "iv"})


def name_key(text: str) -> str:
    """A name with case, accents, punctuation, spacing and a suffix (Jr, III) set aside:
    "O'Brien-Smith, Jr." and "obrien smith" give the same key. Initials stay, so a middle
    initial on one side and not the other is a difference a person looks at."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    plain = plain.lower().replace("'", "").replace("-", " ").replace(",", " ")
    words = [w for w in _NAME_NOISE.sub("", plain).split() if w not in _SUFFIXES]
    return " ".join(words)


def _date_block(block: Mapping[str, Any], values: Mapping[str, Value]) -> tuple[Outcome, str]:
    left, right = _date(values.get(block["left"])), _date(values.get(block["right"]))
    gaps = [n for n, v in ((block["left"], left), (block["right"], right)) if v is None]
    if left is None or right is None:
        return "needs_review", _missing(gaps)
    op = block["op"]
    ok = {
        "before": left < right,
        "on_or_before": left <= right,
        "after": left > right,
        "on_or_after": left >= right,
        "within_days": abs((left - right).days) <= int(block.get("days", 0)),
    }[op]
    return ("pass" if ok else "fail"), f"{block['left']} {op.replace('_', ' ')} {block['right']}"


def _calc_block(block: Mapping[str, Any], values: Mapping[str, Value]) -> tuple[Outcome, str]:
    numbers = [(t, _num(values.get(t))) for t in block["terms"]]
    gaps = [t for t, v in numbers if v is None]
    if gaps:
        return "needs_review", _missing(gaps)
    found = [v for _, v in numbers if v is not None]
    total = found[0]
    for v in found[1:]:
        if block["calc"] == "sum":
            total += v
        elif block["calc"] == "difference":
            total -= v
        else:
            total *= v
    target = float(block["value"])
    ok = {
        "at_most": total <= target,
        "at_least": total >= target,
        "equals": abs(total - target) < 1e-9,
    }[block["compare"]]
    return ("pass" if ok else "fail"), f"{block['calc']} {block['compare']} {target:g}"


def _count_block(block: Mapping[str, Any], values: Mapping[str, Value]) -> tuple[Outcome, str]:
    listed = values.get(block["of"])
    if not isinstance(listed, tuple):
        return "needs_review", _missing([block["of"]])
    codes = set(cast(list[str], block.get("codes") or []))
    number = sum(1 for c in listed if not codes or c in codes)
    target = int(block["value"])
    ok = {
        "at_most": number <= target,
        "at_least": number >= target,
        "equals": number == target,
    }[block["compare"]]
    return ("pass" if ok else "fail"), f"count of {block['of']} {block['compare']} {target}"


def evaluate_block(block: Mapping[str, Any], values: Mapping[str, Value]) -> tuple[Outcome, str]:
    kind = block["type"]
    if kind == "date_compare":
        return _date_block(block, values)
    if kind == "number_calc":
        return _calc_block(block, values)
    if kind == "count":
        return _count_block(block, values)
    if kind == "field_present":
        name = block["field"]
        filled = _filled(values.get(name))
        ok = filled == bool(block.get("present", True))
        return ("pass" if ok else "fail"), f"{name} {'is filled in' if filled else 'is empty'}"
    if kind == "field_equals":
        name = block["field"]
        value = values.get(name)
        if not _filled(value):
            return "needs_review", _missing([name])
        same = any(_equal(name, value, v, block["match"]) for v in block["values"])
        ok = not same if block["match"] == "different" else same
        word = "is one of the values" if same else "is not one of the values"
        return ("pass" if ok else "fail"), f"{name} {word}"
    if kind == "name_match":
        a, b = values.get(block["left"]), values.get(block["right"])
        gaps = [n for n, v in ((block["left"], a), (block["right"], b)) if not _filled(v)]
        if gaps:
            return "needs_review", _missing(gaps)
        same = name_key(str(a)) == name_key(str(b))
        word = "match" if same else "differ"
        return (
            "pass" if same else "fail"
        ), f"the names in {block['left']} and {block['right']} {word}"
    left_value, right_value = values.get(block["left"]), values.get(block["right"])
    gaps = [n for n, v in ((block["left"], left_value), (block["right"], right_value)) if not v]
    if gaps:
        return "needs_review", _missing(gaps)
    a, b = str(left_value).strip(), str(right_value).strip()
    if block["match"] == "equal_ignoring_case":
        same = " ".join(a.lower().split()) == " ".join(b.lower().split())
    else:
        same = a == b
    ok = not same if block["match"] == "different" else same
    word = "differ" if not same else "match"
    return ("pass" if ok else "fail"), f"{block['left']} and {block['right']} {word}"


def block_fields(block: Mapping[str, Any]) -> tuple[str, ...]:
    kind = block["type"]
    if kind == "number_calc":
        return tuple(block["terms"])
    if kind in ("field_present", "field_equals"):
        return (block["field"],)
    if kind == "count":
        return (block["of"],)
    return (block["left"], block["right"])


def blocks_of(body: Mapping[str, Any]) -> tuple[Mapping[str, Any], ...]:
    """The check's blocks: its one block, or the blocks it joins."""
    if "blocks" in body:
        return tuple(cast(list[Mapping[str, Any]], body["blocks"]))
    return (cast(Mapping[str, Any], body["block"]),)


def _join(join: str, found: list[tuple[Outcome, str]]) -> tuple[Outcome, str]:
    outcomes = [o for o, _ in found]
    if join == "any":
        if "pass" in outcomes:
            return "pass", "; ".join(d for o, d in found if o == "pass")
        if "needs_review" in outcomes:
            return "needs_review", "; ".join(d for o, d in found if o == "needs_review")
        return "fail", "none passes: " + "; ".join(d for _, d in found)
    if "fail" in outcomes:
        return "fail", "; ".join(d for o, d in found if o == "fail")
    if "needs_review" in outcomes:
        return "needs_review", "; ".join(d for o, d in found if o == "needs_review")
    return "pass", "; ".join(d for _, d in found)


def evaluate(body: Mapping[str, Any], values: Mapping[str, Value]) -> CustomResult:
    """One custom check against the values the host read. Pure; reads nothing else. With
    several blocks, `all` fails when one fails and `any` passes when one passes; otherwise
    a block that needs review makes the whole check need review."""
    blocks = blocks_of(body)
    found = [evaluate_block(b, values) for b in blocks]
    if len(found) == 1:
        outcome, detail = found[0]
    else:
        outcome, detail = _join(str(body.get("join") or "all"), found)
    severity: Severity = "error" if body.get("severity") == "error" else "warning"
    return CustomResult(
        key=str(body["key"]),
        label=str(body["label"]),
        outcome=outcome,
        severity=severity,
        detail=detail,
        fields=tuple(dict.fromkeys(f for b in blocks for f in block_fields(b))),
    )


SHARED_FIELD: dict[str, str] = {
    PAYER_CLASS: "payer.class",
    PATIENT_STATE: "patient.state",
    PATIENT_COUNTY: "patient.county",
    DELIVERY_TYPE: "delivery.type",
}
"""The field that holds each shared scope key's value, named in a result instead of it."""


def judge(
    scope: Mapping[str, str],
    body: Mapping[str, Any],
    known: Mapping[str, str],
    values: Mapping[str, Value],
) -> CustomResult:
    """A check whose scope fits the order. When its scope names a shared key (GF1) whose
    value is not known for the order, it is not run: a person reviews it, as for any value
    that is missing; it is never a pass. Otherwise `evaluate`."""
    gaps = unknown_keys(scope, known)
    if not gaps:
        return evaluate(body, values)
    names = [SHARED_FIELD.get(key, key) for key in gaps]
    return CustomResult(
        key=str(body["key"]),
        label=str(body["label"]),
        outcome="needs_review",
        severity="error" if body.get("severity") == "error" else "warning",
        detail=_missing(names) + " (the check applies only where it is known)",
        fields=tuple(names),
    )


def runs_on(body: Mapping[str, Any]) -> str:
    """The status move the check runs on in the order checks, or empty: shown only."""
    return str(body.get("runs_on") or "")


def _scope_value(key: str, value: str) -> str:
    if key == "hcpcs":
        return value.upper()
    if key == "plan_id":
        return plan_key(value)
    if key == "branch_id":
        return value.strip().lower()
    return value


def plan_key(value: str) -> str:
    """A plan's code as it is matched: spaces and case ignored (as billing's routing)."""
    return "".join(value.split()).upper()


CUSTOM_RULE_KIND = RuleKind(
    owner=OWNER,
    key=CUSTOM_CHECK,
    label="Custom check",
    scope_keys=CUSTOM_SCOPE,
    validate=clean_custom_check,
    required=CUSTOM_REQUIRED,
    schema=CUSTOM_CHECK_SCHEMA,
    description="A check the organization builds from approved building blocks (a date"
    " comparison, a number calculation, a field compared across documents, a field filled"
    " in or equal to a value, a count of items or documents, a name matched across"
    " documents, joined by all or any), for every order or for an item code, a payer, an"
    " order type, a plan, a contract, a branch, a payer class, the patient's home state or"
    " county, or a delivery type. It applies once a person approves it.",
    clean_value=_scope_value,
)
