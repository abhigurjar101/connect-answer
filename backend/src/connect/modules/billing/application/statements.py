"""Statement cycles and their runs, printed statements and their history, a patient's
aging, applying a patient's credit, facility invoices, and balance reminders.

A run is prepared on its cycle's day by the job (or by a person), and only a person sends
it: each statement is emailed through messaging (which asks the patient's consent) and
the rest go into the run's print file, each print kept in the history. Reminders go by
the job only after a person turned them on in the billing settings, and stop by
themselves once the patient pays, starts a payment plan or a hold stops statements.
Money moves only as ledger rows; a facility invoice moves balances to the facility and
back, its rows summing to zero.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from uuid import UUID, uuid4

from connect.modules.billing.application.payments import PatientAccountService
from connect.modules.billing.application.ports import (
    ClaimStore,
    Files,
    HoldReader,
    Mailing,
    PaymentStore,
    Reminders,
    SheetPrinter,
    StatementStore,
    WorkQueue,
    WorkStore,
)
from connect.modules.billing.domain.claim_work import stops_statements
from connect.modules.billing.domain.claims import Charge, LedgerRow, balance
from connect.modules.billing.domain.money import CURRENCY, clean_cents
from connect.modules.billing.domain.payments import Invoice
from connect.modules.billing.domain.pricing import clean_note
from connect.modules.billing.domain.sheets import Sheet
from connect.modules.billing.domain.statements import (
    Addressee,
    Aging,
    BalanceReminder,
    FacilityInvoice,
    FacilityLine,
    FacilityPayment,
    PrintLine,
    ReminderStatus,
    StatementCycle,
    StatementDetail,
    StatementPrint,
    StatementRun,
    aging,
    check_cycle,
    document_sheet,
    reminder_due,
    reminder_text,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

MAX_PAGE = 200
RUN_RECORD = "billing_statement_run"
FACILITY_RECORD = "billing_facility_invoice"
CONTACT_RECORD = "contact"
STATEMENT_LIMIT = "billing_statement_limit"
"""The "Needs you" item raised when a patient had a cycle's most statements in a row."""
FACILITY_SERIES = "FAC"


@dataclass(frozen=True, slots=True)
class AccountAging:
    contact_id: UUID
    patient: Aging
    insurance: Aging
    currency: str = CURRENCY


@dataclass(frozen=True, slots=True)
class RunView:
    run: StatementRun
    details: tuple[StatementDetail, ...]


@dataclass(frozen=True, slots=True)
class FacilityView:
    invoice: FacilityInvoice
    payments: tuple[FacilityPayment, ...]


class StatementService:
    def __init__(
        self,
        store: StatementStore,
        payment_store: PaymentStore,
        claim_store: ClaimStore,
        accounts: PatientAccountService,
        *,
        work_store: WorkStore | None = None,
        holds: HoldReader | None = None,
        work: WorkQueue | None = None,
        files: Files | None = None,
        printer: SheetPrinter | None = None,
        mailing: Mailing | None = None,
        reminders: Reminders | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._payments = payment_store
        self._claims = claim_store
        self._accounts = accounts
        self._settings = work_store
        self._holds = holds or work_store
        self._work = work
        self._files = files
        self._printer = printer
        self._mailing = mailing
        self._reminders = reminders
        self._now = now
        self._new_id = new_id

    def today(self) -> date:
        return self._now().date()

    # ---- the account's aging and credit --------------------------------------------------

    async def _charges(self, tenant_id: UUID, contact_id: UUID) -> dict[UUID, Charge]:
        found, _total = await self._claims.charges(
            tenant_id, order_id=None, contact_id=contact_id, status=None, limit=5000, offset=0
        )
        return {c.id: c for c in found}

    async def aging(self, tenant_id: UUID, contact_id: UUID) -> AccountAging:
        """What the patient owes and what payers still owe, by the age of each service."""
        charges = await self._charges(tenant_id, contact_id)
        rows = await self._claims.rows(tenant_id, contact_id=contact_id)
        patient: dict[UUID, int] = {}
        insurance: dict[UUID, int] = {}
        for row in rows:
            if row.charge_id is None or row.charge_id not in charges:
                continue
            side = (
                patient
                if row.party == "patient"
                else insurance
                if row.party == "insurance"
                else None
            )
            if side is not None:
                side[row.charge_id] = side.get(row.charge_id, 0) + row.amount_cents
        today = self.today()

        def ages(side: dict[UUID, int]) -> Aging:
            return aging([(charges[k].service_from, v) for k, v in side.items() if v > 0], today)

        return AccountAging(contact_id, ages(patient), ages(insurance))

    async def apply_credit(self, tenant_id: UUID, by: UUID | None, contact_id: UUID) -> int:
        return await self._accounts.apply_credit(tenant_id, by, contact_id)

    async def _held_charges(self, tenant_id: UUID, charge_ids: Sequence[UUID]) -> set[UUID]:
        """The charges a hold keeps off statements: their live claim has a manual or
        statement hold."""
        if self._holds is None or not charge_ids:
            return set()
        held: set[UUID] = set()
        checked: dict[UUID, bool] = {}
        for claim, line in await self._claims.live_claims_of_charges(tenant_id, list(charge_ids)):
            if claim.id not in checked:
                checked[claim.id] = bool(
                    stops_statements(await self._holds.holds(tenant_id, claim.id))
                )
            if checked[claim.id]:
                held.add(line.charge_id)
        return held

    async def _statement_owed(self, tenant_id: UUID, contact_id: UUID) -> list[tuple[UUID, int]]:
        account = await self._accounts.account(tenant_id, contact_id)
        held = await self._held_charges(tenant_id, [c.charge_id for c in account.open_charges])
        return [
            (c.charge_id, c.owed_cents) for c in account.open_charges if c.charge_id not in held
        ]

    async def _has_plan(self, tenant_id: UUID, contact_id: UUID) -> bool:
        return any(p.contact_id == contact_id for p in await self._payments.active_plans(tenant_id))

    # ---- cycles --------------------------------------------------------------------------

    async def cycles(self, tenant_id: UUID) -> builtins.list[StatementCycle]:
        return await self._store.cycles(tenant_id)

    async def save_cycle(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        cycle_id: UUID | None,
        name: str,
        day_of_month: int,
        minimum_cents: int,
        max_statements: int,
        due_in_days: int,
        message: str,
        disclaimer: str,
        active: bool,
    ) -> StatementCycle:
        cleaned, said, fine = check_cycle(
            name=name,
            day_of_month=day_of_month,
            minimum_cents=minimum_cents,
            max_statements=max_statements,
            due_in_days=due_in_days,
            message=message,
            disclaimer=disclaimer,
        )
        now = self._now()
        before = await self._store.get_cycle(tenant_id, cycle_id) if cycle_id else None
        if cycle_id is not None and before is None:
            raise NotFoundError("statement cycle not found")
        cycle = StatementCycle(
            id=before.id if before else self._new_id(),
            tenant_id=tenant_id,
            name=cleaned,
            day_of_month=day_of_month,
            minimum_cents=minimum_cents,
            max_statements=max_statements,
            due_in_days=due_in_days,
            message=said,
            disclaimer=fine,
            active=active,
            created_at=before.created_at if before else now,
            updated_at=now,
            updated_by=by,
        )
        await self._store.save_cycle(cycle)
        return cycle

    # ---- runs ----------------------------------------------------------------------------

    async def _sheet(
        self, tenant_id: UUID, invoice: Invoice, detail: StatementDetail | None
    ) -> Sheet:
        sender, phone = (
            await self._mailing.sender(tenant_id)
            if self._mailing
            else (Addressee("Your provider"), "")
        )
        to = (
            await self._mailing.contact(tenant_id, invoice.contact_id) if self._mailing else None
        ) or Addressee("Patient")
        return document_sheet(
            title="Statement" if invoice.kind == "statement" else "Invoice",
            number=invoice.number,
            issued_on=invoice.issued_on,
            due_on=invoice.due_on,
            sender=sender,
            sender_phone=phone,
            to=to,
            lines=[
                PrintLine(line.service_from, line.description, line.amount_cents)
                for line in invoice.lines
            ],
            total_cents=invoice.total_cents,
            currency=invoice.currency,
            message=detail.message if detail else "",
            disclaimer=detail.disclaimer if detail else "",
            ages=detail.aging if detail else None,
            insurance_cents=detail.insurance_cents if detail else 0,
        )

    def _pdf(self, sheets: Sequence[Sheet], title: str) -> bytes:
        if self._printer is None:
            raise ValidationError("printing is not set up")
        pages = tuple(page for sheet in sheets for page in sheet.pages)
        return self._printer.pdf(Sheet(title, pages))

    async def prepare_run(
        self, tenant_id: UUID, by: UUID | None, cycle_id: UUID, *, by_module: str = ""
    ) -> RunView:
        """The cycle's statements for today: each patient owing at least the minimum (a
        credit on account applied first), with no active payment plan and not past the
        cycle's limit. Nothing is sent: a person sends the run. Prepared again the same
        day, the first run is given back."""
        cycle = await self._store.get_cycle(tenant_id, cycle_id)
        if cycle is None:
            raise NotFoundError("statement cycle not found")
        today = self.today()
        known = await self._store.run_on(tenant_id, cycle.id, today)
        if known is not None:
            return RunView(known, tuple(await self._store.details_of_run(tenant_id, known.id)))
        run = StatementRun(
            id=self._new_id(),
            tenant_id=tenant_id,
            cycle_id=cycle.id,
            run_on=today,
            status="prepared",
            created_at=self._now(),
            prepared_by=by,
            by_module=by_module,
        )
        await self._store.add_run(run)
        made = skipped = total = 0
        for contact_id, _owed in await self._store.patient_balances(tenant_id):
            if await self._has_plan(tenant_id, contact_id):
                skipped += 1
                continue
            await self._accounts.apply_credit(tenant_id, by, contact_id)
            owed = await self._statement_owed(tenant_id, contact_id)
            amount = sum(cents for _c, cents in owed)
            if amount <= 0 or amount < cycle.minimum_cents:
                skipped += 1
                continue
            sequence = await self._sequence(tenant_id, contact_id, cycle.id)
            if cycle.max_statements and sequence > cycle.max_statements:
                skipped += 1
                if self._work is not None and sequence == cycle.max_statements + 1:
                    await self._work.raise_item(
                        tenant_id,
                        kind=STATEMENT_LIMIT,
                        record_type=CONTACT_RECORD,
                        record_id=contact_id,
                        summary=(
                            f"A patient had {cycle.max_statements} statements in a row without"
                            " paying: decide on a payment plan, a write-off or collections."
                        ),
                        details={"cycle": cycle.name},
                    )
                continue
            invoice = await self._accounts.issue(
                tenant_id,
                by,
                contact_id=contact_id,
                kind="statement",
                due_in_days=cycle.due_in_days,
                charge_ids=[c for c, _cents in owed],
                keep_text=False,
            )
            ages = await self.aging(tenant_id, contact_id)
            detail = StatementDetail(
                invoice_id=invoice.id,
                tenant_id=tenant_id,
                contact_id=contact_id,
                aging=ages.patient,
                sequence=sequence,
                run_id=run.id,
                cycle_id=cycle.id,
                message=cycle.message,
                disclaimer=cycle.disclaimer,
                insurance_cents=ages.insurance.total_cents,
            )
            await self._store.add_detail(detail)
            if self._files is not None and self._printer is not None:
                document_id = await self._files.keep(
                    tenant_id,
                    by,
                    owner_type=CONTACT_RECORD,
                    owner_id=contact_id,
                    title=f"Statement {invoice.number}",
                    data=self._pdf([await self._sheet(tenant_id, invoice, detail)], invoice.number),
                    content_type="application/pdf",
                )
                await self._payments.save_invoice(replace(invoice, document_id=document_id))
            made += 1
            total += invoice.total_cents
        run = replace(run, statements=made, skipped=skipped, total_cents=total)
        await self._store.save_run(run)
        return RunView(run, tuple(await self._store.details_of_run(tenant_id, run.id)))

    async def _sequence(self, tenant_id: UUID, contact_id: UUID, cycle_id: UUID) -> int:
        """Which statement in a row this is: the cycle's statements since the patient last
        paid, plus this one."""
        paid = await self._store.last_patient_payment(tenant_id, contact_id)
        count = 0
        for detail in await self._store.last_details(tenant_id, contact_id, cycle_id):
            invoice = await self._payments.get_invoice(tenant_id, detail.invoice_id)
            if invoice is None or invoice.status == "void":
                continue
            if paid is not None and invoice.created_at <= paid:
                break
            count += 1
        return count + 1

    async def run(self, tenant_id: UUID, run_id: UUID) -> RunView:
        found = await self._store.lock_run(tenant_id, run_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("statement run not found")
        return RunView(found, tuple(await self._store.details_of_run(tenant_id, found.id)))

    async def runs(
        self, tenant_id: UUID, *, limit: int = 50, offset: int = 0
    ) -> tuple[builtins.list[StatementRun], int]:
        return await self._store.runs(
            tenant_id, limit=max(1, min(limit, MAX_PAGE)), offset=max(0, offset)
        )

    async def send_run(self, tenant_id: UUID, by: UUID, run_id: UUID) -> RunView:
        """A person sends a prepared run: each open statement is emailed through
        messaging; those that cannot be emailed go into the run's print file, and each
        print is kept in the history."""
        run = await self._store.lock_run(tenant_id, run_id)
        if run is None or run.tenant_id != tenant_id:
            raise NotFoundError("statement run not found")
        if run.status != "prepared":
            raise ConflictError("the run is already sent")
        details = await self._store.details_of_run(tenant_id, run.id)
        emailed = 0
        to_print: list[tuple[Invoice, StatementDetail]] = []
        for detail in details:
            invoice = await self._payments.get_invoice(tenant_id, detail.invoice_id)
            if invoice is None or invoice.status != "open":
                continue
            sent = await self._accounts.send_invoice(tenant_id, by, invoice.id)
            if sent.message_id is not None:
                emailed += 1
            else:
                to_print.append((sent, detail))
        document_id: UUID | None = None
        if to_print and self._files is not None and self._printer is not None:
            sheets = [await self._sheet(tenant_id, inv, det) for inv, det in to_print]
            document_id = await self._files.keep(
                tenant_id,
                by,
                owner_type=RUN_RECORD,
                owner_id=run.id,
                title=f"Statements to mail {run.run_on.isoformat()}",
                data=self._pdf(sheets, f"Statements {run.run_on.isoformat()}"),
                content_type="application/pdf",
            )
            for invoice, _detail in to_print:
                await self._store.add_print(
                    StatementPrint(
                        id=self._new_id(),
                        tenant_id=tenant_id,
                        invoice_id=invoice.id,
                        contact_id=invoice.contact_id,
                        printed_at=self._now(),
                        document_id=document_id,
                        printed_by=by,
                        run_id=run.id,
                    )
                )
        sent_run = replace(
            run,
            status="sent",
            sent_at=self._now(),
            sent_by=by,
            emailed=emailed,
            print_document_id=document_id,
        )
        await self._store.save_run(sent_run)
        return RunView(sent_run, tuple(details))

    async def run_due_cycles(self, tenant_id: UUID) -> int:
        """The job: each active cycle whose day it is gets its run prepared (once a day).
        Returns how many statements were prepared."""
        made = 0
        today = self.today()
        for cycle in await self._store.cycles(tenant_id):
            if cycle.active and cycle.day_of_month == today.day:
                if await self._store.run_on(tenant_id, cycle.id, today) is not None:
                    continue
                view = await self.prepare_run(tenant_id, None, cycle.id, by_module="billing")
                made += view.run.statements
        return made

    # ---- printed statements --------------------------------------------------------------

    async def print_statement(self, tenant_id: UUID, by: UUID, invoice_id: UUID) -> StatementPrint:
        """An invoice or statement printed for mailing, kept as a PDF document of the
        contact, with a line in the print history."""
        invoice = await self._payments.get_invoice(tenant_id, invoice_id)
        if invoice is None or invoice.tenant_id != tenant_id:
            raise NotFoundError("invoice not found")
        if invoice.status == "void":
            raise ConflictError("a void invoice is not printed")
        if self._files is None or self._printer is None:
            raise ValidationError("printing is not set up")
        detail = await self._store.detail(tenant_id, invoice.id)
        what = "Statement" if invoice.kind == "statement" else "Invoice"
        document_id = await self._files.keep(
            tenant_id,
            by,
            owner_type=CONTACT_RECORD,
            owner_id=invoice.contact_id,
            title=f"{what} {invoice.number} printed",
            data=self._pdf([await self._sheet(tenant_id, invoice, detail)], invoice.number),
            content_type="application/pdf",
        )
        printed = StatementPrint(
            id=self._new_id(),
            tenant_id=tenant_id,
            invoice_id=invoice.id,
            contact_id=invoice.contact_id,
            printed_at=self._now(),
            document_id=document_id,
            printed_by=by,
        )
        await self._store.add_print(printed)
        return printed

    async def prints(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int = 50, offset: int = 0
    ) -> tuple[builtins.list[StatementPrint], int]:
        return await self._store.prints(
            tenant_id,
            contact_id=contact_id,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def detail(self, tenant_id: UUID, invoice_id: UUID) -> StatementDetail | None:
        return await self._store.detail(tenant_id, invoice_id)

    # ---- facility invoices ---------------------------------------------------------------

    def _ledger_row(
        self,
        posting: UUID,
        kind: str,
        party: str,
        charge: Charge,
        amount: int,
        *,
        by: UUID | None,
        note: str,
    ) -> LedgerRow:
        return LedgerRow(
            id=self._new_id(),
            tenant_id=charge.tenant_id,
            posting_id=posting,
            at=self._now(),
            kind=kind,  # pyright: ignore[reportArgumentType]
            party=party,  # pyright: ignore[reportArgumentType]
            contact_id=charge.contact_id,
            charge_id=charge.id,
            amount_cents=amount,
            currency=charge.currency,
            by_user=by,
            note=note,
        )

    async def create_facility_invoice(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        facility_id: UUID,
        charge_ids: Sequence[UUID],
        due_in_days: int = 30,
        note: str = "",
    ) -> FacilityView:
        """Bill a facility for charges instead of the patient or payer: what the patient
        owes on each charge, or what insurance owes and no claim bills yet, moves to the
        facility."""
        if not charge_ids:
            raise ValidationError("choose at least one charge")
        if not 0 <= due_in_days <= 365:
            raise ValidationError("an invoice is due in 0 to 365 days")
        place = await self._mailing.facility(tenant_id, facility_id) if self._mailing else None
        if place is None:
            raise ValidationError("choose one of your facilities from the directory")
        charges = await self._claims.lock_charges(tenant_id, list(dict.fromkeys(charge_ids)))
        if len(charges) != len(set(charge_ids)):
            raise NotFoundError("charge not found")
        billed = {
            line.charge_id
            for _c, line in await self._claims.live_claims_of_charges(
                tenant_id, [c.id for c in charges]
            )
        }
        rows = await self._claims.rows(tenant_id, charge_ids=[c.id for c in charges])
        posting = self._new_id()
        moved: list[LedgerRow] = []
        lines: list[FacilityLine] = []
        text = f"billed to {place.name}"
        for number, charge in enumerate(charges, start=1):
            if charge.status == "void":
                raise ConflictError(f"the {charge.code} charge is void")
            mine = [r for r in rows if r.charge_id == charge.id]
            patient = balance(r for r in mine if r.party == "patient")
            unbilled = balance(r for r in mine if r.party == "insurance" and r.claim_id is None)
            if patient > 0:
                side, amount = "patient", patient
            elif unbilled > 0 and charge.id not in billed:
                side, amount = "insurance", unbilled
            else:
                raise ConflictError(
                    f"nothing on the {charge.code} charge can be billed to a facility: a claim"
                    " bills it or nothing is owed"
                )
            moved.append(
                self._ledger_row(posting, "to_facility", side, charge, -amount, by=by, note=text)
            )
            moved.append(
                self._ledger_row(
                    posting, "to_facility", "facility", charge, amount, by=by, note=text
                )
            )
            if side == "insurance":
                await self._claims.save_charge(replace(charge, status="billed"))
            lines.append(
                FacilityLine(
                    number=number,
                    charge_id=charge.id,
                    contact_id=charge.contact_id,
                    description=f"{charge.code} from {charge.service_from.isoformat()}",
                    amount_cents=amount,
                    from_party="patient" if side == "patient" else "insurance",
                )
            )
        await self._claims.add_rows(moved)
        today = self.today()
        invoice = FacilityInvoice(
            id=self._new_id(),
            tenant_id=tenant_id,
            number=await self._payments.next_number(tenant_id, FACILITY_SERIES),
            facility_id=facility_id,
            facility_name=place.name,
            issued_on=today,
            due_on=today + timedelta(days=due_in_days),
            status="open",
            created_at=self._now(),
            lines=tuple(lines),
            note=clean_note(note),
            by_user=by,
        )
        if self._files is not None and self._printer is not None and self._mailing is not None:
            sender, phone = await self._mailing.sender(tenant_id)
            sheet = document_sheet(
                title="Invoice",
                number=invoice.number,
                issued_on=invoice.issued_on,
                due_on=invoice.due_on,
                sender=sender,
                sender_phone=phone,
                to=place,
                lines=[PrintLine(None, x.description, x.amount_cents) for x in lines],
                total_cents=invoice.total_cents,
                currency=invoice.currency,
                message=invoice.note,
            )
            document_id = await self._files.keep(
                tenant_id,
                by,
                owner_type=FACILITY_RECORD,
                owner_id=invoice.id,
                title=f"Facility invoice {invoice.number}",
                data=self._pdf([sheet], invoice.number),
                content_type="application/pdf",
            )
            invoice = replace(invoice, document_id=document_id)
        await self._store.add_facility_invoice(invoice)
        return FacilityView(invoice, ())

    async def facility_invoice(self, tenant_id: UUID, invoice_id: UUID) -> FacilityView:
        found = await self._store.get_facility_invoice(tenant_id, invoice_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("facility invoice not found")
        return FacilityView(found, tuple(await self._store.facility_payments(tenant_id, found.id)))

    async def facility_invoices(
        self,
        tenant_id: UUID,
        *,
        facility_id: UUID | None = None,
        contact_id: UUID | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[FacilityInvoice], int]:
        """Facility invoices, filtered on the server: by facility, by a patient whose
        charges an invoice carries, and by status."""
        if status not in (None, "", "open", "paid", "void"):
            raise ValidationError("a facility invoice is open, paid or void")
        return await self._store.facility_invoices(
            tenant_id,
            facility_id=facility_id,
            contact_id=contact_id,
            status=status or None,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def record_facility_payment(
        self,
        tenant_id: UUID,
        by: UUID,
        invoice_id: UUID,
        *,
        amount_cents: int,
        reference: str,
        received_on: date,
    ) -> FacilityView:
        """What the facility paid, once per check or receipt number, applied line by line;
        the invoice is paid once nothing is left on it."""
        invoice = await self._store.lock_facility_invoice(tenant_id, invoice_id)
        if invoice is None or invoice.tenant_id != tenant_id:
            raise NotFoundError("facility invoice not found")
        if invoice.status != "open":
            raise ConflictError("only an open facility invoice takes a payment")
        ref = " ".join(reference.split())[:80]
        if not ref:
            raise ValidationError("give the check or receipt number")
        if any(
            p.reference == ref for p in await self._store.facility_payments(tenant_id, invoice.id)
        ):
            raise ConflictError("a payment with this number is recorded already")
        amount = clean_cents(amount_cents, "the payment", allow_zero=False)
        left_on = invoice.total_cents - invoice.paid_cents
        if amount > left_on:
            raise ValidationError("a facility pays no more than is left on the invoice")
        if received_on > self.today():
            raise ValidationError("the payment was received today or earlier")
        charges = {
            c.id: c
            for c in await self._claims.lock_charges(
                tenant_id, [x.charge_id for x in invoice.lines]
            )
        }
        posting = self._new_id()
        rows: list[LedgerRow] = []
        lines: list[FacilityLine] = []
        left = amount
        for line in invoice.lines:
            take = min(left, line.amount_cents - line.paid_cents)
            if take > 0:
                rows.append(
                    self._ledger_row(
                        posting,
                        "facility_payment",
                        "facility",
                        charges[line.charge_id],
                        -take,
                        by=by,
                        note=f"facility payment {ref}",
                    )
                )
                left -= take
                line = replace(line, paid_cents=line.paid_cents + take)
            lines.append(line)
        await self._claims.add_rows(rows)
        await self._store.add_facility_payment(
            FacilityPayment(
                id=self._new_id(),
                tenant_id=tenant_id,
                invoice_id=invoice.id,
                amount_cents=amount,
                reference=ref,
                received_on=received_on,
                created_at=self._now(),
                by_user=by,
            )
        )
        paid = replace(invoice, lines=tuple(lines))
        if paid.paid_cents >= paid.total_cents:
            paid = replace(paid, status="paid")
        await self._store.save_facility_invoice(paid)
        return await self.facility_invoice(tenant_id, invoice.id)

    async def void_facility_invoice(
        self, tenant_id: UUID, by: UUID, invoice_id: UUID, *, reason: str
    ) -> FacilityView:
        """What is still unpaid on each line goes back where it came from: the patient,
        or insurance not yet billed (the charge can be claimed again)."""
        text = clean_note(reason)
        if not text:
            raise ValidationError("say why the invoice is voided")
        invoice = await self._store.lock_facility_invoice(tenant_id, invoice_id)
        if invoice is None or invoice.tenant_id != tenant_id:
            raise NotFoundError("facility invoice not found")
        if invoice.status != "open":
            raise ConflictError("only an open facility invoice is voided")
        charges = {
            c.id: c
            for c in await self._claims.lock_charges(
                tenant_id, [x.charge_id for x in invoice.lines]
            )
        }
        posting = self._new_id()
        rows: list[LedgerRow] = []
        for line in invoice.lines:
            left = line.amount_cents - line.paid_cents
            charge = charges[line.charge_id]
            if left > 0:
                note = f"facility invoice {invoice.number} voided: {text}"
                rows.append(
                    self._ledger_row(
                        posting, "to_facility", "facility", charge, -left, by=by, note=note
                    )
                )
                rows.append(
                    self._ledger_row(
                        posting, "to_facility", line.from_party, charge, left, by=by, note=note
                    )
                )
            if line.from_party == "insurance" and charge.status == "billed":
                await self._claims.save_charge(replace(charge, status="open"))
        if rows:
            await self._claims.add_rows(rows)
        voided = replace(invoice, status="void", void_reason=text)
        await self._store.save_facility_invoice(voided)
        return await self.facility_invoice(tenant_id, invoice.id)

    # ---- balance reminders ---------------------------------------------------------------

    async def send_reminders(self, tenant_id: UUID) -> int:
        """The job: once a person turned reminders on, each open statement gets its
        reminder on the days chosen, while the patient still owes at least the minimum on
        it, has no active payment plan and no hold stops statements. Returns how many
        went."""
        if self._settings is None or self._reminders is None:
            return 0
        settings = await self._settings.work_settings(tenant_id)
        if settings is None or not settings.reminders_on or not settings.reminder_days:
            return 0
        today = self.today()
        sent = 0
        practice, phone = ("", "")
        if self._mailing is not None:
            sender, phone = await self._mailing.sender(tenant_id)
            practice = sender.name
        for invoice in await self._store.open_statements(tenant_id):
            done = [r.day for r in await self._store.reminders(tenant_id, invoice_id=invoice.id)]
            day = reminder_due(invoice.issued_on, today, settings.reminder_days, done)
            if day is None:
                continue
            if await self._has_plan(tenant_id, invoice.contact_id):
                continue
            owed_now = dict(await self._statement_owed(tenant_id, invoice.contact_id))
            owed = sum(owed_now.get(x.charge_id, 0) for x in invoice.lines if x.charge_id)
            if owed <= 0 or owed < settings.reminder_minimum_cents:
                continue
            status, message_id = await self._reminders.send(
                tenant_id,
                invoice.contact_id,
                invoice.id,
                reminder_text(
                    practice=practice,
                    number=invoice.number,
                    owed_cents=owed,
                    currency=invoice.currency,
                    phone=phone,
                ),
                key=f"billing:reminder:{invoice.id}:{day}",
            )
            kept: ReminderStatus = (
                "sent" if status == "sent" else "blocked" if status == "blocked" else "no_address"
            )
            await self._store.add_reminder(
                BalanceReminder(
                    id=self._new_id(),
                    tenant_id=tenant_id,
                    invoice_id=invoice.id,
                    contact_id=invoice.contact_id,
                    day=day,
                    status=kept,
                    sent_at=self._now(),
                    owed_cents=owed,
                    message_id=message_id,
                )
            )
            if kept == "sent":
                sent += 1
        return sent

    async def reminders(
        self, tenant_id: UUID, *, contact_id: UUID | None = None, invoice_id: UUID | None = None
    ) -> builtins.list[BalanceReminder]:
        return await self._store.reminders(tenant_id, contact_id=contact_id, invoice_id=invoice_id)
