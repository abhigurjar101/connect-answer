"""Billing extras: fees, adjustment and posting codes, EOBs read from documents, receipt
files, a claim's clinical answers, and the billing summary (see `domain/extras.py`).

A fee is a patient charge made through `ClaimService`, so it is on the patient's ledger,
statements and invoices like any other. An EOB is only ever posted by a person, through
`RemittanceService.post_manual`, the same path as a payment typed from paper.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Protocol
from uuid import UUID, uuid4

from connect.integrations.ports import DocumentReadError
from connect.modules.billing.application.claims import ClaimService
from connect.modules.billing.application.ports import ClaimStore
from connect.modules.billing.application.remittance import (
    ManualLine,
    RemittanceService,
    RemittanceView,
)
from connect.modules.billing.domain.extras import (
    CODE_KINDS,
    GROUP_CODES,
    RECEIPT_TYPES,
    AdjustmentCode,
    BillingSummary,
    ClinicalFields,
    CodeKind,
    CodeSetup,
    EobDraft,
    EobFile,
    EobLine,
    EobStatus,
    Fee,
    FeeBasis,
    FeeKind,
    FeeRules,
    FeeStatus,
    ReceiptFile,
    ReceiptRecord,
    SummaryBucket,
    cancellation_fee_for,
    clean_clinical,
    clean_eob_draft,
    clean_fee_rules,
    clean_file,
    clean_list_code,
    clean_setup,
    eob_problems,
    fee_item_id,
    late_fee_amount,
    late_fees_due,
    penalty_amount,
    read_code_list,
    split_adjustment,
)
from connect.modules.billing.domain.orders import BillingOrder
from connect.modules.billing.domain.pricing import clean_note
from connect.modules.billing.domain.remittance import Adjustment
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

MAX_PAGE = 200
FEES_MODULE = "billing.fees"


@dataclass(frozen=True, slots=True)
class OverdueInvoice:
    invoice_id: UUID
    contact_id: UUID
    number: str
    due_on: date
    order_id: UUID
    charge_ids: tuple[UUID, ...]


class ExtrasStore(Protocol):
    # fees
    async def fee_rules(self, tenant_id: UUID) -> FeeRules | None: ...

    async def save_fee_rules(self, rules: FeeRules) -> None: ...

    async def add_fee(self, fee: Fee) -> bool:
        """False when the same kind of fee for the same thing is kept already."""
        ...

    async def lock_fee(self, tenant_id: UUID, fee_id: UUID) -> Fee | None: ...

    async def save_fee(self, fee: Fee) -> None: ...

    async def fees(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID | None,
        kind: FeeKind | None,
        status: FeeStatus | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Fee], int]: ...

    async def overdue_invoices(
        self, tenant_id: UUID, *, due_before: date, limit: int
    ) -> builtins.list[OverdueInvoice]: ...

    async def patient_balance(self, tenant_id: UUID, charge_ids: Sequence[UUID]) -> int: ...

    # codes
    async def codes(
        self,
        tenant_id: UUID,
        *,
        kind: CodeKind,
        text: str,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[AdjustmentCode], int]: ...

    async def codes_named(
        self, tenant_id: UUID, kind: CodeKind, codes: Sequence[str]
    ) -> dict[str, AdjustmentCode]: ...

    async def save_codes(self, codes: Sequence[AdjustmentCode]) -> tuple[int, int]:
        """(added, changed)."""
        ...

    # EOB files
    async def add_eob(self, file: EobFile, data: bytes) -> None: ...

    async def eob(self, tenant_id: UUID, file_id: UUID) -> EobFile | None: ...

    async def save_eob(self, file: EobFile) -> None: ...

    async def eobs(
        self, tenant_id: UUID, *, status: EobStatus | None, limit: int, offset: int
    ) -> tuple[builtins.list[EobFile], int]: ...

    async def eob_content(self, tenant_id: UUID, file_id: UUID) -> bytes | None: ...

    # receipt files
    async def record_exists(
        self, tenant_id: UUID, kind: ReceiptRecord, record_id: UUID
    ) -> bool: ...

    async def add_receipt(self, file: ReceiptFile, data: bytes) -> None: ...

    async def receipt(self, tenant_id: UUID, file_id: UUID) -> ReceiptFile | None: ...

    async def save_receipt(self, file: ReceiptFile) -> None: ...

    async def receipts(
        self, tenant_id: UUID, kind: ReceiptRecord, record_id: UUID
    ) -> builtins.list[ReceiptFile]: ...

    async def receipt_content(self, tenant_id: UUID, file_id: UUID) -> bytes | None: ...

    # clinical answers
    async def clinical(self, tenant_id: UUID, claim_id: UUID) -> ClinicalFields | None: ...

    async def save_clinical(self, fields: ClinicalFields) -> None: ...

    # the summary
    async def summary(self, tenant_id: UUID, today: date) -> builtins.list[SummaryBucket]: ...


class EobReader(Protocol):
    def count(self, data: bytes, content_type: str) -> int: ...

    def read(self, *, data: bytes, content_type: str) -> EobDraft: ...


@dataclass(frozen=True, slots=True)
class CodeLoad:
    added: int
    changed: int
    problems: tuple[str, ...]
    """When there are problems nothing is loaded."""


@dataclass(frozen=True, slots=True)
class EobView:
    file: EobFile
    problems: tuple[str, ...]
    """What stops posting, in plain English (empty: ready)."""


class BillingExtrasService:
    def __init__(
        self,
        store: ExtrasStore,
        claims: ClaimService,
        claim_store: ClaimStore,
        *,
        remittances: RemittanceService | None = None,
        reader: EobReader | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._claims = claims
        self._claim_store = claim_store
        self._remittances = remittances
        self._reader = reader
        self._now = now
        self._new_id = new_id

    # ---- fee settings ------------------------------------------------------------------

    async def fee_rules(self, tenant_id: UUID) -> FeeRules:
        return await self._store.fee_rules(tenant_id) or FeeRules(tenant_id=tenant_id)

    async def save_fee_rules(self, tenant_id: UUID, by: UUID, rules: FeeRules) -> FeeRules:
        cleaned = clean_fee_rules(
            replace(rules, tenant_id=tenant_id, updated_at=self._now(), updated_by=by)
        )
        await self._store.save_fee_rules(cleaned)
        return cleaned

    # ---- fees --------------------------------------------------------------------------

    async def fees(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID | None = None,
        kind: FeeKind | None = None,
        status: FeeStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Fee], int]:
        return await self._store.fees(
            tenant_id,
            contact_id=contact_id,
            kind=kind,
            status=status,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def _charge_fee(
        self,
        tenant_id: UUID,
        *,
        kind: FeeKind,
        key: str,
        contact_id: UUID,
        order_id: UUID,
        code: str,
        amount_cents: int,
        reason: str,
        by: UUID | None,
        by_module: str,
        invoice_id: UUID | None = None,
    ) -> Fee | None:
        charge = await self._claims.add_fee_charge(
            tenant_id,
            contact_id=contact_id,
            order_id=order_id,
            item_id=fee_item_id(kind, key),
            code=code,
            amount_cents=amount_cents,
            day=self._now().date(),
            by=by,
            by_module=by_module,
            reason=reason,
        )
        if charge is None:
            return None
        fee = Fee(
            id=self._new_id(),
            tenant_id=tenant_id,
            contact_id=contact_id,
            kind=kind,
            key=key,
            charge_id=charge.id,
            order_id=order_id,
            code=code,
            amount_cents=amount_cents,
            reason=reason,
            created_at=self._now(),
            invoice_id=invoice_id,
            by_user=by,
            by_module=by_module,
        )
        if not await self._store.add_fee(fee):
            return None
        return fee

    async def order_cancelled(self, order: BillingOrder) -> Fee | None:
        """An order was cancelled: its type's cancellation fee, once per order, when the
        organization set one."""
        rules = await self.fee_rules(order.tenant_id)
        fee = cancellation_fee_for(rules, order.order_type)
        if fee is None:
            return None
        return await self._charge_fee(
            order.tenant_id,
            kind="cancellation",
            key=str(order.id),
            contact_id=order.contact_id,
            order_id=order.id,
            code=fee.code,
            amount_cents=fee.amount_cents,
            reason=f"Order {order.number} cancelled",
            by=None,
            by_module="orders",
        )

    async def add_penalty(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        contact_id: UUID,
        order_id: UUID,
        basis: FeeBasis,
        amount_cents: int,
        percent: int,
        reason: str,
    ) -> Fee:
        """A penalty a person adds on an order: flat, or a percent of what the patient
        still owes on the order."""
        text = clean_note(reason)
        if not text:
            raise ValidationError("say why the penalty is added")
        charges, _total = await self._claims.charges(tenant_id, order_id=order_id, limit=200)
        if not charges or any(c.contact_id != contact_id for c in charges):
            raise NotFoundError("the order has no charges for this patient")
        balance = await self._store.patient_balance(tenant_id, [c.id for c in charges])
        amount = penalty_amount(basis, amount_cents, percent, balance)
        rules = await self.fee_rules(tenant_id)
        penalty_id = self._new_id()
        fee = await self._charge_fee(
            tenant_id,
            kind="penalty",
            key=str(penalty_id),
            contact_id=contact_id,
            order_id=order_id,
            code=rules.penalty_code,
            amount_cents=amount,
            reason=text,
            by=by,
            by_module="",
        )
        if fee is None:
            raise ConflictError("the penalty was added already")
        return fee

    async def raise_late_fees(self, tenant_id: UUID) -> int:
        """The job: a late fee on each open patient invoice past due by the organization's
        days, on its unpaid balance, at most as many as the organization allows."""
        rules = await self.fee_rules(tenant_id)
        if not rules.late_enabled:
            return 0
        today = self._now().date()
        due_before = date.fromordinal(today.toordinal() - rules.late_after_days)
        made = 0
        for invoice in await self._store.overdue_invoices(
            tenant_id, due_before=due_before, limit=1000
        ):
            count = late_fees_due(rules, invoice.due_on, today)
            if count < 1:
                continue
            balance = await self._store.patient_balance(tenant_id, invoice.charge_ids)
            amount = late_fee_amount(rules, balance)
            if amount < 1:
                continue
            fee = await self._charge_fee(
                tenant_id,
                kind="late",
                key=f"{invoice.invoice_id}:{count}",
                contact_id=invoice.contact_id,
                order_id=invoice.order_id,
                code=rules.late_code,
                amount_cents=amount,
                reason=f"Invoice {invoice.number} past due",
                by=None,
                by_module=FEES_MODULE,
                invoice_id=invoice.invoice_id,
            )
            made += fee is not None
        return made

    async def waive(self, tenant_id: UUID, by: UUID, fee_id: UUID, reason: str) -> Fee:
        """Remove a fee: its charge is voided (only while nothing was paid on it)."""
        text = clean_note(reason)
        if not text:
            raise ValidationError("say why the fee is waived")
        fee = await self._store.lock_fee(tenant_id, fee_id)
        if fee is None:
            raise NotFoundError("fee not found")
        if fee.status == "waived":
            raise ConflictError("the fee was waived already")
        await self._claims.void_charge(tenant_id, by, fee.charge_id, text)
        waived = replace(
            fee, status="waived", waived_at=self._now(), waived_by=by, waive_reason=text
        )
        await self._store.save_fee(waived)
        return waived

    # ---- adjustment and posting codes ----------------------------------------------------

    async def codes(
        self, tenant_id: UUID, kind: CodeKind, *, text: str = "", limit: int = 50, offset: int = 0
    ) -> tuple[list[AdjustmentCode], int]:
        return await self._store.codes(
            tenant_id,
            kind=kind,
            text=" ".join(text.split())[:60],
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def load_codes(self, tenant_id: UUID, by: UUID, kind: CodeKind, text: str) -> CodeLoad:
        """A code list from a CSV file: checked whole first; nothing is loaded while any
        row has a problem. A code already kept takes the file's wording and dates."""
        read = read_code_list(text)
        if read.problems:
            return CodeLoad(0, 0, read.problems)
        now = self._now()
        added, changed = await self._store.save_codes(
            [
                AdjustmentCode(
                    tenant_id=tenant_id,
                    kind=kind,
                    code=row.code,
                    description=row.description,
                    starts_on=row.starts_on,
                    ends_on=row.ends_on,
                    active=True,
                    updated_at=now,
                    updated_by=by,
                )
                for row in read.rows
            ]
        )
        return CodeLoad(added, changed, ())

    async def save_code(
        self,
        tenant_id: UUID,
        by: UUID,
        kind: CodeKind,
        code: str,
        description: str,
        *,
        active: bool = True,
        setup: CodeSetup | None = None,
    ) -> AdjustmentCode:
        """One code added or changed by hand (most often the organization's own posting
        codes). A code is switched off, never deleted. With a `setup`, how it posts (the old
        Transaction Code Setup); a code made the default reason takes that from any other
        code of its list."""
        read = read_code_list(f'code,description\n{clean_list_code(code)},"{description}"')
        if read.problems:
            raise ValidationError(read.problems[0])
        row = read.rows[0]
        saved = AdjustmentCode(
            tenant_id=tenant_id,
            kind=kind,
            code=row.code,
            description=row.description,
            active=active,
            updated_at=self._now(),
            updated_by=by,
            setup=clean_setup(setup) if setup is not None else None,
        )
        await self._store.save_codes([saved])
        kept = await self._store.codes_named(tenant_id, kind, [saved.code])
        return kept.get(saved.code, saved)

    async def describe(self, tenant_id: UUID, values: Sequence[str]) -> dict[str, str]:
        """Plain words for adjustment codes as a remittance shows them ("CO-45", "N130"),
        from the code lists the organization loaded. A code not loaded is left out."""
        wanted: dict[str, tuple[str, str]] = {}
        for value in list(values)[:200]:
            group, reason = split_adjustment(value)
            if reason:
                wanted[value] = (group, reason)
        carc = await self._store.codes_named(tenant_id, "carc", [r for _g, r in wanted.values()])
        rarc = await self._store.codes_named(
            tenant_id, "rarc", [r for g, r in wanted.values() if not g]
        )
        found: dict[str, str] = {}
        for value, (group, reason) in wanted.items():
            code = carc.get(reason) if group else (rarc.get(reason) or carc.get(reason))
            if code is None and not group:
                continue
            words = code.description if code is not None else ""
            if group:
                head = GROUP_CODES.get(group, group)
                found[value] = f"{head}: {words}" if words else head
            elif words:
                found[value] = words
        return found

    @staticmethod
    def code_kinds() -> tuple[CodeKind, ...]:
        return CODE_KINDS

    # ---- EOBs read from documents ----------------------------------------------------------

    async def _eob(self, tenant_id: UUID, file_id: UUID) -> EobFile:
        found = await self._store.eob(tenant_id, file_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("EOB file not found")
        return found

    def _view(self, file: EobFile) -> EobView:
        problems = (
            tuple(eob_problems(file.draft))
            if file.draft is not None and file.status == "read"
            else ()
        )
        return EobView(file, problems)

    async def upload_eob(
        self, tenant_id: UUID, by: UUID, *, name: str, content_type: str, data: bytes
    ) -> EobView:
        clean = clean_file(name, content_type, data, RECEIPT_TYPES)
        pages = 0
        if self._reader is not None:
            try:
                pages = self._reader.count(data, content_type)
            except Exception:
                pages = 0
        file = EobFile(
            id=self._new_id(),
            tenant_id=tenant_id,
            name=clean,
            content_type=content_type,
            size=len(data),
            status="uploaded",
            created_at=self._now(),
            by_user=by,
            page_count=pages,
        )
        await self._store.add_eob(file, data)
        return self._view(file)

    async def eobs(
        self, tenant_id: UUID, *, status: EobStatus | None = None, limit: int = 50, offset: int = 0
    ) -> tuple[list[EobFile], int]:
        return await self._store.eobs(
            tenant_id, status=status, limit=max(1, min(limit, MAX_PAGE)), offset=max(0, offset)
        )

    async def eob(self, tenant_id: UUID, file_id: UUID) -> EobView:
        return self._view(await self._eob(tenant_id, file_id))

    async def eob_content(self, tenant_id: UUID, file_id: UUID) -> tuple[EobFile, bytes]:
        file = await self._eob(tenant_id, file_id)
        data = await self._store.eob_content(tenant_id, file_id)
        if data is None:
            raise NotFoundError("EOB file not found")
        return file, data

    async def _matched(self, tenant_id: UUID, line: EobLine) -> EobLine:
        """The claim line an EOB line pays, when the claim number, code and date say it
        plainly; otherwise the person chooses."""
        if line.claim_line_id is not None or not line.claim_number:
            return line
        claim = await self._claim_store.claim_by_number(tenant_id, line.claim_number)
        if claim is None:
            return line
        lines = await self._claim_store.lines(tenant_id, claim.id)
        fits = [
            c
            for c in lines
            if (not line.code or c.code == line.code)
            and (line.service_from is None or c.service_from == line.service_from)
        ]
        return replace(line, claim_line_id=fits[0].id) if len(fits) == 1 else line

    async def read_eob(self, tenant_id: UUID, by: UUID, file_id: UUID) -> EobView:
        """Read the EOB into a draft; nothing is posted."""
        if self._reader is None:
            raise ValidationError("reading documents is not set up here: type the EOB instead")
        file = await self._eob(tenant_id, file_id)
        if file.status in ("posted", "set_aside"):
            raise ConflictError("the EOB is posted or set aside already")
        _file, data = await self.eob_content(tenant_id, file_id)
        try:
            read = self._reader.read(data=data, content_type=file.content_type)
        except DocumentReadError as exc:
            raise ValidationError("the EOB could not be read: type it instead") from exc
        draft = clean_eob_draft(read)
        lines = [await self._matched(tenant_id, line) for line in draft.lines]
        kept = replace(
            file, status="read", draft=replace(draft, lines=tuple(lines)), read_at=self._now()
        )
        await self._store.save_eob(kept)
        return self._view(kept)

    async def save_eob_draft(
        self, tenant_id: UUID, by: UUID, file_id: UUID, draft: EobDraft
    ) -> EobView:
        """The person's corrections. Every claim line named must be one of this
        organization's."""
        file = await self._eob(tenant_id, file_id)
        if file.status in ("posted", "set_aside"):
            raise ConflictError("the EOB is posted or set aside already")
        cleaned = clean_eob_draft(replace(draft, found=file.draft.found if file.draft else ()))
        for line in cleaned.lines:
            if line.claim_line_id is not None and (
                await self._claim_store.claim_line(tenant_id, line.claim_line_id) is None
            ):
                raise NotFoundError("claim line not found")
        saved = replace(file, status="read", draft=cleaned, read_at=file.read_at or self._now())
        await self._store.save_eob(saved)
        return self._view(saved)

    async def post_eob(self, tenant_id: UUID, by: UUID, file_id: UUID) -> RemittanceView:
        """The person confirms: the draft is posted as a payment typed from paper, and the
        EOB file is kept on the remittance."""
        if self._remittances is None:
            raise ValidationError("posting remittances is not set up here")
        file = await self._eob(tenant_id, file_id)
        if file.status != "read" or file.draft is None:
            raise ConflictError("read the EOB and check it before posting")
        problems = eob_problems(file.draft)
        if problems:
            raise ValidationError(" ".join(problems))
        draft = file.draft
        assert draft.paid_on is not None
        view = await self._remittances.post_manual(
            tenant_id,
            by,
            reference=f"EOB {draft.reference}",
            payer_id=draft.payer_id,
            paid_on=draft.paid_on,
            lines=[
                ManualLine(
                    claim_line_id=line.claim_line_id,
                    paid_cents=line.paid_cents,
                    adjustments=tuple(
                        Adjustment(a.group, a.reason, a.amount_cents) for a in line.adjustments
                    ),
                )
                for line in draft.lines
                if line.claim_line_id is not None
            ],
            note="Read from an EOB document and checked by a person",
        )
        posted = replace(
            file,
            status="posted",
            remittance_id=view.remittance.id,
            posted_at=self._now(),
            posted_by=by,
        )
        await self._store.save_eob(posted)
        _file, data = await self.eob_content(tenant_id, file_id)
        await self._store.add_receipt(
            ReceiptFile(
                id=self._new_id(),
                tenant_id=tenant_id,
                record_kind="remittance",
                record_id=view.remittance.id,
                name=file.name,
                content_type=file.content_type,
                size=file.size,
                at=self._now(),
                by_user=by,
            ),
            data,
        )
        return view

    async def set_eob_aside(self, tenant_id: UUID, by: UUID, file_id: UUID, reason: str) -> EobView:
        text = clean_note(reason)
        if not text:
            raise ValidationError("say why the EOB is set aside")
        file = await self._eob(tenant_id, file_id)
        if file.status == "posted":
            raise ConflictError("a posted EOB is not set aside")
        saved = replace(file, status="set_aside", reason=text)
        await self._store.save_eob(saved)
        return self._view(saved)

    # ---- receipt files -------------------------------------------------------------------

    async def receipts(
        self, tenant_id: UUID, kind: ReceiptRecord, record_id: UUID
    ) -> list[ReceiptFile]:
        return await self._store.receipts(tenant_id, kind, record_id)

    async def add_receipt(
        self,
        tenant_id: UUID,
        by: UUID,
        kind: ReceiptRecord,
        record_id: UUID,
        *,
        name: str,
        content_type: str,
        data: bytes,
    ) -> ReceiptFile:
        clean = clean_file(name, content_type, data, RECEIPT_TYPES)
        if not await self._store.record_exists(tenant_id, kind, record_id):
            raise NotFoundError(f"{kind} not found")
        file = ReceiptFile(
            id=self._new_id(),
            tenant_id=tenant_id,
            record_kind=kind,
            record_id=record_id,
            name=clean,
            content_type=content_type,
            size=len(data),
            at=self._now(),
            by_user=by,
        )
        await self._store.add_receipt(file, data)
        return file

    async def receipt_content(self, tenant_id: UUID, file_id: UUID) -> tuple[ReceiptFile, bytes]:
        file = await self._store.receipt(tenant_id, file_id)
        if file is None or file.tenant_id != tenant_id or file.removed_at is not None:
            raise NotFoundError("receipt file not found")
        data = await self._store.receipt_content(tenant_id, file_id)
        if data is None:
            raise NotFoundError("receipt file not found")
        return file, data

    async def remove_receipt(
        self, tenant_id: UUID, by: UUID, file_id: UUID, reason: str
    ) -> ReceiptFile:
        """Taken off its record; who and why are kept."""
        text = clean_note(reason)
        if not text:
            raise ValidationError("say why the file is removed")
        file = await self._store.receipt(tenant_id, file_id)
        if file is None or file.tenant_id != tenant_id:
            raise NotFoundError("receipt file not found")
        if file.removed_at is not None:
            raise ConflictError("the file was removed already")
        removed = replace(file, removed_at=self._now(), removed_by=by, remove_reason=text)
        await self._store.save_receipt(removed)
        return removed

    # ---- a claim's clinical answers ------------------------------------------------------

    async def clinical(self, tenant_id: UUID, claim_id: UUID) -> ClinicalFields:
        await self._claims.view(tenant_id, claim_id)
        found = await self._store.clinical(tenant_id, claim_id)
        return found or ClinicalFields(tenant_id=tenant_id, claim_id=claim_id)

    async def save_clinical(
        self, tenant_id: UUID, by: UUID, fields: ClinicalFields
    ) -> ClinicalFields:
        view = await self._claims.view(tenant_id, fields.claim_id)
        if view.claim.status in ("void", "corrected", "closed"):
            raise ConflictError("a closed, voided or corrected claim is not changed")
        cleaned = clean_clinical(
            replace(fields, tenant_id=tenant_id, updated_at=self._now(), updated_by=by),
            self._now().date(),
        )
        await self._store.save_clinical(cleaned)
        return cleaned

    # ---- the summary ---------------------------------------------------------------------

    async def summary(self, tenant_id: UUID) -> BillingSummary:
        now = self._now()
        return BillingSummary(
            as_of=now, buckets=tuple(await self._store.summary(tenant_id, now.date()))
        )
