"""The lists of values orders owns, kept by the shared `reference` module under the owner
"orders". The host adds `DEFAULT_LISTS` to the registry at start-up.

The order type list moved from Intake in wave 1, step 8, with the key and starting values
Intake had, so a client's saved values carry over (t_0025 moves its owner). Intake's
screens show it where it was. Per type, the checks an order must pass are chosen in the
order check settings, not in the list. The paperwork kinds (wave 2, step 3) start with
common values a client may change; which kinds have a length of need is fixed in code.
"""

from __future__ import annotations

from connect.modules.reference.domain.lists import ORIGIN_NOTE, ListDef, Origin, options_from

OWNER = "orders"


def _list(key: str, label: str, group: str, origin: Origin, text: str = "") -> ListDef:
    return ListDef(
        owner=OWNER,
        key=key,
        label=label,
        group=group,
        options=options_from(text),
        origin=origin,
        note=ORIGIN_NOTE[origin],
    )


DEFAULT_LISTS: tuple[ListDef, ...] = (
    _list(
        "order_type",
        "Order type",
        "Order",
        "partial",
        "UA=Unassigned; CP=CPAP; MI=Miscellaneous; HS=HST; RS=Resupply; NS=New setup; "
        "RCP=Resupply CPAP; EQ=Equipment Pickup; XCG=Exchange; PO=Pickup Order; RE=Re-educate; "
        "RP=Replacement; RC=Recertification",
    ),
    _list(
        "paperwork_kind",
        "Paperwork kind",
        "Order",
        "standard",
        "RX=Prescription; CMN=Certificate of medical necessity; DWO=Written order; "
        "F2F=Face-to-face note; DT=Delivery ticket; OTH=Other",
    ),
    # The old order type screen's Tags and Bucket Type (t_0086): each client fills them.
    _list("order_tag", "Order type tag", "Order", "empty"),
    _list("order_bucket_type", "Order bucket type", "Order", "empty"),
)

KEYS: frozenset[str] = frozenset(item.key for item in DEFAULT_LISTS)
