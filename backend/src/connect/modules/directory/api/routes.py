"""The directory over HTTP: outside people (doctors and other referring professionals) and
outside places (facilities, practices).

Looking needs `directory.see`; adding, changing, deactivating and reactivating need
`directory.change`. An entry is never deleted. Intake's old `/intake/doctors` and
`/intake/facilities` routes keep their shapes and call the same service.
"""

from __future__ import annotations

from dataclasses import asdict, replace
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.integrations.ports import NpiSearchQuery
from connect.modules.directory.api.dependencies import DirectoryClient, get_directory
from connect.modules.directory.api.permissions import CHANGE, SEE
from connect.modules.directory.application.exclusions import ExclusionService
from connect.modules.directory.application.registry import Found
from connect.modules.directory.domain.details import GroupDetails, PersonDetails, PlaceDetails
from connect.modules.directory.domain.entries import Person, Place, WorkingSpan
from connect.modules.directory.domain.exclusions import SOURCE_LABELS as EXCLUSION_SOURCES
from connect.modules.directory.domain.exclusions import ExclusionCheck
from connect.modules.directory.domain.groups import PlaceGroup, PlaceLink
from connect.platform.common.errors import NotFoundError, ServiceUnavailableError
from connect.platform.common.time import utcnow

router = APIRouter(prefix="/tenants/{tenant_id}/directory", tags=["directory"])

Client = Annotated[DirectoryClient, Depends(get_directory)]
Search = Annotated[str, Query(max_length=100)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]


class DirectoryWorkingSpanModel(BaseModel):
    """One stretch of a day the office is open, in its local time. Day 0 is Monday."""

    day: int = Field(ge=0, le=6)
    opens: str = Field(max_length=5)
    closes: str = Field(max_length=5)


def _spans(spans: list[DirectoryWorkingSpanModel]) -> tuple[WorkingSpan, ...]:
    return tuple(WorkingSpan(span.day, span.opens, span.closes) for span in spans)


Hours = Annotated[list[DirectoryWorkingSpanModel], Field(max_length=21)]


class DirectoryPersonDetailsModel(BaseModel):
    """A doctor's plainer details (the old screen's prefix, middle name and so on)."""

    prefix: str = Field(default="", max_length=20)
    """A code of the `doctor_prefix` list."""
    middle_name: str = Field(default="", max_length=60)
    mobile: str = Field(default="", max_length=30)
    secondary_rep_user_id: UUID | None = None
    is_facility: bool = False
    is_marketing_rep: bool = False
    rule_group: str = Field(default="", max_length=40)
    """A code of the `doctor_rule_group` list."""
    medicaid_primary: bool = False
    medicaid_taxonomy: str = Field(default="", max_length=10)
    additional_notes: str = Field(default="", max_length=2000)


class DirectoryPlaceDetailsModel(BaseModel):
    """A place's plainer details, the old CRM tab's values among them."""

    commercial_no: str = Field(default="", max_length=40)
    location_id: str = Field(default="", max_length=40)
    custom_first: str = Field(default="", max_length=200)
    custom_second: str = Field(default="", max_length=200)
    mobile: str = Field(default="", max_length=30)
    secondary_rep_user_id: UUID | None = None
    additional_notes: str = Field(default="", max_length=2000)
    lead_source: str = Field(default="", max_length=40)
    """A code of the `facility_lead_source` list."""
    sales_stage: str = Field(default="", max_length=40)
    """A code of the `facility_sales_stage` list."""
    next_step: str = Field(default="", max_length=300)
    crm_description: str = Field(default="", max_length=2000)
    crm_probability: int | None = Field(default=None, ge=0, le=100)


class DirectoryGroupDetailsModel(BaseModel):
    code: str = Field(default="", max_length=30)
    phone: str = Field(default="", max_length=30)
    fax: str = Field(default="", max_length=30)
    email: str = Field(default="", max_length=125)


class DirectoryPersonBody(BaseModel):
    """A person as someone enters them. The server checks the NPI's check digit."""

    first_name: str = Field(max_length=60)
    last_name: str = Field(max_length=60)
    credential: str = Field(default="", max_length=40)
    npi: str = Field(default="", max_length=20)
    specialty: str = Field(default="", max_length=40)
    phone: str = Field(default="", max_length=30)
    fax: str = Field(default="", max_length=30)
    email: str = Field(default="", max_length=125)
    line1: str = Field(default="", max_length=120)
    line2: str = Field(default="", max_length=120)
    city: str = Field(default="", max_length=60)
    state: str = Field(default="", max_length=2)
    zip: str = Field(default="", max_length=10)
    practice_name: str = Field(default="", max_length=200)
    notes: str = Field(default="", max_length=2000)
    contact_preference: str = Field(default="", max_length=40)
    """How they want documents sent: a code of the `doctor_contact_preference` list."""
    medicaid_id: str = Field(default="", max_length=30)
    medicaid_state: str = Field(default="", max_length=2)
    working_hours: Hours = Field(default_factory=list[DirectoryWorkingSpanModel])
    rep_user_id: UUID | None = None
    """The marketing rep: one of the organization's people."""
    details: DirectoryPersonDetailsModel | None = None
    """Left out keeps the saved details."""

    def person(self, tenant_id: UUID) -> Person:
        now = utcnow()
        values = self.model_dump(exclude={"working_hours", "details"})
        details = PersonDetails(**self.details.model_dump()) if self.details else PersonDetails()
        return Person(
            id=UUID(int=0),
            tenant_id=tenant_id,
            created_at=now,
            updated_at=now,
            working_hours=_spans(self.working_hours),
            details=details,
            **values,
        )


class DirectoryPersonModel(BaseModel):
    id: UUID
    first_name: str
    last_name: str
    credential: str
    npi: str
    specialty: str
    phone: str
    fax: str
    email: str
    line1: str
    line2: str
    city: str
    state: str
    zip: str
    practice_name: str
    notes: str
    active: bool
    source: str
    """`person`, or `intake` when the Intake employee added the entry from a fax."""
    contact_preference: str
    medicaid_id: str
    medicaid_state: str
    working_hours: list[DirectoryWorkingSpanModel]
    rep_user_id: UUID | None
    pecos_enrolled: bool | None
    """What CMS's Order and Referring data said when last asked; None: never asked."""
    pecos_checked_at: datetime | None
    details: DirectoryPersonDetailsModel
    legacy_id: str | None
    """The entry's id in the system it was loaded from; set by the data loader only."""
    label: str
    created_at: datetime
    created_by: UUID | None
    updated_at: datetime
    updated_by: UUID | None

    @classmethod
    def of(cls, person: Person) -> DirectoryPersonModel:
        values = asdict(person)
        values.pop("tenant_id")
        return cls(**values, label=person.label)


class DirectoryPeopleResponse(BaseModel):
    people: list[DirectoryPersonModel]
    total: int
    """How many people fit the search, across every page."""


class DirectoryPlaceBody(BaseModel):
    name: str = Field(max_length=200)
    kind: str = Field(default="", max_length=40)
    npi: str = Field(default="", max_length=20)
    phone: str = Field(default="", max_length=30)
    fax: str = Field(default="", max_length=30)
    line1: str = Field(default="", max_length=120)
    line2: str = Field(default="", max_length=120)
    city: str = Field(default="", max_length=60)
    state: str = Field(default="", max_length=2)
    zip: str = Field(default="", max_length=10)
    notes: str = Field(default="", max_length=2000)
    contact_preference: str = Field(default="", max_length=40)
    email: str = Field(default="", max_length=125)
    medicaid_id: str = Field(default="", max_length=30)
    medicaid_state: str = Field(default="", max_length=2)
    working_hours: Hours = Field(default_factory=list[DirectoryWorkingSpanModel])
    rep_user_id: UUID | None = None
    emergency_services: bool = False
    price_cents: int | None = Field(default=None, ge=0, le=100_000_000)
    """The self-pay price quoted at this place, in cents."""
    details: DirectoryPlaceDetailsModel | None = None
    """Left out keeps the saved details."""

    def place(self, tenant_id: UUID) -> Place:
        now = utcnow()
        details = PlaceDetails(**self.details.model_dump()) if self.details else PlaceDetails()
        return Place(
            id=UUID(int=0),
            tenant_id=tenant_id,
            created_at=now,
            updated_at=now,
            working_hours=_spans(self.working_hours),
            details=details,
            **self.model_dump(exclude={"working_hours", "details"}),
        )


class DirectoryPlaceModel(BaseModel):
    id: UUID
    name: str
    kind: str
    npi: str
    phone: str
    fax: str
    line1: str
    line2: str
    city: str
    state: str
    zip: str
    notes: str
    active: bool
    source: str
    contact_preference: str
    email: str
    medicaid_id: str
    medicaid_state: str
    working_hours: list[DirectoryWorkingSpanModel]
    rep_user_id: UUID | None
    emergency_services: bool = False
    price_cents: int | None = None
    details: DirectoryPlaceDetailsModel
    legacy_id: str | None
    label: str
    created_at: datetime
    created_by: UUID | None
    updated_at: datetime
    updated_by: UUID | None

    @classmethod
    def of(cls, place: Place) -> DirectoryPlaceModel:
        values = asdict(place)
        values.pop("tenant_id")
        return cls(**values, label=place.label)


class DirectoryPlacesResponse(BaseModel):
    places: list[DirectoryPlaceModel]
    total: int


# ---- people ---------------------------------------------------------------------------


@router.get("/people", **SEE)
async def list_directory_people(
    client: Client,
    q: Search = "",
    inactive: bool = False,
    limit: Limit = 50,
    offset: Offset = 0,
) -> DirectoryPeopleResponse:
    """Search by name, practice or city, or by NPI, phone or fax digits."""
    people, total = await client.service.people(
        client.tenant_id, query=q, include_inactive=inactive, limit=limit, offset=offset
    )
    return DirectoryPeopleResponse(people=[DirectoryPersonModel.of(p) for p in people], total=total)


@router.get("/people/{person_id}", **SEE)
async def get_directory_person(person_id: UUID, client: Client) -> DirectoryPersonModel:
    person = await client.service.person(client.tenant_id, person_id)
    if person is None:
        raise NotFoundError("that doctor is not in the directory")
    return DirectoryPersonModel.of(person)


@router.post("/people", **CHANGE)
async def add_directory_person(body: DirectoryPersonBody, client: Client) -> DirectoryPersonModel:
    person = await client.service.add_person(
        client.tenant_id, client.user_id, body.person(client.tenant_id)
    )
    return DirectoryPersonModel.of(person)


@router.put("/people/{person_id}", **CHANGE)
async def change_directory_person(
    person_id: UUID, body: DirectoryPersonBody, client: Client
) -> DirectoryPersonModel:
    person = await client.service.change_person(
        client.tenant_id,
        client.user_id,
        person_id,
        body.person(client.tenant_id),
        keep_details=body.details is None,
    )
    return DirectoryPersonModel.of(person)


@router.post("/people/{person_id}/deactivate", **CHANGE)
async def deactivate_directory_person(person_id: UUID, client: Client) -> DirectoryPersonModel:
    person = await client.service.set_person_active(
        client.tenant_id, client.user_id, person_id, False
    )
    return DirectoryPersonModel.of(person)


@router.post("/people/{person_id}/reactivate", **CHANGE)
async def reactivate_directory_person(person_id: UUID, client: Client) -> DirectoryPersonModel:
    person = await client.service.set_person_active(
        client.tenant_id, client.user_id, person_id, True
    )
    return DirectoryPersonModel.of(person)


# ---- places ---------------------------------------------------------------------------


@router.get("/places", **SEE)
async def list_directory_places(
    client: Client,
    q: Search = "",
    inactive: bool = False,
    limit: Limit = 50,
    offset: Offset = 0,
) -> DirectoryPlacesResponse:
    """Search by name or city, or by NPI, phone or fax digits."""
    places, total = await client.service.places(
        client.tenant_id, query=q, include_inactive=inactive, limit=limit, offset=offset
    )
    return DirectoryPlacesResponse(places=[DirectoryPlaceModel.of(p) for p in places], total=total)


@router.get("/places/{place_id}", **SEE)
async def get_directory_place(place_id: UUID, client: Client) -> DirectoryPlaceModel:
    place = await client.service.place(client.tenant_id, place_id)
    if place is None:
        raise NotFoundError("that facility is not in the directory")
    return DirectoryPlaceModel.of(place)


@router.post("/places", **CHANGE)
async def add_directory_place(body: DirectoryPlaceBody, client: Client) -> DirectoryPlaceModel:
    place = await client.service.add_place(
        client.tenant_id, client.user_id, body.place(client.tenant_id)
    )
    return DirectoryPlaceModel.of(place)


@router.put("/places/{place_id}", **CHANGE)
async def change_directory_place(
    place_id: UUID, body: DirectoryPlaceBody, client: Client
) -> DirectoryPlaceModel:
    place = body.place(client.tenant_id)
    # A screen that does not show the registration's fields keeps what is on file.
    kept = _REGISTRATION_FIELDS - body.model_fields_set
    if kept:
        was = await client.service.existing_place(client.tenant_id, place_id)
        place = replace(place, **{name: getattr(was, name) for name in kept})
    place = await client.service.change_place(
        client.tenant_id,
        client.user_id,
        place_id,
        place,
        keep_details=body.details is None,
    )
    return DirectoryPlaceModel.of(place)


_REGISTRATION_FIELDS = frozenset({"emergency_services", "price_cents"})


@router.post("/places/{place_id}/deactivate", **CHANGE)
async def deactivate_directory_place(place_id: UUID, client: Client) -> DirectoryPlaceModel:
    place = await client.service.set_place_active(client.tenant_id, client.user_id, place_id, False)
    return DirectoryPlaceModel.of(place)


@router.post("/places/{place_id}/reactivate", **CHANGE)
async def reactivate_directory_place(place_id: UUID, client: Client) -> DirectoryPlaceModel:
    place = await client.service.set_place_active(client.tenant_id, client.user_id, place_id, True)
    return DirectoryPlaceModel.of(place)


# ---- the public NPI registry and PECOS ------------------------------------------------


class DirectoryNpiResultModel(BaseModel):
    npi: str
    kind: str
    """`person` (a practitioner, NPI-1) or `place` (an organization, NPI-2)."""
    active: bool
    name: str
    first_name: str
    last_name: str
    credential: str
    organization: str
    line1: str
    line2: str
    city: str
    state: str
    zip: str
    phone: str
    fax: str
    taxonomy: str
    person_id: UUID | None
    """The directory's doctor with this NPI already, if any."""
    place_id: UUID | None

    @classmethod
    def of(cls, found: Found) -> DirectoryNpiResultModel:
        item = found.listing
        name = (
            " ".join(part for part in (item.first_name, item.last_name) if part)
            if item.individual
            else item.organization
        )
        return cls(
            npi=item.npi,
            kind="person" if item.individual else "place",
            active=item.active,
            name=name,
            first_name=item.first_name,
            last_name=item.last_name,
            credential=item.credential,
            organization=item.organization,
            line1=item.line1,
            line2=item.line2,
            city=item.city,
            state=item.state,
            zip=item.postal_code,
            phone=item.phone,
            fax=item.fax,
            taxonomy=item.taxonomy,
            person_id=found.person_id,
            place_id=found.place_id,
        )


class DirectoryNpiResultsResponse(BaseModel):
    results: list[DirectoryNpiResultModel]
    ready: bool
    """False while the NPI registry is switched off; `results` is then empty."""


class DirectoryNpiAddedResponse(BaseModel):
    kind: str
    created: bool
    """False: the NPI was already in the directory, and that entry was updated."""
    person: DirectoryPersonModel | None
    place: DirectoryPlaceModel | None


@router.get("/npi-registry", **SEE)
async def search_directory_npi_registry(
    client: Client,
    npi: Annotated[str, Query(max_length=20)] = "",
    first_name: Annotated[str, Query(max_length=60)] = "",
    last_name: Annotated[str, Query(max_length=60)] = "",
    organization: Annotated[str, Query(max_length=100)] = "",
    city: Annotated[str, Query(max_length=60)] = "",
    state: Annotated[str, Query(max_length=2)] = "",
    postal_code: Annotated[str, Query(max_length=10)] = "",
    taxonomy: Annotated[str, Query(max_length=100)] = "",
    kind: Annotated[str, Query(pattern="^(|person|place)$")] = "",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> DirectoryNpiResultsResponse:
    """Search the public NPI registry (NPPES). Only what is typed here goes out. A name may
    end in * (two letters before it at least). A state alone is not enough."""
    if not client.registry.search_ready:
        return DirectoryNpiResultsResponse(results=[], ready=False)
    found = await client.registry.search(
        client.tenant_id,
        NpiSearchQuery(
            number=npi,
            first_name=first_name,
            last_name=last_name,
            organization=organization,
            city=city,
            state=state,
            postal_code=postal_code,
            taxonomy=taxonomy,
            kind=kind,
            limit=limit,
        ),
    )
    return DirectoryNpiResultsResponse(
        results=[DirectoryNpiResultModel.of(item) for item in found], ready=True
    )


@router.post("/npi-registry/{npi}/add", **CHANGE)
async def add_directory_npi_result(npi: str, client: Client) -> DirectoryNpiAddedResponse:
    """Add a registry result: a practitioner as a doctor, an organization as a place. When
    the NPI is already in the directory, that entry is updated from the registry."""
    added = await client.registry.add(client.tenant_id, client.user_id, npi)
    return DirectoryNpiAddedResponse(
        kind=added.kind,
        created=added.created,
        person=DirectoryPersonModel.of(added.person) if added.person else None,
        place=DirectoryPlaceModel.of(added.place) if added.place else None,
    )


@router.post("/people/{person_id}/pecos", **SEE)
async def check_directory_person_pecos(person_id: UUID, client: Client) -> DirectoryPersonModel:
    """Ask CMS's Order and Referring data (PECOS) now whether the doctor may order
    equipment, and keep the answer on the doctor. Only the NPI goes out."""
    person = await client.registry.check_pecos(client.tenant_id, person_id)
    return DirectoryPersonModel.of(person)


# ---- exclusion screening (OIG LEIE; SAM.gov needs an account) --------------------------


class ExclusionEntryModel(BaseModel):
    last_name: str
    first_name: str
    organization: str
    npi: str
    specialty: str
    state: str
    exclusion_type: str
    excluded_on: str
    reinstated_on: str
    matched_by: str


class ExclusionCheckModel(BaseModel):
    id: UUID
    person_id: UUID
    source: str
    source_label: str
    outcome: str
    """`no_match`, `possible_match` (a person reviews it), `not_checked` (the lookup failed;
    a person reviews it), or a person's review: `confirmed` or `cleared`."""
    needs_review: bool
    reason: str
    matches: list[ExclusionEntryModel]
    list_date: str
    checked_at: datetime
    checked_by: UUID | None
    review_item_id: UUID | None
    reviews_check_id: UUID | None

    @classmethod
    def of(cls, check: ExclusionCheck) -> ExclusionCheckModel:
        return cls(
            id=check.id,
            person_id=check.person_id,
            source=check.source,
            source_label=EXCLUSION_SOURCES[check.source],
            outcome=check.outcome,
            needs_review=check.needs_review,
            reason=check.reason,
            matches=[ExclusionEntryModel(**asdict(item)) for item in check.matches],
            list_date=check.list_date,
            checked_at=check.checked_at,
            checked_by=check.checked_by,
            review_item_id=check.review_item_id,
            reviews_check_id=check.reviews_check_id,
        )


class ExclusionStatusResponse(BaseModel):
    configured: bool
    """False while no exclusion list is switched on: a screening records "not checked"."""
    latest: ExclusionCheckModel | None
    history: list[ExclusionCheckModel]


class ExclusionReviewBody(BaseModel):
    decision: str = Field(max_length=20)
    """`confirmed`: the doctor is the one listed. `cleared`: not the doctor, or checked
    another way."""
    note: str = Field(max_length=1000)


def _exclusions(client: DirectoryClient) -> ExclusionService:
    if client.exclusions is None:
        raise ServiceUnavailableError("exclusion screening is not configured")
    return client.exclusions


async def _status(client: DirectoryClient, person_id: UUID) -> ExclusionStatusResponse:
    service = _exclusions(client)
    history = await service.history(client.tenant_id, person_id)
    return ExclusionStatusResponse(
        configured=service.configured,
        latest=ExclusionCheckModel.of(history[0]) if history else None,
        history=[ExclusionCheckModel.of(item) for item in history],
    )


@router.get("/people/{person_id}/exclusions", **SEE)
async def directory_person_exclusions(person_id: UUID, client: Client) -> ExclusionStatusResponse:
    """The doctor's exclusion screenings, newest first, with the day each was done."""
    return await _status(client, person_id)


@router.post("/people/{person_id}/exclusions/check", **SEE)
async def check_directory_person_exclusions(
    person_id: UUID, client: Client
) -> ExclusionStatusResponse:
    """Screen the doctor now against the exclusion lists switched on. Only the NPI and name
    are looked up. A possible match or a failed lookup goes to a person to review; it is
    never a verdict and changes nothing else."""
    await _exclusions(client).screen(client.tenant_id, person_id, by=client.user_id)
    return await _status(client, person_id)


@router.post("/exclusion-checks/{check_id}/review", **CHANGE)
async def review_directory_exclusion_check(
    check_id: UUID, body: ExclusionReviewBody, client: Client
) -> ExclusionStatusResponse:
    """A person settles a possible match or a failed lookup, saying why."""
    review = await _exclusions(client).review(
        client.tenant_id, check_id, by=client.user_id, decision=body.decision, note=body.note
    )
    return await _status(client, review.person_id)


class ExclusionLatestResponse(BaseModel):
    items: dict[str, ExclusionCheckModel]
    """By person id; a person never screened is left out."""


@router.get("/exclusions/latest", **SEE)
async def directory_exclusions_latest(
    client: Client, person_ids: Annotated[list[UUID], Query(max_length=200)]
) -> ExclusionLatestResponse:
    """Each listed doctor's newest screening, for a list of doctors."""
    found = await _exclusions(client).latest(client.tenant_id, person_ids)
    return ExclusionLatestResponse(
        items={str(key): ExclusionCheckModel.of(value) for key, value in found.items()}
    )


# ---- facility groups ------------------------------------------------------------------


class DirectoryGroupBody(BaseModel):
    name: str = Field(max_length=120)
    notes: str = Field(default="", max_length=2000)
    details: DirectoryGroupDetailsModel | None = None
    """The code, phone, fax and email. Left out keeps the saved ones."""

    def group_details(self) -> GroupDetails | None:
        return None if self.details is None else GroupDetails(**self.details.model_dump())


class DirectoryGroupModel(BaseModel):
    id: UUID
    name: str
    notes: str
    active: bool
    place_count: int
    details: DirectoryGroupDetailsModel
    created_at: datetime
    created_by: UUID | None
    updated_at: datetime
    updated_by: UUID | None

    @classmethod
    def of(cls, group: PlaceGroup) -> DirectoryGroupModel:
        values = asdict(group)
        values.pop("tenant_id")
        return cls(**values)


class DirectoryGroupsResponse(BaseModel):
    groups: list[DirectoryGroupModel]


class DirectoryGroupPlaceBody(BaseModel):
    place_id: UUID


@router.get("/groups", **SEE)
async def list_directory_groups(client: Client, inactive: bool = False) -> DirectoryGroupsResponse:
    groups = await client.groups.groups(client.tenant_id, include_inactive=inactive)
    return DirectoryGroupsResponse(groups=[DirectoryGroupModel.of(g) for g in groups])


@router.post("/groups", **CHANGE)
async def add_directory_group(body: DirectoryGroupBody, client: Client) -> DirectoryGroupModel:
    group = await client.groups.add_group(
        client.tenant_id, client.user_id, body.name, body.notes, body.group_details()
    )
    return DirectoryGroupModel.of(group)


@router.put("/groups/{group_id}", **CHANGE)
async def change_directory_group(
    group_id: UUID, body: DirectoryGroupBody, client: Client
) -> DirectoryGroupModel:
    group = await client.groups.change_group(
        client.tenant_id, client.user_id, group_id, body.name, body.notes, body.group_details()
    )
    return DirectoryGroupModel.of(group)


@router.post("/groups/{group_id}/deactivate", **CHANGE)
async def deactivate_directory_group(group_id: UUID, client: Client) -> DirectoryGroupModel:
    group = await client.groups.set_group_active(client.tenant_id, client.user_id, group_id, False)
    return DirectoryGroupModel.of(group)


@router.post("/groups/{group_id}/reactivate", **CHANGE)
async def reactivate_directory_group(group_id: UUID, client: Client) -> DirectoryGroupModel:
    group = await client.groups.set_group_active(client.tenant_id, client.user_id, group_id, True)
    return DirectoryGroupModel.of(group)


async def _group_places(group_id: UUID, client: DirectoryClient) -> DirectoryPlacesResponse:
    places = await client.groups.group_places(client.tenant_id, group_id)
    return DirectoryPlacesResponse(
        places=[DirectoryPlaceModel.of(p) for p in places], total=len(places)
    )


@router.get("/groups/{group_id}/places", **SEE)
async def list_directory_group_places(group_id: UUID, client: Client) -> DirectoryPlacesResponse:
    """The places in the group, by name, deactivated ones too."""
    return await _group_places(group_id, client)


@router.post("/groups/{group_id}/places", **CHANGE)
async def add_directory_group_place(
    group_id: UUID, body: DirectoryGroupPlaceBody, client: Client
) -> DirectoryPlacesResponse:
    await client.groups.add_to_group(client.tenant_id, group_id, body.place_id)
    return await _group_places(group_id, client)


@router.delete("/groups/{group_id}/places/{place_id}", **CHANGE)
async def remove_directory_group_place(
    group_id: UUID, place_id: UUID, client: Client
) -> DirectoryPlacesResponse:
    """Take a place out of a group. Both stay in the directory."""
    await client.groups.remove_from_group(client.tenant_id, group_id, place_id)
    return await _group_places(group_id, client)


@router.get("/places/{place_id}/groups", **SEE)
async def list_directory_place_groups(place_id: UUID, client: Client) -> DirectoryGroupsResponse:
    groups = await client.groups.place_groups(client.tenant_id, place_id)
    return DirectoryGroupsResponse(groups=[DirectoryGroupModel.of(g) for g in groups])


# ---- doctor-to-place links ------------------------------------------------------------


class DirectoryLinkBody(BaseModel):
    person_id: UUID
    place_id: UUID
    main: bool = False
    """The doctor's main place. Marking one unmarks the doctor's other main place."""
    note: str = Field(default="", max_length=500)


class DirectoryLinkModel(BaseModel):
    person_id: UUID
    place_id: UUID
    main: bool
    note: str
    created_at: datetime
    created_by: UUID | None

    @classmethod
    def of(cls, link: PlaceLink) -> DirectoryLinkModel:
        values = asdict(link)
        values.pop("tenant_id")
        return cls(**values)


class DirectoryLinkedPlaceModel(BaseModel):
    link: DirectoryLinkModel
    place: DirectoryPlaceModel


class DirectoryLinkedPersonModel(BaseModel):
    link: DirectoryLinkModel
    person: DirectoryPersonModel


class DirectoryPersonPlacesResponse(BaseModel):
    places: list[DirectoryLinkedPlaceModel]


class DirectoryPlacePeopleResponse(BaseModel):
    people: list[DirectoryLinkedPersonModel]


@router.get("/people/{person_id}/places", **SEE)
async def list_directory_person_places(
    person_id: UUID, client: Client
) -> DirectoryPersonPlacesResponse:
    """Where the doctor works, the main place first."""
    found = await client.groups.person_places(client.tenant_id, person_id)
    return DirectoryPersonPlacesResponse(
        places=[
            DirectoryLinkedPlaceModel(
                link=DirectoryLinkModel.of(item.link), place=DirectoryPlaceModel.of(item.place)
            )
            for item in found
        ]
    )


@router.get("/places/{place_id}/people", **SEE)
async def list_directory_place_people(
    place_id: UUID, client: Client
) -> DirectoryPlacePeopleResponse:
    """The doctors who work at the place."""
    found = await client.groups.place_people(client.tenant_id, place_id)
    return DirectoryPlacePeopleResponse(
        people=[
            DirectoryLinkedPersonModel(
                link=DirectoryLinkModel.of(item.link), person=DirectoryPersonModel.of(item.person)
            )
            for item in found
        ]
    )


@router.put("/links", **CHANGE)
async def save_directory_link(body: DirectoryLinkBody, client: Client) -> DirectoryLinkModel:
    """Say the doctor works at the place, or change the link already there."""
    link = await client.groups.link(
        client.tenant_id,
        client.user_id,
        body.person_id,
        body.place_id,
        main=body.main,
        note=body.note,
    )
    return DirectoryLinkModel.of(link)


@router.delete("/links/{person_id}/{place_id}", **CHANGE)
async def remove_directory_link(
    person_id: UUID, place_id: UUID, client: Client
) -> DirectoryPersonPlacesResponse:
    """The doctor no longer works at the place. Both stay in the directory."""
    await client.groups.unlink(client.tenant_id, person_id, place_id)
    return await list_directory_person_places(person_id, client)
