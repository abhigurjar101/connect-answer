"""A chin strap can be chosen as the fitted item and is kept apart from the order's items
(feature audit 2026-12-07, wave 3 verification of wave 2 C). Invented data only."""

from __future__ import annotations

from connect.modules.orders.tests.test_fulfilment import TENANT, USER, Rig


async def test_a_chin_strap_is_chosen_as_a7036_and_the_order_is_unchanged() -> None:
    rig = Rig()
    order = await rig.order("E0601")
    kept = await rig.fulfilment.select(TENANT, order.id, by=USER, style="chin_strap")
    assert (kept.style, kept.code) == ("chin_strap", "A7036")
    assert (await rig.fulfilment.masks(TENANT, order.id)).selection == kept
    # Choosing is not dispensing or billing: the order's items stay as they were.
    assert rig.orders.orders[order.id].items == order.items
