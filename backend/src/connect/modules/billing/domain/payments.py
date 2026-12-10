"""The patient's side: payment requests, payments, refunds, invoices and statements, and
payment plans.

A payment request is a link to pay at the payment provider. A payment is recorded only
from the provider's verified answer (or, for cash or a check, by a person allowed to post
payments), once per provider reference. It is applied to the patient's open charges,
oldest first; what is left is kept on account. A refund needs a reason, never takes back
more than was paid, and is a ledger row too. No card number is ever seen here.

An invoice lists what the patient owes on each charge on the day it is issued; a statement
is an invoice of everything owed. A payment plan splits an amount into instalments; a
job marks each one due on its day.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, get_args
from uuid import UUID

from connect.modules.billing.domain.claims import add_months
from connect.modules.billing.domain.money import CURRENCY, words
from connect.platform.common.errors import ValidationError

RequestStatus = Literal["pending", "paid", "failed", "expired"]
REQUEST_STATUSES: tuple[RequestStatus, ...] = get_args(RequestStatus)
PaymentMethod = Literal["card", "bank", "cash", "check", "other"]
PAYMENT_METHODS: tuple[PaymentMethod, ...] = get_args(PaymentMethod)
PaymentSource = Literal["provider", "manual"]
InvoiceKind = Literal["invoice", "statement"]
InvoiceStatus = Literal["open", "paid", "void"]
PlanStatus = Literal["active", "completed", "cancelled"]
InstalmentStatus = Literal["scheduled", "due", "paid", "cancelled"]

INTAKE_CASE = "intake_case"
"""How a payment request made on an Intake case names its record."""
MAX_INSTALMENTS = 60


@dataclass(frozen=True, slots=True)
class PaymentRequest:
    id: UUID
    tenant_id: UUID
    record_type: str
    record_id: UUID
    amount_cents: int
    status: RequestStatus
    created_at: datetime
    updated_at: datetime
    contact_id: UUID | None = None
    session_id: str = ""
    url: str = ""
    currency: str = CURRENCY
    description: str = ""
    invoice_id: UUID | None = None
    instalment_id: UUID | None = None
    payment_id: UUID | None = None
    """The payment recorded from the provider's verified answer."""
    by_user: UUID | None = None
    fee_cents: int = 0
    """An online payment fee the patient pays on top of `amount_cents`; it is not applied
    to their account."""
    branch_id: UUID | None = None
    """The organization's branch the payment is booked to (no foreign key)."""


@dataclass(frozen=True, slots=True)
class Payment:
    id: UUID
    tenant_id: UUID
    contact_id: UUID
    amount_cents: int
    currency: str
    method: PaymentMethod
    source: PaymentSource
    provider: str
    provider_ref: str
    """Once per provider: the provider's reference, or the check or receipt number."""
    received_at: datetime
    refunded_cents: int = 0
    request_id: UUID | None = None
    deposit_id: UUID | None = None
    by_user: UUID | None = None
    note: str = ""
    fee_cents: int = 0
    """The online payment fee taken with it, kept apart from what the patient owes."""
    order_id: UUID | None = None
    """The order the payment was taken for, when a person named one."""
    applied_cents: int = 0
    """Read: what of it was applied to charges."""
    order_ids: tuple[UUID, ...] = ()
    """Read: the orders of the charges it paid."""
    branch_id: UUID | None = None
    """The organization's branch the payment is booked to (no foreign key)."""

    @property
    def refundable_cents(self) -> int:
        return self.amount_cents - self.refunded_cents


@dataclass(frozen=True, slots=True)
class Refund:
    id: UUID
    tenant_id: UUID
    payment_id: UUID
    amount_cents: int
    reason: str
    created_at: datetime
    provider_ref: str = ""
    by_user: UUID | None = None


@dataclass(frozen=True, slots=True)
class InvoiceLine:
    number: int
    description: str
    amount_cents: int
    charge_id: UUID | None = None
    service_from: date | None = None


@dataclass(frozen=True, slots=True)
class Invoice:
    id: UUID
    tenant_id: UUID
    number: str
    contact_id: UUID
    kind: InvoiceKind
    issued_on: date
    due_on: date
    total_cents: int
    status: InvoiceStatus
    created_at: datetime
    lines: tuple[InvoiceLine, ...] = ()
    currency: str = CURRENCY
    document_id: UUID | None = None
    message_id: UUID | None = None
    by_user: UUID | None = None


@dataclass(frozen=True, slots=True)
class Instalment:
    id: UUID
    plan_id: UUID
    number: int
    due_on: date
    amount_cents: int
    status: InstalmentStatus = "scheduled"
    raised_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class PaymentPlan:
    id: UUID
    tenant_id: UUID
    contact_id: UUID
    total_cents: int
    status: PlanStatus
    created_at: datetime
    instalments: tuple[Instalment, ...] = ()
    currency: str = CURRENCY
    by_user: UUID | None = None
    cancel_reason: str = ""


def method_of(value: object) -> PaymentMethod:
    for method in PAYMENT_METHODS:
        if method == value:
            return method
    raise ValidationError("a payment is by card, bank, cash, check or other")


def instalments(
    plan_id: UUID, total_cents: int, count: int, first_due: date, ids: list[UUID]
) -> tuple[Instalment, ...]:
    """`count` monthly instalments from the first day due; the cents that do not divide go
    on the last one."""
    if not 1 <= count <= MAX_INSTALMENTS:
        raise ValidationError(f"a plan has 1 to {MAX_INSTALMENTS} instalments")
    if total_cents < count:
        raise ValidationError("each instalment must be at least one cent")
    base = total_cents // count
    found: list[Instalment] = []
    for number in range(1, count + 1):
        amount = base if number < count else total_cents - base * (count - 1)
        found.append(
            Instalment(
                id=ids[number - 1],
                plan_id=plan_id,
                number=number,
                due_on=add_months(first_due, number - 1),
                amount_cents=amount,
            )
        )
    return tuple(found)


def statement_text(invoice: Invoice, *, practice: str, closing: str) -> str:
    """The invoice or statement as plain text, kept by `documents` and sent by `messaging`."""
    title = "Statement" if invoice.kind == "statement" else "Invoice"
    head = [
        f"{practice or 'Your provider'}",
        f"{title} {invoice.number}",
        f"Issued {invoice.issued_on.isoformat()}, due {invoice.due_on.isoformat()}",
        "",
    ]
    body = [
        f"{line.number}. {line.description}: {words(line.amount_cents)}" for line in invoice.lines
    ]
    return "\n".join([*head, *body, "", f"Total due: {words(invoice.total_cents)}", closing])
