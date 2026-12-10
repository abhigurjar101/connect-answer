"""Local stand-ins for a carrier and a fulfilment partner. No vendor, no network call, no
credential: every answer is made up here, and each tracking or status ask moves the parcel
one step on (label made, on its way, out for delivery, delivered), so the whole flow can be
seen on a developer's machine. A signature costs a little more, a return label's tracking
number starts with FAKER, and the partner cancels an order it has not shipped yet and
refuses once it has. One state per process."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime
from threading import Lock

from connect.integrations.ports import (
    FulfilmentOrder,
    FulfilmentState,
    FulfilmentStatus,
    Parcel,
    ShipAddress,
    ShipLabel,
    ShipRate,
    SignatureType,
    TrackEvent,
    Tracking,
    TrackStatus,
)

CARRIER = "fake"

# The smallest PDF that opens: one empty page.
_PDF = (
    b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
    b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 288 432]>>endobj\n"
    b"trailer<</Root 1 0 R>>\n%%EOF\n"
)
_STEPS: tuple[TrackStatus, ...] = ("label_created", "in_transit", "out_for_delivery", "delivered")
_SIGNATURE_CENTS: dict[SignatureType, int] = {"none": 0, "required": 300, "adult": 600}


def _code(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:12].upper()


class FakeShipper:
    def __init__(self) -> None:
        self._lock = Lock()
        self._labels: dict[str, ShipLabel] = {}
        self._steps: dict[str, int] = {}
        self._voided: set[str] = set()

    def rates(
        self, *, ship_from: ShipAddress, ship_to: ShipAddress, parcels: Sequence[Parcel]
    ) -> Sequence[ShipRate]:
        grams = sum(p.weight_grams for p in parcels) or 1
        base = 600 + grams // 100 * 25
        return (
            ShipRate(CARRIER, "ground", base, days=5),
            ShipRate(CARRIER, "express", base * 2 + 500, days=2),
        )

    def create_label(
        self,
        *,
        ship_from: ShipAddress,
        ship_to: ShipAddress,
        parcels: Sequence[Parcel],
        carrier: str,
        service: str,
        reference: str,
        idempotency_key: str,
        signature: SignatureType = "none",
        return_label: bool = False,
    ) -> ShipLabel:
        with self._lock:
            if idempotency_key in self._labels:
                return self._labels[idempotency_key]
            rate = next(
                (
                    r
                    for r in self.rates(ship_from=ship_from, ship_to=ship_to, parcels=parcels)
                    if r.service == service
                ),
                None,
            )
            if rate is None:
                raise ValueError(f"the fake carrier has no service {service}")
            prefix = "FAKER" if return_label else "FAKE"
            label = ShipLabel(
                carrier=CARRIER,
                service=service,
                tracking_number=f"{prefix}{_code(idempotency_key)}",
                label_pdf=_PDF,
                amount_cents=rate.amount_cents + _SIGNATURE_CENTS[signature],
                provider_ref=f"fake-label-{_code(idempotency_key, 'ref')}",
            )
            self._labels[idempotency_key] = label
            self._steps[label.tracking_number] = 0
            return label

    def track(self, *, carrier: str, tracking_number: str) -> Tracking:
        with self._lock:
            if tracking_number not in self._steps:
                raise LookupError("the fake carrier has no such parcel")
            step = min(self._steps[tracking_number] + 1, len(_STEPS) - 1)
            self._steps[tracking_number] = step
        now = datetime.now(UTC)
        status = _STEPS[step]
        events = tuple(TrackEvent(now, s) for s in _STEPS[: step + 1])
        return Tracking(
            status=status,
            events=events,
            delivered_at=now if status == "delivered" else None,
            signed_by="Fixture signer" if status == "delivered" else "",
        )

    def void(self, *, carrier: str, tracking_number: str) -> bool:
        with self._lock:
            if self._steps.get(tracking_number, 0) > 0:
                return False
            self._voided.add(tracking_number)
            return True


_PARTNER_STEPS: tuple[FulfilmentState, ...] = ("accepted", "shipped", "delivered")
_CANCELLED = -1


class FakeFulfilment:
    def __init__(self) -> None:
        self._lock = Lock()
        self._orders: dict[str, str] = {}
        self._steps: dict[str, int] = {}

    def submit(self, order: FulfilmentOrder, *, idempotency_key: str) -> FulfilmentStatus:
        with self._lock:
            ref = self._orders.setdefault(idempotency_key, f"FAKE-PO-{_code(idempotency_key)}")
            self._steps.setdefault(ref, 0)
        if not order.lines:
            return FulfilmentStatus("rejected", ref, detail="no lines")
        return FulfilmentStatus("accepted", ref)

    def status(self, *, partner_ref: str) -> FulfilmentStatus:
        with self._lock:
            if partner_ref not in self._steps:
                raise LookupError("the fake partner has no such order")
            if self._steps[partner_ref] == _CANCELLED:
                return FulfilmentStatus("cancelled", partner_ref)
            step = min(self._steps[partner_ref] + 1, len(_PARTNER_STEPS) - 1)
            self._steps[partner_ref] = step
        state = _PARTNER_STEPS[step]
        tracking = f"FAKE{_code(partner_ref)}" if state != "accepted" else ""
        return FulfilmentStatus(state, partner_ref, CARRIER if tracking else "", tracking)

    def cancel(self, *, partner_ref: str, reason: str) -> FulfilmentStatus:
        with self._lock:
            if partner_ref not in self._steps:
                raise LookupError("the fake partner has no such order")
            step = self._steps[partner_ref]
            if step == _CANCELLED:
                return FulfilmentStatus("cancelled", partner_ref)
            if step > 0:
                return FulfilmentStatus(
                    _PARTNER_STEPS[step], partner_ref, detail="the order has already shipped"
                )
            self._steps[partner_ref] = _CANCELLED
        return FulfilmentStatus("cancelled", partner_ref)
