"""Fee schedules, their versions and lines, how an order item is priced, and the patient's
share estimate.

A schedule belongs to one payer (by the payer's id in coverage) or, with no payer, is the
client's default schedule, used for self pay and whenever a payer has no line for a code.
A schedule may be narrowed to one branch or one region (a state code); a lookup tries the
narrow ones first. A schedule has numbered versions; each version is the whole list of
lines as saved, applies from a day (or from the beginning) and is never changed. The
version in force on a day is the highest number that applies by then.

A line prices one billing code (for a medical supplier, an HCPCS code) and price type
(purchase, rental or maintenance), with up to four modifiers, the charge and the allowed
amount, the maximum units, whether a payer must approve it first, the rental months it
covers, and optional days of its own. When two lines fit, the one that starts latest wins
(a new price from a day on); two lines for the same code, price type and modifiers that
start on the same day may not cover the same rental months, so a lookup never has two
answers.

Money is whole cents. The share estimate keeps every input and step of its calculation.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any, Literal, cast, get_args
from uuid import UUID

from connect.modules.billing.domain.money import (
    CURRENCY,
    MAX_CENTS,
    basis_points,
    clean_cents,
    share,
    words,
)
from connect.platform.common.errors import ValidationError

PURCHASE = "PUR"
RENTAL = "RENT"
"""The codes of the client's `price_type` list billing treats specially."""

RecordSource = Literal["person", "intake", "legacy"]
RECORD_SOURCES: tuple[RecordSource, ...] = get_args(RecordSource)

ScheduleKind = Literal["standard", "medicare", "va"]
SCHEDULE_KINDS: tuple[ScheduleKind, ...] = get_args(ScheduleKind)
SCHEDULE_KIND_LABEL: dict[ScheduleKind, str] = {
    "standard": "Standard",
    "medicare": "Medicare (allowed amounts from the Medicare fee schedule)",
    "va": "Veterans Affairs",
}

MAX_LINES = 5000
MAX_MODIFIERS = 4
MAX_RENTAL_MONTH = 99
MAX_UNITS = 99999
MAX_NAME = 120
MAX_NOTE = 500
MAX_ALERT = 200
MAX_NARRATIVE = 80
"""A claim line's note (NTE in the 837) is at most 80 characters."""

_CODE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,19}$")
_MODIFIER = re.compile(r"^[A-Z0-9]{2}$")
_PRICE_TYPE = re.compile(r"^[A-Z0-9_]{0,20}$")
_REGION = re.compile(r"^([A-Z]{2})?$")
_PAYER = re.compile(r"^[A-Za-z0-9 ._\-]{0,40}$")


@dataclass(frozen=True, slots=True)
class FeeSchedule:
    id: UUID
    tenant_id: UUID
    name: str
    created_at: datetime
    updated_at: datetime
    payer_id: str = ""
    """The payer's id in coverage. Empty: the client's default schedule."""
    branch_id: UUID | None = None
    region: str = ""
    """A two-letter state code, or empty for every region."""
    currency: str = CURRENCY
    active: bool = True
    created_by: UUID | None = None
    updated_by: UUID | None = None
    source: RecordSource = "person"
    legacy_id: str | None = None
    """The schedule's id in the existing product. Never shown in a browser."""
    kind: ScheduleKind = "standard"
    """A Medicare schedule's lines may take their allowed amount from the Medicare fee
    schedule for the patient's state and ZIP; a VA schedule holds Veterans Affairs rates."""
    comments: str = ""
    """A person's comments on the schedule (the old Fee Schedule's Comments)."""
    plan_id: str = ""
    """The payer's plan the schedule is for, by the plan's code (as a policy's plan number
    writes it; t_0095). Empty, as every schedule before was: every plan."""
    billing_entity_id: str = ""
    """The billing entity the schedule is for (t_0095). Empty: every entity."""

    @property
    def default(self) -> bool:
        return not self.payer_id

    @property
    def narrowed(self) -> bool:
        """Narrowed to a plan or a billing entity: found only when a lookup names it."""
        return bool(self.plan_id or self.billing_entity_id)


@dataclass(frozen=True, slots=True)
class FeeVersion:
    id: UUID
    tenant_id: UUID
    schedule_id: UUID
    number: int
    created_at: datetime
    effective_from: date | None = None
    """None: from the beginning, for every day."""
    note: str = ""
    created_by: UUID | None = None
    by_module: str = ""
    needs_approval: bool = False
    """Saved while the organization's approval switch was on (t_0107): pricing uses it only
    once a second person approved it. Every version saved before is False."""
    decision: str = ""
    """`approved` or `rejected` by that person; empty while it waits."""
    decided_by: UUID | None = None
    decided_at: datetime | None = None
    decision_note: str = ""

    @property
    def usable(self) -> bool:
        """Pricing may use it: no approval was needed, or it was approved."""
        return not self.needs_approval or self.decision == "approved"

    @property
    def state(self) -> str:
        """`in_use`, `waiting` or `rejected`."""
        if self.decision == "rejected":
            return "rejected"
        return "in_use" if self.usable else "waiting"

    def applies_on(self, day: date) -> bool:
        return self.effective_from is None or self.effective_from <= day


@dataclass(frozen=True, slots=True)
class FeeLine:
    id: UUID
    code: str
    charge_cents: int
    price_type: str = ""
    authorization_required: bool = False
    allowed_cents: int | None = None
    max_units: int = 0
    """0: no limit is kept."""
    modifiers: tuple[str, ...] = ()
    rental_month_from: int | None = None
    rental_month_to: int | None = None
    """The rental months the line prices (1 is the first month). None: every month."""
    starts_on: date | None = None
    ends_on: date | None = None
    cost_cents: int | None = None
    """What the item costs the organization, per unit, for the margin. None: not kept."""
    alert: str = ""
    """Shown to a person whenever the code is priced, for example "needs a CMN"."""
    narrative: str = ""
    """Carried to the claim line as its note."""
    preferred: bool = False
    """This line's price type is the code's default: an item that names no price type is
    priced by it before the code's other lines."""
    medicare_allowed: bool = False
    """The allowed amount comes from the Medicare fee schedule for the patient's state and
    ZIP, when it has a rate (else the line's own allowed amount)."""
    details: Mapping[str, Any] = field(default_factory=dict[str, Any], hash=False)
    """The old Fee Schedule Detail's other fields, kept as written (`LINE_DETAILS`): how
    the item is billed (frequency, period, unit of measure), the CBA and rural prices of a
    Medicare line, the cost's name. Pricing does not read them."""

    def in_force(self, day: date) -> bool:
        return (self.starts_on is None or self.starts_on <= day) and (
            self.ends_on is None or day <= self.ends_on
        )

    def covers_month(self, month: int) -> bool:
        low = self.rental_month_from or 1
        high = self.rental_month_to or MAX_RENTAL_MONTH
        return low <= month <= high


# ---- cleaning ---------------------------------------------------------------------------


def clean_code(value: str, what: str = "a line") -> str:
    code = "".join(value.split()).upper()
    if not code:
        raise ValidationError(f"{what} needs a billing code")
    if not _CODE.match(code):
        raise ValidationError(f"{code[:24]} is not a billing code")
    return code


def clean_modifiers(values: Iterable[str], code: str) -> tuple[str, ...]:
    found = tuple(dict.fromkeys("".join(v.split()).upper() for v in values if v.strip()))
    if len(found) > MAX_MODIFIERS:
        raise ValidationError(f"{code} can have at most {MAX_MODIFIERS} modifiers")
    for value in found:
        if not _MODIFIER.match(value):
            raise ValidationError(f"{value[:8]} is not a modifier: two letters or digits")
    return found


def clean_price_type(value: str) -> str:
    code = value.strip().upper()
    if not _PRICE_TYPE.match(code):
        raise ValidationError(f"{code[:24]} is not a price type")
    return code


def clean_name(value: str) -> str:
    name = " ".join(value.split())
    if not name:
        raise ValidationError("give the schedule a name")
    if len(name) > MAX_NAME:
        raise ValidationError(f"a name is at most {MAX_NAME} characters")
    return name


MAX_COMMENTS = 2000


def clean_comments(value: str) -> str:
    text = value.strip()
    if len(text) > MAX_COMMENTS:
        raise ValidationError(f"comments are at most {MAX_COMMENTS} characters")
    return text


def clean_note(value: str) -> str:
    return " ".join(value.split())[:MAX_NOTE]


def clean_region(value: str) -> str:
    region = value.strip().upper()
    if not _REGION.match(region):
        raise ValidationError("a region is a two-letter state code")
    return region


def clean_payer_id(value: str) -> str:
    payer = value.strip()
    if not _PAYER.match(payer):
        raise ValidationError("a payer id is up to 40 letters, digits, spaces, ., - or _")
    return payer


_SCOPE_ID = re.compile(r"^[A-Za-z0-9 ._\-/]{0,45}$")


def clean_schedule_scope(*, payer_id: str, plan_id: str, billing_entity_id: str) -> tuple[str, str]:
    """A schedule's plan (by its code, as policies write the plan number) and billing entity
    (t_0095). A plan needs the payer it belongs to."""
    plan = " ".join(plan_id.split()).upper()
    entity = billing_entity_id.strip()
    if not _SCOPE_ID.match(plan) or not _SCOPE_ID.match(entity):
        raise ValidationError("a plan or billing entity is up to 45 letters, digits and . _ - /")
    if plan and not payer_id.strip():
        raise ValidationError("a schedule for a plan names the plan's payer")
    return plan, entity


def clean_line(line: FeeLine) -> FeeLine:
    code = clean_code(line.code)
    price_type = clean_price_type(line.price_type)
    charge = clean_cents(line.charge_cents, f"the charge for {code}")
    allowed = line.allowed_cents
    if allowed is not None:
        allowed = clean_cents(allowed, f"the allowed amount for {code}")
    cost = line.cost_cents
    if cost is not None:
        cost = clean_cents(cost, f"the cost of {code}")
    alert = " ".join(line.alert.split())
    if len(alert) > MAX_ALERT:
        raise ValidationError(f"the alert for {code} is at most {MAX_ALERT} characters")
    narrative = " ".join(line.narrative.split())
    if len(narrative) > MAX_NARRATIVE:
        raise ValidationError(f"the claim note for {code} is at most {MAX_NARRATIVE} characters")
    if not 0 <= line.max_units <= MAX_UNITS:
        raise ValidationError(f"the units for {code} cannot be negative")
    low, high = line.rental_month_from, line.rental_month_to
    if (low is not None or high is not None) and price_type != RENTAL:
        raise ValidationError(f"only a rental line of {code} names rental months")
    for month in (low, high):
        if month is not None and not 1 <= month <= MAX_RENTAL_MONTH:
            raise ValidationError(f"a rental month of {code} is 1 to {MAX_RENTAL_MONTH}")
    if low is not None and high is not None and high < low:
        raise ValidationError(f"the rental months of {code} end before they start")
    if line.starts_on and line.ends_on and line.ends_on < line.starts_on:
        raise ValidationError(f"the end date for {code} is before its start date")
    return FeeLine(
        id=line.id,
        code=code,
        charge_cents=charge,
        price_type=price_type,
        authorization_required=line.authorization_required,
        allowed_cents=allowed,
        max_units=line.max_units,
        modifiers=clean_modifiers(line.modifiers, code),
        rental_month_from=low,
        rental_month_to=high,
        starts_on=line.starts_on,
        ends_on=line.ends_on,
        cost_cents=cost,
        alert=alert,
        narrative=narrative,
        preferred=line.preferred and bool(price_type),
        medicare_allowed=line.medicare_allowed,
        details=clean_line_details(line.details, code),
    )


DetailKind = Literal["text", "flag", "number", "cents"]
LINE_DETAILS: dict[str, DetailKind] = {
    "allowed_frequency": "text",
    "billing_period": "text",
    "interval": "text",
    "dor_narrative": "text",
    "notes": "text",
    "billing_uom": "text",
    "billing_qty": "number",
    "calculate_buom": "flag",
    "span_flag": "flag",
    "taxable": "flag",
    "alert_on_zero": "flag",
    "convert_to_purchase": "flag",
    "period_name": "text",
    "cost_name": "text",
    "order_type": "text",
    "package_legacy_id": "text",
    "cba": "text",
    "cba_name": "text",
    "cba_allowed_cents": "cents",
    "rural_charge_cents": "cents",
    "rural_allowed_cents": "cents",
    "non_rural_charge_cents": "cents",
    "non_rural_allowed_cents": "cents",
}
"""The fields of a line kept as written, and what each holds."""
MAX_DETAIL_TEXT = 200


def clean_line_details(values: Mapping[str, Any], code: str) -> dict[str, Any]:
    """A line's details: only the known fields, each of its kind. Empty and false values
    are left out."""
    kept: dict[str, Any] = {}
    for key, value in values.items():
        kind = LINE_DETAILS.get(key)
        if kind is None:
            raise ValidationError(f"{key} is not a field of a fee schedule line")
        if value is None or value == "" or value is False:
            continue
        if kind == "text":
            text = " ".join(str(value).split())
            if len(text) > MAX_DETAIL_TEXT:
                raise ValidationError(f"{key} of {code} is at most {MAX_DETAIL_TEXT} characters")
            if text:
                kept[key] = text
        elif kind == "flag":
            kept[key] = bool(value)
        elif isinstance(value, bool) or not isinstance(value, int):
            raise ValidationError(f"{key} of {code} is a whole number")
        elif kind == "cents":
            kept[key] = clean_cents(value, f"{key} of {code}")
        elif not 0 <= value <= MAX_UNITS:
            raise ValidationError(f"{key} of {code} is 0 to {MAX_UNITS}")
        else:
            kept[key] = value
    return kept


def _months_overlap(one: FeeLine, other: FeeLine) -> bool:
    low = max(one.rental_month_from or 1, other.rental_month_from or 1)
    high = min(one.rental_month_to or MAX_RENTAL_MONTH, other.rental_month_to or MAX_RENTAL_MONTH)
    return low <= high


def check_lines(lines: Sequence[FeeLine]) -> tuple[FeeLine, ...]:
    """The lines of one version, cleaned. Two lines for the same code, price type and
    modifiers that start on the same day and cover the same rental months are refused:
    neither would be the latest start."""
    if len(lines) > MAX_LINES:
        raise ValidationError(f"a schedule can have at most {MAX_LINES} lines")
    cleaned = [clean_line(line) for line in lines]
    preferred: dict[tuple[str, tuple[str, ...]], str] = {}
    for line in cleaned:
        if not line.preferred:
            continue
        key = (line.code, tuple(sorted(line.modifiers)))
        if preferred.setdefault(key, line.price_type) != line.price_type:
            raise ValidationError(f"{line.code} can have one default price type")
    by_key: dict[tuple[str, str, tuple[str, ...]], list[FeeLine]] = {}
    for line in cleaned:
        key = (line.code, line.price_type, tuple(sorted(line.modifiers)))
        for other in by_key.get(key, []):
            if line.starts_on == other.starts_on and _months_overlap(line, other):
                kind = f" {line.price_type}" if line.price_type else ""
                raise ValidationError(f"two{kind} lines for {line.code} overlap")
        by_key.setdefault(key, []).append(line)
    return tuple(cleaned)


# ---- looking up a price -----------------------------------------------------------------

Reason = Literal[
    "payer_plan_branch",
    "payer_plan",
    "payer_entity",
    "default_entity",
    "payer_branch",
    "payer_region",
    "payer",
    "default_branch",
    "default_region",
    "default",
    "none",
]

REASON_WORDS: dict[Reason, str] = {
    "payer_plan_branch": "the payer's schedule for the patient's plan at the order's branch",
    "payer_plan": "the payer's schedule for the patient's plan",
    "payer_entity": "the payer's schedule for the billing entity",
    "default_entity": "the default schedule for the billing entity",
    "payer_branch": "the payer's schedule for the order's branch",
    "payer_region": "the payer's schedule for the contact's region",
    "payer": "the payer's schedule",
    "default_branch": "the default schedule for the order's branch",
    "default_region": "the default schedule for the contact's region",
    "default": "the default schedule",
    "none": "no schedule has a line for this code",
}


@dataclass(frozen=True, slots=True)
class PriceAsk:
    """What is priced: a code, its price type and modifiers, the day and rental month."""

    code: str
    day: date
    price_type: str = ""
    modifiers: tuple[str, ...] = ()
    rental_month: int | None = None
    quantity: int = 1


@dataclass(frozen=True, slots=True)
class Quote:
    code: str
    reason: Reason
    why: str
    """The reason the schedule was chosen, in words."""
    day: date
    price_type: str = ""
    modifiers: tuple[str, ...] = ()
    rental_month: int | None = None
    quantity: int = 1
    charge_cents: int | None = None
    """Per unit. None when no schedule has a line."""
    allowed_cents: int | None = None
    currency: str = CURRENCY
    max_units: int = 0
    authorization_required: bool | None = None
    schedule_id: UUID | None = None
    version_id: UUID | None = None
    version: int | None = None
    line_id: UUID | None = None
    cost_cents: int | None = None
    """Per unit, when the line keeps one."""
    alert: str = ""
    narrative: str = ""
    allowed_from: str = ""
    """Where the allowed amount came from when not the line: "medicare"."""
    medicare_allowed: bool = False

    @property
    def found(self) -> bool:
        return self.charge_cents is not None

    @property
    def total_cents(self) -> int | None:
        return None if self.charge_cents is None else self.charge_cents * self.quantity

    @property
    def allowed_total_cents(self) -> int | None:
        """The allowed amount for the whole quantity, else the charge when none is kept."""
        unit = self.allowed_cents if self.allowed_cents is not None else self.charge_cents
        return None if unit is None else unit * self.quantity

    @property
    def margin_cents(self) -> int | None:
        """What the organization keeps per unit of the allowed amount (else the charge)
        over the cost; None when no cost is kept."""
        unit = self.allowed_cents if self.allowed_cents is not None else self.charge_cents
        return None if unit is None or self.cost_cents is None else unit - self.cost_cents


def version_on(versions: Iterable[FeeVersion], day: date) -> FeeVersion | None:
    """The version in force on a day: the highest number that applies by then. A version
    still waiting for approval, or rejected, is never in force."""
    applying = [v for v in versions if v.usable and v.applies_on(day)]
    return max(applying, key=lambda v: v.number) if applying else None


def pick_line(lines: Iterable[FeeLine], ask: PriceAsk) -> FeeLine | None:
    """The line for the ask, or None. A line must be for the code and in force on the day;
    a line with modifiers fits only an item with the same ones; a rental line names the
    month or none. The exact price type wins over a line without one; for an item with no
    price type, the code's default price type wins; then the exact modifiers over a line
    without any, then the latest start."""
    month = ask.rental_month or 1
    wanted = frozenset(ask.modifiers)
    found: list[tuple[tuple[bool, bool, bool, date], FeeLine]] = []
    for line in lines:
        if line.code != ask.code or not line.in_force(ask.day):
            continue
        if ask.price_type and line.price_type not in (ask.price_type, ""):
            continue
        if line.modifiers and wanted and frozenset(line.modifiers) != wanted:
            continue
        if line.price_type == RENTAL and not line.covers_month(month):
            continue
        score = (
            bool(ask.price_type) and line.price_type == ask.price_type,
            not ask.price_type and line.preferred,
            bool(wanted) and frozenset(line.modifiers) == wanted,
            line.starts_on or date.min,
        )
        found.append((score, line))
    if not found:
        return None
    found.sort(key=lambda pair: pair[0], reverse=True)
    return found[0][1]


@dataclass(frozen=True, slots=True)
class PricedSchedule:
    """A schedule with the version in force on the day and its lines."""

    schedule: FeeSchedule
    version: FeeVersion
    lines: tuple[FeeLine, ...]


def order_of_search(
    schedules: Iterable[FeeSchedule],
    *,
    payer_id: str,
    branch_id: UUID | None,
    region: str,
    plan_id: str = "",
    billing_entity_id: str = "",
) -> list[tuple[FeeSchedule, Reason]]:
    """The active schedules a lookup tries, the most specific first: the payer's for the
    branch, for the region, then for everyone; then the same of the default schedule.

    A schedule narrowed to a plan or a billing entity (t_0095) is tried only when the lookup
    names that plan or entity, before the others: the payer's for the plan at the branch,
    for the plan, for the entity, then the default for the entity. A lookup that names
    neither tries exactly the schedules it tried before."""
    found: list[tuple[FeeSchedule, Reason]] = []
    active = [s for s in schedules if s.active]
    broad = [s for s in active if not s.narrowed]

    def take(payer: str, *, branch: UUID | None, area: str, reason: Reason) -> None:
        for schedule in broad:
            if (schedule.payer_id, schedule.branch_id, schedule.region) == (payer, branch, area):
                found.append((schedule, reason))

    def take_narrow(
        payer: str, *, plan: str, entity: str, branch: UUID | None, reason: Reason
    ) -> None:
        for schedule in active:
            if (
                schedule.payer_id,
                schedule.plan_id,
                schedule.billing_entity_id,
                schedule.branch_id,
                schedule.region,
            ) == (payer, plan, entity, branch, ""):
                found.append((schedule, reason))

    plan = plan_id.strip()
    entity = billing_entity_id.strip()
    if payer_id and plan:
        if branch_id is not None:
            take_narrow(
                payer_id, plan=plan, entity="", branch=branch_id, reason="payer_plan_branch"
            )
        take_narrow(payer_id, plan=plan, entity="", branch=None, reason="payer_plan")
    if payer_id and entity:
        take_narrow(payer_id, plan="", entity=entity, branch=None, reason="payer_entity")
    if payer_id:
        if branch_id is not None:
            take(payer_id, branch=branch_id, area="", reason="payer_branch")
        if region:
            take(payer_id, branch=None, area=region, reason="payer_region")
        take(payer_id, branch=None, area="", reason="payer")
    if entity:
        take_narrow("", plan="", entity=entity, branch=None, reason="default_entity")
    if branch_id is not None:
        take("", branch=branch_id, area="", reason="default_branch")
    if region:
        take("", branch=None, area=region, reason="default_region")
    take("", branch=None, area="", reason="default")
    return found


def quote(
    ask: PriceAsk, tried: Sequence[tuple[PricedSchedule, Reason]], *, self_pay: bool
) -> Quote:
    """Price one ask from the schedules in the order they are tried."""
    for priced, reason in tried:
        line = pick_line(priced.lines, ask)
        if line is None:
            continue
        why = REASON_WORDS[reason]
        if reason.startswith("default"):
            if self_pay:
                why += ": the order is self pay"
            elif any(r.startswith("payer") for _p, r in tried):
                why += ": the payer's schedule has no line for this code"
            else:
                why += ": the payer has no schedule"
        return Quote(
            code=ask.code,
            reason=reason,
            why=why,
            day=ask.day,
            price_type=line.price_type or ask.price_type,
            modifiers=line.modifiers or ask.modifiers,
            rental_month=ask.rental_month,
            quantity=ask.quantity,
            charge_cents=line.charge_cents,
            allowed_cents=line.allowed_cents,
            currency=priced.schedule.currency,
            max_units=line.max_units,
            authorization_required=line.authorization_required,
            schedule_id=priced.schedule.id,
            version_id=priced.version.id,
            version=priced.version.number,
            line_id=line.id,
            cost_cents=line.cost_cents,
            alert=line.alert,
            narrative=line.narrative,
            medicare_allowed=line.medicare_allowed and priced.schedule.kind == "medicare",
        )
    return Quote(
        code=ask.code,
        reason="none",
        why=REASON_WORDS["none"],
        day=ask.day,
        price_type=ask.price_type,
        modifiers=ask.modifiers,
        rental_month=ask.rental_month,
        quantity=ask.quantity,
    )


# ---- the patient's share ----------------------------------------------------------------

CopayMode = Literal["added", "only", "none"]
COPAY_MODES: tuple[CopayMode, ...] = get_args(CopayMode)

SHARE_RULES = "patient_share"
"""The kind of rule set, owned by billing, that says how a payer splits the allowed
amount between the payer and the patient."""
SHARE_SCOPE = ("payer_id",)

SHARE_RULES_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "deductible": {"type": "boolean"},
        "coinsurance": {"type": "boolean"},
        "copay": {"enum": list(COPAY_MODES)},
        "out_of_pocket_cap": {"type": "boolean"},
    },
}


@dataclass(frozen=True, slots=True)
class ShareRule:
    """How the allowed amount is split. Without an approved rule set the default applies:
    the deductible first, then the co-insurance on the rest, a co-payment added, and never
    more than the out-of-pocket left."""

    deductible: bool = True
    coinsurance: bool = True
    copay: CopayMode = "added"
    out_of_pocket_cap: bool = True
    rule_set_id: UUID | None = None
    rule_version: int | None = None

    def body(self) -> dict[str, Any]:
        return {
            "deductible": self.deductible,
            "coinsurance": self.coinsurance,
            "copay": self.copay,
            "out_of_pocket_cap": self.out_of_pocket_cap,
        }


def copay_mode(value: object) -> CopayMode:
    for mode in COPAY_MODES:
        if mode == value:
            return mode
    raise ValidationError("the co-payment is added, the only share, or none")


def clean_share_rules(body: Mapping[str, Any]) -> dict[str, Any]:
    """The body of a `patient_share` rule set: which parts of the coverage apply."""
    known = {"deductible", "coinsurance", "copay", "out_of_pocket_cap"}
    unknown = sorted(set(body) - known)
    if unknown:
        raise ValidationError(f"{unknown[0]} is not part of a patient share rule")
    flags: dict[str, Any] = {}
    for key in ("deductible", "coinsurance", "out_of_pocket_cap"):
        value = body.get(key, True)
        if not isinstance(value, bool):
            raise ValidationError(f"{key} is true or false")
        flags[key] = value
    flags["copay"] = copay_mode(body.get("copay", "added"))
    return flags


def share_rule_of(body: Mapping[str, Any], rule_set_id: UUID, version: int) -> ShareRule:
    clean = clean_share_rules(body)
    return ShareRule(
        deductible=cast(bool, clean["deductible"]),
        coinsurance=cast(bool, clean["coinsurance"]),
        copay=copay_mode(clean["copay"]),
        out_of_pocket_cap=cast(bool, clean["out_of_pocket_cap"]),
        rule_set_id=rule_set_id,
        rule_version=version,
    )


@dataclass(frozen=True, slots=True)
class ShareInputs:
    """Everything the share estimate is computed from. Kept with the estimate."""

    allowed_cents: int
    deductible_remaining_cents: int | None = None
    coinsurance_points: int | None = None
    """Basis points: 20 % is 2000."""
    copay_cents: int | None = None
    out_of_pocket_remaining_cents: int | None = None
    currency: str = CURRENCY


@dataclass(frozen=True, slots=True)
class ShareStep:
    what: str
    cents: int
    detail: str = ""


@dataclass(frozen=True, slots=True)
class LineShare:
    """One order line's part of a share estimate."""

    code: str
    allowed_cents: int
    deductible_cents: int
    coinsurance_cents: int
    copay_cents: int
    patient_cents: int
    payer_cents: int


@dataclass(frozen=True, slots=True)
class ShareResult:
    patient_cents: int
    payer_cents: int
    steps: tuple[ShareStep, ...]
    unknown: str = ""
    """Why the share has no figure (the organization's `deductible_unknown` switch), or
    empty. When given, the cents are not a share and are never shown as one."""


DEDUCTIBLE_UNKNOWN = "The payer did not give the deductible left."
COINSURANCE_UNKNOWN = "The payer did not give the co-insurance."
"""Coverage's own words for a share it will not give a figure for."""


def share_unknown(inputs: ShareInputs, rule: ShareRule) -> str:
    """Why the share cannot be a figure: the payer's rule uses the deductible (or the
    co-insurance) and the payer did not give it. Empty: it can be computed. A co-payment
    that is the whole share needs neither."""
    if rule.copay == "only":
        return ""
    if rule.deductible and inputs.deductible_remaining_cents is None:
        return DEDUCTIBLE_UNKNOWN
    if rule.coinsurance and inputs.coinsurance_points is None:
        return COINSURANCE_UNKNOWN
    return ""


def unknown_share(inputs: ShareInputs, reason: str) -> ShareResult:
    """A share with no figure, and why. Never a zero share."""
    allowed = clean_cents(inputs.allowed_cents, "the allowed amount")
    return ShareResult(
        patient_cents=0,
        payer_cents=0,
        steps=(
            ShareStep("allowed", allowed, "the allowed amount"),
            ShareStep("unknown", 0, reason),
        ),
        unknown=reason,
    )


def patient_share(inputs: ShareInputs, rule: ShareRule) -> ShareResult:
    """The patient's share of the allowed amount, step by step, in whole cents. An input
    the payer did not give counts as nothing owed for that part (unless the organization
    switched `deductible_unknown` on: then the caller uses `share_unknown` first)."""
    allowed = clean_cents(inputs.allowed_cents, "the allowed amount")
    steps: list[ShareStep] = [ShareStep("allowed", allowed, "the allowed amount")]
    copay = inputs.copay_cents or 0
    if rule.copay == "only":
        patient = min(copay, allowed)
        steps.append(ShareStep("copay", patient, "the co-payment is the whole share"))
    else:
        deductible = 0
        if rule.deductible and inputs.deductible_remaining_cents:
            deductible = min(allowed, inputs.deductible_remaining_cents)
        steps.append(ShareStep("deductible", deductible, "the deductible left, at most allowed"))
        rest = allowed - deductible
        coinsurance = 0
        if rule.coinsurance and inputs.coinsurance_points:
            coinsurance = share(rest, inputs.coinsurance_points)
        steps.append(
            ShareStep(
                "coinsurance",
                coinsurance,
                f"{(inputs.coinsurance_points or 0) / 100:g} % of {words(rest)}",
            )
        )
        added = 0
        if rule.copay == "added" and copay:
            added = min(copay, rest - coinsurance)
        steps.append(ShareStep("copay", added, "the co-payment, at most what is left"))
        patient = deductible + coinsurance + added
    remaining = inputs.out_of_pocket_remaining_cents
    if rule.out_of_pocket_cap and remaining is not None and patient > remaining:
        steps.append(ShareStep("out_of_pocket_cap", remaining, "the out-of-pocket left"))
        patient = remaining
    patient = max(0, min(patient, allowed))
    steps.append(ShareStep("patient", patient, "the patient's share"))
    steps.append(ShareStep("payer", allowed - patient, "the payer's share"))
    return ShareResult(patient_cents=patient, payer_cents=allowed - patient, steps=tuple(steps))


def line_shares(
    lines: Sequence[tuple[str, int]], inputs: ShareInputs, rule: ShareRule, total: ShareResult
) -> tuple[LineShare, ...]:
    """The whole estimate split by order line, in the lines' order: the deductible left is
    used up line by line, the co-insurance is on each line's rest, the co-payment is added
    once (where it fits first), and the out-of-pocket left caps the lines in turn. A cent of
    rounding goes to the last line, so the lines add up to the whole estimate."""
    deductible_left = (inputs.deductible_remaining_cents or 0) if rule.deductible else 0
    copay_left = inputs.copay_cents or 0
    cap_left = inputs.out_of_pocket_remaining_cents if rule.out_of_pocket_cap else None
    found: list[LineShare] = []
    for code, allowed in lines:
        allowed = max(0, allowed)
        deductible = coinsurance = copay = 0
        if rule.copay == "only":
            copay = min(copay_left, allowed)
            copay_left -= copay
        else:
            deductible = min(allowed, deductible_left)
            deductible_left -= deductible
            rest = allowed - deductible
            if rule.coinsurance and inputs.coinsurance_points:
                coinsurance = share(rest, inputs.coinsurance_points)
            if rule.copay == "added":
                copay = min(copay_left, rest - coinsurance)
                copay_left -= copay
        patient = deductible + coinsurance + copay
        if cap_left is not None:
            over = max(0, patient - cap_left)
            for part in ("coinsurance", "copay", "deductible"):
                if over <= 0:
                    break
                if part == "coinsurance":
                    cut = min(over, coinsurance)
                    coinsurance -= cut
                elif part == "copay":
                    cut = min(over, copay)
                    copay -= cut
                else:
                    cut = min(over, deductible)
                    deductible -= cut
                over -= cut
            patient = deductible + coinsurance + copay
            cap_left -= patient
        found.append(
            LineShare(code, allowed, deductible, coinsurance, copay, patient, allowed - patient)
        )
    gap = total.patient_cents - sum(line.patient_cents for line in found)
    for index in range(len(found) - 1, -1, -1):
        if gap == 0:
            break
        line = found[index]
        moved = max(-line.coinsurance_cents, min(gap, line.payer_cents))
        if moved:
            found[index] = replace(
                line,
                coinsurance_cents=line.coinsurance_cents + moved,
                patient_cents=line.patient_cents + moved,
                payer_cents=line.payer_cents - moved,
            )
            gap -= moved
    return tuple(found)


def share_inputs(
    allowed_cents: int,
    *,
    deductible_remaining_cents: int | None,
    coinsurance_percent: float | None,
    copay_cents: int | None,
    out_of_pocket_remaining_cents: int | None,
    currency: str = CURRENCY,
) -> ShareInputs:
    if allowed_cents > MAX_CENTS:
        raise ValidationError("the allowed amount is too large")
    return ShareInputs(
        allowed_cents=allowed_cents,
        deductible_remaining_cents=deductible_remaining_cents,
        coinsurance_points=basis_points(coinsurance_percent),
        copay_cents=copay_cents,
        out_of_pocket_remaining_cents=out_of_pocket_remaining_cents,
        currency=currency,
    )


@dataclass(frozen=True, slots=True)
class ShareEstimate:
    """A patient share estimate, with every input and step it was computed from. Kept as
    it was made: never changed."""

    id: UUID
    tenant_id: UUID
    contact_id: UUID
    inputs: ShareInputs
    rule: ShareRule
    result: ShareResult
    created_at: datetime
    order_id: UUID | None = None
    policy_id: UUID | None = None
    eligibility_result_id: UUID | None = None
    payer_id: str = ""
    created_by: UUID | None = None
    by_module: str = ""
    lines: tuple[Quote, ...] = field(default_factory=tuple[Quote, ...])
    """The priced items the allowed amount came from, when an order was named."""
    line_shares: tuple[LineShare, ...] = ()
    """The estimate split by line, when the allowed amount is the lines' own."""
