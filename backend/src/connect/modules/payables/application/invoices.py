"""Invoice files, reading them into draft bills, notes, adjustments by reason, links from
bill lines to orders, closing a bill with nothing owed, the organization's invoice rules,
and a vendor's statement.

A person stays in control: reading proposes values, a person enters the bill; a page is
rejected only by a person, with a reason; a bill is closed without a payable only once
every line is linked to the order it was for. Who may do it is decided before the call by
the route's permission.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Protocol
from uuid import UUID, uuid4

from connect.modules.payables.application.service import BillLineDraft, PayablesService
from connect.modules.payables.domain.invoices import (
    ADJUSTMENT_REASONS,
    MAX_PAGES,
    REQUIRED_FIELDS,
    Adjustment,
    FileStatus,
    InvoiceDraft,
    InvoiceFile,
    InvoicePage,
    InvoiceRules,
    Note,
    NoteKind,
    OrderLink,
    clean_file,
    clean_note,
    clean_pages,
    clean_reason,
    clean_required,
    file_status,
)
from connect.modules.payables.domain.records import POSTED, Bill, BillPatient, LedgerRow
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

MAX_PAGE = 200


class InvoiceStore(Protocol):
    async def add_file(self, file: InvoiceFile, data: bytes, pages: int) -> None: ...

    async def file(self, tenant_id: UUID, file_id: UUID) -> InvoiceFile | None: ...

    async def save_file(self, file: InvoiceFile) -> None: ...

    async def files(
        self,
        tenant_id: UUID,
        *,
        status: FileStatus | None,
        vendor_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[InvoiceFile], int]: ...

    async def content(self, tenant_id: UUID, file_id: UUID) -> bytes | None: ...

    async def pages(self, tenant_id: UUID, file_id: UUID) -> builtins.list[InvoicePage]: ...

    async def save_pages(self, tenant_id: UUID, pages: Sequence[InvoicePage]) -> None: ...

    async def files_of_bill(self, tenant_id: UUID, bill_id: UUID) -> builtins.list[UUID]: ...

    async def add_note(self, note: Note) -> None: ...

    async def notes(
        self, tenant_id: UUID, kind: NoteKind, record_id: UUID
    ) -> builtins.list[Note]: ...

    async def add_adjustment(self, adjustment: Adjustment) -> None: ...

    async def adjustments(self, tenant_id: UUID, bill_id: UUID) -> builtins.list[Adjustment]: ...

    async def add_link(self, link: OrderLink) -> None: ...

    async def remove_link(self, tenant_id: UUID, link_id: UUID) -> OrderLink | None: ...

    async def links(self, tenant_id: UUID, bill_id: UUID) -> builtins.list[OrderLink]: ...

    async def links_of(
        self, tenant_id: UUID, bill_ids: Sequence[UUID]
    ) -> builtins.list[OrderLink]: ...

    async def rules(self, tenant_id: UUID) -> InvoiceRules | None: ...

    async def save_rules(self, rules: InvoiceRules) -> None: ...

    async def same_amount(
        self, tenant_id: UUID, vendor_id: UUID, bill_date: date, total: int
    ) -> builtins.list[str]:
        """Invoice numbers of the vendor's bills, not void, of that date and amount."""
        ...


class InvoiceReader(Protocol):
    """The platform's document reading, turned into a draft bill."""

    def count(self, data: bytes, content_type: str) -> int: ...

    def read(self, *, data: bytes, content_type: str, pages: Sequence[int]) -> InvoiceDraft: ...


@dataclass(frozen=True, slots=True)
class OrderFacts:
    id: UUID
    number: str
    items: tuple[tuple[UUID, str, int], ...] = ()
    """Each item's id, code and quantity."""
    order_type: str = ""
    patient_name: str = ""
    """The name of the contact the order is for."""
    claim_numbers: tuple[str, ...] = ()
    """The order's claims that still bill, newest first."""


@dataclass(frozen=True, slots=True)
class LinkView:
    """A bill line's order link with what the order says now: its type, whom it is for and
    its claims. Read when asked, never kept on the link."""

    link: OrderLink
    order_type: str = ""
    patient_name: str = ""
    claim_numbers: tuple[str, ...] = ()


class OrderLookup(Protocol):
    async def order(self, tenant_id: UUID, order_id: UUID) -> OrderFacts | None: ...

    async def by_number(self, tenant_id: UUID, number: str) -> builtins.list[OrderFacts]: ...


@dataclass(frozen=True, slots=True)
class StatementLine:
    at: datetime
    kind: str
    amount: int
    balance: int
    note: str
    bill_id: UUID | None


@dataclass(frozen=True, slots=True)
class Statement:
    vendor_id: UUID
    start: date
    end: date
    opening: int
    closing: int
    lines: tuple[StatementLine, ...]
    billed: int
    paid: int
    credited: int


class InvoiceChecks:
    """`BillChecks` on the organization's invoice rules. It needs only the store, so the
    payables service can be built with it before the invoice service."""

    def __init__(self, store: InvoiceStore) -> None:
        self._store = store

    async def rules(self, tenant_id: UUID) -> InvoiceRules:
        return await self._store.rules(tenant_id) or InvoiceRules(tenant_id=tenant_id)

    async def unmet(self, bill: Bill) -> list[str]:
        """`BillChecks`: what the rules still need before the bill is approved."""
        rules = await self.rules(bill.tenant_id)
        unmet: list[str] = []
        if "po" in rules.required and bill.po_id is None:
            unmet.append(REQUIRED_FIELDS["po"].lower())
        if "order_links" in rules.required:
            linked = {ln.bill_line_id for ln in await self._store.links(bill.tenant_id, bill.id)}
            if any(ln.id not in linked for ln in bill.lines):
                unmet.append(REQUIRED_FIELDS["order_links"].lower())
        if "invoice_file" in rules.required and not await self._store.files_of_bill(
            bill.tenant_id, bill.id
        ):
            unmet.append(REQUIRED_FIELDS["invoice_file"].lower())
        if "notes" in rules.required and not (
            bill.notes or await self._store.notes(bill.tenant_id, "bill", bill.id)
        ):
            unmet.append(REQUIRED_FIELDS["notes"].lower())
        return unmet


class InvoiceService:
    def __init__(
        self,
        store: InvoiceStore,
        payables: PayablesService,
        *,
        reader: InvoiceReader | None = None,
        orders: OrderLookup | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._payables = payables
        self._reader = reader
        self._orders = orders
        self._now = now
        self._new_id = new_id

    # ---- files and pages -----------------------------------------------------------------

    async def upload(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        name: str,
        content_type: str,
        data: bytes,
        vendor_id: UUID | None = None,
        page_count: int | None = None,
    ) -> InvoiceFile:
        """Keeps the file sealed and its pages waiting. The pages are counted by the
        document tools; without them the count given (else one page) is used."""
        cleaned = clean_file(name, content_type, data)
        if vendor_id is not None:
            await self._payables.vendor(tenant_id, vendor_id)
        count = page_count or 1
        if self._reader is not None:
            try:
                count = self._reader.count(data, content_type)
            except Exception as problem:
                raise ValidationError("the file could not be opened") from problem
        if not 1 <= count <= MAX_PAGES:
            raise ValidationError(f"a file has 1 to {MAX_PAGES} pages")
        now = self._now()
        file = InvoiceFile(
            id=self._new_id(),
            tenant_id=tenant_id,
            name=cleaned,
            content_type=content_type,
            size=len(data),
            page_count=count,
            status="received",
            created_at=now,
            updated_at=now,
            vendor_id=vendor_id,
            by_user=by,
        )
        await self._store.add_file(file, data, count)
        return file

    async def files(
        self,
        tenant_id: UUID,
        *,
        status: FileStatus | None = None,
        vendor_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[InvoiceFile], int]:
        return await self._store.files(
            tenant_id,
            status=status,
            vendor_id=vendor_id,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def file(self, tenant_id: UUID, file_id: UUID) -> tuple[InvoiceFile, list[InvoicePage]]:
        found = await self._store.file(tenant_id, file_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("invoice file not found")
        return found, await self._store.pages(tenant_id, file_id)

    async def content(self, tenant_id: UUID, file_id: UUID) -> tuple[InvoiceFile, bytes]:
        found, _pages = await self.file(tenant_id, file_id)
        data = await self._store.content(tenant_id, file_id)
        if data is None:
            raise NotFoundError("invoice file not found")
        return found, data

    async def _move_pages(
        self,
        file: InvoiceFile,
        pages: list[InvoicePage],
        chosen: Sequence[int],
        **change: object,
    ) -> InvoiceFile:
        wanted = set(chosen)
        busy = [p.number for p in pages if p.number in wanted and p.status != "waiting"]
        if busy:
            raise ConflictError(f"page {busy[0]} is already {pages[busy[0] - 1].status}")
        now = self._now()
        moved = [
            replace(p, updated_at=now, **change)  # pyright: ignore[reportArgumentType]
            for p in pages
            if p.number in wanted
        ]
        await self._store.save_pages(file.tenant_id, moved)
        after = {p.number: p for p in pages} | {p.number: p for p in moved}
        status = file_status(after.values())
        changed = replace(file, status=status, updated_at=now)
        await self._store.save_file(changed)
        return changed

    async def reject_pages(
        self, tenant_id: UUID, by: UUID, file_id: UUID, pages: Sequence[int], reason: str
    ) -> InvoiceFile:
        """Pages that are not an invoice (a cover sheet, a duplicate, unreadable), set
        aside by a person with a reason. They stay in the file."""
        file, kept = await self.file(tenant_id, file_id)
        chosen = clean_pages(pages, file.page_count)
        why = " ".join(reason.split())[:500]
        if not why:
            raise ValidationError("say why the pages are rejected")
        return await self._move_pages(file, kept, chosen, status="rejected", reason=why, by_user=by)

    async def read(self, tenant_id: UUID, file_id: UUID, pages: Sequence[int]) -> InvoiceDraft:
        """What reading proposes for a bill from these pages: a draft for a person."""
        if self._reader is None:
            raise ConflictError("reading invoices is not set up: enter the bill by hand")
        file, data = await self.content(tenant_id, file_id)
        chosen = clean_pages(pages, file.page_count)
        try:
            draft = self._reader.read(data=data, content_type=file.content_type, pages=chosen)
        except Exception as problem:
            raise ConflictError("the pages could not be read: enter the bill by hand") from problem
        return replace(draft, pages=chosen)

    async def bill_from_pages(
        self,
        tenant_id: UUID,
        by: UUID,
        file_id: UUID,
        pages: Sequence[int],
        *,
        vendor_id: UUID,
        invoice_number: str,
        bill_date: date,
        lines: Sequence[BillLineDraft],
        due_date: date | None = None,
        currency: str | None = None,
        po_id: UUID | None = None,
        notes: str = "",
        not_duplicate: bool = False,
        patient: BillPatient | None = None,
    ) -> Bill:
        """A person enters the bill those pages hold; the pages become the bill's."""
        file, kept = await self.file(tenant_id, file_id)
        chosen = clean_pages(pages, file.page_count)
        waiting = {p.number for p in kept if p.status == "waiting"}
        if not set(chosen) <= waiting:
            raise ConflictError("some of those pages are already done")
        await self._check_duplicate(
            tenant_id,
            vendor_id,
            bill_date,
            sum(d.quantity * d.unit_cost for d in lines),
            not_duplicate,
        )
        bill = await self._payables.enter_bill(
            tenant_id,
            by,
            vendor_id=vendor_id,
            invoice_number=invoice_number,
            bill_date=bill_date,
            lines=lines,
            due_date=due_date,
            currency=currency,
            po_id=po_id,
            notes=notes,
            patient=patient,
        )
        moved = await self._move_pages(
            file, kept, chosen, status="billed", bill_id=bill.id, by_user=by
        )
        if moved.vendor_id is None:
            await self._store.save_file(replace(moved, vendor_id=vendor_id))
        return bill

    async def _check_duplicate(
        self, tenant_id: UUID, vendor_id: UUID, bill_date: date, total: int, not_duplicate: bool
    ) -> None:
        rules = await self.rules(tenant_id)
        if not rules.same_amount_check or not_duplicate:
            return
        same = await self._store.same_amount(tenant_id, vendor_id, bill_date, total)
        if same:
            raise ConflictError(
                f"bill {same[0]} from this vendor has the same date and amount: "
                "say it is not a duplicate to enter it"
            )

    async def enter_bill(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        vendor_id: UUID,
        invoice_number: str,
        bill_date: date,
        lines: Sequence[BillLineDraft],
        due_date: date | None = None,
        currency: str | None = None,
        po_id: UUID | None = None,
        notes: str = "",
        not_duplicate: bool = False,
        patient: BillPatient | None = None,
    ) -> Bill:
        """A bill entered by hand, after the organization's duplicate rule."""
        await self._check_duplicate(
            tenant_id,
            vendor_id,
            bill_date,
            sum(d.quantity * d.unit_cost for d in lines),
            not_duplicate,
        )
        return await self._payables.enter_bill(
            tenant_id,
            by,
            vendor_id=vendor_id,
            invoice_number=invoice_number,
            bill_date=bill_date,
            lines=lines,
            due_date=due_date,
            currency=currency,
            po_id=po_id,
            notes=notes,
            patient=patient,
        )

    # ---- notes ---------------------------------------------------------------------------

    async def add_note(
        self, tenant_id: UUID, by: UUID, kind: NoteKind, record_id: UUID, text: str
    ) -> Note:
        if kind == "vendor":
            await self._payables.vendor(tenant_id, record_id)
        else:
            await self._payables.bill(tenant_id, record_id)
        note = Note(
            id=self._new_id(),
            tenant_id=tenant_id,
            kind=kind,
            record_id=record_id,
            text=clean_note(text),
            at=self._now(),
            by_user=by,
        )
        await self._store.add_note(note)
        return note

    async def notes(self, tenant_id: UUID, kind: NoteKind, record_id: UUID) -> list[Note]:
        return await self._store.notes(tenant_id, kind, record_id)

    # ---- adjustments, order links, closing -------------------------------------------------

    async def adjust(
        self,
        tenant_id: UUID,
        by: UUID,
        bill_id: UUID,
        *,
        amount: int,
        reason: str,
        line_id: UUID | None = None,
        note: str = "",
    ) -> tuple[Bill, Adjustment]:
        """Takes an amount off what is owed, with a reason from the list. Kept."""
        code = clean_reason(reason)
        bill = await self._payables.bill(tenant_id, bill_id)
        if line_id is not None:
            line = next((ln for ln in bill.lines if ln.id == line_id), None)
            if line is None:
                raise ValidationError("that line is not on this bill")
            done = sum(
                a.amount
                for a in await self._store.adjustments(tenant_id, bill_id)
                if a.line_id == line_id
            )
            if done + amount > line.amount:
                raise ValidationError("an adjustment cannot be more than the line")
        written = " ".join(note.split())[:500]
        if code == "other" and not written:
            raise ValidationError("say what the adjustment is for")
        changed = await self._payables.adjust_bill(tenant_id, bill_id, amount)
        adjustment = Adjustment(
            id=self._new_id(),
            tenant_id=tenant_id,
            bill_id=bill_id,
            amount=amount,
            reason=code,
            at=self._now(),
            line_id=line_id,
            note=written,
            by_user=by,
        )
        await self._store.add_adjustment(adjustment)
        return changed, adjustment

    async def adjustments(self, tenant_id: UUID, bill_id: UUID) -> list[Adjustment]:
        await self._payables.bill(tenant_id, bill_id)
        return await self._store.adjustments(tenant_id, bill_id)

    async def link_order(
        self,
        tenant_id: UUID,
        by: UUID,
        bill_id: UUID,
        *,
        line_id: UUID,
        order_id: UUID,
        order_item_id: UUID | None = None,
    ) -> OrderLink:
        """A bill line linked to the order (and item) it was for."""
        if self._orders is None:
            raise ConflictError("orders are not connected")
        bill = await self._payables.bill(tenant_id, bill_id)
        if bill.status in POSTED or bill.status in ("void", "closed"):
            raise ConflictError(f"a bill that is {bill.status} is not linked to orders")
        if not any(ln.id == line_id for ln in bill.lines):
            raise ValidationError("that line is not on this bill")
        order = await self._orders.order(tenant_id, order_id)
        if order is None:
            raise NotFoundError("order not found")
        if order_item_id is not None and not any(i[0] == order_item_id for i in order.items):
            raise ValidationError("that item is not on the order")
        links = await self._store.links(tenant_id, bill_id)
        if any(
            ln.bill_line_id == line_id
            and ln.order_id == order_id
            and ln.order_item_id == order_item_id
            for ln in links
        ):
            raise ConflictError("that line is already linked to this order")
        link = OrderLink(
            id=self._new_id(),
            tenant_id=tenant_id,
            bill_id=bill_id,
            bill_line_id=line_id,
            order_id=order_id,
            at=self._now(),
            order_item_id=order_item_id,
            order_number=order.number,
            by_user=by,
        )
        await self._store.add_link(link)
        return link

    async def unlink_order(self, tenant_id: UUID, bill_id: UUID, link_id: UUID) -> None:
        bill = await self._payables.bill(tenant_id, bill_id)
        if bill.status in POSTED or bill.status in ("void", "closed"):
            raise ConflictError(f"a bill that is {bill.status} keeps its links")
        found = await self._store.remove_link(tenant_id, link_id)
        if found is None or found.bill_id != bill_id:
            raise NotFoundError("link not found")

    async def links(self, tenant_id: UUID, bill_id: UUID) -> list[OrderLink]:
        await self._payables.bill(tenant_id, bill_id)
        return await self._store.links(tenant_id, bill_id)

    async def link_views(self, tenant_id: UUID, bill_ids: Sequence[UUID]) -> list[LinkView]:
        """The order links of these bills (at most 200), each with what its order says
        now. Without orders connected, the links alone."""
        if len(bill_ids) > MAX_PAGE:
            raise ValidationError(f"at most {MAX_PAGE} bills at once")
        links = await self._store.links_of(tenant_id, list(dict.fromkeys(bill_ids)))
        facts: dict[UUID, OrderFacts | None] = {}
        if self._orders is not None:
            for order_id in dict.fromkeys(ln.order_id for ln in links):
                facts[order_id] = await self._orders.order(tenant_id, order_id)
        views: list[LinkView] = []
        for link in links:
            order = facts.get(link.order_id)
            views.append(
                LinkView(
                    link=link,
                    order_type=order.order_type if order else "",
                    patient_name=order.patient_name if order else "",
                    claim_numbers=order.claim_numbers if order else (),
                )
            )
        return views

    async def files_of_bill(self, tenant_id: UUID, bill_id: UUID) -> list[InvoiceFile]:
        """The invoice files whose pages became this bill."""
        await self._payables.bill(tenant_id, bill_id)
        found: list[InvoiceFile] = []
        for file_id in await self._store.files_of_bill(tenant_id, bill_id):
            file = await self._store.file(tenant_id, file_id)
            if file is not None and file.tenant_id == tenant_id:
                found.append(file)
        return found

    async def find_orders(self, tenant_id: UUID, number: str) -> list[OrderFacts]:
        if self._orders is None:
            return []
        text = number.strip()
        return await self._orders.by_number(tenant_id, text) if text else []

    async def close_without_payable(
        self, tenant_id: UUID, by: UUID, bill_id: UUID, reason: str
    ) -> Bill:
        """An invoice reconciled to orders and settled with nothing to pay (paid by
        another route, covered by a contract, or adjusted to nothing). Every line must be
        linked to an order first."""
        bill = await self._payables.bill(tenant_id, bill_id)
        linked = {ln.bill_line_id for ln in await self._store.links(tenant_id, bill_id)}
        missing = [ln.line_no for ln in bill.lines if ln.id not in linked]
        if missing:
            raise ValidationError(f"link line {missing[0]} to its order first")
        return await self._payables.close_bill(tenant_id, by, bill_id, reason)

    # ---- the organization's rules ----------------------------------------------------------

    async def rules(self, tenant_id: UUID) -> InvoiceRules:
        return await self._store.rules(tenant_id) or InvoiceRules(tenant_id=tenant_id)

    async def save_rules(
        self, tenant_id: UUID, by: UUID, *, required: Sequence[str], same_amount_check: bool
    ) -> InvoiceRules:
        rules = InvoiceRules(
            tenant_id=tenant_id,
            required=clean_required(required),
            same_amount_check=same_amount_check,
            updated_at=self._now(),
            updated_by=by,
        )
        await self._store.save_rules(rules)
        return rules

    async def unmet(self, bill: Bill) -> list[str]:
        return await InvoiceChecks(self._store).unmet(bill)

    # ---- a vendor's statement ----------------------------------------------------------------

    async def statement(
        self, tenant_id: UUID, vendor_id: UUID, *, start: date, end: date
    ) -> Statement:
        """What was owed at the start, each movement in the dates with the running
        balance, and what is owed at the end, from the ledger."""
        if end < start:
            raise ValidationError("the end of the dates is before their start")
        if (end - start).days > 3 * 366:
            raise ValidationError("a statement covers at most three years")
        await self._payables.vendor(tenant_id, vendor_id)
        rows: list[LedgerRow] = []
        offset = 0
        while True:
            page, total = await self._payables.ledger(
                tenant_id, vendor_id=vendor_id, at_to=end, limit=200, offset=offset
            )
            rows += page
            offset += len(page)
            if not page or offset >= total or offset >= 20000:
                break
        rows.sort(key=lambda r: (r.at, str(r.id)))
        first = (
            datetime.combine(start, datetime.min.time(), tzinfo=rows[0].at.tzinfo) if rows else None
        )
        opening = sum(r.amount for r in rows if first is not None and r.at < first)
        balance = opening
        lines: list[StatementLine] = []
        billed = paid = credited = 0
        for row in rows:
            if first is not None and row.at < first:
                continue
            if row.at.date() > end + timedelta(days=0):
                continue
            balance += row.amount
            if row.kind == "bill":
                billed += row.amount
            elif row.kind == "payment":
                paid -= row.amount
            elif row.kind in ("credit", "credit_applied"):
                credited -= row.amount
            lines.append(
                StatementLine(row.at, row.kind, row.amount, balance, row.note, row.bill_id)
            )
        return Statement(
            vendor_id, start, end, opening, balance, tuple(lines), billed, paid, credited
        )


def reasons() -> dict[str, str]:
    return dict(ADJUSTMENT_REASONS)
