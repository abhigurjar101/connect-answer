"""Fulfilment with the records in memory: reading GS1, HIBCC and plain barcodes, matching
a scan to the order item and stock item, the warnings (wrong item, serial already used,
expired lot), "serial required" holding delivery back, the dispensed units billing reads,
and candidate masks with their reasons. All names, numbers and devices are invented."""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.orders.application.delivery import DeliveryService
from connect.modules.orders.application.fulfilment import FulfilmentService
from connect.modules.orders.application.service import ItemDraft, OrderDraft, OrderService
from connect.modules.orders.domain.lists import DEFAULT_LISTS
from connect.modules.orders.domain.masks import (
    RULES,
    Evidence,
    MaskFacts,
    MaskSelection,
    PriorMask,
    candidates,
    size_in,
)
from connect.modules.orders.domain.orders import MedicalLine, MedicalPart, Order
from connect.modules.orders.domain.scanning import (
    GS,
    DeliveryScan,
    DeviceRecord,
    ItemScanSettings,
    SerialFact,
    StockItem,
    clean_gtin,
    gtin_check_digit,
    parse_scan,
)
from connect.modules.orders.tests.fakes import (
    FakeStock,
    FixedLists,
    MemoryDeliveryStore,
    MemoryOrderStore,
)
from connect.platform.common.errors import ConflictError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
CPAP = UUID("55555555-5555-4555-8555-555555555555")
MASK = UUID("66666666-6666-4666-8666-666666666666")
PILLOWS = UUID("77777777-7777-4777-8777-777777777777")
NOW = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)


def gtin(body13: str) -> str:
    return body13 + str(gtin_check_digit(body13))


DI = gtin("0081234567890")
OTHER_DI = gtin("0081234567891")


class MemoryFulfilmentStore:
    def __init__(self) -> None:
        self.scans_kept: dict[UUID, DeliveryScan] = {}
        self.settings: dict[UUID, ItemScanSettings] = {}
        self.picks: dict[UUID, MaskSelection] = {}

    async def add_scan(self, scan: DeliveryScan) -> None:
        self.scans_kept[scan.id] = scan

    async def save_scan(self, scan: DeliveryScan) -> None:
        self.scans_kept[scan.id] = scan

    async def scan(self, tenant_id: UUID, scan_id: UUID) -> DeliveryScan | None:
        found = self.scans_kept.get(scan_id)
        return found if found and found.tenant_id == tenant_id else None

    async def scans(self, tenant_id: UUID, order_id: UUID) -> builtins.list[DeliveryScan]:
        return [s for s in self.scans_kept.values() if s.order_id == order_id]

    async def serial_kept_elsewhere(self, tenant_id: UUID, serial: str, order_id: UUID) -> bool:
        return any(
            s.serial == serial and s.status == "kept" and s.order_id != order_id
            for s in self.scans_kept.values()
        )

    async def item_settings(self, tenant_id: UUID) -> builtins.list[ItemScanSettings]:
        return list(self.settings.values())

    async def save_item_settings(self, settings: ItemScanSettings) -> None:
        self.settings[settings.item_id] = settings

    async def selection(self, tenant_id: UUID, order_id: UUID) -> MaskSelection | None:
        return self.picks.get(order_id)

    async def selections(
        self, tenant_id: UUID, order_ids: Sequence[UUID]
    ) -> builtins.list[MaskSelection]:
        return [self.picks[o] for o in order_ids if o in self.picks]

    async def save_selection(self, selection: MaskSelection) -> None:
        self.picks[selection.order_id] = selection


class FakeItems:
    def __init__(self) -> None:
        self.rows = [
            StockItem(CPAP, "CPAP-1", "Sleep machine", billing_code="E0601", serialized=True),
            StockItem(MASK, "FF-M", "Full face mask medium", billing_code="A7030"),
            StockItem(PILLOWS, "NP-S", "Nasal pillows small", billing_code="A7034"),
        ]
        self.units: list[tuple[str, SerialFact]] = []

    async def items(self, tenant_id: UUID) -> builtins.list[StockItem]:
        return self.rows

    async def serials(self, tenant_id: UUID, serial: str) -> builtins.list[SerialFact]:
        return [fact for number, fact in self.units if number == serial]

    async def unit_names(
        self, tenant_id: UUID, serial_ids: Sequence[UUID], lot_ids: Sequence[UUID]
    ) -> tuple[dict[UUID, str], dict[UUID, str]]:
        return {i: "SN-HELD" for i in serial_ids}, {i: "LOT-HELD" for i in lot_ids}


class FakeDevices:
    async def device(self, device_identifier: str) -> DeviceRecord | None:
        if device_identifier == DI:
            return DeviceRecord(DI, brand="Fixture Air", company="Example Devices", model="CPAP-1")
        return None


class FakeEvidence:
    def __init__(self, hits: Mapping[str, list[Evidence]] | None = None) -> None:
        self.hits = dict(hits or {})
        self.prior: list[PriorMask] = []

    async def document_signals(
        self, tenant_id: UUID, order_id: UUID, queries: Mapping[str, str]
    ) -> dict[str, builtins.list[Evidence]]:
        return {k: v for k, v in self.hits.items() if k in queries}

    async def prior_masks(self, order: Order) -> builtins.list[PriorMask]:
        return self.prior


class FakeOutbox:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, object]]] = []

    def append(
        self,
        *,
        tenant_id: UUID | None,
        event_type: str,
        payload: Mapping[str, object],
        occurred_at: datetime,
    ) -> UUID:
        self.sent.append((event_type, dict(payload)))
        return uuid4()


class Rig:
    def __init__(self, evidence: FakeEvidence | None = None) -> None:
        self.orders = MemoryOrderStore()
        self.stock = FakeStock(available=50)
        self.items = FakeItems()
        self.store = MemoryFulfilmentStore()
        self.outbox = FakeOutbox()
        self.evidence = evidence or FakeEvidence()
        self.service = OrderService(
            self.orders, FixedLists(DEFAULT_LISTS), stock=self.stock, now=lambda: NOW
        )
        self.fulfilment = FulfilmentService(
            self.store,
            self.orders,
            stock=self.stock,
            items=self.items,
            devices=FakeDevices(),
            evidence=self.evidence,
            events=self.outbox,
            now=lambda: NOW,
        )
        self.deliveries = DeliveryService(
            MemoryDeliveryStore(),
            self.orders,
            stock=self.stock,
            scans=self.fulfilment,
            now=lambda: NOW,
        )

    async def order(self, *codes: str, order_type: str = "") -> Order:
        return await self.service.add(
            TENANT,
            USER,
            OrderDraft(contact_id=uuid4(), order_type=order_type),
            [ItemDraft(code) for code in codes],
        )


# ---- reading barcodes --------------------------------------------------------------------


def test_reads_gs1_bracketed_and_raw() -> None:
    printed = parse_scan(f"(01){DI}(17)270131(10)LOT7(21)SN9")
    assert printed.kind == "gs1" and printed.device_identifier == DI
    assert printed.serial == "SN9" and printed.lot == "LOT7"
    assert printed.expires_on == date(2027, 1, 31) and printed.check_digit_ok
    scanned = parse_scan(f"]d201{DI}17270100" + f"10LOT7{GS}21SN9")
    assert scanned.lot == "LOT7" and scanned.serial == "SN9"
    assert scanned.expires_on == date(2027, 1, 31)  # day 00: the month's last day
    wrong = parse_scan(f"(01){DI[:-1]}{(int(DI[-1]) + 1) % 10}(21)X1")
    assert not wrong.check_digit_ok


def test_reads_hibcc_and_plain() -> None:
    hibcc = parse_scan("+H123ABC4561/$$3270131LOT9C")
    assert hibcc.kind == "hibcc" and hibcc.device_identifier == "+H123ABC456"
    plain = parse_scan(" SN-0042 \r\n")
    assert plain.kind == "plain" and plain.serial == "SN-0042"
    with pytest.raises(ValidationError):
        parse_scan("   ")
    with pytest.raises(ValidationError):
        parse_scan("bad<>scan")


def test_cleans_gtins() -> None:
    assert clean_gtin(DI[2:]) == DI  # a GTIN-12 padded to 14
    with pytest.raises(ValidationError, match="check digit"):
        clean_gtin(OTHER_DI[:-1] + str((int(OTHER_DI[-1]) + 1) % 10))


# ---- matching and warnings ---------------------------------------------------------------


async def test_scan_matches_by_device_identifier_and_warns() -> None:
    rig = Rig()
    order = await rig.order("E0601", "A7030")
    await rig.fulfilment.save_item_settings(
        TENANT, CPAP, by=USER, serial_required=True, lot_required=False, device_identifiers=[DI]
    )
    raw = f"(01){DI}(21)SN-1"
    check = await rig.fulfilment.check(TENANT, order.id, raw)
    assert check.inventory_item_id == CPAP and check.matched_by == "device_identifier"
    assert check.order_item_id == order.items[0].id and check.warnings == ()
    assert check.device is not None and check.device.brand == "Fixture Air"
    _, kept = await rig.fulfilment.keep(TENANT, order.id, raw, by=USER, source="web")
    assert kept is not None and kept.serial == "SN-1"

    # The same serial again on this order, then on another order.
    again, nothing = await rig.fulfilment.keep(TENANT, order.id, raw, by=USER, source="web")
    assert nothing is None and "already_scanned" in again.warnings
    other = await rig.order("E0601")
    used = await rig.fulfilment.check(TENANT, other.id, raw)
    assert "serial_used" in used.warnings

    # A stock item that is not on the order.
    wrong = await rig.fulfilment.check(TENANT, other.id, "NP-S-UNKNOWN")
    assert wrong.warnings == ("unknown_item",)
    rig.items.units.append(("PS-5", SerialFact(PILLOWS, "in_stock")))
    not_on_order = await rig.fulfilment.check(TENANT, other.id, "PS-5")
    assert not_on_order.inventory_item_id == PILLOWS and "wrong_item" in not_on_order.warnings

    # Kept anyway: Connect Intelligence hears of the override, codes only.
    _, forced = await rig.fulfilment.keep(
        TENANT, other.id, "PS-5", by=USER, source="mobile", accept_warnings=True
    )
    assert forced is not None and forced.warnings == ("wrong_item",)
    assert rig.outbox.sent[-1][0] == "orders.check_overridden"
    assert rig.outbox.sent[-1][1]["code"] == "fulfilment.scan.wrong_item"


async def test_delivered_elsewhere_and_expired() -> None:
    rig = Rig()
    order = await rig.order("E0601")
    rig.items.units.append(("SN-OLD", SerialFact(CPAP, "delivered", order_id=uuid4())))
    used = await rig.fulfilment.check(TENANT, order.id, "SN-OLD")
    assert used.inventory_item_id == CPAP and "serial_used" in used.warnings
    expired = await rig.fulfilment.check(TENANT, order.id, f"(01){DI}(17)250101(10)L1")
    assert "expired" in expired.warnings


async def test_serial_required_holds_delivery_until_scanned() -> None:
    rig = Rig()
    order = await rig.order("E0601")
    # Nothing switched on: delivery works as before.
    plain = await rig.order("E0601")
    delivered, _ = await rig.deliveries.deliver(TENANT, plain.id, by=USER, method="pickup")
    assert delivered.status == "delivered"

    await rig.fulfilment.save_item_settings(
        TENANT, CPAP, by=USER, serial_required=True, lot_required=False, device_identifiers=[]
    )
    with pytest.raises(ConflictError, match="E0601 needs 1 more serial"):
        await rig.deliveries.deliver(TENANT, order.id, by=USER, method="pickup")
    assert await rig.fulfilment.waiting(TENANT, order.id) == ["E0601 needs 1 more serial scan(s)"]
    rig.items.units.append(("SN-7", SerialFact(CPAP, "in_stock")))
    _, kept = await rig.fulfilment.keep(TENANT, order.id, "SN-7", by=USER, source="web")
    assert kept is not None
    delivered, _ = await rig.deliveries.deliver(TENANT, order.id, by=USER, method="pickup")
    assert delivered.status == "delivered"

    units = await rig.fulfilment.dispensed(TENANT, order.id)
    assert [(u.code, u.serial, u.source) for u in units] == [("E0601", "SN-7", "scan")]
    removed = await rig.fulfilment.remove(TENANT, order.id, kept.id, by=USER, reason="Wrong box")
    assert removed.status == "removed" and await rig.fulfilment.dispensed(TENANT, order.id) == []
    with pytest.raises(ConflictError):
        await rig.fulfilment.remove(TENANT, order.id, kept.id, by=USER, reason="Again")


async def test_item_settings_are_checked() -> None:
    rig = Rig()
    with pytest.raises(ValidationError):
        await rig.fulfilment.save_item_settings(
            TENANT, CPAP, by=USER, serial_required=True, lot_required=True, device_identifiers=[]
        )
    with pytest.raises(ValidationError):
        await rig.fulfilment.save_item_settings(
            TENANT,
            CPAP,
            by=USER,
            serial_required=False,
            lot_required=False,
            device_identifiers=["12"],
        )


# ---- candidate masks ---------------------------------------------------------------------


def test_starting_pair_when_nothing_is_written() -> None:
    found = candidates(MaskFacts(order_codes=frozenset({"E0601"}), order_type=""))
    assert {c.code for c in found} == {"A7030", "A7034"}
    assert all(c.review_status == "needs_review" for c in found)
    assert all(rule.status == "needs_review" for rule in RULES)
    assert candidates(MaskFacts(order_codes=frozenset({"E0260"}), order_type="")) == []


def test_written_signals_rank_candidates() -> None:
    notes = "Patient is a mouth breather. Wants a medium full face mask."
    found = candidates(
        MaskFacts(
            order_codes=frozenset({"E0601"}),
            order_type="",
            notes=notes,
            items=(
                StockItem(MASK, "FF-M", "Full face mask medium", billing_code="A7030"),
                StockItem(uuid4(), "FF-L", "Full face mask large", billing_code="A7030"),
            ),
        )
    )
    top = found[0]
    assert top.style == "full_face" and top.size == "medium"
    assert {r.rule for r in top.reasons} >= {"written_type", "mouth_breathing"}
    assert top.stock_item_ids[0] == MASK
    assert all(e.source == "order_notes" for r in top.reasons for e in r.evidence)
    assert size_in("size M cushion") == "medium"


async def test_masks_view_and_selection() -> None:
    document = uuid4()
    evidence = FakeEvidence(
        {"claustrophobia": [Evidence("document", "Sleep study", document, (2,))]}
    )
    rig = Rig(evidence)
    earlier = await rig.order("E0601", "A7034")
    evidence.prior = [PriorMask(earlier.id, earlier.number, "A7034")]
    rig.store.picks[earlier.id] = MaskSelection(
        TENANT, earlier.id, "nasal_pillows", "A7034", NOW, USER, size="small"
    )
    order = await rig.order("E0601")
    rig.orders.orders[order.id] = replace(
        rig.orders.orders[order.id],
        medical=MedicalPart(lines=(MedicalLine(order.items[0].id, notes="has a beard"),)),
    )
    view = await rig.fulfilment.masks(TENANT, order.id)
    assert view.applies and view.prescribed == ()
    top = view.candidates[0]
    assert top.style == "nasal_pillows" and top.size == "small"
    assert {r.rule for r in top.reasons} >= {"claustrophobia", "facial_hair", "prior_mask"}
    assert top.stock_item_ids == (PILLOWS,)
    kept = await rig.fulfilment.select(TENANT, order.id, by=USER, style="full_face", size="large")
    assert kept.code == "A7030" and kept.rank > 1
    assert rig.outbox.sent[-1][0] == "intake.field_corrected"
    assert (await rig.fulfilment.masks(TENANT, order.id)).selection == kept
    assert rig.orders.orders[order.id].items == order.items

    plain = await rig.order("E0260")
    assert not (await rig.fulfilment.masks(TENANT, plain.id)).applies
