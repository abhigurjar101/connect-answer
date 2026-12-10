"""Revenue review checks (wave 2, master prompt v4 workstream 15): underpayments, revenue
leakage and denial suggestions. Each is run over the organization's claims and payments,
never over one order's move, and only ever suggests: nothing here changes a claim, a
charge or a ledger, and nothing is sent.

- **Underpayments.** A paid claim line whose payer-allowed amount (what the payer paid
  plus the patient's share it moved to the patient) is below the contracted allowed amount
  for the code on the service date. The contracted amount comes from the fee schedule the
  payer's contract in force names (`contracts.Contract.fee_schedule_id`). A line with no
  contracted amount is not judged: unknown is never a finding. A small difference (the
  tolerance) is not reported.
- **Revenue leakage.** A delivered order item with no charge; a charge left unbilled; a
  rental whose months charged trail the months elapsed (up to its cap); and a resupply
  enrolment past its due date with no order. Each is a lead for a person, not a fact.
- **Denial suggestions.** From the reason codes on a denied or rejected claim (CARC with its
  group, RARC), what usually fixes it, in plain words. A suggestion only: a person decides.

The denial table is a starter list, marked "needs your review" (a DME billing expert
confirms it); `SUGGESTIONS_REVIEWED` stays False until one has.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal, get_args
from uuid import UUID

ReviewKey = Literal["underpayments", "revenue_leakage", "denial_recommendations"]
REVIEW_CHECKS: tuple[ReviewKey, ...] = get_args(ReviewKey)
REVIEW_LABEL: dict[str, str] = {
    "underpayments": "Underpayments against contracted rates",
    "revenue_leakage": "Revenue leakage",
    "denial_recommendations": "Denial suggestions",
}

TOLERANCE_CENTS = 100
"""An underpayment smaller than this (a dollar) is rounding, not a finding."""
UNBILLED_DAYS = 30
"""A charge still unbilled after this many days is a lead."""
RESUPPLY_GRACE_DAYS = 14
"""A resupply enrolment this many days past due with no order is a lead."""
MAX_FINDINGS = 500


# ---- underpayments -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PaidLine:
    """One posted remittance line matched to a claim line, with the contracted amount."""

    claim_id: UUID
    claim_number: str
    payer_id: str
    code: str
    units: int
    service_from: date
    paid_cents: int
    patient_cents: int
    """The patient responsibility (PR) the payer moved to the patient."""
    denied: bool = False
    modifiers: tuple[str, ...] = ()
    contract_id: UUID | None = None
    contracted_allowed_cents: int | None = None
    """Per unit, from the contract's fee schedule on the service date. None: not known."""
    restricted: bool = False
    """The contract is restricted: its rates are shown only with `billing.contracts.rates`."""


@dataclass(frozen=True, slots=True)
class Underpayment:
    claim_id: UUID
    claim_number: str
    payer_id: str
    code: str
    service_from: date
    expected_cents: int
    allowed_cents: int
    short_cents: int
    contract_id: UUID | None
    restricted: bool = False


def underpayments(
    lines: Iterable[PaidLine], *, tolerance_cents: int = TOLERANCE_CENTS
) -> list[Underpayment]:
    """The paid lines allowed below their contracted amount by more than the tolerance,
    the largest shortfall first. A denied line, or one with no contracted amount, is not
    judged here."""
    found: list[Underpayment] = []
    for line in lines:
        if line.denied or line.contracted_allowed_cents is None:
            continue
        expected = line.contracted_allowed_cents * max(1, line.units)
        allowed = line.paid_cents + line.patient_cents
        short = expected - allowed
        if short > tolerance_cents:
            found.append(
                Underpayment(
                    claim_id=line.claim_id,
                    claim_number=line.claim_number,
                    payer_id=line.payer_id,
                    code=line.code,
                    service_from=line.service_from,
                    expected_cents=expected,
                    allowed_cents=allowed,
                    short_cents=short,
                    contract_id=line.contract_id,
                    restricted=line.restricted,
                )
            )
    found.sort(key=lambda u: (-u.short_cents, u.claim_number))
    return found[:MAX_FINDINGS]


# ---- revenue leakage ---------------------------------------------------------------------

LeakKind = Literal["item_not_charged", "charge_not_billed", "rental_month_missing", "resupply_due"]
LEAK_KINDS: tuple[LeakKind, ...] = get_args(LeakKind)
LEAK_LABEL: dict[str, str] = {
    "item_not_charged": "Delivered item with no charge",
    "charge_not_billed": "Charge not billed",
    "rental_month_missing": "Rental month not charged",
    "resupply_due": "Resupply past due with no order",
}


@dataclass(frozen=True, slots=True)
class DeliveredItem:
    order_id: UUID
    order_item_id: UUID
    code: str
    delivered_on: date


@dataclass(frozen=True, slots=True)
class OpenCharge:
    charge_id: UUID
    order_id: UUID
    code: str
    created_on: date


@dataclass(frozen=True, slots=True)
class RentalState:
    rental_id: UUID
    order_id: UUID
    code: str
    starts_on: date
    cap_months: int
    months_charged: int
    active: bool = True


@dataclass(frozen=True, slots=True)
class ResupplyDue:
    enrolment_id: UUID
    due_on: date
    has_order: bool


@dataclass(frozen=True, slots=True)
class Leak:
    kind: LeakKind
    record_type: str
    """order, charge, rental or resupply_enrolment."""
    record_id: UUID
    code: str
    words: str
    since: date


def months_between(start: date, end: date) -> int:
    """Whole months from `start` to `end`, counting the starting month (a rental started on
    3 March is in its second month on 3 April)."""
    if end < start:
        return 0
    months = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day < start.day:
        months -= 1
    return months + 1


def leaks(
    *,
    delivered: Sequence[DeliveredItem],
    charged_items: frozenset[UUID],
    open_charges: Sequence[OpenCharge],
    rentals: Sequence[RentalState],
    resupply: Sequence[ResupplyDue],
    today: date,
) -> list[Leak]:
    """Every lead of lost revenue, oldest first."""
    found: list[Leak] = []
    for item in delivered:
        if item.order_item_id not in charged_items:
            found.append(
                Leak(
                    "item_not_charged",
                    "order",
                    item.order_id,
                    item.code,
                    f"{item.code} was delivered on {item.delivered_on.isoformat()} with no charge",
                    item.delivered_on,
                )
            )
    for charge in open_charges:
        if (today - charge.created_on).days >= UNBILLED_DAYS:
            found.append(
                Leak(
                    "charge_not_billed",
                    "charge",
                    charge.charge_id,
                    charge.code,
                    f"{charge.code} charged on {charge.created_on.isoformat()} and not billed"
                    f" after {UNBILLED_DAYS} days",
                    charge.created_on,
                )
            )
    for rental in rentals:
        if not rental.active:
            continue
        due = min(rental.cap_months, months_between(rental.starts_on, today))
        if rental.months_charged < due:
            missing = due - rental.months_charged
            found.append(
                Leak(
                    "rental_month_missing",
                    "rental",
                    rental.rental_id,
                    rental.code,
                    f"{rental.code}: {rental.months_charged} of {due} rental months charged"
                    f" ({missing} missing)",
                    rental.starts_on,
                )
            )
    for enrolment in resupply:
        if enrolment.has_order:
            continue
        if (today - enrolment.due_on).days >= RESUPPLY_GRACE_DAYS:
            found.append(
                Leak(
                    "resupply_due",
                    "resupply_enrolment",
                    enrolment.enrolment_id,
                    "",
                    f"resupply was due on {enrolment.due_on.isoformat()} and no order was made",
                    enrolment.due_on,
                )
            )
    found.sort(key=lambda leak: (leak.since, leak.kind))
    return found[:MAX_FINDINGS]


# ---- denial suggestions ------------------------------------------------------------------

SUGGESTIONS_REVIEWED = False
"""The table below is a starter draft: "needs your review" by a DME billing expert."""

CARC_SUGGESTIONS: dict[str, tuple[str, str]] = {
    # reason number: (what it usually means, what usually fixes it)
    "4": (
        "the modifier is missing or does not fit the code",
        "Check the modifiers the payer wants for this code (rental, new or used, KX and the"
        " like) and correct the line.",
    ),
    "11": (
        "the diagnosis does not fit the code",
        "Check that the diagnosis on the line supports the item under the payer's policy;"
        " ask the doctor's office for the right code if it is missing.",
    ),
    "15": (
        "the authorization number is missing or invalid",
        "Put the approved authorization number on the claim, or ask the payer for one.",
    ),
    "16": (
        "the claim lacks information the payer needs",
        "Read the remark codes for what is missing, add it and send a corrected claim.",
    ),
    "18": (
        "the claim or line is a duplicate",
        "Check whether the first claim was paid or is still open before sending again.",
    ),
    "22": (
        "another payer is primary",
        "Verify coordination of benefits and bill the primary payer first.",
    ),
    "26": (
        "the service was before the coverage started",
        "Verify eligibility on the service date; bill the payer in force then.",
    ),
    "27": (
        "the service was after the coverage ended",
        "Verify eligibility on the service date; bill the new payer or the patient.",
    ),
    "29": (
        "the claim was sent after the payer's filing limit",
        "Look for proof it was sent on time (a clearinghouse acceptance) and appeal with it.",
    ),
    "31": (
        "the patient could not be identified as insured",
        "Check the member id, name and date of birth against the insurance card.",
    ),
    "50": (
        "the payer does not find the item medically necessary",
        "Review the medical records and the payer's policy; gather what is missing and"
        " consider an appeal.",
    ),
    "96": (
        "the item is not covered",
        "Check the plan's coverage; an advance notice signed by the patient may allow billing"
        " the patient.",
    ),
    "97": (
        "the item is included in another service already paid",
        "Check bundling for this code; bill it only when it is separately payable.",
    ),
    "109": (
        "this payer does not cover the claim: another one does",
        "Find the right payer (for example a Medicare Advantage plan) and send the claim there.",
    ),
    "119": (
        "the benefit maximum was reached",
        "Check the benefit limit and the patient's use; the patient may owe the rest.",
    ),
    "151": (
        "the payer's frequency or units limit was passed",
        "Check the units and the replacement schedule; send records when more is needed.",
    ),
    "167": (
        "the diagnosis is not covered",
        "Check the diagnosis codes against the payer's policy for this item.",
    ),
    "197": (
        "the authorization or precertification is absent",
        "Get the authorization (or proof it was not needed) and send a corrected claim.",
    ),
    "198": (
        "the authorization's units or dates were exceeded",
        "Ask the payer to extend the authorization, or bill within it.",
    ),
    "206": (
        "an NPI is missing",
        "Add the ordering or rendering NPI the remark code names.",
    ),
    "208": (
        "an NPI does not match the payer's records",
        "Check the NPI and the doctor's enrollment (PECOS for Medicare).",
    ),
    "252": (
        "an attachment or other paperwork is needed",
        "Send the documentation the remark code names (an order, a CMN, notes).",
    ),
    "B7": (
        "the provider is not certified for this item on the service date",
        "Check the organization's supplier enrollment and accreditation for the item.",
    ),
}
"""By the claim adjustment reason code (CARC), whatever its group (CO, OA, PI, PR)."""

RARC_SUGGESTIONS: dict[str, str] = {
    "N290": "The rendering provider's NPI is missing or invalid.",
    "N264": "The ordering provider's name is missing.",
    "N265": "The ordering provider's NPI is missing or invalid.",
    "N286": "The referring provider's NPI is missing or invalid.",
    "M51": "The item code is missing, incomplete or invalid.",
    "MA130": "The claim is incomplete or has invalid information: correct and resend.",
    "N115": "The decision rests on a coverage determination (LCD): check its criteria.",
    "M127": "The medical records are missing.",
    "N350": "The description of the item is missing or not clear.",
}
"""Remark codes (RARC) that say what is missing."""


@dataclass(frozen=True, slots=True)
class DenialSuggestion:
    code: str
    """As it came: `CO-197`, `N290`."""
    meaning: str
    suggestion: str
    known: bool
    """False: the code is not in the starter table; a person looks it up."""


def reason_number(code: str) -> str:
    """`CO-197` -> `197`; `197` -> `197`; `N290` stays."""
    return code.strip().upper().split("-")[-1]


def suggest(codes: Iterable[str]) -> list[DenialSuggestion]:
    """A suggestion for each reason or remark code, once each, in the order given. A
    patient responsibility (PR) reason is not a denial and gets none."""
    found: list[DenialSuggestion] = []
    seen: set[str] = set()
    for raw in codes:
        code = raw.strip().upper()
        if not code or code in seen:
            continue
        seen.add(code)
        if code.startswith("PR-"):
            continue
        number = reason_number(code)
        if number in RARC_SUGGESTIONS:
            found.append(DenialSuggestion(code, RARC_SUGGESTIONS[number], "", True))
            continue
        known = CARC_SUGGESTIONS.get(number)
        if known is None:
            found.append(
                DenialSuggestion(
                    code,
                    "a reason the starter list does not name",
                    "Look the code up in the payer's remittance guide.",
                    False,
                )
            )
        else:
            found.append(DenialSuggestion(code, known[0], known[1], True))
    return found


# ---- the report --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ReviewReport:
    levels: Mapping[str, str]
    """By review check: off or warning (what the Check Studio set)."""
    underpayments: tuple[Underpayment, ...] = ()
    leaks: tuple[Leak, ...] = ()
    contracted_lines: int = 0
    """Paid lines with a contracted amount to compare with."""
    uncontracted_lines: int = 0
    """Paid lines with no contracted amount: not judged."""
