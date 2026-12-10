"""One `Shipper` in front of several carriers. Rates are asked of every carrier and put
together (a carrier that fails is left out and named in the log; when every one fails the
last failure is raised). A label, tracking and voiding go to the carrier the shipment
names; a carrier that is not set up answers "not connected"."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import structlog

from connect.integrations.ports import (
    NotConnected,
    OutsideSystemError,
    Parcel,
    ShipAddress,
    ShipLabel,
    Shipper,
    ShipRate,
    SignatureType,
    Tracking,
)

_log = structlog.get_logger()


class CarrierRouter:
    def __init__(self, carriers: Mapping[str, Shipper]) -> None:
        self._carriers = {name.lower(): shipper for name, shipper in carriers.items()}

    @property
    def carriers(self) -> tuple[str, ...]:
        return tuple(self._carriers)

    def _one(self, carrier: str) -> Shipper:
        found = self._carriers.get(carrier.strip().lower())
        if found is None:
            raise NotConnected(f"{carrier or 'that carrier'} is not set up")
        return found

    def rates(
        self, *, ship_from: ShipAddress, ship_to: ShipAddress, parcels: Sequence[Parcel]
    ) -> Sequence[ShipRate]:
        if not self._carriers:
            raise NotConnected("no carrier is set up")
        found: list[ShipRate] = []
        failed: OutsideSystemError | None = None
        for name, shipper in self._carriers.items():
            try:
                found.extend(shipper.rates(ship_from=ship_from, ship_to=ship_to, parcels=parcels))
            except OutsideSystemError as error:
                _log.warning("carrier_rates_failed", carrier=name, error=type(error).__name__)
                failed = error
        if not found and failed is not None:
            raise failed
        return sorted(found, key=lambda r: r.amount_cents)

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
        return self._one(carrier).create_label(
            ship_from=ship_from,
            ship_to=ship_to,
            parcels=parcels,
            carrier=carrier,
            service=service,
            reference=reference,
            idempotency_key=idempotency_key,
            signature=signature,
            return_label=return_label,
        )

    def track(self, *, carrier: str, tracking_number: str) -> Tracking:
        return self._one(carrier).track(carrier=carrier, tracking_number=tracking_number)

    def void(self, *, carrier: str, tracking_number: str) -> bool:
        return self._one(carrier).void(carrier=carrier, tracking_number=tracking_number)
