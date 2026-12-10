"""Vendors, purchase orders, receipts, bills, payments, credits, the ledger, history and
settings in the tenant's database.

A vendor's remittance note is sealed, bound to "payables_vendors". The database refuses
a second receipt for one key, a vendor's bill number twice, a payment reference twice, a
credit number twice and any change to the ledger or history; those are answered as a
`ConflictError` or come up from the database.
"""

from __future__ import annotations

import builtins
import json
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from connect.modules.payables.application.ports import (
    BillQuery,
    CreditQuery,
    LedgerQuery,
    PaymentQuery,
    PoQuery,
    PurchaseQuery,
    VendorQuery,
)
from connect.modules.payables.domain.matching import OpenBill
from connect.modules.payables.domain.records import (
    ON_ORDER,
    POSTED,
    Address,
    AddressKind,
    Bill,
    BillLine,
    BillPatient,
    Credit,
    LedgerKind,
    LedgerRow,
    Payment,
    PaymentLine,
    PoLine,
    Purchase,
    PurchaseLine,
    PurchaseOrder,
    Receipt,
    ReceiptLine,
    RecordKind,
    RecordSource,
    Settings,
    StatusMove,
    Vendor,
    VendorItem,
    bill_status_of,
    method_of,
    po_status_of,
    purchase_status_of,
    sent_via_of,
)
from connect.modules.payables.infrastructure.models import (
    BillLineRow,
    BillRow,
    CounterRow,
    CreditRow,
    HistoryRow,
    LedgerRowModel,
    PaymentLineRow,
    PaymentRow,
    PoLineRow,
    PoRow,
    PurchaseLineRow,
    PurchaseRow,
    ReceiptLineRow,
    ReceiptRow,
    SettingsRow,
    VendorItemRow,
    VendorRow,
)
from connect.platform.common.errors import ConflictError
from connect.platform.persistence.base import Base
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import FieldCipher, place

SEALED_AT = "payables_vendors"
BILLS_AT = "payables_bills"


def _seal_patient(bill: Bill, cipher: FieldCipher) -> bytes | None:
    if bill.patient is None:
        return None
    return cipher.seal(
        json.dumps(bill.patient.as_dict(), sort_keys=True), place(BILLS_AT, "patient", bill.id)
    )


def _open_patient(row: BillRow, cipher: FieldCipher) -> BillPatient | None:
    if row.patient_sealed is None:
        return None
    text = cipher.open(bytes(row.patient_sealed), place(BILLS_AT, "patient", row.id))
    return BillPatient.of(json.loads(text))


_CONFLICTS = {
    "payables_receipts_one_per_key": "that receipt key was already used",
    "payables_bills_one_number": "that vendor's bill number is already entered",
    "payables_payments_one_reference": "a payment with that reference is already recorded",
    "payables_credits_one_number": "that vendor's credit number is already recorded",
    "payables_vendor_items_once": "the vendor's catalog already has that item",
    "payables_vendor_items_one_preferred": "another vendor is already preferred for that item",
    "payables_purchases_number_once": "that purchase number is already used",
}
_KINDS: dict[str, LedgerKind] = {
    "bill": "bill",
    "payment": "payment",
    "credit": "credit",
    "credit_applied": "credit_applied",
    "reversal": "reversal",
}
_ADDRESS_KINDS: dict[str, AddressKind] = {
    "remit_to": "remit_to",
    "order_from": "order_from",
    "other": "other",
}


def _source(value: str) -> RecordSource:
    return "legacy" if value == "legacy" else "person"


def _like(q: str) -> str:
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _start(day: date) -> datetime:
    return datetime.combine(day, time(0), UTC)


def _sorted(sort: str, columns: dict[str, InstrumentedAttribute[Any]]) -> Any:
    column = columns[sort.lstrip("-")]
    return column.desc() if sort.startswith("-") else column.asc()


def _address(value: dict[str, Any]) -> Address:
    return Address(
        kind=_ADDRESS_KINDS.get(str(value.get("kind")), "other"),
        line1=str(value.get("line1", "")),
        line2=str(value.get("line2", "")),
        city=str(value.get("city", "")),
        region=str(value.get("region", "")),
        postal_code=str(value.get("postal_code", "")),
        country=str(value.get("country", "")),
    )


def _vendor(row: VendorRow, cipher: FieldCipher) -> Vendor:
    note = (
        cipher.open(bytes(row.remittance_note_sealed), place(SEALED_AT, "remittance_note", row.id))
        if row.remittance_note_sealed is not None
        else ""
    )
    return Vendor(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        created_at=row.created_at,
        updated_at=row.updated_at,
        code=row.code,
        email=row.email,
        phone=row.phone,
        addresses=tuple(_address(a) for a in row.addresses),
        terms_days=row.terms_days,
        currency=row.currency,
        tax_form_received=row.tax_form_received,
        remittance_note=note,
        remittance_secret_ref=row.remittance_secret_ref,
        active=row.active,
        created_by=row.created_by,
        source=_source(row.source),
        legacy_id=row.legacy_id,
    )


def _vendor_values(vendor: Vendor, cipher: FieldCipher) -> dict[str, Any]:
    return {
        "name": vendor.name,
        "code": vendor.code,
        "email": vendor.email,
        "phone": vendor.phone,
        "addresses": [
            {
                "kind": a.kind,
                "line1": a.line1,
                "line2": a.line2,
                "city": a.city,
                "region": a.region,
                "postal_code": a.postal_code,
                "country": a.country,
            }
            for a in vendor.addresses
        ],
        "terms_days": vendor.terms_days,
        "currency": vendor.currency,
        "tax_form_received": vendor.tax_form_received,
        "remittance_note_sealed": (
            cipher.seal(vendor.remittance_note, place(SEALED_AT, "remittance_note", vendor.id))
            if vendor.remittance_note
            else None
        ),
        "remittance_secret_ref": vendor.remittance_secret_ref,
        "active": vendor.active,
        "updated_at": vendor.updated_at,
    }


def _ledger(row: LedgerRowModel) -> LedgerRow:
    return LedgerRow(
        id=row.id,
        tenant_id=row.tenant_id,
        posting_id=row.posting_id,
        at=row.at,
        kind=_KINDS[row.kind],
        vendor_id=row.vendor_id,
        amount=row.amount,
        currency=row.currency,
        bill_id=row.bill_id,
        payment_id=row.payment_id,
        credit_id=row.credit_id,
        reverses_id=row.reverses_id,
        note=row.note,
        by_user=row.by_user,
    )


class SqlPayablesStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _add(self, *rows: Base) -> None:
        await self._session.flush()
        try:
            async with self._session.begin_nested():
                self._session.add_all(rows)
                await self._session.flush()
        except IntegrityError as error:
            for name, words in _CONFLICTS.items():
                if name in str(error.orig):
                    raise ConflictError(words) from error
            raise

    async def next_number(self, tenant_id: UUID, series: str) -> int:
        statement = (
            insert(CounterRow)
            .values(tenant_id=tenant_id, series=series, next_value=2)
            .on_conflict_do_update(
                index_elements=[CounterRow.tenant_id, CounterRow.series],
                set_={"next_value": CounterRow.next_value + 1},
            )
            .returning(CounterRow.next_value)
        )
        value = (await self._session.execute(statement)).scalar_one()
        return int(value) - 1

    # ---- vendors ----------------------------------------------------------------------

    async def add_vendor(self, vendor: Vendor) -> None:
        cipher = await field_cipher(self._session)
        await self._add(
            VendorRow(
                id=vendor.id,
                tenant_id=vendor.tenant_id,
                created_at=vendor.created_at,
                created_by=vendor.created_by,
                source=vendor.source,
                legacy_id=vendor.legacy_id,
                **_vendor_values(vendor, cipher),
            )
        )

    async def get_vendor(self, tenant_id: UUID, vendor_id: UUID) -> Vendor | None:
        row = await self._session.scalar(
            select(VendorRow)
            .where(VendorRow.id == vendor_id, VendorRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _vendor(row, await field_cipher(self._session)) if row is not None else None

    async def save_vendor(self, vendor: Vendor) -> None:
        cipher = await field_cipher(self._session)
        await self._session.execute(
            update(VendorRow)
            .where(VendorRow.id == vendor.id, VendorRow.tenant_id == vendor.tenant_id)
            .values(**_vendor_values(vendor, cipher))
        )

    async def vendors(
        self, tenant_id: UUID, query: VendorQuery
    ) -> tuple[builtins.list[Vendor], int]:
        where: list[Any] = [VendorRow.tenant_id == tenant_id]
        if query.active is not None:
            where.append(VendorRow.active.is_(query.active))
        if query.created_from is not None:
            where.append(VendorRow.created_at >= _start(query.created_from))
        if query.created_to is not None:
            where.append(VendorRow.created_at < _start(query.created_to + timedelta(days=1)))
        if query.q:
            pattern = _like(query.q)
            where.append(
                or_(
                    VendorRow.name.ilike(pattern, escape="\\"),
                    VendorRow.code.ilike(pattern, escape="\\"),
                    VendorRow.email.ilike(pattern, escape="\\"),
                )
            )
        total = await self._session.scalar(
            select(func.count()).select_from(VendorRow).where(*where)
        )
        order = _sorted(query.sort, {"name": VendorRow.name, "created_at": VendorRow.created_at})
        rows = await self._session.scalars(
            select(VendorRow)
            .where(*where)
            .order_by(order, VendorRow.id)
            .limit(query.limit)
            .offset(query.offset)
        )
        cipher = await field_cipher(self._session)
        return [_vendor(r, cipher) for r in rows], int(total or 0)

    # ---- purchase orders --------------------------------------------------------------

    def _po_line_rows(self, po: PurchaseOrder) -> list[PoLineRow]:
        return [
            PoLineRow(
                id=line.id,
                tenant_id=po.tenant_id,
                po_id=po.id,
                line_no=line.line_no,
                item_id=line.item_id,
                description=line.description,
                quantity=line.quantity,
                unit_cost=line.unit_cost,
                received=line.received,
                vendor_part_number=line.vendor_part_number,
                purchase_unit=line.purchase_unit,
                units_per=line.units_per,
            )
            for line in po.lines
        ]

    def _po_values(self, po: PurchaseOrder) -> dict[str, Any]:
        return {
            "status": po.status,
            "total": po.total,
            "expected_on": po.expected_on,
            "notes": po.notes,
            "status_reason": po.status_reason,
            "approved_by": po.approved_by,
            "approved_at": po.approved_at,
            "updated_at": po.updated_at,
            "sent_via": po.sent_via or "",
            "sent_to": po.sent_to,
            "sent_reference": po.sent_reference,
            "tracking": list(po.tracking),
        }

    async def add_po(self, po: PurchaseOrder) -> None:
        await self._add(
            PoRow(
                id=po.id,
                tenant_id=po.tenant_id,
                number=po.number,
                vendor_id=po.vendor_id,
                currency=po.currency,
                created_at=po.created_at,
                created_by=po.created_by,
                copied_from=po.copied_from,
                source=po.source,
                legacy_id=po.legacy_id,
                **self._po_values(po),
            )
        )
        await self._add(*self._po_line_rows(po))

    async def _one_po(self, tenant_id: UUID, po_id: UUID, *, lock: bool) -> PurchaseOrder | None:
        query = select(PoRow).where(PoRow.id == po_id, PoRow.tenant_id == tenant_id)
        if lock:
            query = query.with_for_update()
        row = await self._session.scalar(query.execution_options(populate_existing=True))
        if row is None:
            return None
        lines = await self._session.scalars(
            select(PoLineRow)
            .where(PoLineRow.po_id == row.id)
            .order_by(PoLineRow.line_no)
            .execution_options(populate_existing=True)
        )
        return PurchaseOrder(
            id=row.id,
            tenant_id=row.tenant_id,
            number=row.number,
            vendor_id=row.vendor_id,
            status=po_status_of(row.status),
            currency=row.currency,
            created_at=row.created_at,
            updated_at=row.updated_at,
            lines=tuple(
                PoLine(
                    id=line.id,
                    line_no=line.line_no,
                    quantity=line.quantity,
                    unit_cost=line.unit_cost,
                    item_id=line.item_id,
                    description=line.description,
                    received=line.received,
                    vendor_part_number=line.vendor_part_number,
                    purchase_unit=line.purchase_unit,
                    units_per=line.units_per,
                )
                for line in lines
            ),
            expected_on=row.expected_on,
            notes=row.notes,
            status_reason=row.status_reason,
            approved_by=row.approved_by,
            approved_at=row.approved_at,
            created_by=row.created_by,
            sent_via=sent_via_of(row.sent_via) if row.sent_via else None,
            sent_to=row.sent_to,
            sent_reference=row.sent_reference,
            tracking=tuple(str(t) for t in row.tracking),
            copied_from=row.copied_from,
            source=_source(row.source),
            legacy_id=row.legacy_id,
        )

    async def get_po(self, tenant_id: UUID, po_id: UUID) -> PurchaseOrder | None:
        return await self._one_po(tenant_id, po_id, lock=False)

    async def lock_po(self, tenant_id: UUID, po_id: UUID) -> PurchaseOrder | None:
        return await self._one_po(tenant_id, po_id, lock=True)

    async def save_po(self, po: PurchaseOrder, *, lines: bool) -> None:
        await self._session.execute(
            update(PoRow)
            .where(PoRow.id == po.id, PoRow.tenant_id == po.tenant_id)
            .values(**self._po_values(po))
        )
        if not lines:
            return
        if po.status == "draft":
            await self._session.execute(delete(PoLineRow).where(PoLineRow.po_id == po.id))
            await self._add(*self._po_line_rows(po))
            return
        for line in po.lines:
            await self._session.execute(
                update(PoLineRow)
                .where(PoLineRow.id == line.id, PoLineRow.po_id == po.id)
                .values(received=line.received)
            )

    async def pos(
        self, tenant_id: UUID, query: PoQuery
    ) -> tuple[builtins.list[PurchaseOrder], int]:
        where: list[Any] = [PoRow.tenant_id == tenant_id]
        if query.statuses:
            where.append(PoRow.status.in_(list(query.statuses)))
        if query.vendor_id is not None:
            where.append(PoRow.vendor_id == query.vendor_id)
        if query.item_id is not None:
            where.append(
                PoRow.id.in_(
                    select(PoLineRow.po_id).where(
                        PoLineRow.tenant_id == tenant_id, PoLineRow.item_id == query.item_id
                    )
                )
            )
        if query.created_from is not None:
            where.append(PoRow.created_at >= _start(query.created_from))
        if query.created_to is not None:
            where.append(PoRow.created_at < _start(query.created_to + timedelta(days=1)))
        if query.q:
            pattern = _like(query.q)
            where.append(
                or_(
                    PoRow.number.ilike(pattern, escape="\\"),
                    PoRow.notes.ilike(pattern, escape="\\"),
                )
            )
        total = await self._session.scalar(select(func.count()).select_from(PoRow).where(*where))
        order = _sorted(
            query.sort,
            {
                "number": PoRow.number,
                "created_at": PoRow.created_at,
                "expected_on": PoRow.expected_on,
            },
        )
        ids = await self._session.scalars(
            select(PoRow.id)
            .where(*where)
            .order_by(order, PoRow.id)
            .limit(query.limit)
            .offset(query.offset)
        )
        found = [await self._one_po(tenant_id, i, lock=False) for i in ids]
        return [p for p in found if p is not None], int(total or 0)

    async def on_order(self, tenant_id: UUID, item_ids: Sequence[UUID]) -> dict[UUID, int]:
        if not item_ids:
            return {}
        ordered = await self._session.execute(
            select(
                PoLineRow.item_id,
                func.sum((PoLineRow.quantity - PoLineRow.received) * PoLineRow.units_per),
            )
            .join(PoRow, PoRow.id == PoLineRow.po_id)
            .where(
                PoRow.tenant_id == tenant_id,
                PoRow.status.in_(sorted(ON_ORDER)),
                PoLineRow.item_id.in_(list(item_ids)),
            )
            .group_by(PoLineRow.item_id)
        )
        bought = await self._session.execute(
            select(
                PurchaseLineRow.item_id,
                func.sum(PurchaseLineRow.quantity * PurchaseLineRow.units_per),
            )
            .join(PurchaseRow, PurchaseRow.id == PurchaseLineRow.purchase_id)
            .where(
                PurchaseRow.tenant_id == tenant_id,
                PurchaseRow.status == "draft",
                PurchaseLineRow.item_id.in_(list(item_ids)),
            )
            .group_by(PurchaseLineRow.item_id)
        )
        found: dict[UUID, int] = {}
        for item, left in [*ordered.tuples(), *bought.tuples()]:
            if item is not None:
                found[item] = found.get(item, 0) + int(left or 0)
        return {item: left for item, left in found.items() if left > 0}

    async def counts(self, tenant_id: UUID) -> tuple[int, int, int]:
        vendors = await self._session.scalar(
            select(func.count())
            .select_from(VendorRow)
            .where(VendorRow.tenant_id == tenant_id, VendorRow.active.is_(True))
        )
        orders = await self._session.scalar(
            select(func.count())
            .select_from(PoRow)
            .where(PoRow.tenant_id == tenant_id, PoRow.status.in_(sorted(ON_ORDER)))
        )
        purchases = await self._session.scalar(
            select(func.count())
            .select_from(PurchaseRow)
            .where(PurchaseRow.tenant_id == tenant_id, PurchaseRow.status == "draft")
        )
        return int(vendors or 0), int(orders or 0), int(purchases or 0)

    # ---- direct purchases -------------------------------------------------------------

    @staticmethod
    def _purchase_line_rows(purchase: Purchase) -> list[PurchaseLineRow]:
        return [
            PurchaseLineRow(
                id=line.id,
                tenant_id=purchase.tenant_id,
                purchase_id=purchase.id,
                line_no=line.line_no,
                item_id=line.item_id,
                description=line.description,
                quantity=line.quantity,
                unit_cost=line.unit_cost,
                purchase_unit=line.purchase_unit,
                units_per=line.units_per,
                lot=line.lot,
                expires_on=line.expires_on,
                serials=list(line.serials),
                movement_ids=list(line.movement_ids),
            )
            for line in purchase.lines
        ]

    @staticmethod
    def _purchase_values(purchase: Purchase) -> dict[str, Any]:
        return {
            "status": purchase.status,
            "purchased_on": purchase.purchased_on,
            "total": purchase.total,
            "location_id": purchase.location_id,
            "vendor_reference": purchase.vendor_reference,
            "notes": purchase.notes,
            "tracking": list(purchase.tracking),
            "status_reason": purchase.status_reason,
            "received_at": purchase.received_at,
            "received_by": purchase.received_by,
            "updated_at": purchase.updated_at,
        }

    async def add_purchase(self, purchase: Purchase) -> None:
        await self._add(
            PurchaseRow(
                id=purchase.id,
                tenant_id=purchase.tenant_id,
                number=purchase.number,
                vendor_id=purchase.vendor_id,
                currency=purchase.currency,
                created_at=purchase.created_at,
                created_by=purchase.created_by,
                source=purchase.source,
                legacy_id=purchase.legacy_id,
                **self._purchase_values(purchase),
            )
        )
        await self._add(*self._purchase_line_rows(purchase))

    async def _one_purchase(
        self, tenant_id: UUID, purchase_id: UUID, *, lock: bool
    ) -> Purchase | None:
        query = select(PurchaseRow).where(
            PurchaseRow.id == purchase_id, PurchaseRow.tenant_id == tenant_id
        )
        if lock:
            query = query.with_for_update()
        row = await self._session.scalar(query.execution_options(populate_existing=True))
        if row is None:
            return None
        lines = await self._session.scalars(
            select(PurchaseLineRow)
            .where(PurchaseLineRow.purchase_id == row.id)
            .order_by(PurchaseLineRow.line_no)
            .execution_options(populate_existing=True)
        )
        return Purchase(
            id=row.id,
            tenant_id=row.tenant_id,
            number=row.number,
            vendor_id=row.vendor_id,
            status=purchase_status_of(row.status),
            purchased_on=row.purchased_on,
            currency=row.currency,
            created_at=row.created_at,
            updated_at=row.updated_at,
            lines=tuple(
                PurchaseLine(
                    id=line.id,
                    line_no=line.line_no,
                    quantity=line.quantity,
                    unit_cost=line.unit_cost,
                    item_id=line.item_id,
                    description=line.description,
                    purchase_unit=line.purchase_unit,
                    units_per=line.units_per,
                    lot=line.lot,
                    expires_on=line.expires_on,
                    serials=tuple(line.serials),
                    movement_ids=tuple(line.movement_ids),
                )
                for line in lines
            ),
            location_id=row.location_id,
            vendor_reference=row.vendor_reference,
            notes=row.notes,
            tracking=tuple(str(t) for t in row.tracking),
            status_reason=row.status_reason,
            received_at=row.received_at,
            received_by=row.received_by,
            created_by=row.created_by,
            source=_source(row.source),
            legacy_id=row.legacy_id,
        )

    async def get_purchase(self, tenant_id: UUID, purchase_id: UUID) -> Purchase | None:
        return await self._one_purchase(tenant_id, purchase_id, lock=False)

    async def lock_purchase(self, tenant_id: UUID, purchase_id: UUID) -> Purchase | None:
        return await self._one_purchase(tenant_id, purchase_id, lock=True)

    async def save_purchase(self, purchase: Purchase, *, lines: bool) -> None:
        await self._session.execute(
            update(PurchaseRow)
            .where(PurchaseRow.id == purchase.id, PurchaseRow.tenant_id == purchase.tenant_id)
            .values(**self._purchase_values(purchase))
        )
        if not lines:
            return
        if purchase.status == "draft":
            await self._session.execute(
                delete(PurchaseLineRow).where(PurchaseLineRow.purchase_id == purchase.id)
            )
            await self._add(*self._purchase_line_rows(purchase))
            return
        for line in purchase.lines:
            await self._session.execute(
                update(PurchaseLineRow)
                .where(PurchaseLineRow.id == line.id, PurchaseLineRow.purchase_id == purchase.id)
                .values(movement_ids=list(line.movement_ids))
            )

    async def purchases(
        self, tenant_id: UUID, query: PurchaseQuery
    ) -> tuple[builtins.list[Purchase], int]:
        where: list[Any] = [PurchaseRow.tenant_id == tenant_id]
        if query.statuses:
            where.append(PurchaseRow.status.in_(list(query.statuses)))
        if query.vendor_id is not None:
            where.append(PurchaseRow.vendor_id == query.vendor_id)
        if query.item_id is not None:
            where.append(
                PurchaseRow.id.in_(
                    select(PurchaseLineRow.purchase_id).where(
                        PurchaseLineRow.tenant_id == tenant_id,
                        PurchaseLineRow.item_id == query.item_id,
                    )
                )
            )
        if query.purchased_from is not None:
            where.append(PurchaseRow.purchased_on >= query.purchased_from)
        if query.purchased_to is not None:
            where.append(PurchaseRow.purchased_on <= query.purchased_to)
        if query.q:
            pattern = _like(query.q)
            where.append(
                or_(
                    PurchaseRow.number.ilike(pattern, escape="\\"),
                    PurchaseRow.vendor_reference.ilike(pattern, escape="\\"),
                    PurchaseRow.notes.ilike(pattern, escape="\\"),
                )
            )
        total = await self._session.scalar(
            select(func.count()).select_from(PurchaseRow).where(*where)
        )
        order = _sorted(
            query.sort, {"purchased_on": PurchaseRow.purchased_on, "number": PurchaseRow.number}
        )
        ids = await self._session.scalars(
            select(PurchaseRow.id)
            .where(*where)
            .order_by(order, PurchaseRow.number.desc())
            .limit(query.limit)
            .offset(query.offset)
        )
        found = [await self._one_purchase(tenant_id, i, lock=False) for i in ids]
        return [p for p in found if p is not None], int(total or 0)

    # ---- vendors' catalogs ------------------------------------------------------------

    @staticmethod
    def _vendor_item(row: VendorItemRow) -> VendorItem:
        return VendorItem(
            id=row.id,
            tenant_id=row.tenant_id,
            vendor_id=row.vendor_id,
            item_id=row.item_id,
            unit_cost=row.unit_cost,
            currency=row.currency,
            created_at=row.created_at,
            updated_at=row.updated_at,
            vendor_part_number=row.vendor_part_number,
            minimum_order=row.minimum_order,
            preferred=row.preferred,
            active=row.active,
            notes=row.notes,
            created_by=row.created_by,
            purchase_unit=row.purchase_unit,
            units_per_purchase=row.units_per_purchase,
        )

    @staticmethod
    def _vendor_item_values(item: VendorItem) -> dict[str, Any]:
        return {
            "purchase_unit": item.purchase_unit,
            "units_per_purchase": item.units_per_purchase,
            "vendor_part_number": item.vendor_part_number,
            "unit_cost": item.unit_cost,
            "currency": item.currency,
            "minimum_order": item.minimum_order,
            "preferred": item.preferred,
            "active": item.active,
            "notes": item.notes,
            "updated_at": item.updated_at,
        }

    async def add_vendor_item(self, item: VendorItem) -> None:
        await self._add(
            VendorItemRow(
                id=item.id,
                tenant_id=item.tenant_id,
                vendor_id=item.vendor_id,
                item_id=item.item_id,
                created_at=item.created_at,
                created_by=item.created_by,
                **self._vendor_item_values(item),
            )
        )

    async def get_vendor_item(self, tenant_id: UUID, vendor_item_id: UUID) -> VendorItem | None:
        row = await self._session.scalar(
            select(VendorItemRow)
            .where(VendorItemRow.id == vendor_item_id, VendorItemRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return self._vendor_item(row) if row is not None else None

    async def vendor_item_for(
        self, tenant_id: UUID, vendor_id: UUID, item_id: UUID
    ) -> VendorItem | None:
        row = await self._session.scalar(
            select(VendorItemRow)
            .where(
                VendorItemRow.tenant_id == tenant_id,
                VendorItemRow.vendor_id == vendor_id,
                VendorItemRow.item_id == item_id,
            )
            .execution_options(populate_existing=True)
        )
        return self._vendor_item(row) if row is not None else None

    async def save_vendor_item(self, item: VendorItem) -> None:
        await self._session.flush()
        try:
            async with self._session.begin_nested():
                await self._session.execute(
                    update(VendorItemRow)
                    .where(VendorItemRow.id == item.id, VendorItemRow.tenant_id == item.tenant_id)
                    .values(**self._vendor_item_values(item))
                )
        except IntegrityError as error:
            for name, words in _CONFLICTS.items():
                if name in str(error.orig):
                    raise ConflictError(words) from error
            raise

    async def vendor_items(
        self,
        tenant_id: UUID,
        *,
        vendor_id: UUID | None,
        item_id: UUID | None,
        active_only: bool,
    ) -> builtins.list[VendorItem]:
        where: list[Any] = [VendorItemRow.tenant_id == tenant_id]
        if vendor_id is not None:
            where.append(VendorItemRow.vendor_id == vendor_id)
        if item_id is not None:
            where.append(VendorItemRow.item_id == item_id)
        if active_only:
            where.append(VendorItemRow.active.is_(True))
        rows = await self._session.scalars(
            select(VendorItemRow)
            .where(*where)
            .order_by(
                VendorItemRow.preferred.desc(),
                VendorItemRow.vendor_part_number,
                VendorItemRow.id,
            )
            .limit(1000)
            .execution_options(populate_existing=True)
        )
        return [self._vendor_item(r) for r in rows]

    # ---- receipts ---------------------------------------------------------------------

    async def _receipt(self, row: ReceiptRow) -> Receipt:
        lines = await self._session.scalars(
            select(ReceiptLineRow)
            .where(ReceiptLineRow.receipt_id == row.id)
            .order_by(ReceiptLineRow.id)
        )
        return Receipt(
            id=row.id,
            tenant_id=row.tenant_id,
            po_id=row.po_id,
            idempotency_key=row.idempotency_key,
            received_on=row.received_on,
            created_at=row.created_at,
            lines=tuple(
                ReceiptLine(
                    id=line.id,
                    po_line_id=line.po_line_id,
                    quantity=line.quantity,
                    lot=line.lot,
                    expires_on=line.expires_on,
                    serials=tuple(line.serials),
                    movement_ids=tuple(line.movement_ids),
                )
                for line in lines
            ),
            location_id=row.location_id,
            by_user=row.by_user,
        )

    async def receipt_by_key(self, tenant_id: UUID, key: str) -> Receipt | None:
        row = await self._session.scalar(
            select(ReceiptRow).where(
                ReceiptRow.tenant_id == tenant_id, ReceiptRow.idempotency_key == key
            )
        )
        return await self._receipt(row) if row is not None else None

    async def add_receipt(self, receipt: Receipt) -> None:
        await self._add(
            ReceiptRow(
                id=receipt.id,
                tenant_id=receipt.tenant_id,
                po_id=receipt.po_id,
                idempotency_key=receipt.idempotency_key,
                received_on=receipt.received_on,
                location_id=receipt.location_id,
                by_user=receipt.by_user,
                created_at=receipt.created_at,
            )
        )
        await self._add(
            *[
                ReceiptLineRow(
                    id=line.id,
                    tenant_id=receipt.tenant_id,
                    receipt_id=receipt.id,
                    po_line_id=line.po_line_id,
                    quantity=line.quantity,
                    lot=line.lot,
                    expires_on=line.expires_on,
                    serials=list(line.serials),
                    movement_ids=list(line.movement_ids),
                )
                for line in receipt.lines
            ],
        )

    async def receipts(self, tenant_id: UUID, po_id: UUID) -> builtins.list[Receipt]:
        rows = await self._session.scalars(
            select(ReceiptRow)
            .where(ReceiptRow.tenant_id == tenant_id, ReceiptRow.po_id == po_id)
            .order_by(ReceiptRow.created_at, ReceiptRow.id)
        )
        return [await self._receipt(r) for r in rows]

    # ---- bills ------------------------------------------------------------------------

    def _bill_values(self, bill: Bill) -> dict[str, Any]:
        return {
            "status": bill.status,
            "status_reason": bill.status_reason,
            "issues": list(bill.issues),
            "alerted": bill.alerted,
            "scheduled_on": bill.scheduled_on,
            "approved_by": bill.approved_by,
            "approved_at": bill.approved_at,
            "updated_at": bill.updated_at,
            "adjusted": bill.adjusted,
        }

    async def add_bill(self, bill: Bill) -> None:
        await self._add(
            BillRow(
                id=bill.id,
                tenant_id=bill.tenant_id,
                vendor_id=bill.vendor_id,
                invoice_number=bill.invoice_number,
                bill_date=bill.bill_date,
                due_date=bill.due_date,
                currency=bill.currency,
                total=bill.gross,
                po_id=bill.po_id,
                notes=bill.notes,
                entered_by=bill.entered_by,
                created_at=bill.created_at,
                source=bill.source,
                legacy_id=bill.legacy_id,
                patient_sealed=(
                    _seal_patient(bill, await field_cipher(self._session))
                    if bill.patient is not None
                    else None
                ),
                **self._bill_values(bill),
            )
        )
        await self._add(
            *[
                BillLineRow(
                    id=line.id,
                    tenant_id=bill.tenant_id,
                    bill_id=bill.id,
                    line_no=line.line_no,
                    po_line_id=line.po_line_id,
                    description=line.description,
                    quantity=line.quantity,
                    unit_cost=line.unit_cost,
                    modifiers=list(line.modifiers),
                )
                for line in bill.lines
            ]
        )

    async def _one_bill(self, tenant_id: UUID, bill_id: UUID, *, lock: bool) -> Bill | None:
        query = select(BillRow).where(BillRow.id == bill_id, BillRow.tenant_id == tenant_id)
        if lock:
            query = query.with_for_update()
        row = await self._session.scalar(query.execution_options(populate_existing=True))
        if row is None:
            return None
        lines = await self._session.scalars(
            select(BillLineRow).where(BillLineRow.bill_id == row.id).order_by(BillLineRow.line_no)
        )
        return Bill(
            id=row.id,
            tenant_id=row.tenant_id,
            vendor_id=row.vendor_id,
            invoice_number=row.invoice_number,
            bill_date=row.bill_date,
            due_date=row.due_date,
            currency=row.currency,
            status=bill_status_of(row.status),
            created_at=row.created_at,
            updated_at=row.updated_at,
            lines=tuple(
                BillLine(
                    id=line.id,
                    line_no=line.line_no,
                    quantity=line.quantity,
                    unit_cost=line.unit_cost,
                    description=line.description,
                    po_line_id=line.po_line_id,
                    modifiers=tuple(line.modifiers or ()),
                )
                for line in lines
            ),
            po_id=row.po_id,
            notes=row.notes,
            status_reason=row.status_reason,
            issues=tuple(str(i) for i in row.issues),
            alerted=row.alerted,
            scheduled_on=row.scheduled_on,
            entered_by=row.entered_by,
            approved_by=row.approved_by,
            approved_at=row.approved_at,
            source=_source(row.source),
            legacy_id=row.legacy_id,
            adjusted=row.adjusted,
            patient=(
                _open_patient(row, await field_cipher(self._session))
                if row.patient_sealed is not None
                else None
            ),
        )

    async def get_bill(self, tenant_id: UUID, bill_id: UUID) -> Bill | None:
        return await self._one_bill(tenant_id, bill_id, lock=False)

    async def lock_bill(self, tenant_id: UUID, bill_id: UUID) -> Bill | None:
        return await self._one_bill(tenant_id, bill_id, lock=True)

    async def save_bill(self, bill: Bill) -> None:
        await self._session.execute(
            update(BillRow)
            .where(BillRow.id == bill.id, BillRow.tenant_id == bill.tenant_id)
            .values(**self._bill_values(bill))
        )

    async def bills(self, tenant_id: UUID, query: BillQuery) -> tuple[builtins.list[Bill], int]:
        where: list[Any] = [BillRow.tenant_id == tenant_id]
        if query.statuses:
            where.append(BillRow.status.in_(list(query.statuses)))
        if query.vendor_id is not None:
            where.append(BillRow.vendor_id == query.vendor_id)
        if query.po_id is not None:
            where.append(BillRow.po_id == query.po_id)
        if query.bill_from is not None:
            where.append(BillRow.bill_date >= query.bill_from)
        if query.bill_to is not None:
            where.append(BillRow.bill_date <= query.bill_to)
        if query.due_from is not None:
            where.append(BillRow.due_date >= query.due_from)
        if query.due_to is not None:
            where.append(BillRow.due_date <= query.due_to)
        if query.q:
            pattern = _like(query.q)
            where.append(
                or_(
                    BillRow.invoice_number.ilike(pattern, escape="\\"),
                    BillRow.notes.ilike(pattern, escape="\\"),
                )
            )
        total = await self._session.scalar(select(func.count()).select_from(BillRow).where(*where))
        order = _sorted(
            query.sort,
            {
                "bill_date": BillRow.bill_date,
                "due_date": BillRow.due_date,
                "invoice_number": BillRow.invoice_number,
                "created_at": BillRow.created_at,
            },
        )
        ids = await self._session.scalars(
            select(BillRow.id)
            .where(*where)
            .order_by(order, BillRow.id)
            .limit(query.limit)
            .offset(query.offset)
        )
        found = [await self._one_bill(tenant_id, i, lock=False) for i in ids]
        return [b for b in found if b is not None], int(total or 0)

    async def billed_quantities(
        self, tenant_id: UUID, po_id: UUID, *, except_bill: UUID
    ) -> dict[UUID, int]:
        rows = await self._session.execute(
            select(BillLineRow.po_line_id, func.sum(BillLineRow.quantity))
            .join(BillRow, BillRow.id == BillLineRow.bill_id)
            .where(
                BillRow.tenant_id == tenant_id,
                BillRow.po_id == po_id,
                BillRow.id != except_bill,
                BillRow.status != "void",
                BillLineRow.po_line_id.is_not(None),
            )
            .group_by(BillLineRow.po_line_id)
        )
        return {line: int(quantity) for line, quantity in rows if line is not None}

    # ---- payments ---------------------------------------------------------------------

    async def add_payment(self, payment: Payment) -> None:
        await self._add(
            PaymentRow(
                id=payment.id,
                tenant_id=payment.tenant_id,
                vendor_id=payment.vendor_id,
                paid_on=payment.paid_on,
                method=payment.method,
                reference=payment.reference,
                currency=payment.currency,
                total=payment.total,
                comments=payment.comments,
                recorded_by=payment.recorded_by,
                voided_at=payment.voided_at,
                void_reason=payment.void_reason,
                created_at=payment.created_at,
                source=payment.source,
                legacy_id=payment.legacy_id,
            )
        )
        await self._add(
            *[
                PaymentLineRow(
                    payment_id=payment.id,
                    bill_id=line.bill_id,
                    tenant_id=payment.tenant_id,
                    amount=line.amount,
                )
                for line in payment.lines
            ]
        )

    async def _payment(self, row: PaymentRow) -> Payment:
        lines = await self._session.scalars(
            select(PaymentLineRow).where(PaymentLineRow.payment_id == row.id)
        )
        return Payment(
            id=row.id,
            tenant_id=row.tenant_id,
            vendor_id=row.vendor_id,
            paid_on=row.paid_on,
            method=method_of(row.method),
            currency=row.currency,
            created_at=row.created_at,
            lines=tuple(PaymentLine(line.bill_id, line.amount) for line in lines),
            reference=row.reference,
            comments=row.comments,
            recorded_by=row.recorded_by,
            voided_at=row.voided_at,
            void_reason=row.void_reason,
            source=_source(row.source),
            legacy_id=row.legacy_id,
        )

    async def get_payment(self, tenant_id: UUID, payment_id: UUID) -> Payment | None:
        row = await self._session.scalar(
            select(PaymentRow)
            .where(PaymentRow.id == payment_id, PaymentRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return await self._payment(row) if row is not None else None

    async def save_payment(self, payment: Payment) -> None:
        await self._session.execute(
            update(PaymentRow)
            .where(PaymentRow.id == payment.id, PaymentRow.tenant_id == payment.tenant_id)
            .values(voided_at=payment.voided_at, void_reason=payment.void_reason)
        )

    async def payments(
        self, tenant_id: UUID, query: PaymentQuery
    ) -> tuple[builtins.list[Payment], int]:
        where: list[Any] = [PaymentRow.tenant_id == tenant_id]
        if query.methods:
            where.append(PaymentRow.method.in_(list(query.methods)))
        if query.vendor_id is not None:
            where.append(PaymentRow.vendor_id == query.vendor_id)
        if query.paid_from is not None:
            where.append(PaymentRow.paid_on >= query.paid_from)
        if query.paid_to is not None:
            where.append(PaymentRow.paid_on <= query.paid_to)
        if query.voided is not None:
            where.append(
                PaymentRow.voided_at.is_not(None)
                if query.voided
                else PaymentRow.voided_at.is_(None)
            )
        if query.q:
            where.append(PaymentRow.reference.ilike(_like(query.q), escape="\\"))
        total = await self._session.scalar(
            select(func.count()).select_from(PaymentRow).where(*where)
        )
        order = _sorted(
            query.sort, {"paid_on": PaymentRow.paid_on, "created_at": PaymentRow.created_at}
        )
        rows = await self._session.scalars(
            select(PaymentRow)
            .where(*where)
            .order_by(order, PaymentRow.id)
            .limit(query.limit)
            .offset(query.offset)
        )
        return [await self._payment(r) for r in rows], int(total or 0)

    # ---- credits ----------------------------------------------------------------------

    def _credit(self, row: CreditRow) -> Credit:
        return Credit(
            id=row.id,
            tenant_id=row.tenant_id,
            vendor_id=row.vendor_id,
            number=row.number,
            credit_date=row.credit_date,
            currency=row.currency,
            amount=row.amount,
            created_at=row.created_at,
            reason=row.reason,
            recorded_by=row.recorded_by,
            source=_source(row.source),
            legacy_id=row.legacy_id,
        )

    async def add_credit(self, credit: Credit) -> None:
        await self._add(
            CreditRow(
                id=credit.id,
                tenant_id=credit.tenant_id,
                vendor_id=credit.vendor_id,
                number=credit.number,
                credit_date=credit.credit_date,
                currency=credit.currency,
                amount=credit.amount,
                reason=credit.reason,
                recorded_by=credit.recorded_by,
                created_at=credit.created_at,
                source=credit.source,
                legacy_id=credit.legacy_id,
            )
        )

    async def get_credit(self, tenant_id: UUID, credit_id: UUID) -> Credit | None:
        row = await self._session.scalar(
            select(CreditRow).where(CreditRow.id == credit_id, CreditRow.tenant_id == tenant_id)
        )
        return self._credit(row) if row is not None else None

    async def credits(
        self, tenant_id: UUID, query: CreditQuery
    ) -> tuple[builtins.list[Credit], int]:
        where: list[Any] = [CreditRow.tenant_id == tenant_id]
        if query.vendor_id is not None:
            where.append(CreditRow.vendor_id == query.vendor_id)
        if query.credit_from is not None:
            where.append(CreditRow.credit_date >= query.credit_from)
        if query.credit_to is not None:
            where.append(CreditRow.credit_date <= query.credit_to)
        if query.q:
            pattern = _like(query.q)
            where.append(
                or_(
                    CreditRow.number.ilike(pattern, escape="\\"),
                    CreditRow.reason.ilike(pattern, escape="\\"),
                )
            )
        total = await self._session.scalar(
            select(func.count()).select_from(CreditRow).where(*where)
        )
        order = _sorted(
            query.sort, {"credit_date": CreditRow.credit_date, "number": CreditRow.number}
        )
        rows = await self._session.scalars(
            select(CreditRow)
            .where(*where)
            .order_by(order, CreditRow.id)
            .limit(query.limit)
            .offset(query.offset)
        )
        return [self._credit(r) for r in rows], int(total or 0)

    # ---- the ledger -------------------------------------------------------------------

    async def add_rows(self, rows: Sequence[LedgerRow]) -> None:
        if not rows:
            return
        await self._add(
            *[
                LedgerRowModel(
                    id=r.id,
                    tenant_id=r.tenant_id,
                    posting_id=r.posting_id,
                    at=r.at,
                    kind=r.kind,
                    vendor_id=r.vendor_id,
                    amount=r.amount,
                    currency=r.currency,
                    bill_id=r.bill_id,
                    payment_id=r.payment_id,
                    credit_id=r.credit_id,
                    reverses_id=r.reverses_id,
                    note=r.note,
                    by_user=r.by_user,
                )
                for r in rows
            ]
        )

    async def ledger(
        self, tenant_id: UUID, query: LedgerQuery
    ) -> tuple[builtins.list[LedgerRow], int]:
        where: list[Any] = [LedgerRowModel.tenant_id == tenant_id]
        if query.vendor_id is not None:
            where.append(LedgerRowModel.vendor_id == query.vendor_id)
        if query.bill_id is not None:
            where.append(LedgerRowModel.bill_id == query.bill_id)
        if query.kinds:
            where.append(LedgerRowModel.kind.in_(list(query.kinds)))
        if query.at_from is not None:
            where.append(LedgerRowModel.at >= _start(query.at_from))
        if query.at_to is not None:
            where.append(LedgerRowModel.at < _start(query.at_to + timedelta(days=1)))
        total = await self._session.scalar(
            select(func.count()).select_from(LedgerRowModel).where(*where)
        )
        rows = await self._session.scalars(
            select(LedgerRowModel)
            .where(*where)
            .order_by(LedgerRowModel.seq)
            .limit(query.limit)
            .offset(query.offset)
        )
        return [_ledger(r) for r in rows], int(total or 0)

    async def rows_of(
        self, tenant_id: UUID, *, bill_id: UUID | None = None, payment_id: UUID | None = None
    ) -> builtins.list[LedgerRow]:
        where: list[Any] = [LedgerRowModel.tenant_id == tenant_id]
        if bill_id is not None:
            where.append(LedgerRowModel.bill_id == bill_id)
        if payment_id is not None:
            where.append(LedgerRowModel.payment_id == payment_id)
        rows = await self._session.scalars(
            select(LedgerRowModel).where(*where).order_by(LedgerRowModel.seq)
        )
        return [_ledger(r) for r in rows]

    async def _sum(self, *where: Any) -> int:
        found = await self._session.scalar(
            select(func.coalesce(func.sum(LedgerRowModel.amount), 0)).where(*where)
        )
        return int(found or 0)

    async def bill_balance(self, tenant_id: UUID, bill_id: UUID) -> int:
        return await self._sum(
            LedgerRowModel.tenant_id == tenant_id, LedgerRowModel.bill_id == bill_id
        )

    async def credit_left(self, tenant_id: UUID, credit_id: UUID) -> int:
        return -await self._sum(
            LedgerRowModel.tenant_id == tenant_id,
            LedgerRowModel.credit_id == credit_id,
            LedgerRowModel.bill_id.is_(None),
        )

    async def vendor_balance(self, tenant_id: UUID, vendor_id: UUID) -> tuple[int, int]:
        owed = await self._sum(
            LedgerRowModel.tenant_id == tenant_id, LedgerRowModel.vendor_id == vendor_id
        )
        unapplied = -await self._sum(
            LedgerRowModel.tenant_id == tenant_id,
            LedgerRowModel.vendor_id == vendor_id,
            LedgerRowModel.credit_id.is_not(None),
            LedgerRowModel.bill_id.is_(None),
        )
        return owed, unapplied

    async def open_bills(
        self, tenant_id: UUID, vendor_id: UUID | None = None
    ) -> builtins.list[OpenBill]:
        balance = func.sum(LedgerRowModel.amount)
        where: list[Any] = [
            BillRow.tenant_id == tenant_id,
            BillRow.status.in_(sorted(POSTED)),
        ]
        if vendor_id is not None:
            where.append(BillRow.vendor_id == vendor_id)
        rows = await self._session.execute(
            select(BillRow.id, BillRow.vendor_id, BillRow.due_date, balance)
            .join(LedgerRowModel, LedgerRowModel.bill_id == BillRow.id)
            .where(*where)
            .group_by(BillRow.id, BillRow.vendor_id, BillRow.due_date)
            .having(balance != 0)
        )
        return [OpenBill(b, v, d, int(s)) for b, v, d, s in rows]

    async def unapplied_credits(self, tenant_id: UUID) -> dict[UUID, int]:
        rows = await self._session.execute(
            select(LedgerRowModel.vendor_id, func.sum(LedgerRowModel.amount))
            .where(
                LedgerRowModel.tenant_id == tenant_id,
                LedgerRowModel.credit_id.is_not(None),
                LedgerRowModel.bill_id.is_(None),
            )
            .group_by(LedgerRowModel.vendor_id)
        )
        return {v: -int(s) for v, s in rows if s}

    # ---- history and settings ---------------------------------------------------------

    async def add_move(self, move: StatusMove) -> None:
        self._session.add(
            HistoryRow(
                id=move.id,
                tenant_id=move.tenant_id,
                record_kind=move.record_kind,
                record_id=move.record_id,
                from_status=move.from_status,
                to_status=move.to_status,
                at=move.at,
                origin=move.origin,
                by_user=move.by_user,
                reason=move.reason,
            )
        )
        await self._session.flush()

    async def moves(
        self, tenant_id: UUID, kind: RecordKind, record_id: UUID
    ) -> builtins.list[StatusMove]:
        rows = await self._session.scalars(
            select(HistoryRow)
            .where(
                HistoryRow.tenant_id == tenant_id,
                HistoryRow.record_kind == kind,
                HistoryRow.record_id == record_id,
            )
            .order_by(HistoryRow.at, HistoryRow.seq)
        )
        return [
            StatusMove(
                id=r.id,
                tenant_id=r.tenant_id,
                record_kind=kind,
                record_id=r.record_id,
                from_status=r.from_status,
                to_status=r.to_status,
                at=r.at,
                by_user=r.by_user,
                origin="person" if r.origin == "person" else "system",
                reason=r.reason,
            )
            for r in rows
        ]

    async def settings(self, tenant_id: UUID) -> Settings | None:
        row = await self._session.get(SettingsRow, tenant_id, populate_existing=True)
        if row is None:
            return None
        return Settings(
            tenant_id=row.tenant_id,
            currency=row.currency,
            approval_limits={
                str(k): (int(v) if v is not None else None) for k, v in row.approval_limits.items()
            },
            same_person_limit=row.same_person_limit,
            quantity_tolerance_percent=row.quantity_tolerance_percent,
            price_tolerance_percent=row.price_tolerance_percent,
            price_tolerance_amount=row.price_tolerance_amount,
            alerts=row.alerts,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_settings(self, settings: Settings) -> None:
        values = {
            "currency": settings.currency,
            "approval_limits": dict(settings.approval_limits),
            "same_person_limit": settings.same_person_limit,
            "quantity_tolerance_percent": settings.quantity_tolerance_percent,
            "price_tolerance_percent": settings.price_tolerance_percent,
            "price_tolerance_amount": settings.price_tolerance_amount,
            "alerts": settings.alerts,
            "updated_at": settings.updated_at,
            "updated_by": settings.updated_by,
        }
        statement = insert(SettingsRow).values(tenant_id=settings.tenant_id, **values)
        await self._session.execute(
            statement.on_conflict_do_update(index_elements=[SettingsRow.tenant_id], set_=values)
        )
