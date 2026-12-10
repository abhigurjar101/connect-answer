"""Fax vendors as the fax route, Parachute orders taken like a fax, and stock held for an
order before delivery. Synthetic data; no outside system is called."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from uuid import NAMESPACE_URL, UUID, uuid5

import pytest

from connect.integrations.partners.fake import FakePartnerFeed
from connect.integrations.ports import (
    FaxAttachment,
    FaxMail,
    NotConnected,
    PartnerFile,
    PartnerMessage,
)
from connect.modules.intake.application.browser_agents import AgentResult, TaskResult
from connect.modules.intake.application.collector import FaxCollector
from connect.modules.intake.application.connections import ConnectionsDesk
from connect.modules.intake.application.order_feed import (
    OrderPuller,
    PartnerOrderFeed,
    order_key,
)
from connect.modules.intake.application.parachute import orders_of
from connect.modules.intake.application.ports import (
    HeldStock,
    IncomingOrder,
    OrderBatch,
    StockLine,
    StockOutcome,
)
from connect.modules.intake.application.stock import (
    STOCK_HELD,
    STOCK_RELEASED,
    StockDesk,
    plan_stock,
    release_closed,
)
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.domain.catalogue import CatalogueItem
from connect.modules.intake.domain.connections import Connections, changed_connections
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, TENANT, USER, World
from connect.modules.inventory.application.service import InventoryService
from connect.modules.inventory.domain.stock import Actor
from connect.modules.inventory.tests.fakes import KnownBranches, MemoryInventoryStore, RaisedItems
from connect.platform.common.errors import ConflictError, ValidationError

# ---- connections -----------------------------------------------------------------------------


@dataclass
class MemoryConnections:
    rows: dict[UUID, Connections] = field(default_factory=dict[UUID, Connections])

    async def connections(self, tenant_id: UUID) -> Connections:
        return self.rows.get(tenant_id, Connections(tenant_id=tenant_id))

    async def save_connections(self, connections: Connections) -> None:
        self.rows[connections.tenant_id] = connections


def test_a_vendor_route_starts_now_and_refuses_a_fax_service_ending() -> None:
    old = Connections(tenant_id=TENANT)
    chosen = changed_connections(
        old, fax_route="efax", parachute_on=False, fax_gateway="", by=USER, now=NOW
    )
    assert (chosen.fax_route, chosen.fax_started_at, chosen.vendor) == ("efax", NOW, True)
    again = changed_connections(
        chosen, fax_route="efax", parachute_on=True, fax_gateway="", by=USER, now=NOW + timedelta(1)
    )
    assert again.fax_started_at == NOW  # the same route keeps its start
    back = changed_connections(
        again, fax_route="mailbox", parachute_on=True, fax_gateway="", by=USER, now=NOW
    )
    assert (back.fax_started_at, back.vendor) == (None, False)
    with pytest.raises(ValidationError, match="fax service ending"):
        changed_connections(
            old, fax_route="faxage", parachute_on=False, fax_gateway="@fax.test", by=USER, now=NOW
        )


async def test_the_connections_screen_shows_accounts_kept_never_the_account() -> None:
    world = World()
    # Parachute was switched on in Connections → Logins, with its permission confirmed.
    store = MemoryConnections({TENANT: Connections(tenant_id=TENANT, parachute_on=True)})
    desk = ConnectionsDesk(
        store,
        world.store,
        accounts=lambda tenant, route: route == "faxage",
        vendors_enabled=True,
        parachute_missing=lambda tenant: ["No Parachute login is kept for this client."],
        now=lambda: NOW,
    )
    view = await desk.save(TENANT, by=USER, fax_route="faxage", parachute_on=True)
    assert view.accounts == {"mailbox": False, "efax": False, "faxage": True}
    assert view.connections.fax_route == "faxage" and view.connections.parachute_on
    assert view.parachute_missing == ("No Parachute login is kept for this client.",)
    # It may be switched off here, but switched on again only on Logins.
    view = await desk.save(TENANT, by=USER, fax_route="faxage", parachute_on=False)
    assert not view.connections.parachute_on
    with pytest.raises(ValidationError, match="Connections → Logins"):
        await desk.save(TENANT, by=USER, fax_route="faxage", parachute_on=True)


# ---- the vendor as the fax inbox --------------------------------------------------------------


class VendorInbox:
    """A fax vendor's inbox: faxes from numbers, files downloaded, each marked handled."""

    def __init__(self, mails: Sequence[FaxMail], files: dict[str, bytes]) -> None:
        self.mails = list(mails)
        self.data = files
        self.handled: list[str] = []

    def fetch(self, *, after: datetime, limit: int) -> Sequence[FaxMail]:
        return [m for m in self.mails if m.received_at > after][:limit]

    def files(self, mail: FaxMail) -> Sequence[FaxAttachment]:
        return [FaxAttachment(mail.ref, f"{mail.ref}.txt", "text/plain", self.data[mail.ref])]

    def mark_handled(self, mail: FaxMail) -> None:
        self.handled.append(mail.ref)


def _vendor_mail(ref: str, minutes: int) -> FaxMail:
    return FaxMail(
        message_id=f"faxage:{ref}",
        from_address="5550100199@faxage",
        subject="Fax from 5550100199",
        received_at=NOW + timedelta(minutes=minutes),
        attachments=(),
        ref=ref,
    )


async def test_a_vendor_fax_is_taken_with_source_fax_marked_handled_and_never_twice() -> None:
    world = World()
    # No mailbox and a sender list that would refuse a fax number: the vendor route ignores
    # both.
    world.set_settings(fax_mailbox="", fax_senders=("@clinic.test",))
    connections = Connections(tenant_id=TENANT, fax_route="faxage", fax_started_at=NOW)
    inbox = VendorInbox(
        [_vendor_mail("old", -30), _vendor_mail("101", 2)],
        {"101": CPAP_FAX.encode(), "old": b"never read"},
    )
    collector = FaxCollector(world.store, world.engine, now=lambda: world.clock)
    first = await collector.collect(TENANT, inbox, vendor=connections)
    assert (first.received, first.refused) == (1, 0)
    fax = next(iter(world.store.faxes.values()))
    assert (fax.source, fax.sender) == ("fax", "5550100199 (5550100199@faxage)")
    assert inbox.handled == ["101"]
    again = await collector.collect(TENANT, inbox, vendor=connections)
    assert again.received == 0 and len(world.store.faxes) == 1


async def test_the_mailbox_route_reads_nothing_without_a_mailbox() -> None:
    world = World()
    world.set_settings(fax_mailbox="")
    inbox = VendorInbox([_vendor_mail("101", 2)], {"101": CPAP_FAX.encode()})
    collector = FaxCollector(world.store, world.engine)
    taken = await collector.collect(TENANT, inbox, vendor=Connections(tenant_id=TENANT))
    assert taken.received == 0 and inbox.handled == []


# ---- Parachute ----------------------------------------------------------------------------------


class StubFeed:
    def __init__(self, orders: Sequence[IncomingOrder], error: Exception | None = None) -> None:
        self.orders = list(orders)
        self.error = error
        self.after: list[str] = []

    async def pull(self, tenant_id: UUID, *, after: str, limit: int) -> OrderBatch:
        self.after.append(after)
        if self.error is not None:
            raise self.error
        return OrderBatch(tuple(self.orders[:limit]), "cursor-2")


def _order(reference: str, text: str = CPAP_FAX, *, document: bool = True) -> IncomingOrder:
    return IncomingOrder(
        reference=reference,
        received_at=NOW,
        sender="Sample Sleep Clinic",
        document=text.encode() if document else b"",
        content_type="text/plain" if document else "",
    )


async def test_a_parachute_order_arrives_like_a_fax_and_is_taken_once() -> None:
    world = World()
    connections = MemoryConnections({TENANT: Connections(tenant_id=TENANT, parachute_on=True)})
    feed = StubFeed([_order("PH-1001"), _order("PH-1002", document=False)])
    puller = OrderPuller(world.store, world.engine, connections, now=lambda: NOW)
    pulled = await puller.pull(TENANT, feed)
    assert (pulled.taken, pulled.waiting, pulled.duplicates) == (1, 1, 0)
    fax = next(iter(world.store.faxes.values()))
    assert fax.source == "parachute"
    assert fax.sender == "Parachute: Sample Sleep Clinic"
    assert fax.subject == "Parachute order PH-1001"
    assert order_key("PH-1001") in world.store.seen_keys
    assert len(world.store.cases) == 1  # sorted and read through the engine
    kept = connections.rows[TENANT]
    assert (kept.parachute_cursor, kept.last_pull_taken, kept.last_pull_waiting) == (
        "cursor-2",
        1,
        1,
    )
    again = await puller.pull(TENANT, feed)
    assert (again.taken, again.duplicates) == (0, 1)
    assert feed.after == ["", "cursor-2"]
    assert len(world.store.faxes) == 1


async def test_parachute_off_pulls_nothing_and_a_failing_feed_is_kept_as_a_problem() -> None:
    world = World()
    connections = MemoryConnections()
    feed = StubFeed([_order("PH-1")])
    puller = OrderPuller(world.store, world.engine, connections, now=lambda: NOW)
    assert (await puller.pull(TENANT, feed)).taken == 0
    assert feed.after == []
    connections.rows[TENANT] = Connections(
        tenant_id=TENANT, parachute_on=True, parachute_cursor="c1"
    )
    broken = StubFeed([], error=NotConnected("No Parachute login is kept for this client."))
    pulled = await puller.pull(TENANT, broken)
    assert pulled.problem.startswith("No Parachute login")
    kept = connections.rows[TENANT]
    assert (kept.last_problem, kept.parachute_cursor) == (pulled.problem, "c1")


async def test_a_partner_feed_connection_gives_orders_with_their_files() -> None:
    feed = FakePartnerFeed()
    connection = f"parachute/{TENANT}"
    feed.put(
        connection,
        PartnerMessage(
            kind="order",
            external_id="m-1",
            payload={"reference": "PH-77", "sender": "Clinic", "document": "doc-1"},
            at=NOW,
        ),
    )
    feed.put(connection, PartnerMessage(kind="person", external_id="m-2", payload={}, at=NOW))
    feed.put_file(connection, "doc-1", PartnerFile("order.pdf", "application/pdf", b"%PDF-1"))
    batch = await PartnerOrderFeed(feed).pull(TENANT, after="", limit=10)
    assert [(o.reference, o.sender, o.document) for o in batch.orders] == [
        ("PH-77", "Clinic", b"%PDF-1")
    ]


def test_the_browser_pull_pairs_one_picture_with_each_row_or_none() -> None:
    rows = (
        {"row.referral_id": "R-1", "row.received_at": "11/29/2026 09:15", "row.sender": "A"},
        {"row.referral_id": "R-2", "row.received_at": "", "row.sender": "B"},
    )
    paired = AgentResult(
        "done",
        tasks=(TaskResult(rows=rows),),
        screenshots=(("row.picture", b"png1"), ("row.picture", b"png2"), ("row.x.failed", b"f")),
    )
    found = orders_of(paired, NOW)
    assert [(o.reference, o.document, o.content_type) for o in found] == [
        ("R-1", b"png1", "image/png"),
        ("R-2", b"png2", "image/png"),
    ]
    assert found[0].received_at == datetime(2026, 11, 29, 9, 15, tzinfo=UTC)
    assert found[1].received_at == NOW
    unpaired = AgentResult("done", tasks=(TaskResult(rows=rows),))
    assert all(not o.document for o in orders_of(unpaired, NOW))


# ---- stock ------------------------------------------------------------------------------


@dataclass
class Shelf:
    """The client's catalogue."""

    items: list[CatalogueItem]

    async def items_for(self, tenant_id: UUID, codes: Sequence[str]) -> list[CatalogueItem]:
        return [i for i in self.items if i.billing_code in codes]

    async def search(self, tenant_id: UUID, text: str, *, limit: int) -> list[CatalogueItem]:
        return self.items[:limit]


class InventoryStock:
    """`StockHolds` on the real inventory use cases with records in memory: each order line
    is an order item, named by the order and the code."""

    def __init__(self, service: InventoryService) -> None:
        self.service = service

    @staticmethod
    def _line(order_id: UUID, hcpcs: str) -> UUID:
        return uuid5(NAMESPACE_URL, f"{order_id}/{hcpcs}")

    async def hold(
        self, tenant_id: UUID, order_id: UUID, lines: Sequence[StockLine]
    ) -> StockOutcome:
        held = {
            a.order_item_id
            for a in await self.service.allocations(tenant_id, order_id)
            if a.status == "held"
        }
        short: list[str] = []
        for line in lines:
            if self._line(order_id, line.hcpcs) in held:
                continue
            try:
                await self.service.allocate(
                    tenant_id,
                    Actor(module="intake"),
                    order_id=order_id,
                    order_item_id=self._line(order_id, line.hcpcs),
                    item_id=line.item_id,
                    quantity=line.quantity,
                )
            except ConflictError:
                short.append(line.label)
        return StockOutcome(tuple(await self.held(tenant_id, order_id)), tuple(short))

    async def held(self, tenant_id: UUID, order_id: UUID) -> list[HeldStock]:
        found: list[HeldStock] = []
        for a in await self.service.allocations(tenant_id, order_id):
            item = await self.service.item(tenant_id, a.item_id)
            serial = ""
            if a.serial_id is not None:
                units, _n = await self.service.serials(tenant_id, item_id=item.id)
                serial = next(u.serial for u in units if u.id == a.serial_id)
            found.append(
                HeldStock(item.id, f"{item.code} {item.name}", a.quantity, a.status, serial=serial)
            )
        return found

    async def release(self, tenant_id: UUID, order_id: UUID) -> int:
        return await self.service.release(tenant_id, Actor(module="intake"), order_id)


class Rig:
    def __init__(self) -> None:
        self.inventory = InventoryService(
            MemoryInventoryStore(), KnownBranches(set()), queue=RaisedItems(), now=lambda: NOW
        )
        self.world = World()
        self.stock = InventoryStock(self.inventory)
        self.cpap: CatalogueItem | None = None
        self.mask: CatalogueItem | None = None

    async def catalogue(self, *, cpaps: Sequence[str], masks: int) -> UUID:
        where = await self.inventory.add_location(
            TENANT, code="main", name="Main warehouse", kind="warehouse", branch_id=None
        )
        cpap = await self.inventory.add_item(
            TENANT, code="CPAP-1", name="Fixture CPAP", billing_code="E0601", serialized=True
        )
        mask = await self.inventory.add_item(
            TENANT, code="MASK-1", name="Fixture mask", billing_code="E0562"
        )
        if cpaps:
            await self.inventory.receive(
                TENANT,
                Actor(user_id=USER),
                item_id=cpap.id,
                location_id=where.id,
                quantity=len(cpaps),
                serials=list(cpaps),
            )
        if masks:
            await self.inventory.receive(
                TENANT, Actor(user_id=USER), item_id=mask.id, location_id=where.id, quantity=masks
            )
        shelf = Shelf(
            [
                CatalogueItem(cpap.id, cpap.code, cpap.name, cpap.billing_code),
                CatalogueItem(mask.id, mask.code, mask.name, mask.billing_code),
            ]
        )
        self.world.engine.stock = self.stock
        self.world.engine.catalogue = shelf
        return where.id


async def _settle(world: World, case: Case, action: str, **values: str) -> Case:
    item = world.open_item(case)
    return await world.engine.resolve(TENANT, item.id, Resolution(action, values, ""), by=USER)


async def _to_schedule(world: World) -> Case:
    case = await world.one(CPAP_FAX)
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.stage == "registration"
    patient = world.patient(case.patient_id)  # pyright: ignore[reportArgumentType]
    await world.patients.save_consent(TENANT, patient.id, Consent(text=True, phone="5550100142"))
    case = await _settle(world, case, "retry", phone="5550100142")
    return await world.engine.event(TENANT, case.id, "registered")


async def test_stock_is_held_at_schedule_with_the_serial_reserved_and_given_back_on_close() -> None:
    rig = Rig()
    await rig.catalogue(cpaps=["SN-100"], masks=3)
    case = await _to_schedule(rig.world)
    assert (case.stage, case.waiting_for) == ("schedule", "setup")
    assert STOCK_HELD in case.marks
    assert any("Stock held for 2 line(s)." in line for line in rig.world.said(case))
    held = await rig.stock.held(TENANT, case.order_id)  # pyright: ignore[reportArgumentType]
    assert sorted((h.item, h.quantity, h.serial) for h in held) == [
        ("CPAP-1 Fixture CPAP", 1, "SN-100"),
        ("MASK-1 Fixture mask", 1, ""),
    ]
    units, _n = await rig.inventory.serials(TENANT, status="allocated")
    assert [u.serial for u in units] == ["SN-100"]

    view = await StockDesk(rig.world.store, rig.stock, rig.world.engine.catalogue).view(
        TENANT, case.id
    )
    assert view.status == "Stock is held for this order."
    assert [(line.hcpcs, line.item, len(line.held)) for line in view.lines] == [
        ("E0601", "CPAP-1 Fixture CPAP", 1),
        ("E0562", "MASK-1 Fixture mask", 1),
    ]

    # Closed: what was held goes back once.
    rig.world.store.cases[case.id] = replace(rig.world.case(case), state="closed")
    assert await release_closed(rig.world.store, rig.stock, TENANT, now=rig.world.clock) == 2
    assert STOCK_RELEASED in rig.world.store.cases[case.id].marks
    assert await release_closed(rig.world.store, rig.stock, TENANT, now=rig.world.clock) == 0
    units, _n = await rig.inventory.serials(TENANT, status="in_stock")
    assert [u.serial for u in units] == ["SN-100"]


async def test_not_enough_stock_stops_only_the_delivery_and_try_again_holds_it() -> None:
    rig = Rig()
    where = await rig.catalogue(cpaps=[], masks=3)
    case = await _to_schedule(rig.world)
    assert (case.stage, case.state, case.reason) == ("schedule", "needs_person", "stock_short")
    item = rig.world.open_item(case)
    assert item.detail.startswith("Not enough stock for CPAP-1 Fixture CPAP.")
    assert "Sampleton" not in item.detail and "ZZT" not in item.detail
    # The paperwork before the delivery is done; the mask is already held.
    held = await rig.stock.held(TENANT, case.order_id)  # pyright: ignore[reportArgumentType]
    assert [h.item for h in held] == ["MASK-1 Fixture mask"]

    cpap = rig.world.engine.catalogue
    assert cpap is not None
    found = await cpap.items_for(TENANT, ["E0601"])
    await rig.inventory.receive(
        TENANT,
        Actor(user_id=USER),
        item_id=found[0].id,
        location_id=where,
        quantity=1,
        serials=["SN-200"],
    )
    case = await _settle(rig.world, case, "retry")
    assert (case.stage, case.waiting_for) == ("schedule", "setup")
    assert STOCK_HELD in case.marks
    held = await rig.stock.held(TENANT, case.order_id)  # pyright: ignore[reportArgumentType]
    assert sorted(h.serial for h in held) == ["", "SN-200"]


async def test_a_person_may_go_on_without_holding_stock() -> None:
    rig = Rig()
    await rig.catalogue(cpaps=[], masks=0)
    case = await _to_schedule(rig.world)
    assert case.reason == "stock_short"
    case = await _settle(rig.world, case, "stock_skip")
    assert (case.stage, case.waiting_for) == ("schedule", "setup")
    assert "stock_skipped" in case.marks


def test_a_line_with_no_catalogue_item_holds_nothing_and_several_wait_for_a_choice() -> None:
    from connect.modules.intake.domain.orders import Order, OrderItem

    a, b = UUID(int=1), UUID(int=2)
    order = Order(
        id=UUID(int=9),
        tenant_id=TENANT,
        patient_id=UUID(int=8),
        number="IN-1",
        items=(OrderItem("E0601", units=1), OrderItem("A7030", units=2), OrderItem("E0562")),
        state="open",
        new_setup=True,
        created_at=NOW,
    )
    catalogue = [
        CatalogueItem(a, "CPAP-1", "CPAP one", "E0601"),
        CatalogueItem(b, "CPAP-2", "CPAP two", "E0601"),
        CatalogueItem(UUID(int=3), "MASK-F", "Full face mask", "A7030"),
    ]
    plan = plan_stock(order, catalogue, frozenset())
    assert [(line.hcpcs, line.quantity) for line in plan.lines] == [("A7030", 2)]
    assert plan.undecided == ("Choose the catalogue item for E0601 on the Order tab",)
    chosen = plan_stock(order, catalogue, frozenset({f"catalogue:E0601={a}"}))
    assert [line.item_id for line in chosen.lines] == [a, UUID(int=3)]
