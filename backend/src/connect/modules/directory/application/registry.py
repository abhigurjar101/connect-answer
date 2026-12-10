"""The public NPI registry and CMS's PECOS data, as the directory uses them.

A person searches the NPI registry (NPPES) and adds a result: a practitioner (NPI-1)
becomes a doctor, an organization (NPI-2) a place. One entry per NPI: adding a result whose
NPI is already in the directory updates that entry from the registry instead, keeping
whatever the registry leaves empty. Only what the person typed goes to the registry.

A person asks whether a doctor is enrolled in Medicare to order equipment (CMS's Order and
Referring data, from PECOS). The answer is kept on the doctor with when it was asked; the
order check asks afresh each time (see `orders`).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.integrations.ports import (
    NotConnected,
    NpiListing,
    NpiSearch,
    NpiSearchQuery,
    OutsideSystemError,
    PractitionerEnrollment,
)
from connect.modules.directory.application.service import DirectoryService
from connect.modules.directory.domain.entries import Person, Place, npi_valid, phone_digits
from connect.modules.reference.domain.lists import ListDef, allows
from connect.platform.common.errors import (
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.time import utcnow

MAX_RESULTS = 200
NOT_SET_UP = (
    "Searching the NPI registry is not set up. Ask your administrator to switch on the "
    "NPPES setting."
)
PECOS_NOT_SET_UP = (
    "Checking PECOS is not set up. Ask your administrator to set CMS's Order and Referring source."
)


@dataclass(frozen=True, slots=True)
class Found:
    """A registry result, and the directory entry that already has its NPI, if any."""

    listing: NpiListing
    person_id: UUID | None = None
    place_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class Added:
    kind: Literal["person", "place"]
    created: bool
    """False: the NPI was already in the directory, and that entry was updated."""
    person: Person | None = None
    place: Place | None = None


def clean_query(query: NpiSearchQuery) -> NpiSearchQuery:
    """What the registry needs: an NPI, or a name, organization, city or ZIP (a state on
    its own is too broad). A name ending in `*` needs two letters before it."""
    number = "".join(ch for ch in query.number if ch.isdigit())
    if query.number.strip() and len(number) != 10:
        raise ValidationError("an NPI has 10 digits")
    words = {
        "first_name": " ".join(query.first_name.split())[:60],
        "last_name": " ".join(query.last_name.split())[:60],
        "organization": " ".join(query.organization.split())[:100],
        "city": " ".join(query.city.split())[:60],
        "taxonomy": " ".join(query.taxonomy.split())[:100],
    }
    for value in words.values():
        if value.endswith("*") and len(value.rstrip("*")) < 2:
            raise ValidationError("put at least two letters before a *")
    postal = "".join(ch for ch in query.postal_code if ch.isdigit())[:9]
    state = query.state.strip().upper()[:2]
    if not (number or postal or any(words.values())):
        raise ValidationError("search by NPI, name, organization, city or ZIP code")
    if query.kind not in ("", "person", "place"):
        raise ValidationError("search for people, places or both")
    return NpiSearchQuery(
        number=number,
        postal_code=postal,
        state=state,
        kind=query.kind,
        limit=max(1, min(query.limit, MAX_RESULTS)),
        **words,
    )


def _option(lists: Sequence[ListDef], key: str, wanted: str) -> str:
    """The code of a list's value whose code or name is `wanted` (case aside), or empty."""
    text = wanted.strip().casefold()
    if not text:
        return ""
    for item in lists:
        if item.key == key:
            for option in item.options:
                if option.active and text in (option.code.casefold(), option.label.casefold()):
                    return option.code
    return ""


def _kept(new: str, old: str) -> str:
    return new or old


def _zip_of(listing: NpiListing) -> str:
    """A US ZIP code, or empty for anything else (an address abroad)."""
    return listing.postal_code if len(listing.postal_code) in (5, 9) else ""


def person_from(listing: NpiListing, before: Person, lists: Sequence[ListDef]) -> Person:
    """A doctor's entry with what the registry lists; what it leaves empty is kept."""
    state = listing.state if allows(lists, "us_state", listing.state) else ""
    return replace(
        before,
        npi=listing.npi,
        first_name=_kept(listing.first_name, before.first_name),
        last_name=_kept(listing.last_name, before.last_name),
        credential=_kept(
            _option(lists, "doctor_credential", listing.credential), before.credential
        ),
        specialty=_kept(_option(lists, "speciality", listing.taxonomy), before.specialty),
        phone=_kept(phone_digits(listing.phone), before.phone),
        fax=_kept(phone_digits(listing.fax), before.fax),
        line1=_kept(listing.line1, before.line1),
        line2=_kept(listing.line2, before.line2) if listing.line1 else before.line2,
        city=_kept(listing.city, before.city),
        state=_kept(state, before.state),
        zip=_kept(_zip_of(listing), before.zip),
    )


def place_from(listing: NpiListing, before: Place, lists: Sequence[ListDef]) -> Place:
    state = listing.state if allows(lists, "us_state", listing.state) else ""
    return replace(
        before,
        npi=listing.npi,
        name=_kept(listing.organization.strip(), before.name),
        phone=_kept(phone_digits(listing.phone), before.phone),
        fax=_kept(phone_digits(listing.fax), before.fax),
        line1=_kept(listing.line1, before.line1),
        line2=_kept(listing.line2, before.line2) if listing.line1 else before.line2,
        city=_kept(listing.city, before.city),
        state=_kept(state, before.state),
        zip=_kept(_zip_of(listing), before.zip),
    )


class RegistryService:
    def __init__(
        self,
        directory: DirectoryService,
        *,
        search: NpiSearch | None,
        enrollment: PractitionerEnrollment | None,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._directory = directory
        self._search = search
        self._enrollment = enrollment
        self._now = now

    @property
    def search_ready(self) -> bool:
        return self._search is not None

    @property
    def pecos_ready(self) -> bool:
        return self._enrollment is not None

    async def _ask(self, query: NpiSearchQuery) -> list[NpiListing]:
        if self._search is None:
            raise ServiceUnavailableError(NOT_SET_UP)
        try:
            return await asyncio.to_thread(self._search.search, query)
        except NotConnected as error:
            raise ServiceUnavailableError(NOT_SET_UP) from error
        except OutsideSystemError as error:
            raise ServiceUnavailableError(str(error)) from error

    async def search(self, tenant_id: UUID, query: NpiSearchQuery) -> list[Found]:
        """The registry's results, each with the entry already holding its NPI."""
        listings = await self._ask(clean_query(query))
        found: list[Found] = []
        for listing in listings:
            if listing.individual:
                people = await self._directory.people_like(
                    tenant_id, npi=listing.npi, phone="", fax=""
                )
                match = next((p for p in people if p.npi == listing.npi), None)
                found.append(Found(listing, person_id=match.id if match else None))
            else:
                places = await self._directory.places_like(
                    tenant_id, npi=listing.npi, name="", fax=""
                )
                match = next((p for p in places if p.npi == listing.npi), None)
                found.append(Found(listing, place_id=match.id if match else None))
        return found

    async def add(self, tenant_id: UUID, by: UUID, npi: str) -> Added:
        """Add the registry's entry for an NPI, or update the entry already holding it."""
        number = "".join(ch for ch in npi if ch.isdigit())
        if not npi_valid(number):
            raise ValidationError(f"{npi} is not a valid NPI")
        listings = await self._ask(NpiSearchQuery(number=number, limit=1))
        listing = next((item for item in listings if item.npi == number), None)
        if listing is None:
            raise NotFoundError(f"the NPI registry has no provider with NPI {number}")
        lists = await self._directory.lists(tenant_id)
        now = self._now()
        if listing.individual:
            people = await self._directory.people_like(tenant_id, npi=number, phone="", fax="")
            before = next((p for p in people if p.npi == number), None)
            if before is not None:
                changed = await self._directory.change_person(
                    tenant_id, by, before.id, person_from(listing, before, lists)
                )
                return Added("person", False, person=changed)
            blank = Person(UUID(int=0), tenant_id, "", "", now, now)
            added = await self._directory.add_person(
                tenant_id, by, person_from(listing, blank, lists)
            )
            return Added("person", True, person=added)
        places = await self._directory.places_like(tenant_id, npi=number, name="", fax="")
        found = next((p for p in places if p.npi == number), None)
        if found is not None:
            changed_place = await self._directory.change_place(
                tenant_id, by, found.id, place_from(listing, found, lists)
            )
            return Added("place", False, place=changed_place)
        empty = Place(UUID(int=0), tenant_id, "", now, now)
        added_place = await self._directory.add_place(
            tenant_id, by, place_from(listing, empty, lists)
        )
        return Added("place", True, place=added_place)

    async def check_pecos(self, tenant_id: UUID, person_id: UUID) -> Person:
        """Ask CMS's Order and Referring data about the doctor's NPI now, and keep it."""
        person = await self._directory.existing_person(tenant_id, person_id)
        if not person.npi:
            raise ValidationError("add the doctor's NPI first: PECOS is checked by NPI")
        if self._enrollment is None:
            raise ServiceUnavailableError(PECOS_NOT_SET_UP)
        try:
            answer = await asyncio.to_thread(self._enrollment.ordering, person.npi)
        except NotConnected as error:
            raise ServiceUnavailableError(PECOS_NOT_SET_UP) from error
        except OutsideSystemError as error:
            raise ServiceUnavailableError(str(error)) from error
        return await self._directory.record_pecos(
            tenant_id, person_id, answer.enrolled, self._now()
        )
