"""FedEx through its REST APIs (developer.fedex.com). Needs the owner's FedEx account: the
API key and secret of a project on the FedEx developer portal and the account number.

    POST {base}/oauth/token                     client credentials (form)
    POST {base}/rate/v1/rates/quotes            rates of every service
    POST {base}/ship/v1/shipments               a label (PDF)
    PUT  {base}/ship/v1/shipments/cancel        cancel (void) a shipment
    POST {base}/track/v1/trackingnumbers        where a parcel is

`base` is https://apis-sandbox.fedex.com for FedEx's test environment and
https://apis.fedex.com for live labels. A signature is the package's `SIGNATURE_OPTION`
(`DIRECT` when a signature is required, `ADULT` for an adult's); a return label is a
`RETURN_SHIPMENT` with `PRINT_RETURN_LABEL`. Addresses and names are never logged.
"""

from __future__ import annotations

import base64
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import httpx

from connect.integrations.ports import (
    Parcel,
    ShipAddress,
    ShipLabel,
    ShipRate,
    SignatureType,
    TrackEvent,
    Tracking,
    TrackStatus,
)
from connect.integrations.shipping.http import (
    OAuthClient,
    as_list,
    body_of,
    cents,
    dig,
    grams_to_pounds,
    mm_to_inches,
)

NAME = "fedex"
TEST_BASE = "https://apis-sandbox.fedex.com"
_SIGNATURE: dict[SignatureType, str] = {"required": "DIRECT", "adult": "ADULT"}
_DAYS = {"ONE_DAY": 1, "TWO_DAYS": 2, "THREE_DAYS": 3, "FOUR_DAYS": 4, "FIVE_DAYS": 5}
_STATUS: dict[str, TrackStatus] = {
    "OC": "label_created",
    "PU": "in_transit",
    "IT": "in_transit",
    "AR": "in_transit",
    "DP": "in_transit",
    "AF": "in_transit",
    "OD": "out_for_delivery",
    "DL": "delivered",
    "DE": "exception",
    "SE": "exception",
    "CA": "exception",
    "RS": "returned",
}


def _address(where: ShipAddress) -> dict[str, Any]:
    return {
        "streetLines": [where.line1] + ([where.line2] if where.line2 else []),
        "city": where.city,
        "stateOrProvinceCode": where.state,
        "postalCode": where.postal_code,
        "countryCode": where.country or "US",
    }


def _party(where: ShipAddress) -> dict[str, Any]:
    return {
        "contact": {"personName": where.name[:35], "phoneNumber": where.phone or "0000000000"},
        "address": _address(where),
    }


def _package(
    parcel: Parcel, signature: SignatureType = "none", reference: str = ""
) -> dict[str, Any]:
    found: dict[str, Any] = {
        "weight": {"units": "LB", "value": grams_to_pounds(parcel.weight_grams)},
    }
    if parcel.length_mm and parcel.width_mm and parcel.height_mm:
        found["dimensions"] = {
            "length": mm_to_inches(parcel.length_mm),
            "width": mm_to_inches(parcel.width_mm),
            "height": mm_to_inches(parcel.height_mm),
            "units": "IN",
        }
    if signature in _SIGNATURE:
        found["packageSpecialServices"] = {
            "specialServiceTypes": ["SIGNATURE_OPTION"],
            "signatureOptionType": _SIGNATURE[signature],
        }
    if reference:
        found["customerReferences"] = [
            {"customerReferenceType": "CUSTOMER_REFERENCE", "value": reference[:30]}
        ]
    if parcel.declared_cents:
        found["declaredValue"] = {"amount": parcel.declared_cents / 100, "currency": "USD"}
    return found


def _when(text: object) -> datetime:
    try:
        found = datetime.fromisoformat(str(text))
    except ValueError:
        return datetime.now(UTC)
    return found if found.tzinfo else found.replace(tzinfo=UTC)


class FedexShipper:
    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        account_number: str,
        base_url: str = TEST_BASE,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._account = account_number
        self._api = OAuthClient(
            vendor="FedEx",
            base_url=base_url,
            token_path="/oauth/token",
            client_id=client_id,
            client_secret=client_secret,
            style="form",
            transport=transport,
        )

    @property
    def configured(self) -> bool:
        return self._api.configured and bool(self._account)

    def rates(
        self, *, ship_from: ShipAddress, ship_to: ShipAddress, parcels: Sequence[Parcel]
    ) -> Sequence[ShipRate]:
        answer = self._api.request(
            "POST",
            "/rate/v1/rates/quotes",
            what="give rates",
            json={
                "accountNumber": {"value": self._account},
                "requestedShipment": {
                    "shipper": {"address": _address(ship_from)},
                    "recipient": {"address": _address(ship_to)},
                    "pickupType": "DROPOFF_AT_FEDEX_LOCATION",
                    "rateRequestType": ["ACCOUNT"],
                    "requestedPackageLineItems": [_package(p) for p in parcels],
                },
            },
        )
        if answer.status_code != 200:
            raise self._api.refused(answer, "give rates")
        found: list[ShipRate] = []
        for detail in as_list(dig(body_of(answer), "output", "rateReplyDetails")):
            service = str(dig(detail, "serviceType") or "")
            rated = dig(detail, "ratedShipmentDetails", 0)
            if not service or rated is None:
                continue
            transit = str(dig(detail, "operationalDetail", "transitTime") or "")
            found.append(
                ShipRate(
                    NAME,
                    service,
                    cents(dig(rated, "totalNetCharge")),
                    days=_DAYS.get(transit),
                    currency=str(dig(rated, "currency") or "USD"),
                )
            )
        return found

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
        requested: dict[str, Any] = {
            "shipper": _party(ship_from),
            "recipients": [_party(ship_to)],
            "serviceType": service.upper(),
            "packagingType": "YOUR_PACKAGING",
            "pickupType": "DROPOFF_AT_FEDEX_LOCATION",
            "shippingChargesPayment": {
                "paymentType": "SENDER" if not return_label else "RECIPIENT",
                "payor": {"responsibleParty": {"accountNumber": {"value": self._account}}},
            },
            "labelSpecification": {"imageType": "PDF", "labelStockType": "PAPER_4X6"},
            "requestedPackageLineItems": [
                _package(p, "none" if return_label else signature, reference) for p in parcels
            ],
        }
        if return_label:
            requested["shipmentSpecialServices"] = {
                "specialServiceTypes": ["RETURN_SHIPMENT"],
                "returnShipmentDetail": {"returnType": "PRINT_RETURN_LABEL"},
            }
        answer = self._api.request(
            "POST",
            "/ship/v1/shipments",
            what="make the label",
            json={
                "labelResponseOptions": "LABEL",
                "accountNumber": {"value": self._account},
                "requestedShipment": requested,
            },
            headers={"x-customer-transaction-id": idempotency_key[:40]},
        )
        if answer.status_code != 200:
            raise self._api.refused(answer, "make the label")
        shipment = dig(body_of(answer), "output", "transactionShipments", 0)
        piece = dig(shipment, "pieceResponses", 0)
        tracking = str(dig(piece, "trackingNumber") or dig(shipment, "masterTrackingNumber") or "")
        encoded = str(dig(piece, "packageDocuments", 0, "encodedLabel") or "")
        if not tracking or not encoded:
            raise self._api.refused(answer, "make the label")
        charge = dig(
            shipment,
            "completedShipmentDetail",
            "shipmentRating",
            "shipmentRateDetails",
            0,
            "totalNetCharge",
        )
        return ShipLabel(
            carrier=NAME,
            service=str(dig(shipment, "serviceType") or service.upper()),
            tracking_number=tracking,
            label_pdf=base64.b64decode(encoded),
            amount_cents=cents(charge if charge is not None else dig(piece, "netChargeAmount")),
            provider_ref=tracking,
        )

    def track(self, *, carrier: str, tracking_number: str) -> Tracking:
        answer = self._api.request(
            "POST",
            "/track/v1/trackingnumbers",
            what="say where the parcel is",
            json={
                "includeDetailedScans": True,
                "trackingInfo": [{"trackingNumberInfo": {"trackingNumber": tracking_number}}],
            },
        )
        if answer.status_code != 200:
            raise self._api.refused(answer, "say where the parcel is")
        result = dig(body_of(answer), "output", "completeTrackResults", 0, "trackResults", 0)
        if result is None or dig(result, "error", "code"):
            raise LookupError("FedEx has no such parcel")
        events = tuple(
            TrackEvent(
                _when(dig(scan, "date")),
                _STATUS.get(str(dig(scan, "eventType") or ""), "in_transit"),
                str(dig(scan, "eventDescription") or "")[:200],
                ", ".join(
                    str(p)
                    for p in (
                        dig(scan, "scanLocation", "city"),
                        dig(scan, "scanLocation", "stateOrProvinceCode"),
                    )
                    if p
                ),
            )
            for scan in reversed(as_list(dig(result, "scanEvents")))
        )
        status = _STATUS.get(str(dig(result, "latestStatusDetail", "code") or ""), "in_transit")
        delivered = next(
            (
                _when(dig(d, "dateTime"))
                for d in as_list(dig(result, "dateAndTimes"))
                if dig(d, "type") == "ACTUAL_DELIVERY"
            ),
            None,
        )
        return Tracking(
            status=status,
            events=events,
            delivered_at=delivered if status == "delivered" else None,
            signed_by=str(dig(result, "deliveryDetails", "receivedByName") or "")[:80],
        )

    def void(self, *, carrier: str, tracking_number: str) -> bool:
        answer = self._api.request(
            "PUT",
            "/ship/v1/shipments/cancel",
            what="void the label",
            json={
                "accountNumber": {"value": self._account},
                "trackingNumber": tracking_number,
                "deletionControl": "DELETE_ALL_PACKAGES",
            },
        )
        if answer.status_code != 200:
            return False
        return bool(dig(body_of(answer), "output", "cancelledShipment"))
