"""The patient account, with the local fake payment provider and the records in memory: a
self-pay patient invoiced and paid with no claim, a payment recorded only from the
provider's verified answer and once per reference, a notice that must verify, refunds that
never exceed what was paid, cash, payment plans and Intake's payment link. All names and
numbers are invented."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from connect.integrations.payments.fake import FakePayments
from connect.modules.billing.application.claims import ClaimService
from connect.modules.billing.application.payments import PatientAccountService
from connect.modules.billing.application.pricing import PricingService
from connect.modules.billing.domain.claims import balance
from connect.modules.billing.domain.orders import BillingOrder, OrderLine
from connect.modules.billing.domain.payments import INTAKE_CASE, PaymentRequest
from connect.modules.billing.domain.pricing import FeeLine
from connect.modules.billing.tests.fakes import (
    NOW,
    TENANT,
    USER,
    KeptFiles,
    KnownCoverage,
    KnownOrders,
    MemoryClaimStore,
    MemoryPaymentStore,
    MemoryPricingStore,
    RaisedItems,
    SentStatements,
)
from connect.platform.common.errors import ConflictError, ValidationError

CONTACT = uuid4()
TODAY = NOW.date()


class Rig:
    def __init__(self, *, pays: bool = True) -> None:
        self.clock = NOW
        self.orders = KnownOrders()
        self.claim_store = MemoryClaimStore()
        self.provider = FakePayments(pays=pays)
        self.files = KeptFiles()
        self.statements = SentStatements()
        self.work = RaisedItems()
        self.pricing = PricingService(
            MemoryPricingStore(),
            orders=self.orders,
            coverage=KnownCoverage(),
            now=lambda: self.clock,
        )
        self.claims = ClaimService(self.claim_store, self.pricing, now=lambda: self.clock)
        self.store = MemoryPaymentStore()
        self.account = PatientAccountService(
            self.store,
            self.claim_store,
            provider=self.provider,
            provider_name="fake",
            files=self.files,
            statements=self.statements,
            work=self.work,
            now=lambda: self.clock,
        )

    async def self_pay(self, *codes: str) -> None:
        schedule = await self.pricing.add_schedule(TENANT, USER, name="Default")
        await self.pricing.add_version(
            TENANT,
            USER,
            schedule.id,
            [FeeLine(uuid4(), "A7030", 4000), FeeLine(uuid4(), "A7034", 6000)],
        )
        order = BillingOrder(
            uuid4(),
            TENANT,
            CONTACT,
            "ORD-1",
            "done",
            tuple(OrderLine(uuid4(), code) for code in codes),
            self_pay=True,
            delivered_on=TODAY,
        )
        self.orders.orders[order.id] = order
        await self.claims.charge_order(TENANT, order.id, by=USER)
        assert await self.claims.create_claims(TENANT, order.id, by=USER) == []


async def test_a_self_pay_patient_is_invoiced_and_pays_without_a_claim() -> None:
    rig = Rig()
    await rig.self_pay("A7030", "A7034")
    account = await rig.account.account(TENANT, CONTACT)
    assert account.balance_cents == 10000 and len(account.open_charges) == 2
    invoice = await rig.account.issue(TENANT, USER, contact_id=CONTACT, kind="statement")
    assert invoice.total_cents == 10000 and invoice.document_id is not None
    assert b"Total due: $100.00" in rig.files.kept[0][1]
    sent = await rig.account.send_invoice(TENANT, USER, invoice.id)
    assert sent.message_id is not None and rig.statements.sent[0][0] == invoice.id
    request = await rig.account.request(
        TENANT,
        USER,
        contact_id=CONTACT,
        amount_cents=10000,
        description="Statement",
        return_url="",
        invoice_id=invoice.id,
    )
    assert request.status == "pending" and request.url
    paid = await rig.account.refresh(TENANT, request.id)
    assert paid.status == "paid" and paid.payment_id is not None
    assert (await rig.account.account(TENANT, CONTACT)).balance_cents == 0
    assert (await rig.account.invoice(TENANT, invoice.id)).status == "paid"
    again = await rig.account.refresh(TENANT, request.id)
    assert again.payment_id == paid.payment_id
    assert len(rig.store.payments_by_id) == 1, "a payment is recorded once"
    assert len(rig.claim_store.claims_by_id) == 0


async def test_nothing_is_recorded_until_the_provider_says_paid() -> None:
    rig = Rig(pays=False)
    await rig.self_pay("A7030")
    request = await rig.account.request(
        TENANT, USER, contact_id=CONTACT, amount_cents=4000, description="x", return_url=""
    )
    assert (await rig.account.refresh(TENANT, request.id)).status == "pending"
    assert rig.store.payments_by_id == {}
    body = json.dumps({"session_id": request.session_id, "state": "paid"}).encode()
    assert await rig.account.take_event(TENANT, body, "forged") is False
    # A verified notice still settles only from the provider's own answer: still pending.
    assert await rig.account.take_event(TENANT, body, rig.provider.sign(body)) is True
    assert rig.store.payments_by_id == {}
    rig.provider.pays = True
    assert await rig.account.take_event(TENANT, body, rig.provider.sign(body)) is True
    assert len(rig.store.payments_by_id) == 1


async def test_refunds_need_a_reason_and_never_exceed_what_was_paid() -> None:
    rig = Rig()
    await rig.self_pay("A7030")
    request = await rig.account.request(
        TENANT, USER, contact_id=CONTACT, amount_cents=4000, description="x", return_url=""
    )
    payment_id = (await rig.account.refresh(TENANT, request.id)).payment_id
    assert payment_id is not None
    with pytest.raises(ValidationError):
        await rig.account.refund(TENANT, USER, payment_id, amount_cents=1000, reason="")
    await rig.account.refund(TENANT, USER, payment_id, amount_cents=1500, reason="Mask returned")
    with pytest.raises(ConflictError, match="more than is left"):
        await rig.account.refund(TENANT, USER, payment_id, amount_cents=3000, reason="Again")
    await rig.account.refund(TENANT, USER, payment_id, amount_cents=2500, reason="The rest")
    payment = await rig.account.payment(TENANT, payment_id)
    assert payment.refunded_cents == 4000
    refunds = [r for r in rig.claim_store.ledger if r.kind == "refund"]
    assert [r.amount_cents for r in refunds] == [1500, 2500]
    assert (await rig.account.account(TENANT, CONTACT)).balance_cents == 4000


async def test_a_fee_is_taken_on_top_and_a_same_day_payment_is_voided_whole() -> None:
    rig = Rig()
    await rig.self_pay("A7030")
    request = await rig.account.request(
        TENANT,
        None,
        contact_id=CONTACT,
        amount_cents=4000,
        description="x",
        return_url="",
        fee_cents=150,
    )
    payment_id = (await rig.account.refresh(TENANT, request.id)).payment_id
    assert payment_id is not None
    payment = await rig.account.payment(TENANT, payment_id)
    assert (payment.amount_cents, payment.fee_cents) == (4000, 150)
    assert (await rig.account.account(TENANT, CONTACT)).balance_cents == 0
    with pytest.raises(ValidationError):
        await rig.account.void(TENANT, USER, payment_id, reason="")
    voided = await rig.account.void(TENANT, USER, payment_id, reason="Charged twice")
    assert voided.amount_cents == 4000 and voided.reason.startswith("Voided the same day")
    assert (await rig.account.account(TENANT, CONTACT)).balance_cents == 4000
    with pytest.raises(ConflictError):
        await rig.account.void(TENANT, USER, payment_id, reason="Again")


async def test_only_a_payment_taken_today_can_be_voided() -> None:
    rig = Rig()
    await rig.self_pay("A7030")
    request = await rig.account.request(
        TENANT, USER, contact_id=CONTACT, amount_cents=4000, description="x", return_url=""
    )
    payment_id = (await rig.account.refresh(TENANT, request.id)).payment_id
    assert payment_id is not None
    rig.clock = rig.clock + timedelta(days=1)
    with pytest.raises(ConflictError, match="refund it instead"):
        await rig.account.void(TENANT, USER, payment_id, reason="Late")


async def test_cash_is_recorded_once_and_extra_is_kept_on_account() -> None:
    rig = Rig()
    await rig.self_pay("A7030")
    branch = UUID("77777777-7777-4777-8777-777777777777")
    booked = await rig.account.record_manual(
        TENANT,
        USER,
        contact_id=CONTACT,
        amount_cents=5000,
        method="cash",
        reference="R-1",
        branch_id=branch,
    )
    assert booked.branch_id == branch
    with pytest.raises(ConflictError):
        await rig.account.record_manual(
            TENANT, USER, contact_id=CONTACT, amount_cents=5000, method="cash", reference="R-1"
        )
    with pytest.raises(ValidationError, match="payment page"):
        await rig.account.record_manual(
            TENANT, USER, contact_id=CONTACT, amount_cents=10, method="card", reference="R-2"
        )
    account = await rig.account.account(TENANT, CONTACT)
    assert (account.balance_cents, account.on_account_cents) == (-1000, 1000)
    patient = [r for r in rig.claim_store.ledger if r.party == "patient"]
    assert balance(patient) == -1000 and any(r.charge_id is None for r in patient)


async def test_a_payment_plan_raises_each_instalment_once() -> None:
    rig = Rig()
    await rig.self_pay("A7030", "A7034")
    with pytest.raises(ValidationError, match="no more than"):
        await rig.account.add_plan(
            TENANT, USER, contact_id=CONTACT, total_cents=20000, count=3, first_due=TODAY
        )
    plan = await rig.account.add_plan(
        TENANT, USER, contact_id=CONTACT, total_cents=10000, count=3, first_due=TODAY
    )
    assert [i.amount_cents for i in plan.instalments] == [3333, 3333, 3334]
    assert await rig.account.raise_due_instalments(TENANT) == 1
    assert await rig.account.raise_due_instalments(TENANT) == 0
    assert rig.work.items[0][:2] == ("billing_instalment_due", "billing_payment_plan")
    rig.clock = NOW + timedelta(days=70)
    assert await rig.account.raise_due_instalments(TENANT) == 2
    cancelled = await rig.account.cancel_plan(TENANT, USER, plan.id, reason="Paid in full")
    assert cancelled.status == "cancelled"


async def test_intakes_payment_link_is_kept_here_and_verified() -> None:
    rig = Rig()
    await rig.self_pay("A7030")
    session = rig.provider.create_session(
        amount_cents=4000, description="Order", return_url="", idempotency_key="payment:c1:4000"
    )
    case_id = uuid4()
    asked = PaymentRequest(
        id=uuid4(),
        tenant_id=TENANT,
        record_type=INTAKE_CASE,
        record_id=case_id,
        amount_cents=4000,
        status="pending",
        created_at=NOW,
        updated_at=NOW,
        session_id=session.id,
        url=session.url,
    )
    await rig.account.save_intake_request(asked, contact_id=CONTACT)
    kept = await rig.account.intake_request(TENANT, case_id)
    assert kept is not None and kept.status == "pending" and rig.store.payments_by_id == {}
    # Intake read the provider and saves the link as paid: billing asks the provider itself.
    saved = await rig.account.save_intake_request(replace(asked, status="paid"), contact_id=CONTACT)
    assert saved.status == "paid" and saved.payment_id is not None
    assert (await rig.account.account(TENANT, CONTACT)).balance_cents == 0
