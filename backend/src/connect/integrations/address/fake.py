"""A local stand-in for an address check. No vendor, no network call: a handful of made-up
ZIP codes are known, and an address is written the postal way (capitals, the usual
street abbreviations). A street with no house number is not found; a known ZIP code with
another city or state is corrected to the ZIP code's; a line 1 that says "apartment" or
"unit" without a number, or the word "ambiguous", is ambiguous (more is needed). Every
answer says it was simulated. Nothing is remembered."""

from __future__ import annotations

import re

from connect.integrations.ports import (
    AddressCheckResult,
    AddressVerdict,
    CityState,
    PostalAddress,
)

_ZIPS: dict[str, tuple[str, str]] = {
    "10001": ("NEW YORK", "NY"),
    "30301": ("ATLANTA", "GA"),
    "60601": ("CHICAGO", "IL"),
    "75201": ("DALLAS", "TX"),
    "85001": ("PHOENIX", "AZ"),
    "94105": ("SAN FRANCISCO", "CA"),
}
_WORDS = {
    "STREET": "ST",
    "AVENUE": "AVE",
    "ROAD": "RD",
    "DRIVE": "DR",
    "BOULEVARD": "BLVD",
    "LANE": "LN",
    "COURT": "CT",
    "PLACE": "PL",
    "SUITE": "STE",
    "APARTMENT": "APT",
    "NORTH": "N",
    "SOUTH": "S",
    "EAST": "E",
    "WEST": "W",
}
FIELDS = ("line1", "line2", "city", "state", "postal_code")


def _postal(text: str) -> str:
    words = re.sub(r"[.,]", " ", text).upper().split()
    return " ".join(_WORDS.get(word, word) for word in words)


def _zip5(text: str) -> str:
    return re.sub(r"\D", "", text)[:5]


class FakeAddressCheck:
    def city_state(self, *, postal_code: str) -> CityState | None:
        zip5 = _zip5(postal_code)
        found = _ZIPS.get(zip5)
        return CityState(zip5, found[0], found[1]) if found else None

    def check(self, address: PostalAddress) -> AddressCheckResult:
        line1 = _postal(address.line1)
        if not re.match(r"^\d+\s+\S", line1):
            return AddressCheckResult(
                "not_found", notes=("no such street address was found",), simulated=True
            )
        zip5 = _zip5(address.postal_code)
        city, state = _postal(address.city), address.state.strip().upper()
        known = _ZIPS.get(zip5)
        if known is not None:
            city, state = known
        suggestion = PostalAddress(
            line1=line1,
            line2=_postal(address.line2),
            city=city,
            state=state,
            postal_code=zip5 or address.postal_code.strip(),
        )
        changed = tuple(
            field
            for field in FIELDS
            if " ".join(str(getattr(address, field)).upper().split())
            != str(getattr(suggestion, field))
        )
        notes: list[str] = []
        ambiguous = "AMBIGUOUS" in line1 or bool(
            re.search(r"\b(APT|UNIT)$", line1) or suggestion.line2 in ("APT", "STE", "UNIT")
        )
        if ambiguous:
            notes.append("the apartment or suite number is missing")
        if known is None:
            notes.append("the ZIP code could not be confirmed")
        verdict: AddressVerdict = (
            "ambiguous" if ambiguous else "corrected" if changed else "confirmed"
        )
        return AddressCheckResult(
            verdict,
            suggestion=suggestion,
            changed=changed,
            notes=tuple(notes),
            deliverable=None if ambiguous else True,
            simulated=True,
        )
