"""Azure Maps as the map (`Geocoder`), the routing engine (`RoutingProvider`) and the map
picture (`MapPictures`), written from its published REST API. Needs the owner's Azure
Maps account: its key is the secret `platform/azure-maps/key`, sent in the
`subscription-key` header (never in a URL, so it is not written to any log). Without the
key every call raises `NotConnected` ("not set up").

- Geocoding: `GET /geocode?api-version=2023-06-01&query=...&top=1`, a GeoJSON feature
  collection; the first feature's `geometry.coordinates` is `[longitude, latitude]`.
- Drive times: `POST /route/matrix/sync/json?api-version=1.0&travelMode=car&routeType=fastest`
  with `{"origins": {"type": "MultiPoint", "coordinates": [[lon, lat], ...]},
  "destinations": {...}}`; the answer's `matrix[i][j].response.routeSummary
  .travelTimeInSeconds`. The synchronous matrix takes at most 100 cells, so a bigger
  route is asked in blocks of 10 by 10. A cell with no road route is estimated from the
  straight line at 40 km an hour plus a third, so one odd address does not stop a route.

- Map picture: `GET /map/static?api-version=2024-04-01&tilesetId=microsoft.base.road
  &bbox=west,south,east,north&width=..&height=..`, a PNG. Only the box is sent; the
  points are drawn on it in the browser.

An address is a person's: it is sent only when a person asks for drive times, a suggested
order or a suggestion, never logged and never kept. Tested only against
`httpx.MockTransport`; never called in tests.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import Any, cast

import httpx

from connect.integrations.ports import (
    GeoPoint,
    MapBox,
    NoAnswer,
    NotConnected,
    OutsideSystemError,
)

NAME = "azure_maps"
BASE_URL = "https://atlas.microsoft.com"
GEOCODE_VERSION = "2023-06-01"
STATIC_VERSION = "2024-04-01"
MAX_PICTURE = 8192
"""The largest width or height of a picture, in pixels (Azure Maps' own limit)."""
MATRIX_VERSION = "1.0"
BLOCK = 10
"""Origins and destinations a request: 10 by 10 is the synchronous matrix's 100 cells."""
TIMEOUT_SECONDS = 20.0
FALLBACK_KMH = 40.0


def _km(a: GeoPoint, b: GeoPoint) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a.latitude, a.longitude, b.latitude, b.longitude))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(h)))


def estimate_minutes(a: GeoPoint, b: GeoPoint) -> int:
    if a == b:
        return 0
    return max(1, round(_km(a, b) * 4 / 3 / FALLBACK_KMH * 60))


def point_of(answer: object) -> GeoPoint | None:
    """The first feature's point, or None when nothing was found."""
    if not isinstance(answer, dict):
        raise OutsideSystemError("Azure Maps answered in a shape we do not know")
    features = cast(dict[str, Any], answer).get("features")
    if not isinstance(features, list) or not features:
        return None
    first: Any = cast(list[Any], features)[0]
    geometry: Any = cast(dict[str, Any], first).get("geometry") if isinstance(first, dict) else None
    coordinates: Any = (
        cast(dict[str, Any], geometry).get("coordinates") if isinstance(geometry, dict) else None
    )
    if not isinstance(coordinates, list) or len(cast(list[Any], coordinates)) < 2:
        return None
    longitude, latitude = cast(list[Any], coordinates)[:2]
    if not isinstance(longitude, int | float) or not isinstance(latitude, int | float):
        return None
    return GeoPoint(latitude=float(latitude), longitude=float(longitude))


def matrix_body(origins: Sequence[GeoPoint], destinations: Sequence[GeoPoint]) -> dict[str, Any]:
    def multi(points: Sequence[GeoPoint]) -> dict[str, Any]:
        return {"type": "MultiPoint", "coordinates": [[p.longitude, p.latitude] for p in points]}

    return {"origins": multi(origins), "destinations": multi(destinations)}


def minutes_of(
    answer: object, origins: Sequence[GeoPoint], destinations: Sequence[GeoPoint]
) -> list[list[int]]:
    """The block's minutes; a cell with no route is estimated from the straight line."""
    rows: Any = cast(dict[str, Any], answer).get("matrix") if isinstance(answer, dict) else None
    if not isinstance(rows, list) or len(cast(list[Any], rows)) != len(origins):
        raise OutsideSystemError("Azure Maps answered a matrix of the wrong size")
    out: list[list[int]] = []
    for i, row in enumerate(cast(list[Any], rows)):
        cells: list[Any] = cast(list[Any], row) if isinstance(row, list) else []
        line: list[int] = []
        for j, there in enumerate(destinations):
            here = origins[i]
            seconds: Any = None
            cell: Any = cells[j] if j < len(cells) else None
            if isinstance(cell, dict) and cast(dict[str, Any], cell).get("statusCode") == 200:
                response: Any = cast(dict[str, Any], cell).get("response")
                summary: Any = (
                    cast(dict[str, Any], response).get("routeSummary")
                    if isinstance(response, dict)
                    else None
                )
                seconds = (
                    cast(dict[str, Any], summary).get("travelTimeInSeconds")
                    if isinstance(summary, dict)
                    else None
                )
            if here == there:
                line.append(0)
            elif isinstance(seconds, int | float):
                line.append(max(1, round(seconds / 60)))
            else:
                line.append(estimate_minutes(here, there))
        out.append(line)
    return out


class _AzureMaps:
    def __init__(
        self,
        *,
        key: Callable[[], str],
        base_url: str = BASE_URL,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        """`key` reads the secret when a call is made; "" means not set up."""
        self._key = key
        self._base = base_url.rstrip("/")
        self._transport = transport

    def _send(self, method: str, path: str, accept: str, **kwargs: Any) -> httpx.Response:
        key = self._key()
        if not key:
            raise NotConnected("the map provider is not set up (no Azure Maps key)")
        headers = {"subscription-key": key, "Accept": accept}
        try:
            with httpx.Client(transport=self._transport, timeout=TIMEOUT_SECONDS) as client:
                response = client.request(method, f"{self._base}{path}", headers=headers, **kwargs)
        except httpx.TimeoutException as error:
            raise NoAnswer("Azure Maps did not answer in time") from error
        except httpx.HTTPError as error:
            raise OutsideSystemError("Azure Maps could not be reached") from error
        if response.status_code in (401, 403):
            raise NotConnected("Azure Maps refused the key")
        if response.status_code >= 400:
            raise OutsideSystemError(f"Azure Maps answered {response.status_code}")
        return response

    def _call(self, method: str, path: str, **kwargs: Any) -> object:
        response = self._send(method, path, "application/json", **kwargs)
        try:
            return response.json()
        except ValueError as error:
            raise OutsideSystemError("Azure Maps answered with no JSON") from error


class AzureMapsGeocoder(_AzureMaps):
    def locate(self, address: str) -> GeoPoint | None:
        words = " ".join(address.split())
        if not words:
            return None
        answer = self._call(
            "GET",
            "/geocode",
            params={"api-version": GEOCODE_VERSION, "query": words, "top": "1"},
        )
        return point_of(answer)


class AzureMapsRouting(_AzureMaps):
    def drive_minutes(self, points: Sequence[GeoPoint]) -> Sequence[Sequence[int]]:
        n = len(points)
        matrix = [[0] * n for _ in range(n)]
        for oi in range(0, n, BLOCK):
            origins = points[oi : oi + BLOCK]
            for di in range(0, n, BLOCK):
                destinations = points[di : di + BLOCK]
                answer = self._call(
                    "POST",
                    "/route/matrix/sync/json",
                    params={
                        "api-version": MATRIX_VERSION,
                        "travelMode": "car",
                        "routeType": "fastest",
                    },
                    json=matrix_body(origins, destinations),
                )
                block = minutes_of(answer, origins, destinations)
                for i, row in enumerate(block):
                    for j, value in enumerate(row):
                        matrix[oi + i][di + j] = 0 if oi + i == di + j else value
        return matrix


class AzureMapsPictures(_AzureMaps):
    def picture(self, box: MapBox, *, width: int, height: int) -> tuple[bytes, str]:
        if not (0 < width <= MAX_PICTURE and 0 < height <= MAX_PICTURE):
            raise ValueError("a map picture is 1 to 8192 pixels each way")
        response = self._send(
            "GET",
            "/map/static",
            "image/png",
            params={
                "api-version": STATIC_VERSION,
                "tilesetId": "microsoft.base.road",
                "bbox": f"{box.west},{box.south},{box.east},{box.north}",
                "width": str(width),
                "height": str(height),
            },
        )
        kind = response.headers.get("content-type", "").split(";")[0].strip()
        if not kind.startswith("image/"):
            raise OutsideSystemError("Azure Maps answered with no picture")
        return response.content, kind
