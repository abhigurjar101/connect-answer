"""What the payables use cases need from storage and from the modules around them.

Items and stock are kept by `inventory`, a person's role by `tenants`, "Needs you" items
by `workqueue`. The host wires each port, so payables imports no other module.
"""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal, Protocol
from uuid import UUID

from connect.modules.payables.domain.matching import OpenBill
from connect.modules.payables.domain.records import (
    Bill,
    BillStatus,
    Credit,
    LedgerKind,
    LedgerRow,
    Payment,
    PaymentMethod,
    PoStatus,
    Purchase,
    PurchaseOrder,
    PurchaseStatus,
    Receipt,
    RecordKind,
    Settings,
    StatusMove,
    Vendor,
    VendorItem,
)

VendorSort = Literal["name", "-name", "created_at", "-created_at"]
PoSort = Literal["number", "-number", "created_at", "-created_at", "expected_on", "-expected_on"]
BillSort = Literal[
    "bill_date",
    "-bill_date",
    "due_date",
    "-due_date",
    "invoice_number",
    "-invoice_number",
    "created_at",
    "-created_at",
]
PaymentSort = Literal["paid_on", "-paid_on", "created_at", "-created_at"]
PurchaseSort = Literal["purchased_on", "-purchased_on", "number", "-number"]
CreditSort = Literal["credit_date", "-credit_date", "number", "-number"]


@dataclass(frozen=True, slots=True)
class VendorQuery:
    q: str = ""
    """Matches the name, code or email."""
    active: bool | None = None
    created_from: date | None = None
    created_to: date | None = None
    sort: VendorSort = "name"
    limit: int = 50
    offset: int = 0


@dataclass(frozen=True, slots=True)
class PoQuery:
    q: str = ""
    """Matches the number or the notes."""
    statuses: tuple[PoStatus, ...] = ()
    vendor_id: UUID | None = None
    created_from: date | None = None
    created_to: date | None = None
    sort: PoSort = "-created_at"
    limit: int = 50
    offset: int = 0
    item_id: UUID | None = None
    """Orders with a line of this inventory item: the item's purchase history."""


@dataclass(frozen=True, slots=True)
class PurchaseQuery:
    q: str = ""
    """Matches the number, the vendor's reference or the notes."""
    statuses: tuple[PurchaseStatus, ...] = ()
    vendor_id: UUID | None = None
    item_id: UUID | None = None
    """Purchases with a line of this inventory item: the item's purchase history."""
    purchased_from: date | None = None
    purchased_to: date | None = None
    sort: PurchaseSort = "-purchased_on"
    limit: int = 50
    offset: int = 0


@dataclass(frozen=True, slots=True)
class BillQuery:
    q: str = ""
    """Matches the vendor's bill number or the notes."""
    statuses: tuple[BillStatus, ...] = ()
    vendor_id: UUID | None = None
    po_id: UUID | None = None
    bill_from: date | None = None
    bill_to: date | None = None
    due_from: date | None = None
    due_to: date | None = None
    sort: BillSort = "-bill_date"
    limit: int = 50
    offset: int = 0


@dataclass(frozen=True, slots=True)
class PaymentQuery:
    q: str = ""
    """Matches the reference."""
    methods: tuple[PaymentMethod, ...] = ()
    vendor_id: UUID | None = None
    paid_from: date | None = None
    paid_to: date | None = None
    voided: bool | None = None
    sort: PaymentSort = "-paid_on"
    limit: int = 50
    offset: int = 0


@dataclass(frozen=True, slots=True)
class CreditQuery:
    q: str = ""
    """Matches the number or the reason."""
    vendor_id: UUID | None = None
    credit_from: date | None = None
    credit_to: date | None = None
    sort: CreditSort = "-credit_date"
    limit: int = 50
    offset: int = 0


@dataclass(frozen=True, slots=True)
class LedgerQuery:
    vendor_id: UUID | None = None
    bill_id: UUID | None = None
    kinds: tuple[LedgerKind, ...] = ()
    at_from: date | None = None
    at_to: date | None = None
    limit: int = 50
    offset: int = 0


class BillChecks(Protocol):
    async def unmet(self, bill: Bill) -> builtins.list[str]:
        """What the organization's own invoice rules still need before the bill is
        approved, in words; empty when nothing."""
        ...


class PayablesStore(Protocol):
    async def next_number(self, tenant_id: UUID, series: str) -> int: ...

    async def add_vendor(self, vendor: Vendor) -> None: ...

    async def get_vendor(self, tenant_id: UUID, vendor_id: UUID) -> Vendor | None: ...

    async def save_vendor(self, vendor: Vendor) -> None: ...

    async def vendors(
        self, tenant_id: UUID, query: VendorQuery
    ) -> tuple[builtins.list[Vendor], int]: ...

    async def add_po(self, po: PurchaseOrder) -> None: ...

    async def get_po(self, tenant_id: UUID, po_id: UUID) -> PurchaseOrder | None: ...

    async def lock_po(self, tenant_id: UUID, po_id: UUID) -> PurchaseOrder | None: ...

    async def save_po(self, po: PurchaseOrder, *, lines: bool) -> None:
        """The header; with `lines`, the lines too (replaced while a draft, or their
        received quantities)."""
        ...

    async def pos(
        self, tenant_id: UUID, query: PoQuery
    ) -> tuple[builtins.list[PurchaseOrder], int]: ...

    async def on_order(self, tenant_id: UUID, item_ids: Sequence[UUID]) -> dict[UUID, int]:
        """Of each item, in stock units: ordered on orders approved, sent or partly
        received, less what was received; and on direct purchases not yet received."""
        ...

    async def counts(self, tenant_id: UUID) -> tuple[int, int, int]:
        """Active vendors, open orders (approved, sent, partly received) and direct
        purchases not yet received."""
        ...

    async def add_purchase(self, purchase: Purchase) -> None: ...

    async def get_purchase(self, tenant_id: UUID, purchase_id: UUID) -> Purchase | None: ...

    async def lock_purchase(self, tenant_id: UUID, purchase_id: UUID) -> Purchase | None: ...

    async def save_purchase(self, purchase: Purchase, *, lines: bool) -> None:
        """The header; with `lines`, the lines too (replaced while a draft, or what their
        receipt made)."""
        ...

    async def purchases(
        self, tenant_id: UUID, query: PurchaseQuery
    ) -> tuple[builtins.list[Purchase], int]: ...

    async def add_vendor_item(self, item: VendorItem) -> None:
        """An item twice for one vendor, or a second preferred vendor of an item, is
        refused (`ConflictError`)."""
        ...

    async def get_vendor_item(self, tenant_id: UUID, vendor_item_id: UUID) -> VendorItem | None: ...

    async def vendor_item_for(
        self, tenant_id: UUID, vendor_id: UUID, item_id: UUID
    ) -> VendorItem | None: ...

    async def save_vendor_item(self, item: VendorItem) -> None:
        """A second preferred vendor of an item is refused (`ConflictError`)."""
        ...

    async def vendor_items(
        self,
        tenant_id: UUID,
        *,
        vendor_id: UUID | None,
        item_id: UUID | None,
        active_only: bool,
    ) -> builtins.list[VendorItem]:
        """The preferred first, then by vendor part number."""
        ...

    async def receipt_by_key(self, tenant_id: UUID, key: str) -> Receipt | None: ...

    async def add_receipt(self, receipt: Receipt) -> None:
        """A second receipt with one key is refused (`ConflictError`)."""
        ...

    async def receipts(self, tenant_id: UUID, po_id: UUID) -> builtins.list[Receipt]: ...

    async def add_bill(self, bill: Bill) -> None:
        """The same vendor bill number twice for one vendor (not void) is refused."""
        ...

    async def get_bill(self, tenant_id: UUID, bill_id: UUID) -> Bill | None: ...

    async def lock_bill(self, tenant_id: UUID, bill_id: UUID) -> Bill | None: ...

    async def save_bill(self, bill: Bill) -> None: ...

    async def bills(self, tenant_id: UUID, query: BillQuery) -> tuple[builtins.list[Bill], int]: ...

    async def billed_quantities(
        self, tenant_id: UUID, po_id: UUID, *, except_bill: UUID
    ) -> dict[UUID, int]:
        """The quantity of each order line on the other bills of the order, not void."""
        ...

    async def add_payment(self, payment: Payment) -> None:
        """The same reference twice for one vendor and method (not void) is refused."""
        ...

    async def get_payment(self, tenant_id: UUID, payment_id: UUID) -> Payment | None: ...

    async def save_payment(self, payment: Payment) -> None: ...

    async def payments(
        self, tenant_id: UUID, query: PaymentQuery
    ) -> tuple[builtins.list[Payment], int]: ...

    async def add_credit(self, credit: Credit) -> None:
        """The same credit number twice for one vendor is refused."""
        ...

    async def get_credit(self, tenant_id: UUID, credit_id: UUID) -> Credit | None: ...

    async def credits(
        self, tenant_id: UUID, query: CreditQuery
    ) -> tuple[builtins.list[Credit], int]: ...

    async def add_rows(self, rows: Sequence[LedgerRow]) -> None: ...

    async def ledger(
        self, tenant_id: UUID, query: LedgerQuery
    ) -> tuple[builtins.list[LedgerRow], int]: ...

    async def rows_of(
        self, tenant_id: UUID, *, bill_id: UUID | None = None, payment_id: UUID | None = None
    ) -> builtins.list[LedgerRow]:
        """Oldest first."""
        ...

    async def bill_balance(self, tenant_id: UUID, bill_id: UUID) -> int: ...

    async def credit_left(self, tenant_id: UUID, credit_id: UUID) -> int:
        """What is left of a credit to apply (positive)."""
        ...

    async def vendor_balance(self, tenant_id: UUID, vendor_id: UUID) -> tuple[int, int]:
        """What is owed in all, and the credits not yet applied (positive)."""
        ...

    async def open_bills(
        self, tenant_id: UUID, vendor_id: UUID | None = None
    ) -> builtins.list[OpenBill]: ...

    async def unapplied_credits(self, tenant_id: UUID) -> dict[UUID, int]:
        """By vendor, the credits not yet applied (positive)."""
        ...

    async def add_move(self, move: StatusMove) -> None: ...

    async def moves(
        self, tenant_id: UUID, kind: RecordKind, record_id: UUID
    ) -> builtins.list[StatusMove]: ...

    async def settings(self, tenant_id: UUID) -> Settings | None: ...

    async def save_settings(self, settings: Settings) -> None: ...


@dataclass(frozen=True, slots=True)
class ItemFacts:
    id: UUID
    code: str
    name: str
    active: bool = True
    serialized: bool = False
    lot_tracked: bool = False
    unit: str = "each"
    purchase_unit: str = ""
    """What the item is bought in; blank: `unit`."""
    units_per_purchase: int = 1


class Inventory(Protocol):
    """Items and stock, kept by `inventory`."""

    async def item(self, tenant_id: UUID, item_id: UUID) -> ItemFacts | None: ...

    async def receive(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        item_id: UUID,
        location_id: UUID,
        quantity: int,
        lot: str,
        expires_on: date | None,
        serials: Sequence[str],
        reason: str,
    ) -> builtins.list[UUID]:
        """Stock comes in through inventory's own service; returns the movements."""
        ...

    async def record_cost(
        self, tenant_id: UUID, by: UUID, *, item_id: UUID, unit_cost: int, currency: str
    ) -> None:
        """The item's cost becomes what this receipt cost (the last cost)."""
        ...


class Members(Protocol):
    """A person's role in the organization, asked of `tenants`."""

    async def role(self, tenant_id: UUID, user_id: UUID) -> str | None: ...


class NeedsYou(Protocol):
    async def raise_item(self, bill: Bill, kind: str, summary: str) -> None: ...
