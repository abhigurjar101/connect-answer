"""Fulfilment: serial and lot scans on an order's delivery, the stock items' scan
settings, the units dispensed (read by billing narratives), and candidate masks.

Who may do it is decided before the call. An order of another organization is answered as
not found. Scanning is optional: a scan with warnings is kept only when the person says so,
and delivery waits for scans only for stock items the organization switched "serial
required" or "lot required" on (`missing`, wired into delivery as its `ScanGate`).

Connect Intelligence is told, ids and codes only, when a person keeps a scan despite a
warning (`orders.check_overridden`) and which candidate mask a person picked
(`intake.field_confirmed` when it was the first suggestion, else `intake.field_corrected`).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID, uuid4

from connect.modules.orders.application.fulfilment_ports import (
    DeviceLookup,
    FulfilmentStore,
    MaskEvidenceSource,
    StockItems,
)
from connect.modules.orders.application.ports import OrderStore, Stock
from connect.modules.orders.domain.masks import (
    MASK_CODES,
    RULES,
    RULES_VERSION,
    SIGNALS,
    SIZES,
    Candidate,
    Evidence,
    FittingRule,
    MaskFacts,
    MaskSelection,
    MaskStyle,
    PriorMask,
    Signal,
    candidates,
    clean_note,
    clean_size,
    document_query,
    is_pap_order,
    rank_of,
    style_of,
)
from connect.modules.orders.domain.orders import Order
from connect.modules.orders.domain.scanning import (
    DeliveryScan,
    DeviceRecord,
    DispensedUnit,
    Hold,
    ItemScanSettings,
    OrderLine,
    ScanCheck,
    ScanSource,
    StockItem,
    check_scan,
    clean_identifiers,
    clean_reason,
    missing_scans,
    parse_scan,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow
from connect.platform.messaging.ports import OutboxWriter

CHECK_OVERRIDDEN = "orders.check_overridden"
FIELD_CONFIRMED = "intake.field_confirmed"
FIELD_CORRECTED = "intake.field_corrected"
"""The intelligence event types (`platform/messaging/contracts.py`), named here so the
application imports no contract module of the platform's messaging relay."""


@dataclass(frozen=True, slots=True)
class MaskView:
    """Prescribed, candidate, selected and dispensed masks of one order."""

    applies: bool
    prescribed: tuple[str, ...]
    candidates: tuple[Candidate, ...]
    selection: MaskSelection | None
    dispensed: tuple[DispensedUnit, ...]
    rules: tuple[FittingRule, ...] = RULES
    rules_version: str = RULES_VERSION


class FulfilmentService:
    def __init__(
        self,
        store: FulfilmentStore,
        orders: OrderStore,
        *,
        stock: Stock | None = None,
        items: StockItems | None = None,
        devices: DeviceLookup | None = None,
        evidence: MaskEvidenceSource | None = None,
        events: OutboxWriter | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._orders = orders
        self._stock = stock
        self._items = items
        self._devices = devices
        self._evidence = evidence
        self._events = events
        self._now = now
        self._new_id = new_id

    async def _order(self, tenant_id: UUID, order_id: UUID) -> Order:
        found = await self._orders.get(tenant_id, order_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that order is not in your records")
        return found

    async def _stock_items(self, tenant_id: UUID) -> list[StockItem]:
        return await self._items.items(tenant_id) if self._items is not None else []

    async def _holds(self, order: Order) -> list[Hold]:
        if self._stock is None:
            return []
        return [
            Hold(h.order_item_id, h.item_id, h.serial_id, h.lot_id)
            for h in await self._stock.holds(order.tenant_id, order.id)
            if h.status != "released"
        ]

    async def _settings(self, tenant_id: UUID) -> dict[UUID, ItemScanSettings]:
        return {s.item_id: s for s in await self._store.item_settings(tenant_id)}

    @staticmethod
    def _lines(order: Order) -> list[OrderLine]:
        return [OrderLine(item.id, item.code, item.quantity) for item in order.items]

    # ---- device records ------------------------------------------------------------------

    async def device(self, device_identifier: str) -> DeviceRecord | None:
        """The AccessGUDID record of a device identifier; None when the library has no
        published release or no such device."""
        if self._devices is None or not device_identifier:
            return None
        return await self._devices.device(device_identifier)

    # ---- scans ---------------------------------------------------------------------------

    async def check(
        self,
        tenant_id: UUID,
        order_id: UUID,
        raw: str,
        *,
        order_item_id: UUID | None = None,
    ) -> ScanCheck:
        """What a scan matches and its warnings. Nothing is kept."""
        order = await self._order(tenant_id, order_id)
        return await self._check(order, raw, order_item_id)

    async def _check(self, order: Order, raw: str, order_item_id: UUID | None) -> ScanCheck:
        reading = parse_scan(raw)
        tenant_id = order.tenant_id
        serials = (
            await self._items.serials(tenant_id, reading.serial)
            if self._items is not None and reading.serial
            else []
        )
        used = bool(reading.serial) and await self._store.serial_kept_elsewhere(
            tenant_id, reading.serial, order.id
        )
        return check_scan(
            reading,
            order_id=order.id,
            lines=self._lines(order),
            holds=await self._holds(order),
            items=await self._stock_items(tenant_id),
            settings=await self._settings(tenant_id),
            serials=serials,
            scans=[s for s in await self._store.scans(tenant_id, order.id) if s.status == "kept"],
            used_elsewhere=used,
            device=await self.device(reading.device_identifier),
            today=self._now().date(),
            order_item_id=order_item_id,
        )

    async def keep(
        self,
        tenant_id: UUID,
        order_id: UUID,
        raw: str,
        *,
        by: UUID | None,
        source: ScanSource,
        order_item_id: UUID | None = None,
        accept_warnings: bool = False,
    ) -> tuple[ScanCheck, DeliveryScan | None]:
        """Keep a scan on the order's delivery. With warnings, nothing is kept unless the
        person accepts them; the check is returned either way."""
        order = await self._order(tenant_id, order_id)
        if order.status == "cancelled":
            raise ConflictError("a cancelled order is not delivered")
        checked = await self._check(order, raw, order_item_id)
        if checked.warnings and not accept_warnings:
            return checked, None
        reading = checked.reading
        scan = DeliveryScan(
            id=self._new_id(),
            tenant_id=tenant_id,
            order_id=order_id,
            raw=reading.raw,
            kind=reading.kind,
            status="kept",
            source=source,
            scanned_at=self._now(),
            scanned_by=by,
            order_item_id=checked.order_item_id,
            inventory_item_id=checked.inventory_item_id,
            device_identifier=reading.device_identifier,
            serial=reading.serial,
            lot=reading.lot,
            expires_on=reading.expires_on,
            made_on=reading.made_on,
            device=checked.device,
            warnings=checked.warnings,
        )
        await self._store.add_scan(scan)
        code = next((i.code for i in order.items if i.id == scan.order_item_id), "")
        for warning in checked.warnings:
            self._tell(
                CHECK_OVERRIDDEN,
                tenant_id,
                by,
                order_id,
                code=f"fulfilment.scan.{warning}",
                outcome="kept",
                subject=code,
                attributes={"source": source, "kind": reading.kind},
            )
        return checked, scan

    async def scans(self, tenant_id: UUID, order_id: UUID) -> list[DeliveryScan]:
        await self._order(tenant_id, order_id)
        return await self._store.scans(tenant_id, order_id)

    async def remove(
        self, tenant_id: UUID, order_id: UUID, scan_id: UUID, *, by: UUID | None, reason: str
    ) -> DeliveryScan:
        """A scan kept by mistake is removed, with the reason; it stays in the record."""
        await self._order(tenant_id, order_id)
        found = await self._store.scan(tenant_id, scan_id)
        if found is None or found.order_id != order_id:
            raise NotFoundError("that scan is not on the order")
        if found.status == "removed":
            raise ConflictError("the scan is already removed")
        removed = replace(
            found,
            status="removed",
            removed_at=self._now(),
            removed_by=by,
            remove_reason=clean_reason(reason),
        )
        await self._store.save_scan(removed)
        return removed

    async def missing(self, order: Order) -> list[str]:
        """Delivery's `ScanGate`: a line per order item still waiting for a required scan."""
        settings = await self._settings(order.tenant_id)
        if not any(s.serial_required or s.lot_required for s in settings.values()):
            return []
        found = missing_scans(
            self._lines(order),
            await self._holds(order),
            await self._stock_items(order.tenant_id),
            settings,
            await self._store.scans(order.tenant_id, order.id),
        )
        return [f"{m.code} needs {m.needed - m.scanned} more {m.what} scan(s)" for m in found]

    async def waiting(self, tenant_id: UUID, order_id: UUID) -> list[str]:
        return await self.missing(await self._order(tenant_id, order_id))

    async def dispensed(self, tenant_id: UUID, order_id: UUID) -> list[DispensedUnit]:
        """Every unit with a serial or lot that went out (or will go out) on the order: the
        kept scans, then units held by serial or lot that no scan already names. The read
        query for the delivery record and billing narratives."""
        order = await self._order(tenant_id, order_id)
        codes = {item.id: item.code for item in order.items}
        units = [
            DispensedUnit(
                order_item_id=s.order_item_id,
                code=codes.get(s.order_item_id, "") if s.order_item_id else "",
                inventory_item_id=s.inventory_item_id,
                serial=s.serial,
                lot=s.lot,
                device_identifier=s.device_identifier,
                expires_on=s.expires_on,
                source="scan",
                recorded_at=s.scanned_at,
            )
            for s in await self._store.scans(tenant_id, order_id)
            if s.status == "kept"
        ]
        holds = [h for h in await self._holds(order) if h.serial_id or h.lot_id]
        if holds and self._items is not None:
            serials, lots = await self._items.unit_names(
                tenant_id,
                [h.serial_id for h in holds if h.serial_id],
                [h.lot_id for h in holds if h.lot_id],
            )
            named = {u.serial for u in units if u.serial}
            for hold in holds:
                serial = serials.get(hold.serial_id, "") if hold.serial_id else ""
                if serial and serial in named:
                    continue
                units.append(
                    DispensedUnit(
                        order_item_id=hold.order_item_id,
                        code=codes.get(hold.order_item_id, ""),
                        inventory_item_id=hold.item_id,
                        serial=serial,
                        lot=lots.get(hold.lot_id, "") if hold.lot_id else "",
                        source="stock",
                    )
                )
        return units

    # ---- per-item settings ---------------------------------------------------------------

    async def item_settings(self, tenant_id: UUID) -> list[ItemScanSettings]:
        return await self._store.item_settings(tenant_id)

    async def save_item_settings(
        self,
        tenant_id: UUID,
        item_id: UUID,
        *,
        by: UUID | None,
        serial_required: bool,
        lot_required: bool,
        device_identifiers: Sequence[str],
    ) -> ItemScanSettings:
        items = {item.id: item for item in await self._stock_items(tenant_id)}
        if self._items is not None and item_id not in items:
            raise NotFoundError("that stock item is not in your records")
        if serial_required and lot_required:
            raise ValidationError("an item needs its serial or its lot scanned, not both")
        kept = ItemScanSettings(
            tenant_id=tenant_id,
            item_id=item_id,
            updated_at=self._now(),
            serial_required=serial_required,
            lot_required=lot_required,
            device_identifiers=clean_identifiers(device_identifiers),
            updated_by=by,
        )
        await self._store.save_item_settings(kept)
        return kept

    # ---- candidate masks -----------------------------------------------------------------

    @staticmethod
    def _notes(order: Order) -> str:
        medical = order.medical
        return "\n".join([medical.necessity, *(line.notes for line in medical.lines)])

    async def masks(self, tenant_id: UUID, order_id: UUID) -> MaskView:
        order = await self._order(tenant_id, order_id)
        on_order = order.codes & MASK_CODES
        selection = await self._store.selection(tenant_id, order_id)
        if not is_pap_order(order.codes, order.order_type) and not on_order:
            return MaskView(False, (), (), selection, ())
        found = await self._candidates(order)
        dispensed = tuple(
            u for u in await self.dispensed(tenant_id, order_id) if u.code in MASK_CODES
        )
        return MaskView(True, tuple(sorted(on_order)), tuple(found), selection, dispensed)

    async def _candidates(self, order: Order) -> list[Candidate]:
        signals: dict[Signal, tuple[Evidence, ...]] = {}
        sizes: dict[str, tuple[Evidence, ...]] = {}
        prior: list[PriorMask] = []
        if self._evidence is not None:
            queries: dict[str, str] = {signal: document_query(signal) for signal in SIGNALS}
            queries |= {f"size:{s}": f'"size {s}" or "{s} mask"' for s in SIZES}
            hits = await self._evidence.document_signals(order.tenant_id, order.id, queries)
            for key, evidence in hits.items():
                if not evidence:
                    continue
                if key.startswith("size:"):
                    sizes[key[5:]] = tuple(evidence)
                    continue
                for signal in SIGNALS:
                    if signal == key:
                        signals[signal] = tuple(evidence)
            prior = await self._evidence.prior_masks(order)
            chosen = {
                s.order_id: s
                for s in await self._store.selections(order.tenant_id, [p.order_id for p in prior])
            }
            prior = [
                replace(p, style=chosen[p.order_id].style, size=chosen[p.order_id].size)
                if p.order_id in chosen
                else p
                for p in prior
            ]
        facts = MaskFacts(
            order_codes=order.codes,
            order_type=order.order_type,
            notes=self._notes(order),
            document_signals=signals,
            document_sizes=sizes,
            prior=tuple(prior),
            items=tuple(await self._stock_items(order.tenant_id)),
        )
        return candidates(facts)

    async def select(
        self,
        tenant_id: UUID,
        order_id: UUID,
        *,
        by: UUID | None,
        style: str,
        size: str = "",
        inventory_item_id: UUID | None = None,
        note: str = "",
    ) -> MaskSelection:
        """A person picks the mask. It does not change the order's items."""
        order = await self._order(tenant_id, order_id)
        if order.status == "cancelled":
            raise ConflictError("a cancelled order is not fitted")
        picked: MaskStyle = style_of(style)
        if inventory_item_id is not None and self._items is not None:
            items = {item.id for item in await self._stock_items(tenant_id)}
            if inventory_item_id not in items:
                raise NotFoundError("that stock item is not in your records")
        found = await self._candidates(order)
        rank = rank_of(found, picked)
        kept = MaskSelection(
            tenant_id=tenant_id,
            order_id=order_id,
            style=picked,
            code={"full_face": "A7030", "chin_strap": "A7036"}.get(picked, "A7034"),
            selected_at=self._now(),
            selected_by=by,
            size=clean_size(size),
            inventory_item_id=inventory_item_id,
            note=clean_note(note),
            rank=rank,
        )
        await self._store.save_selection(kept)
        self._tell(
            FIELD_CONFIRMED if rank == 1 else FIELD_CORRECTED,
            tenant_id,
            by,
            order_id,
            code="fulfilment.mask_style",
            outcome=picked,
            subject=kept.code,
            attributes={
                "rank": rank,
                "top": found[0].style if found else "",
                "rules_version": RULES_VERSION,
            },
        )
        return kept

    # ---- intelligence --------------------------------------------------------------------

    def _tell(
        self,
        event_type: str,
        tenant_id: UUID,
        by: UUID | None,
        order_id: UUID,
        *,
        code: str,
        outcome: str,
        subject: str,
        attributes: dict[str, object],
    ) -> None:
        """Ids and codes only, never words."""
        if self._events is None:
            return
        self._events.append(
            tenant_id=tenant_id,
            event_type=event_type,
            payload={
                "actor_kind": "person" if by is not None else "system",
                "actor_ref": str(by) if by is not None else "",
                "record_type": "order",
                "record_id": str(order_id),
                "subject": subject,
                "code": code,
                "outcome": outcome,
                "attributes": attributes,
            },
            occurred_at=self._now(),
        )
