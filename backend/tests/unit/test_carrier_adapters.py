"""The real carrier, fulfilment and address adapters against made-up answers in an
`httpx.MockTransport`: nothing leaves the machine. UPS, FedEx and USPS labels, rates,
tracking and voiding; the router choosing by carrier; VGM's submit, status and cancel
(with a refusal); the USPS address check. Every person and address is invented."""

from __future__ import annotations

import base64
import json
from collections.abc import Callable
from datetime import date
from io import BytesIO

import httpx
import pytest
from PIL import Image

from connect.integrations.address.usps import UspsAddressCheck
from connect.integrations.fulfilment.vgm import VgmFulfilment
from connect.integrations.ports import (
    FulfilmentLine,
    FulfilmentOrder,
    NotConnected,
    OutsideSystemError,
    Parcel,
    PostalAddress,
    ShipAddress,
    ShipRate,
)
from connect.integrations.shipping.fake import FakeShipper
from connect.integrations.shipping.fedex import FedexShipper
from connect.integrations.shipping.router import CarrierRouter
from connect.integrations.shipping.ups import UpsShipper
from connect.integrations.shipping.usps import UspsShipper

FROM = ShipAddress("Example Medical", "9 Depot Road", "Springfield", "IL", "62702", phone="5550100")
TO = ShipAddress("Testa Sampleton", "1 Fixture Lane", "Springfield", "IL", "62701")
BOX = (Parcel(1361, 300, 200, 100),)
PDF = b"%PDF-1.4 made up"

Handler = Callable[[httpx.Request], httpx.Response]


class Calls:
    def __init__(self, handler: Handler) -> None:
        self.requests: list[httpx.Request] = []
        self._handler = handler

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path.endswith(("/oauth/token", "/oauth2/v3/token")):
            return httpx.Response(200, json={"access_token": "t-1", "expires_in": 3600})
        return self._handler(request)

    def paths(self) -> list[str]:
        return [r.url.path for r in self.requests]

    def body(self, index: int = -1) -> dict[str, object]:
        return json.loads(self.requests[index].content or b"{}")


def _gif() -> str:
    out = BytesIO()
    Image.new("RGB", (8, 8), "white").save(out, "GIF")
    return base64.b64encode(out.getvalue()).decode()


def _ups(handler: Handler) -> tuple[UpsShipper, Calls]:
    calls = Calls(handler)
    return (
        UpsShipper(
            client_id="id",
            client_secret="secret",
            account_number="A1B2C3",
            transport=httpx.MockTransport(calls),
        ),
        calls,
    )


def test_ups_rates_labels_tracking_and_void() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/Shop"):
            return httpx.Response(
                200,
                json={
                    "RateResponse": {
                        "RatedShipment": [
                            {
                                "Service": {"Code": "03"},
                                "TotalCharges": {"MonetaryValue": "12.34", "CurrencyCode": "USD"},
                                "GuaranteedDelivery": {"BusinessDaysInTransit": "3"},
                            },
                            {"Service": {"Code": "99"}, "TotalCharges": {"MonetaryValue": "1"}},
                        ]
                    }
                },
            )
        if path.endswith("/ship"):
            return httpx.Response(
                200,
                json={
                    "ShipmentResponse": {
                        "ShipmentResults": {
                            "ShipmentIdentificationNumber": "1ZSHIP",
                            "ShipmentCharges": {"TotalCharges": {"MonetaryValue": "15.00"}},
                            "PackageResults": {
                                "TrackingNumber": "1Z999",
                                "ShippingLabel": {"GraphicImage": _gif()},
                            },
                        }
                    }
                },
            )
        if "/track/" in path:
            return httpx.Response(
                200,
                json={
                    "trackResponse": {
                        "shipment": [
                            {
                                "package": [
                                    {
                                        "currentStatus": {"type": "D", "description": "DELIVERED"},
                                        "deliveryInformation": {"receivedBy": "FRONT DESK"},
                                        "activity": [
                                            {
                                                "status": {"type": "D", "description": "DELIVERED"},
                                                "date": "20261202",
                                                "time": "101500",
                                            },
                                            {
                                                "status": {
                                                    "type": "I",
                                                    "description": "Out For Delivery Today",
                                                },
                                                "date": "20261202",
                                                "time": "070000",
                                            },
                                        ],
                                    }
                                ]
                            }
                        ]
                    }
                },
            )
        if "/void/" in path:
            if path.endswith("1ZSCANNED"):
                return httpx.Response(400, json={"response": {"errors": [{"message": "scanned"}]}})
            return httpx.Response(
                200, json={"VoidShipmentResponse": {"Response": {"ResponseStatus": {"Code": "1"}}}}
            )
        return httpx.Response(404)

    ups, calls = _ups(handler)
    assert ups.configured
    rates = ups.rates(ship_from=FROM, ship_to=TO, parcels=BOX)
    assert rates == [ShipRate("ups", "GROUND", 1234, days=3)]
    label = ups.create_label(
        ship_from=FROM,
        ship_to=TO,
        parcels=BOX,
        carrier="ups",
        service="GROUND",
        reference="SO-1001",
        idempotency_key="shipment:1",
        signature="adult",
    )
    assert label.tracking_number == "1Z999" and label.amount_cents == 1500
    assert label.label_pdf.startswith(b"%PDF")
    sent = calls.body()
    package = sent["ShipmentRequest"]["Shipment"]["Package"][0]  # type: ignore[index]
    assert package["PackageServiceOptions"]["DeliveryConfirmation"]["DCISType"] == "3"
    assert calls.requests[0].headers["Authorization"].startswith("Basic ")
    ups.create_label(
        ship_from=TO,
        ship_to=FROM,
        parcels=BOX,
        carrier="ups",
        service="GROUND",
        reference="SO-1001",
        idempotency_key="shipment:2",
        return_label=True,
    )
    shipment = calls.body()["ShipmentRequest"]["Shipment"]  # type: ignore[index]
    assert shipment["ReturnService"] == {"Code": "9"}
    assert shipment["Shipper"]["Name"] == FROM.name
    tracking = ups.track(carrier="ups", tracking_number="1Z999")
    assert tracking.status == "delivered" and tracking.signed_by == "FRONT DESK"
    assert [e.status for e in tracking.events] == ["out_for_delivery", "delivered"]
    assert ups.void(carrier="ups", tracking_number="1Z999")
    assert not ups.void(carrier="ups", tracking_number="1ZSCANNED")
    assert calls.paths().count("/security/v1/oauth/token") == 1


def test_ups_not_set_up_and_refusals() -> None:
    ups = UpsShipper(client_id="", client_secret="", account_number="")
    assert not ups.configured
    with pytest.raises(NotConnected):
        ups.rates(ship_from=FROM, ship_to=TO, parcels=BOX)
    refusing, _calls = _ups(
        lambda r: httpx.Response(
            400, json={"response": {"errors": [{"code": "111", "message": "Invalid ZIP"}]}}
        )
    )
    with pytest.raises(OutsideSystemError, match="Invalid ZIP"):
        refusing.rates(ship_from=FROM, ship_to=TO, parcels=BOX)


def test_fedex_rates_labels_tracking_and_cancel() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/rates/quotes"):
            return httpx.Response(
                200,
                json={
                    "output": {
                        "rateReplyDetails": [
                            {
                                "serviceType": "FEDEX_GROUND",
                                "ratedShipmentDetails": [
                                    {"totalNetCharge": 10.5, "currency": "USD"}
                                ],
                                "operationalDetail": {"transitTime": "THREE_DAYS"},
                            }
                        ]
                    }
                },
            )
        if path.endswith("/ship/v1/shipments"):
            return httpx.Response(
                200,
                json={
                    "output": {
                        "transactionShipments": [
                            {
                                "serviceType": "FEDEX_GROUND",
                                "pieceResponses": [
                                    {
                                        "trackingNumber": "7946",
                                        "netChargeAmount": 11.0,
                                        "packageDocuments": [
                                            {"encodedLabel": base64.b64encode(PDF).decode()}
                                        ],
                                    }
                                ],
                            }
                        ]
                    }
                },
            )
        if path.endswith("/trackingnumbers"):
            return httpx.Response(
                200,
                json={
                    "output": {
                        "completeTrackResults": [
                            {
                                "trackResults": [
                                    {
                                        "latestStatusDetail": {"code": "OD"},
                                        "scanEvents": [
                                            {
                                                "date": "2026-12-02T08:00:00-06:00",
                                                "eventType": "OD",
                                            },
                                            {
                                                "date": "2026-12-01T18:00:00-06:00",
                                                "eventType": "PU",
                                            },
                                        ],
                                    }
                                ]
                            }
                        ]
                    }
                },
            )
        if path.endswith("/cancel"):
            return httpx.Response(200, json={"output": {"cancelledShipment": True}})
        return httpx.Response(404)

    calls = Calls(handler)
    fedex = FedexShipper(
        client_id="id",
        client_secret="secret",
        account_number="740561073",
        transport=httpx.MockTransport(calls),
    )
    assert fedex.rates(ship_from=FROM, ship_to=TO, parcels=BOX) == [
        ShipRate("fedex", "FEDEX_GROUND", 1050, days=3)
    ]
    label = fedex.create_label(
        ship_from=FROM,
        ship_to=TO,
        parcels=BOX,
        carrier="fedex",
        service="FEDEX_GROUND",
        reference="SO-1",
        idempotency_key="k",
        signature="required",
    )
    assert label.label_pdf == PDF and label.amount_cents == 1100
    item = calls.body()["requestedShipment"]["requestedPackageLineItems"][0]  # type: ignore[index]
    assert item["packageSpecialServices"]["signatureOptionType"] == "DIRECT"
    fedex.create_label(
        ship_from=TO,
        ship_to=FROM,
        parcels=BOX,
        carrier="fedex",
        service="FEDEX_GROUND",
        reference="SO-1",
        idempotency_key="k2",
        return_label=True,
    )
    special = calls.body()["requestedShipment"]["shipmentSpecialServices"]  # type: ignore[index]
    assert special["returnShipmentDetail"]["returnType"] == "PRINT_RETURN_LABEL"
    tracking = fedex.track(carrier="fedex", tracking_number="7946")
    assert tracking.status == "out_for_delivery"
    assert [e.status for e in tracking.events] == ["in_transit", "out_for_delivery"]
    assert fedex.void(carrier="fedex", tracking_number="7946")


def test_usps_labels_rates_tracking_and_void() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/payment-authorization"):
            return httpx.Response(200, json={"paymentAuthorizationToken": "pay-1"})
        if path.endswith("/total-rates/search"):
            return httpx.Response(
                200,
                json={
                    "rateOptions": [
                        {"totalPrice": 9.1, "rates": [{"mailClass": "USPS_GROUND_ADVANTAGE"}]},
                        {"totalPrice": 8.4, "rates": [{"mailClass": "USPS_GROUND_ADVANTAGE"}]},
                        {"totalPrice": 12.0, "rates": [{"mailClass": "PRIORITY_MAIL"}]},
                    ]
                },
            )
        if path.endswith(("/labels/v3/label", "/labels/v3/return-label")):
            assert request.headers["X-Payment-Authorization-Token"] == "pay-1"
            return httpx.Response(
                200,
                json={
                    "labelMetadata": {"trackingNumber": "9400", "postage": 8.4},
                    "labelImage": base64.b64encode(PDF).decode(),
                },
            )
        if "/tracking/v3/tracking/" in path:
            return httpx.Response(
                200,
                json={
                    "statusCategory": "Delivered",
                    "trackingEvents": [
                        {
                            "eventType": "Delivered, In/At Mailbox",
                            "eventTimestamp": "2026-12-02T10:00:00Z",
                        },
                        {
                            "eventType": "Accepted at USPS Origin Facility",
                            "eventTimestamp": "2026-12-01T10:00:00Z",
                        },
                    ],
                },
            )
        if request.method == "DELETE":
            return httpx.Response(200, json={})
        return httpx.Response(404)

    calls = Calls(handler)
    usps = UspsShipper(
        client_id="id",
        client_secret="secret",
        crid="1",
        mid="2",
        manifest_mid="",
        account_number="3",
        transport=httpx.MockTransport(calls),
        today=lambda: date(2026, 12, 3),
    )
    rates = usps.rates(ship_from=FROM, ship_to=TO, parcels=BOX)
    assert {(r.service, r.amount_cents) for r in rates} == {
        ("USPS_GROUND_ADVANTAGE", 840),
        ("PRIORITY_MAIL", 1200),
    }
    label = usps.create_label(
        ship_from=FROM,
        ship_to=TO,
        parcels=BOX,
        carrier="usps",
        service="usps_ground_advantage",
        reference="SO-2",
        idempotency_key="k",
        signature="adult",
    )
    assert (label.tracking_number, label.amount_cents, label.label_pdf) == ("9400", 840, PDF)
    assert calls.body()["packageDescription"]["extraServices"] == [922]  # type: ignore[index]
    usps.create_label(
        ship_from=TO,
        ship_to=FROM,
        parcels=BOX,
        carrier="usps",
        service="PRIORITY_MAIL",
        reference="SO-2",
        idempotency_key="k2",
        return_label=True,
    )
    assert calls.paths()[-1] == "/labels/v3/return-label"
    assert calls.paths().count("/payments/v3/payment-authorization") == 1
    tracking = usps.track(carrier="usps", tracking_number="9400")
    assert tracking.status == "delivered" and tracking.delivered_at is not None
    assert usps.void(carrier="usps", tracking_number="9400")
    with pytest.raises(ValueError):
        usps.create_label(
            ship_from=FROM,
            ship_to=TO,
            parcels=BOX,
            carrier="usps",
            service="MEDIA_MAIL",
            reference="x",
            idempotency_key="k3",
        )


def test_the_router_chooses_by_carrier_and_puts_rates_together() -> None:
    class Failing(FakeShipper):
        def rates(self, **_: object) -> list[ShipRate]:  # type: ignore[override]
            raise OutsideSystemError("down")

    router = CarrierRouter({"Fake": FakeShipper(), "ups": Failing()})
    assert router.carriers == ("fake", "ups")
    rates = router.rates(ship_from=FROM, ship_to=TO, parcels=BOX)
    assert [r.carrier for r in rates] == ["fake", "fake"]
    label = router.create_label(
        ship_from=FROM,
        ship_to=TO,
        parcels=BOX,
        carrier="FAKE",
        service="ground",
        reference="x",
        idempotency_key="k",
    )
    assert router.track(carrier="fake", tracking_number=label.tracking_number).status
    with pytest.raises(NotConnected, match="fedex is not set up"):
        router.void(carrier="fedex", tracking_number="1")
    with pytest.raises(OutsideSystemError):
        CarrierRouter({"ups": Failing()}).rates(ship_from=FROM, ship_to=TO, parcels=BOX)
    with pytest.raises(NotConnected):
        CarrierRouter({}).rates(ship_from=FROM, ship_to=TO, parcels=BOX)


def _vgm(handler: Handler) -> tuple[VgmFulfilment, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    return (
        VgmFulfilment(
            base_url="https://vgm.example.test/api",
            api_key="key",
            account="ACC1",
            transport=httpx.MockTransport(record),
        ),
        seen,
    )


ORDER = FulfilmentOrder("SO-77", TO, (FulfilmentLine("A7030", 2),))


def test_vgm_submit_status_and_cancel() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path.endswith("/orders"):
            return httpx.Response(201, json={"orderId": "V-1", "status": "Received"})
        if path.endswith("/V-1"):
            return httpx.Response(
                200,
                json={"orderId": "V-1", "status": "backordered", "message": "Out of A7030"},
            )
        if path.endswith("/V-1/cancel"):
            return httpx.Response(200, json={"orderId": "V-1", "status": "canceled"})
        if path.endswith("/V-2/cancel"):
            return httpx.Response(
                409, json={"orderId": "V-2", "status": "shipped", "message": "Already shipped"}
            )
        return httpx.Response(404)

    vgm, seen = _vgm(handler)
    taken = vgm.submit(ORDER, idempotency_key="shipment:1")
    assert (taken.state, taken.partner_ref) == ("accepted", "V-1")
    sent = json.loads(seen[0].content)
    assert sent["lines"] == [{"sku": "A7030", "quantity": 2, "description": ""}]
    assert set(sent) == {"account", "reference", "shipTo", "lines"}
    assert seen[0].headers["Idempotency-Key"] == "shipment:1"
    assert seen[0].headers["Authorization"] == "Bearer key"
    status = vgm.status(partner_ref="V-1")
    assert (status.state, status.detail) == ("backordered", "Out of A7030")
    assert vgm.cancel(partner_ref="V-1", reason="Asked to wait").state == "cancelled"
    refused = vgm.cancel(partner_ref="V-2", reason="Asked to wait")
    assert (refused.state, refused.detail) == ("shipped", "Already shipped")
    with pytest.raises(LookupError):
        vgm.status(partner_ref="V-404")


def test_vgm_refusals_and_not_set_up() -> None:
    vgm, _seen = _vgm(lambda r: httpx.Response(422, json={"message": "Unknown SKU"}))
    rejected = vgm.submit(ORDER, idempotency_key="k")
    assert (rejected.state, rejected.detail) == ("rejected", "Unknown SKU")
    with pytest.raises(NotConnected):
        VgmFulfilment(base_url="", api_key="", account="").submit(ORDER, idempotency_key="k")
    locked, _seen = _vgm(lambda r: httpx.Response(401))
    with pytest.raises(NotConnected):
        locked.status(partner_ref="V-1")


def _address(handler: Handler) -> UspsAddressCheck:
    return UspsAddressCheck(
        client_id="id", client_secret="secret", transport=httpx.MockTransport(Calls(handler))
    )


def test_usps_address_check_suggests_and_never_changes() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        if request.url.path.endswith("/city-state"):
            if params["ZIPCode"] == "62701":
                return httpx.Response(
                    200, json={"city": "SPRINGFIELD", "state": "IL", "ZIPCode": "62701"}
                )
            return httpx.Response(404, json={"error": {"message": "not found"}})
        street = params["streetAddress"]
        if street.startswith("404"):
            return httpx.Response(404, json={"error": {"message": "Address Not Found."}})
        dpv = "D" if "Apartment" in street else ("N" if street.startswith("0") else "Y")
        return httpx.Response(
            200,
            json={
                "address": {
                    "streetAddress": "1 FIXTURE LN",
                    "city": "SPRINGFIELD",
                    "state": "IL",
                    "ZIPCode": "62701",
                    "ZIPPlus4": "1234",
                },
                "additionalInfo": {"DPVConfirmation": dpv},
                "corrections": [],
                "matches": [{"code": "31", "text": "Single Response - exact match"}],
            },
        )

    check = _address(handler)
    found = check.city_state(postal_code="62701")
    assert found is not None and found.city == "SPRINGFIELD"
    assert check.city_state(postal_code="00000") is None
    corrected = check.check(PostalAddress("1 Fixture Lane", "Springfield", "IL", "62701"))
    assert corrected.verdict == "corrected"
    assert set(corrected.changed) == {"line1", "postal_code"}
    assert corrected.suggestion is not None
    assert corrected.suggestion.postal_code == "62701-1234"
    same = check.check(PostalAddress("1 FIXTURE LN", "springfield", "il", "62701-1234"))
    assert same.verdict == "confirmed" and same.changed == ()
    apartment = check.check(PostalAddress("1 Fixture Lane Apartment", "Springfield", "IL", "62701"))
    assert "the apartment or suite number is missing" in apartment.notes
    assert (
        check.check(PostalAddress("0 Nowhere", "Springfield", "IL", "62701")).verdict == "not_found"
    )
    assert (
        check.check(PostalAddress("404 Gone St", "Springfield", "IL", "62701")).verdict
        == "not_found"
    )
    with pytest.raises(NotConnected):
        UspsAddressCheck(client_id="", client_secret="").city_state(postal_code="62701")
