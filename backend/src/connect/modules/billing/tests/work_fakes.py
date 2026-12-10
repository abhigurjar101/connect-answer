"""In-memory stand-ins for the working-claims and statement ports. All names, addresses and
numbers are invented."""

from __future__ import annotations

import builtins
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from uuid import UUID, uuid4

from connect.modules.billing.domain.claim_work import (
    BUCKET_STATUSES,
    BUCKETS,
    WORKED,
    Appeal,
    Assignment,
    Bucket,
    BucketCount,
    ClaimHold,
    ClaimNote,
    ClaimWorkDetails,
    HoldKind,
    NoteComment,
    WorkFilter,
    WorkRow,
    WorkSettings,
    WriteOffBatch,
    WriteOffCandidate,
)
from connect.modules.billing.domain.claims import Claim
from connect.modules.billing.domain.forms import ClaimFormFacts, ClaimPrint, Party, PayerForm
from connect.modules.billing.domain.payments import Invoice
from connect.modules.billing.domain.statements import (
    Addressee,
    BalanceReminder,
    FacilityInvoice,
    FacilityPayment,
    StatementCycle,
    StatementDetail,
    StatementPrint,
    StatementRun,
)
from connect.modules.billing.tests.fakes import MemoryClaimStore, MemoryPaymentStore
from connect.platform.common.errors import ConflictError

_PAYER_OWES = {"submitted", "accepted", "denied", "partly_paid", "appealed"}


@dataclass
class MemoryWorkStore:
    claims: MemoryClaimStore
    holds_by_id: dict[UUID, ClaimHold] = field(default_factory=dict[UUID, ClaimHold])
    notes_by_id: dict[UUID, ClaimNote] = field(default_factory=dict[UUID, ClaimNote])
    appeals_by_id: dict[UUID, Appeal] = field(default_factory=dict[UUID, Appeal])
    assignments: dict[UUID, Assignment] = field(default_factory=dict[UUID, Assignment])
    batches_by_id: dict[UUID, WriteOffBatch] = field(default_factory=dict[UUID, WriteOffBatch])
    prints_kept: list[ClaimPrint] = field(default_factory=list[ClaimPrint])
    forms: dict[str, PayerForm] = field(default_factory=dict[str, PayerForm])
    settings_kept: dict[UUID, WorkSettings] = field(default_factory=dict[UUID, WorkSettings])
    counters: dict[str, int] = field(default_factory=dict[str, int])
    details_kept: dict[UUID, ClaimWorkDetails] = field(default_factory=dict[UUID, ClaimWorkDetails])

    async def details(self, tenant_id: UUID, claim_id: UUID) -> ClaimWorkDetails | None:
        found = self.details_kept.get(claim_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_details(self, details: ClaimWorkDetails) -> None:
        self.details_kept[details.claim_id] = details

    async def add_hold(self, hold: ClaimHold) -> None:
        for other in self.holds_by_id.values():
            if other.claim_id == hold.claim_id and other.kind == hold.kind and other.active:
                raise ConflictError("the claim already has this hold")
        self.holds_by_id[hold.id] = hold

    async def save_hold(self, hold: ClaimHold) -> None:
        self.holds_by_id[hold.id] = hold

    async def get_hold(self, tenant_id: UUID, hold_id: UUID) -> ClaimHold | None:
        found = self.holds_by_id.get(hold_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def holds(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[ClaimHold]:
        found = [
            h
            for h in self.holds_by_id.values()
            if (h.tenant_id, h.claim_id) == (tenant_id, claim_id)
        ]
        return sorted(found, key=lambda h: h.placed_at, reverse=True)

    async def open_holds(
        self, tenant_id: UUID, *, kind: str | None = None
    ) -> builtins.list[ClaimHold]:
        return [
            h
            for h in self.holds_by_id.values()
            if h.tenant_id == tenant_id and h.active and (kind is None or h.kind == kind)
        ]

    async def add_note(self, note: ClaimNote) -> None:
        self.notes_by_id[note.id] = note

    async def save_note(self, note: ClaimNote) -> None:
        kept = self.notes_by_id[note.id]
        self.notes_by_id[note.id] = replace(
            kept,
            status=note.status,
            follow_up_on=note.follow_up_on,
            closed_at=note.closed_at,
            closed_by=note.closed_by,
        )

    async def get_note(self, tenant_id: UUID, note_id: UUID) -> ClaimNote | None:
        found = self.notes_by_id.get(note_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def notes(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[ClaimNote]:
        found = [
            n
            for n in self.notes_by_id.values()
            if (n.tenant_id, n.claim_id) == (tenant_id, claim_id)
        ]
        return sorted(found, key=lambda n: n.created_at, reverse=True)

    async def add_comment(self, tenant_id: UUID, comment: NoteComment) -> None:
        note = self.notes_by_id[comment.note_id]
        self.notes_by_id[note.id] = replace(note, comments=(*note.comments, comment))

    async def add_appeal(self, appeal: Appeal) -> None:
        self.appeals_by_id[appeal.id] = appeal

    async def save_appeal(self, appeal: Appeal) -> None:
        self.appeals_by_id[appeal.id] = appeal

    async def get_appeal(self, tenant_id: UUID, appeal_id: UUID) -> Appeal | None:
        found = self.appeals_by_id.get(appeal_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def appeals(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[Appeal]:
        return [
            a
            for a in self.appeals_by_id.values()
            if (a.tenant_id, a.claim_id) == (tenant_id, claim_id)
        ]

    async def assignment(self, tenant_id: UUID, claim_id: UUID) -> Assignment | None:
        found = self.assignments.get(claim_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def assign(self, assignment: Assignment) -> None:
        self.assignments[assignment.claim_id] = assignment

    async def unassign(self, tenant_id: UUID, claim_id: UUID) -> None:
        self.assignments.pop(claim_id, None)

    def _balance(self, claim_id: UUID) -> int:
        return sum(
            r.amount_cents
            for r in self.claims.ledger
            if r.claim_id == claim_id and r.party == "insurance"
        )

    def _row(self, claim: Claim) -> WorkRow:
        kinds: list[HoldKind] = [
            h.kind for h in self.holds_by_id.values() if h.claim_id == claim.id and h.active
        ]
        holds = tuple(sorted(kinds))
        follow = [
            n.follow_up_on
            for n in self.notes_by_id.values()
            if n.claim_id == claim.id and n.status == "open" and n.follow_up_on is not None
        ]
        kept = self.details_kept.get(claim.id)
        if kept is not None and kept.date_needed is not None:
            follow.append(kept.date_needed)
        due = [
            a.due_on
            for a in self.appeals_by_id.values()
            if a.claim_id == claim.id and a.status in ("open", "sent") and a.due_on is not None
        ]
        assigned = self.assignments.get(claim.id)
        return WorkRow(
            claim_id=claim.id,
            number=claim.number,
            contact_id=claim.contact_id,
            payer_id=claim.payer_id,
            status=claim.status,
            total_cents=claim.total_cents,
            balance_cents=self._balance(claim.id),
            currency=claim.currency,
            status_changed_at=claim.status_changed_at or claim.created_at,
            assigned_to=assigned.assigned_to if assigned else None,
            holds=holds,
            follow_up_on=min(follow) if follow else None,
            appeal_due_on=min(due) if due else None,
            order_id=claim.order_id,
            policy_id=claim.policy_id,
            billing_branch_id=claim.billing_branch_id,
            level=claim.level,
        )

    @staticmethod
    def _in(bucket: Bucket, row: WorkRow, today: date) -> bool:
        if bucket == "held":
            return bool(row.holds)
        if bucket == "follow_up":
            return row.follow_up_on is not None and row.follow_up_on <= today
        if bucket == "unassigned":
            return row.assigned_to is None
        return row.status in BUCKET_STATUSES[bucket]

    def _worked(self, tenant_id: UUID) -> list[WorkRow]:
        return [
            self._row(c)
            for c in self.claims.claims_by_id.values()
            if c.tenant_id == tenant_id and c.status in WORKED
        ]

    async def work_rows(
        self, tenant_id: UUID, where: WorkFilter, *, today: date, limit: int, offset: int
    ) -> tuple[builtins.list[WorkRow], int]:
        rows = self._worked(tenant_id)
        if where.bucket is not None:
            bucket = where.bucket
            rows = [r for r in rows if self._in(bucket, r, today)]
        if where.assigned_to is not None:
            rows = [r for r in rows if r.assigned_to == where.assigned_to]
        if where.unassigned:
            rows = [r for r in rows if r.assigned_to is None]
        if where.payer_id:
            rows = [r for r in rows if r.payer_id == where.payer_id]
        if where.contact_id is not None:
            rows = [r for r in rows if r.contact_id == where.contact_id]
        if where.lop:
            lop = {k for k, d in self.details_kept.items() if d.lop}
            rows = [r for r in rows if r.claim_id in lop]
        if where.older_than_days > 0:
            rows = [
                r
                for r in rows
                if r.status_changed_at is not None
                and (today - r.status_changed_at.date()).days >= where.older_than_days
            ]
        rows.sort(key=lambda r: (r.status_changed_at or datetime.min, r.number))
        return rows[offset : offset + limit], len(rows)

    async def buckets(
        self, tenant_id: UUID, *, today: date, assigned_to: UUID | None
    ) -> builtins.list[BucketCount]:
        rows = self._worked(tenant_id)
        if assigned_to is not None:
            rows = [r for r in rows if r.assigned_to == assigned_to]
        return [
            BucketCount(
                bucket,
                sum(1 for r in rows if self._in(bucket, r, today)),
                sum(r.balance_cents for r in rows if self._in(bucket, r, today)),
            )
            for bucket in BUCKETS
        ]

    async def write_off_candidates(
        self, tenant_id: UUID, *, max_cents: int, older_than: date, today: date, limit: int
    ) -> builtins.list[WriteOffCandidate]:
        waiting = {
            (i.claim_id, i.charge_id)
            for b in self.batches_by_id.values()
            if b.status == "proposed"
            for i in b.items
        }
        found: list[WriteOffCandidate] = []
        for claim in self.claims.claims_by_id.values():
            day = (claim.status_changed_at or claim.created_at).date()
            owed = self._balance(claim.id)
            if (
                claim.tenant_id == tenant_id
                and claim.status in _PAYER_OWES
                and 0 < owed <= max_cents
                and day <= older_than
                and (claim.id, None) not in waiting
            ):
                found.append(
                    WriteOffCandidate(
                        contact_id=claim.contact_id,
                        owed_cents=owed,
                        age_days=(today - day).days,
                        claim_id=claim.id,
                        claim_number=claim.number,
                        payer_id=claim.payer_id,
                        status=claim.status,
                    )
                )
        for charge in self.claims.charges_by_id.values():
            owed = sum(
                r.amount_cents
                for r in self.claims.ledger
                if r.charge_id == charge.id and r.party == "patient"
            )
            if (
                charge.tenant_id == tenant_id
                and charge.status != "void"
                and 0 < owed <= max_cents
                and charge.service_from <= older_than
                and (None, charge.id) not in waiting
            ):
                found.append(
                    WriteOffCandidate(
                        contact_id=charge.contact_id,
                        owed_cents=owed,
                        age_days=(today - charge.service_from).days,
                        charge_id=charge.id,
                        code=charge.code,
                        status=charge.status,
                    )
                )
        return found[:limit]

    async def add_batch(self, batch: WriteOffBatch) -> None:
        self.batches_by_id[batch.id] = batch

    async def save_batch(self, batch: WriteOffBatch) -> None:
        if batch.decided_by is not None and batch.decided_by == batch.proposed_by:
            raise ConflictError("two people")
        self.batches_by_id[batch.id] = batch

    async def lock_batch(self, tenant_id: UUID, batch_id: UUID) -> WriteOffBatch | None:
        found = self.batches_by_id.get(batch_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def batches(
        self, tenant_id: UUID, *, status: str | None, limit: int, offset: int
    ) -> tuple[builtins.list[WriteOffBatch], int]:
        found = [
            b
            for b in self.batches_by_id.values()
            if b.tenant_id == tenant_id and (status is None or b.status == status)
        ]
        found.sort(key=lambda b: b.proposed_at, reverse=True)
        return found[offset : offset + limit], len(found)

    async def next_number(self, tenant_id: UUID, series: str) -> str:
        self.counters[series] = self.counters.get(series, 0) + 1
        return f"{series}-{self.counters[series]:06d}"

    async def add_print(self, printed: ClaimPrint) -> None:
        self.prints_kept.append(printed)

    async def prints(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[ClaimPrint]:
        found = [p for p in self.prints_kept if (p.tenant_id, p.claim_id) == (tenant_id, claim_id)]
        return sorted(found, key=lambda p: p.number, reverse=True)

    async def payer_forms(self, tenant_id: UUID) -> builtins.list[PayerForm]:
        return [f for f in self.forms.values() if f.tenant_id == tenant_id]

    async def payer_form(self, tenant_id: UUID, payer_id: str) -> PayerForm | None:
        found = self.forms.get(payer_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_payer_form(self, form: PayerForm) -> None:
        self.forms[form.payer_id] = form

    async def remove_payer_form(self, tenant_id: UUID, payer_id: str) -> None:
        self.forms.pop(payer_id, None)

    async def work_settings(self, tenant_id: UUID) -> WorkSettings | None:
        return self.settings_kept.get(tenant_id)

    async def save_work_settings(self, settings: WorkSettings) -> None:
        self.settings_kept[settings.tenant_id] = settings


@dataclass
class MemoryStatementStore:
    claims: MemoryClaimStore
    payments: MemoryPaymentStore
    cycles_by_id: dict[UUID, StatementCycle] = field(default_factory=dict[UUID, StatementCycle])
    runs_by_id: dict[UUID, StatementRun] = field(default_factory=dict[UUID, StatementRun])
    details_by_id: dict[UUID, StatementDetail] = field(default_factory=dict[UUID, StatementDetail])
    prints_kept: list[StatementPrint] = field(default_factory=list[StatementPrint])
    facility_by_id: dict[UUID, FacilityInvoice] = field(default_factory=dict[UUID, FacilityInvoice])
    facility_paid: list[FacilityPayment] = field(default_factory=list[FacilityPayment])
    reminders_kept: list[BalanceReminder] = field(default_factory=list[BalanceReminder])

    async def cycles(self, tenant_id: UUID) -> builtins.list[StatementCycle]:
        return [c for c in self.cycles_by_id.values() if c.tenant_id == tenant_id]

    async def get_cycle(self, tenant_id: UUID, cycle_id: UUID) -> StatementCycle | None:
        found = self.cycles_by_id.get(cycle_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_cycle(self, cycle: StatementCycle) -> None:
        self.cycles_by_id[cycle.id] = cycle

    async def add_run(self, run: StatementRun) -> None:
        if any(
            (r.cycle_id, r.run_on) == (run.cycle_id, run.run_on) for r in self.runs_by_id.values()
        ):
            raise ConflictError("once a day")
        self.runs_by_id[run.id] = run

    async def run_on(self, tenant_id: UUID, cycle_id: UUID, day: date) -> StatementRun | None:
        for run in self.runs_by_id.values():
            if (run.tenant_id, run.cycle_id, run.run_on) == (tenant_id, cycle_id, day):
                return run
        return None

    async def lock_run(self, tenant_id: UUID, run_id: UUID) -> StatementRun | None:
        found = self.runs_by_id.get(run_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_run(self, run: StatementRun) -> None:
        self.runs_by_id[run.id] = run

    async def runs(
        self, tenant_id: UUID, *, limit: int, offset: int
    ) -> tuple[builtins.list[StatementRun], int]:
        found = sorted(
            (r for r in self.runs_by_id.values() if r.tenant_id == tenant_id),
            key=lambda r: r.run_on,
            reverse=True,
        )
        return found[offset : offset + limit], len(found)

    async def add_detail(self, detail: StatementDetail) -> None:
        self.details_by_id[detail.invoice_id] = detail

    async def detail(self, tenant_id: UUID, invoice_id: UUID) -> StatementDetail | None:
        found = self.details_by_id.get(invoice_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def details_of_run(self, tenant_id: UUID, run_id: UUID) -> builtins.list[StatementDetail]:
        return [d for d in self.details_by_id.values() if d.run_id == run_id]

    async def last_details(
        self, tenant_id: UUID, contact_id: UUID, cycle_id: UUID
    ) -> builtins.list[StatementDetail]:
        found = [
            d
            for d in self.details_by_id.values()
            if (d.tenant_id, d.contact_id, d.cycle_id) == (tenant_id, contact_id, cycle_id)
        ]

        def made(d: StatementDetail) -> datetime:
            invoice = self.payments.invoices_by_id.get(d.invoice_id)
            return invoice.created_at if invoice else datetime.min

        return sorted(found, key=made, reverse=True)

    async def add_print(self, printed: StatementPrint) -> None:
        self.prints_kept.append(printed)

    async def prints(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int, offset: int
    ) -> tuple[builtins.list[StatementPrint], int]:
        found = [
            p
            for p in reversed(self.prints_kept)
            if p.tenant_id == tenant_id and (contact_id is None or p.contact_id == contact_id)
        ]
        return found[offset : offset + limit], len(found)

    async def patient_balances(self, tenant_id: UUID) -> builtins.list[tuple[UUID, int]]:
        owed: dict[UUID, int] = {}
        for row in self.claims.ledger:
            if row.tenant_id == tenant_id and row.party == "patient":
                owed[row.contact_id] = owed.get(row.contact_id, 0) + row.amount_cents
        return [(c, cents) for c, cents in owed.items() if cents > 0]

    async def last_patient_payment(self, tenant_id: UUID, contact_id: UUID) -> datetime | None:
        found = [
            r.at
            for r in self.claims.ledger
            if r.tenant_id == tenant_id
            and r.contact_id == contact_id
            and r.kind in ("patient_payment", "facility_payment")
        ]
        return max(found) if found else None

    async def open_statements(self, tenant_id: UUID) -> builtins.list[Invoice]:
        found = [
            i
            for i in self.payments.invoices_by_id.values()
            if i.tenant_id == tenant_id and i.kind == "statement" and i.status == "open"
        ]
        return sorted(found, key=lambda i: (i.issued_on, i.number))

    async def add_facility_invoice(self, invoice: FacilityInvoice) -> None:
        self.facility_by_id[invoice.id] = invoice

    async def lock_facility_invoice(
        self, tenant_id: UUID, invoice_id: UUID
    ) -> FacilityInvoice | None:
        return await self.get_facility_invoice(tenant_id, invoice_id)

    async def get_facility_invoice(
        self, tenant_id: UUID, invoice_id: UUID
    ) -> FacilityInvoice | None:
        found = self.facility_by_id.get(invoice_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_facility_invoice(self, invoice: FacilityInvoice) -> None:
        self.facility_by_id[invoice.id] = invoice

    async def facility_invoices(
        self,
        tenant_id: UUID,
        *,
        facility_id: UUID | None,
        limit: int,
        offset: int,
        contact_id: UUID | None = None,
        status: str | None = None,
    ) -> tuple[builtins.list[FacilityInvoice], int]:
        found = [
            i
            for i in self.facility_by_id.values()
            if i.tenant_id == tenant_id
            and (facility_id is None or i.facility_id == facility_id)
            and (not status or i.status == status)
            and (contact_id is None or any(x.contact_id == contact_id for x in i.lines))
        ]
        return found[offset : offset + limit], len(found)

    async def add_facility_payment(self, payment: FacilityPayment) -> None:
        if any(
            (p.invoice_id, p.reference) == (payment.invoice_id, payment.reference)
            for p in self.facility_paid
        ):
            raise ConflictError("this payment is already recorded")
        self.facility_paid.append(payment)

    async def facility_payments(
        self, tenant_id: UUID, invoice_id: UUID
    ) -> builtins.list[FacilityPayment]:
        return [p for p in self.facility_paid if p.invoice_id == invoice_id]

    async def add_reminder(self, reminder: BalanceReminder) -> None:
        self.reminders_kept.append(reminder)

    async def reminders(
        self,
        tenant_id: UUID,
        *,
        invoice_id: UUID | None = None,
        contact_id: UUID | None = None,
        limit: int = 200,
    ) -> builtins.list[BalanceReminder]:
        found = [
            r
            for r in reversed(self.reminders_kept)
            if r.tenant_id == tenant_id
            and (invoice_id is None or r.invoice_id == invoice_id)
            and (contact_id is None or r.contact_id == contact_id)
        ]
        return found[:limit]


@dataclass
class KeptDocuments:
    kept: list[tuple[str, UUID, str, bytes]] = field(
        default_factory=list[tuple[str, UUID, str, bytes]]
    )

    async def keep(
        self,
        tenant_id: UUID,
        by: UUID | None,
        *,
        owner_type: str,
        owner_id: UUID,
        title: str,
        data: bytes,
        content_type: str,
    ) -> UUID:
        self.kept.append((owner_type, owner_id, title, data))
        return uuid4()


@dataclass
class KnownFormFacts:
    found: ClaimFormFacts = field(
        default_factory=lambda: ClaimFormFacts(
            patient=Party("EXAMPLE, PAT", "1 Sample Lane", "", "Testville", "ST", "00000"),
            insured=Party("EXAMPLE, PAT"),
            payer=Party("Example Health Plan", "PO Box 0", "", "Nowhere", "ST", "00000"),
            billing=Party("Main office", "2 Demo Road", "", "Testville", "ST", "00000"),
            member_id="M000001",
            tax_id="00-0000000",
        )
    )

    async def facts(self, tenant_id: UUID, claim: Claim) -> ClaimFormFacts:
        return self.found


@dataclass
class KnownPayers:
    days: int = 90

    async def appeal_days(self, tenant_id: UUID, payer_id: str) -> int:
        return self.days


@dataclass
class KnownMembers:
    members: set[UUID] = field(default_factory=set[UUID])

    async def is_member(self, tenant_id: UUID, user_id: UUID) -> bool:
        return user_id in self.members


@dataclass
class KnownMailing:
    async def contact(self, tenant_id: UUID, contact_id: UUID) -> Addressee | None:
        return Addressee("Pat Example", "1 Sample Lane", "", "Testville", "ST", "00000")

    async def sender(self, tenant_id: UUID) -> tuple[Addressee, str]:
        return Addressee("Example Medical Supply", "2 Demo Road", "", "Testville", "ST", "00000"), (
            "555-0100"
        )

    async def facility(self, tenant_id: UUID, facility_id: UUID) -> Addressee | None:
        return Addressee("Example Care Home", "3 Model Street", "", "Testville", "ST", "00000")


@dataclass
class SentReminders:
    sent: list[tuple[UUID, str]] = field(default_factory=list[tuple[UUID, str]])
    status: str = "sent"

    async def send(
        self, tenant_id: UUID, contact_id: UUID, invoice_id: UUID, text: str, *, key: str
    ) -> tuple[str, UUID | None]:
        self.sent.append((invoice_id, text))
        return self.status, uuid4() if self.status != "no_address" else None
