"""An organization's choices in the Check Studio: its safety switches, the starter pack's
review, its checks chosen by item code, and the history of every change.

The Studio writes to the settings that already run the checks (the order check settings,
billing's scrub settings and the rule sets of a payer), so every existing screen keeps
working and shows the same values. Only what no existing setting can hold is kept here:
a check switched on for an item code (HCPCS), the two safety switches and the starter
pack's review.

The safety switches are the owner's approved changes: mandatory checks locked, and a
payer's checks added to the order type's. An organization made after them has both on (it
has no row). One made before has a row with both off, written by the migration, and keeps
today's behavior until a person switches each on after a preview; each switch is audited.

The platform's starter pack (the catalog's defaults: mandatory and recommended on,
optional off) is a draft marked "needs your review" until the organization's approver
reviews it; nothing of it is applied before.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, get_args
from uuid import UUID

from connect.modules.rules.domain.catalog import CatalogCheck, mandatory_order_checks
from connect.modules.rules.domain.lists import LIST_DEFAULTS, LIST_LEVELS
from connect.platform.common.errors import ConflictError, ValidationError

StudioSeverity = Literal["off", "information", "warning", "error"]
STUDIO_SEVERITIES: tuple[StudioSeverity, ...] = get_args(StudioSeverity)
ScrubSeverity = Literal["off", "warning", "error"]
SCRUB_SEVERITIES: tuple[ScrubSeverity, ...] = get_args(ScrubSeverity)

ScopeKind = Literal["all", "order_type", "payer", "hcpcs"]
SCOPE_KINDS: tuple[ScopeKind, ...] = get_args(ScopeKind)

StarterState = Literal["needs_review", "reviewed"]
ChoiceState = Literal["active", "restored"]
StudioAction = Literal[
    "set",
    "cloned",
    "restored",
    "switched",
    "starter_reviewed",
    "starter_applied",
    "custom",
    "template",
    "reevaluated",
]
"""A level kept by the Studio (t_0096) is written as `set`."""

STATUSES: tuple[str, ...] = ("open", "on_hold", "done", "cancelled")
DEFAULT_STATUS = "done"
"""The move an order check runs on when the Studio names none: completing the order."""

_HCPCS = re.compile(r"^[A-Z][0-9]{4}$")

NEEDS_KINDS = frozenset({"documents_present", "auth_documents_present", "continued_use_documented"})
"""Order checks whose setting names document kinds: the Studio asks for them."""

SETUP_CHECK = "healthcare_setup"
"""The order check "setup missing" (Healthcare Core readiness), medical organizations only."""
LEVEL_DEFAULTS: dict[str, str] = {
    "underpayments": "off",
    "revenue_leakage": "off",
    "denial_recommendations": "off",
    SETUP_CHECK: "warning",
    **LIST_DEFAULTS,
}
"""The checks whose level the Studio keeps itself (`rules_check_levels`, t_0096), with the
level an organization has before it sets one: the revenue review checks (billing's
`REVIEW_CHECKS`) are off, "setup missing" is a warning."""
REVIEW_LEVELS: tuple[str, ...] = ("off", "warning")
"""A revenue review check only ever suggests: it is off or shown as a warning."""
SETUP_LEVELS: tuple[str, ...] = ("off", "information", "warning", "error")


def level_of(key: str, kept: Mapping[str, str]) -> str:
    """The level a check runs at: what the organization set, else its default."""
    return kept.get(key, LEVEL_DEFAULTS.get(key, "off"))


def check_level(key: str, severity: str) -> str:
    """A level the Studio may keep for the check."""
    allowed = (
        SETUP_LEVELS
        if key == SETUP_CHECK
        else LIST_LEVELS
        if key in LIST_DEFAULTS
        else REVIEW_LEVELS
    )
    if key not in LEVEL_DEFAULTS:
        raise ValidationError("the Studio keeps no level for that check")
    if severity not in allowed:
        raise ValidationError(f"choose {', '.join(allowed)}")
    return severity


@dataclass(frozen=True, slots=True)
class Switches:
    tenant_id: UUID
    mandatory_lock: bool = True
    payer_adds: bool = True
    starter: StarterState = "needs_review"
    reviewed_by: UUID | None = None
    reviewed_at: datetime | None = None
    updated_at: datetime | None = None
    updated_by: UUID | None = None
    kept: bool = False
    """A row is kept for the organization. An organization without one was made after the
    change, and has both switches on."""


def new_organization(tenant_id: UUID) -> Switches:
    return Switches(tenant_id=tenant_id)


@dataclass(frozen=True, slots=True)
class Scope:
    kind: ScopeKind = "all"
    order_type: str = ""
    payer_id: str = ""
    hcpcs: str = ""
    status: str = DEFAULT_STATUS

    def describe(self) -> str:
        match self.kind:
            case "all":
                return "every order"
            case "order_type":
                return f"order type {self.order_type}"
            case "payer":
                more = f", order type {self.order_type}" if self.order_type else ""
                return f"payer {self.payer_id}{more}"
            case _:
                return f"item code {self.hcpcs}"


def clean_hcpcs(value: str) -> str:
    code = value.strip().upper()
    if not _HCPCS.match(code):
        raise ValidationError("an item code is a letter and four digits, such as E0601")
    return code


def clean_scope(
    kind: str, *, order_type: str = "", payer_id: str = "", hcpcs: str = "", status: str = ""
) -> Scope:
    if kind not in SCOPE_KINDS:
        raise ValidationError(
            "choose the scope: every order, an order type, a payer or an item code"
        )
    chosen_status = (status or DEFAULT_STATUS).strip()
    if chosen_status not in STATUSES:
        raise ValidationError("choose the status the check runs on")
    found: ScopeKind = "all"
    for k in SCOPE_KINDS:
        if k == kind:
            found = k
    if found == "order_type" and not order_type.strip():
        raise ValidationError("choose the order type")
    if found == "payer" and not payer_id.strip():
        raise ValidationError("choose the payer")
    return Scope(
        kind=found,
        order_type=order_type.strip() if found in ("order_type", "payer") else "",
        payer_id=payer_id.strip()[:80] if found == "payer" else "",
        hcpcs=clean_hcpcs(hcpcs) if found == "hcpcs" else "",
        status=chosen_status,
    )


def severity_of(value: str) -> StudioSeverity:
    for severity in STUDIO_SEVERITIES:
        if severity == value:
            return severity
    raise ValidationError("choose off, information, warning or error")


def scrub_severity_of(value: str) -> ScrubSeverity:
    for severity in SCRUB_SEVERITIES:
        if severity == value:
            return severity
    raise ValidationError("a claim check is off, a warning or an error")


def locked(check: CatalogCheck, switches: Switches, status: str = DEFAULT_STATUS) -> bool:
    """With the lock on, a mandatory check, or one carried out by the same order check as a
    mandatory one, cannot be lowered on completing an order."""
    if not switches.mandatory_lock or status != DEFAULT_STATUS:
        return False
    if check.mandatory:
        return True
    return check.impl.kind == "order_check" and check.impl.key in mandatory_order_checks()


def check_change(
    check: CatalogCheck, severity: StudioSeverity, switches: Switches, status: str = DEFAULT_STATUS
) -> None:
    """What the Studio refuses: a check no existing check carries out; one only Intake's or
    the platform's code sets; and, with the lock on, a mandatory check switched off or made
    non-blocking."""
    if not check.impl.available:
        raise ValidationError("this check is not available yet")
    if not check.impl.configurable:
        raise ValidationError(
            "this check is built in, or set on Intake's screens: the Studio shows it only"
        )
    if locked(check, switches, status) and severity != "error":
        raise ConflictError(
            "a mandatory check is locked: it always blocks when it applies and cannot be"
            " switched off or made a warning"
        )


def check_scope(check: CatalogCheck, scope: Scope) -> None:
    if check.impl.kind in ("review", "library") and scope.kind != "all":
        raise ValidationError("this check is set for the whole organization")
    if check.impl.kind == "scrub" and scope.kind not in ("all", "payer"):
        raise ValidationError("a claim check is set for every claim or for one payer")
    if check.impl.kind == "scrub" and scope.order_type:
        raise ValidationError("a claim check for a payer names no order type")


@dataclass(frozen=True, slots=True)
class CodeChoice:
    """A check switched on by the Studio for orders with an item code (HCPCS)."""

    id: UUID
    tenant_id: UUID
    check_key: str
    """The catalog key."""
    order_check: str
    """The order check that carries it out."""
    hcpcs: str
    status: str
    severity: StudioSeverity
    state: ChoiceState
    created_at: datetime
    updated_at: datetime
    created_by: UUID | None = None
    updated_by: UUID | None = None
    cloned_from: UUID | None = None
    note: str = ""


@dataclass(frozen=True, slots=True)
class StudioLine:
    """One change made in the Studio. Only ever added."""

    id: UUID
    tenant_id: UUID
    at: datetime
    action: StudioAction
    check_key: str = ""
    by_user: UUID | None = None
    detail: Mapping[str, Any] = field(default_factory=dict[str, Any])


def starter_changes(
    catalog: tuple[CatalogCheck, ...],
    existing: Mapping[str, str],
    switches: Switches,
) -> list[tuple[str, str, str]]:
    """What applying the reviewed starter pack would add to the settings of every order
    type on completion: (catalog key, order check, severity) for each recommended or
    mandatory order check not already chosen. A recommended one is added as a warning, so
    no order stops; a mandatory one as an error only when the lock is on. A check already
    chosen keeps the organization's severity."""
    best: dict[str, CatalogCheck] = {}
    for check in catalog:
        if check.impl.kind != "order_check" or not check.default_on:
            continue
        key = check.impl.key
        if key in existing or key in NEEDS_KINDS:
            continue
        if key not in best or (check.mandatory and not best[key].mandatory):
            best[key] = check
    return [
        (
            check.key,
            key,
            "error" if check.mandatory and switches.mandatory_lock else "warning",
        )
        for key, check in best.items()
    ]
