"""Wave 3 fulfilment and delivery order checks (audit C0283 to C0289, C0292, C0301, C0317):
stock held, equipment match, address complete, appointment confirmed, proof of delivery and
continued use. Each is off until chosen and a warning unless the organization makes it an
error. All names and numbers are invented."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from uuid import UUID

import pytest

from connect.modules.orders.application.ports import CheckSources
from connect.modules.orders.application.service import ItemDraft, OrderDraft, OrderService
from connect.modules.orders.domain.checks import REGISTRY, ContactState, Result
from connect.modules.orders.domain.delivery import StockHold
from connect.modules.orders.domain.delivery_checks import (
    ShipTo,
    address_gaps,
    address_text_gaps,
    continued_use_gap,
    mismatched_items,
    unheld_items,
)
from connect.modules.orders.domain.lists import DEFAULT_LISTS
from connect.modules.orders.domain.orders import Item, Order
from connect.modules.orders.tests.fakes import (
    FakeContacts,
    FakeCoverage,
    FakeDocuments,
    FixedLists,
    MemoryOrderStore,
)
from connect.modules.reference.domain.lists import ListDef, Option
from connect.platform.common.errors import ConflictError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
NOW = datetime(2026, 12, 7, 9, tzinfo=UTC)
TODAY = date(2026, 12, 7)
PRICE_TYPES = ListDef(
    owner="intake",
    key="price_type",
    label="Rental or purchase",
    group="Order",
    options=(Option("PUR", "Purchase"), Option("RENT", "Rental")),
)
NEW_KEYS = (
    "stock_held",
    "equipment_matches",
    "address_complete",
    "appointment_confirmed",
    "delivery_proof_present",
    "continued_use_documented",
)


def _item(code: str = "E0601", price_type: str = "") -> Item:
    return Item(id=UUID(int=abs(hash(code)) % 10**12), code=code, price_type=price_type)


def _hold(item: Item, status: str = "held", inventory: UUID | None = None) -> StockHold:
    return StockHold(
        order_item_id=item.id,
        item_id=inventory or UUID(int=77),
        location_id=UUID(int=88),
        quantity=1,
        status=status,
    )


# ---- the domain -----------------------------------------------------------------------


def test_an_item_with_no_stock_held_is_listed_and_given_back_stock_does_not_count() -> None:
    pump, mask = _item("E0601"), _item("A7030")
    holds = [_hold(pump, "consumed"), _hold(mask, "released")]
    assert unheld_items([pump, mask], holds) == ("A7030",)
    assert unheld_items([pump, mask], [*holds, _hold(mask)]) == ()


def test_stock_of_another_product_than_ordered_is_a_mismatch() -> None:
    pump = _item("E0601")
    stock = UUID(int=5)
    holds = [_hold(pump, inventory=stock)]
    assert mismatched_items([pump], holds, {stock: ("PUMP-1", "e0601")}) == ()
    assert mismatched_items([pump], holds, {stock: ("MASK-9", "A7030")}) == ("E0601",)
    # An inventory item not known is left out: nothing to compare.
    assert mismatched_items([pump], holds, {}) == ()
    # A unit given back is not delivered: it is not compared.
    assert mismatched_items([pump], [_hold(pump, "released", stock)], {stock: ("X",)}) == ()


def test_an_address_needs_street_city_state_and_zip() -> None:
    assert address_gaps(ShipTo("12 Sample Rd", "Exampleton", "OH", "44101")) == ()
    assert address_gaps(ShipTo("12 Sample Rd", "Exampleton", "OH", "44101-1234")) == ()
    assert address_gaps(ShipTo()) == ("no delivery address is known",)
    gaps = address_gaps(ShipTo("", "Exampleton", "Ohio", "4410"))
    assert "the street" in gaps[0] and "the two-letter state" in gaps[0] and "ZIP" in gaps[0]


def test_an_address_kept_as_one_line_is_checked_the_same_way() -> None:
    assert address_text_gaps("12 Sample Rd, Exampleton, OH 44101") == ()
    assert address_text_gaps("") == ("no delivery address is known",)
    assert "ZIP" in address_text_gaps("12 Sample Rd, Exampleton, OH")[0]
    assert "street and city" in address_text_gaps("Exampleton OH 44101")[0]


def test_continued_use_is_needed_only_for_a_rental_and_must_be_recent() -> None:
    sale, rental = [_item("A7030")], [_item("E0601", "RENT")]
    assert continued_use_gap(sale, {}, [], TODAY) == ""
    assert "no document" in continued_use_gap(rental, {}, [], TODAY)
    fresh = {"PROGRESS_NOTE": date(2026, 11, 20)}
    assert continued_use_gap(rental, fresh, ["progress_note"], TODAY) == ""
    old = {"PROGRESS_NOTE": date(2026, 6, 1)}
    assert "over 90 days" in continued_use_gap(rental, old, ["PROGRESS_NOTE"], TODAY)
    # Only the kinds the organization named count.
    assert "no document" in continued_use_gap(rental, fresh, ["USAGE_REPORT"], TODAY)


# ---- the checks on an order -----------------------------------------------------------


@dataclass
class FakeFulfilment:
    unheld: tuple[str, ...] = ()
    mismatch: tuple[str, ...] = ()
    gaps: tuple[str, ...] = ()
    postal: tuple[str, ...] | None = None
    confirmed: bool = True
    proof: bool = True
    received: Mapping[str, date] = field(default_factory=dict[str, date])

    async def stock_unheld(self, order: Order) -> tuple[str, ...]:
        return self.unheld

    async def equipment_mismatch(self, order: Order) -> tuple[str, ...]:
        return self.mismatch

    async def address_gaps(self, order: Order) -> tuple[str, ...]:
        return self.gaps

    async def postal_gaps(self, order: Order) -> tuple[str, ...] | None:
        return self.postal

    async def appointment_confirmed(self, order: Order) -> bool:
        return self.confirmed

    async def delivery_proof(self, order: Order) -> bool:
        return self.proof

    async def continued_use_received(self, order: Order) -> Mapping[str, date]:
        return self.received


class Rig:
    def __init__(self, fulfilment: FakeFulfilment | None) -> None:
        self.store = MemoryOrderStore()
        self.service = OrderService(
            self.store,
            FixedLists((*DEFAULT_LISTS, PRICE_TYPES)),
            sources=CheckSources(
                FakeContacts({PERSON: ContactState(active=True, complete=True)}),
                FakeCoverage(),
                FakeDocuments(),
                fulfilment=fulfilment,
            ),
            now=lambda: NOW,
        )

    async def order(self) -> UUID:
        draft = OrderDraft(contact_id=PERSON, order_type="CP", self_pay=True)
        items = [ItemDraft("E0601", price_type="RENT")]
        return (await self.service.add(TENANT, USER, draft, items)).id

    async def choose(self, severity: str, *keys: str) -> None:
        rows = [
            (k, severity, ["PROGRESS_NOTE"] if k == "continued_use_documented" else [])
            for k in keys
        ]
        await self.service.save_check_settings(TENANT, USER, "CP", "done", rows)


def _by_key(results: tuple[Result, ...]) -> dict[str, Result]:
    return {r.key: r for r in results}


def test_the_new_checks_are_registered_and_none_is_mandatory_or_medical_only() -> None:
    found = {c.key: c for c in REGISTRY}
    for key in NEW_KEYS:
        assert key in found and found[key].available
        assert not found[key].mandatory and not found[key].medical_only


async def test_unconnected_checks_never_pass_and_show_as_information() -> None:
    rig = Rig(None)
    shown = _by_key((await rig.service.run_checks(TENANT, await rig.order())).results)
    for key in NEW_KEYS:
        assert shown[key].state == "failed" and shown[key].severity == "information", key
        assert shown[key].detail == "not connected"


async def test_a_clean_order_passes_every_new_check() -> None:
    today = TODAY.isoformat()
    rig = Rig(FakeFulfilment(received={"PROGRESS_NOTE": date.fromisoformat(today)}))
    order_id = await rig.order()
    await rig.choose("warning", *NEW_KEYS)
    shown = _by_key((await rig.service.run_checks(TENANT, order_id)).results)
    for key in NEW_KEYS:
        assert shown[key].state == "passed", (key, shown[key].detail)


async def test_each_failing_check_says_why_and_a_warning_never_blocks() -> None:
    gaps = FakeFulfilment(
        unheld=("E0601",),
        mismatch=("E0601",),
        gaps=("the delivery address lacks a ZIP code of 5 or 9 digits",),
        confirmed=False,
        proof=False,
    )
    rig = Rig(gaps)
    order_id = await rig.order()
    await rig.choose("warning", *NEW_KEYS)
    outcome = await rig.service.run_checks(TENANT, order_id)
    shown = _by_key(outcome.results)
    assert "no stock held for: E0601" in shown["stock_held"].detail
    assert "another product" in shown["equipment_matches"].detail
    assert "ZIP" in shown["address_complete"].detail
    assert shown["appointment_confirmed"].state == "failed"
    assert shown["delivery_proof_present"].detail == "the delivery has no proof attached"
    assert "no document" in shown["continued_use_documented"].detail
    assert all(shown[key].severity == "warning" for key in NEW_KEYS)
    moved = await rig.service.move(TENANT, order_id, "done", by=USER)
    assert moved.order.status == "done"


async def test_an_organization_can_make_a_check_an_error_that_blocks_the_move() -> None:
    rig = Rig(FakeFulfilment(unheld=("E0601",)))
    order_id = await rig.order()
    await rig.choose("error", "stock_held")
    with pytest.raises(ConflictError, match="Stock is held"):
        await rig.service.move(TENANT, order_id, "done", by=USER)


async def test_nothing_is_chosen_for_an_organization_that_never_chose() -> None:
    """Off until enabled: with no setting, the move runs no new check and is not blocked."""
    rig = Rig(FakeFulfilment(unheld=("E0601",), proof=False))
    order_id = await rig.order()
    choice = await rig.service.explain_checks(TENANT, order_id)
    assert not {c.setting.key for c in choice.chosen} & set(NEW_KEYS)
    moved = await rig.service.move(TENANT, order_id, "done", by=USER)
    assert moved.order.status == "done"
