"""A kind of rule set, one version of a rule set, its history, and how the current set for a
scope is found.

The generic part knows nothing of any owner's rules: a kind names its owner module, the
scope keys a set may name and a validator in the owner's code that cleans the body. What
a body means is the owner's business; this module only keeps it, versions it and finds the
one that applies.

The rules of a version:

- A version is a draft, then approved, then retired. Only a draft changes; an approved or
  retired version is never changed again, and nothing is deleted.
- Approving needs a person, never an AI employee: an employee may only propose a draft.
- An approved version applies from its effective date, never from a day already past.
  Approving retires every approved version of the same owner, kind and scope that applies
  from that day or later, so exactly one approved version is current on any day: the one
  with the latest effective date on or before it.
- A lookup names a scope (for example an item code and a payer id). The sets that fit are
  the current ones whose every scope key has the lookup's value; the most specific wins:
  the one naming more keys, then, between sets naming as many keys, the one naming the
  key the kind lists first.
- A kind may opt into the shared scope keys (`scope_keys.py`: payer class, the patient's
  home state and county, the delivery type), always listed after its own keys, so a set
  naming none of them ranks as before. A lookup value that is not known never matches.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal, get_args
from uuid import UUID

from connect.modules.rules.domain.scope_keys import (
    SHARED_SCOPE_KEYS,
    clean_shared,
    normal_shared,
)
from connect.platform.common.errors import ConflictError, PermissionDeniedError, ValidationError

State = Literal["draft", "approved", "retired"]
STATES: tuple[State, ...] = get_args(State)

Origin = Literal["person", "employee"]
"""Who made the version: a person, or an AI employee that proposed it."""
ORIGINS: tuple[Origin, ...] = get_args(Origin)

Source = Literal["person", "intake", "legacy"]
"""Where the row came from: a person, the Intake employee's own store before wave 2, or a
loader of the existing product's records."""

Action = Literal[
    "created",
    "proposed",
    "changed",
    "approved",
    "retired",
    "superseded",
    "moved",
    "restored",
    "ended",
]
"""`restored` (wave 3): a draft written from an earlier version's rules; `ended`: a last day
set on an approved version."""

MAX_NAME = 200
MAX_NOTE = 1000
MAX_SCOPE_VALUE = 80
MAX_BODY = 200_000
"""Characters of a body written as JSON."""

Validator = Callable[[Mapping[str, Any]], Mapping[str, Any]]
"""The owner's check of a body: the body cleaned, or a `ValidationError`."""

ScopeCleaner = Callable[[str, str], str]
"""The owner's way to write one scope value (for example an item code in capitals)."""


@dataclass(frozen=True, slots=True)
class RuleKind:
    """A kind of rule set, registered by the module that owns it."""

    owner: str
    key: str
    label: str
    scope_keys: tuple[str, ...]
    """The scope keys a set may name, the most telling first."""
    validate: Validator
    required: tuple[str, ...] = ()
    """Scope keys every set of this kind names."""
    schema: Mapping[str, Any] = field(default_factory=dict[str, Any])
    """What a body holds, to show a person (a JSON schema). The validator decides."""
    description: str = ""
    clean_value: ScopeCleaner | None = None


@dataclass(frozen=True, slots=True)
class Actor:
    """Who does something to a rule set: a person (a user id) or an AI employee (its key)."""

    user_id: UUID | None = None
    employee: str = ""

    @classmethod
    def person(cls, user_id: UUID) -> Actor:
        return cls(user_id=user_id)

    @classmethod
    def ai_employee(cls, key: str) -> Actor:
        return cls(employee=key.strip())

    @property
    def is_person(self) -> bool:
        return self.user_id is not None and not self.employee

    def checked(self) -> Actor:
        if (self.user_id is None) == (not self.employee):
            raise ValidationError("a rule set is changed by a person or by an AI employee")
        return self


@dataclass(frozen=True, slots=True)
class RuleSet:
    id: UUID
    tenant_id: UUID
    owner: str
    kind: str
    scope: Mapping[str, str]
    version: int
    state: State
    body: Mapping[str, Any]
    created_at: datetime
    updated_at: datetime
    name: str = ""
    effective_from: date | None = None
    """The first day an approved version applies. A draft may name one."""
    origin: Origin = "person"
    proposed_by: str = ""
    """The AI employee that proposed the draft. Empty for a person's."""
    created_by: UUID | None = None
    updated_by: UUID | None = None
    approved_at: datetime | None = None
    approved_by: UUID | None = None
    """The person who approved it. None only for versions moved from Intake's store."""
    retired_at: datetime | None = None
    retired_by: UUID | None = None
    retire_reason: str = ""
    note: str = ""
    source: Source = "person"
    legacy_id: str | None = None
    """The rule's id in the existing product, for loading it later. Never shown in a
    browser."""
    effective_to: date | None = None
    """The last day an approved version applies (wave 3). None: until another replaces it."""

    @property
    def scope_key(self) -> str:
        return scope_key(self.scope)

    def in_force(self, day: date) -> bool:
        """Approved, started on or before the day and not ended before it."""
        return (
            self.state == "approved"
            and self.effective_from is not None
            and self.effective_from <= day
            and (self.effective_to is None or day <= self.effective_to)
        )


@dataclass(frozen=True, slots=True)
class HistoryLine:
    """One change to a rule set. Only ever added."""

    id: UUID
    tenant_id: UUID
    rule_set_id: UUID
    at: datetime
    action: Action
    state: State
    """The state after the change."""
    by_user: UUID | None = None
    by_employee: str = ""
    note: str = ""


def state_of(value: object) -> State:
    for state in STATES:
        if state == value:
            return state
    raise ValidationError(f"{value} is not a rule set state: use draft, approved or retired")


def origin_of(value: object) -> Origin:
    for origin in ORIGINS:
        if origin == value:
            return origin
    raise ValidationError(f"{value} is not an origin: use person or employee")


def scope_key(scope: Mapping[str, str]) -> str:
    """One text for a scope, the same whatever order its keys came in."""
    return "|".join(f"{key}={scope[key]}" for key in sorted(scope))


def _value(kind: RuleKind, key: str, value: object, *, strict: bool = True) -> str:
    text = " ".join(str(value or "").split())
    if key in SHARED_SCOPE_KEYS:
        # A shared key (GF1) is written the same way for every kind that opts into it. A
        # set's value is refused when it cannot be read; a lookup's is then not known.
        text = clean_shared(key, text) if strict else normal_shared(key, text)
    elif kind.clean_value is not None and text:
        text = kind.clean_value(key, text)
    if len(text) > MAX_SCOPE_VALUE:
        raise ValidationError(f"{key} can be at most {MAX_SCOPE_VALUE} characters")
    if "|" in text or "=" in text:
        raise ValidationError(f"{key} cannot hold | or =")
    return text


def clean_scope(kind: RuleKind, scope: Mapping[str, object]) -> dict[str, str]:
    """The scope of a set: only the kind's keys, each with a value, the required ones
    named. A key given empty is left out."""
    cleaned: dict[str, str] = {}
    for key, value in scope.items():
        if key not in kind.scope_keys:
            raise ValidationError(f"{kind.label} has no scope {key}")
        text = _value(kind, key, value)
        if text:
            cleaned[key] = text
    for key in kind.required:
        if key not in cleaned:
            raise ValidationError(f"{kind.label} needs a {key}")
    return {key: cleaned[key] for key in kind.scope_keys if key in cleaned}


def clean_lookup(kind: RuleKind, scope: Mapping[str, object]) -> dict[str, str]:
    """What a lookup names, kept to the kind's keys: a caller may name more."""
    found: dict[str, str] = {}
    for key in kind.scope_keys:
        if key in scope:
            text = _value(kind, key, scope[key], strict=False)
            if text:
                found[key] = text
    return found


def clean_body(kind: RuleKind, body: Mapping[str, Any]) -> dict[str, Any]:
    """The body as the owner's validator cleans it, kept only when it is plain JSON."""
    cleaned = kind.validate(body)
    try:
        text = json.dumps(cleaned, sort_keys=True)
    except TypeError, ValueError:
        raise ValidationError("the rules must be plain values, lists and objects") from None
    if len(text) > MAX_BODY:
        raise ValidationError("the rules are too long")
    loaded: dict[str, Any] = json.loads(text)
    return loaded


def clean_name(value: str) -> str:
    return " ".join(value.split())[:MAX_NAME]


def clean_note(value: str) -> str:
    text = " ".join(value.split())
    if len(text) > MAX_NOTE:
        raise ValidationError(f"a note can be at most {MAX_NOTE} characters")
    return text


def must_be_person(actor: Actor, what: str) -> UUID:
    """Only a person may do this. An AI employee proposes; it never decides."""
    if not actor.is_person or actor.user_id is None:
        raise PermissionDeniedError(f"only a person can {what} a rule set")
    return actor.user_id


def check_draft(rule_set: RuleSet, what: str) -> None:
    if rule_set.state != "draft":
        raise ConflictError(f"only a draft can be {what}; this version is {rule_set.state}")


def check_effective(effective: date, today: date) -> date:
    if effective < today:
        raise ValidationError("a rule set cannot apply from a day already past")
    return effective


def fits(scope: Mapping[str, str], lookup: Mapping[str, str]) -> bool:
    """Every key the set names has the lookup's value."""
    return all(lookup.get(key) == value for key, value in scope.items())


def specificity(kind: RuleKind, scope: Mapping[str, str]) -> tuple[int, tuple[bool, ...]]:
    """More keys first; between as many keys, the key the kind lists first."""
    return len(scope), tuple(key in scope for key in kind.scope_keys)


def current_versions(sets: Iterable[RuleSet], day: date) -> dict[str, RuleSet]:
    """Per scope, the approved version current on `day`: the latest effective date on or
    before it. A version whose last day is before `day` is not current, and no older
    version takes its place: the scope then has none (wave 3)."""
    current: dict[str, RuleSet] = {}
    for rule_set in sets:
        if rule_set.state != "approved" or rule_set.effective_from is None:
            continue
        if rule_set.effective_from > day:
            continue
        found = current.get(rule_set.scope_key)
        rank = (rule_set.effective_from, rule_set.version)
        if found is None or rank > (found.effective_from or date.min, found.version):
            current[rule_set.scope_key] = rule_set
    return {
        key: rule_set
        for key, rule_set in current.items()
        if rule_set.effective_to is None or day <= rule_set.effective_to
    }


def resolve(
    kind: RuleKind, sets: Iterable[RuleSet], lookup: Mapping[str, str], day: date
) -> RuleSet | None:
    """The most specific current set of the kind that fits the lookup, or None."""
    fitting = [
        rule_set
        for rule_set in current_versions(
            (s for s in sets if (s.owner, s.kind) == (kind.owner, kind.key)), day
        ).values()
        if fits(rule_set.scope, lookup)
    ]
    if not fitting:
        return None
    return max(fitting, key=lambda rule_set: specificity(kind, rule_set.scope))


def superseded(approving: RuleSet, group: Sequence[RuleSet]) -> list[RuleSet]:
    """The approved versions the one being approved replaces: those of its scope that apply
    from its effective date or later."""
    effective = approving.effective_from
    if effective is None:
        return []
    return [
        other
        for other in group
        if other.id != approving.id
        and other.state == "approved"
        and other.scope_key == approving.scope_key
        and other.effective_from is not None
        and other.effective_from >= effective
    ]
