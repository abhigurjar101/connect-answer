"""The lists of values the inventory and payables screens use, kept by `reference` under
the owners "inventory" and "payables". Neither module imports `reference`, so the lists are
described here and added to the registry by `composition/reference/wiring.py`; the screens read them
from the reference lists.

Product groups and categories were the client's own in the existing product and start
empty for the client to fill in. Transfer types, company types and shipping terms start
with common values a client may change.
"""

from __future__ import annotations

from connect.modules.reference.domain.lists import ORIGIN_NOTE, ListDef, Origin, options_from

INVENTORY = "inventory"
PAYABLES = "payables"


def _list(owner: str, key: str, label: str, group: str, origin: Origin, text: str = "") -> ListDef:
    return ListDef(
        owner=owner,
        key=key,
        label=label,
        group=group,
        options=options_from(text),
        origin=origin,
        note=ORIGIN_NOTE[origin],
    )


STOCK_LISTS: tuple[ListDef, ...] = (
    _list(INVENTORY, "product_group", "Product group", "Inventory", "empty"),
    _list(INVENTORY, "product_category", "Product category", "Inventory", "empty"),
    _list(
        INVENTORY,
        "transfer_type",
        "Transfer type",
        "Inventory",
        "standard",
        "RESTOCK=Restock; LOAD=Load vehicle; UNLOAD=Unload vehicle; RETURN=Return to warehouse; "
        "OTHER=Other",
    ),
    _list(
        PAYABLES,
        "company_type",
        "Company type",
        "Purchasing",
        "standard",
        "MFR=Manufacturer; DIST=Distributor; WHSL=Wholesaler; SVC=Service provider; OTHER=Other",
    ),
    _list(
        PAYABLES,
        "shipping_terms",
        "Shipping terms",
        "Purchasing",
        "standard",
        "FOB_ORIGIN=FOB origin; FOB_DEST=FOB destination; PREPAID=Prepaid; "
        "PREPAID_ADD=Prepaid and add; COLLECT=Collect; FREE=Free shipping",
    ),
)
