"""USPS through its v3 REST APIs (developers.usps.com). Needs the owner's USPS account: the
consumer key and secret of an app on the USPS developer portal, and for labels the
client's USPS business account that pays (CRID, MID, manifest MID and the Enterprise
Payment System account number).

    POST {base}/oauth2/v3/token                       client credentials (JSON)
    POST {base}/payments/v3/payment-authorization     who pays; the token goes on each label
    POST {base}/prices/v3/total-rates/search          prices of the mail classes
    POST {base}/labels/v3/label                       a label (PDF)
    POST {base}/labels/v3/return-label                a return label (PDF)
    DELETE {base}/labels/v3/label/{tracking number}   cancel (void) an unused label
    GET  {base}/tracking/v3/tracking/{tracking number}?expand=DETAIL

`base` is https://apis-tem.usps.com for the USPS test environment and https://apis.usps.com
for live labels. A label is asked for as JSON (`Accept: application/vnd.usps.labels+json`)
with the PDF in base64; a multipart answer is read too. A signature is an extra service:
921 (signature confirmation) or 922 (adult signature required): to confirm against the
USPS extra service list when the account arrives. Addresses and names are never logged.
"""

from __future__ import annotations

import base64
import json
import threading
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Any, cast

import httpx

from connect.integrations.ports import (
    NotConnected,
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

NAME = "usps"
TEST_BASE = "https://apis-tem.usps.com"
TOKEN_PATH = "/oauth2/v3/token"
MAIL_CLASSES = ("USPS_GROUND_ADVANTAGE", "PRIORITY_MAIL", "PRIORITY_MAIL_EXPRESS")
_DAYS = {"USPS_GROUND_ADVANTAGE": 5, "PRIORITY_MAIL": 3, "PRIORITY_MAIL_EXPRESS": 2}
_EXTRA: dict[SignatureType, int] = {"required": 921, "adult": 922}
_PAYMENT_LIVES_SECONDS = 3600.0
_STATUS: dict[str, TrackStatus] = {
    "PRE-SHIPMENT": "label_created",
    "ACCEPTED": "in_transit",
    "IN TRANSIT": "in_transit",
    "OUT FOR DELIVERY": "out_for_delivery",
    "DELIVERED": "delivered",
    "ALERT": "exception",
    "DELIVERY ATTEMPT": "exception",
    "AVAILABLE FOR PICKUP": "exception",
    "RETURN TO SENDER": "returned",
    "RETURNED": "returned",
}


def usps_api(
    client_id: str, client_secret: str, base_url: str, transport: httpx.BaseTransport | None
) -> OAuthClient:
    return OAuthClient(
        vendor="USPS",
        base_url=base_url,
        token_path=TOKEN_PATH,
        client_id=client_id,
        client_secret=client_secret,
        style="json",
        transport=transport,
    )


def _zip5(text: str) -> str:
    return "".join(c for c in text if c.isdigit())[:5]


def _address(where: ShipAddress) -> dict[str, Any]:
    found: dict[str, Any] = {
        "firm": where.name[:50],
        "streetAddress": where.line1,
        "city": where.city,
        "state": where.state,
        "ZIPCode": _zip5(where.postal_code),
    }
    if where.line2:
        found["secondaryAddress"] = where.line2
    return found


def _status(text: str) -> TrackStatus:
    words = text.strip().upper()
    for key, status in _STATUS.items():
        if key in words:
            return status
    return "in_transit"


def _when(text: object) -> datetime:
    try:
        found = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return datetime.now(UTC)
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def _label_parts(answer: httpx.Response) -> tuple[Mapping[str, Any], bytes]:
    """The label's metadata and its PDF, from a JSON or a multipart answer."""
    kind = answer.headers.get("content-type", "")
    if "multipart" not in kind:
        body = body_of(answer)
        image = str(body.get("labelImage") or "")
        inside: object = body.get("labelMetadata")
        return (
            cast(Mapping[str, Any], inside) if isinstance(inside, Mapping) else body,
            base64.b64decode(image) if image else b"",
        )
    boundary = kind.split("boundary=", 1)[-1].strip('"; ')
    meta: Mapping[str, Any] = {}
    pdf = b""
    for part in answer.content.split(f"--{boundary}".encode()):
        head, _, data = part.partition(b"\r\n\r\n")
        data = data.rstrip(b"\r\n-")
        if b"application/json" in head:
            try:
                found = json.loads(data)
            except ValueError:
                continue
            if isinstance(found, Mapping):
                meta = cast(Mapping[str, Any], found)
                inner = meta.get("labelMetadata")
                if isinstance(inner, Mapping):
                    meta = cast(Mapping[str, Any], inner)
        elif b"application/pdf" in head:
            pdf = base64.b64decode(data) if b"base64" in head.lower() else data
    return meta, pdf


class UspsShipper:
    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        crid: str,
        mid: str,
        manifest_mid: str,
        account_number: str,
        account_type: str = "EPS",
        base_url: str = TEST_BASE,
        transport: httpx.BaseTransport | None = None,
        today: Any = date.today,
    ) -> None:
        self._api = usps_api(client_id, client_secret, base_url, transport)
        self._payer = {
            "CRID": crid,
            "MID": mid,
            "manifestMID": manifest_mid or mid,
            "accountType": account_type,
            "accountNumber": account_number,
        }
        self._lock = threading.Lock()
        self._payment = ""
        self._payment_until = 0.0
        self._today = today

    @property
    def configured(self) -> bool:
        return self._api.configured and all(
            self._payer[k] for k in ("CRID", "MID", "accountNumber")
        )

    def _payment_token(self) -> str:
        if not self.configured:
            raise NotConnected("USPS labels are not set up")
        with self._lock:
            if self._payment and time.monotonic() < self._payment_until:
                return self._payment
            answer = self._api.request(
                "POST",
                "/payments/v3/payment-authorization",
                what="authorize payment",
                json={
                    "roles": [
                        {"roleName": "PAYER", **self._payer},
                        {"roleName": "LABEL_OWNER", **self._payer},
                    ]
                },
            )
            if answer.status_code not in (200, 201):
                raise self._api.refused(answer, "authorize payment")
            token = str(body_of(answer).get("paymentAuthorizationToken") or "")
            if not token:
                raise self._api.refused(answer, "authorize payment")
            self._payment = token
            self._payment_until = time.monotonic() + _PAYMENT_LIVES_SECONDS
            return token

    def _package(
        self, parcels: Sequence[Parcel], mail_class: str, signature: SignatureType
    ) -> dict[str, Any]:
        parcel = parcels[0]
        found: dict[str, Any] = {
            "mailClass": mail_class,
            "rateIndicator": "SP",
            "weightUOM": "lb",
            "weight": grams_to_pounds(sum(p.weight_grams for p in parcels)),
            "dimensionsUOM": "in",
            "length": mm_to_inches(parcel.length_mm) or 1,
            "width": mm_to_inches(parcel.width_mm) or 1,
            "height": mm_to_inches(parcel.height_mm) or 1,
            "processingCategory": "MACHINABLE",
            "mailingDate": self._today().isoformat(),
            "destinationEntryFacilityType": "NONE",
        }
        if signature in _EXTRA:
            found["extraServices"] = [_EXTRA[signature]]
        # A declared value is not sent: USPS covers value through its insurance extra
        # service, bought on its own, so a parcel keeps USPS's included coverage.
        return found

    def rates(
        self, *, ship_from: ShipAddress, ship_to: ShipAddress, parcels: Sequence[Parcel]
    ) -> Sequence[ShipRate]:
        if not self._api.configured:
            raise NotConnected("USPS is not set up")
        parcel = parcels[0]
        answer = self._api.request(
            "POST",
            "/prices/v3/total-rates/search",
            what="give rates",
            json={
                "originZIPCode": _zip5(ship_from.postal_code),
                "destinationZIPCode": _zip5(ship_to.postal_code),
                "weight": grams_to_pounds(sum(p.weight_grams for p in parcels)),
                "length": mm_to_inches(parcel.length_mm) or 1,
                "width": mm_to_inches(parcel.width_mm) or 1,
                "height": mm_to_inches(parcel.height_mm) or 1,
                "mailClasses": list(MAIL_CLASSES),
                "priceType": "COMMERCIAL",
                "mailingDate": self._today().isoformat(),
                "accountType": self._payer["accountType"],
                "accountNumber": self._payer["accountNumber"],
            },
        )
        if answer.status_code != 200:
            raise self._api.refused(answer, "give rates")
        cheapest: dict[str, int] = {}
        for option in as_list(body_of(answer).get("rateOptions")):
            for rate in as_list(dig(option, "rates")):
                mail_class = str(dig(rate, "mailClass") or "")
                if mail_class not in MAIL_CLASSES:
                    continue
                price = cents(dig(option, "totalPrice") or dig(rate, "price"))
                if price and (mail_class not in cheapest or price < cheapest[mail_class]):
                    cheapest[mail_class] = price
        return [
            ShipRate(NAME, mail_class, price, days=_DAYS.get(mail_class))
            for mail_class, price in cheapest.items()
        ]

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
        mail_class = service.upper()
        if mail_class not in MAIL_CLASSES:
            raise ValueError(f"USPS has no mail class {service}")
        payment = self._payment_token()
        package = self._package(parcels, mail_class, "none" if return_label else signature)
        package["customerReference"] = [{"referenceNumber": reference[:30]}]
        path = "/labels/v3/return-label" if return_label else "/labels/v3/label"
        answer = self._api.request(
            "POST",
            path,
            what="make the label",
            json={
                "imageInfo": {
                    "imageType": "PDF",
                    "labelType": "4X6LABEL",
                    "receiptOption": "NONE",
                },
                "toAddress": _address(ship_to),
                "fromAddress": _address(ship_from),
                "packageDescription": package,
            },
            headers={
                "X-Payment-Authorization-Token": payment,
                "Accept": "application/vnd.usps.labels+json",
                "X-Idempotency-Key": idempotency_key[:64],
            },
        )
        if answer.status_code not in (200, 201):
            raise self._api.refused(answer, "make the label")
        meta, pdf = _label_parts(answer)
        tracking = str(meta.get("trackingNumber") or "")
        if not tracking or not pdf:
            raise self._api.refused(answer, "make the label")
        return ShipLabel(
            carrier=NAME,
            service=mail_class,
            tracking_number=tracking,
            label_pdf=pdf,
            amount_cents=cents(meta.get("postage") or meta.get("totalPrice")),
            provider_ref=str(meta.get("SKU") or tracking),
        )

    def track(self, *, carrier: str, tracking_number: str) -> Tracking:
        answer = self._api.request(
            "GET",
            f"/tracking/v3/tracking/{tracking_number}",
            what="say where the parcel is",
            params={"expand": "DETAIL"},
        )
        if answer.status_code == 404:
            raise LookupError("USPS has no such parcel")
        if answer.status_code != 200:
            raise self._api.refused(answer, "say where the parcel is")
        body = body_of(answer)
        events = tuple(
            TrackEvent(
                _when(dig(event, "eventTimestamp")),
                _status(str(dig(event, "eventType") or "")),
                str(dig(event, "eventType") or "")[:200],
                ", ".join(str(p) for p in (dig(event, "eventCity"), dig(event, "eventState")) if p),
            )
            for event in reversed(as_list(body.get("trackingEvents")))
        )
        status = _status(str(body.get("statusCategory") or body.get("status") or ""))
        delivered = next((e.at for e in reversed(events) if e.status == "delivered"), None)
        return Tracking(
            status=status,
            events=events,
            delivered_at=(delivered or datetime.now(UTC)) if status == "delivered" else None,
            signed_by="",
        )

    def void(self, *, carrier: str, tracking_number: str) -> bool:
        answer = self._api.request(
            "DELETE",
            f"/labels/v3/label/{tracking_number}",
            what="void the label",
            headers={"X-Payment-Authorization-Token": self._payment_token()},
        )
        return answer.status_code in (200, 204)
