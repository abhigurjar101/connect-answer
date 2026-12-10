"""The payables use cases: vendors, purchase orders and receiving, bills and the
three-way match, approval, payments, credits, the ledger, balances and aging.

Who may do it is decided before the call, by the route's permission; the approval limits
and the two-people rule are decided here, from the settings and the person's role. Every
call names the organization; a record of another organization is answered as not found.
`_move_po` and `_move_bill` are the only ways a status changes, with a history line. This
system moves no money: a payment is what a person reports they paid.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from uuid import UUID, uuid4

from connect.integrations.ports import (
    NotConnected,
    OutsideSystemError,
    Shipper,
    VendorOrder,
    VendorOrdering,
    VendorOrderLine,
)
from connect.modules.payables.application.ports import (
    BillChecks,
    BillQuery,
    BillSort,
    CreditQuery,
    CreditSort,
    Inventory,
    ItemFacts,
    LedgerQuery,
    Members,
    NeedsYou,
    PayablesStore,
    PaymentQuery,
    PaymentSort,
    PoQuery,
    PoSort,
    PurchaseQuery,
    PurchaseSort,
    VendorQuery,
    VendorSort,
)
from connect.modules.payables.domain.errors import ApprovalRefused
from connect.modules.payables.domain.matching import BUCKETS, aging, match
from connect.modules.payables.domain.records import (
    MAX_LINES,
    MAX_TRACKING,
    PO_BILLABLE,
    POSTED,
    Address,
    Bill,
    BillLine,
    BillPatient,
    BillStatus,
    Credit,
    LedgerKind,
    LedgerRow,
    Payment,
    PaymentLine,
    PaymentMethod,
    PoLine,
    PoStatus,
    Purchase,
    PurchaseLine,
    PurchaseOrder,
    PurchaseStatus,
    Receipt,
    ReceiptLine,
    RecordKind,
    SentVia,
    Settings,
    StatusMove,
    Vendor,
    VendorItem,
    carrier_of,
    check_amount,
    check_bill_move,
    check_po_move,
    check_purchase_move,
    check_quantity,
    check_settings,
    check_units_per,
    clean_currency,
    clean_email,
    clean_modifiers,
    clean_patient,
    clean_secret_ref,
    clean_text,
    may_approve,
    stock_cost,
    stock_units,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    ValidationError,
)
from connect.platform.common.time import utcnow

MAX_PAGE = 200
MISMATCH = "payables_mismatch"
"""The kind of "Needs you" item payables raises."""
PO_SERIES = "purchase_order"
PURCHASE_SERIES = "purchase"


@dataclass(frozen=True, slots=True)
class VendorDraft:
    name: str
    code: str = ""
    email: str = ""
    phone: str = ""
    addresses: tuple[Address, ...] = ()
    terms_days: int = 30
    currency: str = "USD"
    tax_form_received: bool = False
    remittance_note: str = ""
    remittance_secret_ref: str = ""
    active: bool = True


@dataclass(frozen=True, slots=True)
class PoLineDraft:
    quantity: int
    unit_cost: int
    """Per purchase unit."""
    item_id: UUID | None = None
    description: str = ""
    units_per: int | None = None
    """Stock units in one purchase unit; None: the vendor's catalog line, else the
    item's own."""
    purchase_unit: str | None = None


@dataclass(frozen=True, slots=True)
class PurchaseLineDraft:
    quantity: int
    unit_cost: int
    """Per purchase unit."""
    item_id: UUID | None = None
    description: str = ""
    units_per: int | None = None
    purchase_unit: str | None = None
    lot: str = ""
    expires_on: date | None = None
    serials: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TrackingAnswer:
    """Where one tracking number's parcel is, as the carrier says; or why it is not
    known."""

    number: str
    carrier: str
    status: str = ""
    """label_created, in_transit, out_for_delivery, delivered, exception, returned;
    blank when not known."""
    detail: str = ""
    place: str = ""
    at: datetime | None = None
    delivered_at: datetime | None = None
    problem: str = ""
    """Why there is no answer, in plain words."""


@dataclass(frozen=True, slots=True)
class VendorItemDraft:
    item_id: UUID
    unit_cost: int
    currency: str = ""
    """Empty: the vendor's currency."""
    vendor_part_number: str = ""
    minimum_order: int = 1
    preferred: bool = False
    active: bool = True
    notes: str = ""
    purchase_unit: str = ""
    units_per_purchase: int | None = None
    """None: the item's own purchase unit."""


@dataclass(frozen=True, slots=True)
class ReceiveDraft:
    po_line_id: UUID
    quantity: int
    lot: str = ""
    expires_on: date | None = None
    serials: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class BillLineDraft:
    quantity: int
    unit_cost: int
    description: str = ""
    po_line_id: UUID | None = None
    modifiers: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class VendorBalance:
    vendor_id: UUID
    owed: int
    """Everything in the ledger for the vendor: approved bills less payments and credits."""
    unapplied_credits: int
    buckets: Mapping[str, int]
    """The open balance of approved bills by days past due."""


@dataclass(frozen=True, slots=True)
class AgingRow:
    vendor: Vendor
    buckets: Mapping[str, int]
    unapplied_credits: int

    @property
    def total(self) -> int:
        return sum(self.buckets.values())


def _search(q: str) -> str:
    return " ".join(q.split())[:80]


def _page(limit: int, offset: int) -> tuple[int, int]:
    return max(1, min(limit, MAX_PAGE)), max(0, offset)


def _dates(start: date | None, end: date | None) -> None:
    if start is not None and end is not None and end < start:
        raise ValidationError("the end of the dates is before their start")


class PayablesService:
    def __init__(
        self,
        store: PayablesStore,
        *,
        inventory: Inventory,
        members: Members,
        queue: NeedsYou | None = None,
        ordering: VendorOrdering | None = None,
        checks: BillChecks | None = None,
        shipper: Shipper | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._checks = checks
        self._store = store
        self._inventory = inventory
        self._members = members
        self._queue = queue
        self._ordering = ordering
        self._shipper = shipper
        self._now = now
        self._new_id = new_id

    def today(self) -> date:
        return self._now().date()

    # ---- settings ---------------------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> Settings:
        return await self._store.settings(tenant_id) or Settings(tenant_id=tenant_id)

    async def save_settings(self, tenant_id: UUID, by: UUID, settings: Settings) -> Settings:
        saved = check_settings(
            replace(
                settings,
                tenant_id=tenant_id,
                currency=clean_currency(settings.currency),
                updated_at=self._now(),
                updated_by=by,
            )
        )
        await self._store.save_settings(saved)
        return saved

    # ---- vendors ----------------------------------------------------------------------

    async def vendors(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        active: bool | None = None,
        created_from: date | None = None,
        created_to: date | None = None,
        sort: VendorSort = "name",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Vendor], int]:
        _dates(created_from, created_to)
        size, start = _page(limit, offset)
        return await self._store.vendors(
            tenant_id,
            VendorQuery(_search(q), active, created_from, created_to, sort, size, start),
        )

    async def vendor(self, tenant_id: UUID, vendor_id: UUID) -> Vendor:
        found = await self._store.get_vendor(tenant_id, vendor_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that vendor is not in your records")
        return found

    def _cleaned(self, base: Vendor, draft: VendorDraft) -> Vendor:
        name = clean_text(draft.name, 200, "a name")
        if not name:
            raise ValidationError("give the vendor's name")
        if not 0 <= draft.terms_days <= 365:
            raise ValidationError("payment terms are 0 to 365 days")
        if len(draft.addresses) > 5:
            raise ValidationError("at most five addresses")
        note = draft.remittance_note.strip()
        if len(note) > 2000:
            raise ValidationError("a remittance note is at most 2,000 characters")
        if sum(ch.isdigit() for ch in note) >= 8:
            raise ValidationError(
                "keep bank account numbers out of the note: put them in the secret store"
                " and give the secret's name"
            )
        return replace(
            base,
            name=name,
            code=clean_text(draft.code, 40, "a code"),
            email=clean_email(draft.email),
            phone=clean_text(draft.phone, 25, "a phone number"),
            addresses=tuple(
                Address(
                    kind=a.kind,
                    line1=clean_text(a.line1, 120, "an address line"),
                    line2=clean_text(a.line2, 120, "an address line"),
                    city=clean_text(a.city, 60, "a city"),
                    region=clean_text(a.region, 60, "a region"),
                    postal_code=clean_text(a.postal_code, 20, "a postal code"),
                    country=clean_text(a.country, 60, "a country"),
                )
                for a in draft.addresses
            ),
            terms_days=draft.terms_days,
            currency=clean_currency(draft.currency),
            tax_form_received=draft.tax_form_received,
            remittance_note=note,
            remittance_secret_ref=clean_secret_ref(draft.remittance_secret_ref),
            active=draft.active,
            updated_at=self._now(),
        )

    async def add_vendor(
        self, tenant_id: UUID, by: UUID, draft: VendorDraft, *, legacy_id: str | None = None
    ) -> Vendor:
        now = self._now()
        vendor = self._cleaned(
            Vendor(
                id=self._new_id(),
                tenant_id=tenant_id,
                name="",
                created_at=now,
                updated_at=now,
                created_by=by,
                source="legacy" if legacy_id else "person",
                legacy_id=legacy_id or None,
            ),
            replace(draft, active=True),
        )
        await self._store.add_vendor(vendor)
        await self._history("vendor", vendor.id, tenant_id, None, "active", by=by, reason="added")
        return vendor

    async def change_vendor(
        self, tenant_id: UUID, vendor_id: UUID, draft: VendorDraft, *, by: UUID | None = None
    ) -> Vendor:
        """Bank details are never kept: the note is checked for long numbers. The audit
        keeps which details changed, never their values."""
        before = await self.vendor(tenant_id, vendor_id)
        changed = self._cleaned(before, draft)
        await self._store.save_vendor(changed)
        fields = _vendor_changes(before, changed)
        if fields:
            await self._history(
                "vendor",
                vendor_id,
                tenant_id,
                _active_word(before.active),
                _active_word(changed.active),
                by=by,
                reason="changed: " + ", ".join(fields),
            )
        return changed

    async def _live_vendor(self, tenant_id: UUID, vendor_id: UUID) -> Vendor:
        vendor = await self.vendor(tenant_id, vendor_id)
        if not vendor.active:
            raise ValidationError("that vendor is switched off")
        return vendor

    # ---- history ----------------------------------------------------------------------

    async def _history(
        self,
        kind: RecordKind,
        record_id: UUID,
        tenant_id: UUID,
        before: str | None,
        to: str,
        *,
        by: UUID | None,
        reason: str = "",
        origin: str = "person",
    ) -> None:
        await self._store.add_move(
            StatusMove(
                id=self._new_id(),
                tenant_id=tenant_id,
                record_kind=kind,
                record_id=record_id,
                from_status=before,
                to_status=to,
                at=self._now(),
                by_user=by,
                origin="person" if origin == "person" else "system",
                reason=reason,
            )
        )

    async def history(self, tenant_id: UUID, kind: RecordKind, record_id: UUID) -> list[StatusMove]:
        if kind == "purchase_order":
            await self.po(tenant_id, record_id)
        elif kind == "purchase":
            await self.purchase(tenant_id, record_id)
        elif kind == "vendor":
            await self.vendor(tenant_id, record_id)
        else:
            await self.bill(tenant_id, record_id)
        return await self._store.moves(tenant_id, kind, record_id)

    async def _role(self, tenant_id: UUID, user_id: UUID) -> str | None:
        return await self._members.role(tenant_id, user_id)

    # ---- purchase orders --------------------------------------------------------------

    async def pos(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        statuses: Collection[PoStatus] = (),
        vendor_id: UUID | None = None,
        created_from: date | None = None,
        created_to: date | None = None,
        sort: PoSort = "-created_at",
        limit: int = 50,
        offset: int = 0,
        item_id: UUID | None = None,
    ) -> tuple[list[PurchaseOrder], int]:
        _dates(created_from, created_to)
        size, start = _page(limit, offset)
        return await self._store.pos(
            tenant_id,
            PoQuery(
                _search(q),
                tuple(statuses),
                vendor_id,
                created_from,
                created_to,
                sort,
                size,
                start,
                item_id,
            ),
        )

    async def po(self, tenant_id: UUID, po_id: UUID) -> PurchaseOrder:
        found = await self._store.get_po(tenant_id, po_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that purchase order is not in your records")
        return found

    async def _locked_po(self, tenant_id: UUID, po_id: UUID) -> PurchaseOrder:
        found = await self._store.lock_po(tenant_id, po_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that purchase order is not in your records")
        return found

    async def _po_lines(
        self, tenant_id: UUID, drafts: Sequence[PoLineDraft], vendor_id: UUID
    ) -> tuple[PoLine, ...]:
        if not drafts:
            raise ValidationError("a purchase order needs at least one line")
        if len(drafts) > MAX_LINES:
            raise ValidationError(f"at most {MAX_LINES} lines")
        lines: list[PoLine] = []
        for number, draft in enumerate(drafts, start=1):
            description = clean_text(draft.description, 200, "a description")
            part_number = ""
            unit, units_per = "", 1
            if draft.item_id is not None:
                item = await self._stock_item(tenant_id, number, draft.item_id)
                description = description or f"{item.code} {item.name}"[:200]
                listed = await self._store.vendor_item_for(tenant_id, vendor_id, item.id)
                if listed is not None:
                    part_number = listed.vendor_part_number
                unit, units_per = self._buying(item, listed, draft.purchase_unit, draft.units_per)
            elif not description:
                raise ValidationError(f"line {number}: describe what is ordered")
            lines.append(
                PoLine(
                    id=self._new_id(),
                    line_no=number,
                    quantity=check_quantity(draft.quantity),
                    unit_cost=check_amount(draft.unit_cost),
                    item_id=draft.item_id,
                    description=description,
                    vendor_part_number=part_number,
                    purchase_unit=unit,
                    units_per=units_per,
                )
            )
        check_amount(sum(line.amount for line in lines))
        return tuple(lines)

    async def _stock_item(self, tenant_id: UUID, number: int, item_id: UUID) -> ItemFacts:
        item = await self._inventory.item(tenant_id, item_id)
        if item is None:
            raise ValidationError(f"line {number}: that item is not in inventory")
        if not item.active:
            raise ValidationError(f"line {number}: {item.code} is switched off")
        return item

    @staticmethod
    def _buying(
        item: ItemFacts,
        listed: VendorItem | None,
        unit: str | None,
        units_per: int | None,
    ) -> tuple[str, int]:
        """What a line's quantity counts and how many stock units one holds: as given,
        else the vendor's catalog line, else the item's own purchase unit."""
        if units_per is not None:
            per = check_units_per(units_per)
            name = clean_text(unit or "", 20, "a purchase unit")
        elif listed is not None and listed.units_per_purchase is not None:
            per = listed.units_per_purchase
            name = listed.purchase_unit
        else:
            per = item.units_per_purchase
            name = item.purchase_unit
        if per == 1 and not name:
            return "", 1
        return name or (item.unit if per == 1 else f"pack of {per}"), per

    async def add_po(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        vendor_id: UUID,
        lines: Sequence[PoLineDraft],
        currency: str | None = None,
        expected_on: date | None = None,
        notes: str = "",
        copied_from: UUID | None = None,
    ) -> PurchaseOrder:
        vendor = await self._live_vendor(tenant_id, vendor_id)
        number = await self._store.next_number(tenant_id, PO_SERIES)
        now = self._now()
        po = PurchaseOrder(
            id=self._new_id(),
            tenant_id=tenant_id,
            number=f"PO-{number:06d}",
            vendor_id=vendor.id,
            status="draft",
            currency=clean_currency(currency or vendor.currency),
            created_at=now,
            updated_at=now,
            lines=await self._po_lines(tenant_id, lines, vendor.id),
            expected_on=expected_on,
            notes=clean_text(notes, 1000, "the notes"),
            created_by=by,
            copied_from=copied_from,
        )
        await self._store.add_po(po)
        await self._history("purchase_order", po.id, tenant_id, None, "draft", by=by)
        return po

    async def change_po(
        self,
        tenant_id: UUID,
        po_id: UUID,
        *,
        lines: Sequence[PoLineDraft],
        expected_on: date | None = None,
        notes: str = "",
    ) -> PurchaseOrder:
        found = await self._locked_po(tenant_id, po_id)
        if found.status != "draft":
            raise ConflictError("only a draft purchase order is changed")
        changed = replace(
            found,
            lines=await self._po_lines(tenant_id, lines, found.vendor_id),
            expected_on=expected_on,
            notes=clean_text(notes, 1000, "the notes"),
            updated_at=self._now(),
        )
        await self._store.save_po(changed, lines=True)
        return changed

    async def _move_po(
        self,
        po: PurchaseOrder,
        to: PoStatus,
        *,
        by: UUID | None,
        reason: str = "",
        origin: str = "person",
        changed: PurchaseOrder | None = None,
    ) -> PurchaseOrder:
        cleaned = check_po_move(po.status, to, reason)
        moved = replace(changed or po, status=to, status_reason=cleaned, updated_at=self._now())
        await self._store.save_po(moved, lines=changed is not None)
        await self._history(
            "purchase_order",
            po.id,
            po.tenant_id,
            po.status,
            to,
            by=by,
            reason=cleaned,
            origin=origin,
        )
        return moved

    async def approve_po(self, tenant_id: UUID, by: UUID, po_id: UUID) -> PurchaseOrder:
        """Within the approver's role limit from the settings."""
        po = await self._locked_po(tenant_id, po_id)
        settings = await self.settings(tenant_id)
        if not may_approve(settings, await self._role(tenant_id, by), po.total, po.currency):
            raise ApprovalRefused("this order is above what your role may approve")
        return await self._move_po(
            po, "approved", by=by, changed=replace(po, approved_by=by, approved_at=self._now())
        )

    async def move_po(
        self, tenant_id: UUID, by: UUID, po_id: UUID, to: PoStatus, reason: str = ""
    ) -> PurchaseOrder:
        """Sent (the order went to the vendor, by whatever means), closed or cancelled.
        Approving has its own call; receiving moves the rest."""
        if to not in ("sent", "closed", "cancelled"):
            raise ValidationError("a person sends, closes or cancels a purchase order")
        po = await self._locked_po(tenant_id, po_id)
        if to == "cancelled" and any(line.received for line in po.lines):
            raise ConflictError("something was received: close the order instead")
        if to == "sent":
            return await self._move_po(
                po, to, by=by, reason=reason, changed=replace(po, sent_via="other")
            )
        return await self._move_po(po, to, by=by, reason=reason)

    async def copy_po(self, tenant_id: UUID, by: UUID, po_id: UUID) -> PurchaseOrder:
        """Order again: a new draft with the same vendor, lines and notes. Costs are the
        vendor's catalog cost where it has the item, else the old order's."""
        found = await self.po(tenant_id, po_id)
        drafts: list[PoLineDraft] = []
        for line in found.lines:
            cost = line.unit_cost
            if line.item_id is not None:
                listed = await self._store.vendor_item_for(tenant_id, found.vendor_id, line.item_id)
                if listed is not None and listed.active and listed.currency == found.currency:
                    cost = listed.unit_cost
            drafts.append(
                PoLineDraft(
                    quantity=line.quantity,
                    unit_cost=cost,
                    item_id=line.item_id,
                    description=line.description,
                )
            )
        return await self.add_po(
            tenant_id,
            by,
            vendor_id=found.vendor_id,
            lines=drafts,
            currency=found.currency,
            notes=found.notes,
            copied_from=found.id,
        )

    async def send_po(
        self,
        tenant_id: UUID,
        by: UUID,
        po_id: UUID,
        *,
        via: SentVia,
        to: str = "",
        reference: str = "",
    ) -> PurchaseOrder:
        """Send an approved order to its vendor. By email, EDI or the vendor's portal it
        goes through the `VendorOrdering` port; "other" is a person saying they sent it
        (by phone or on paper). Sending twice sends once."""
        po = await self._locked_po(tenant_id, po_id)
        if po.status != "approved":
            raise ConflictError("only an approved purchase order is sent")
        vendor = await self.vendor(tenant_id, po.vendor_id)
        target = clean_text(to, 254, "where it is sent")
        ref = clean_text(reference, 120, "a reference")
        if via == "email":
            target = clean_email(target or vendor.email)
            if not target:
                raise ValidationError("give the vendor's email address")
        if via in ("email", "edi", "portal"):
            if self._ordering is None:
                raise ConflictError(
                    f"sending by {via} is not set up: send it another way and record it"
                )
            order = VendorOrder(
                number=po.number,
                vendor_name=vendor.name,
                currency=po.currency,
                lines=tuple(
                    VendorOrderLine(
                        line_no=line.line_no,
                        description=line.description,
                        quantity=line.quantity,
                        unit_cost=line.unit_cost,
                        vendor_part_number=line.vendor_part_number,
                    )
                    for line in po.lines
                ),
                total=po.total,
                expected_on=po.expected_on,
                notes=po.notes,
            )
            try:
                receipt = self._ordering.send(
                    order, method=via, to=target, idempotency_key=f"po-send:{po.id}"
                )
            except NotConnected as error:
                raise ConflictError(
                    f"sending by {via} is not set up: send it another way and record it"
                ) from error
            except OutsideSystemError as error:
                raise ConflictError(f"the order was not sent by {via}: try again") from error
            target, ref = receipt.sent_to, receipt.reference
        changed = replace(po, sent_via=via, sent_to=target, sent_reference=ref)
        return await self._move_po(po, "sent", by=by, changed=changed)

    async def set_tracking(
        self, tenant_id: UUID, po_id: UUID, numbers: Sequence[str]
    ) -> PurchaseOrder:
        """The carriers' tracking numbers of what is on its way, replaced as a whole."""
        po = await self._locked_po(tenant_id, po_id)
        if po.status not in ("approved", "sent", "partly_received"):
            raise ConflictError("tracking is kept while the order is on its way")
        cleaned = tuple(
            dict.fromkeys(n for n in (clean_text(x, 60, "a tracking number") for x in numbers) if n)
        )
        if len(cleaned) > MAX_TRACKING:
            raise ValidationError(f"at most {MAX_TRACKING} tracking numbers")
        changed = replace(po, tracking=cleaned, updated_at=self._now())
        await self._store.save_po(changed, lines=False)
        return changed

    async def on_order(self, tenant_id: UUID, item_ids: Sequence[UUID]) -> dict[UUID, int]:
        return await self._store.on_order(tenant_id, item_ids)

    # ---- vendors' catalogs ------------------------------------------------------------

    async def vendor_items(
        self,
        tenant_id: UUID,
        *,
        vendor_id: UUID | None = None,
        item_id: UUID | None = None,
        active_only: bool = False,
    ) -> list[VendorItem]:
        if vendor_id is not None:
            await self.vendor(tenant_id, vendor_id)
        return await self._store.vendor_items(
            tenant_id, vendor_id=vendor_id, item_id=item_id, active_only=active_only
        )

    async def _vendor_item(self, tenant_id: UUID, vendor_item_id: UUID) -> VendorItem:
        found = await self._store.get_vendor_item(tenant_id, vendor_item_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that catalog line is not in your records")
        return found

    def _catalog_line(self, base: VendorItem, draft: VendorItemDraft, vendor: Vendor) -> VendorItem:
        if not 1 <= draft.minimum_order <= 1_000_000:
            raise ValidationError("the least a vendor sells is 1 to 1,000,000")
        return replace(
            base,
            unit_cost=check_amount(draft.unit_cost),
            currency=clean_currency(draft.currency or vendor.currency),
            vendor_part_number=clean_text(draft.vendor_part_number, 60, "a part number"),
            minimum_order=draft.minimum_order,
            preferred=draft.preferred and draft.active,
            active=draft.active,
            notes=clean_text(draft.notes, 500, "the notes"),
            purchase_unit=clean_text(draft.purchase_unit, 20, "a purchase unit")
            if draft.units_per_purchase is not None
            else "",
            units_per_purchase=check_units_per(draft.units_per_purchase)
            if draft.units_per_purchase is not None
            else None,
            updated_at=self._now(),
        )

    async def add_vendor_item(
        self, tenant_id: UUID, by: UUID, vendor_id: UUID, draft: VendorItemDraft
    ) -> VendorItem:
        """An item the vendor sells. Once per vendor and item; one preferred vendor per item."""
        vendor = await self.vendor(tenant_id, vendor_id)
        item = await self._inventory.item(tenant_id, draft.item_id)
        if item is None:
            raise ValidationError("that item is not in inventory")
        now = self._now()
        line = self._catalog_line(
            VendorItem(
                id=self._new_id(),
                tenant_id=tenant_id,
                vendor_id=vendor.id,
                item_id=item.id,
                unit_cost=0,
                currency=vendor.currency,
                created_at=now,
                updated_at=now,
                created_by=by,
            ),
            draft,
            vendor,
        )
        await self._store.add_vendor_item(line)
        return line

    async def change_vendor_item(
        self, tenant_id: UUID, vendor_item_id: UUID, draft: VendorItemDraft
    ) -> VendorItem:
        """The item of a catalog line is fixed: add another line for another item."""
        found = await self._vendor_item(tenant_id, vendor_item_id)
        if draft.item_id != found.item_id:
            raise ValidationError("a catalog line keeps its item")
        vendor = await self.vendor(tenant_id, found.vendor_id)
        changed = self._catalog_line(found, draft, vendor)
        await self._store.save_vendor_item(changed)
        return changed

    async def receipts(self, tenant_id: UUID, po_id: UUID) -> list[Receipt]:
        await self.po(tenant_id, po_id)
        return await self._store.receipts(tenant_id, po_id)

    async def receive(
        self,
        tenant_id: UUID,
        by: UUID,
        po_id: UUID,
        *,
        key: str,
        lines: Sequence[ReceiveDraft],
        location_id: UUID | None = None,
        received_on: date | None = None,
    ) -> Receipt:
        """Goods came in against a sent order. Stock lines come into inventory through
        its own service. The same key twice gives back the first receipt and changes
        nothing."""
        cleaned_key = key.strip()
        if not 8 <= len(cleaned_key) <= 100:
            raise ValidationError("a receipt key is 8 to 100 characters")
        po = await self._locked_po(tenant_id, po_id)
        earlier = await self._store.receipt_by_key(tenant_id, cleaned_key)
        if earlier is not None:
            if earlier.po_id != po.id:
                raise ConflictError("that receipt key was used for another purchase order")
            return earlier
        if po.status not in ("sent", "partly_received"):
            raise ConflictError("goods are received only against a sent purchase order")
        if not lines:
            raise ValidationError("say what was received")
        day = received_on or self.today()
        if day > self.today():
            raise ValidationError("a receipt cannot be in the future")
        by_line = {line.id: line for line in po.lines}
        seen: set[UUID] = set()
        kept: list[ReceiptLine] = []
        received = dict.fromkeys(by_line, 0)
        for draft in lines:
            line = by_line.get(draft.po_line_id)
            if line is None:
                raise ValidationError("that line is not on the purchase order")
            if line.id in seen:
                raise ValidationError(f"line {line.line_no} is given twice")
            seen.add(line.id)
            quantity = check_quantity(draft.quantity)
            if line.received + quantity > line.quantity:
                raise ValidationError(
                    f"line {line.line_no}: {line.quantity - line.received} are still to come"
                )
            movements: list[UUID] = []
            if line.item_id is not None:
                if location_id is None:
                    raise ValidationError("say where the stock was put")
                movements = await self._inventory.receive(
                    tenant_id,
                    by,
                    item_id=line.item_id,
                    location_id=location_id,
                    quantity=stock_units(quantity, line.units_per),
                    lot=draft.lot,
                    expires_on=draft.expires_on,
                    serials=draft.serials,
                    reason=f"Received on {po.number}"
                    + (f" ({quantity} {line.purchase_unit})" if line.units_per > 1 else ""),
                )
                await self._inventory.record_cost(
                    tenant_id,
                    by,
                    item_id=line.item_id,
                    unit_cost=stock_cost(line.unit_cost, line.units_per),
                    currency=po.currency,
                )
            received[line.id] = quantity
            kept.append(
                ReceiptLine(
                    id=self._new_id(),
                    po_line_id=line.id,
                    quantity=quantity,
                    lot=clean_text(draft.lot, 60, "a lot"),
                    expires_on=draft.expires_on,
                    serials=tuple(draft.serials),
                    movement_ids=tuple(movements),
                )
            )
        receipt = Receipt(
            id=self._new_id(),
            tenant_id=tenant_id,
            po_id=po.id,
            idempotency_key=cleaned_key,
            received_on=day,
            created_at=self._now(),
            lines=tuple(kept),
            location_id=location_id,
            by_user=by,
        )
        await self._store.add_receipt(receipt)
        changed = replace(
            po,
            lines=tuple(
                replace(line, received=line.received + received[line.id]) for line in po.lines
            ),
        )
        done = all(line.received >= line.quantity for line in changed.lines)
        to: PoStatus = "received" if done else "partly_received"
        if to != po.status:
            await self._move_po(po, to, by=by, origin="system", changed=changed)
        else:
            await self._store.save_po(replace(changed, updated_at=self._now()), lines=True)
        return receipt

    # ---- bills ------------------------------------------------------------------------

    async def bills(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        statuses: Collection[BillStatus] = (),
        vendor_id: UUID | None = None,
        po_id: UUID | None = None,
        bill_from: date | None = None,
        bill_to: date | None = None,
        due_from: date | None = None,
        due_to: date | None = None,
        sort: BillSort = "-bill_date",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Bill], int]:
        _dates(bill_from, bill_to)
        _dates(due_from, due_to)
        size, start = _page(limit, offset)
        return await self._store.bills(
            tenant_id,
            BillQuery(
                _search(q),
                tuple(statuses),
                vendor_id,
                po_id,
                bill_from,
                bill_to,
                due_from,
                due_to,
                sort,
                size,
                start,
            ),
        )

    async def bill(self, tenant_id: UUID, bill_id: UUID) -> Bill:
        found = await self._store.get_bill(tenant_id, bill_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that bill is not in your records")
        return found

    async def _locked_bill(self, tenant_id: UUID, bill_id: UUID) -> Bill:
        found = await self._store.lock_bill(tenant_id, bill_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that bill is not in your records")
        return found

    async def bill_balance(self, tenant_id: UUID, bill_id: UUID) -> int:
        await self.bill(tenant_id, bill_id)
        return await self._store.bill_balance(tenant_id, bill_id)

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
        patient: BillPatient | None = None,
    ) -> Bill:
        vendor = await self._live_vendor(tenant_id, vendor_id)
        number = clean_text(invoice_number, 60, "a bill number")
        if not number:
            raise ValidationError("give the vendor's bill number")
        if bill_date > self.today() + timedelta(days=1):
            raise ValidationError("a bill date cannot be in the future")
        due = due_date or bill_date + timedelta(days=vendor.terms_days)
        if due < bill_date:
            raise ValidationError("a bill is due on or after its date")
        if not lines:
            raise ValidationError("a bill needs at least one line")
        if len(lines) > MAX_LINES:
            raise ValidationError(f"at most {MAX_LINES} lines")
        po: PurchaseOrder | None = None
        if po_id is not None:
            po = await self.po(tenant_id, po_id)
            if po.vendor_id != vendor.id:
                raise ValidationError("that purchase order is another vendor's")
            if po.status not in PO_BILLABLE:
                raise ValidationError("that purchase order is not approved")
        order_lines = {line.id for line in po.lines} if po else set[UUID]()
        kept: list[BillLine] = []
        for position, draft in enumerate(lines, start=1):
            if draft.po_line_id is not None and draft.po_line_id not in order_lines:
                raise ValidationError(f"line {position} names a line of no purchase order here")
            description = clean_text(draft.description, 200, "a description")
            if not description and draft.po_line_id is None:
                raise ValidationError(f"line {position}: describe what is billed")
            kept.append(
                BillLine(
                    id=self._new_id(),
                    line_no=position,
                    quantity=check_quantity(draft.quantity),
                    unit_cost=check_amount(draft.unit_cost),
                    description=description,
                    po_line_id=draft.po_line_id,
                    modifiers=clean_modifiers(draft.modifiers),
                )
            )
        now = self._now()
        bill = Bill(
            id=self._new_id(),
            tenant_id=tenant_id,
            vendor_id=vendor.id,
            invoice_number=number,
            bill_date=bill_date,
            due_date=due,
            currency=clean_currency(currency or (po.currency if po else vendor.currency)),
            status="entered",
            created_at=now,
            updated_at=now,
            lines=tuple(kept),
            po_id=po.id if po else None,
            notes=clean_text(notes, 1000, "the notes"),
            entered_by=by,
            patient=clean_patient(patient, self.today()),
        )
        check_amount(bill.total, positive=True)
        await self._store.add_bill(bill)
        await self._history("bill", bill.id, tenant_id, None, "entered", by=by)
        return bill

    async def _move_bill(
        self,
        bill: Bill,
        to: BillStatus,
        *,
        by: UUID | None,
        reason: str = "",
        origin: str = "person",
        changed: Bill | None = None,
    ) -> Bill:
        cleaned = check_bill_move(bill.status, to, reason)
        moved = replace(changed or bill, status=to, status_reason=cleaned, updated_at=self._now())
        await self._store.save_bill(moved)
        await self._history(
            "bill", bill.id, bill.tenant_id, bill.status, to, by=by, reason=cleaned, origin=origin
        )
        return moved

    async def match_bill(self, tenant_id: UUID, by: UUID, bill_id: UUID) -> Bill:
        """The three-way match. A match moves the bill to matched; anything wrong is kept
        on the bill and raised once as a "Needs you" item."""
        bill = await self._locked_bill(tenant_id, bill_id)
        if bill.status != "entered":
            raise ConflictError(f"the bill is already {bill.status}")
        settings = await self.settings(tenant_id)
        po = await self._store.get_po(tenant_id, bill.po_id) if bill.po_id else None
        elsewhere = (
            await self._store.billed_quantities(tenant_id, po.id, except_bill=bill.id) if po else {}
        )
        issues = tuple(match(bill, po, elsewhere, settings))
        if not issues:
            return await self._move_bill(
                bill,
                "matched",
                by=by,
                reason="order, receipt and bill agree" if po else "",
                changed=replace(bill, issues=()),
            )
        changed = replace(bill, issues=issues, updated_at=self._now())
        if not bill.alerted or bill.issues != issues:
            if settings.alerts and self._queue is not None:
                await self._queue.raise_item(
                    changed,
                    MISMATCH,
                    f"Bill {bill.invoice_number} does not match: {'; '.join(issues)}"[:500],
                )
            changed = replace(changed, alerted=True)
        await self._store.save_bill(changed)
        return changed

    async def accept_bill(self, tenant_id: UUID, by: UUID, bill_id: UUID, reason: str) -> Bill:
        """A person with approval rights takes a bill that does not match (or names no
        purchase order) as it is, saying why."""
        bill = await self._locked_bill(tenant_id, bill_id)
        if bill.status != "entered":
            raise ConflictError(f"the bill is already {bill.status}")
        cleaned = clean_text(reason, 500, "a reason")
        if not cleaned:
            raise ValidationError("say why the bill is taken as it is")
        return await self._move_bill(bill, "matched", by=by, reason=f"Accepted: {cleaned}")

    async def approve_bill(self, tenant_id: UUID, by: UUID, bill_id: UUID) -> Bill:
        """Within the approver's role limit, and by someone other than the person who
        entered it above the settings' amount. The bill counts in the ledger from now."""
        bill = await self._locked_bill(tenant_id, bill_id)
        settings = await self.settings(tenant_id)
        if bill.status != "matched":
            raise ConflictError(f"only a matched bill is approved; this one is {bill.status}")
        if self._checks is not None:
            unmet = await self._checks.unmet(bill)
            if unmet:
                raise ValidationError(f"the organization's invoice rules need: {'; '.join(unmet)}")
        if bill.total <= 0:
            raise ConflictError("nothing is owed on this bill: close it without a payable")
        if bill.total > settings.same_person_limit and bill.entered_by == by:
            raise ApprovalRefused("someone other than the person who entered the bill approves it")
        if not may_approve(settings, await self._role(tenant_id, by), bill.total, bill.currency):
            raise ApprovalRefused("this bill is above what your role may approve")
        now = self._now()
        moved = await self._move_bill(
            bill, "approved", by=by, changed=replace(bill, approved_by=by, approved_at=now)
        )
        await self._store.add_rows(
            [
                self._row(
                    "bill", moved, moved.total, bill_id=moved.id, by=by, note=moved.invoice_number
                )
            ]
        )
        return moved

    async def adjust_bill(self, tenant_id: UUID, bill_id: UUID, amount: int) -> Bill:
        """Takes an adjustment off what is owed on a bill not yet approved. Nothing below
        zero is owed. The reason is kept by the caller."""
        bill = await self._locked_bill(tenant_id, bill_id)
        if bill.status not in ("entered", "matched"):
            raise ConflictError(f"a bill that is {bill.status} is not adjusted")
        check_amount(amount, positive=True)
        if amount > bill.total:
            raise ValidationError("an adjustment cannot be more than what is owed")
        changed = replace(bill, adjusted=bill.adjusted + amount, updated_at=self._now())
        await self._store.save_bill(changed)
        return changed

    async def close_bill(self, tenant_id: UUID, by: UUID, bill_id: UUID, reason: str) -> Bill:
        """An invoice settled with no payable: it never counts in the ledger."""
        bill = await self._locked_bill(tenant_id, bill_id)
        return await self._move_bill(bill, "closed", by=by, reason=reason)

    def _row(
        self,
        kind: LedgerKind,
        on: Bill | Payment | Credit,
        amount: int,
        *,
        posting_id: UUID | None = None,
        bill_id: UUID | None = None,
        payment_id: UUID | None = None,
        credit_id: UUID | None = None,
        reverses_id: UUID | None = None,
        by: UUID | None = None,
        note: str = "",
    ) -> LedgerRow:
        return LedgerRow(
            id=self._new_id(),
            tenant_id=on.tenant_id,
            posting_id=posting_id or self._new_id(),
            at=self._now(),
            kind=kind,
            vendor_id=on.vendor_id,
            amount=amount,
            currency=on.currency,
            bill_id=bill_id,
            payment_id=payment_id,
            credit_id=credit_id,
            reverses_id=reverses_id,
            note=note[:200],
            by_user=by,
        )

    async def schedule_bill(self, tenant_id: UUID, by: UUID, bill_id: UUID, pay_on: date) -> Bill:
        bill = await self._locked_bill(tenant_id, bill_id)
        if pay_on < self.today():
            raise ValidationError("a payment is scheduled for today or later")
        return await self._move_bill(
            bill,
            "scheduled",
            by=by,
            reason=f"To pay on {pay_on.isoformat()}",
            changed=replace(bill, scheduled_on=pay_on),
        )

    async def void_bill(self, tenant_id: UUID, by: UUID, bill_id: UUID, reason: str) -> Bill:
        """An approved bill is taken back out of the ledger by a reversal; one with a
        payment or a credit on it is not voided: void the payment first."""
        bill = await self._locked_bill(tenant_id, bill_id)
        rows = await self._store.rows_of(tenant_id, bill_id=bill.id)
        if bill.status in POSTED and sum(r.amount for r in rows) != bill.total:
            raise ConflictError("a payment or credit is on the bill: void it first")
        moved = await self._move_bill(bill, "void", by=by, reason=reason)
        reversed_ids = {r.reverses_id for r in rows if r.reverses_id}
        await self._store.add_rows(
            [
                self._reversal(row, by, moved.status_reason)
                for row in rows
                if row.kind == "bill" and row.id not in reversed_ids
            ]
        )
        return moved

    def _reversal(self, row: LedgerRow, by: UUID | None, note: str) -> LedgerRow:
        return replace(
            row,
            id=self._new_id(),
            posting_id=self._new_id(),
            at=self._now(),
            kind="reversal",
            amount=-row.amount,
            reverses_id=row.id,
            note=note[:200],
            by_user=by,
        )

    async def _settle(self, tenant_id: UUID, bill: Bill, by: UUID | None) -> Bill:
        """A bill whose balance is nothing is paid."""
        if bill.status in ("approved", "scheduled") and not await self._store.bill_balance(
            tenant_id, bill.id
        ):
            return await self._move_bill(bill, "paid", by=by, origin="system")
        return bill

    # ---- payments ---------------------------------------------------------------------

    async def payments(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        methods: Collection[PaymentMethod] = (),
        vendor_id: UUID | None = None,
        paid_from: date | None = None,
        paid_to: date | None = None,
        voided: bool | None = None,
        sort: PaymentSort = "-paid_on",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Payment], int]:
        _dates(paid_from, paid_to)
        size, start = _page(limit, offset)
        return await self._store.payments(
            tenant_id,
            PaymentQuery(
                _search(q), tuple(methods), vendor_id, paid_from, paid_to, voided, sort, size, start
            ),
        )

    async def payment(self, tenant_id: UUID, payment_id: UUID) -> Payment:
        found = await self._store.get_payment(tenant_id, payment_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that payment is not in your records")
        return found

    async def record_payment(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        vendor_id: UUID,
        paid_on: date,
        method: PaymentMethod,
        lines: Sequence[tuple[UUID, int]],
        reference: str = "",
        currency: str | None = None,
        comments: str = "",
    ) -> Payment:
        """What a person paid a vendor outside this system, against approved bills of the
        vendor, each no more than the bill's balance. A bill paid in full is paid."""
        vendor = await self.vendor(tenant_id, vendor_id)
        if paid_on > self.today():
            raise ValidationError("a payment is recorded once it is made")
        if not lines:
            raise ValidationError("say which bills the payment is for")
        if len(lines) > MAX_LINES:
            raise ValidationError(f"at most {MAX_LINES} bills in one payment")
        money = clean_currency(currency or vendor.currency)
        bills: list[Bill] = []
        seen: set[UUID] = set()
        for bill_id, amount in lines:
            if bill_id in seen:
                raise ValidationError("a bill is given twice")
            seen.add(bill_id)
            bill = await self._locked_bill(tenant_id, bill_id)
            if bill.vendor_id != vendor.id:
                raise ValidationError(f"bill {bill.invoice_number} is another vendor's")
            if bill.status not in ("approved", "scheduled"):
                raise ConflictError(f"bill {bill.invoice_number} is {bill.status}")
            if bill.currency != money:
                raise ValidationError(f"bill {bill.invoice_number} is in {bill.currency}")
            balance = await self._store.bill_balance(tenant_id, bill.id)
            if not 1 <= check_amount(amount, positive=True) <= balance:
                raise ValidationError(f"bill {bill.invoice_number} has {balance} left to pay")
            bills.append(bill)
        payment = Payment(
            id=self._new_id(),
            tenant_id=tenant_id,
            vendor_id=vendor.id,
            paid_on=paid_on,
            method=method,
            currency=money,
            created_at=self._now(),
            lines=tuple(PaymentLine(b, a) for b, a in lines),
            reference=clean_text(reference, 125, "a reference"),
            comments=clean_text(comments, 1000, "the comments"),
            recorded_by=by,
        )
        await self._store.add_payment(payment)
        posting = self._new_id()
        await self._store.add_rows(
            [
                self._row(
                    "payment",
                    payment,
                    -amount,
                    posting_id=posting,
                    bill_id=bill_id,
                    payment_id=payment.id,
                    by=by,
                    note=payment.reference,
                )
                for bill_id, amount in lines
            ]
        )
        for bill in bills:
            await self._settle(tenant_id, bill, by)
        return payment

    async def void_payment(
        self, tenant_id: UUID, by: UUID, payment_id: UUID, reason: str
    ) -> Payment:
        """A payment recorded by mistake is reversed in the ledger; its bills are open
        again."""
        payment = await self.payment(tenant_id, payment_id)
        if payment.voided_at is not None:
            raise ConflictError("the payment is already void")
        cleaned = clean_text(reason, 500, "a reason")
        if not cleaned:
            raise ValidationError("say why")
        rows = await self._store.rows_of(tenant_id, payment_id=payment.id)
        await self._store.add_rows(
            [self._reversal(r, by, cleaned) for r in rows if r.kind == "payment"]
        )
        voided = replace(payment, voided_at=self._now(), void_reason=cleaned)
        await self._store.save_payment(voided)
        for line in payment.lines:
            bill = await self._locked_bill(tenant_id, line.bill_id)
            if bill.status == "paid":
                await self._move_bill(
                    bill, "approved", by=by, origin="system", reason=f"Payment void: {cleaned}"
                )
        return voided

    # ---- credits ----------------------------------------------------------------------

    async def credits(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        vendor_id: UUID | None = None,
        credit_from: date | None = None,
        credit_to: date | None = None,
        sort: CreditSort = "-credit_date",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[tuple[Credit, int]], int]:
        """Each credit with what is left of it to apply."""
        _dates(credit_from, credit_to)
        size, start = _page(limit, offset)
        found, total = await self._store.credits(
            tenant_id, CreditQuery(_search(q), vendor_id, credit_from, credit_to, sort, size, start)
        )
        return [(c, await self._store.credit_left(tenant_id, c.id)) for c in found], total

    async def credit(self, tenant_id: UUID, credit_id: UUID) -> tuple[Credit, int]:
        found = await self._store.get_credit(tenant_id, credit_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that credit is not in your records")
        return found, await self._store.credit_left(tenant_id, credit_id)

    async def record_credit(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        vendor_id: UUID,
        number: str,
        credit_date: date,
        amount: int,
        currency: str | None = None,
        reason: str = "",
    ) -> Credit:
        vendor = await self.vendor(tenant_id, vendor_id)
        cleaned = clean_text(number, 60, "a credit number")
        if not cleaned:
            raise ValidationError("give the vendor's credit number")
        credit = Credit(
            id=self._new_id(),
            tenant_id=tenant_id,
            vendor_id=vendor.id,
            number=cleaned,
            credit_date=credit_date,
            currency=clean_currency(currency or vendor.currency),
            amount=check_amount(amount, positive=True),
            created_at=self._now(),
            reason=clean_text(reason, 500, "a reason"),
            recorded_by=by,
        )
        await self._store.add_credit(credit)
        await self._store.add_rows(
            [self._row("credit", credit, -credit.amount, credit_id=credit.id, by=by, note=cleaned)]
        )
        return credit

    async def apply_credit(
        self, tenant_id: UUID, by: UUID, credit_id: UUID, bill_id: UUID, amount: int
    ) -> Bill:
        """Part of a credit pays part of an approved bill of the same vendor and currency.
        Two ledger rows that sum to nothing: what the vendor owes moves onto the bill."""
        credit, left = await self.credit(tenant_id, credit_id)
        bill = await self._locked_bill(tenant_id, bill_id)
        if bill.vendor_id != credit.vendor_id:
            raise ValidationError("that bill is another vendor's")
        if bill.currency != credit.currency:
            raise ValidationError("the credit and the bill are in different currencies")
        if bill.status not in ("approved", "scheduled"):
            raise ConflictError(f"the bill is {bill.status}")
        balance = await self._store.bill_balance(tenant_id, bill.id)
        check_amount(amount, positive=True)
        if amount > left:
            raise ValidationError(f"{left} of the credit is left")
        if amount > balance:
            raise ValidationError(f"the bill has {balance} left to pay")
        posting = self._new_id()
        await self._store.add_rows(
            [
                self._row(
                    "credit_applied", credit, amount, posting_id=posting, credit_id=credit.id, by=by
                ),
                self._row(
                    "credit_applied",
                    credit,
                    -amount,
                    posting_id=posting,
                    credit_id=credit.id,
                    bill_id=bill.id,
                    by=by,
                ),
            ]
        )
        return await self._settle(tenant_id, bill, by)

    # ---- the ledger, balances and aging -----------------------------------------------

    async def ledger(
        self,
        tenant_id: UUID,
        *,
        vendor_id: UUID | None = None,
        bill_id: UUID | None = None,
        kinds: Collection[LedgerKind] = (),
        at_from: date | None = None,
        at_to: date | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[LedgerRow], int]:
        _dates(at_from, at_to)
        size, start = _page(limit, offset)
        return await self._store.ledger(
            tenant_id, LedgerQuery(vendor_id, bill_id, tuple(kinds), at_from, at_to, size, start)
        )

    async def balance(
        self, tenant_id: UUID, vendor_id: UUID, as_of: date | None = None
    ) -> VendorBalance:
        await self.vendor(tenant_id, vendor_id)
        owed, unapplied = await self._store.vendor_balance(tenant_id, vendor_id)
        open_bills = await self._store.open_bills(tenant_id, vendor_id)
        buckets = aging(open_bills, as_of or self.today()).get(vendor_id, dict.fromkeys(BUCKETS, 0))
        return VendorBalance(vendor_id, owed, unapplied, buckets)

    async def aging(
        self,
        tenant_id: UUID,
        *,
        as_of: date | None = None,
        descending: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[AgingRow], int]:
        """Each vendor with something open, by days past due, most owed first."""
        size, start = _page(limit, offset)
        by_vendor = aging(await self._store.open_bills(tenant_id), as_of or self.today())
        credits = await self._store.unapplied_credits(tenant_id)
        vendor_ids = sorted(set(by_vendor) | {v for v, c in credits.items() if c})
        rows: list[AgingRow] = []
        for vendor_id in vendor_ids:
            vendor = await self.vendor(tenant_id, vendor_id)
            rows.append(
                AgingRow(
                    vendor,
                    by_vendor.get(vendor_id, dict.fromkeys(BUCKETS, 0)),
                    credits.get(vendor_id, 0),
                )
            )
        rows.sort(key=lambda r: ((-1 if descending else 1) * r.total, r.vendor.name, r.vendor.id))
        return rows[start : start + size], len(rows)

    # ---- direct purchases -------------------------------------------------------------

    async def purchases(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        statuses: Collection[PurchaseStatus] = (),
        vendor_id: UUID | None = None,
        item_id: UUID | None = None,
        purchased_from: date | None = None,
        purchased_to: date | None = None,
        sort: PurchaseSort = "-purchased_on",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Purchase], int]:
        _dates(purchased_from, purchased_to)
        size, start = _page(limit, offset)
        return await self._store.purchases(
            tenant_id,
            PurchaseQuery(
                _search(q),
                tuple(statuses),
                vendor_id,
                item_id,
                purchased_from,
                purchased_to,
                sort,
                size,
                start,
            ),
        )

    async def purchase(self, tenant_id: UUID, purchase_id: UUID) -> Purchase:
        found = await self._store.get_purchase(tenant_id, purchase_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that purchase is not in your records")
        return found

    async def _locked_purchase(self, tenant_id: UUID, purchase_id: UUID) -> Purchase:
        found = await self._store.lock_purchase(tenant_id, purchase_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that purchase is not in your records")
        return found

    async def _purchase_lines(
        self, tenant_id: UUID, drafts: Sequence[PurchaseLineDraft], vendor_id: UUID
    ) -> tuple[PurchaseLine, ...]:
        if not drafts:
            raise ValidationError("a purchase needs at least one line")
        if len(drafts) > MAX_LINES:
            raise ValidationError(f"at most {MAX_LINES} lines")
        lines: list[PurchaseLine] = []
        for number, draft in enumerate(drafts, start=1):
            description = clean_text(draft.description, 200, "a description")
            unit, units_per = "", 1
            if draft.item_id is not None:
                item = await self._stock_item(tenant_id, number, draft.item_id)
                description = description or f"{item.code} {item.name}"[:200]
                listed = await self._store.vendor_item_for(tenant_id, vendor_id, item.id)
                unit, units_per = self._buying(item, listed, draft.purchase_unit, draft.units_per)
                if not item.lot_tracked and draft.lot.strip():
                    raise ValidationError(f"line {number}: {item.code} is not tracked by lot")
                if not item.serialized and draft.serials:
                    raise ValidationError(f"line {number}: {item.code} has no serial numbers")
            else:
                if not description:
                    raise ValidationError(f"line {number}: describe what was bought")
                if draft.lot.strip() or draft.serials or draft.expires_on is not None:
                    raise ValidationError(f"line {number}: only stock has lots and serials")
            serials = tuple(
                dict.fromkeys(
                    s for s in (clean_text(x, 60, "a serial") for x in draft.serials) if s
                )
            )
            lines.append(
                PurchaseLine(
                    id=self._new_id(),
                    line_no=number,
                    quantity=check_quantity(draft.quantity),
                    unit_cost=check_amount(draft.unit_cost),
                    item_id=draft.item_id,
                    description=description,
                    purchase_unit=unit,
                    units_per=units_per,
                    lot=clean_text(draft.lot, 60, "a lot"),
                    expires_on=draft.expires_on,
                    serials=serials,
                )
            )
        check_amount(sum(line.amount for line in lines))
        return tuple(lines)

    def _tracking(self, numbers: Sequence[str]) -> tuple[str, ...]:
        cleaned = tuple(
            dict.fromkeys(n for n in (clean_text(x, 60, "a tracking number") for x in numbers) if n)
        )
        if len(cleaned) > MAX_TRACKING:
            raise ValidationError(f"at most {MAX_TRACKING} tracking numbers")
        return cleaned

    async def add_purchase(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        vendor_id: UUID,
        lines: Sequence[PurchaseLineDraft],
        purchased_on: date | None = None,
        currency: str | None = None,
        location_id: UUID | None = None,
        vendor_reference: str = "",
        notes: str = "",
        tracking: Sequence[str] = (),
    ) -> Purchase:
        """A purchase made without a purchase order, kept as a draft until a person
        receives it (or at once, with `receive_purchase` right after)."""
        vendor = await self._live_vendor(tenant_id, vendor_id)
        day = purchased_on or self.today()
        if day > self.today():
            raise ValidationError("a purchase cannot be in the future")
        number = await self._store.next_number(tenant_id, PURCHASE_SERIES)
        now = self._now()
        purchase = Purchase(
            id=self._new_id(),
            tenant_id=tenant_id,
            number=f"DP-{number:06d}",
            vendor_id=vendor.id,
            status="draft",
            purchased_on=day,
            currency=clean_currency(currency or vendor.currency),
            created_at=now,
            updated_at=now,
            lines=await self._purchase_lines(tenant_id, lines, vendor.id),
            location_id=location_id,
            vendor_reference=clean_text(vendor_reference, 120, "the vendor's reference"),
            notes=clean_text(notes, 1000, "the notes"),
            tracking=self._tracking(tracking),
            created_by=by,
        )
        await self._store.add_purchase(purchase)
        await self._history("purchase", purchase.id, tenant_id, None, "draft", by=by)
        return purchase

    async def change_purchase(
        self,
        tenant_id: UUID,
        purchase_id: UUID,
        *,
        lines: Sequence[PurchaseLineDraft],
        purchased_on: date,
        location_id: UUID | None = None,
        vendor_reference: str = "",
        notes: str = "",
        tracking: Sequence[str] = (),
    ) -> Purchase:
        found = await self._locked_purchase(tenant_id, purchase_id)
        if found.status != "draft":
            raise ConflictError("only a purchase not yet received is changed")
        if purchased_on > self.today():
            raise ValidationError("a purchase cannot be in the future")
        changed = replace(
            found,
            lines=await self._purchase_lines(tenant_id, lines, found.vendor_id),
            purchased_on=purchased_on,
            location_id=location_id,
            vendor_reference=clean_text(vendor_reference, 120, "the vendor's reference"),
            notes=clean_text(notes, 1000, "the notes"),
            tracking=self._tracking(tracking),
            updated_at=self._now(),
        )
        await self._store.save_purchase(changed, lines=True)
        return changed

    async def set_purchase_tracking(
        self, tenant_id: UUID, purchase_id: UUID, numbers: Sequence[str]
    ) -> Purchase:
        """The carriers' tracking numbers, replaced as a whole; kept on a received purchase
        too, as its record."""
        found = await self._locked_purchase(tenant_id, purchase_id)
        if found.status == "cancelled":
            raise ConflictError("the purchase was cancelled")
        changed = replace(found, tracking=self._tracking(numbers), updated_at=self._now())
        await self._store.save_purchase(changed, lines=False)
        return changed

    async def receive_purchase(
        self,
        tenant_id: UUID,
        by: UUID,
        purchase_id: UUID,
        *,
        location_id: UUID | None = None,
    ) -> Purchase:
        """Everything on the purchase came in: each stock line goes into inventory through
        its own service (the movements are kept on the line) and sets the item's cost.
        Receiving twice gives back the purchase as it is."""
        found = await self._locked_purchase(tenant_id, purchase_id)
        if found.status == "received":
            return found
        check_purchase_move(found.status, "received", "")
        where = location_id or found.location_id
        stocked: list[PurchaseLine] = []
        for line in found.lines:
            if line.item_id is None:
                stocked.append(line)
                continue
            if where is None:
                raise ValidationError("say where the stock was put")
            moved = await self._inventory.receive(
                tenant_id,
                by,
                item_id=line.item_id,
                location_id=where,
                quantity=line.stock_quantity,
                lot=line.lot,
                expires_on=line.expires_on,
                serials=line.serials,
                reason=f"Bought on {found.number}"
                + (f" ({line.quantity} {line.purchase_unit})" if line.units_per > 1 else ""),
            )
            await self._inventory.record_cost(
                tenant_id,
                by,
                item_id=line.item_id,
                unit_cost=stock_cost(line.unit_cost, line.units_per),
                currency=found.currency,
            )
            stocked.append(replace(line, movement_ids=tuple(moved)))
        now = self._now()
        received = replace(
            found,
            status="received",
            lines=tuple(stocked),
            location_id=where,
            received_at=now,
            received_by=by,
            updated_at=now,
        )
        await self._store.save_purchase(received, lines=True)
        await self._history("purchase", found.id, tenant_id, found.status, "received", by=by)
        return received

    async def cancel_purchase(
        self, tenant_id: UUID, by: UUID, purchase_id: UUID, reason: str
    ) -> Purchase:
        """It never came. Only a purchase not yet received; say why."""
        found = await self._locked_purchase(tenant_id, purchase_id)
        why = check_purchase_move(found.status, "cancelled", reason)
        cancelled = replace(found, status="cancelled", status_reason=why, updated_at=self._now())
        await self._store.save_purchase(cancelled, lines=False)
        await self._history(
            "purchase", found.id, tenant_id, found.status, "cancelled", by=by, reason=why
        )
        return cancelled

    # ---- where is it: carriers' tracking ----------------------------------------------

    async def track(
        self, tenant_id: UUID, kind: RecordKind, record_id: UUID
    ) -> list[TrackingAnswer]:
        """Ask the carrier where each tracking number of a purchase order or a direct
        purchase is, through the `Shipper` port. Nothing is kept or changed; a number the
        carrier does not answer says why."""
        if kind == "purchase_order":
            numbers = (await self.po(tenant_id, record_id)).tracking
        elif kind == "purchase":
            numbers = (await self.purchase(tenant_id, record_id)).tracking
        else:
            raise ValidationError("only purchase orders and purchases carry tracking")
        answers: list[TrackingAnswer] = []
        for number in numbers:
            carrier = carrier_of(number)
            if self._shipper is None:
                answers.append(
                    TrackingAnswer(number, carrier, problem="carrier tracking is not set up")
                )
                continue
            try:
                found = self._shipper.track(carrier=carrier, tracking_number=number)
            except NotConnected:
                answers.append(
                    TrackingAnswer(number, carrier, problem="carrier tracking is not set up")
                )
                continue
            except LookupError:
                answers.append(
                    TrackingAnswer(number, carrier, problem="the carrier does not know it yet")
                )
                continue
            except OutsideSystemError, ValueError:
                answers.append(
                    TrackingAnswer(number, carrier, problem="the carrier did not answer: try again")
                )
                continue
            last = found.events[-1] if found.events else None
            answers.append(
                TrackingAnswer(
                    number=number,
                    carrier=carrier,
                    status=found.status,
                    detail=last.detail if last else "",
                    place=last.place if last else "",
                    at=last.at if last else None,
                    delivered_at=found.delivered_at,
                )
            )
        return answers


_VENDOR_FIELDS = (
    ("name", "name"),
    ("code", "code"),
    ("email", "email"),
    ("phone", "phone"),
    ("addresses", "addresses"),
    ("terms_days", "payment terms"),
    ("currency", "currency"),
    ("tax_form_received", "tax form"),
    ("remittance_note", "remittance note"),
    ("remittance_secret_ref", "remittance secret"),
    ("active", "in use"),
)


def _vendor_changes(before: Vendor, after: Vendor) -> list[str]:
    """The names of the details that differ, never their values."""
    return [
        label for name, label in _VENDOR_FIELDS if getattr(before, name) != getattr(after, name)
    ]


def _active_word(active: bool) -> str:
    return "active" if active else "inactive"
