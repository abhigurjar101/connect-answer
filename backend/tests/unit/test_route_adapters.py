"""Azure Maps, Omnitracs and Expo push, each against `httpx.MockTransport` only: no request
leaves the machine. The shapes are the ones each adapter documents."""

from __future__ import annotations

import json
from datetime import date
from uuid import UUID

import httpx
import pytest

from connect.integrations.ports import GeoPoint, NoAnswer, NotConnected, PushMessage
from connect.integrations.push.expo import ExpoPush
from connect.integrations.push.fake import FakePush
from connect.integrations.routing.azure_maps import (
    AzureMapsGeocoder,
    AzureMapsRouting,
    estimate_minutes,
)
from connect.integrations.routing.omnitracs import (
    OmnitracsAccount,
    OmnitracsFeed,
    account_of,
    omnitracs_secret_name,
)
from connect.platform.secrets.store import SecretNotFound

KEY = "made-up-maps-key"
TENANT = UUID("11111111-1111-4111-8111-111111111111")


# ---- Azure Maps ------------------------------------------------------------------------------


def test_the_geocoder_sends_the_key_in_a_header_and_reads_the_first_point() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "type": "FeatureCollection",
                "features": [{"geometry": {"type": "Point", "coordinates": [-95.1, 39.2]}}],
            },
        )

    geocoder = AzureMapsGeocoder(key=lambda: KEY, transport=httpx.MockTransport(answer))
    point = geocoder.locate("1  Made Up Road,  Testville")
    assert point == GeoPoint(latitude=39.2, longitude=-95.1)
    assert seen[0].headers["subscription-key"] == KEY
    assert KEY not in str(seen[0].url)
    assert seen[0].url.params["query"] == "1 Made Up Road, Testville"
    assert seen[0].url.path == "/geocode"


def test_the_geocoder_finds_nothing_and_is_not_set_up_without_a_key() -> None:
    nothing = httpx.MockTransport(lambda _r: httpx.Response(200, json={"features": []}))
    assert AzureMapsGeocoder(key=lambda: KEY, transport=nothing).locate("Nowhere") is None
    assert AzureMapsGeocoder(key=lambda: KEY, transport=nothing).locate("  ") is None
    with pytest.raises(NotConnected):
        AzureMapsGeocoder(key=lambda: "", transport=nothing).locate("1 Road")
    refused = httpx.MockTransport(lambda _r: httpx.Response(401, json={}))
    with pytest.raises(NotConnected):
        AzureMapsGeocoder(key=lambda: KEY, transport=refused).locate("1 Road")


def test_the_matrix_is_asked_in_blocks_and_fills_a_missing_cell() -> None:
    points = [GeoPoint(39.0 + i / 100, -95.0) for i in range(12)]
    calls: list[dict[str, object]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        rows = len(body["origins"]["coordinates"])
        cols = len(body["destinations"]["coordinates"])
        matrix = [
            [
                {"statusCode": 400}
                if (r, c) == (0, 1)
                else {"statusCode": 200, "response": {"routeSummary": {"travelTimeInSeconds": 600}}}
                for c in range(cols)
            ]
            for r in range(rows)
        ]
        return httpx.Response(200, json={"matrix": matrix})

    routing = AzureMapsRouting(key=lambda: KEY, transport=httpx.MockTransport(answer))
    minutes = routing.drive_minutes(points)
    assert len(calls) == 4  # 12 points: 10 + 2 origins by 10 + 2 destinations
    assert len(minutes) == 12 and all(len(row) == 12 for row in minutes)
    assert all(minutes[i][i] == 0 for i in range(12))
    assert minutes[0][2] == 10
    assert minutes[0][1] == estimate_minutes(points[0], points[1])


def test_a_slow_map_is_no_answer() -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(NoAnswer):
        AzureMapsGeocoder(key=lambda: KEY, transport=httpx.MockTransport(slow)).locate("1 Road")


# ---- Omnitracs ------------------------------------------------------------------------------


class _Secrets:
    def __init__(self, values: dict[str, str]) -> None:
        self._values = values

    def get(self, name: str) -> str:
        if name not in self._values:
            raise SecretNotFound(name)
        return self._values[name]

    def put(self, name: str, value: str) -> None:
        self._values[name] = value

    def delete(self, name: str) -> None:
        self._values.pop(name, None)


ACCOUNT = OmnitracsAccount(
    base_url="https://omnitracs.example.test",
    client_id="made-up-client",
    client_secret="made-up-secret",
    region="R1",
)


def test_the_client_account_is_read_by_name_and_must_be_whole() -> None:
    name = omnitracs_secret_name(TENANT)
    assert name == f"tenants/{TENANT}/scheduling/omnitracs"
    assert account_of(_Secrets({}), TENANT) is None
    assert account_of(_Secrets({name: "not json"}), TENANT) is None
    assert account_of(_Secrets({name: json.dumps({"client_id": "x"})}), TENANT) is None
    whole = json.dumps(
        {
            "base_url": ACCOUNT.base_url + "/",
            "client_id": ACCOUNT.client_id,
            "client_secret": ACCOUNT.client_secret,
            "region": "R1",
        }
    )
    found = account_of(_Secrets({name: whole}), TENANT)
    assert found == ACCOUNT
    assert "made-up-secret" not in repr(found)


def test_the_feed_signs_in_and_reads_the_day_s_routes() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/oauth2/token":
            return httpx.Response(200, json={"access_token": "made-up-token"})
        return httpx.Response(
            200,
            json={
                "routes": [
                    {
                        "routeId": "R-1",
                        "driverId": "D-7",
                        "stops": [
                            {"sequence": 2, "orderNumber": "SO-2"},
                            {"sequence": 1, "referenceNumber": "SO-1"},
                            {"sequence": 3},
                        ],
                    },
                    {"id": "R-2", "driver": {"id": "D-9"}, "stops": []},
                    {"stops": []},
                ]
            },
        )

    feed = OmnitracsFeed(ACCOUNT, transport=httpx.MockTransport(answer))
    routes = feed.routes(day=date(2026, 12, 7))
    assert [(r.route_ref, r.driver_ref) for r in routes] == [("R-1", "D-7"), ("R-2", "D-9")]
    assert [(s.sequence, s.order_reference) for s in routes[0].stops] == [(2, "SO-2"), (1, "SO-1")]
    assert seen[1].headers["Authorization"] == "Bearer made-up-token"
    assert seen[1].url.params["routeDate"] == "2026-12-07"
    assert seen[1].url.params["regionId"] == "R1"


def test_a_refused_account_is_not_connected() -> None:
    refused = httpx.MockTransport(lambda _r: httpx.Response(401, json={}))
    with pytest.raises(NotConnected):
        OmnitracsFeed(ACCOUNT, transport=refused).routes(day=date(2026, 12, 7))


# ---- Expo push ------------------------------------------------------------------------------


def _message(n: int) -> PushMessage:
    return PushMessage(
        token=f"ExponentPushToken[made-up-{n}]",
        title="Route changed",
        body="Your route for Mon 7 Dec changed. It now has 3 stops.",
        data={"kind": "route"},
    )


async def test_expo_push_sends_in_batches_and_names_a_gone_phone() -> None:
    seen: list[list[dict[str, object]]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        assert request.headers["Authorization"] == "Bearer made-up-expo-token"
        tickets: list[dict[str, object]] = []
        for item in body:
            if item["to"].endswith("[made-up-1]"):
                tickets.append(
                    {
                        "status": "error",
                        "message": "not registered",
                        "details": {"error": "DeviceNotRegistered"},
                    }
                )
            elif item["to"].endswith("[made-up-2]"):
                tickets.append({"status": "error", "message": "too many"})
            else:
                tickets.append({"status": "ok", "id": "ticket-1"})
        return httpx.Response(200, json={"data": tickets})

    push = ExpoPush(
        access_token=lambda: "made-up-expo-token", transport=httpx.MockTransport(answer)
    )
    tickets = await push.send([_message(n) for n in range(150)])
    assert [len(batch) for batch in seen] == [100, 50]
    assert seen[0][0]["title"] == "Route changed" and seen[0][0]["data"] == {"kind": "route"}
    outcomes = [t.outcome for t in tickets]
    assert outcomes[0] == "sent" and outcomes[1] == "gone" and outcomes[2] == "failed"
    assert len(tickets) == 150


async def test_expo_push_is_not_set_up_without_its_token() -> None:
    never = httpx.MockTransport(lambda _r: pytest.fail("no request without a token"))
    with pytest.raises(NotConnected):
        await ExpoPush(access_token=lambda: "", transport=never).send([_message(1)])
    assert await ExpoPush(access_token=lambda: "", transport=never).send([]) == []


async def test_the_fake_push_keeps_what_it_was_asked_to_send() -> None:
    fake = FakePush(gone={"ExponentPushToken[made-up-2]"})
    tickets = await fake.send([_message(1), _message(2)])
    assert [t.outcome for t in tickets] == ["sent", "gone"]
    assert [m.token for m in fake.sent] == ["ExponentPushToken[made-up-1]"]
