"""An order's shipments: by a carrier's label or through a fulfilment partner, with their
packages, tracking number, status and history.

A status is never written by a caller: `ShipmentService` checks each move against
`SHIPMENT_MOVES` and keeps a history line. An order has one live shipment at a time (the
database holds it); voided, cancelled and returned ones are kept. Delivered is final, and
marks the order's delivery when the shipment went out to the contact.

A shipment goes out (`outbound`, to the contact) or comes back (`inbound`: a return label
for a pick-up or a return, from the contact to one of the client's locations). `ship_to`
is always the contact's end: the address a parcel goes to when outbound and is collected
from when inbound. A label may ask for a signature at the door.

Shipping defaults per order type (box, weight, carrier, service, signature, ship-from
branch) prefill a new label; the empty order type is the default for every type.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ConflictError, ValidationError

ShipVia = Literal["carrier", "partner"]
Direction = Literal["outbound", "inbound"]
Signature = Literal["none", "required", "adult"]
SIGNATURES: tuple[Signature, ...] = get_args(Signature)
CANCELLABLE: frozenset[str] = frozenset({"sent_to_partner", "exception"})
"""A partner's shipment a person may ask the partner to cancel."""
ShipmentStatus = Literal[
    "label_created",
    "sent_to_partner",
    "in_transit",
    "out_for_delivery",
    "delivered",
    "exception",
    "returned",
    "voided",
    "cancelled",
]
SHIPMENT_STATUSES: tuple[ShipmentStatus, ...] = get_args(ShipmentStatus)
SHIPMENT_MOVES: dict[ShipmentStatus, frozenset[ShipmentStatus]] = {
    "label_created": frozenset(
        {"in_transit", "out_for_delivery", "delivered", "exception", "voided"}
    ),
    "sent_to_partner": frozenset(
        {"in_transit", "out_for_delivery", "delivered", "exception", "cancelled"}
    ),
    "in_transit": frozenset({"out_for_delivery", "delivered", "exception", "returned"}),
    "out_for_delivery": frozenset({"in_transit", "delivered", "exception", "returned"}),
    "exception": frozenset(
        {"in_transit", "out_for_delivery", "delivered", "returned", "cancelled"}
    ),
    "delivered": frozenset(),
    "returned": frozenset(),
    "voided": frozenset(),
    "cancelled": frozenset(),
}
LIVE: frozenset[ShipmentStatus] = frozenset(
    {"label_created", "sent_to_partner", "in_transit", "out_for_delivery", "exception"}
)
"""Still on its way: tracked by the job."""
MAX_PACKAGES = 20
MAX_TRACK_FAILURES = 3
"""Tracking stops asking after this many failures in a row; a person asks again."""


def shipment_status_of(value: str) -> ShipmentStatus:
    for status in SHIPMENT_STATUSES:
        if status == value:
            return status
    raise ValidationError(f"{value} is not a shipment status")


def via_of(value: str) -> ShipVia:
    return "partner" if value == "partner" else "carrier"


def direction_of(value: str) -> Direction:
    return "inbound" if value == "inbound" else "outbound"


def signature_of(value: str) -> Signature:
    for signature in SIGNATURES:
        if signature == value:
            return signature
    raise ValidationError(f"{value} is not a signature type")


def check_shipment_move(current: ShipmentStatus, to: ShipmentStatus) -> None:
    if to not in SHIPMENT_MOVES[current]:
        raise ConflictError(f"a shipment that is {current} cannot become {to}")


@dataclass(frozen=True, slots=True)
class Package:
    weight_grams: int
    length_mm: int = 0
    width_mm: int = 0
    height_mm: int = 0
    reference: str = ""
    declared_cents: int = 0
    """The value declared to the carrier (t_0085); 0 leaves the carrier's default liability."""


MAX_DECLARED_CENTS = 5_000_000


def check_packages(packages: tuple[Package, ...]) -> tuple[Package, ...]:
    if not 1 <= len(packages) <= MAX_PACKAGES:
        raise ValidationError(f"a shipment has 1 to {MAX_PACKAGES} packages")
    for p in packages:
        if not 1 <= p.weight_grams <= 70000:
            raise ValidationError("a package weighs 1 g to 70 kg")
        if any(not 0 <= side <= 3000 for side in (p.length_mm, p.width_mm, p.height_mm)):
            raise ValidationError("a package side is at most 3 m")
        if not 0 <= p.declared_cents <= MAX_DECLARED_CENTS:
            raise ValidationError("a package's declared value is at most $50,000")

    return packages


@dataclass(frozen=True, slots=True)
class ShipTo:
    """Where it goes: a snapshot, sealed where it is stored."""

    name: str
    line1: str
    city: str
    state: str
    postal_code: str
    line2: str = ""
    country: str = "US"
    phone: str = ""


def check_ship_to(to: ShipTo) -> ShipTo:
    for value, what in (
        (to.name, "a name"),
        (to.line1, "a street"),
        (to.city, "a city"),
        (to.state, "a state"),
        (to.postal_code, "a postal code"),
    ):
        if not value.strip():
            raise ValidationError(f"the address needs {what}")
    return to


@dataclass(frozen=True, slots=True)
class Shipment:
    id: UUID
    tenant_id: UUID
    order_id: UUID
    via: ShipVia
    status: ShipmentStatus
    ship_to: ShipTo
    packages: tuple[Package, ...]
    created_at: datetime
    updated_at: datetime
    carrier: str = ""
    service: str = ""
    tracking_number: str = ""
    partner_ref: str = ""
    rate_cents: int | None = None
    label_document_id: UUID | None = None
    """The label, kept by `documents`."""
    delivered_at: datetime | None = None
    signed_by: str = ""
    detail: str = ""
    last_tracked_at: datetime | None = None
    track_failures: int = 0
    created_by: UUID | None = None
    source: Literal["person", "legacy"] = "person"
    legacy_id: str | None = None
    direction: Direction = "outbound"
    signature: Signature = "none"
    ship_from_branch_id: UUID | None = None
    """The client's location it left from (outbound) or goes back to (inbound), when named."""


@dataclass(frozen=True, slots=True)
class ShipmentMove:
    """One line of a shipment's history. Only ever added."""

    id: UUID
    tenant_id: UUID
    shipment_id: UUID
    at: datetime
    from_status: ShipmentStatus | None
    to_status: ShipmentStatus
    detail: str = ""
    by_user: UUID | None = None
    by_module: str = ""


@dataclass(frozen=True, slots=True)
class ShippingDefaults:
    """What a new label of an order of this type starts with. `order_type` is a code of
    the `order_type` list, or "" for every type. Every value can be changed on the label."""

    tenant_id: UUID
    order_type: str
    updated_at: datetime
    box_name: str = ""
    length_mm: int = 0
    width_mm: int = 0
    height_mm: int = 0
    weight_grams: int | None = None
    carrier: str = ""
    service: str = ""
    signature: Signature = "none"
    ship_from_branch_id: UUID | None = None
    updated_by: UUID | None = None


def check_defaults(defaults: ShippingDefaults) -> ShippingDefaults:
    if len(defaults.order_type) > 40:
        raise ValidationError("an order type code is at most 40 characters")
    if len(defaults.box_name) > 60:
        raise ValidationError("a box name is at most 60 characters")
    if any(
        not 0 <= side <= 3000
        for side in (defaults.length_mm, defaults.width_mm, defaults.height_mm)
    ):
        raise ValidationError("a package side is at most 3 m")
    if defaults.weight_grams is not None and not 1 <= defaults.weight_grams <= 70000:
        raise ValidationError("a package weighs 1 g to 70 kg")
    if len(defaults.carrier) > 40 or len(defaults.service) > 40:
        raise ValidationError("a carrier or service is at most 40 characters")
    if defaults.service and not defaults.carrier:
        raise ValidationError("name the carrier of the service")
    return defaults


def defaults_for(found: list[ShippingDefaults], order_type: str) -> ShippingDefaults | None:
    """The order type's own defaults, else those for every type."""
    by_type = {d.order_type: d for d in found}
    return by_type.get(order_type) or by_type.get("")
