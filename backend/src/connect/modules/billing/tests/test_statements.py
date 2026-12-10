"""Patient credit applied to later charges, aging, statement cycles and their runs, printed
statements with history, facility invoices, balance reminders, and provider-level
adjustments on a remittance. All names and numbers are invented."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from uuid import UUID, uuid4

import pytest

from connect.integrations.ports import ProviderLevelAdjustment, Remittance
from connect.modules.billing.application.payments import PatientAccountService
from connect.modules.billing.application.remittance import RemittanceService
from connect.modules.billing.application.statements import StatementService
from connect.modules.billing.domain.claims import balance
from connect.modules.billing.domain.orders import OrderLine
from connect.modules.billing.domain.statements import aging
from connect.modules.billing.infrastructure.pdf import PdfPrinter
from connect.modules.billing.tests.fakes import (
    NOW,
    TENANT,
    USER,
    MemoryPaymentStore,
    MemoryRemittanceStore,
    RaisedItems,
)
from connect.modules.billing.tests.test_claim_work import WorkRig
from connect.modules.billing.tests.test_claims import CONTACT, TODAY
from connect.modules.billing.tests.work_fakes import (
    KnownMailing,
    MemoryStatementStore,
    SentReminders,
)
from connect.platform.common.errors import ConflictError, ValidationError

FACILITY = UUID("55555555-5555-4555-8555-555555555555")


@dataclass
class MailOnly:
    """Messaging that cannot email anyone: every statement goes to the print file."""

    sent: int = 0

    async def send(
        self,
        tenant_id: UUID,
        by: UUID,
        contact_id: UUID,
        invoice_id: UUID,
        text: str,
        *,
        key: str,
    ) -> UUID | None:
        self.sent += 1
        return None


class StatementRig(WorkRig):
    def __init__(self) -> None:
        super().__init__()
        self.payments = MemoryPaymentStore()
        self.raised = RaisedItems()
        self.accounts = PatientAccountService(
            self.payments,
            self.store,
            statements=MailOnly(),
            now=lambda: self.clock,
        )
        self.statement_store = MemoryStatementStore(self.store, self.payments)
        self.reminders = SentReminders()
        self.statements = StatementService(
            self.statement_store,
            self.payments,
            self.store,
            self.accounts,
            work_store=self.work_store,
            work=self.raised,
            files=self.documents,
            printer=PdfPrinter(),
            mailing=KnownMailing(),
            reminders=self.reminders,
            now=lambda: self.clock,
        )

    async def patient_charge(self, code: str = "A7030") -> UUID:
        if not self.priced:
            await self.prices()
            self.priced = True
        order = self.order(OrderLine(uuid4(), code), self_pay=True)
        return (await self.claims.charge_order(TENANT, order.id, by=USER)).made[0].id

    async def cycle(self, *, max_statements: int = 0) -> UUID:
        cycle = await self.statements.save_cycle(
            TENANT,
            USER,
            cycle_id=None,
            name="Monthly",
            day_of_month=TODAY.day,
            minimum_cents=1000,
            max_statements=max_statements,
            due_in_days=30,
            message="Thank you for choosing us.",
            disclaimer="This is a sample disclaimer.",
            active=True,
        )
        return cycle.id


def test_aging_puts_each_amount_in_its_bucket() -> None:
    today = date(2026, 12, 1)
    ages = aging(
        [
            (today, 100),
            (today - timedelta(days=45), 200),
            (today - timedelta(days=75), 300),
            (today - timedelta(days=100), 400),
            (today - timedelta(days=400), 500),
        ],
        today,
    )
    assert ages.buckets == (100, 200, 300, 400, 500) and ages.total_cents == 1500


async def test_a_credit_on_account_is_applied_to_a_later_charge() -> None:
    rig = StatementRig()
    await rig.accounts.record_manual(
        TENANT, USER, contact_id=CONTACT, amount_cents=10000, method="check", reference="CHK-1"
    )
    assert balance(rig.rows(party="patient")) == -10000, "kept on account"
    await rig.patient_charge()
    assert await rig.statements.apply_credit(TENANT, USER, CONTACT) == 4000
    applied = rig.rows(kind="credit_applied")
    assert sum(r.amount_cents for r in applied) == 0 and len(applied) == 2
    assert balance(rig.rows(party="patient")) == -6000
    assert await rig.statements.apply_credit(TENANT, USER, CONTACT) == 0, "nothing left to apply"


async def test_a_cycle_prepares_statements_once_a_day_and_a_person_sends_them() -> None:
    rig = StatementRig()
    await rig.patient_charge()
    cycle_id = await rig.cycle()
    run = await rig.statements.prepare_run(TENANT, None, cycle_id, by_module="billing")
    assert run.run.statements == 1 and run.run.total_cents == 4000
    detail = run.details[0]
    assert detail.aging.buckets[0] == 4000 and detail.sequence == 1
    assert detail.disclaimer == "This is a sample disclaimer."
    assert (await rig.statements.prepare_run(TENANT, None, cycle_id)).run.id == run.run.id
    assert rig.documents.kept[-1][0] == "contact", "the statement is kept with the patient"
    sent = await rig.statements.send_run(TENANT, USER, run.run.id)
    assert sent.run.status == "sent" and sent.run.emailed == 0
    assert sent.run.print_document_id is not None, "not emailed: in the print file"
    prints, total = await rig.statements.prints(TENANT, contact_id=CONTACT)
    assert total == 1 and prints[0].run_id == run.run.id
    with pytest.raises(ConflictError):
        await rig.statements.send_run(TENANT, USER, run.run.id)


async def test_a_patient_past_the_cycles_limit_is_left_to_a_person() -> None:
    rig = StatementRig()
    await rig.patient_charge()
    cycle_id = await rig.cycle(max_statements=1)
    assert (await rig.statements.prepare_run(TENANT, None, cycle_id)).run.statements == 1
    rig.clock = NOW + timedelta(days=31)
    second = await rig.statements.prepare_run(TENANT, None, cycle_id)
    assert second.run.statements == 0 and second.run.skipped == 1
    assert rig.raised.items[-1][0] == "billing_statement_limit"


async def test_a_statement_can_be_printed_again_with_its_history() -> None:
    rig = StatementRig()
    await rig.patient_charge()
    run = await rig.statements.prepare_run(TENANT, None, await rig.cycle())
    printed = await rig.statements.print_statement(TENANT, USER, run.details[0].invoice_id)
    assert printed.document_id is not None
    assert rig.documents.kept[-1][3].startswith(b"%PDF")


async def test_a_facility_is_billed_paid_and_voided_with_ledger_rows() -> None:
    rig = StatementRig()
    first = await rig.patient_charge()
    second = await rig.patient_charge("A7030")
    view = await rig.statements.create_facility_invoice(
        TENANT, USER, facility_id=FACILITY, charge_ids=[first, second]
    )
    invoice = view.invoice
    assert invoice.total_cents == 8000 and invoice.number.startswith("FAC-")
    assert balance(rig.rows(party="patient")) == 0
    assert balance(rig.rows(party="facility")) == 8000
    paid = await rig.statements.record_facility_payment(
        TENANT, USER, invoice.id, amount_cents=5000, reference="CHK-9", received_on=TODAY
    )
    assert paid.invoice.paid_cents == 5000 and paid.invoice.status == "open"
    with pytest.raises(ConflictError):
        await rig.statements.record_facility_payment(
            TENANT, USER, invoice.id, amount_cents=100, reference="CHK-9", received_on=TODAY
        )
    with pytest.raises(ValidationError):
        await rig.statements.record_facility_payment(
            TENANT, USER, invoice.id, amount_cents=4000, reference="CHK-10", received_on=TODAY
        )
    voided = await rig.statements.void_facility_invoice(
        TENANT, USER, invoice.id, reason="Facility closed"
    )
    assert voided.invoice.status == "void"
    assert balance(rig.rows(party="facility")) == 0
    assert balance(rig.rows(party="patient")) == 3000, "what was unpaid goes back"


async def test_reminders_wait_for_a_person_to_turn_them_on_and_go_once_per_day() -> None:
    rig = StatementRig()
    await rig.patient_charge()
    await rig.statements.prepare_run(TENANT, None, await rig.cycle())
    rig.clock = NOW + timedelta(days=16)
    assert await rig.statements.send_reminders(TENANT) == 0, "off until a person turns them on"
    await rig.service.save_settings(
        TENANT,
        USER,
        small_balance_cents=1000,
        small_balance_days=90,
        print_offset_x=0,
        print_offset_y=0,
        reminders_on=True,
        reminder_days=[15, 30],
        reminder_minimum_cents=500,
    )
    assert await rig.statements.send_reminders(TENANT) == 1
    assert await rig.statements.send_reminders(TENANT) == 0, "once per statement and day"
    text = rig.reminders.sent[0][1]
    assert "$40.00" in text and "A7030" not in text, "no clinical detail in a reminder"
    rig.clock = NOW + timedelta(days=31)
    assert await rig.statements.send_reminders(TENANT) == 1


async def test_a_provider_level_adjustment_is_kept_with_its_remittance() -> None:
    rig = StatementRig()
    store = MemoryRemittanceStore()
    service = RemittanceService(store, rig.store, rig.claims, now=lambda: rig.clock)
    record = await service.receive(
        TENANT,
        Remittance(
            reference="EFT-1",
            payer_id="PAYER1",
            paid_on=TODAY,
            total_cents=-2500,
            claims=(),
            provider_adjustments=(ProviderLevelAdjustment("WO", 2500, "OVERPAY-1"),),
        ),
        source="manual",
        by=USER,
    )
    view = await service.view(TENANT, record.id)
    assert [(a.code, a.amount_cents) for a in view.provider_adjustments] == [("WO", 2500)]
    assert view.difference_cents == 0
    with pytest.raises(ValidationError):
        await service.add_provider_adjustment(TENANT, USER, record.id, code="!!", amount_cents=5)
    view = await service.add_provider_adjustment(
        TENANT, USER, record.id, code="L6", amount_cents=-150, note="Interest"
    )
    assert [a.code for a in view.provider_adjustments] == ["WO", "L6"]


async def test_an_account_and_a_statement_line_show_what_the_patient_paid() -> None:
    rig = StatementRig()
    await rig.patient_charge()
    run = await rig.statements.prepare_run(TENANT, None, await rig.cycle())
    invoice_id = run.details[0].invoice_id
    before = await rig.accounts.invoice_amounts(TENANT, invoice_id)
    assert [(a.charge_cents, a.patient_paid_cents, a.balance_cents) for a in before] == [
        (4000, 0, 4000)
    ]
    order_id = uuid4()
    payment = await rig.accounts.record_manual(
        TENANT,
        USER,
        contact_id=CONTACT,
        amount_cents=10000,
        method="check",
        reference="CHK-2",
        order_id=order_id,
    )
    assert payment.order_id == order_id
    await rig.statements.apply_credit(TENANT, USER, CONTACT)  # a payment may apply itself
    account = await rig.accounts.account(TENANT, CONTACT)
    assert (account.paid_cents, account.on_account_cents, account.refunded_cents) == (
        10000,
        6000,
        0,
    )
    after = await rig.accounts.invoice_amounts(TENANT, invoice_id)
    assert [(a.patient_paid_cents, a.balance_cents) for a in after] == [(4000, 0)]
    assert after[0].order_id is not None and after[0].claim_id is None
