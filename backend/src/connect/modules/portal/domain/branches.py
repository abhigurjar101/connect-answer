"""The organization's offices, nearest first, for a patient choosing where to be seen. Only
a ZIP code is ever located, never a patient's street address."""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace

from connect.platform.common.errors import ValidationError

_ZIP = re.compile(r"^\d{5}$")
EARTH_KM = 6371.0
KM_PER_MILE = 1.609344


@dataclass(frozen=True, slots=True)
class Office:
    name: str
    line1: str
    line2: str
    city: str
    state: str
    zip: str
    phone: str
    latitude: float | None = None
    longitude: float | None = None
    miles: float | None = None
    """How far, as the crow flies, from the ZIP code asked about; None when unknown."""


def clean_zip(value: str) -> str:
    text = value.strip()[:5]
    if not _ZIP.match(text):
        raise ValidationError("enter a 5-digit ZIP code")
    return text


def miles_between(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Great-circle distance in miles."""
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * EARTH_KM * math.asin(math.sqrt(h)) / KM_PER_MILE


def nearest(
    offices: Sequence[Office], here: tuple[float, float] | None, zip_code: str
) -> list[Office]:
    """Offices with a known place by distance; the others after them, those sharing more
    of the ZIP code first, then by name."""
    measured: list[Office] = []
    rest: list[Office] = []
    for office in offices:
        if here is not None and office.latitude is not None and office.longitude is not None:
            far = miles_between(here, (office.latitude, office.longitude))
            measured.append(replace(office, miles=round(far, 1)))
        else:
            rest.append(office)
    measured.sort(key=lambda o: (o.miles or 0.0, o.name))

    def shared(office: Office) -> int:
        count = 0
        for mine, theirs in zip(zip_code, office.zip[:5], strict=False):
            if mine != theirs:
                break
            count += 1
        return count

    rest.sort(key=lambda o: (-shared(o), o.name))
    return measured + rest
