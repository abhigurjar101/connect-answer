"""Order entry to qualification checks (wave 3, master prompt v4 feature audit rows C0203 to
C0280): what the checks from order entry to qualification read, how each is judged, the
order's clinical reviews and disclosures, and the organization's order entry switches.

Every check here is added beside the others in `checks.REGISTRY`, off until a client
chooses it (the catalog proposes the recommended ones as warnings). Where an expert must
confirm the content (useful lifetimes, payment categories, bid items, document windows,
the disclosures), it ships as a starter draft marked "needs your review" and is never
marked reviewed here.

The checks, in plain words:

- **Duplicate order** (`duplicate_order`): another order of the same contact names one of
  the same item codes within `DUPLICATE_DAYS`. Every order counts, completed ones and those
  a person entered included; a cancelled or deleted order does not.
- **Order type / branch known** (`order_type_known`, `branch_known`): the order's type is on
  the client's list and its branch is one of the client's. Orders Intake made skip the
  validation a person's order has; these checks show it. With the order entry switch
  `intake_validation` on, Intake's orders are validated when they are made, as a person's.
- **Referring provider** (`referring_present`): a referring provider is named beside the
  prescriber, with an NPI that passes its check digit.
- **Primary care provider** (`pcp_present`): optional.
- **Service area** (`service_area`): the patient's ZIP is served by one of the client's
  locations (inventory's service areas).
- **Equipment history** (`equipment_history`): the patient's earlier delivered equipment with
  the same code, for a person to review.
- **Payer and plan identity** (`payer_plan_known`): the primary policy names one of the
  client's payers and, where the payer lists its plans, one of those plans.
- **Documentation dates** (`documentation_dates`): each dated paper inside its window, from
  the date field that matters (`DOC_WINDOWS`, a draft).
- **In network** (`in_network`): a contract with the payer in force on the order's day (the
  contract-based network list), and the payer's own answer when it gives one.
- **Secondary insurance** (`secondary_insurance`), **coordination of benefits**
  (`payers_ordered`): other coverage the payer names is on file, and the payers' order is
  settled (one primary, no level twice).
- **Replacement within useful lifetime** (`replacement_lifetime`): the same equipment
  delivered within its reasonable useful lifetime (`USEFUL_LIFETIME_YEARS`, a draft).
- **Rental or purchase** (`rental_purchase`): each item's price type agrees with its payment
  category (`PAYMENT_CATEGORY`, a draft following Medicare's categories).
- **Competitive bidding** (`competitive_bidding`): a bid item for a patient living in a
  competitive bidding area (`BID_ITEMS`, a draft), for a person to confirm the contract.
- **Second clinical review** (`second_clinical_review`): optional; two clinical reviews by two
  different people are recorded on the order.
- **Authorization documents** (`auth_documents_present`): when an item needs an
  authorization, the document kinds the payer wants are on the order.
- **Disclosures** (`disclosures_given`): the supplier disclosures (`DISCLOSURES`, a draft) are
  recorded as given on the order.
- **Approval by value** (`value_approved`): with the switch `value_approval` on, an order at
  or above the amount is approved by a manager.
- **Contract linked** (`contract_linked`): the payer's contract is linked to the order, so
  the claim carries it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal, get_args
from uuid import UUID

from connect.modules.orders.domain.orders import Order
from connect.platform.common.errors import ValidationError

# ---- the keys --------------------------------------------------------------------------

ENTRY_KEYS: frozenset[str] = frozenset(
    {
        "duplicate_order",
        "order_type_known",
        "branch_known",
        "referring_present",
        "pcp_present",
        "service_area",
        "equipment_history",
        "payer_plan_known",
        "documentation_dates",
        "in_network",
        "secondary_insurance",
        "payers_ordered",
        "replacement_lifetime",
        "rental_purchase",
        "competitive_bidding",
        "second_clinical_review",
        "auth_documents_present",
        "disclosures_given",
        "value_approved",
        "contract_linked",
    }
)
"""The order entry to qualification checks (wave 3)."""

HISTORY_KEYS = frozenset({"duplicate_order", "equipment_history", "replacement_lifetime"})
"""The checks that read the contact's other orders."""
HOST_KEYS = frozenset(
    {
        "service_area",
        "payer_plan_known",
        "documentation_dates",
        "in_network",
        "secondary_insurance",
        "payers_ordered",
        "competitive_bidding",
        "contract_linked",
    }
)
"""The checks whose facts the host reads from other modules (`EntryHost`)."""

# ---- starter data: drafts, "needs your review" -------------------------------------------

STARTER_REVIEWED = False
"""The starter data below is a draft. Nobody qualified (a DME billing or compliance lead)
has approved it; the Check Studio shows it as "needs your review"."""

DUPLICATE_DAYS = 30
"""Two orders of a contact naming the same code within this many days are a possible
duplicate."""

USEFUL_LIFETIME_YEARS: dict[str, int] = {
    "E0601": 5,  # CPAP device
    "E0470": 5,  # Bi-level device without backup rate
    "E0471": 5,  # Bi-level device with backup rate
    "E0260": 5,  # Semi-electric hospital bed
    "E0261": 5,
    "E0250": 5,
    "E0143": 5,  # Walker
    "E0135": 5,
    "E0100": 5,  # Cane
    "E0114": 5,  # Crutches
    "K0001": 5,  # Standard wheelchair
    "K0003": 5,
    "K0004": 5,
    "K0823": 5,  # Power wheelchair
    "E1390": 5,  # Oxygen concentrator
    "E0431": 5,
    "E0277": 5,  # Pressure-reducing mattress
    "E0630": 5,  # Patient lift
    "E0163": 5,  # Commode chair
    "E2402": 5,  # Negative pressure wound therapy pump
}
"""Reasonable useful lifetime in years per HCPCS code (starter, needs your review). Medicare's
general rule is five years for durable equipment; a payer may differ. Supplies are left to
resupply's replacement schedule."""
DEFAULT_LIFETIME_PREFIXES: dict[str, int] = {"E": 5, "K": 5}
"""A code not listed above takes this lifetime by its first letter (starter)."""
REPLACEMENT_REASONS: tuple[str, ...] = (
    "lost",
    "stolen",
    "irreparably damaged",
    "a change in the patient's condition",
)
"""What allows a replacement inside the lifetime (starter, needs your review)."""

PaymentCategory = Literal[
    "capped_rental", "inexpensive", "frequent_service", "oxygen", "supplies", "prosthetic"
]
PAYMENT_CATEGORIES: tuple[PaymentCategory, ...] = get_args(PaymentCategory)
CATEGORY_LABEL: dict[PaymentCategory, str] = {
    "capped_rental": "capped rental",
    "inexpensive": "inexpensive or routinely purchased",
    "frequent_service": "frequent and substantial servicing",
    "oxygen": "oxygen equipment",
    "supplies": "supplies",
    "prosthetic": "prosthetics and orthotics",
}
PAYMENT_CATEGORY: dict[str, PaymentCategory] = {
    "E0601": "capped_rental",
    "E0470": "capped_rental",
    "E0260": "capped_rental",
    "E0261": "capped_rental",
    "E0250": "capped_rental",
    "K0001": "capped_rental",
    "K0003": "capped_rental",
    "K0004": "capped_rental",
    "K0823": "capped_rental",
    "E0630": "capped_rental",
    "E0277": "capped_rental",
    "E2402": "capped_rental",
    "E0471": "frequent_service",
    "E0465": "frequent_service",
    "E1390": "oxygen",
    "E0431": "oxygen",
    "E0439": "oxygen",
    "E0143": "inexpensive",
    "E0135": "inexpensive",
    "E0100": "inexpensive",
    "E0114": "inexpensive",
    "E0163": "inexpensive",
    "A7030": "supplies",
    "A7031": "supplies",
    "A7034": "supplies",
    "A7035": "supplies",
    "A7037": "supplies",
    "A7038": "supplies",
    "A4253": "supplies",
    "L0648": "prosthetic",
    "L0650": "prosthetic",
    "L1833": "prosthetic",
    "L1851": "prosthetic",
}
"""Payment category per HCPCS code, following Medicare's categories (starter, needs your
review). A payer may pay differently; its own rules come with the client's review."""
RENTAL_CODES: frozenset[str] = frozenset({"RENT", "RENTAL", "R", "MS"})
PURCHASE_CODES: frozenset[str] = frozenset({"PUR", "PURCHASE", "P", "NU", "UE"})
"""The client's `price_type` codes read as rental (maintenance service counts) or purchase."""
EXPECTED: dict[PaymentCategory, Literal["rental", "purchase", "either"]] = {
    "capped_rental": "rental",
    "frequent_service": "rental",
    "oxygen": "rental",
    "inexpensive": "either",
    "supplies": "purchase",
    "prosthetic": "purchase",
}

BID_ITEMS: frozenset[str] = frozenset(
    {"L0648", "L0650", "L1833", "L1851", "E0601", "E0470", "E0260", "E1390", "K0823"}
)
"""Item codes in a Medicare competitive bidding product category (starter, needs your
review: the categories change with each round)."""


@dataclass(frozen=True, slots=True)
class DocWindow:
    """A dated paper inside its window: `field` is no more than `before` days before
    `anchor` and no more than `after` days after it. The first date found of each list is
    used."""

    label: str
    field: tuple[str, ...]
    anchor: tuple[str, ...]
    before: int
    after: int


DOC_WINDOWS: tuple[DocWindow, ...] = (
    DocWindow(
        "The face-to-face visit (chart notes) is within 6 months before the written order",
        ("documents.chart_notes.signed_date", "documents.chart_notes.order_date"),
        ("intake.signed_date", "order.doctor_signed_date", "order.order_date"),
        before=183,
        after=0,
    ),
    DocWindow(
        "The written order is signed before delivery",
        ("intake.signed_date", "order.doctor_signed_date", "documents.prescription.signed_date"),
        ("delivery.delivered_on",),
        before=3650,
        after=0,
    ),
    DocWindow(
        "The study or test is within 12 months before the order",
        ("documents.study.signed_date", "documents.study.order_date"),
        ("order.order_date", "intake.signed_date"),
        before=365,
        after=0,
    ),
    DocWindow(
        "The certificate of medical necessity is signed within 90 days of the order",
        ("documents.cmn.signed_date",),
        ("order.order_date",),
        before=90,
        after=90,
    ),
)
"""Which date of which paper is measured from which date (starter, needs your review)."""

DISCLOSURES: dict[str, str] = {
    "supplier_standards": "Medicare supplier standards given to the patient",
    "rights_responsibilities": "Patient rights and responsibilities",
    "privacy_notice": "Notice of privacy practices",
    "warranty": "Warranty information for the equipment",
    "complaint_process": "How to make a complaint, and the supplier's contact details",
}
"""The supplier disclosures tracked on an order (starter, needs your review)."""

# ---- the facts ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EarlierOrder:
    """Another order of the same contact, as the history checks read it (no clinical
    words)."""

    id: UUID
    number: str
    status: str
    source: str
    codes: frozenset[str]
    day: date
    """The order's date, else the day it was made."""
    delivered_on: date | None = None
    """The day it was delivered, or completed when no delivery day is kept."""
    deleted: bool = False


@dataclass(frozen=True, slots=True)
class NetworkFacts:
    contract: str | None = None
    """The name of the contract in force with the payer on the order's day. None: none."""
    payer_says: bool | None = None
    """The payer's latest eligibility answer: in network, out, or None (not given)."""
    payer: str = ""


@dataclass(frozen=True, slots=True)
class ContractFacts:
    """For `contract_linked`: the contract in force the order could be linked to."""

    linked: bool = False
    candidate: str = ""
    """The name of the contract in force with the payer, when one is."""


@dataclass(frozen=True, slots=True)
class Attestation:
    """One clinical review or one disclosure recorded on an order. Only ever added; a
    withdrawn one stays with when and by whom."""

    id: UUID
    tenant_id: UUID
    order_id: UUID
    kind: AttestationKind
    code: str
    """For a disclosure: its code (`DISCLOSURES` or the organization's own). For a clinical
    review: "first" or "second"."""
    by: UUID
    at: datetime
    note: str = ""
    withdrawn_at: datetime | None = None
    withdrawn_by: UUID | None = None

    @property
    def live(self) -> bool:
        return self.withdrawn_at is None


AttestationKind = Literal["clinical_review", "disclosure"]
ATTESTATION_KINDS: tuple[AttestationKind, ...] = get_args(AttestationKind)
MAX_ATTESTATION_NOTE = 500
_CODE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")


@dataclass(frozen=True, slots=True)
class EntrySwitches:
    """The organization's order entry switches. Every one is off for every organization
    until a person switches it on after a preview."""

    tenant_id: UUID
    intake_validation: bool = False
    """Orders Intake makes are validated as a person's are: their type and branch, and
    each item's rental or purchase, must be on the client's lists."""
    value_approval: bool = False
    """An order at or above `approval_cents` waits for a manager's approval, Intake's
    included."""
    approval_cents: int | None = None
    updated_at: datetime | None = None
    updated_by: UUID | None = None


MAX_APPROVAL_CENTS = 100_000_000


def clean_switches(switches: EntrySwitches) -> EntrySwitches:
    cents = switches.approval_cents
    if cents is not None and not 1 <= cents <= MAX_APPROVAL_CENTS:
        raise ValidationError("the approval amount is more than zero and at most $1,000,000")
    if switches.value_approval and cents is None:
        raise ValidationError("give the order value that needs a manager's approval")
    return switches


@dataclass(frozen=True, slots=True)
class EntryFacts:
    """What the order entry checks read, gathered only for the checks that run. A value
    left None was not asked for (or could not be read)."""

    earlier: tuple[EarlierOrder, ...] | None = None
    type_known: bool | None = None
    branch_known: bool | None = None
    service_area: str | None = None
    """For `service_area`: empty when served; else why not. None: not connected."""
    plan_problems: tuple[str, ...] | None = None
    dates: Mapping[str, date] | None = None
    network: NetworkFacts | None = None
    secondary_problems: tuple[str, ...] | None = None
    order_problems: tuple[str, ...] | None = None
    """For `payers_ordered`: why the payers' order is not settled."""
    bid_area: str | None = None
    """For `competitive_bidding`: the competitive bidding area of the patient's ZIP (empty:
    none). None: not connected."""
    attestations: tuple[Attestation, ...] | None = None
    switches: EntrySwitches | None = None
    contract: ContractFacts | None = None
    document_kinds: frozenset[str] | None = None
    today: date | None = None


# ---- the judging -----------------------------------------------------------------------


NPI_PREFIX = "80840"


def npi_valid(npi: str) -> bool:
    """10 digits with the right check digit (the Luhn check over "80840" and the first
    nine digits)."""
    if len(npi) != 10 or not npi.isdigit():
        return False
    total = 0
    for position, digit in enumerate(reversed(NPI_PREFIX + npi[:9])):
        value = int(digit)
        if position % 2 == 0:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return (10 - total % 10) % 10 == int(npi[9])


def order_day(order: Order) -> date:
    for text in (order.order_date, order.needed_date):
        if text:
            try:
                return date.fromisoformat(text)
            except ValueError:
                continue
    return order.created_at.date()


def order_total_cents(order: Order) -> int:
    return sum((item.charge_cents or 0) * item.quantity for item in order.items)


def duplicates(
    order: Order, earlier: Sequence[EarlierOrder], days: int = DUPLICATE_DAYS
) -> tuple[str, ...]:
    """Other orders of the contact naming one of the same codes within `days`: completed
    ones and those a person entered included; cancelled and deleted ones not."""
    day = order_day(order)
    found: list[str] = []
    for other in earlier:
        if other.id == order.id or other.deleted or other.status == "cancelled":
            continue
        same = sorted(order.codes & other.codes)
        if not same or abs((other.day - day).days) > days:
            continue
        state = "completed" if other.status == "done" else other.status.replace("_", " ")
        who = "entered by a person" if other.source == "person" else f"made by {other.source}"
        found.append(f"order {other.number} ({state}, {who}) has {', '.join(same)}")
    return tuple(found)


def equipment_on_file(order: Order, earlier: Sequence[EarlierOrder]) -> tuple[str, ...]:
    """The same equipment delivered to the patient before, for a person to review."""
    found: list[str] = []
    for other in earlier:
        if other.id == order.id or other.deleted or other.delivered_on is None:
            continue
        for code in sorted(order.codes & other.codes):
            found.append(f"{code} delivered on order {other.number} ({other.delivered_on})")
    return tuple(found)


def lifetime_years(code: str) -> int | None:
    if code in USEFUL_LIFETIME_YEARS:
        return USEFUL_LIFETIME_YEARS[code]
    if code in PAYMENT_CATEGORY and PAYMENT_CATEGORY[code] in ("supplies", "prosthetic"):
        return None
    return DEFAULT_LIFETIME_PREFIXES.get(code[:1])


def _add_years(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:  # 29 February
        return day.replace(year=day.year + years, day=28)


def within_lifetime(order: Order, earlier: Sequence[EarlierOrder]) -> tuple[str, ...]:
    """Each item the patient had delivered within its reasonable useful lifetime."""
    day = order_day(order)
    found: list[str] = []
    for code in sorted(order.codes):
        years = lifetime_years(code)
        if years is None:
            continue
        for other in earlier:
            if other.id == order.id or other.deleted or other.delivered_on is None:
                continue
            if code not in other.codes:
                continue
            until = _add_years(other.delivered_on, years)
            if day < until:
                found.append(
                    f"{code} was delivered on {other.delivered_on} (order {other.number}), "
                    f"inside its {years}-year useful lifetime until {until}: a replacement "
                    f"needs a reason ({', '.join(REPLACEMENT_REASONS)}) or the payer's approval"
                )
    return tuple(found)


def price_mismatches(order: Order) -> tuple[str, ...]:
    """Items whose rental or purchase disagrees with their payment category."""
    found: list[str] = []
    for item in order.items:
        category = PAYMENT_CATEGORY.get(item.code)
        if category is None:
            continue
        expected = EXPECTED[category]
        kind = item.price_type.strip().upper()
        label = CATEGORY_LABEL[category]
        if not kind:
            if expected != "either":
                found.append(f"{item.code} ({label}) has no rental or purchase: usually {expected}")
            continue
        actual = "rental" if kind in RENTAL_CODES else "purchase" if kind in PURCHASE_CODES else ""
        if actual and expected != "either" and actual != expected:
            found.append(f"{item.code} ({label}) is a {actual}: usually a {expected}")
    return tuple(found)


def date_problems(dates: Mapping[str, date]) -> tuple[tuple[str, ...], int]:
    """The windows a dated paper is outside, and how many windows could be measured."""
    problems: list[str] = []
    measured = 0
    for window in DOC_WINDOWS:
        when = next((dates[k] for k in window.field if k in dates), None)
        anchor = next((dates[k] for k in window.anchor if k in dates), None)
        if when is None or anchor is None:
            continue
        measured += 1
        if (
            not anchor - timedelta(days=window.before)
            <= when
            <= anchor + timedelta(days=window.after)
        ):
            problems.append(f"{window.label} ({when} against {anchor})")
    return tuple(problems), measured


def clinical_reviewers(attestations: Sequence[Attestation]) -> frozenset[UUID]:
    return frozenset(a.by for a in attestations if a.live and a.kind == "clinical_review")


def missing_disclosures(attestations: Sequence[Attestation]) -> tuple[str, ...]:
    given = {a.code for a in attestations if a.live and a.kind == "disclosure"}
    return tuple(label for code, label in DISCLOSURES.items() if code not in given)


def needs_value_approval(order: Order, switches: EntrySwitches | None) -> bool:
    """With the value approval switch on, an order at or above the amount."""
    return (
        switches is not None
        and switches.value_approval
        and switches.approval_cents is not None
        and order_total_cents(order) >= switches.approval_cents
    )


def _list(found: Sequence[str]) -> str:
    return "; ".join(found)


def judge_entry(
    key: str, order: Order, kinds: tuple[str, ...], facts: EntryFacts | None
) -> tuple[bool, str]:
    """Whether the order passes the order entry check `key`, and in what words."""
    entry = facts or EntryFacts()
    match key:
        case "duplicate_order":
            if entry.earlier is None:
                return False, "not connected"
            found = duplicates(order, entry.earlier)
            return not found, "possible duplicate: " + _list(found) if found else ""
        case "order_type_known":
            if not order.order_type:
                return False, "the order has no type"
            if entry.type_known is None:
                return False, "not connected"
            return entry.type_known, "" if entry.type_known else (
                f"{order.order_type} is not one of your order types"
            )
        case "branch_known":
            if order.branch_id is None:
                return False, "the order has no branch"
            if entry.branch_known is None:
                return False, "not connected"
            return entry.branch_known, "" if entry.branch_known else (
                "the branch is not one of your branches"
            )
        case "referring_present":
            if not order.referring_npi and not order.referring_name:
                return False, "no referring provider on the order"
            if not order.referring_npi:
                return False, "the referring provider's NPI is not on the order"
            if not npi_valid(order.referring_npi):
                return False, f"NPI {order.referring_npi} fails its check digit"
            return True, ""
        case "pcp_present":
            ok = bool(order.pcp_name or order.pcp_npi)
            return ok, "" if ok else "no primary care provider on the order"
        case "service_area":
            if entry.service_area is None:
                return False, "not checked: no service areas are set up"
            return not entry.service_area, entry.service_area
        case "equipment_history":
            if entry.earlier is None:
                return False, "not connected"
            found = equipment_on_file(order, entry.earlier)
            return not found, "a person reviews: " + _list(found) if found else ""
        case "payer_plan_known":
            if entry.plan_problems is None:
                return False, "not connected"
            return not entry.plan_problems, _list(entry.plan_problems)
        case "documentation_dates":
            if entry.dates is None:
                return False, "not connected"
            problems, measured = date_problems(entry.dates)
            if problems:
                return False, _list(problems)
            return True, "" if measured else "no dated papers to measure yet"
        case "in_network":
            network = entry.network
            if network is None:
                return False, "not connected"
            if network.contract is None:
                return False, (
                    f"no contract with {network.payer or 'the payer'} in force on the order's "
                    "day: out of network until a person confirms"
                )
            if network.payer_says is False:
                return False, (
                    f"the contract {network.contract} is in force, but the payer's answer says "
                    "out of network: a person confirms"
                )
            return True, ""
        case "secondary_insurance":
            if entry.secondary_problems is None:
                return False, "not connected"
            return not entry.secondary_problems, _list(entry.secondary_problems)
        case "payers_ordered":
            if entry.order_problems is None:
                return False, "not connected"
            return not entry.order_problems, _list(entry.order_problems)
        case "replacement_lifetime":
            if entry.earlier is None:
                return False, "not connected"
            found = within_lifetime(order, entry.earlier)
            return not found, _list(found)
        case "rental_purchase":
            found = price_mismatches(order)
            return not found, _list(found)
        case "competitive_bidding":
            bid = sorted(order.codes & BID_ITEMS)
            if not bid:
                return True, "no item is in a competitive bidding category"
            if entry.bid_area is None:
                return False, "not checked: the Medicare ZIP list is not connected"
            if not entry.bid_area:
                return True, "the patient's ZIP is not in a competitive bidding area"
            return False, (
                f"{', '.join(bid)} for a patient in competitive bidding area {entry.bid_area}: "
                "a person confirms you hold a contract for it there"
            )
        case "second_clinical_review":
            if entry.attestations is None:
                return False, "not connected"
            people = clinical_reviewers(entry.attestations)
            if len(people) >= 2:
                return True, ""
            return False, (
                "no clinical review recorded"
                if not people
                else "one clinical review recorded: a second reviewer is needed"
            )
        case "auth_documents_present":
            if not any(item.authorization_required for item in order.items):
                return True, "no item needs an authorization"
            have = entry.document_kinds or frozenset()
            missing = [kind for kind in kinds if kind not in have]
            return not missing, f"missing for the authorization: {', '.join(missing)}" if (
                missing
            ) else ""
        case "disclosures_given":
            if entry.attestations is None:
                return False, "not connected"
            missing = missing_disclosures(entry.attestations)
            return not missing, "not recorded as given: " + _list(missing) if missing else ""
        case "value_approved":
            if entry.switches is None:
                return False, "not connected"
            if not needs_value_approval(order, entry.switches):
                return True, "below the amount that needs a manager's approval"
            ok = order.approval == "approved"
            return ok, "" if ok else "the order's value needs a manager's approval"
        case "contract_linked":
            contract = entry.contract
            if contract is None:
                return False, "not connected"
            if contract.linked:
                return True, ""
            if contract.candidate:
                return False, f"link the contract in force: {contract.candidate}"
            return False, "no contract with the payer is in force"
        case _:
            return False, "not available yet"


# ---- attestations ------------------------------------------------------------------------


def clean_attestation_kind(value: object) -> AttestationKind:
    for kind in ATTESTATION_KINDS:
        if kind == value:
            return kind
    raise ValidationError("record a clinical review or a disclosure")


def clean_attestation(
    kind: AttestationKind,
    code: str,
    note: str,
    kept: Sequence[Attestation],
    by: UUID,
) -> tuple[str, str]:
    """The code and note of a new clinical review or disclosure. A clinical review is the
    first or the second; the second is by another person than the first. A disclosure is
    recorded once."""
    text = " ".join(note.split())
    if len(text) > MAX_ATTESTATION_NOTE:
        raise ValidationError(f"a note is at most {MAX_ATTESTATION_NOTE} characters")
    live = [a for a in kept if a.live and a.kind == kind]
    if kind == "clinical_review":
        if len(live) >= 2:
            raise ValidationError("two clinical reviews are recorded already")
        if any(a.by == by for a in live):
            raise ValidationError("the second clinical review is by another person")
        return ("second" if live else "first"), text
    cleaned = code.strip().lower()
    if not _CODE.match(cleaned):
        raise ValidationError("a disclosure code is lowercase letters, digits and _")
    if any(a.code == cleaned for a in live):
        raise ValidationError("that disclosure is recorded already")
    return cleaned, text


@dataclass(frozen=True, slots=True)
class SwitchPreview:
    """What switching the order entry switches on would change. Reads only."""

    intake_refused: tuple[str, ...] = ()
    """Order numbers of open orders Intake made that would have been refused."""
    value_pending: tuple[str, ...] = ()
    """Order numbers of open orders at or above the amount with no approval."""
    scanned: int = 0
    notes: tuple[str, ...] = field(default_factory=tuple[str, ...])
