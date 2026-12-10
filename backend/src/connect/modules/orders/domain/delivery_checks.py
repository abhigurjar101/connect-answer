"""What the fulfilment and delivery checks read, worked out from facts the host gathers
(wave 3, audit C0283 to C0289, C0292, C0301, C0317). Pure: nothing here reaches outside.

The checks are warnings, off until an organization chooses them. The starter values below
(which document kinds show continued need, how recent they must be) are for the
organization's billing or compliance lead to review.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from uuid import UUID

from connect.modules.orders.domain.delivery import StockHold
from connect.modules.orders.domain.orders import Item

CONTINUED_USE_KINDS: tuple[str, ...] = ("continued_need", "progress_note", "usage_report")
"""Starter kinds of the `document_type` list that document continued need or use. The
setting of the check names the organization's own kinds."""
CONTINUED_USE_DAYS = 90
"""Starter: a continued-need document counts for this many days (needs your review)."""
RENTAL = "RENT"
"""The `price_type` list's code for a rental (the same one billing and Intake use)."""

_ZIP = re.compile(r"^\d{5}(-?\d{4})?$")
_STATE = re.compile(r"^[A-Za-z]{2}$")


@dataclass(frozen=True, slots=True)
class ShipTo:
    """Where an order goes, in parts. All blank: no address is known."""

    line1: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""

    @property
    def blank(self) -> bool:
        return not any(part.strip() for part in (self.line1, self.city, self.state, self.zip))


def unheld_items(items: Sequence[Item], holds: Iterable[StockHold]) -> tuple[str, ...]:
    """The item codes with no stock held or taken for them (given back does not count)."""
    kept = {h.order_item_id for h in holds if h.status in ("held", "consumed")}
    return tuple(dict.fromkeys(i.code for i in items if i.id not in kept))


def _norm(code: str) -> str:
    return "".join(code.upper().split())


def mismatched_items(
    items: Sequence[Item],
    holds: Iterable[StockHold],
    codes: Mapping[UUID, tuple[str, ...]],
) -> tuple[str, ...]:
    """Item codes whose stock held or delivered is another product: none of the inventory
    item's own code or billing code is the ordered code. `codes` maps an inventory item id
    to its codes; a hold whose item is not known is left out (nothing to compare)."""
    by_item = {i.id: _norm(i.code) for i in items}
    bad: list[str] = []
    for hold in holds:
        if hold.status not in ("held", "consumed"):
            continue
        ordered = by_item.get(hold.order_item_id)
        known = codes.get(hold.item_id)
        if ordered is None or not known:
            continue
        if ordered not in {_norm(c) for c in known if c}:
            bad.append(next(i.code for i in items if i.id == hold.order_item_id))
    return tuple(dict.fromkeys(bad))


def address_gaps(to: ShipTo) -> tuple[str, ...]:
    """What is wrong with a delivery address, in words (empty: complete). A structural
    check; the postal service's own answer is a separate request."""
    if to.blank:
        return ("no delivery address is known",)
    gaps: list[str] = []
    if not to.line1.strip():
        gaps.append("the street")
    if not to.city.strip():
        gaps.append("the city")
    if not _STATE.match(to.state.strip()):
        gaps.append("the two-letter state")
    if not _ZIP.match(to.zip.strip()):
        gaps.append("a ZIP code of 5 or 9 digits")
    return (f"the delivery address lacks {', '.join(gaps)}",) if gaps else ()


def postal_gaps(verdict: str, changed: Sequence[str], notes: Sequence[str]) -> tuple[str, ...]:
    """What the postal service's answer says is wrong with an address, in words (empty:
    confirmed as written). `corrected` names the fields it would write differently."""
    if verdict == "confirmed":
        return ()
    remarks = "; ".join(notes)
    if verdict == "corrected":
        fields = ", ".join(c.replace("_", " ") for c in changed) or "the address"
        return (f"the postal service would write it differently ({fields})",)
    if verdict == "ambiguous":
        return (f"the postal service needs more{': ' + remarks if remarks else ''}",)
    return (f"the postal service does not know this address{': ' + remarks if remarks else ''}",)


_TEXT_ZIP = re.compile(r"\b\d{5}(-\d{4})?\b")
_TEXT_STATE = re.compile(r"\b[A-Za-z]{2}\b[ ,]+\d{5}")


def address_text_gaps(line: str) -> tuple[str, ...]:
    """The same check on an address kept as one line (a booked appointment's, or one a
    person typed): a street, a state and a ZIP code of 5 or 9 digits are all there."""
    text = " ".join(line.split())
    if not text:
        return ("no delivery address is known",)
    gaps: list[str] = []
    segments = [part for part in text.split(",") if part.strip()]
    if len(segments) < 2 or not any(c.isalpha() for c in segments[0]):
        gaps.append("the street and city")
    if not _TEXT_ZIP.search(text):
        gaps.append("a ZIP code of 5 or 9 digits")
    if not _TEXT_STATE.search(text):
        gaps.append("the two-letter state")
    return (f"the delivery address lacks {', '.join(gaps)}",) if gaps else ()


def continued_use_gap(
    items: Sequence[Item],
    received: Mapping[str, date],
    kinds: Sequence[str],
    today: date,
    *,
    days: int = CONTINUED_USE_DAYS,
) -> str:
    """Why a rental order's continued need is not documented, or empty. `received` maps a
    document kind to the latest day one of that kind arrived on the order. Only an order
    with a rental item needs it."""
    if not any(i.price_type.upper() == RENTAL for i in items):
        return ""
    wanted = tuple(kinds) or CONTINUED_USE_KINDS
    have = {k.upper(): d for k, d in received.items()}
    newest = max((have[k.upper()] for k in wanted if k.upper() in have), default=None)
    if newest is None:
        return f"no document of {', '.join(wanted)} on the order"
    if newest < today - timedelta(days=days):
        return f"the latest continued-need document is from {newest.isoformat()}: over {days} days"
    return ""
