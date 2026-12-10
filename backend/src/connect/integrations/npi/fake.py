"""Stand-ins for the public NPI sources, for tests and a developer's machine. Every name
and number is invented; the NPIs pass the check digit."""

from __future__ import annotations

from dataclasses import dataclass, field

from connect.integrations.ports import (
    NotConnected,
    NpiListing,
    NpiRecord,
    NpiSearchQuery,
    OrderingEnrollment,
)

SAMPLE_LISTINGS: tuple[NpiListing, ...] = (
    NpiListing(
        npi="1999999984",
        individual=True,
        first_name="Pat",
        last_name="Exampleson",
        credential="MD",
        line1="100 Sample Way",
        city="Faketown",
        state="TX",
        postal_code="75001",
        phone="5550100142",
        fax="5550100199",
        taxonomy="Sleep Medicine",
    ),
    NpiListing(
        npi="1999999976",
        individual=True,
        first_name="Sam",
        last_name="Dummy",
        credential="DO",
        line1="200 Pretend Road",
        city="Mocksville",
        state="TX",
        postal_code="75002",
        phone="5550100143",
        fax="5550100198",
        taxonomy="Pulmonary Disease",
    ),
    NpiListing(
        npi="1999999992",
        individual=False,
        organization="Sample Sleep Center",
        line1="300 Example Blvd",
        city="Faketown",
        state="TX",
        postal_code="75001",
        phone="5550100150",
        fax="5550100151",
        taxonomy="Sleep Disorder Diagnostic",
    ),
)


def _fits(listing: NpiListing, query: NpiSearchQuery) -> bool:
    def has(value: str, wanted: str) -> bool:
        wanted = wanted.strip().casefold()
        if not wanted:
            return True
        if wanted.endswith("*"):
            return value.casefold().startswith(wanted[:-1])
        return value.casefold() == wanted

    if query.number and listing.npi != query.number:
        return False
    if query.kind == "person" and not listing.individual:
        return False
    if query.kind == "place" and listing.individual:
        return False
    return (
        has(listing.first_name, query.first_name)
        and has(listing.last_name, query.last_name)
        and has(listing.organization, query.organization)
        and has(listing.city, query.city)
        and has(listing.state, query.state)
    )


@dataclass
class FakeNpiRegistry:
    """`NpiRegistry` and `NpiSearch` over a fixed list. `asked` keeps every search."""

    listings: tuple[NpiListing, ...] = SAMPLE_LISTINGS
    asked: list[NpiSearchQuery] = field(default_factory=list[NpiSearchQuery])
    down: bool = False

    def lookup(self, npi: str) -> NpiRecord:
        found = next((item for item in self.listings if item.npi == npi), None)
        if found is None:
            return NpiRecord(npi, False)
        return NpiRecord(
            npi,
            True,
            found.active,
            found.individual,
            found.first_name,
            found.last_name,
            found.organization,
        )

    def search(self, query: NpiSearchQuery) -> list[NpiListing]:
        if self.down:
            raise NotConnected("The NPI registry is not switched on.")
        self.asked.append(query)
        return [item for item in self.listings if _fits(item, query)][: query.limit]


@dataclass
class FakeEnrollment:
    """`PractitionerEnrollment` that knows the NPIs it is given as enrolled."""

    enrolled: frozenset[str] = frozenset({"1999999984"})
    asked: list[str] = field(default_factory=list[str])

    def ordering(self, npi: str) -> OrderingEnrollment:
        self.asked.append(npi)
        return OrderingEnrollment(npi, npi in self.enrolled, source="Sample file")
