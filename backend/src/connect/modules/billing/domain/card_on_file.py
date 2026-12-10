"""A card on file (decision P22, changed 30 November 2026): the patient saves a card on the
payment provider's own page, and we charge it on the days agreed.

Three ways to pay on the patient link: in full today, a payment plan (three monthly
payments by default, the first today) and "charge after setup"; and, when the order has a
rental, the card kept on file for the monthly rental. A card is kept as the provider's
token with its brand, last four digits and expiry: never its number. A plan, a charge
after setup and the monthly rental each need the patient's written agreement, kept with
the exact words, their version, the name typed and the time, before any card is saved.

Every charge is scheduled here and charged by us with our own key. A charge is paid only
on the provider's own approval. A refused charge is tried again on a small policy, then
handed to a person. The monthly rental stops when the equipment is returned, the patient
withdraws the agreement, the card is removed, or a person stops it. The patient can also
stop every future charge of a plan or a rental from the link themselves (decision P31):
the agreement is marked revoked, and a person follows up on the equipment or the balance.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal, get_args
from uuid import UUID

from connect.modules.billing.domain.claims import add_months
from connect.modules.billing.domain.money import words
from connect.platform.common.errors import ValidationError

PayChoice = Literal["full", "plan", "after_setup"]
PAY_CHOICES: tuple[PayChoice, ...] = get_args(PayChoice)
AgreementKind = Literal["plan", "after_setup", "rental"]
AGREEMENT_KINDS: tuple[AgreementKind, ...] = get_args(AgreementKind)
CardStatus = Literal["active", "removed"]
ArrangementStatus = Literal["waiting_card", "active", "completed", "stopped"]
RentalStatus = Literal["none", "active", "stopped"]
ChargeKind = Literal["full", "instalment", "after_setup", "rental"]
ChargeStatus = Literal["scheduled", "paid", "retrying", "needs_person", "cancelled"]
AttemptOutcome = Literal["approved", "declined", "unknown"]
StopReason = Literal[
    "returned", "capped", "revoked", "card_removed", "staff", "order_cancelled", "patient_revoked"
]
STOP_REASONS: tuple[StopReason, ...] = get_args(StopReason)
PATIENT_ONLY: frozenset[StopReason] = frozenset({"patient_revoked"})
"""Reasons only the patient's own press on the link gives, never a person's choice."""

PLAN_COUNT = 3
"""The patient link's payment plan: three monthly payments."""
MAX_PLAN_COUNT = 12
RETRY_AFTER_DAYS: tuple[int, ...] = (3, 4)
"""A refused charge is tried again 3 days later, then 4 days after that. After the third
refusal a person takes it over."""
MAX_TRIES = len(RETRY_AFTER_DAYS) + 1
UNKNOWN_RETRY_DAYS = 1
"""A charge with no clear answer is looked up by its key the next day, never sent anew."""

STOP_WORDS: dict[StopReason, str] = {
    "returned": "The equipment was returned",
    "capped": "The rental reached its last month",
    "revoked": "The patient withdrew the agreement",
    "card_removed": "The card was removed",
    "staff": "A person stopped it",
    "order_cancelled": "The order was cancelled",
    "patient_revoked": "Stopped by the patient",
}


@dataclass(frozen=True, slots=True)
class SavedCard:
    id: UUID
    tenant_id: UUID
    contact_id: UUID
    provider: str
    token: str
    """The provider's token for the card. Never the card number."""
    created_at: datetime
    brand: str = ""
    last4: str = ""
    exp_month: int = 0
    exp_year: int = 0
    status: CardStatus = "active"
    removed_at: datetime | None = None
    removed_reason: str = ""

    @property
    def expiry(self) -> str:
        if not self.exp_month or not self.exp_year:
            return ""
        return f"{self.exp_month:02d}/{self.exp_year % 100:02d}"


@dataclass(frozen=True, slots=True)
class Agreement:
    """The patient's written agreement to charges on the saved card: the exact words shown,
    their version, the name typed, when, and from where. Kept as it was accepted."""

    id: UUID
    tenant_id: UUID
    contact_id: UUID
    record_type: str
    record_id: UUID
    kind: AgreementKind
    text: str
    version: str
    name: str
    accepted_at: datetime
    ip: str = ""
    user_agent: str = ""
    revoked_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class AgreementIn:
    """What the patient accepted on the page: the words shown and the name typed."""

    kind: AgreementKind
    text: str
    version: str
    name: str
    ip: str = ""
    user_agent: str = ""


@dataclass(frozen=True, slots=True)
class CardCharge:
    """One charge of the saved card: today's, an instalment, the charge after setup, or a
    rental month. `due_on` is None for the charge after setup until the order is
    delivered."""

    id: UUID
    tenant_id: UUID
    arrangement_id: UUID
    kind: ChargeKind
    number: int
    amount_cents: int
    due_on: date | None
    status: ChargeStatus = "scheduled"
    tries: int = 0
    """Refusals so far. An unknown answer is not a refusal."""
    next_try_on: date | None = None
    payment_id: UUID | None = None
    last_code: str = ""


@dataclass(frozen=True, slots=True)
class ChargeAttempt:
    id: UUID
    tenant_id: UUID
    charge_id: UUID
    card_id: UUID
    key: str
    """Our idempotency key. A refusal makes a new key; an unknown answer keeps it."""
    amount_cents: int
    at: datetime
    outcome: AttemptOutcome
    provider_ref: str = ""
    payment_id: UUID | None = None
    code: str = ""
    by_user: UUID | None = None


@dataclass(frozen=True, slots=True)
class Arrangement:
    """How a patient chose to pay on one record (an Intake case), and what was set up."""

    id: UUID
    tenant_id: UUID
    contact_id: UUID
    record_type: str
    record_id: UUID
    choice: PayChoice
    total_cents: int
    """The patient's share to pay by card: today, in the plan, or after setup."""
    created_at: datetime
    updated_at: datetime
    order_id: UUID | None = None
    count: int = 1
    keep_card: bool = False
    session_id: str = ""
    url: str = ""
    status: ArrangementStatus = "waiting_card"
    card_id: UUID | None = None
    charge_agreement_id: UUID | None = None
    rental_agreement_id: UUID | None = None
    rental_month_cents: int = 0
    rental_status: RentalStatus = "none"
    rental_next_on: date | None = None
    rental_months: int = 0
    """Rental months charged on the card so far, after month 1 (which is in the share)."""
    stop_reason: str = ""


def wording_version(text: str) -> str:
    """The version of an agreement: SHA-256 of the exact words, line endings made the same
    (as Intake's paperwork)."""
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def pay_choice(value: str) -> PayChoice:
    for choice in PAY_CHOICES:
        if choice == value:
            return choice
    raise ValidationError("choose to pay in full, by a payment plan, or after setup")


def split(total_cents: int, count: int) -> tuple[int, ...]:
    """`count` amounts that add up to exactly `total_cents`: equal, the cents that do not
    divide on the last one (as a staff payment plan's instalments)."""
    if not 1 <= count <= MAX_PLAN_COUNT:
        raise ValidationError(f"a plan has 1 to {MAX_PLAN_COUNT} payments")
    if total_cents < count:
        raise ValidationError("each payment must be at least one cent")
    base = total_cents // count
    return (*([base] * (count - 1)), total_cents - base * (count - 1))


def agreements_needed(choice: PayChoice, keep_card: bool) -> frozenset[AgreementKind]:
    """Paying in full today needs no agreement; every later charge does."""
    needed: set[AgreementKind] = set()
    if choice == "plan":
        needed.add("plan")
    if choice == "after_setup":
        needed.add("after_setup")
    if keep_card:
        needed.add("rental")
    return frozenset(needed)


def check_agreements(
    choice: PayChoice, keep_card: bool, given: tuple[AgreementIn, ...]
) -> tuple[AgreementIn, ...]:
    """The agreements the choice needs, each with the words it names and a typed name.
    Refused when one is missing, its words changed, or no name was typed."""
    by_kind = {a.kind: a for a in given}
    found: list[AgreementIn] = []
    for kind in sorted(agreements_needed(choice, keep_card)):
        one = by_kind.get(kind)
        if one is None:
            raise ValidationError("read and accept the agreement first")
        if not one.text.strip() or wording_version(one.text) != one.version:
            raise ValidationError("the agreement changed; read it again")
        name = " ".join(one.name.split())
        if len(name) < 2:
            raise ValidationError("type your full name to accept the agreement")
        found.append(
            AgreementIn(kind, one.text, one.version, name[:200], one.ip[:100], one.user_agent[:300])
        )
    return tuple(found)


def clean_token(token: str) -> str:
    """The provider's token, never a card number: a value of 12 to 19 digits only is
    refused rather than kept."""
    value = token.strip()
    if not value or len(value) > 200:
        raise ValidationError("the payment provider gave no card token")
    digits = value.replace(" ", "").replace("-", "")
    if digits.isdigit() and 12 <= len(digits) <= 19:
        raise ValidationError("the payment provider gave a card number, not a token")
    return value


def clean_last4(value: str) -> str:
    digits = "".join(ch for ch in value if ch.isdigit())
    return digits[-4:] if len(digits) >= 4 else ""


def first_charges(arrangement: Arrangement, today: date, ids: list[UUID]) -> tuple[CardCharge, ...]:
    """The charges a choice sets up: in full today; a plan's payments, the first today and
    then monthly; or one charge after setup, with no day until the order is delivered."""
    if arrangement.choice == "plan":
        amounts = split(arrangement.total_cents, arrangement.count)
        return tuple(
            CardCharge(
                id=ids[index],
                tenant_id=arrangement.tenant_id,
                arrangement_id=arrangement.id,
                kind="instalment",
                number=index + 1,
                amount_cents=amount,
                due_on=add_months(today, index),
            )
            for index, amount in enumerate(amounts)
        )
    if arrangement.total_cents <= 0:
        return ()
    return (
        CardCharge(
            id=ids[0],
            tenant_id=arrangement.tenant_id,
            arrangement_id=arrangement.id,
            kind="full" if arrangement.choice == "full" else "after_setup",
            number=1,
            amount_cents=arrangement.total_cents,
            due_on=today if arrangement.choice == "full" else None,
        ),
    )


def is_due(charge: CardCharge, today: date) -> bool:
    if charge.status not in ("scheduled", "retrying") or charge.due_on is None:
        return False
    return charge.due_on <= today and (charge.next_try_on is None or charge.next_try_on <= today)


def after_refusal(tries: int, today: date) -> date | None:
    """The day a refused charge is tried again, or None: a person takes it over."""
    if tries >= MAX_TRIES:
        return None
    return today + timedelta(days=RETRY_AFTER_DAYS[tries - 1])


def after_unknown(today: date) -> date:
    return today + timedelta(days=UNKNOWN_RETRY_DAYS)


def charge_key(charge: CardCharge, attempt: int) -> str:
    """Our idempotency key for one try of a charge."""
    return f"card-charge:{charge.id}:{attempt}"


def charge_words(charge: CardCharge, count: int) -> str:
    """What a charge is, for the receipt and the statement: no product, no diagnosis."""
    if charge.kind == "instalment":
        return f"Payment {charge.number} of {count} of your payment plan"
    if charge.kind == "rental":
        return "Your monthly payment"
    return "Your payment"


def receipt_text(
    *,
    practice: str,
    amount_cents: int,
    on: date,
    last4: str,
    reference: str,
    what: str,
    callback_phone: str = "",
) -> str:
    """A receipt for one charge. No clinical detail: no product, no diagnosis, no insurer."""
    call = f" Questions? Call {callback_phone}." if callback_phone else ""
    card = f" on the card ending {last4}" if last4 else ""
    return (
        f"{practice or 'Your medical equipment provider'}: receipt. {what}: "
        f"{words(amount_cents)} charged{card} on {on.isoformat()}. Reference {reference}.{call}"
    )


def rental_starts(today: date) -> date:
    """Month 1 of a rental is in today's share, so the card is first charged a month on."""
    return add_months(today, 1)


def stop_reason(value: str) -> StopReason:
    """A person's reason for stopping. "Stopped by the patient" is only the patient's own."""
    for reason in STOP_REASONS:
        if reason == value and reason not in PATIENT_ONLY:
            return reason
    raise ValidationError("say why: returned, revoked, card removed, order cancelled or staff")


def patient_may_stop(arrangement: Arrangement) -> bool:
    """The patient may stop future charges from the link while a plan or a monthly rental
    is active on the saved card."""
    return arrangement.status == "active" and (
        arrangement.choice == "plan" or arrangement.rental_status == "active"
    )


def stopped_text(
    *, practice: str, on: date, last4: str, rental: bool, callback_phone: str = ""
) -> str:
    """The confirmation to the patient who stopped future charges. Receipt-style: no
    product, no diagnosis, no insurer."""
    card = f" to the card ending {last4}" if last4 else ""
    then = (
        "We will contact you about returning the equipment."
        if rental
        else "We will contact you about the remaining balance."
    )
    call = f" Questions? Call {callback_phone}." if callback_phone else ""
    return (
        f"{practice or 'Your medical equipment provider'}: confirmation. On {on.isoformat()} "
        f"you stopped future charges{card}. No more automatic charges will be made. {then}{call}"
    )
