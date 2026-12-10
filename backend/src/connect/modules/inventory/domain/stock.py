"""Items, locations, stock, serial units, lots, movements, allocations and counts.

Every change of stock is a movement, kept in the same transaction as the quantities it
changes. A stock row holds what is on hand at one location (of one lot) and how much of it
is allocated to orders; the database refuses on hand below zero and allocated above on
hand. A serial unit is in one place at a time: one row with its status and location. Lots
have an expiry date; allocation takes the lot that expires first and never an expired one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal, get_args
from uuid import UUID

from connect.modules.inventory.domain.location_details import LocationDetails
from connect.platform.common.errors import ValidationError

LocationKind = Literal["warehouse", "vehicle", "shelf"]
LOCATION_KINDS: tuple[LocationKind, ...] = get_args(LocationKind)
SerialStatus = Literal["in_stock", "allocated", "delivered", "written_off", "in_transit"]
SERIAL_STATUSES: tuple[SerialStatus, ...] = get_args(SerialStatus)
MovementKind = Literal[
    "receive",
    "transfer",
    "allocate",
    "release",
    "consume",
    "return",
    "adjust",
    "write_off",
    "transfer_out",
    "transfer_in",
]
MOVEMENT_KINDS: tuple[MovementKind, ...] = get_args(MovementKind)
AllocationStatus = Literal["held", "consumed", "released"]
RecordSource = Literal["person", "legacy"]

MAX_NAME = 120
MAX_REASON = 500
MAX_QUANTITY = 100000
MAX_SERIALS = 500

MAX_COST = 10**11
"""The most minor units one unit may cost (a billion in a two-place currency)."""

_CURRENCY = re.compile(r"^[A-Z]{3}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s.]+(\.[^@\s.]+)+$")
_CODE = re.compile(r"^[A-Z0-9][A-Z0-9._\-]{0,39}$")
_SERIAL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-/]{0,59}$")


def clean_code(text: str) -> str:
    code = text.strip().upper()
    if not _CODE.match(code):
        raise ValidationError("a code is 1 to 40 letters, digits, ., - or _")
    return code


def clean_name(text: str) -> str:
    name = " ".join(text.split())
    if not name:
        raise ValidationError("give a name")
    if len(name) > MAX_NAME:
        raise ValidationError(f"a name is at most {MAX_NAME} characters")
    return name


def clean_text(text: str, limit: int = MAX_NAME) -> str:
    value = " ".join(text.split())
    if len(value) > limit:
        raise ValidationError(f"at most {limit} characters")
    return value


def clean_reason(text: str, *, needed: bool) -> str:
    reason = " ".join(text.split())
    if needed and not reason:
        raise ValidationError("give a reason")
    if len(reason) > MAX_REASON:
        raise ValidationError(f"a reason is at most {MAX_REASON} characters")
    return reason


def clean_serial(text: str) -> str:
    serial = text.strip()
    if not _SERIAL.match(serial):
        raise ValidationError("a serial number is 1 to 60 letters, digits, ., -, / or _")
    return serial


def check_quantity(quantity: int) -> int:
    if not 1 <= quantity <= MAX_QUANTITY:
        raise ValidationError(f"a quantity is 1 to {MAX_QUANTITY}")
    return quantity


def location_kind_of(value: str) -> LocationKind:
    for kind in LOCATION_KINDS:
        if kind == value:
            return kind
    raise ValidationError("a location is a warehouse, a vehicle or a shelf")


def serial_status_of(value: str) -> SerialStatus:
    for status in SERIAL_STATUSES:
        if status == value:
            return status
    raise ValidationError(f"{value} is not a serial status")


def movement_kind_of(value: str) -> MovementKind:
    for kind in MOVEMENT_KINDS:
        if kind == value:
            return kind
    raise ValidationError(f"{value} is not a movement")


def allocation_status_of(value: str) -> AllocationStatus:
    for status in ("held", "consumed", "released"):
        if status == value:
            return status
    raise ValidationError(f"{value} is not an allocation status")


MAX_DESCRIPTION = 4000
MAX_ASSOCIATED = 20
MAX_ASSET = 60
MAINTENANCE_FREQUENCIES = ("", "monthly", "quarterly", "semiannual", "annual")
_URL = re.compile(r"^https?://[^\s]+$")


@dataclass(frozen=True, slots=True)
class ItemDetails:
    """What the old Product page kept about a product besides its stock. Every part may be
    blank. `product_group` and `product_category` are codes of the client's inventory
    lists."""

    product_group: str = ""
    product_category: str = ""
    reference_id: str = ""
    retail_price: int | None = None
    """Minor units of the item's cost currency (USD when it has none); None: not set."""
    billing_unit: str = ""
    """The unit it is billed in, when not the stocking unit."""
    billing_quantity: int = 1
    """How many billing units one stocking unit is."""
    calculate_billing: bool = False
    """Work the billed quantity out from the stocking quantity by `billing_quantity`."""
    reorder_quantity: int = 0
    """How many to order when it falls to the reorder point (0: not set)."""
    associated_item_ids: tuple[UUID, ...] = ()
    """Products that go with a serialized one (a humidifier with a machine)."""
    maintenance_required: bool = False
    maintenance_frequency: str = ""
    description: str = ""
    video_url: str = ""
    video_description: str = ""


def clean_details(details: ItemDetails, item_id: UUID | None = None) -> ItemDetails:
    if details.retail_price is not None and (
        isinstance(details.retail_price, bool) or not 0 <= details.retail_price <= MAX_COST
    ):
        raise ValidationError("that retail price is out of range")
    if isinstance(details.billing_quantity, bool) or not 1 <= details.billing_quantity <= (
        MAX_QUANTITY
    ):
        raise ValidationError(f"a billing quantity is 1 to {MAX_QUANTITY}")
    if isinstance(details.reorder_quantity, bool) or not 0 <= details.reorder_quantity <= (
        MAX_QUANTITY
    ):
        raise ValidationError(f"a reorder quantity is 0 to {MAX_QUANTITY}")
    if details.maintenance_frequency not in MAINTENANCE_FREQUENCIES:
        raise ValidationError("a maintenance frequency is monthly, quarterly, semiannual or annual")
    associated = tuple(dict.fromkeys(details.associated_item_ids))
    if len(associated) > MAX_ASSOCIATED:
        raise ValidationError(f"at most {MAX_ASSOCIATED} associated products")
    if item_id is not None and item_id in associated:
        raise ValidationError("a product is not associated with itself")
    url = details.video_url.strip()
    if url and (len(url) > 500 or not _URL.match(url)):
        raise ValidationError("a video link starts with http:// or https://")
    description = details.description.strip()
    if len(description) > MAX_DESCRIPTION:
        raise ValidationError(f"a description is at most {MAX_DESCRIPTION} characters")
    return ItemDetails(
        product_group=clean_text(details.product_group, 40),
        product_category=clean_text(details.product_category, 40),
        reference_id=clean_text(details.reference_id, 60),
        retail_price=details.retail_price,
        billing_unit=clean_text(details.billing_unit, 20),
        billing_quantity=details.billing_quantity,
        calculate_billing=details.calculate_billing,
        reorder_quantity=details.reorder_quantity,
        associated_item_ids=associated,
        maintenance_required=details.maintenance_required,
        maintenance_frequency=details.maintenance_frequency if details.maintenance_required else "",
        description=description,
        video_url=url,
        video_description=clean_text(details.video_description, 200),
    )


def clean_asset_number(text: str) -> str:
    value = text.strip()
    if len(value) > MAX_ASSET:
        raise ValidationError(f"an asset number is at most {MAX_ASSET} characters")
    return value


@dataclass(frozen=True, slots=True)
class Item:
    """One thing a client stocks."""

    id: UUID
    tenant_id: UUID
    code: str
    name: str
    created_at: datetime
    updated_at: datetime
    billing_code: str = ""
    """The code it is billed under, when the client bills one (a medical supplier: HCPCS)."""
    manufacturer: str = ""
    unit: str = "each"
    serialized: bool = False
    """Each unit has its own serial number."""
    lot_tracked: bool = False
    """Units come in lots with an expiry date."""
    reorder_point: int = 0
    """Available at or below this raises a "Needs you" item (0: never)."""
    active: bool = True
    unit_cost: int | None = None
    """What one unit costs, in minor units of `cost_currency`: typed by a person or the
    cost of the last receipt against a purchase order. None: not known."""
    cost_currency: str = ""
    low_alerted_at: datetime | None = None
    source: RecordSource = "person"
    legacy_id: str | None = None
    purchase_unit: str = ""
    """What it is bought in (a case, a box); blank: the same as `unit`."""
    units_per_purchase: int = 1
    """How many of `unit` one purchase unit holds (a case of 10: 10)."""
    photo_document_id: UUID | None = None
    """The photo shown first, a document kept by `documents`; None: the oldest one."""
    details: ItemDetails = ItemDetails()

    @property
    def buying_unit(self) -> str:
        return self.purchase_unit or self.unit


def check_units_per(value: int) -> int:
    if isinstance(value, bool) or not 1 <= value <= MAX_QUANTITY:
        raise ValidationError(f"a purchase unit holds 1 to {MAX_QUANTITY} units")
    return value


def check_item(item: Item) -> Item:
    if item.serialized and item.lot_tracked:
        raise ValidationError("an item is tracked by serial number or by lot, not both")
    check_units_per(item.units_per_purchase)
    if item.units_per_purchase > 1 and not item.purchase_unit:
        raise ValidationError("name the purchase unit (a case, a box) that holds more than one")
    if not 0 <= item.reorder_point <= MAX_QUANTITY:
        raise ValidationError(f"a reorder point is 0 to {MAX_QUANTITY}")
    if item.unit_cost is not None:
        if isinstance(item.unit_cost, bool) or not 0 <= item.unit_cost <= MAX_COST:
            raise ValidationError("that cost is out of range")
        if not _CURRENCY.match(item.cost_currency):
            raise ValidationError("a cost names its currency, three letters such as USD")
    return item


@dataclass(frozen=True, slots=True)
class Place:
    """Where a location is and who to ask there. Every part may be blank."""

    line1: str = ""
    line2: str = ""
    city: str = ""
    region: str = ""
    postal_code: str = ""
    contact_name: str = ""
    phone: str = ""
    email: str = ""
    fax: str = ""


def clean_place(place: Place) -> Place:
    email = place.email.strip().lower()
    if email and (len(email) > 254 or not _EMAIL.match(email)):
        raise ValidationError("that is not an email address")
    return Place(
        line1=clean_text(place.line1),
        line2=clean_text(place.line2),
        city=clean_text(place.city, 60),
        region=clean_text(place.region, 60),
        postal_code=clean_text(place.postal_code, 20),
        contact_name=clean_text(place.contact_name),
        phone=clean_text(place.phone, 25),
        email=email,
        fax=clean_text(place.fax, 25),
    )


@dataclass(frozen=True, slots=True)
class Location:
    """A warehouse, a vehicle or a branch shelf."""

    id: UUID
    tenant_id: UUID
    code: str
    name: str
    kind: LocationKind
    created_at: datetime
    updated_at: datetime
    branch_id: UUID | None = None
    active: bool = True
    place: Place = Place()
    source: RecordSource = "person"
    legacy_id: str | None = None
    details: LocationDetails = field(default_factory=LocationDetails)
    """The old Warehouse page's plainer values (t_0086)."""


@dataclass(frozen=True, slots=True)
class Lot:
    id: UUID
    tenant_id: UUID
    item_id: UUID
    number: str
    created_at: datetime
    expires_on: date | None = None
    expiry_alerted_at: datetime | None = None

    def expired(self, today: date) -> bool:
        return self.expires_on is not None and self.expires_on < today


@dataclass(frozen=True, slots=True)
class Stock:
    """What is at one location of one item (and one lot)."""

    tenant_id: UUID
    item_id: UUID
    location_id: UUID
    on_hand: int
    allocated: int
    updated_at: datetime
    lot_id: UUID | None = None

    @property
    def available(self) -> int:
        return self.on_hand - self.allocated


@dataclass(frozen=True, slots=True)
class Serial:
    """One serialized unit. At a location while in stock or allocated (to an order item, or
    held for a transfer); nowhere while in transit on a transfer, or once delivered or
    written off."""

    id: UUID
    tenant_id: UUID
    item_id: UUID
    serial: str
    status: SerialStatus
    created_at: datetime
    updated_at: datetime
    location_id: UUID | None = None
    lot_id: UUID | None = None
    order_id: UUID | None = None
    order_item_id: UUID | None = None
    transfer_id: UUID | None = None
    asset_number: str = ""
    """The client's own asset tag; blank: none."""


@dataclass(frozen=True, slots=True)
class Movement:
    """One change of stock. Only ever added."""

    id: UUID
    tenant_id: UUID
    at: datetime
    kind: MovementKind
    item_id: UUID
    quantity: int
    from_location_id: UUID | None = None
    to_location_id: UUID | None = None
    lot_id: UUID | None = None
    serial_id: UUID | None = None
    order_id: UUID | None = None
    order_item_id: UUID | None = None
    count_id: UUID | None = None
    transfer_id: UUID | None = None
    reason: str = ""
    by_user: UUID | None = None
    by_module: str = ""


@dataclass(frozen=True, slots=True)
class Allocation:
    """Stock held for one order item, from one location (and lot or serial)."""

    id: UUID
    tenant_id: UUID
    order_id: UUID
    order_item_id: UUID
    item_id: UUID
    location_id: UUID
    quantity: int
    status: AllocationStatus
    created_at: datetime
    updated_at: datetime
    lot_id: UUID | None = None
    serial_id: UUID | None = None
    by_user: UUID | None = None


@dataclass(frozen=True, slots=True)
class CountLine:
    item_id: UUID
    counted: int
    lot_id: UUID | None = None
    expected: int = 0

    @property
    def variance(self) -> int:
        return self.counted - self.expected


@dataclass(frozen=True, slots=True)
class Count:
    """A cycle count of some items at one location, and the adjustments it made."""

    id: UUID
    tenant_id: UUID
    location_id: UUID
    reason: str
    lines: tuple[CountLine, ...]
    counted_at: datetime
    counted_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class Settings:
    tenant_id: UUID
    expiry_warning_days: int = 30
    """A lot expiring within this many days, with stock on hand, raises one item."""
    updated_at: datetime | None = None
    updated_by: UUID | None = None


def check_settings(settings: Settings) -> Settings:
    if not 0 <= settings.expiry_warning_days <= 365:
        raise ValidationError("warn 0 to 365 days before a lot expires")
    return settings


@dataclass(frozen=True, slots=True)
class Actor:
    """Who changes stock: a person, or a module (orders, for an order)."""

    user_id: UUID | None = None
    module: str = ""
