"""Local stand-ins for a map provider, a routing engine and a fleet route feed. No vendor,
no network call, no credential: every answer is made up here, so routes can be planned and
ordered on a developer's machine.

The geocoder puts each address at a point worked out from its words, inside a box about
60 km across around a made-up centre, the same point for the same address every time; an
empty address is not found. Drive minutes are the straight-line distance at 40 km an hour
with a detour of a third, at least one minute between two different points. The route
feed sends only the routes a test or a person added with `add_route`.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Sequence
from datetime import date
from threading import Lock

from connect.integrations.ports import FeedRoute, GeoPoint, MapBox

NAME = "fake"
CENTRE = (39.0, -95.0)
"""Somewhere in the middle of the country; no real address is near a fake point."""
SPAN_DEGREES = 0.55
SPEED_KMH = 40.0
DETOUR = 4 / 3


def _number(text: str) -> int:
    return int(hashlib.sha256(text.encode()).hexdigest()[:12], 16)


def _km(a: GeoPoint, b: GeoPoint) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a.latitude, a.longitude, b.latitude, b.longitude))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(h)))


class FakeGeocoder:
    def locate(self, address: str) -> GeoPoint | None:
        words = " ".join(address.lower().split())
        if not words:
            return None
        number = _number(words)
        north = (number % 10_000) / 10_000 - 0.5
        east = ((number // 10_000) % 10_000) / 10_000 - 0.5
        return GeoPoint(
            latitude=round(CENTRE[0] + north * SPAN_DEGREES, 6),
            longitude=round(CENTRE[1] + east * SPAN_DEGREES, 6),
            time_zone="America/Chicago",
        )


class FakeRouting:
    def drive_minutes(self, points: Sequence[GeoPoint]) -> Sequence[Sequence[int]]:
        return [
            [0 if a == b else max(1, round(_km(a, b) * DETOUR / SPEED_KMH * 60)) for b in points]
            for a in points
        ]


class FakePictures:
    """A plain picture of the box: a light grid, no roads or place names."""

    def picture(self, box: MapBox, *, width: int, height: int) -> tuple[bytes, str]:
        lines = "".join(
            f'<line x1="{x}" y1="0" x2="{x}" y2="{height}" stroke="#cfd8dc"/>'
            for x in range(0, width, 50)
        ) + "".join(
            f'<line x1="0" y1="{y}" x2="{width}" y2="{y}" stroke="#cfd8dc"/>'
            for y in range(0, height, 50)
        )
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">'
            f'<rect width="100%" height="100%" fill="#eceff1"/>{lines}</svg>'
        )
        return svg.encode(), "image/svg+xml"


class FakeRouteFeed:
    def __init__(self) -> None:
        self._lock = Lock()
        self._routes: list[FeedRoute] = []

    def add_route(self, route: FeedRoute) -> None:
        with self._lock:
            self._routes.append(route)

    def routes(self, *, day: date) -> Sequence[FeedRoute]:
        with self._lock:
            return tuple(r for r in self._routes if r.day == day)
