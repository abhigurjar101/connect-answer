"""The template library (messaging), and what a letter is filled from.

`messaging` imports no other module. Here a letter's placeholders are read on the tenant's
session: the contact's name, birth date, address and phone from `contacts`, the
organization's legal name, phone and address from `tenants` (the order's branch, else the
default billing branch, as printed forms do), and the order's number, date and status from
`orders` when one is named (it must be the contact's). A letter kept is a PDF document of
the contact, by `documents`.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.contacts.wiring import contact_service
from connect.composition.documents.wiring import document_service, object_store
from connect.composition.orders.wiring import FormPeople, order_service
from connect.modules.documents.application.ports import FileStore
from connect.modules.messaging.api.library_routes import LibraryRuntime
from connect.modules.messaging.application.library import LibraryService
from connect.modules.messaging.infrastructure.letter_pdf import LetterPdf
from connect.modules.messaging.infrastructure.library_store import SqlLibraryStore
from connect.platform.common.errors import NotFoundError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings

CONTACT_OWNER = "contact"


def _date(value: datetime) -> str:
    return f"{value:%B} {value.day}, {value.year}"


def _birth(value: str) -> str:
    """A stored ISO date as month/day/year; anything else as it is."""
    parts = value.split("-")
    if len(parts) == 3 and all(part.isdigit() for part in parts):
        return f"{parts[1]}/{parts[2]}/{parts[0]}"
    return value


class RecordLetterFacts:
    """`LetterFacts` from contacts, orders and tenants on one tenant session."""

    def __init__(self, session: AsyncSession) -> None:
        self._people = FormPeople(session)
        self._orders = order_service(session)
        self._contacts = contact_service(session)

    async def values(
        self, tenant_id: UUID, contact_id: UUID, order_id: UUID | None, by: UUID
    ) -> dict[str, str]:
        person = await self._contacts.get(tenant_id, contact_id)
        if person is None or person.tenant_id != tenant_id or person.merged_into is not None:
            raise NotFoundError("there is no such contact")
        order = None
        if order_id is not None:
            order = await self._orders.get(tenant_id, order_id)
            if order is None or order.tenant_id != tenant_id or order.contact_id != contact_id:
                raise NotFoundError("there is no such order of this contact")
        printed = await self._people.person(tenant_id, contact_id)
        organization = await self._people.organization(
            tenant_id, order.branch_id if order is not None else None
        )
        values = {
            "organization_name": organization.name,
            "organization_phone": organization.phone,
            "organization_address": ", ".join(organization.address),
            "first_name": person.first_name,
            "last_name": person.last_name,
            "full_name": " ".join(p for p in (person.first_name, person.last_name) if p),
            "date_of_birth": _birth(person.dob),
            "contact_address": ", ".join(printed.address) if printed is not None else "",
            "contact_phone": person.phone or person.mobile or person.work_phone,
            "today": _date(utcnow()),
        }
        if order is not None:
            values |= {
                "order_number": order.number,
                "order_date": _birth(order.order_date) or _date(order.created_at),
                "order_status": str(order.status).replace("_", " ").capitalize(),
            }
        return values


class LetterDocuments:
    """`LetterFiler`: a letter kept as a PDF document of the contact."""

    def __init__(self, session: AsyncSession, files: FileStore) -> None:
        self._documents = document_service(session, files)

    async def keep(
        self,
        tenant_id: UUID,
        by: UUID,
        contact_id: UUID,
        *,
        kind: str,
        title: str,
        data: bytes,
    ) -> UUID:
        document = await self._documents.upload(
            tenant_id,
            by,
            owner_type=CONTACT_OWNER,
            owner_id=contact_id,
            kind=kind,
            title=title,
            data=data,
            content_type="application/pdf",
        )
        return document.id


def library_service(session: AsyncSession, files: FileStore | None = None) -> LibraryService:
    return LibraryService(
        SqlLibraryStore(session),
        facts=RecordLetterFacts(session),
        printer=LetterPdf(),
        filer=LetterDocuments(session, files) if files is not None else None,
    )


def build_library_runtime(settings: Settings) -> LibraryRuntime:
    files = object_store(settings)
    return LibraryRuntime(service=lambda session: library_service(session, files))
