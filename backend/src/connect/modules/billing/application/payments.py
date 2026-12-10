"""The patient account: what a patient owes, invoices and statements, payment requests,
payments, refunds and payment plans.

The server decides a payment happened: a payment from the provider is recorded only from
the provider's verified answer (`PaymentPort.result`, or a notice whose signature the port
verified), once per provider reference, and applied in the same transaction as its ledger
rows. Cash and checks are recorded by a person allowed to post payments. A refund needs
`billing.payments.refund` and a reason, never exceeds what is left of the payment (the
database holds it too), goes through the provider first when the provider took the
payment, and is a ledger row. No card number is ever stored or logged.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from uuid import UUID, uuid4

from connect.integrations.ports import OutsideSystemError, PaymentPort, PaymentResult
from connect.modules.billing.application.ports import (
    ClaimStore,
    Contacts,
    InvoiceFiles,
    PaymentStore,
    Statements,
    WorkQueue,
)
from connect.modules.billing.domain.claims import LedgerRow, balance
from connect.modules.billing.domain.money import CURRENCY, clean_cents
from connect.modules.billing.domain.payments import (
    INTAKE_CASE,
    Invoice,
    InvoiceKind,
    InvoiceLine,
    Payment,
    PaymentMethod,
    PaymentPlan,
    PaymentRequest,
    Refund,
    RequestStatus,
    instalments,
    statement_text,
)
from connect.modules.billing.domain.pricing import clean_note
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

MAX_PAGE = 200
PLAN_RECORD = "billing_payment_plan"
INSTALMENT_DUE = "billing_instalment_due"
PAYMENT_FAILED = "billing_payment_failed"
"""The kinds of "Needs you" item the patient account raises."""


@dataclass(frozen=True, slots=True)
class OpenCharge:
    charge_id: UUID
    code: str
    service_from: date
    owed_cents: int


@dataclass(frozen=True, slots=True)
class Account:
    contact_id: UUID
    balance_cents: int
    """What the patient owes now; below zero, a credit."""
    on_account_cents: int
    """Paid and not applied to a charge."""
    open_charges: tuple[OpenCharge, ...]
    currency: str = CURRENCY
    paid_cents: int = 0
    """Everything the patient paid."""
    adjusted_cents: int = 0
    """Written off what the patient owed."""
    refunded_cents: int = 0
    """Given back to the patient."""


def _taken(rows: list[LedgerRow], kinds: tuple[str, ...], party: str | None = None) -> int:
    """What rows of these kinds (for the party) took off what is owed."""
    return -sum(
        r.amount_cents for r in rows if r.kind in kinds and (party is None or r.party == party)
    )


@dataclass(frozen=True, slots=True)
class InvoiceLineAmounts:
    """One line of a statement with what the payer and the patient did about its charge."""

    number: int
    charge_id: UUID | None
    claim_id: UUID | None = None
    claim_number: str = ""
    order_id: UUID | None = None
    charge_cents: int = 0
    insurance_paid_cents: int = 0
    insurance_adjusted_cents: int = 0
    patient_paid_cents: int = 0
    patient_adjusted_cents: int = 0
    balance_cents: int = 0


class PatientAccountService:
    def __init__(
        self,
        store: PaymentStore,
        claim_store: ClaimStore,
        *,
        provider: PaymentPort | None = None,
        provider_name: str = "",
        contacts: Contacts | None = None,
        files: InvoiceFiles | None = None,
        statements: Statements | None = None,
        work: WorkQueue | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._claims = claim_store
        self._provider = provider
        self._provider_name = provider_name
        self._contacts = contacts
        self._files = files
        self._statements = statements
        self._work = work
        self._now = now
        self._new_id = new_id

    @property
    def connected(self) -> bool:
        return self._provider is not None

    def today(self) -> date:
        return self._now().date()

    # ---- the account ---------------------------------------------------------------------

    async def account(self, tenant_id: UUID, contact_id: UUID) -> Account:
        rows = [
            r
            for r in await self._claims.rows(tenant_id, contact_id=contact_id)
            if r.party == "patient"
        ]
        by_charge: dict[UUID, int] = {}
        on_account = 0
        for row in rows:
            if row.charge_id is None:
                on_account += row.amount_cents
            else:
                by_charge[row.charge_id] = by_charge.get(row.charge_id, 0) + row.amount_cents
        charges = {
            c.id: c
            for c in (
                await self._claims.charges(
                    tenant_id,
                    order_id=None,
                    contact_id=contact_id,
                    status=None,
                    limit=5000,
                    offset=0,
                )
            )[0]
        }
        open_charges = tuple(
            OpenCharge(cid, charges[cid].code, charges[cid].service_from, owed)
            for cid, owed in sorted(
                by_charge.items(),
                key=lambda pair: charges[pair[0]].service_from if pair[0] in charges else date.min,
            )
            if owed > 0 and cid in charges
        )
        paid = -sum(r.amount_cents for r in rows if r.kind == "patient_payment")
        adjusted = -sum(r.amount_cents for r in rows if r.kind == "write_off")
        refunded = sum(r.amount_cents for r in rows if r.kind == "refund")
        return Account(
            contact_id,
            balance(rows),
            -on_account,
            open_charges,
            paid_cents=paid,
            adjusted_cents=adjusted,
            refunded_cents=refunded,
        )

    async def ledger(self, tenant_id: UUID, contact_id: UUID) -> list[LedgerRow]:
        return [
            r
            for r in await self._claims.rows(tenant_id, contact_id=contact_id)
            if r.party == "patient"
        ]

    # ---- recording a payment -------------------------------------------------------------

    def _row(
        self,
        payment: Payment,
        posting: UUID,
        kind: str,
        amount: int,
        *,
        charge_id: UUID | None,
        refund_id: UUID | None = None,
        by: UUID | None,
        note: str = "",
    ) -> LedgerRow:
        return LedgerRow(
            id=self._new_id(),
            tenant_id=payment.tenant_id,
            posting_id=posting,
            at=self._now(),
            kind=kind,  # pyright: ignore[reportArgumentType]
            party="patient",
            contact_id=payment.contact_id,
            charge_id=charge_id,
            amount_cents=amount,
            currency=payment.currency,
            payment_id=payment.id,
            refund_id=refund_id,
            by_user=by,
            by_module="" if by else "billing",
            note=note,
        )

    async def _record(self, payment: Payment, *, by: UUID | None) -> Payment:
        """Keep the payment once per provider reference and apply it to the patient's open
        charges, oldest first; what is left stays on account."""
        known = await self._store.payment_by_reference(
            payment.tenant_id, payment.provider, payment.provider_ref
        )
        if known is not None:
            return known
        await self._store.add_payment(payment)
        account = await self.account(payment.tenant_id, payment.contact_id)
        posting = self._new_id()
        left = payment.amount_cents
        rows: list[LedgerRow] = []
        for charge in account.open_charges:
            if left <= 0:
                break
            take = min(left, charge.owed_cents)
            rows.append(
                self._row(
                    payment, posting, "patient_payment", -take, charge_id=charge.charge_id, by=by
                )
            )
            left -= take
        if left > 0:
            rows.append(
                self._row(
                    payment,
                    posting,
                    "patient_payment",
                    -left,
                    charge_id=None,
                    by=by,
                    note="kept on account",
                )
            )
        await self._claims.add_rows(rows)
        await self._settle_invoices(payment.tenant_id, payment.contact_id)
        return payment

    async def apply_credit(self, tenant_id: UUID, by: UUID | None, contact_id: UUID) -> int:
        """What the patient paid and was kept on account, applied to the charges the
        patient owes now, oldest first, payment by payment. Each application is two rows
        that sum to zero. Returns how much was applied."""
        rows = await self._claims.rows(tenant_id, contact_id=contact_id)
        credit: dict[UUID, int] = {}
        for row in rows:
            if row.party == "patient" and row.charge_id is None and row.payment_id is not None:
                credit[row.payment_id] = credit.get(row.payment_id, 0) + row.amount_cents
        payments = {
            p.id: p
            for p in (
                await self._store.payments(tenant_id, contact_id=contact_id, limit=5000, offset=0)
            )[0]
        }
        account = await self.account(tenant_id, contact_id)
        order = [c.charge_id for c in account.open_charges]
        owed = {c.charge_id: c.owed_cents for c in account.open_charges}
        posting = self._new_id()
        made: list[LedgerRow] = []
        applied = 0
        note = "credit applied to a later charge"
        for payment_id, amount in sorted(credit.items(), key=lambda pair: str(pair[0])):
            left = -amount
            payment = payments.get(payment_id)
            if left <= 0 or payment is None:
                continue
            for charge_id in order:
                take = min(left, owed[charge_id])
                if take <= 0:
                    continue
                made.append(
                    self._row(
                        payment, posting, "credit_applied", take, charge_id=None, by=by, note=note
                    )
                )
                made.append(
                    self._row(
                        payment,
                        posting,
                        "credit_applied",
                        -take,
                        charge_id=charge_id,
                        by=by,
                        note=note,
                    )
                )
                owed[charge_id] -= take
                left -= take
                applied += take
        if made:
            await self._claims.add_rows(made)
            await self._settle_invoices(tenant_id, contact_id)
        return applied

    async def _settle_invoices(self, tenant_id: UUID, contact_id: UUID) -> None:
        """An open invoice is paid once the patient owes nothing on its charges."""
        account = await self.account(tenant_id, contact_id)
        owing = {c.charge_id for c in account.open_charges}
        for invoice in await self._store.open_invoices(tenant_id, contact_id):
            if not any(line.charge_id in owing for line in invoice.lines if line.charge_id):
                await self._store.save_invoice(replace(invoice, status="paid"))

    async def record_manual(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        contact_id: UUID,
        amount_cents: int,
        method: PaymentMethod,
        reference: str,
        note: str = "",
        order_id: UUID | None = None,
        branch_id: UUID | None = None,
    ) -> Payment:
        """Cash, a check or a payment taken outside the provider, recorded by a person
        (for an order of the patient, when one is named)."""
        if method in ("card", "bank") and self._provider is not None:
            raise ValidationError("a card or bank payment is taken through the payment page")
        ref = " ".join(reference.split())[:80]
        if not ref:
            raise ValidationError("give the check or receipt number")
        if await self._store.payment_by_reference(tenant_id, "manual", ref) is not None:
            raise ConflictError("a payment with this number is recorded already")
        payment = Payment(
            id=self._new_id(),
            tenant_id=tenant_id,
            contact_id=contact_id,
            amount_cents=clean_cents(amount_cents, "the payment", allow_zero=False),
            currency=CURRENCY,
            method=method,
            source="manual",
            provider="manual",
            provider_ref=ref,
            received_at=self._now(),
            by_user=by,
            note=clean_note(note),
            order_id=order_id,
            branch_id=branch_id,
        )
        return await self._record(payment, by=by)

    async def record_card_charge(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        *,
        provider_ref: str,
        amount_cents: int,
        note: str = "",
    ) -> Payment:
        """A charge of a saved card, recorded from the provider's own approval only (the
        caller passes what the provider answered), once per provider reference."""
        if not provider_ref or amount_cents <= 0:
            raise ConflictError("the provider's answer names no payment")
        return await self._record(
            Payment(
                id=self._new_id(),
                tenant_id=tenant_id,
                contact_id=contact_id,
                amount_cents=amount_cents,
                currency=CURRENCY,
                method="card",
                source="provider",
                provider=self._provider_name,
                provider_ref=provider_ref,
                received_at=self._now(),
                note=clean_note(note),
            ),
            by=None,
        )

    # ---- payment requests ----------------------------------------------------------------

    def _need_provider(self) -> PaymentPort:
        if self._provider is None:
            raise ValidationError("paying online is not set up")
        return self._provider

    async def request(
        self,
        tenant_id: UUID,
        by: UUID | None,
        *,
        contact_id: UUID,
        amount_cents: int,
        description: str,
        return_url: str,
        invoice_id: UUID | None = None,
        instalment_id: UUID | None = None,
        record_type: str = "billing_contact",
        record_id: UUID | None = None,
        fee_cents: int = 0,
        branch_id: UUID | None = None,
    ) -> PaymentRequest:
        """A link to pay at the provider. The same request asked again gives the same
        link. A fee is taken on top of the amount and never applied to the account."""
        provider = self._need_provider()
        amount = clean_cents(amount_cents, "the amount", allow_zero=False)
        fee = clean_cents(fee_cents, "the fee", allow_zero=True)
        request_id = self._new_id()
        key = f"billing:{tenant_id}:{invoice_id or instalment_id or request_id}:{amount}:{fee}"
        try:
            session = await asyncio.to_thread(
                lambda: provider.create_session(
                    amount_cents=amount + fee,
                    description=description[:200],
                    return_url=return_url,
                    idempotency_key=key,
                )
            )
        except OutsideSystemError as error:
            raise ValidationError("paying online is not working now: try again later") from error
        now = self._now()
        made = PaymentRequest(
            id=request_id,
            tenant_id=tenant_id,
            record_type=record_type,
            record_id=record_id or contact_id,
            amount_cents=amount,
            status="pending",
            created_at=now,
            updated_at=now,
            contact_id=contact_id,
            session_id=session.id,
            url=session.url,
            description=description[:200],
            invoice_id=invoice_id,
            instalment_id=instalment_id,
            by_user=by,
            fee_cents=fee,
            branch_id=branch_id,
        )
        await self._store.save_request(made)
        return made

    async def _confirmed(self, request: PaymentRequest, result: PaymentResult) -> PaymentRequest:
        """The request after the provider's verified answer: a paid one records its payment
        (from what the provider took, not what was asked) once."""
        status: RequestStatus = result.state
        payment_id = request.payment_id
        if result.state == "paid" and payment_id is None:
            if request.contact_id is None:
                raise ConflictError("the payment names no contact")
            fee = min(request.fee_cents, max(result.amount_cents, 0))
            if not result.provider_ref or result.amount_cents - fee <= 0:
                status = "pending"
            else:
                payment = await self._record(
                    Payment(
                        id=self._new_id(),
                        tenant_id=request.tenant_id,
                        contact_id=request.contact_id,
                        amount_cents=result.amount_cents - fee,
                        fee_cents=fee,
                        currency=result.currency,
                        method="bank" if result.method == "bank" else "card",
                        source="provider",
                        provider=self._provider_name,
                        provider_ref=result.provider_ref,
                        received_at=self._now(),
                        request_id=request.id,
                        branch_id=request.branch_id,
                    ),
                    by=None,
                )
                payment_id = payment.id
                if request.instalment_id is not None:
                    await self._store.mark_instalment(
                        request.tenant_id, request.instalment_id, "paid"
                    )
        elif result.state == "failed" and request.status != "failed" and self._work is not None:
            await self._work.raise_item(
                request.tenant_id,
                kind=PAYMENT_FAILED,
                record_type=request.record_type,
                record_id=request.record_id,
                summary="A patient's payment did not go through: contact the patient.",
                details={"request_id": str(request.id)},
            )
        if status == request.status and payment_id == request.payment_id:
            return request
        saved = replace(request, status=status, payment_id=payment_id, updated_at=self._now())
        await self._store.save_request(saved)
        return saved

    async def refresh(self, tenant_id: UUID, request_id: UUID) -> PaymentRequest:
        """Ask the provider how a request stands, and keep the verified answer."""
        request = await self._store.lock_request(tenant_id, request_id)
        if request is None:
            raise NotFoundError("payment request not found")
        if request.status in ("paid", "expired") or not request.session_id:
            return request
        provider = self._need_provider()
        try:
            result = await asyncio.to_thread(provider.result, request.session_id)
        except OutsideSystemError:
            return request
        return await self._confirmed(request, result)

    async def take_event(self, tenant_id: UUID, body: bytes, signature: str) -> bool:
        """A notice from the provider. Its signature must verify; even then the request is
        settled from the provider's own answer, not from the notice."""
        provider = self._need_provider()
        event = provider.verify_event(body=body, signature=signature)
        if event is None:
            return False
        request = await self._store.request_by_session(tenant_id, event.session_id)
        if request is None:
            return False
        await self.refresh(tenant_id, request.id)
        return True

    async def requests(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int = 50, offset: int = 0
    ) -> tuple[list[PaymentRequest], int]:
        return await self._store.requests(
            tenant_id,
            contact_id=contact_id,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    # ---- Intake's payment link ------------------------------------------------------------

    async def intake_request(self, tenant_id: UUID, case_id: UUID) -> PaymentRequest | None:
        return await self._store.request_of_record(tenant_id, INTAKE_CASE, case_id)

    async def save_intake_request(
        self, request: PaymentRequest, *, contact_id: UUID | None
    ) -> PaymentRequest:
        """Intake keeps its payment link here. A status Intake read as paid is not taken
        on its word: the provider is asked, and only its verified answer records a
        payment."""
        known = await self._store.request_of_record(
            request.tenant_id, INTAKE_CASE, request.record_id
        )
        claimed_paid = request.status == "paid"
        status: RequestStatus = request.status
        if known is not None and known.status == "paid":
            status = "paid"
        elif claimed_paid:
            status = known.status if known is not None else "pending"
        kept = replace(
            request,
            id=known.id if known else request.id,
            created_at=known.created_at if known else request.created_at,
            contact_id=contact_id or (known.contact_id if known else None),
            payment_id=known.payment_id if known else None,
            status=status,
        )
        await self._store.save_request(kept)
        provider = self._provider
        if (
            claimed_paid
            and kept.status != "paid"
            and provider is not None
            and kept.session_id
            and kept.contact_id is not None
        ):
            try:
                result = await asyncio.to_thread(provider.result, kept.session_id)
            except OutsideSystemError:
                return kept
            return await self._confirmed(kept, result)
        return kept

    # ---- payments and refunds ------------------------------------------------------------

    async def payments(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int = 50, offset: int = 0
    ) -> tuple[list[Payment], int]:
        return await self._store.payments(
            tenant_id,
            contact_id=contact_id,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def payment(self, tenant_id: UUID, payment_id: UUID) -> Payment:
        found = await self._store.get_payment(tenant_id, payment_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("payment not found")
        return found

    async def refunds(self, tenant_id: UUID, payment_id: UUID) -> list[Refund]:
        await self.payment(tenant_id, payment_id)
        return await self._store.refunds(tenant_id, payment_id)

    async def void(self, tenant_id: UUID, by: UUID, payment_id: UUID, *, reason: str) -> Refund:
        """Take back a whole payment on the day it was taken, fee and all, before it
        settles: at the provider it is voided rather than refunded. A person does it, with a
        reason; a payment partly refunded already, or from an earlier day, is refunded."""
        text = clean_note(reason)
        if not text:
            raise ValidationError("say why the payment is voided")
        payment = await self._store.lock_payment(tenant_id, payment_id)
        if payment is None:
            raise NotFoundError("payment not found")
        if payment.received_at.date() != self._now().date():
            raise ConflictError("only a payment taken today can be voided: refund it instead")
        if payment.refunded_cents:
            raise ConflictError("part of this payment was refunded already: refund the rest")
        return await self._give_back(
            payment,
            by,
            amount=payment.amount_cents,
            at_provider=payment.amount_cents + payment.fee_cents,
            reason=f"Voided the same day: {text}"[:500],
        )

    async def refund(
        self, tenant_id: UUID, by: UUID, payment_id: UUID, *, amount_cents: int, reason: str
    ) -> Refund:
        """Give back part or all of a payment, never more than is left of it, with a
        reason. A provider's payment is refunded at the provider first."""
        text = clean_note(reason)
        if not text:
            raise ValidationError("say why the payment is refunded")
        payment = await self._store.lock_payment(tenant_id, payment_id)
        if payment is None:
            raise NotFoundError("payment not found")
        amount = clean_cents(amount_cents, "the refund", allow_zero=False)
        if amount > payment.refundable_cents:
            raise ConflictError("a refund cannot be more than is left of the payment")
        return await self._give_back(payment, by, amount=amount, at_provider=amount, reason=text)

    async def _give_back(
        self, payment: Payment, by: UUID, *, amount: int, at_provider: int, reason: str
    ) -> Refund:
        text = reason
        refund_id = self._new_id()
        provider_ref = ""
        if payment.source == "provider":
            provider = self._need_provider()
            try:
                answer = await asyncio.to_thread(
                    lambda: provider.refund(
                        provider_ref=payment.provider_ref,
                        amount_cents=at_provider,
                        idempotency_key=f"refund:{refund_id}",
                    )
                )
            except OutsideSystemError as error:
                raise ConflictError("the payment provider did not answer: try again") from error
            if answer.state != "refunded":
                raise ConflictError(f"the payment provider refused the refund: {answer.message}")
            provider_ref = answer.provider_ref
        refund = Refund(
            id=refund_id,
            tenant_id=payment.tenant_id,
            payment_id=payment.id,
            amount_cents=amount,
            reason=text,
            created_at=self._now(),
            provider_ref=provider_ref,
            by_user=by,
        )
        await self._store.add_refund(refund)
        await self._store.save_payment(
            replace(payment, refunded_cents=payment.refunded_cents + amount)
        )
        await self._claims.add_rows(
            [
                self._row(
                    payment,
                    self._new_id(),
                    "refund",
                    amount,
                    charge_id=None,
                    refund_id=refund.id,
                    by=by,
                    note=text,
                )
            ]
        )
        return refund

    # ---- invoices and statements ---------------------------------------------------------

    async def issue(
        self,
        tenant_id: UUID,
        by: UUID | None,
        *,
        contact_id: UUID,
        kind: InvoiceKind,
        due_in_days: int = 30,
        charge_ids: Sequence[UUID] = (),
        practice: str = "",
        keep_text: bool = True,
    ) -> Invoice:
        """An invoice of the charges named (or a statement of everything owed, or of the
        charges named), from what the patient owes on each today, kept as a text document
        by `documents` (a statement cycle keeps its own printed copy instead)."""
        if not 0 <= due_in_days <= 365:
            raise ValidationError("an invoice is due in 0 to 365 days")
        account = await self.account(tenant_id, contact_id)
        chosen = [c for c in account.open_charges if not charge_ids or c.charge_id in charge_ids]
        if not chosen:
            raise ConflictError("the patient owes nothing on these charges")
        today = self.today()
        invoice = Invoice(
            id=self._new_id(),
            tenant_id=tenant_id,
            number=await self._store.next_number(tenant_id, "INV" if kind == "invoice" else "STM"),
            contact_id=contact_id,
            kind=kind,
            issued_on=today,
            due_on=today + timedelta(days=due_in_days),
            total_cents=sum(c.owed_cents for c in chosen),
            status="open",
            created_at=self._now(),
            lines=tuple(
                InvoiceLine(
                    number=number,
                    description=f"{c.code} from {c.service_from.isoformat()}",
                    amount_cents=c.owed_cents,
                    charge_id=c.charge_id,
                    service_from=c.service_from,
                )
                for number, c in enumerate(chosen, start=1)
            ),
            by_user=by,
        )
        if self._files is not None and keep_text and by is not None:
            words = "Pay on the link we send you, or call the office."
            document_id = await self._files.keep(
                tenant_id,
                by,
                contact_id,
                f"{'Statement' if kind == 'statement' else 'Invoice'} {invoice.number}",
                statement_text(invoice, practice=practice, closing=words).encode(),
            )
            invoice = replace(invoice, document_id=document_id)
        await self._store.add_invoice(invoice)
        return invoice

    async def invoice(self, tenant_id: UUID, invoice_id: UUID) -> Invoice:
        found = await self._store.get_invoice(tenant_id, invoice_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("invoice not found")
        return found

    async def invoice_amounts(self, tenant_id: UUID, invoice_id: UUID) -> list[InvoiceLineAmounts]:
        """Each line of a statement with its charge, the insurance's payments and
        adjustments, the patient's payments and adjustments, and what is left, from the
        ledger."""
        invoice = await self.invoice(tenant_id, invoice_id)
        charge_ids = [line.charge_id for line in invoice.lines if line.charge_id is not None]
        rows = await self._claims.rows(tenant_id, charge_ids=charge_ids) if charge_ids else []
        by_charge: dict[UUID, list[LedgerRow]] = {}
        for row in rows:
            if row.charge_id is not None:
                by_charge.setdefault(row.charge_id, []).append(row)
        numbers: dict[UUID, str] = {}
        found: list[InvoiceLineAmounts] = []
        for line in invoice.lines:
            if line.charge_id is None:
                found.append(
                    InvoiceLineAmounts(
                        line.number,
                        None,
                        charge_cents=line.amount_cents,
                        balance_cents=line.amount_cents,
                    )
                )
                continue
            mine = by_charge.get(line.charge_id, [])
            charge = await self._claims.get_charge(tenant_id, line.charge_id)
            claim_id = next((r.claim_id for r in mine if r.claim_id is not None), None)
            if claim_id is not None and claim_id not in numbers:
                claim = await self._claims.get_claim(tenant_id, claim_id)
                numbers[claim_id] = claim.number if claim else ""

            found.append(
                InvoiceLineAmounts(
                    number=line.number,
                    charge_id=line.charge_id,
                    claim_id=claim_id,
                    claim_number=numbers.get(claim_id, "") if claim_id else "",
                    order_id=charge.order_id if charge else None,
                    charge_cents=charge.amount_cents if charge else line.amount_cents,
                    insurance_paid_cents=_taken(mine, ("payer_payment", "takeback")),
                    insurance_adjusted_cents=_taken(
                        mine, ("contractual", "write_off"), "insurance"
                    ),
                    patient_paid_cents=_taken(mine, ("patient_payment", "credit_applied")),
                    patient_adjusted_cents=_taken(mine, ("write_off",), "patient"),
                    balance_cents=sum(r.amount_cents for r in mine if r.party == "patient"),
                )
            )
        return found

    async def invoices(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int = 50, offset: int = 0
    ) -> tuple[list[Invoice], int]:
        return await self._store.invoices(
            tenant_id,
            contact_id=contact_id,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def send_invoice(
        self, tenant_id: UUID, by: UUID, invoice_id: UUID, *, practice: str = ""
    ) -> Invoice:
        """Send the invoice to the patient by email, through `messaging`, which asks the
        patient's consent first."""
        invoice = await self.invoice(tenant_id, invoice_id)
        if invoice.status != "open":
            raise ConflictError("only an open invoice is sent")
        if self._statements is None:
            raise ValidationError("sending is not connected")
        words = "Pay on the link we send you, or call the office."
        message_id = await self._statements.send(
            tenant_id,
            by,
            invoice.contact_id,
            invoice.id,
            statement_text(invoice, practice=practice, closing=words),
            key=f"billing:invoice:{invoice.id}",
        )
        sent = replace(invoice, message_id=message_id)
        await self._store.save_invoice(sent)
        return sent

    async def void_invoice(self, tenant_id: UUID, invoice_id: UUID) -> Invoice:
        invoice = await self.invoice(tenant_id, invoice_id)
        if invoice.status != "open":
            raise ConflictError("only an open invoice is voided")
        voided = replace(invoice, status="void")
        await self._store.save_invoice(voided)
        return voided

    # ---- payment plans -------------------------------------------------------------------

    async def add_plan(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        contact_id: UUID,
        total_cents: int,
        count: int,
        first_due: date,
    ) -> PaymentPlan:
        """Split an amount the patient owes into monthly instalments."""
        total = clean_cents(total_cents, "the plan's total", allow_zero=False)
        account = await self.account(tenant_id, contact_id)
        if total > account.balance_cents:
            raise ValidationError("a plan is for no more than the patient owes")
        if first_due < self.today():
            raise ValidationError("the first instalment is due today or later")
        plan_id = self._new_id()
        plan = PaymentPlan(
            id=plan_id,
            tenant_id=tenant_id,
            contact_id=contact_id,
            total_cents=total,
            status="active",
            created_at=self._now(),
            instalments=instalments(
                plan_id, total, count, first_due, [self._new_id() for _ in range(count)]
            ),
            by_user=by,
        )
        await self._store.add_plan(plan)
        return plan

    async def plan(self, tenant_id: UUID, plan_id: UUID) -> PaymentPlan:
        found = await self._store.get_plan(tenant_id, plan_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("payment plan not found")
        return found

    async def plans(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int = 50, offset: int = 0
    ) -> tuple[list[PaymentPlan], int]:
        return await self._store.plans(
            tenant_id,
            contact_id=contact_id,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def cancel_plan(
        self, tenant_id: UUID, by: UUID, plan_id: UUID, *, reason: str
    ) -> PaymentPlan:
        text = clean_note(reason)
        if not text:
            raise ValidationError("say why the plan is cancelled")
        plan = await self.plan(tenant_id, plan_id)
        if plan.status != "active":
            raise ConflictError("only an active plan is cancelled")
        cancelled = replace(plan, status="cancelled", cancel_reason=text)
        await self._store.save_plan(cancelled)
        for item in plan.instalments:
            if item.status in ("scheduled", "due"):
                await self._store.mark_instalment(tenant_id, item.id, "cancelled")
        return await self.plan(tenant_id, plan_id)

    async def raise_due_instalments(self, tenant_id: UUID) -> int:
        """The job: each scheduled instalment of an active plan due by today becomes due,
        once, with a "Needs you" item to ask the patient for it. Returns how many."""
        raised = 0
        for plan in await self._store.active_plans(tenant_id):
            for item in plan.instalments:
                if item.status != "scheduled" or item.due_on > self.today():
                    continue
                await self._store.mark_instalment(tenant_id, item.id, "due", raised_at=self._now())
                if self._work is not None:
                    await self._work.raise_item(
                        tenant_id,
                        kind=INSTALMENT_DUE,
                        record_type=PLAN_RECORD,
                        record_id=plan.id,
                        summary=(
                            f"Instalment {item.number} of a payment plan is due today: send the"
                            " patient a payment link."
                        ),
                        details={"instalment": str(item.number)},
                    )
                raised += 1
            done = all(
                i.status in ("paid", "cancelled")
                for i in (await self.plan(tenant_id, plan.id)).instalments
            )
            if done:
                await self._store.save_plan(replace(plan, status="completed"))
        return raised
