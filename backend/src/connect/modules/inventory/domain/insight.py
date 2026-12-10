"""Product photos and the inventory dashboard.

A photo's bytes and record are kept by `documents`, as a document owned by the inventory
item; inventory keeps only which photo is shown first. Removing a photo switches its
document off (a document is never deleted), and both are kept in the item's history.

The dashboard is read only: counts of what needs looking at, stock by location, the items
that moved most and the latest movements.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from connect.modules.inventory.domain.stock import Movement, SerialStatus
from connect.platform.common.errors import ValidationError

PHOTO_TYPES = frozenset({"image/png", "image/jpeg"})
MAX_PHOTO_BYTES = 8 * 1024 * 1024
MAX_PHOTOS = 20
DASHBOARD_DAYS = 30
"""The days the top items by movement are counted over."""


def check_photo(data: bytes, content_type: str) -> None:
    if content_type not in PHOTO_TYPES:
        raise ValidationError("a photo is a PNG or JPEG picture")
    if not data:
        raise ValidationError("the photo is empty")
    if len(data) > MAX_PHOTO_BYTES:
        raise ValidationError("a photo is at most 8 MB")


@dataclass(frozen=True, slots=True)
class Photo:
    """A photo of an item: a document kept by `documents`."""

    document_id: UUID
    title: str
    content_type: str
    added_at: datetime
    size_bytes: int | None = None
    added_by: UUID | None = None
    main: bool = False


@dataclass(frozen=True, slots=True)
class PurchasingCounts:
    """From `payables`: active vendors, purchase orders open (approved, sent or partly
    received) and direct purchases not yet received."""

    active_vendors: int = 0
    open_orders: int = 0
    open_purchases: int = 0


@dataclass(frozen=True, slots=True)
class LocationStock:
    location_id: UUID
    code: str
    name: str
    on_hand: int
    allocated: int


@dataclass(frozen=True, slots=True)
class ItemActivity:
    item_id: UUID
    code: str
    name: str
    units: int
    """Units moved in the period (in, out or between locations)."""
    movements: int


@dataclass(frozen=True, slots=True)
class Dashboard:
    purchasing: PurchasingCounts | None
    """None when purchasing is not wired (nothing to show)."""
    transfers_requested: int
    transfers_shipped: int
    low_stock: int
    """Active items at or below their reorder point."""
    below_par: int
    """Par levels below their least, counting what is on its way."""
    serials: dict[SerialStatus, int]
    by_location: list[LocationStock]
    top_items: list[ItemActivity]
    recent: list[Movement] = field(default_factory=list[Movement])
    days: int = DASHBOARD_DAYS
