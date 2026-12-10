"""A client's outside people and places in the tenant's database. Moved from Intake's
store in wave 1, step 3; the queries are unchanged."""

from __future__ import annotations

import builtins
from dataclasses import asdict
from typing import Any, cast
from uuid import UUID

from sqlalchemy import ColumnElement, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.directory.domain.details import (
    group_details_of,
    person_details_of,
    place_details_of,
    stored,
)
from connect.modules.directory.domain.entries import (
    EntrySource,
    Person,
    Place,
    WorkingSpan,
    search_terms,
)
from connect.modules.directory.domain.groups import PlaceGroup, PlaceLink
from connect.modules.directory.infrastructure.models import (
    DirectoryPersonPlaceRow,
    DirectoryPersonRow,
    DirectoryPlaceGroupMemberRow,
    DirectoryPlaceGroupRow,
    DirectoryPlaceRow,
)
from connect.platform.common.time import utcnow


def _source(value: str) -> EntrySource:
    return "intake" if value == "intake" else "legacy" if value == "legacy" else "person"


def _contains(text: str) -> str:
    """A LIKE pattern for text anywhere, with the pattern characters taken literally."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _person(row: DirectoryPersonRow) -> Person:
    return Person(
        id=row.id,
        tenant_id=row.tenant_id,
        first_name=row.first_name,
        last_name=row.last_name,
        created_at=row.created_at,
        updated_at=row.updated_at,
        credential=row.credential,
        npi=row.npi,
        specialty=row.specialty,
        phone=row.phone,
        fax=row.fax,
        email=row.email,
        line1=row.line1,
        line2=row.line2,
        city=row.city,
        state=row.state,
        zip=row.zip,
        practice_name=row.practice_name,
        notes=row.notes,
        active=row.active,
        source=_source(row.source),
        created_by=row.created_by,
        updated_by=row.updated_by,
        legacy_id=row.legacy_id,
        contact_preference=row.contact_preference,
        medicaid_id=row.medicaid_id,
        medicaid_state=row.medicaid_state,
        working_hours=_hours(row.working_hours),
        rep_user_id=row.rep_user_id,
        pecos_enrolled=row.pecos_enrolled,
        pecos_checked_at=row.pecos_checked_at,
        details=person_details_of(row.details),
    )


def _hours(value: object) -> tuple[WorkingSpan, ...]:
    """Working hours as kept: a list of `{day, opens, closes}`. Anything else is dropped."""
    if not isinstance(value, list):
        return ()
    spans: list[WorkingSpan] = []
    for item in cast(list[Any], value):
        if isinstance(item, dict):
            span = cast(dict[str, Any], item)
            spans.append(
                WorkingSpan(
                    int(span.get("day") or 0), str(span.get("opens")), str(span.get("closes"))
                )
            )
    return tuple(spans)


def _place(row: DirectoryPlaceRow) -> Place:
    return Place(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        created_at=row.created_at,
        updated_at=row.updated_at,
        kind=row.kind,
        npi=row.npi,
        phone=row.phone,
        fax=row.fax,
        line1=row.line1,
        line2=row.line2,
        city=row.city,
        state=row.state,
        zip=row.zip,
        notes=row.notes,
        active=row.active,
        source=_source(row.source),
        created_by=row.created_by,
        updated_by=row.updated_by,
        legacy_id=row.legacy_id,
        contact_preference=row.contact_preference,
        email=row.email,
        medicaid_id=row.medicaid_id,
        medicaid_state=row.medicaid_state,
        working_hours=_hours(row.working_hours),
        rep_user_id=row.rep_user_id,
        emergency_services=row.emergency_services,
        price_cents=row.price_cents,
        details=place_details_of(row.details),
    )


def _values(entry: Person | Place) -> dict[str, Any]:
    values = asdict(entry)
    values.pop("id")
    values["details"] = stored(entry.details)
    return values


def _group(row: DirectoryPlaceGroupRow, count: int = 0) -> PlaceGroup:
    return PlaceGroup(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        created_at=row.created_at,
        updated_at=row.updated_at,
        notes=row.notes,
        active=row.active,
        created_by=row.created_by,
        updated_by=row.updated_by,
        place_count=count,
        details=group_details_of(row.details),
    )


def _link(row: DirectoryPersonPlaceRow) -> PlaceLink:
    return PlaceLink(
        tenant_id=row.tenant_id,
        person_id=row.person_id,
        place_id=row.place_id,
        created_at=row.created_at,
        main=row.main,
        note=row.note,
        created_by=row.created_by,
    )


class SqlGroupStore:
    """Facility groups and doctor-to-place links in the tenant's database."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def groups(
        self, tenant_id: UUID, *, include_inactive: bool = False
    ) -> builtins.list[PlaceGroup]:
        counted = (
            select(
                DirectoryPlaceGroupMemberRow.group_id,
                func.count().label("places"),
            )
            .where(DirectoryPlaceGroupMemberRow.tenant_id == tenant_id)
            .group_by(DirectoryPlaceGroupMemberRow.group_id)
            .subquery()
        )
        query = (
            select(DirectoryPlaceGroupRow, func.coalesce(counted.c.places, 0))
            .outerjoin(counted, counted.c.group_id == DirectoryPlaceGroupRow.id)
            .where(DirectoryPlaceGroupRow.tenant_id == tenant_id)
            .order_by(func.lower(DirectoryPlaceGroupRow.name), DirectoryPlaceGroupRow.id)
            .execution_options(populate_existing=True)
        )
        if not include_inactive:
            query = query.where(DirectoryPlaceGroupRow.active.is_(True))
        rows = await self._session.execute(query)
        return [_group(row, int(count)) for row, count in rows]

    async def get_group(self, tenant_id: UUID, group_id: UUID) -> PlaceGroup | None:
        row = await self._session.scalar(
            select(DirectoryPlaceGroupRow)
            .where(
                DirectoryPlaceGroupRow.id == group_id,
                DirectoryPlaceGroupRow.tenant_id == tenant_id,
            )
            .execution_options(populate_existing=True)
        )
        if row is None:
            return None
        count = await self._session.scalar(
            select(func.count())
            .select_from(DirectoryPlaceGroupMemberRow)
            .where(
                DirectoryPlaceGroupMemberRow.tenant_id == tenant_id,
                DirectoryPlaceGroupMemberRow.group_id == group_id,
            )
        )
        return _group(row, int(count or 0))

    def _group_values(self, group: PlaceGroup) -> dict[str, Any]:
        values = asdict(group)
        values.pop("place_count")
        values["details"] = stored(group.details)
        return values

    async def add_group(self, group: PlaceGroup) -> None:
        self._session.add(DirectoryPlaceGroupRow(**self._group_values(group)))
        await self._session.flush()

    async def save_group(self, group: PlaceGroup) -> None:
        values = self._group_values(group)
        values.pop("id")
        await self._session.execute(
            update(DirectoryPlaceGroupRow)
            .where(
                DirectoryPlaceGroupRow.id == group.id,
                DirectoryPlaceGroupRow.tenant_id == group.tenant_id,
            )
            .values(**values)
        )

    async def group_places(self, tenant_id: UUID, group_id: UUID) -> builtins.list[UUID]:
        rows = await self._session.scalars(
            select(DirectoryPlaceGroupMemberRow.place_id).where(
                DirectoryPlaceGroupMemberRow.tenant_id == tenant_id,
                DirectoryPlaceGroupMemberRow.group_id == group_id,
            )
        )
        return list(rows)

    async def place_groups(self, tenant_id: UUID, place_id: UUID) -> builtins.list[UUID]:
        rows = await self._session.scalars(
            select(DirectoryPlaceGroupMemberRow.group_id).where(
                DirectoryPlaceGroupMemberRow.tenant_id == tenant_id,
                DirectoryPlaceGroupMemberRow.place_id == place_id,
            )
        )
        return list(rows)

    async def add_to_group(self, tenant_id: UUID, group_id: UUID, place_id: UUID) -> bool:
        added = await self._session.execute(
            pg_insert(DirectoryPlaceGroupMemberRow)
            .values(group_id=group_id, place_id=place_id, tenant_id=tenant_id, added_at=utcnow())
            .on_conflict_do_nothing(index_elements=["group_id", "place_id"])
            .returning(DirectoryPlaceGroupMemberRow.place_id)
        )
        return added.first() is not None

    async def remove_from_group(self, tenant_id: UUID, group_id: UUID, place_id: UUID) -> bool:
        gone = await self._session.execute(
            delete(DirectoryPlaceGroupMemberRow)
            .where(
                DirectoryPlaceGroupMemberRow.tenant_id == tenant_id,
                DirectoryPlaceGroupMemberRow.group_id == group_id,
                DirectoryPlaceGroupMemberRow.place_id == place_id,
            )
            .returning(DirectoryPlaceGroupMemberRow.place_id)
        )
        return gone.first() is not None

    async def links(
        self,
        tenant_id: UUID,
        *,
        person_id: UUID | None = None,
        place_id: UUID | None = None,
    ) -> builtins.list[PlaceLink]:
        where: list[ColumnElement[bool]] = [DirectoryPersonPlaceRow.tenant_id == tenant_id]
        if person_id is not None:
            where.append(DirectoryPersonPlaceRow.person_id == person_id)
        if place_id is not None:
            where.append(DirectoryPersonPlaceRow.place_id == place_id)
        rows = await self._session.scalars(
            select(DirectoryPersonPlaceRow)
            .where(*where)
            .limit(500)
            .execution_options(populate_existing=True)
        )
        return [_link(row) for row in rows]

    async def save_link(self, link: PlaceLink) -> None:
        values = asdict(link)
        await self._session.execute(
            pg_insert(DirectoryPersonPlaceRow)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["person_id", "place_id"],
                set_={"main": link.main, "note": link.note},
            )
        )

    async def remove_link(self, tenant_id: UUID, person_id: UUID, place_id: UUID) -> bool:
        gone = await self._session.execute(
            delete(DirectoryPersonPlaceRow)
            .where(
                DirectoryPersonPlaceRow.tenant_id == tenant_id,
                DirectoryPersonPlaceRow.person_id == person_id,
                DirectoryPersonPlaceRow.place_id == place_id,
            )
            .returning(DirectoryPersonPlaceRow.place_id)
        )
        return gone.first() is not None


class SqlDirectoryStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ---- people ---------------------------------------------------------------------

    async def people(
        self,
        tenant_id: UUID,
        *,
        query: str = "",
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Person], int]:
        where: list[ColumnElement[bool]] = [DirectoryPersonRow.tenant_id == tenant_id]
        if not include_inactive:
            where.append(DirectoryPersonRow.active.is_(True))
        text, digits = search_terms(query)
        if digits:
            pattern = f"%{digits}%"
            where.append(
                or_(
                    DirectoryPersonRow.npi.like(pattern),
                    DirectoryPersonRow.phone.like(pattern),
                    DirectoryPersonRow.fax.like(pattern),
                )
            )
        searched = func.concat_ws(
            " ",
            DirectoryPersonRow.first_name,
            DirectoryPersonRow.last_name,
            DirectoryPersonRow.practice_name,
            DirectoryPersonRow.city,
        )
        for part in text.split():
            where.append(searched.ilike(_contains(part), escape="\\"))
        total = await self._session.scalar(
            select(func.count()).select_from(DirectoryPersonRow).where(*where)
        )
        rows = await self._session.scalars(
            select(DirectoryPersonRow)
            .where(*where)
            .order_by(
                func.lower(DirectoryPersonRow.last_name),
                func.lower(DirectoryPersonRow.first_name),
                DirectoryPersonRow.id,
            )
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [_person(row) for row in rows], int(total or 0)

    async def get_person(self, tenant_id: UUID, person_id: UUID) -> Person | None:
        row = await self._session.scalar(
            select(DirectoryPersonRow)
            .where(DirectoryPersonRow.id == person_id, DirectoryPersonRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _person(row) if row else None

    async def people_like(
        self, tenant_id: UUID, *, npi: str, phone: str, fax: str
    ) -> builtins.list[Person]:
        wanted = [
            column == value
            for column, value in (
                (DirectoryPersonRow.npi, npi),
                (DirectoryPersonRow.phone, phone),
                (DirectoryPersonRow.fax, fax),
            )
            if value
        ]
        if not wanted:
            return []
        rows = await self._session.scalars(
            select(DirectoryPersonRow)
            .where(DirectoryPersonRow.tenant_id == tenant_id, or_(*wanted))
            .limit(200)
            .execution_options(populate_existing=True)
        )
        return [_person(row) for row in rows]

    async def add_person(self, person: Person) -> None:
        self._session.add(DirectoryPersonRow(id=person.id, **_values(person)))
        await self._session.flush()

    async def save_person(self, person: Person) -> None:
        await self._session.execute(
            update(DirectoryPersonRow)
            .where(
                DirectoryPersonRow.id == person.id,
                DirectoryPersonRow.tenant_id == person.tenant_id,
            )
            .values(**_values(person))
        )

    # ---- places ---------------------------------------------------------------------

    async def places(
        self,
        tenant_id: UUID,
        *,
        query: str = "",
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Place], int]:
        where: list[ColumnElement[bool]] = [DirectoryPlaceRow.tenant_id == tenant_id]
        if not include_inactive:
            where.append(DirectoryPlaceRow.active.is_(True))
        text, digits = search_terms(query)
        if digits:
            pattern = f"%{digits}%"
            where.append(
                or_(
                    DirectoryPlaceRow.npi.like(pattern),
                    DirectoryPlaceRow.phone.like(pattern),
                    DirectoryPlaceRow.fax.like(pattern),
                )
            )
        searched = func.concat_ws(" ", DirectoryPlaceRow.name, DirectoryPlaceRow.city)
        for part in text.split():
            where.append(searched.ilike(_contains(part), escape="\\"))
        total = await self._session.scalar(
            select(func.count()).select_from(DirectoryPlaceRow).where(*where)
        )
        rows = await self._session.scalars(
            select(DirectoryPlaceRow)
            .where(*where)
            .order_by(func.lower(DirectoryPlaceRow.name), DirectoryPlaceRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [_place(row) for row in rows], int(total or 0)

    async def get_place(self, tenant_id: UUID, place_id: UUID) -> Place | None:
        row = await self._session.scalar(
            select(DirectoryPlaceRow)
            .where(DirectoryPlaceRow.id == place_id, DirectoryPlaceRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _place(row) if row else None

    async def places_like(
        self, tenant_id: UUID, *, npi: str, name: str, fax: str
    ) -> builtins.list[Place]:
        wanted: list[ColumnElement[bool]] = []
        if npi:
            wanted.append(DirectoryPlaceRow.npi == npi)
        if name.strip():
            wanted.append(func.lower(DirectoryPlaceRow.name) == name.strip().casefold())
        if fax:
            wanted.append(DirectoryPlaceRow.fax == fax)
        if not wanted:
            return []
        rows = await self._session.scalars(
            select(DirectoryPlaceRow)
            .where(DirectoryPlaceRow.tenant_id == tenant_id, or_(*wanted))
            .limit(200)
            .execution_options(populate_existing=True)
        )
        return [_place(row) for row in rows]

    async def add_place(self, place: Place) -> None:
        self._session.add(DirectoryPlaceRow(id=place.id, **_values(place)))
        await self._session.flush()

    async def save_place(self, place: Place) -> None:
        await self._session.execute(
            update(DirectoryPlaceRow)
            .where(DirectoryPlaceRow.id == place.id, DirectoryPlaceRow.tenant_id == place.tenant_id)
            .values(**_values(place))
        )
