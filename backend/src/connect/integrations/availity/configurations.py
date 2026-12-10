"""Availity's Configurations API: what each payer requires and allows in a request.

    GET {configurations_url}?type=270&payerId=...                       coverage checks
    GET {configurations_url}?type=service-reviews&subtypeId=HS&payerId=...  service reviews

Proven live on 28 November 2026 for both types (payer BCBSF). The answer is
`{"configurations": [{type, subtypeId, payerId, payerName, elements,
requiredFieldCombinations}]}`. `elements` maps Availity's field name to its rules:

- `type`: Text, Date, Enumeration, Collection, Object, ObjectArray, Boolean, Unsupported;
- `required`, `allowed`, `label`, `pattern` (a regular expression), `maxLength`;
- `values`: a list of `{code, value}` for an enumeration, or `{href}` for a code list
  Availity checks itself (a taxonomy or ICD-10 list): then no list is read here;
- `defaultValue`: text, or `{code, value}`;
- `min` and `max` for a date, as date-times at local midnight given in UTC;
- `requiredWhen`, `allowedWhen`, `notAllowedWhen`: `{field: {containedIn: [...]}}` or
  `{field: {equalTo: "..."}}`, where the field is a sibling's name or a path from the top
  (`patient.subscriberRelationshipCode`, `serviceTypeCode`);
- `valuesWhen`: `{field: [{containedIn | equalTo, values}]}`: the values allowed when the
  condition holds;
- an Object has its own `elements`; an ObjectArray has `elements` for each entry,
  `maxRepeats` and `objectTypes` (`{name: {required, fieldValues: {field: {containedIn}}}}`:
  the kinds of entry, such as a service provider and a facility);
- `requiredFieldCombinations` (270 only): `{name: [[field, ...], ...]}`.

Both the coverage-check adapter and the service-review adapter read configurations with
`configuration_of`; nothing else parses them. `AvailityConfigurations` fetches and keeps
them a while, through the shared `AvailityConnection`.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, cast

import structlog

from connect.integrations.availity.connection import AvailityConnection, body_of
from connect.integrations.ports import NotConnected, OutsideSystemError

_log = structlog.get_logger()

DEFAULT_CONFIGURATIONS_URL = "https://api.availity.com/availity/v1/configurations"
CONFIGURATION_HOURS = 12.0
"""How long a payer's configuration is kept before it is asked for again. Payers change
their rules rarely; the date limits in it move by a day each day, so half a day keeps them
right while sparing the plan's call limit."""

KNOWN_OPERATORS = frozenset({"containedIn", "equalTo"})


@dataclass(frozen=True, slots=True)
class Condition:
    """One rule of a `...When`: the field it looks at and the values that meet it. An
    operator not read here (`known` False) counts as met, so code asks rather than sends
    something the payer may refuse."""

    field: str
    values: tuple[str, ...] = ()
    known: bool = True


@dataclass(frozen=True, slots=True)
class EntryKind:
    """One kind of entry of an ObjectArray (a service provider, a facility)."""

    name: str
    required: bool = False
    label: str = ""
    field_values: tuple[Condition, ...] = ()
    """What makes an entry this kind, such as `roleCode` in a list."""


@dataclass(frozen=True, slots=True)
class Element:
    name: str
    path: str
    """The dotted path from the top, array entries without an index:
    `renderingProviders.roleCode`."""
    kind: str = "Text"
    required: bool = False
    allowed: bool = True
    label: str = ""
    pattern: str = ""
    max_length: int = 0
    choices: tuple[tuple[str, str], ...] = ()
    """The allowed codes and their words, when the payer lists them."""
    default: str = ""
    earliest: str = ""
    """ISO date: the first day a date may be."""
    latest: str = ""
    """ISO date: the last day a date may be."""
    required_when: tuple[Condition, ...] = ()
    allowed_when: tuple[Condition, ...] = ()
    not_allowed_when: tuple[Condition, ...] = ()
    choices_when: tuple[tuple[Condition, tuple[tuple[str, str], ...]], ...] = ()
    """Allowed codes that apply when a condition holds. An empty tuple there means the
    payer checks a code list itself."""
    children: tuple[Element, ...] = ()
    max_repeats: int = 0
    entry_kinds: tuple[EntryKind, ...] = ()
    code_set: str = ""

    @property
    def values(self) -> tuple[str, ...]:
        return tuple(code for code, _words in self.choices)


@dataclass(frozen=True, slots=True)
class Configuration:
    kind: str
    payer_id: str
    subtype: str = ""
    payer_name: str = ""
    elements: tuple[Element, ...] = ()
    combinations: tuple[tuple[str, ...], ...] = ()
    """Availity's own field names; one of the sets must be complete (270 only)."""

    def element(self, path: str) -> Element | None:
        found: Element | None = None
        level = self.elements
        for part in path.split("."):
            found = next((e for e in level if e.name == part), None)
            if found is None:
                return None
            level = found.children
        return found


def _map(value: object) -> Mapping[str, Any]:
    return cast(Mapping[str, Any], value) if isinstance(value, Mapping) else {}


def _list(value: object) -> list[Any]:
    return cast(list[Any], value) if isinstance(value, list) else []


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _code(value: object) -> str:
    """A value given as text or as `{code, value}`."""
    if isinstance(value, Mapping):
        row = cast(Mapping[str, Any], value)
        return _text(row.get("code") or row.get("value"))
    return _text(value)


def _choices(value: object) -> tuple[tuple[str, str], ...]:
    """`[{code, value}]` as pairs. `{href}` (a list Availity checks itself) gives none."""
    found: list[tuple[str, str]] = []
    for row in _list(value):
        if isinstance(row, Mapping):
            entry = cast(Mapping[str, Any], row)
            code = _text(entry.get("code") or entry.get("value"))
            if code:
                found.append((code, _text(entry.get("value"))[:120]))
        elif _text(row):
            found.append((_text(row), ""))
    return tuple(found[:500])


def _condition(name: str, rule: object) -> Condition:
    spec = _map(rule)
    if "containedIn" in spec:
        return Condition(name, tuple(_text(v) for v in _list(spec.get("containedIn"))))
    if "equalTo" in spec:
        return Condition(name, (_text(spec.get("equalTo")),))
    return Condition(name, known=False)


def _conditions(value: object) -> tuple[Condition, ...]:
    return tuple(_condition(str(name), rule) for name, rule in _map(value).items())


def _choices_when(value: object) -> tuple[tuple[Condition, tuple[tuple[str, str], ...]], ...]:
    found: list[tuple[Condition, tuple[tuple[str, str], ...]]] = []
    for name, rules in _map(value).items():
        for rule in _list(rules):
            found.append((_condition(str(name), rule), _choices(_map(rule).get("values"))))
    return tuple(found)


def _day(value: object, *, end: bool) -> str:
    """Availity gives a date limit as local midnight (or the last moment of the day) in
    UTC, such as `2027-11-29T04:59:59.999+00:00` for 28 November. Half a day towards the
    middle of the range gives the local day for any US time zone."""
    text = _text(value)
    if not text:
        return ""
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text[:10] if len(text) >= 10 and text[4] == "-" else ""
    moment += timedelta(hours=-12 if end else 12)
    return moment.date().isoformat()


def _number(value: object) -> int:
    try:
        return max(0, int(cast(Any, value) or 0))
    except TypeError, ValueError:
        return 0


def _kinds(value: object) -> tuple[EntryKind, ...]:
    found: list[EntryKind] = []
    for name, spec in _map(value).items():
        row = _map(spec)
        found.append(
            EntryKind(
                name=str(name),
                required=bool(row.get("required")),
                label=_text(row.get("label"))[:120],
                field_values=_conditions(row.get("fieldValues")),
            )
        )
    return tuple(found)


def _elements(value: object, prefix: str) -> tuple[Element, ...]:
    found: list[Element] = []
    for name, spec in _map(value).items():
        if not isinstance(spec, Mapping):
            continue
        row = cast(Mapping[str, Any], spec)
        path = f"{prefix}{name}"
        kind = _text(row.get("type")) or "Text"
        found.append(
            Element(
                name=str(name),
                path=path,
                kind=kind,
                required=bool(row.get("required")),
                allowed=bool(row.get("allowed", True)) and kind != "Unsupported",
                label=_text(row.get("label")),
                pattern=_text(row.get("pattern") or row.get("regex")),
                max_length=_number(row.get("maxLength")),
                choices=_choices(row.get("values")),
                default=_code(row.get("defaultValue")),
                earliest=_day(row.get("min"), end=False) if kind == "Date" else "",
                latest=_day(row.get("max"), end=True) if kind == "Date" else "",
                required_when=_conditions(row.get("requiredWhen")),
                allowed_when=_conditions(row.get("allowedWhen")),
                not_allowed_when=_conditions(row.get("notAllowedWhen")),
                choices_when=_choices_when(row.get("valuesWhen")),
                children=_elements(row.get("elements"), f"{path}."),
                max_repeats=_number(row.get("maxRepeats")),
                entry_kinds=_kinds(row.get("objectTypes")),
                code_set=_text(_map(row.get("settings")).get("codeSetId")),
            )
        )
    return tuple(found)


def _combinations(value: object) -> tuple[tuple[str, ...], ...]:
    found: list[tuple[str, ...]] = []
    for sets in _map(value).values():
        for combo in _list(sets):
            names = tuple(_text(item) for item in _list(combo) if _text(item))
            if names:
                found.append(names)
    return tuple(found)


def configuration_of(body: Mapping[str, Any]) -> Configuration | None:
    """The first configuration of an answer. None when there is none."""
    rows = [_map(row) for row in _list(body.get("configurations")) if isinstance(row, Mapping)]
    if not rows:
        return None
    config = rows[0]
    return Configuration(
        kind=_text(config.get("type")),
        payer_id=_text(config.get("payerId")),
        subtype=_text(config.get("subtypeId")),
        payer_name=_text(config.get("payerName")),
        elements=_elements(config.get("elements"), ""),
        combinations=_combinations(config.get("requiredFieldCombinations")),
    )


def met(conditions: Iterable[Condition], look: Callable[[str], str]) -> bool:
    """Whether every condition holds, `look` giving the value of the field it names."""
    found = False
    for condition in conditions:
        found = True
        if not condition.known:
            continue
        if look(condition.field) not in condition.values:
            return False
    return found


def in_range(day: str, element: Element) -> bool:
    try:
        when = date.fromisoformat(day)
    except ValueError:
        return False
    if element.earliest and when < date.fromisoformat(element.earliest):
        return False
    return not (element.latest and when > date.fromisoformat(element.latest))


class AvailityConfigurations:
    """Reads payers' configurations through the shared connection, keeping each one for
    `hours`. Thread safe: the engine calls ports from worker threads."""

    def __init__(
        self,
        *,
        connection: AvailityConnection,
        configurations_url: str = DEFAULT_CONFIGURATIONS_URL,
        hours: float = CONFIGURATION_HOURS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._connection = connection
        self._url = configurations_url.strip()
        self._seconds = hours * 3600.0
        self._clock = clock
        self._lock = threading.Lock()
        self._kept: dict[tuple[str, str, str], tuple[float, Configuration]] = {}

    def get(self, kind: str, payer_id: str, subtype: str = "") -> Configuration:
        """The payer's configuration. `NotConnected` when Availity has none for this payer
        (a person does the step); `OutsideSystemError` when it could not be read (tried
        again later). Never a demo scenario: a configuration is always the real one."""
        key = (kind, subtype, payer_id)
        with self._lock:
            kept = self._kept.get(key)
            if kept is not None and self._clock() < kept[0]:
                return kept[1]
        if not self._url:
            raise NotConnected("Availity's configurations are not connected yet")
        params = {"type": kind, "payerId": payer_id}
        if subtype:
            params["subtypeId"] = subtype
        answer = self._connection.call("GET", self._url, params=params)
        if answer.status_code == 404:
            raise NotConnected(f"Availity has no {kind} configuration for this payer")
        if answer.status_code in (401, 403):
            raise NotConnected("Availity would not show this payer's configuration")
        if answer.status_code != 200:
            _log.warning("availity.configuration_failed", status=answer.status_code)
            raise OutsideSystemError(
                f"Availity's payer configuration could not be read ({answer.status_code})."
            )
        found = configuration_of(body_of(answer))
        if found is None or not found.elements:
            raise NotConnected(f"Availity has no {kind} configuration for this payer")
        with self._lock:
            self._kept[key] = (self._clock() + self._seconds, found)
        return found
