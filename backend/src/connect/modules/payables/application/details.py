"""The details the old Inventory screens keep about a vendor or a purchase order, their
change history, and notes on purchase orders and purchases.

Who may do it is decided by the route's permission. Every call names the organization; a
vendor, order or purchase of another one is answered as not found (by the payables
service). Notes are kept, sealed, with payables' other notes.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any, Literal, Protocol
from uuid import UUID, uuid4

from connect.modules.payables.application.service import PayablesService
from connect.modules.payables.domain.details import (
    DetailChange,
    DetailKind,
    PoDetails,
    VendorDetails,
    clean_po_details,
    clean_vendor_details,
    differences,
    kept_tracking,
    po_details_data,
    po_details_of,
    po_fields,
    vendor_details_data,
    vendor_details_of,
    vendor_fields,
)
from connect.modules.payables.domain.invoices import Note, clean_note
from connect.modules.payables.domain.records import StatusMove
from connect.platform.common.errors import ValidationError
from connect.platform.common.time import utcnow

MAX_AT_ONCE = 200
RecordNoteKind = Literal["po", "purchase"]


class DetailStore(Protocol):
    async def get(
        self, tenant_id: UUID, kind: DetailKind, record_id: UUID
    ) -> dict[str, Any] | None: ...

    async def many(
        self, tenant_id: UUID, kind: DetailKind, record_ids: Sequence[UUID]
    ) -> dict[UUID, dict[str, Any]]: ...

    async def save(
        self,
        tenant_id: UUID,
        kind: DetailKind,
        record_id: UUID,
        data: dict[str, Any],
        at: datetime,
        by: UUID | None,
    ) -> None: ...

    async def add_change(self, change: DetailChange) -> None: ...

    async def changes(
        self, tenant_id: UUID, kind: DetailKind, record_id: UUID
    ) -> builtins.list[DetailChange]: ...


class MoveStore(Protocol):
    """Payables' record history, where a vendor's audit is kept."""

    async def add_move(self, move: StatusMove) -> None: ...


class NoteStore(Protocol):
    """Payables' sealed notes."""

    async def add_note(self, note: Note) -> None: ...

    async def notes(self, tenant_id: UUID, kind: Any, record_id: UUID) -> builtins.list[Note]: ...


class DetailService:
    def __init__(
        self,
        store: DetailStore,
        payables: PayablesService,
        notes: NoteStore,
        moves: MoveStore,
        *,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._payables = payables
        self._notes = notes
        self._moves = moves
        self._now = now
        self._new_id = new_id

    async def _record(
        self,
        tenant_id: UUID,
        kind: DetailKind,
        record_id: UUID,
        added: bool,
        before: Mapping[str, object],
        after: Mapping[str, object],
        by: UUID | None,
    ) -> None:
        fields = differences(before, after)
        if not fields:
            return
        await self._store.add_change(
            DetailChange(
                id=self._new_id(),
                tenant_id=tenant_id,
                kind=kind,
                record_id=record_id,
                at=self._now(),
                action="added" if added else "changed",
                fields=fields,
                by_user=by,
            )
        )

    # ---- vendors ---------------------------------------------------------------------------

    async def vendor_details(self, tenant_id: UUID, vendor_id: UUID) -> VendorDetails:
        await self._payables.vendor(tenant_id, vendor_id)
        return vendor_details_of(await self._store.get(tenant_id, "vendor", vendor_id))

    async def many_vendor_details(
        self, tenant_id: UUID, vendor_ids: Sequence[UUID]
    ) -> dict[UUID, VendorDetails]:
        """The details kept for these vendors; a vendor with none (or not found) is left out."""
        if len(vendor_ids) > MAX_AT_ONCE:
            raise ValidationError(f"at most {MAX_AT_ONCE} vendors at once")
        found = await self._store.many(tenant_id, "vendor", list(dict.fromkeys(vendor_ids)))
        return {vendor_id: vendor_details_of(raw) for vendor_id, raw in found.items()}

    async def save_vendor_details(
        self, tenant_id: UUID, by: UUID, vendor_id: UUID, details: VendorDetails
    ) -> VendorDetails:
        """The vendor's audit (payables' history) gets which details changed, like a change
        to the vendor itself, never their values."""
        vendor = await self._payables.vendor(tenant_id, vendor_id)
        raw = await self._store.get(tenant_id, "vendor", vendor_id)
        before = vendor_details_of(raw)
        kept = clean_vendor_details(details)
        await self._store.save(
            tenant_id, "vendor", vendor_id, vendor_details_data(kept), self._now(), by
        )
        changed = differences(vendor_fields(before), vendor_fields(kept))
        if changed:
            status = "active" if vendor.active else "inactive"
            await self._moves.add_move(
                StatusMove(
                    id=self._new_id(),
                    tenant_id=tenant_id,
                    record_kind="vendor",
                    record_id=vendor_id,
                    from_status=status,
                    to_status=status,
                    at=self._now(),
                    by_user=by,
                    reason="changed: " + ", ".join(changed),
                )
            )
        return kept

    # ---- purchase orders -------------------------------------------------------------------

    async def po_details(self, tenant_id: UUID, po_id: UUID) -> PoDetails:
        po = await self._payables.po(tenant_id, po_id)
        return kept_tracking(po_details_of(await self._store.get(tenant_id, "po", po_id)), po)

    async def many_po_details(
        self, tenant_id: UUID, po_ids: Sequence[UUID]
    ) -> dict[UUID, PoDetails]:
        """The details kept for these orders; an order with none (or not found) is left out.
        Tracking notes are not checked against the orders here."""
        if len(po_ids) > MAX_AT_ONCE:
            raise ValidationError(f"at most {MAX_AT_ONCE} orders at once")
        found = await self._store.many(tenant_id, "po", list(dict.fromkeys(po_ids)))
        return {po_id: po_details_of(raw) for po_id, raw in found.items()}

    async def save_po_details(
        self, tenant_id: UUID, by: UUID, po_id: UUID, details: PoDetails
    ) -> PoDetails:
        po = await self._payables.po(tenant_id, po_id)
        raw = await self._store.get(tenant_id, "po", po_id)
        before = kept_tracking(po_details_of(raw), po)
        kept = clean_po_details(details, po, before, self._now())
        await self._store.save(tenant_id, "po", po_id, po_details_data(kept), self._now(), by)
        numbers = {line.id: line.line_no for line in po.lines}
        await self._record(
            tenant_id,
            "po",
            po_id,
            raw is None,
            po_fields(before, numbers),
            po_fields(kept, numbers),
            by,
        )
        return kept

    async def changes(self, tenant_id: UUID, po_id: UUID) -> list[DetailChange]:
        """A purchase order's detail changes, newest first. A vendor's are in its history."""
        await self._payables.po(tenant_id, po_id)
        return await self._store.changes(tenant_id, "po", po_id)

    # ---- notes on orders and purchases -----------------------------------------------------

    async def _known(self, tenant_id: UUID, kind: RecordNoteKind, record_id: UUID) -> None:
        if kind == "po":
            await self._payables.po(tenant_id, record_id)
        else:
            await self._payables.purchase(tenant_id, record_id)

    async def add_note(
        self, tenant_id: UUID, by: UUID, kind: RecordNoteKind, record_id: UUID, text: str
    ) -> Note:
        await self._known(tenant_id, kind, record_id)
        note = Note(
            id=self._new_id(),
            tenant_id=tenant_id,
            kind=kind,
            record_id=record_id,
            text=clean_note(text),
            at=self._now(),
            by_user=by,
        )
        await self._notes.add_note(note)
        return note

    async def notes(self, tenant_id: UUID, kind: RecordNoteKind, record_id: UUID) -> list[Note]:
        """Newest first."""
        await self._known(tenant_id, kind, record_id)
        return await self._notes.notes(tenant_id, kind, record_id)
