"""The patient link's ways to pay (decision P22, changed 30 November 2026; wireframe page
14): pay in full today, a payment plan of three monthly payments, or save the card and be
charged after setup; and, when the order has a rental, keep the card on file for the
monthly rental.

The card is typed only on the payment provider's own page: Intake never sees it. A plan,
a charge after setup and the monthly rental each need the patient's written agreement:
the words here are shown, their version (a hash of the exact words) is sent back, and
billing keeps them with the name typed and the time. No clinical detail is in the words.

While a plan or the monthly rental is active, the patient can stop every future charge from
the link (decision P31, 1 December 2026), after a confirmation that says what stops and
what the office does next.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal, get_args
from uuid import UUID

from connect.modules.intake.domain.paperwork import version_hash
from connect.modules.intake.domain.setup import money
from connect.platform.common.errors import ValidationError

PayChoice = Literal["full", "plan", "after_setup"]
PAY_CHOICES: tuple[PayChoice, ...] = get_args(PayChoice)
AgreementKind = Literal["plan", "after_setup", "rental"]
AGREEMENT_KINDS: tuple[AgreementKind, ...] = get_args(AgreementKind)
PLAN_COUNT = 3

CHOICE_LABEL: dict[PayChoice, str] = {
    "full": "Pay in full today",
    "plan": f"Payment plan · {PLAN_COUNT} months",
    "after_setup": "Save card, charge after setup",
}
AGREEMENT_TITLE: dict[AgreementKind, str] = {
    "plan": "Payment plan agreement",
    "after_setup": "Charge after setup agreement",
    "rental": "Monthly rental agreement",
}


@dataclass(frozen=True, slots=True)
class AgreementText:
    kind: AgreementKind
    title: str
    text: str
    version: str


@dataclass(frozen=True, slots=True)
class Accepted:
    """An agreement the patient accepted on the page."""

    kind: AgreementKind
    text: str
    version: str
    name: str
    ip: str = ""
    user_agent: str = ""


@dataclass(frozen=True, slots=True)
class CardStart:
    """What Intake asks billing to set up once the patient chose and agreed."""

    tenant_id: UUID
    case_id: UUID
    contact_id: UUID
    order_id: UUID | None
    choice: PayChoice
    keep_card: bool
    total_cents: int
    count: int
    rental_month_cents: int
    accepted: tuple[Accepted, ...]
    description: str
    return_url: str


@dataclass(frozen=True, slots=True)
class ArrangedCharge:
    kind: str
    number: int
    amount_cents: int
    due_on: date | None
    status: str


@dataclass(frozen=True, slots=True)
class CardArrangement:
    """What was set up, as billing keeps it. The card shows only its brand, last four
    digits and expiry."""

    choice: PayChoice
    status: str
    """`waiting_card` until the card is saved on the provider's page, then `active`,
    `completed` or `stopped`."""
    keep_card: bool
    url: str
    """The provider's page, while the card is not saved yet."""
    charges: tuple[ArrangedCharge, ...] = ()
    brand: str = ""
    last4: str = ""
    expiry: str = ""
    rental_month_cents: int = 0
    rental_status: str = "none"
    rental_next_on: date | None = None
    stop_reason: str = ""


def may_stop(arranged: CardArrangement) -> bool:
    """The patient may stop future charges while a plan or the monthly rental is active."""
    return arranged.status == "active" and (
        arranged.choice == "plan" or arranged.rental_status == "active"
    )


def stop_text(arranged: CardArrangement) -> str:
    """The confirmation the patient reads before stopping future charges. No product, no
    diagnosis, no insurer."""
    rental = arranged.rental_status == "active"
    plan = arranged.choice == "plan"
    stops = " and ".join(
        part
        for part, on in (
            ("the payments still to come on your payment plan", plan),
            ("the monthly charges", rental),
        )
        if on
    )
    card = f" the card ending {arranged.last4}" if arranged.last4 else " your saved card"
    then = " and ".join(
        part
        for part, on in (("returning the equipment", rental), ("the remaining balance", plan))
        if on
    )
    return (
        f"Stopping ends {stops}. No more automatic charges will be made to{card}, and we"
        " remove the card unless another order uses it. Payments already made stay paid,"
        " and what you still owe stays on your account. The office will contact you about"
        f" {then}."
    )


def pay_choice(value: str) -> PayChoice:
    for choice in PAY_CHOICES:
        if choice == value:
            return choice
    raise ValidationError("choose to pay in full, by a payment plan, or after setup")


def plan_split(total_cents: int, count: int = PLAN_COUNT) -> tuple[int, ...]:
    """Equal payments that add up to exactly the total; the cents that do not divide go on
    the last one (billing splits a plan the same way)."""
    if count < 1 or total_cents < count:
        return ()
    base = total_cents // count
    return (*([base] * (count - 1)), total_cents - base * (count - 1))


def _who(practice: str) -> str:
    return practice or "Your medical equipment provider"


def _call(phone: str) -> str:
    return f"by calling {phone}" if phone else "by calling the office"


def agreement_text(
    kind: AgreementKind,
    *,
    practice: str,
    phone: str,
    total_cents: int,
    rental_month_cents: int = 0,
) -> AgreementText:
    """The words the patient accepts. No product, no diagnosis, no insurer."""
    who = _who(practice)
    common = (
        " The card is kept by the payment provider; the office never sees the card number."
        " If a payment does not go through, it may be tried again up to two more times."
        f" I get a receipt for every charge. I can withdraw this agreement {_call(phone)}."
    )
    if kind == "plan":
        parts = plan_split(total_cents)
        if not parts:
            raise ValidationError("the amount is too small for a payment plan")
        later = ", ".join(
            f"{money(cents)} in {n} month{'s' if n > 1 else ''}"
            for n, cents in enumerate(parts[1:], start=1)
        )
        text = (
            f"I agree that {who} may charge the card I save {len(parts)} payments for my share"
            f" of the cost, {money(total_cents)} in all: {money(parts[0])} today, {later}." + common
        )
    elif kind == "after_setup":
        text = (
            f"I agree that {who} may charge the card I save {money(total_cents)}, my estimated"
            " share of the cost, once my equipment is set up. The final amount may change"
            " after my insurance processes the claim; the office will ask me before charging"
            " a different amount." + common
        )
    else:
        if rental_month_cents <= 0:
            raise ValidationError("there is no monthly rental")
        text = (
            f"I agree that {who} may charge the card I save {money(rental_month_cents)} each"
            " month for the rental, starting one month after the first month, until the"
            " equipment is returned or the rental ends. This is an estimate; the office will"
            " ask me before charging a different amount." + common
        )
    return AgreementText(kind, AGREEMENT_TITLE[kind], text, version_hash(text))
