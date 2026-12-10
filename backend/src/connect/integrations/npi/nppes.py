"""The public NPI registry (NPPES) API.

    GET {url}?version=2.1&number=<npi>
    GET {url}?version=2.1&last_name=<name>&state=<code>&enumeration_type=NPI-1&limit=50

The answer is `{"result_count": n, "results": [{"number", "enumeration_type",
"basic": {"first_name", "last_name", "organization_name", "status"}}]}`. `enumeration_type`
is `NPI-1` for a person and `NPI-2` for an organization; `status` `A` is active. A search
answer also lists `addresses` (`address_purpose` `LOCATION` is the practice location) and
`taxonomies` (one is `primary`). Only an NPI, or what a person typed in the directory's
search, is sent: never anything about a patient. Off until the URL setting is set.
"""

from __future__ import annotations

from typing import Any, cast

import httpx

from connect.integrations.ports import (
    NotConnected,
    NpiListing,
    NpiRecord,
    NpiSearchQuery,
    OutsideSystemError,
)

DEFAULT_NPPES_URL = "https://npiregistry.cms.hhs.gov/api/"
TIMEOUT_SECONDS = 15.0


def record_of(npi: str, body: object) -> NpiRecord:
    """The registry's answer for one NPI. Not found when it lists no result."""
    if not isinstance(body, dict):
        raise OutsideSystemError("The NPI registry answered in a way we cannot read.")
    answer = cast(dict[str, Any], body)
    if answer.get("Errors"):
        raise OutsideSystemError("The NPI registry refused the question.")
    results = answer.get("results")
    if not isinstance(results, list) or not results:
        return NpiRecord(npi, False)
    first = cast(list[Any], results)[0]
    if not isinstance(first, dict):
        return NpiRecord(npi, False)
    row = cast(dict[str, Any], first)
    raw_basic = row.get("basic")
    basic = cast(dict[str, Any], raw_basic) if isinstance(raw_basic, dict) else {}
    return NpiRecord(
        npi=str(row.get("number") or npi),
        found=True,
        active=str(basic.get("status") or "A").upper() == "A",
        individual=str(row.get("enumeration_type") or "NPI-1") == "NPI-1",
        first_name=str(basic.get("first_name") or "").title(),
        last_name=str(basic.get("last_name") or "").title(),
        organization=str(basic.get("organization_name") or ""),
    )


def _digits(value: object) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def _dicts(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [cast(dict[str, Any], item) for item in cast(list[Any], value) if isinstance(item, dict)]


def listing_of(row: dict[str, Any]) -> NpiListing | None:
    """One result of a search, or None when it has no NPI."""
    number = _digits(row.get("number"))
    if len(number) != 10:
        return None
    raw_basic = row.get("basic")
    basic = cast(dict[str, Any], raw_basic) if isinstance(raw_basic, dict) else {}
    addresses = _dicts(row.get("addresses"))
    where = next(
        (a for a in addresses if str(a.get("address_purpose") or "").upper() == "LOCATION"),
        addresses[0] if addresses else {},
    )
    taxonomies = _dicts(row.get("taxonomies"))
    primary = next((t for t in taxonomies if t.get("primary") is True), None)
    primary = primary or (taxonomies[0] if taxonomies else {})
    return NpiListing(
        npi=number,
        individual=str(row.get("enumeration_type") or "NPI-1") == "NPI-1",
        active=str(basic.get("status") or "A").upper() == "A",
        first_name=str(basic.get("first_name") or "").title(),
        last_name=str(basic.get("last_name") or "").title(),
        credential=str(basic.get("credential") or "").replace(".", "").upper(),
        organization=str(basic.get("organization_name") or ""),
        line1=str(where.get("address_1") or "").title(),
        line2=str(where.get("address_2") or "").title(),
        city=str(where.get("city") or "").title(),
        state=str(where.get("state") or "").upper(),
        postal_code=_digits(where.get("postal_code")),
        phone=_digits(where.get("telephone_number")),
        fax=_digits(where.get("fax_number")),
        taxonomy=str(primary.get("desc") or ""),
    )


def listings_of(body: object) -> list[NpiListing]:
    """Every result of a search answer. An answer with errors is refused, with the
    registry's own words (it says, for example, that a search needs more than a state)."""
    if not isinstance(body, dict):
        raise OutsideSystemError("The NPI registry answered in a way we cannot read.")
    answer = cast(dict[str, Any], body)
    if answer.get("Errors"):
        errors = _dicts(answer.get("Errors"))
        said = str(errors[0].get("description") or "") if errors else ""
        raise OutsideSystemError(f"The NPI registry refused the search. {said}".strip())
    return [found for row in _dicts(answer.get("results")) if (found := listing_of(row))]


def search_params(query: NpiSearchQuery) -> dict[str, str]:
    """The registry's parameters for a search, the empty ones left out."""
    params = {
        "version": "2.1",
        "number": _digits(query.number),
        "first_name": query.first_name.strip(),
        "last_name": query.last_name.strip(),
        "organization_name": query.organization.strip(),
        "city": query.city.strip(),
        "state": query.state.strip().upper(),
        "postal_code": _digits(query.postal_code),
        "taxonomy_description": query.taxonomy.strip(),
        "enumeration_type": {"person": "NPI-1", "place": "NPI-2"}.get(query.kind, ""),
        "limit": str(max(1, min(query.limit, 200))),
    }
    return {key: value for key, value in params.items() if value}


class NppesRegistry:
    """`NpiRegistry` over the public NPPES API."""

    def __init__(self, url: str, *, transport: httpx.BaseTransport | None = None) -> None:
        self._url = url.strip()
        self._transport = transport

    def lookup(self, npi: str) -> NpiRecord:
        number = "".join(ch for ch in npi if ch.isdigit())
        if not self._url:
            raise NotConnected("The NPI registry is not switched on.")
        if len(number) != 10:
            return NpiRecord(number, False)
        try:
            with httpx.Client(timeout=TIMEOUT_SECONDS, transport=self._transport) as client:
                response = client.get(self._url, params={"version": "2.1", "number": number})
        except httpx.HTTPError as error:
            raise OutsideSystemError("The NPI registry did not answer.") from error
        if response.status_code != 200:
            raise OutsideSystemError(f"The NPI registry answered {response.status_code}.")
        try:
            body: object = response.json()
        except ValueError as error:
            raise OutsideSystemError("The NPI registry answered in a way we cannot read.") from (
                error
            )
        return record_of(number, body)

    def search(self, query: NpiSearchQuery) -> list[NpiListing]:
        if not self._url:
            raise NotConnected("The NPI registry is not switched on.")
        try:
            with httpx.Client(timeout=TIMEOUT_SECONDS, transport=self._transport) as client:
                response = client.get(self._url, params=search_params(query))
        except httpx.HTTPError as error:
            raise OutsideSystemError("The NPI registry did not answer.") from error
        if response.status_code != 200:
            raise OutsideSystemError(f"The NPI registry answered {response.status_code}.")
        try:
            body: object = response.json()
        except ValueError as error:
            raise OutsideSystemError("The NPI registry answered in a way we cannot read.") from (
                error
            )
        return listings_of(body)


SWITCHED_OFF = frozenset({"", "off", "none"})
"""Setting values that switch a public source off. Settings ignore an empty environment
value, so "off" is the way to switch one off where a default is set."""


def build_nppes(url: str) -> NppesRegistry | None:
    """The adapter, or None when the setting is switched off ("off")."""
    return None if url.strip().lower() in SWITCHED_OFF else NppesRegistry(url)
