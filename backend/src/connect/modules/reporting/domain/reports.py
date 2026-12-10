"""A report's definition, the parsing of its parameters, sorting, CSV cells, saved views
and dashboards.

A definition is code, written by the module that owns the records: nothing here is ever
built from what a browser sends. A browser names a report by its id, gives parameter
values as text (parsed here by the parameter's type), chooses among the report's own
columns and sorts by one of them.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

ParamType = Literal["date", "text", "choice", "integer", "uuid"]
ColumnType = Literal["text", "integer", "money", "date", "datetime", "uuid"]
Value = str | int | date | datetime | UUID | None
Row = Mapping[str, Value]
Params = Mapping[str, Value]

MAX_ROWS = 10_000
"""The most rows a report may return; a person narrows it with its parameters."""
MAX_TEXT = 200
MAX_SPAN_DAYS = 731
_ID = re.compile(r"^[a-z][a-z0-9_]{1,30}\.[a-z][a-z0-9_]{1,40}$")
_FORMULA = ("=", "+", "-", "@", "\t", "\r")


@dataclass(frozen=True, slots=True)
class Param:
    name: str
    label: str
    type: ParamType
    required: bool = False
    choices: tuple[str, ...] = ()
    minimum: int | None = None
    maximum: int | None = None


@dataclass(frozen=True, slots=True)
class Column:
    name: str
    label: str
    type: ColumnType
    permission: str | None = None
    """A medical or patient-identifying column needs this permission too; without it the
    column is not shown, run or exported."""


@dataclass(frozen=True, slots=True)
class Counter:
    """How a report is a counter: one number per bucket, the sum of `value` by `bucket`."""

    bucket: str
    value: str


Run = Callable[[UUID, Params], Awaitable[Sequence[Row]]]
ScopedRun = Callable[[UUID, UUID, Params], Awaitable[Sequence[Row]]]
"""A report whose rows depend on who runs it (their branch access): the tenant, the
person's user id and the parameters."""


@dataclass(frozen=True, slots=True)
class ReportDefinition:
    id: str
    """`<owner>.<name>`, such as `orders.by_status_age`."""
    title: str
    owner: str
    permission: str
    """The owner module's own permission a person needs to see and run it."""
    run: Run
    params: tuple[Param, ...] = ()
    columns: tuple[Column, ...] = ()
    description: str = ""
    counter: Counter | None = None
    date_span: tuple[str, str] | None = None
    """Two date parameters that may be at most `MAX_SPAN_DAYS` apart."""
    run_for: ScopedRun | None = None
    """Set for a report whose rows depend on the person (branch roll-ups): used instead of
    `run`. Such a report is never a counter, so no trend or shared tile is kept of it."""


def check_definition(report: ReportDefinition) -> ReportDefinition:
    """A definition is code; this catches a mistake in it at start-up."""
    if not _ID.match(report.id) or not report.id.startswith(f"{report.owner}."):
        raise ValueError(f"{report.id!r} is not `<owner>.<name>`")
    if report.run_for is not None and report.counter is not None:
        raise ValueError(f"{report.id}: a report run per person is not a counter")
    names = [c.name for c in report.columns]
    if not names or len(names) != len(set(names)):
        raise ValueError(f"{report.id}: columns must be named once each")
    if len({p.name for p in report.params}) != len(report.params):
        raise ValueError(f"{report.id}: parameters must be named once each")
    if report.counter and {report.counter.bucket, report.counter.value} - set(names):
        raise ValueError(f"{report.id}: a counter names two of its columns")
    if report.date_span and set(report.date_span) - {p.name for p in report.params}:
        raise ValueError(f"{report.id}: the date span names two of its parameters")
    return report


def visible_columns(report: ReportDefinition, grants: frozenset[str]) -> tuple[Column, ...]:
    return tuple(c for c in report.columns if c.permission is None or c.permission in grants)


def parse_params(report: ReportDefinition, given: Mapping[str, str]) -> dict[str, Value]:
    """Each value parsed by its parameter's type. A name the report does not have is
    refused; a required one must be given."""
    known = {p.name: p for p in report.params}
    for name in given:
        if name not in known:
            raise ValidationError(f"{name[:40]} is not a parameter of this report")
    found: dict[str, Value] = {}
    for param in report.params:
        raw = given.get(param.name, "").strip()
        if not raw:
            if param.required:
                raise ValidationError(f"give {param.label.lower()}")
            found[param.name] = None
            continue
        found[param.name] = _parse(param, raw)
    if report.date_span:
        start, end = (found.get(n) for n in report.date_span)
        if isinstance(start, date) and isinstance(end, date):
            if end < start:
                raise ValidationError("the end of the dates is before their start")
            if end.toordinal() - start.toordinal() + 1 > MAX_SPAN_DAYS:
                raise ValidationError(f"at most {MAX_SPAN_DAYS} days at once")
    return found


def _parse(param: Param, raw: str) -> Value:
    if len(raw) > MAX_TEXT:
        raise ValidationError(f"{param.label} is too long")
    match param.type:
        case "date":
            try:
                return date.fromisoformat(raw)
            except ValueError:
                raise ValidationError(f"{param.label} is not a date") from None
        case "integer":
            try:
                number = int(raw)
            except ValueError:
                raise ValidationError(f"{param.label} is not a whole number") from None
            if (param.minimum is not None and number < param.minimum) or (
                param.maximum is not None and number > param.maximum
            ):
                raise ValidationError(f"{param.label} is out of range")
            return number
        case "uuid":
            try:
                return UUID(raw)
            except ValueError:
                raise ValidationError(f"{param.label} is not an id") from None
        case "choice":
            if raw not in param.choices:
                raise ValidationError(f"choose {param.label.lower()} from the list")
            return raw
        case "text":
            return " ".join(raw.split())


def choose_columns(
    report: ReportDefinition, grants: frozenset[str], wanted: Sequence[str]
) -> tuple[Column, ...]:
    """The columns asked for, in the report's order, among those the person may see. None
    asked for: all of them."""
    visible = visible_columns(report, grants)
    if not wanted:
        return visible
    names = {c.name for c in visible}
    for name in wanted:
        if name not in names:
            raise ValidationError(f"{name[:40]} is not a column you can see in this report")
    chosen = set(wanted)
    return tuple(c for c in visible if c.name in chosen)


def _key(value: Value) -> tuple[int, str | int | float]:
    if value is None:
        return (1, 0)
    if isinstance(value, int):
        return (0, value)
    if isinstance(value, datetime):
        return (0, value.timestamp())
    if isinstance(value, date):
        return (0, value.toordinal())
    return (0, str(value).lower())


def sort_rows(
    rows: Sequence[Row], columns: Sequence[Column], sort: str | None, descending: bool
) -> list[Row]:
    """By one of the shown columns; empty values last either way."""
    if not sort:
        return list(rows)
    if sort not in {c.name for c in columns}:
        raise ValidationError(f"{sort[:40]} is not a column you can sort by")
    present = [r for r in rows if r.get(sort) is not None]
    absent = [r for r in rows if r.get(sort) is None]
    present.sort(key=lambda r: _key(r.get(sort)), reverse=descending)
    return present + absent


def csv_cell(value: Value, column_type: ColumnType) -> str:
    """A cell that a spreadsheet will never run as a formula: text starting with = + - @
    or a tab or return gets a leading apostrophe. Money is written in major units."""
    if value is None:
        return ""
    if column_type == "money" and isinstance(value, int):
        sign = "-" if value < 0 else ""
        return f"{sign}{abs(value) // 100}.{abs(value) % 100:02d}"
    if column_type == "integer" and isinstance(value, int):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value)
    if text.startswith(_FORMULA):
        return "'" + text
    return text


def counts(report: ReportDefinition, rows: Sequence[Row]) -> list[tuple[str, int]]:
    """A counter's buckets and their numbers, largest first."""
    if report.counter is None:
        raise ValidationError("that report is not a counter")
    totals: dict[str, int] = {}
    for row in rows:
        bucket = row.get(report.counter.bucket)
        value = row.get(report.counter.value)
        key = "" if bucket is None else str(bucket)
        totals[key] = totals.get(key, 0) + (value if isinstance(value, int) else 0)
    return sorted(totals.items(), key=lambda item: (-item[1], item[0]))


@dataclass(frozen=True, slots=True)
class SavedView:
    id: UUID
    tenant_id: UUID
    user_id: UUID
    report_id: str
    name: str
    created_at: datetime
    updated_at: datetime
    params: Mapping[str, str] = field(default_factory=dict[str, str])
    columns: tuple[str, ...] = ()
    sort: str = ""
    descending: bool = False


@dataclass(frozen=True, slots=True)
class Tile:
    report_id: str
    title: str
    params: Mapping[str, str] = field(default_factory=dict[str, str])


@dataclass(frozen=True, slots=True)
class Dashboard:
    id: UUID
    tenant_id: UUID
    owner_user_id: UUID
    name: str
    created_at: datetime
    updated_at: datetime
    tiles: tuple[Tile, ...] = ()
    shared: bool = False
    """Everyone in the organization sees it; each tile still needs their own permission."""


MAX_TILES = 24
MAX_NAME = 80


def clean_name(value: str) -> str:
    text = " ".join(value.split())
    if not text:
        raise ValidationError("give it a name")
    if len(text) > MAX_NAME:
        raise ValidationError(f"a name is at most {MAX_NAME} characters")
    return text
