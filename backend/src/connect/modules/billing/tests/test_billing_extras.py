"""Billing extras without a database: fees (cancellation, late, penalty, waived), code
lists, EOBs read into a draft a person posts, receipt files, clinical answers, and custom
check wording. Every value is synthetic."""

# pyright: reportPrivateUsage=false
from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import pytest

from connect.modules.billing.application.claims import ClaimService
from connect.modules.billing.application.extras import BillingExtrasService, OverdueInvoice
from connect.modules.billing.application.pricing import PricingService
from connect.modules.billing.domain.claims import Claim, ClaimLine
from connect.modules.billing.domain.extras import (
    AdjustmentCode,
    CancellationFee,
    ClinicalFields,
    CodeKind,
    EobAdjustment,
    EobDraft,
    EobFile,
    EobLine,
    EobStatus,
    Fee,
    FeeKind,
    FeeRules,
    FeeStatus,
    Paperwork,
    ReceiptFile,
    ReceiptRecord,
    SummaryBucket,
    clean_clinical,
    clean_fee_rules,
    eob_problems,
    late_fee_amount,
    late_fees_due,
    read_code_list,
    split_adjustment,
)
from connect.modules.billing.domain.orders import BillingOrder
from connect.modules.billing.domain.scrub import (
    REGISTRY,
    ScrubFacts,
    clean_check_wording,
    scrub,
)
from connect.modules.billing.infrastructure.eob_reader import line_of
from connect.modules.billing.tests.fakes import (
    NOW,
    TENANT,
    USER,
    KnownCoverage,
    KnownOrders,
    MemoryClaimStore,
    MemoryPricingStore,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

CONTACT = uuid4()
TODAY = NOW.date()


@dataclass
class MemoryExtrasStore:
    rules: dict[UUID, FeeRules] = field(default_factory=dict[UUID, FeeRules])
    fee_rows: dict[UUID, Fee] = field(default_factory=dict[UUID, Fee])
    code_rows: dict[tuple[str, str], AdjustmentCode] = field(
        default_factory=dict[tuple[str, str], AdjustmentCode]
    )
    eob_rows: dict[UUID, tuple[EobFile, bytes]] = field(
        default_factory=dict[UUID, tuple[EobFile, bytes]]
    )
    receipt_rows: dict[UUID, tuple[ReceiptFile, bytes]] = field(
        default_factory=dict[UUID, tuple[ReceiptFile, bytes]]
    )
    clinical_rows: dict[UUID, ClinicalFields] = field(default_factory=dict[UUID, ClinicalFields])
    overdue: list[OverdueInvoice] = field(default_factory=list[OverdueInvoice])
    records: set[UUID] = field(default_factory=set[UUID])
    claims: MemoryClaimStore | None = None

    async def fee_rules(self, tenant_id: UUID) -> FeeRules | None:
        return self.rules.get(tenant_id)

    async def save_fee_rules(self, rules: FeeRules) -> None:
        self.rules[rules.tenant_id] = rules

    async def add_fee(self, fee: Fee) -> bool:
        if any((f.kind, f.key) == (fee.kind, fee.key) for f in self.fee_rows.values()):
            return False
        self.fee_rows[fee.id] = fee
        return True

    async def lock_fee(self, tenant_id: UUID, fee_id: UUID) -> Fee | None:
        return self.fee_rows.get(fee_id)

    async def save_fee(self, fee: Fee) -> None:
        self.fee_rows[fee.id] = fee

    async def fees(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID | None,
        kind: FeeKind | None,
        status: FeeStatus | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Fee], int]:
        found = [
            f
            for f in self.fee_rows.values()
            if (contact_id is None or f.contact_id == contact_id)
            and (kind is None or f.kind == kind)
            and (status is None or f.status == status)
        ]
        return found[offset : offset + limit], len(found)

    async def overdue_invoices(
        self, tenant_id: UUID, *, due_before: date, limit: int
    ) -> builtins.list[OverdueInvoice]:
        return [i for i in self.overdue if i.due_on <= due_before][:limit]

    async def patient_balance(self, tenant_id: UUID, charge_ids: Sequence[UUID]) -> int:
        assert self.claims is not None
        return sum(
            r.amount_cents
            for r in self.claims.ledger
            if r.party == "patient" and r.charge_id in set(charge_ids)
        )

    async def codes(
        self, tenant_id: UUID, *, kind: CodeKind, text: str, limit: int, offset: int
    ) -> tuple[builtins.list[AdjustmentCode], int]:
        found = [c for (k, _c), c in self.code_rows.items() if k == kind]
        return found[offset : offset + limit], len(found)

    async def codes_named(
        self, tenant_id: UUID, kind: CodeKind, codes: Sequence[str]
    ) -> dict[str, AdjustmentCode]:
        return {c: self.code_rows[(kind, c)] for c in codes if (kind, c) in self.code_rows}

    async def save_codes(self, codes: Sequence[AdjustmentCode]) -> tuple[int, int]:
        added = sum((c.kind, c.code) not in self.code_rows for c in codes)
        for code in codes:
            self.code_rows[(code.kind, code.code)] = code
        return added, len(codes) - added

    async def add_eob(self, file: EobFile, data: bytes) -> None:
        self.eob_rows[file.id] = (file, data)

    async def eob(self, tenant_id: UUID, file_id: UUID) -> EobFile | None:
        found = self.eob_rows.get(file_id)
        return found[0] if found else None

    async def save_eob(self, file: EobFile) -> None:
        self.eob_rows[file.id] = (file, self.eob_rows[file.id][1])

    async def eobs(
        self, tenant_id: UUID, *, status: EobStatus | None, limit: int, offset: int
    ) -> tuple[builtins.list[EobFile], int]:
        found = [f for f, _d in self.eob_rows.values() if status is None or f.status == status]
        return found, len(found)

    async def eob_content(self, tenant_id: UUID, file_id: UUID) -> bytes | None:
        found = self.eob_rows.get(file_id)
        return found[1] if found else None

    async def record_exists(self, tenant_id: UUID, kind: ReceiptRecord, record_id: UUID) -> bool:
        return record_id in self.records

    async def add_receipt(self, file: ReceiptFile, data: bytes) -> None:
        self.receipt_rows[file.id] = (file, data)

    async def receipt(self, tenant_id: UUID, file_id: UUID) -> ReceiptFile | None:
        found = self.receipt_rows.get(file_id)
        return found[0] if found else None

    async def save_receipt(self, file: ReceiptFile) -> None:
        self.receipt_rows[file.id] = (file, self.receipt_rows[file.id][1])

    async def receipts(
        self, tenant_id: UUID, kind: ReceiptRecord, record_id: UUID
    ) -> builtins.list[ReceiptFile]:
        return [
            f
            for f, _d in self.receipt_rows.values()
            if f.record_kind == kind and f.record_id == record_id
        ]

    async def receipt_content(self, tenant_id: UUID, file_id: UUID) -> bytes | None:
        found = self.receipt_rows.get(file_id)
        return found[1] if found else None

    async def clinical(self, tenant_id: UUID, claim_id: UUID) -> ClinicalFields | None:
        return self.clinical_rows.get(claim_id)

    async def save_clinical(self, fields: ClinicalFields) -> None:
        self.clinical_rows[fields.claim_id] = fields

    async def summary(self, tenant_id: UUID, today: date) -> builtins.list[SummaryBucket]:
        return [SummaryBucket("fees", "Fees", "Patients", len(self.fee_rows), 0)]


class ReadsOneDraft:
    def __init__(self, draft: EobDraft) -> None:
        self.draft = draft

    def count(self, data: bytes, content_type: str) -> int:
        return 1

    def read(self, *, data: bytes, content_type: str) -> EobDraft:
        return self.draft


@dataclass
class PostedRemittance:
    id: UUID
    status: str = "posted"
    total_cents: int = 0


@dataclass
class PostedView:
    remittance: PostedRemittance


class RecordsPostings:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def post_manual(self, tenant_id: UUID, by: UUID, **values: Any) -> PostedView:
        self.calls.append(values)
        return PostedView(PostedRemittance(uuid4()))


class Rig:
    def __init__(self, *, reader: ReadsOneDraft | None = None) -> None:
        self.clock = NOW
        self.claim_store = MemoryClaimStore()
        self.claims = ClaimService(
            self.claim_store,
            PricingService(MemoryPricingStore(), orders=KnownOrders(), coverage=KnownCoverage()),
            now=lambda: self.clock,
        )
        self.store = MemoryExtrasStore(claims=self.claim_store)
        self.postings = RecordsPostings()
        self.service = BillingExtrasService(
            cast(Any, self.store),
            self.claims,
            self.claim_store,
            remittances=cast(Any, self.postings),
            reader=reader,
            now=lambda: self.clock,
        )

    def order(self, order_type: str = "Rental") -> BillingOrder:
        return BillingOrder(
            id=uuid4(),
            tenant_id=TENANT,
            contact_id=CONTACT,
            number="ORD-9",
            status="cancelled",
            items=(),
            order_type=order_type,
        )

    def claim(self) -> tuple[Claim, ClaimLine]:
        claim = Claim(
            id=uuid4(),
            tenant_id=TENANT,
            number="CLM-77",
            contact_id=CONTACT,
            order_id=uuid4(),
            status="submitted",
            created_at=NOW,
            updated_at=NOW,
        )
        line = ClaimLine(
            id=uuid4(),
            claim_id=claim.id,
            number=1,
            charge_id=uuid4(),
            code="E0601",
            units=1,
            service_from=date(2026, 11, 1),
            service_to=date(2026, 11, 1),
            amount_cents=9000,
        )
        self.claim_store.claims_by_id[claim.id] = claim
        self.claim_store.lines_by_id[line.id] = line
        return claim, line


# ---- fees ----------------------------------------------------------------------------


def test_fee_rules_are_off_until_set_and_checked() -> None:
    rules = FeeRules(tenant_id=TENANT)
    assert late_fee_amount(rules, 10_000) == 0
    assert late_fees_due(rules, TODAY - timedelta(days=400), TODAY) == 0
    on = clean_fee_rules(
        replace(
            rules,
            late_enabled=True,
            late_basis="percent",
            late_percent=150,
            late_repeat_days=30,
            late_max_count=3,
        )
    )
    assert late_fee_amount(on, 10_000) == 150
    assert late_fee_amount(on, 50) == 0
    due = TODAY - timedelta(days=30)
    assert late_fees_due(on, due, TODAY) == 1
    assert late_fees_due(on, due - timedelta(days=65), TODAY) == 3
    with pytest.raises(ValidationError):
        clean_fee_rules(replace(rules, late_enabled=True, late_amount_cents=0))
    with pytest.raises(ValidationError):
        clean_fee_rules(
            replace(
                rules,
                cancellation=(
                    CancellationFee("Rental", "CXL", 2500),
                    CancellationFee("rental", "CXL", 2500),
                ),
            )
        )


async def test_a_cancelled_order_is_charged_its_types_fee_once() -> None:
    rig = Rig()
    order = rig.order()
    assert await rig.service.order_cancelled(order) is None
    await rig.service.save_fee_rules(
        TENANT, USER, FeeRules(TENANT, cancellation=(CancellationFee("Rental", "cxl", 2500),))
    )
    fee = await rig.service.order_cancelled(order)
    assert fee is not None and fee.amount_cents == 2500 and fee.code == "CXL"
    assert await rig.service.order_cancelled(order) is None
    charge = rig.claim_store.charges_by_id[fee.charge_id]
    assert charge.party == "patient" and charge.order_id == order.id
    assert sum(r.amount_cents for r in rig.claim_store.ledger) == 2500
    assert await rig.service.order_cancelled(rig.order("Purchase")) is None


async def test_a_penalty_takes_a_percent_of_what_is_owed_and_is_waived_with_a_reason() -> None:
    rig = Rig()
    await rig.service.save_fee_rules(
        TENANT, USER, FeeRules(TENANT, cancellation=(CancellationFee("Rental", "CXL", 10000),))
    )
    order = rig.order()
    first = await rig.service.order_cancelled(order)
    assert first is not None
    penalty = await rig.service.add_penalty(
        TENANT,
        USER,
        contact_id=CONTACT,
        order_id=order.id,
        basis="percent",
        amount_cents=0,
        percent=1000,
        reason="Returned check",
    )
    assert penalty.amount_cents == 1000 and penalty.code == "PENALTY"
    with pytest.raises(ValidationError):
        await rig.service.waive(TENANT, USER, penalty.id, " ")
    waived = await rig.service.waive(TENANT, USER, penalty.id, "Courtesy")
    assert waived.status == "waived" and waived.waive_reason == "Courtesy"
    assert rig.claim_store.charges_by_id[penalty.charge_id].status == "void"
    with pytest.raises(ConflictError):
        await rig.service.waive(TENANT, USER, penalty.id, "Again")
    with pytest.raises(NotFoundError):
        await rig.service.add_penalty(
            TENANT,
            USER,
            contact_id=uuid4(),
            order_id=order.id,
            basis="flat",
            amount_cents=500,
            percent=0,
            reason="x",
        )


async def test_late_fees_are_raised_once_per_period_on_overdue_invoices() -> None:
    rig = Rig()
    await rig.service.save_fee_rules(
        TENANT, USER, FeeRules(TENANT, cancellation=(CancellationFee("Rental", "CXL", 4000),))
    )
    order = rig.order()
    fee = await rig.service.order_cancelled(order)
    assert fee is not None
    invoice = OverdueInvoice(
        uuid4(), CONTACT, "INV-1", TODAY - timedelta(days=40), order.id, (fee.charge_id,)
    )
    rig.store.overdue.append(invoice)
    assert await rig.service.raise_late_fees(TENANT) == 0
    rules = await rig.service.fee_rules(TENANT)
    await rig.service.save_fee_rules(
        TENANT, USER, replace(rules, late_enabled=True, late_amount_cents=500)
    )
    assert await rig.service.raise_late_fees(TENANT) == 1
    assert await rig.service.raise_late_fees(TENANT) == 0
    late, total = await rig.service.fees(TENANT, kind="late")
    assert total == 1 and late[0].invoice_id == invoice.invoice_id and late[0].by_module


# ---- code lists ------------------------------------------------------------------------


def test_a_code_list_is_read_whole_or_refused() -> None:
    good = read_code_list(
        "Code,Description,Start,Stop\n45,Charge exceeds fee schedule,01/01/1995,\n"
        "1,Deductible amount,1995-01-01,\n"
    )
    assert not good.problems and [r.code for r in good.rows] == ["45", "1"]
    bad = read_code_list("code,description\n45,ok\n45,twice\n,missing\n")
    assert len(bad.problems) == 2 and "row 3" in bad.problems[0]
    assert read_code_list("name,other\nx,y\n").problems
    assert split_adjustment("CO-45") == ("CO", "45")
    assert split_adjustment("PR1") == ("PR", "1")
    assert split_adjustment("N130") == ("", "N130")


async def test_codes_load_only_when_clean_and_describe_remittance_codes() -> None:
    rig = Rig()
    refused = await rig.service.load_codes(TENANT, USER, "carc", "code,description\n45,\n")
    assert refused.problems and not rig.store.code_rows
    loaded = await rig.service.load_codes(
        TENANT, USER, "carc", "code,description\n45,Charge exceeds fee schedule\n"
    )
    assert (loaded.added, loaded.changed) == (1, 0)
    again = await rig.service.load_codes(
        TENANT, USER, "carc", "code,description\n45,Charge exceeds the fee schedule\n"
    )
    assert (again.added, again.changed) == (0, 1)
    await rig.service.load_codes(TENANT, USER, "rarc", "code\tdescription\nN130\tSee plan\n")
    await rig.service.save_code(TENANT, USER, "posting", "adj1", "Small balance")
    words = await rig.service.describe(TENANT, ["CO-45", "N130", "OA-999", "ZZ9"])
    assert words["CO-45"] == "Contractual obligation: Charge exceeds the fee schedule"
    assert words["N130"] == "See plan"
    assert words["OA-999"] == "Other adjustment"
    assert "ZZ9" not in words
    assert ("posting", "ADJ1") in rig.store.code_rows


# ---- EOBs ------------------------------------------------------------------------------


def test_an_eob_line_is_read_from_the_readers_words() -> None:
    line = line_of("CLM-77 ; e0601 ; 11/01/2026 ; 90.00 ; 60.00 ; CO-45 20.00, PR-1 10.00")
    assert line is not None
    assert (line.code, line.billed_cents, line.paid_cents) == ("E0601", 9000, 6000)
    assert line.adjustments == (EobAdjustment("CO", "45", 2000), EobAdjustment("PR", "1", 1000))
    assert line_of("too ; short") is None


async def test_an_eob_is_read_into_a_draft_and_posted_only_when_a_person_confirms() -> None:
    draft = EobDraft(
        payer_name="Synthetic Plan",
        reference="CHK1001",
        paid_on=date(2026, 11, 20),
        total_cents=6000,
        lines=(
            EobLine(
                claim_number="CLM-77",
                code="E0601",
                service_from=date(2026, 11, 1),
                billed_cents=9000,
                paid_cents=6000,
                adjustments=(EobAdjustment("CO", "45", 3000),),
            ),
        ),
    )
    rig = Rig(reader=ReadsOneDraft(draft))
    _claim, line = rig.claim()
    uploaded = await rig.service.upload_eob(
        TENANT, USER, name="eob.pdf", content_type="application/pdf", data=b"%PDF-1.4 synthetic"
    )
    assert uploaded.file.status == "uploaded"
    with pytest.raises(ConflictError):
        await rig.service.post_eob(TENANT, USER, uploaded.file.id)
    read = await rig.service.read_eob(TENANT, USER, uploaded.file.id)
    assert read.file.draft is not None
    assert read.file.draft.lines[0].claim_line_id == line.id
    assert not read.problems
    assert not rig.postings.calls
    changed = replace(read.file.draft, payer_id="SYNPAYER")
    saved = await rig.service.save_eob_draft(TENANT, USER, uploaded.file.id, changed)
    assert not saved.problems
    await rig.service.post_eob(TENANT, USER, uploaded.file.id)
    assert len(rig.postings.calls) == 1
    call = rig.postings.calls[0]
    assert call["reference"] == "EOB CHK1001" and call["lines"][0].claim_line_id == line.id
    posted = await rig.service.eob(TENANT, uploaded.file.id)
    assert posted.file.status == "posted"
    kept = [f for f, _d in rig.store.receipt_rows.values()]
    assert len(kept) == 1 and kept[0].record_kind == "remittance"
    with pytest.raises(ConflictError):
        await rig.service.set_eob_aside(TENANT, USER, uploaded.file.id, "late")


def test_an_eob_draft_names_what_stops_posting() -> None:
    problems = eob_problems(EobDraft(lines=(EobLine(paid_cents=100),), total_cents=200))
    assert "Enter the check or EFT number." in problems
    assert "Choose the claim line that line 1 pays." in problems
    assert "The lines do not add up to the EOB's total paid." in problems


# ---- receipt files ---------------------------------------------------------------------


async def test_receipt_files_are_kept_on_a_record_and_removed_with_a_reason() -> None:
    rig = Rig()
    record = uuid4()
    with pytest.raises(NotFoundError):
        await rig.service.add_receipt(
            TENANT, USER, "payment", record, name="c.png", content_type="image/png", data=b"x"
        )
    rig.store.records.add(record)
    with pytest.raises(ValidationError):
        await rig.service.add_receipt(
            TENANT, USER, "payment", record, name="c.exe", content_type="text/plain", data=b"x"
        )
    file = await rig.service.add_receipt(
        TENANT, USER, "payment", record, name="check.png", content_type="image/png", data=b"png"
    )
    assert (await rig.service.receipt_content(TENANT, file.id))[1] == b"png"
    removed = await rig.service.remove_receipt(TENANT, USER, file.id, "Wrong patient")
    assert removed.removed_by == USER
    with pytest.raises(NotFoundError):
        await rig.service.receipt_content(TENANT, file.id)
    assert len(await rig.service.receipts(TENANT, "payment", record)) == 1


# ---- clinical answers ------------------------------------------------------------------


def test_clinical_answers_are_checked() -> None:
    base = ClinicalFields(tenant_id=TENANT, claim_id=uuid4())
    ok = clean_clinical(
        replace(
            base,
            onset_date=date(2026, 10, 1),
            height_inches=70,
            paperwork=(Paperwork("ct", "fx", "ATT 1"),),
            sales_rep="  Pat   Rep ",
        ),
        TODAY,
    )
    assert ok.paperwork[0] == Paperwork("CT", "FX", "ATT1", "")
    assert ok.sales_rep == "Pat Rep"
    for bad in (
        replace(base, onset_date=TODAY + timedelta(days=1)),
        replace(base, weight_pounds=0),
        replace(base, paperwork=(Paperwork("ZZ", "FX", "A"),)),
        replace(base, paperwork=(Paperwork("CT", "FX", ""),)),
    ):
        with pytest.raises(ValidationError):
            clean_clinical(bad, TODAY)


async def test_clinical_answers_are_kept_on_a_live_claim() -> None:
    rig = Rig()
    claim, _line = rig.claim()
    empty = await rig.service.clinical(TENANT, claim.id)
    assert empty.onset_date is None
    saved = await rig.service.save_clinical(
        TENANT, USER, ClinicalFields(TENANT, claim.id, onset_date=date(2026, 10, 1))
    )
    assert saved.updated_by == USER
    rig.claim_store.claims_by_id[claim.id] = replace(claim, status="void")
    with pytest.raises(ConflictError):
        await rig.service.save_clinical(TENANT, USER, ClinicalFields(TENANT, claim.id))


# ---- custom check wording --------------------------------------------------------------


async def test_the_organizations_wording_replaces_a_checks_label() -> None:
    key = REGISTRY[0].key
    assert clean_check_wording({key: "  Add a line  "}) == {key: "Add a line"}
    assert clean_check_wording({key: REGISTRY[0].label}) == {}
    with pytest.raises(ValidationError):
        clean_check_wording({"no_such_check": "x"})
    rig = Rig()
    saved = await rig.claims.save_settings(
        TENANT, USER, rental_cap_months=13, scrub_checks={}, scrub_words={key: "Add a line"}
    )
    assert saved.scrub_words == {key: "Add a line"}
    kept = await rig.claims.save_settings(TENANT, USER, rental_cap_months=12, scrub_checks={})
    assert kept.scrub_words == {key: "Add a line"}
    claim, _line = rig.claim()
    found = scrub(claim, [], ScrubFacts(today=TODAY), {}, {key: "Add a line"})
    assert any(f.key == key and f.label == "Add a line" for f in found)
    plain = scrub(claim, [], ScrubFacts(today=TODAY), {})
    assert any(f.key == key and f.label == REGISTRY[0].label for f in plain)


async def test_the_summary_is_read_from_the_store() -> None:
    rig = Rig()
    summary = await rig.service.summary(TENANT)
    assert summary.as_of == NOW and summary.buckets[0].key == "fees"
