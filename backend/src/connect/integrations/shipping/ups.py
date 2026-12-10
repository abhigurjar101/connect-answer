"""UPS through its REST APIs (developer.ups.com). Needs the owner's UPS account: a client id
and secret of an app on the UPS developer portal and the shipper (account) number.

    POST {base}/security/v1/oauth/token          client credentials, Basic auth, form body
    POST {base}/api/rating/v2409/Shop            rates of every service
    POST {base}/api/shipments/v2409/ship         a label (GIF, kept as a one-page PDF)
    DELETE {base}/api/shipments/v2409/void/cancel/{shipment id}
    GET  {base}/api/track/v1/details/{tracking number}

`base` is https://wwwcie.ups.com for UPS's test environment and https://onlinetools.ups.com
for live labels. A signature is the package's delivery confirmation (DCIS type 2, signature
required; 3, adult signature); a return label is `ReturnService` 9 (print a return label),
for which UPS takes no delivery confirmation. Addresses and names are never logged.
"""

from __future__ import annotations

import base64
import uuid
from collections.abc import Mapping, Sequence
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
    image_to_pdf,
    mm_to_inches,
)

NAME = "ups"
TEST_BASE = "https://wwwcie.ups.com"
SERVICES: dict[str, str] = {
    "01": "NEXT_DAY_AIR",
    "02": "2ND_DAY_AIR",
    "03": "GROUND",
    "12": "3_DAY_SELECT",
    "13": "NEXT_DAY_AIR_SAVER",
    "14": "NEXT_DAY_AIR_EARLY",
}
_CODES = {name: code for code, name in SERVICES.items()}
_DCIS: dict[SignatureType, str] = {"required": "2", "adult": "3"}
_STATUS: dict[str, TrackStatus] = {
    "M": "label_created",
    "MV": "label_created",
    "P": "in_transit",
    "I": "in_transit",
    "O": "out_for_delivery",
    "D": "delivered",
    "X": "exception",
    "RS": "returned",
}


def _address(where: ShipAddress) -> dict[str, Any]:
    lines = [where.line1] + ([where.line2] if where.line2 else [])
    return {
        "AddressLine": lines,
        "City": where.city,
        "StateProvinceCode": where.state,
        "PostalCode": where.postal_code,
        "CountryCode": where.country or "US",
    }


def _party(where: ShipAddress, *, number: str = "") -> dict[str, Any]:
    found: dict[str, Any] = {"Name": where.name[:35], "Address": _address(where)}
    if where.phone:
        found["Phone"] = {"Number": where.phone}
    if number:
        found["ShipperNumber"] = number
    return found


def _package(parcel: Parcel, signature: SignatureType = "none") -> dict[str, Any]:
    found: dict[str, Any] = {
        "PackagingType": {"Code": "02"},
        "PackageWeight": {
            "UnitOfMeasurement": {"Code": "LBS"},
            "Weight": f"{grams_to_pounds(parcel.weight_grams):.1f}",
        },
    }
    if parcel.length_mm and parcel.width_mm and parcel.height_mm:
        found["Dimensions"] = {
            "UnitOfMeasurement": {"Code": "IN"},
            "Length": str(mm_to_inches(parcel.length_mm)),
            "Width": str(mm_to_inches(parcel.width_mm)),
            "Height": str(mm_to_inches(parcel.height_mm)),
        }
    options: dict[str, Any] = {}
    if signature in _DCIS:
        options["DeliveryConfirmation"] = {"DCISType": _DCIS[signature]}
    if parcel.declared_cents:
        options["DeclaredValue"] = {
            "CurrencyCode": "USD",
            "MonetaryValue": f"{parcel.declared_cents / 100:.2f}",
        }
    if options:
        found["PackageServiceOptions"] = options
    return found


def _when(date: str, time: str) -> datetime:
    try:
        return datetime.strptime(f"{date}{time or '000000'}", "%Y%m%d%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        return datetime.now(UTC)


class UpsShipper:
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
            vendor="UPS",
            base_url=base_url,
            token_path="/security/v1/oauth/token",
            client_id=client_id,
            client_secret=client_secret,
            style="basic_form",
            transport=transport,
        )

    @property
    def configured(self) -> bool:
        return self._api.configured and bool(self._account)

    def _shipment(
        self, ship_from: ShipAddress, ship_to: ShipAddress, parcels: Sequence[Parcel]
    ) -> dict[str, Any]:
        return {
            "Shipper": _party(ship_from, number=self._account),
            "ShipFrom": _party(ship_from),
            "ShipTo": _party(ship_to),
            "PaymentInformation": {
                "ShipmentCharge": [{"Type": "01", "BillShipper": {"AccountNumber": self._account}}]
            },
            "Package": [_package(p) for p in parcels],
        }

    def rates(
        self, *, ship_from: ShipAddress, ship_to: ShipAddress, parcels: Sequence[Parcel]
    ) -> Sequence[ShipRate]:
        shipment = self._shipment(ship_from, ship_to, parcels)
        shipment["PaymentDetails"] = shipment.pop("PaymentInformation")
        answer = self._api.request(
            "POST",
            "/api/rating/v2409/Shop",
            what="give rates",
            json={"RateRequest": {"Request": {"RequestOption": "Shop"}, "Shipment": shipment}},
            headers={"transId": uuid.uuid4().hex[:32], "transactionSrc": "connect"},
        )
        if answer.status_code != 200:
            raise self._api.refused(answer, "give rates")
        found: list[ShipRate] = []
        for rated in as_list(dig(body_of(answer), "RateResponse", "RatedShipment")):
            code = str(dig(rated, "Service", "Code") or "")
            if code not in SERVICES:
                continue
            days = dig(rated, "GuaranteedDelivery", "BusinessDaysInTransit")
            found.append(
                ShipRate(
                    NAME,
                    SERVICES[code],
                    cents(dig(rated, "TotalCharges", "MonetaryValue")),
                    days=int(days) if str(days or "").isdigit() else None,
                    currency=str(dig(rated, "TotalCharges", "CurrencyCode") or "USD"),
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
        code = _CODES.get(service.upper(), service if service in SERVICES else "")
        if not code:
            raise ValueError(f"UPS has no service {service}")
        shipment = self._shipment(ship_from, ship_to, parcels)
        shipment["Service"] = {"Code": code}
        shipment["Description"] = "Medical equipment"
        shipment["ReferenceNumber"] = {"Value": reference[:35]}
        if return_label:
            # The client pays and the label goes back to the client's location.
            shipment["ReturnService"] = {"Code": "9"}
            shipment["Shipper"] = _party(ship_to, number=self._account)
        else:
            shipment["Package"] = [_package(p, signature) for p in parcels]
        answer = self._api.request(
            "POST",
            "/api/shipments/v2409/ship",
            what="make the label",
            json={
                "ShipmentRequest": {
                    "Request": {
                        "RequestOption": "nonvalidate",
                        "TransactionReference": {"CustomerContext": idempotency_key[:512]},
                    },
                    "Shipment": shipment,
                    "LabelSpecification": {"LabelImageFormat": {"Code": "GIF"}},
                }
            },
            headers={"transId": uuid.uuid4().hex[:32], "transactionSrc": "connect"},
        )
        if answer.status_code != 200:
            raise self._api.refused(answer, "make the label")
        results = dig(body_of(answer), "ShipmentResponse", "ShipmentResults")
        package = dig(results, "PackageResults", 0)
        tracking = str(dig(package, "TrackingNumber") or "")
        image = str(dig(package, "ShippingLabel", "GraphicImage") or "")
        if not tracking or not image:
            raise self._api.refused(answer, "make the label")
        return ShipLabel(
            carrier=NAME,
            service=SERVICES[code],
            tracking_number=tracking,
            label_pdf=image_to_pdf(base64.b64decode(image)),
            amount_cents=cents(dig(results, "ShipmentCharges", "TotalCharges", "MonetaryValue")),
            provider_ref=str(dig(results, "ShipmentIdentificationNumber") or tracking),
        )

    def track(self, *, carrier: str, tracking_number: str) -> Tracking:
        answer = self._api.request(
            "GET",
            f"/api/track/v1/details/{tracking_number}",
            what="say where the parcel is",
            params={"locale": "en_US", "returnSignature": "false"},
            headers={"transId": uuid.uuid4().hex[:32], "transactionSrc": "connect"},
        )
        if answer.status_code == 404:
            raise LookupError("UPS has no such parcel")
        if answer.status_code != 200:
            raise self._api.refused(answer, "say where the parcel is")
        package = dig(body_of(answer), "trackResponse", "shipment", 0, "package", 0)
        if package is None:
            raise LookupError("UPS has no such parcel")
        events: list[TrackEvent] = []
        for activity in reversed(as_list(dig(package, "activity"))):
            kind = str(dig(activity, "status", "type") or "")
            words = str(dig(activity, "status", "description") or "")
            status = _status(kind, words)
            place = ", ".join(
                str(p)
                for p in (
                    dig(activity, "location", "address", "city"),
                    dig(activity, "location", "address", "stateProvince"),
                )
                if p
            )
            events.append(
                TrackEvent(
                    _when(str(dig(activity, "date") or ""), str(dig(activity, "time") or "")),
                    status,
                    words[:200],
                    place,
                )
            )
        current = dig(package, "currentStatus")
        status = (
            _status(str(dig(current, "type") or ""), str(dig(current, "description") or ""))
            if isinstance(current, Mapping)
            else (events[-1].status if events else "label_created")
        )
        delivered = next((e.at for e in reversed(events) if e.status == "delivered"), None)
        return Tracking(
            status=status,
            events=tuple(events),
            delivered_at=delivered if status == "delivered" else None,
            signed_by=str(dig(package, "deliveryInformation", "receivedBy") or "")[:80],
        )

    def void(self, *, carrier: str, tracking_number: str) -> bool:
        answer = self._api.request(
            "DELETE",
            f"/api/shipments/v2409/void/cancel/{tracking_number}",
            what="void the label",
            headers={"transId": uuid.uuid4().hex[:32], "transactionSrc": "connect"},
        )
        if answer.status_code == 200:
            code = dig(body_of(answer), "VoidShipmentResponse", "Response", "ResponseStatus")
            return str(dig(code, "Code") or "1") == "1"
        return False


def _status(kind: str, words: str) -> TrackStatus:
    if kind.upper() == "I" and "OUT FOR DELIVERY" in words.upper():
        return "out_for_delivery"
    return _STATUS.get(kind.upper(), "in_transit")
