"""The claim routing matrix (t_0095): which way a claim goes, by payer, plan, group, branch,
order type and date of service.

The matrix is one versioned rule set of the kind `claim_routing`, owned by billing and kept
by `rules`: a person imports or writes a draft and the organization's approver approves it,
from a day. Its body is a list of rows. A row names any of payer, plan (by its code, as a
policy writes the plan number), group (by its code), branch and order type; empty means
any. It has the dates it applies (empty: open), a route, whether it is active or termed, a
reason, an optional destination and the existing product's label it came from.

The matrix is OFF while no approved version with rows is current: a claim is then made
ready and sent exactly as before. Once it is on, a claim made ready is routed:

- the rows that fit the claim are found, and only the most specific ones count (more
  named fields first, then group, plan, payer, order type, branch in that order);
- one route among those rows that is active and in force on the date of service: routed;
- two or more different routes in force: a conflict;
- rows that fit but none active and in force (termed, ended or not yet started): expired;
- no row fits: unknown.

Unknown, expired and conflicting routes put the claim on hold for review (a route review
hold), as does a row whose route is manual review. A routing decision never sends a claim,
never clears a check and never bypasses a hold: it only adds one. Readiness, the route and
the actual submission stay separate.

The existing product's labels ("Ready For Platform", "Ready for HCFA") are a mapping list
(`RouteLabel`); a label maps to a route only once a person confirms it.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Any, Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError

ROUTING_RULES = "claim_routing"
"""The kind of rule set, owned by billing, that holds the routing matrix."""
ROUTING_SCOPE: tuple[str, ...] = ("branch_id",)
"""Scope keys the kind allows. The matrix itself is kept with no scope (one per
organization); a branch is a column of its rows."""

Route = Literal["clearinghouse", "portal", "paper_hcfa", "specialized_invoice", "manual_review"]
ROUTES: tuple[Route, ...] = get_args(Route)
ROUTE_LABEL: dict[Route, str] = {
    "clearinghouse": "Electronic, through the clearinghouse",
    "portal": "The payer's portal or platform",
    "paper_hcfa": "Paper claim (CMS-1500 / HCFA)",
    "specialized_invoice": "Specialized invoice",
    "manual_review": "Manual review",
}
RowStatus = Literal["active", "termed"]
ROW_STATUSES: tuple[RowStatus, ...] = get_args(RowStatus)
Outcome = Literal["off", "routed", "unknown", "expired", "conflict"]
REVIEW_OUTCOMES: frozenset[str] = frozenset({"unknown", "expired", "conflict"})
OUTCOME_LABEL: dict[Outcome, str] = {
    "off": "Routing matrix off",
    "routed": "Routed",
    "unknown": "No route for this claim",
    "expired": "Route termed or not in force",
    "conflict": "Routes disagree",
}

MAX_ROWS = 5000
MAX_FIELD = 80
MAX_REASON = 500
MAX_DESTINATION = 200
MAX_FILE_CHARS = 5_000_000
_SCOPE_TEXT = re.compile(r"^[A-Za-z0-9 ._\-/]*$")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

SCOPE_FIELDS: tuple[str, ...] = ("group", "plan", "payer_id", "order_type", "branch_id")
"""A row's scope fields, the most telling first."""

ROUTING_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "rows": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "payer_id": {"type": "string"},
                    "plan": {"type": "string"},
                    "group": {"type": "string"},
                    "branch_id": {"type": "string"},
                    "order_type": {"type": "string"},
                    "effective_from": {"type": ["string", "null"], "format": "date"},
                    "effective_to": {"type": ["string", "null"], "format": "date"},
                    "route": {"enum": list(ROUTES)},
                    "status": {"enum": list(ROW_STATUSES)},
                    "reason": {"type": "string"},
                    "destination": {"type": "string"},
                    "legacy_label": {"type": "string"},
                },
            },
        }
    },
}


@dataclass(frozen=True, slots=True)
class RouteRow:
    route: Route
    status: RowStatus = "active"
    payer_id: str = ""
    plan: str = ""
    group: str = ""
    branch_id: str = ""
    order_type: str = ""
    effective_from: date | None = None
    effective_to: date | None = None
    reason: str = ""
    destination: str = ""
    """Where the claim goes on this route (a clearinghouse's name, a portal), as words."""
    legacy_label: str = ""
    """The existing product's label this row came from."""

    @property
    def key(self) -> str:
        """The row's scope and first day: one text per row of a matrix."""
        start = self.effective_from.isoformat() if self.effective_from else ""
        return "|".join(
            (self.payer_id, self.plan, self.group, self.branch_id, self.order_type, start)
        )

    def in_force(self, day: date) -> bool:
        return (self.effective_from is None or self.effective_from <= day) and (
            self.effective_to is None or day <= self.effective_to
        )

    def live(self, day: date) -> bool:
        return self.status == "active" and self.in_force(day)

    def scope(self) -> dict[str, str]:
        return {name: getattr(self, name) for name in SCOPE_FIELDS if getattr(self, name)}


def _choice[T](value: object, options: tuple[T, ...], what: str) -> T:
    for option in options:
        if option == value:
            return option
    raise ValidationError(f"{value!s:.30} is not a {what}")


def route_of(value: object) -> Route:
    return _choice(value, ROUTES, "route: use " + ", ".join(ROUTES))


def code_key(value: str) -> str:
    """A plan or group number as it is matched: spaces and case ignored."""
    return "".join(value.split()).upper()


def _scope_text(value: object, what: str, *, upper: bool = False) -> str:
    text = " ".join(str(value or "").split())
    if upper:
        text = code_key(text)
    if len(text) > MAX_FIELD or not _SCOPE_TEXT.match(text):
        raise ValidationError(f"{what} is up to {MAX_FIELD} letters, digits and . _ - /")
    return text


def _day(value: object, what: str) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for shape in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(text, shape).date()
        except ValueError:
            continue
    raise ValidationError(f"{what} is a date like 2026-01-31 or 01/31/2026")


def clean_row(row: RouteRow) -> RouteRow:
    branch = row.branch_id.strip().lower()
    if branch and not _UUID.match(branch):
        raise ValidationError("a branch is named by its id")
    if row.effective_from and row.effective_to and row.effective_to < row.effective_from:
        raise ValidationError("a row ends on or after the day it starts")
    reason = " ".join(row.reason.split())
    if len(reason) > MAX_REASON:
        raise ValidationError(f"a reason is at most {MAX_REASON} characters")
    destination = " ".join(row.destination.split())
    if len(destination) > MAX_DESTINATION:
        raise ValidationError(f"a destination is at most {MAX_DESTINATION} characters")
    return replace(
        row,
        route=route_of(row.route),
        status=_choice(row.status, ROW_STATUSES, "status: use active or termed"),
        payer_id=_scope_text(row.payer_id, "a payer id"),
        plan=_scope_text(row.plan, "a plan", upper=True),
        group=_scope_text(row.group, "a group", upper=True),
        branch_id=branch,
        order_type=_scope_text(row.order_type, "an order type", upper=True),
        reason=reason,
        destination=destination,
        legacy_label=" ".join(row.legacy_label.split())[:MAX_FIELD],
    )


def row_of(data: Mapping[str, Any]) -> RouteRow:
    """A row of a rule set's body, cleaned."""
    return clean_row(
        RouteRow(
            route=route_of(data.get("route", "")),
            status=_choice(data.get("status", "active"), ROW_STATUSES, "status"),
            payer_id=str(data.get("payer_id", "") or ""),
            plan=str(data.get("plan", "") or ""),
            group=str(data.get("group", "") or ""),
            branch_id=str(data.get("branch_id", "") or ""),
            order_type=str(data.get("order_type", "") or ""),
            effective_from=_day(data.get("effective_from"), "the first day"),
            effective_to=_day(data.get("effective_to"), "the last day"),
            reason=str(data.get("reason", "") or ""),
            destination=str(data.get("destination", "") or ""),
            legacy_label=str(data.get("legacy_label", "") or ""),
        )
    )


def row_data(row: RouteRow) -> dict[str, Any]:
    return {
        "payer_id": row.payer_id,
        "plan": row.plan,
        "group": row.group,
        "branch_id": row.branch_id,
        "order_type": row.order_type,
        "effective_from": row.effective_from.isoformat() if row.effective_from else None,
        "effective_to": row.effective_to.isoformat() if row.effective_to else None,
        "route": row.route,
        "status": row.status,
        "reason": row.reason,
        "destination": row.destination,
        "legacy_label": row.legacy_label,
    }


def check_rows(rows: Sequence[RouteRow]) -> tuple[RouteRow, ...]:
    """A matrix's rows: at most `MAX_ROWS`, none repeating another's scope and first day."""
    if len(rows) > MAX_ROWS:
        raise ValidationError(f"a routing matrix has at most {MAX_ROWS} rows")
    seen: dict[str, int] = {}
    for number, row in enumerate(rows, start=1):
        if row.key in seen:
            raise ValidationError(
                f"row {number} names the same payer, plan, group, branch, order type and first"
                f" day as row {seen[row.key]}"
            )
        seen[row.key] = number
    return tuple(rows)


def clean_routing_rules(body: Mapping[str, Any]) -> dict[str, Any]:
    """The validator of the `claim_routing` kind: the body's rows, cleaned."""
    raw = body.get("rows", [])
    if not isinstance(raw, list):
        raise ValidationError("the routing matrix is a list of rows")
    rows: list[RouteRow] = []
    for number, item in enumerate(raw, start=1):  # pyright: ignore[reportUnknownVariableType]
        if not isinstance(item, Mapping):
            raise ValidationError(f"row {number} is not a row")
        try:
            rows.append(row_of(item))  # pyright: ignore[reportUnknownArgumentType]
        except ValidationError as problem:
            raise ValidationError(f"row {number}: {problem}") from None
    return {"rows": [row_data(r) for r in check_rows(rows)]}


def rows_of(body: Mapping[str, Any]) -> tuple[RouteRow, ...]:
    """The rows of an approved body (already cleaned when it was saved)."""
    raw = body.get("rows", [])
    if not isinstance(raw, list):
        return ()
    found: list[RouteRow] = []
    for item in raw:  # pyright: ignore[reportUnknownVariableType]
        if isinstance(item, Mapping):
            found.append(row_of(item))  # pyright: ignore[reportUnknownArgumentType]
    return tuple(found)


# ---- deciding a claim's route -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RouteFacts:
    """What a claim is routed by."""

    day: date
    """The date of service."""
    payer_id: str = ""
    plan: str = ""
    group: str = ""
    branch_id: str = ""
    order_type: str = ""

    def value(self, name: str) -> str:
        if name in ("plan", "group", "order_type"):
            return code_key(getattr(self, name))
        if name == "branch_id":
            return self.branch_id.strip().lower()
        return getattr(self, name).strip()

    def data(self) -> dict[str, str]:
        return {
            "day": self.day.isoformat(),
            "payer_id": self.payer_id,
            "branch_id": self.branch_id,
            "order_type": self.order_type,
            "plan_given": "yes" if self.plan else "no",
            "group_given": "yes" if self.group else "no",
        }


@dataclass(frozen=True, slots=True)
class RouteDecision:
    outcome: Outcome
    route: Route | None = None
    rows: tuple[RouteRow, ...] = ()
    reason: str = ""
    rule_set_id: UUID | None = None
    rule_version: int | None = None

    @property
    def needs_review(self) -> bool:
        return self.outcome in REVIEW_OUTCOMES or self.route == "manual_review"

    @property
    def label(self) -> str:
        return OUTCOME_LABEL[self.outcome]


def _scope_value(name: str, value: str) -> str:
    if name in ("plan", "group", "order_type"):
        return code_key(value)
    return value.strip().lower() if name == "branch_id" else value.strip()


def fits(row: RouteRow, facts: RouteFacts) -> bool:
    return all(
        facts.value(name) == _scope_value(name, value) for name, value in row.scope().items()
    )


def specificity(row: RouteRow) -> tuple[int, tuple[bool, ...]]:
    scope = row.scope()
    return len(scope), tuple(name in scope for name in SCOPE_FIELDS)


def decide(rows: Iterable[RouteRow], facts: RouteFacts) -> RouteDecision:
    """The route of a claim by the matrix's rows. No rows at all: the matrix is off."""
    every = list(rows)
    if not every:
        return RouteDecision("off", reason="the routing matrix has no rows")
    fitting = [r for r in every if fits(r, facts)]
    if not fitting:
        return RouteDecision("unknown", reason="no row of the routing matrix fits this claim")
    best = max(specificity(r) for r in fitting)
    top = [r for r in fitting if specificity(r) == best]
    live = [r for r in top if r.live(facts.day)]
    if not live:
        return RouteDecision(
            "expired",
            rows=tuple(top),
            reason=f"the row for this claim is termed or not in force on {facts.day}",
        )
    routes = sorted({r.route for r in live})
    if len(routes) > 1:
        return RouteDecision(
            "conflict",
            rows=tuple(live),
            reason="rows in force for this claim name different routes: " + ", ".join(routes),
        )
    chosen = live[0]
    words = chosen.reason or f"row for {', '.join(chosen.scope()) or 'every claim'}"
    return RouteDecision("routed", route=chosen.route, rows=tuple(live), reason=words)


# ---- the spreadsheet ----------------------------------------------------------------------

COLUMNS: dict[str, str] = {
    "payer": "payer_id",
    "payer id": "payer_id",
    "payer_id": "payer_id",
    "plan": "plan",
    "plan number": "plan",
    "group": "group",
    "group number": "group",
    "branch": "branch_id",
    "branch id": "branch_id",
    "branch_id": "branch_id",
    "order type": "order_type",
    "order_type": "order_type",
    "effective from": "effective_from",
    "effective_from": "effective_from",
    "starts": "effective_from",
    "effective to": "effective_to",
    "effective_to": "effective_to",
    "ends": "effective_to",
    "termed on": "effective_to",
    "route": "route",
    "status": "status",
    "tab": "status",
    "reason": "reason",
    "rationale": "reason",
    "destination": "destination",
    "legacy label": "legacy_label",
    "legacy_label": "legacy_label",
    "workflow status": "legacy_label",
}
"""The headers an import reads (case and spaces ignored), and the row field each fills."""

ROUTE_WORDS: dict[str, Route] = {
    "clearinghouse": "clearinghouse",
    "electronic": "clearinghouse",
    "edi": "clearinghouse",
    "portal": "portal",
    "platform": "portal",
    "paper_hcfa": "paper_hcfa",
    "paper": "paper_hcfa",
    "hcfa": "paper_hcfa",
    "cms-1500": "paper_hcfa",
    "cms1500": "paper_hcfa",
    "specialized_invoice": "specialized_invoice",
    "specialized invoice": "specialized_invoice",
    "invoice": "specialized_invoice",
    "manual_review": "manual_review",
    "manual review": "manual_review",
    "manual": "manual_review",
}


@dataclass(frozen=True, slots=True)
class RowError:
    row: int
    """The file's row number (the header is row 1); 0 for the file as a whole."""
    problem: str


@dataclass(frozen=True, slots=True)
class RoutingPreview:
    rows: tuple[RouteRow, ...]
    errors: tuple[RowError, ...]
    warnings: tuple[RowError, ...] = ()
    added: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()


def _route_word(value: str) -> Route | None:
    text = " ".join(value.split()).lower()
    if not text:
        return None
    return ROUTE_WORDS.get(text) or ROUTE_WORDS.get(text.replace(" ", "_"))


def label_key(value: str) -> str:
    """A label as it is matched: case and spaces ignored."""
    return " ".join(value.split()).casefold()


def read_rows(text: str, labels: Mapping[str, Route]) -> tuple[list[RouteRow], list[RowError]]:
    """The rows of a routing spreadsheet saved as CSV, and each row's problem. A row with no
    route takes the route of its legacy label, when a person confirmed that label's route
    (`labels`, by `label_key`). A status column reads Active or Termed (the sheet's tabs)."""
    if len(text) > MAX_FILE_CHARS:
        raise ValidationError("the file is too large")
    reader = csv.reader(io.StringIO(text.lstrip("﻿")))
    try:
        header = next(reader)
    except StopIteration as empty:
        raise ValidationError("the file is empty") from empty
    names = [" ".join(h.split()).lower() for h in header]
    unknown = [n for n in names if n and n not in COLUMNS]
    if unknown:
        raise ValidationError(f"{unknown[0][:30]} is not a column this import reads")
    fields = [COLUMNS.get(n, "") for n in names]
    if "route" not in fields and "legacy_label" not in fields:
        raise ValidationError("the file needs a route column or a legacy label column")
    rows: list[RouteRow] = []
    errors: list[RowError] = []
    count = 0
    for number, values in enumerate(reader, start=2):
        if not any(v.strip() for v in values):
            continue
        count += 1
        if count > MAX_ROWS:
            raise ValidationError(f"a routing matrix has at most {MAX_ROWS} rows")
        raw = {f: (values[i].strip() if i < len(values) else "") for i, f in enumerate(fields) if f}
        try:
            label = raw.get("legacy_label", "")
            route = _route_word(raw.get("route", ""))
            if raw.get("route", "").strip() and route is None:
                raise ValidationError(
                    f"{raw['route'][:30]} is not a route: use " + ", ".join(ROUTES)
                )
            if route is None and label:
                route = labels.get(label_key(label))
                if route is None:
                    raise ValidationError(
                        "the legacy label has no confirmed route yet: confirm it in the label"
                        " list or give a route"
                    )
            if route is None:
                raise ValidationError("give a route")
            status_text = raw.get("status", "").strip().lower() or "active"
            if status_text not in ("active", "termed", "terminated", "inactive"):
                raise ValidationError("the status is Active or Termed")
            rows.append(
                clean_row(
                    RouteRow(
                        route=route,
                        status="active" if status_text == "active" else "termed",
                        payer_id=raw.get("payer_id", ""),
                        plan=raw.get("plan", ""),
                        group=raw.get("group", ""),
                        branch_id=raw.get("branch_id", ""),
                        order_type=raw.get("order_type", ""),
                        effective_from=_day(raw.get("effective_from", ""), "the first day"),
                        effective_to=_day(raw.get("effective_to", ""), "the last day"),
                        reason=raw.get("reason", ""),
                        destination=raw.get("destination", ""),
                        legacy_label=label,
                    )
                )
            )
        except ValidationError as problem:
            errors.append(RowError(number, str(problem)))
    return rows, errors


def conflicts(rows: Sequence[RouteRow]) -> list[RowError]:
    """Warnings, not errors: active rows of the same scope whose dates overlap and whose
    routes differ. A claim they both fit is held for review."""
    found: list[RowError] = []
    by_scope: dict[str, list[tuple[int, RouteRow]]] = {}
    for number, row in enumerate(rows, start=1):
        if row.status != "active":
            continue
        scope = "|".join(f"{k}={v}" for k, v in sorted(row.scope().items()))
        by_scope.setdefault(scope, []).append((number, row))
    for group in by_scope.values():
        for i, (first_number, first) in enumerate(group):
            for second_number, second in group[i + 1 :]:
                if first.route == second.route:
                    continue
                start = max(first.effective_from or date.min, second.effective_from or date.min)
                end = min(first.effective_to or date.max, second.effective_to or date.max)
                if start <= end:
                    found.append(
                        RowError(
                            second_number,
                            f"overlaps row {first_number} with a different route: claims both"
                            " fit will be held for review",
                        )
                    )
    return found


def preview(
    read: Sequence[RouteRow],
    errors: Sequence[RowError],
    current: Sequence[RouteRow],
    *,
    merge: bool,
) -> RoutingPreview:
    """What an import would save as the next draft: its rows (merged into the current ones
    when asked, a row replacing the one with the same scope and first day), each row's
    problem, the conflicts, and the rows added, changed and taken out (by key)."""
    rows = list(read)
    if merge:
        given = {r.key for r in read}
        rows = [r for r in current if r.key not in given] + rows
    before = {r.key: r for r in current}
    after = {r.key: r for r in rows}
    added = sorted(k for k in after if k not in before)
    changed = sorted(k for k, r in after.items() if k in before and before[k] != r)
    removed = sorted(k for k in before if k not in after)
    found_errors = list(errors)
    if not found_errors:
        try:
            rows = list(check_rows(rows))
        except ValidationError as problem:
            found_errors = [RowError(0, str(problem))]
    return RoutingPreview(
        rows=tuple(rows),
        errors=tuple(found_errors),
        warnings=tuple(conflicts(rows)),
        added=tuple(added),
        changed=tuple(changed),
        removed=tuple(removed),
    )


# ---- the existing product's labels ---------------------------------------------------------

MAX_LABEL = 80
MAX_NOTE = 500


@dataclass(frozen=True, slots=True)
class RouteLabel:
    """One of the existing product's claim route labels, mapped to a route. Used by an
    import only once a person confirms it."""

    id: UUID
    tenant_id: UUID
    label: str
    created_at: datetime
    updated_at: datetime
    route: Route | None = None
    claim_status: str = ""
    """The claim status the label meant, as words (for example "ready"), when known."""
    note: str = ""
    confirmed: bool = False
    confirmed_at: datetime | None = None
    confirmed_by: UUID | None = None
    updated_by: UUID | None = None

    @property
    def key(self) -> str:
        return label_key(self.label)


def clean_label(label: RouteLabel) -> RouteLabel:
    text = " ".join(label.label.split())
    if not text:
        raise ValidationError("give the label as the existing product writes it")
    if len(text) > MAX_LABEL:
        raise ValidationError(f"a label is at most {MAX_LABEL} characters")
    note = " ".join(label.note.split())
    if len(note) > MAX_NOTE:
        raise ValidationError(f"a note is at most {MAX_NOTE} characters")
    if label.confirmed and label.route is None:
        raise ValidationError("choose the route before confirming the label")
    return replace(
        label,
        label=text,
        route=route_of(label.route) if label.route is not None else None,
        claim_status=" ".join(label.claim_status.split())[:MAX_FIELD],
        note=note,
    )


STARTER_LABELS: tuple[str, ...] = ("Billing", "Ready For Platform", "Ready for HCFA")
"""Generic claim-status words, offered to every organization as unmapped suggestions only.

They are common workflow-status words in DME billing ("Billing", "Ready For Platform" for a
payer portal or clearinghouse, "Ready for HCFA" for a paper CMS-1500 form). They carry no
customer's policy: each is listed with no route and unconfirmed, is never saved until a person
maps it, and an organization's own label words come from its own import. The text is kept as
is because saved labels are matched on these words (`label_key`), so renaming them would change
how organizations' saved labels line up."""


def confirmed_routes(labels: Iterable[RouteLabel]) -> dict[str, Route]:
    return {
        label.key: label.route for label in labels if label.confirmed and label.route is not None
    }


# ---- a route driving how the claim goes out (wave 3, t_0103) ---------------------------------

ROUTE_TEXT: dict[str, str] = {str(k): v for k, v in ROUTE_LABEL.items()}
ROUTE_SEND_HOW: dict[str, str] = {
    "portal": "through the payer's portal or platform",
    "paper_hcfa": "on paper (CMS-1500 / HCFA)",
    "specialized_invoice": "as the payer's specialized invoice, on paper or through its portal",
}
"""How a person sends a claim whose route is not the clearinghouse."""

ROUTE_REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "clearinghouse": (
        "payer_claims_id",
        "member_id",
        "billing_npi",
        "billing_tax_id",
        "diagnoses",
        "service_dates",
    ),
    "portal": ("member_id", "billing_npi", "diagnoses", "service_dates", "destination"),
    "paper_hcfa": (
        "payer_claims_address",
        "member_id",
        "billing_npi",
        "billing_tax_id",
        "diagnoses",
        "service_dates",
    ),
    "specialized_invoice": ("destination", "member_id", "service_dates", "invoice_terms"),
    "manual_review": (),
}
"""What each route needs filled before the claim goes out that way. A starter list: needs
the organization's billing lead's review (DME billing/compliance)."""


def required_fields(route: str, destination: str = "") -> tuple[str, ...]:
    found = ROUTE_REQUIRED_FIELDS.get(route, ())
    if destination and "destination" not in found:
        return (*found, "destination")
    return found


def route_stop_text(route: str) -> str:
    """Why a claim on this route is not sent electronically, or empty when it may be. The
    clearinghouse and manual review (which holds the claim anyway) say nothing."""
    how = ROUTE_SEND_HOW.get(route)
    if how is None:
        return ""
    return (
        f"the claim's route is {ROUTE_TEXT[route].lower()}: send it {how}, "
        "not through the clearinghouse"
    )


def idempotency_key(
    claim_id: UUID, route: str, rule_set_id: UUID | None, rule_version: int | None
) -> str:
    """The same text for the same claim, route and matrix version, so sending it again is
    one transmission with another attempt, never a second one."""
    text = f"{claim_id}|{route}|{rule_set_id or ''}|{rule_version or 0}"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:40]
