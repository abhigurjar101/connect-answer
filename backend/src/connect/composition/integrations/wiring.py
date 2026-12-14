"""Integrations, and the wiring from its ports to the modules around it.

`integrations` imports no other module. Here, on the tenant's session: a person is matched
among `contacts`' own candidates (born the same day, with the name) by the identifiers the
connection agreed, each the same exactly, and added through contacts' own `add`, which
refuses a possible second record of someone on file unless a person chose to add a new
one; a draft order is added through `orders`' own `add` (it starts open, with the next
number); a file is kept through `documents`' own `upload`, its bytes in the object store; a
policy is added through `coverage`'s own `add`; and a "Needs you" item is raised and
settled in `workqueue`. Everything one message makes is kept in one savepoint, or none of
it.

The outside systems are the `PartnerFeed` port: on a developer's machine
(`CONNECT_ENV=local`) the local fake in `connect.integrations.partners.fake`, anywhere else
none, and nothing is fetched or sent. An order's status change is queued for a connection
that asked by `OrderPartnerStatus`, the watcher `composition/orders/wiring.py` gives the order
service. No other module imports integrations.

What a message makes is added as a person would add it, by the organization itself
(`SYSTEM`, no signed-in person); where it came from is kept on the message (its records)
and in the connection's links, not in the owner's `source`.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import replace
from datetime import datetime, timedelta
from functools import cache
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.contacts.wiring import contact_service
from connect.composition.coverage.wiring import policy_service
from connect.composition.documents.wiring import document_service, object_store
from connect.composition.integrations.events import PERSON_FIELDS, person_values
from connect.composition.orders.wiring import order_service, order_type_basics
from connect.composition.scheduling.wiring import scheduling_service
from connect.composition.workqueue.wiring import workqueue_service
from connect.integrations.hl7.fake import FakeHl7Transport
from connect.integrations.hl7.secrets import SecretStoreHl7Secrets
from connect.integrations.hl7.transport import Hl7Transports
from connect.integrations.partners.fake import FakePartnerFeed
from connect.integrations.ports import Hl7Transport, PartnerFeed, PartnerFile
from connect.modules.contacts.domain.people import Person
from connect.modules.coverage.domain.policies import Policy
from connect.modules.documents.application.ports import FileStore
from connect.modules.integrations.api.dependencies import IntegrationRuntime
from connect.modules.integrations.application.service import NEEDS_YOU, IntegrationService
from connect.modules.integrations.domain.mapping import MappedItem
from connect.modules.integrations.domain.records import Connection, InboundMessage
from connect.modules.integrations.infrastructure.repository import SqlIntegrationStore
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from connect.modules.scheduling.domain.appointments import Booker, BookingDraft
from connect.modules.scheduling.domain.calendar import MODES, Mode
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.common.errors import NotFoundError, ValidationError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import build_secret_store

SYSTEM = UUID(int=0)
"""Who adds a record a message made: the organization itself, not a signed-in person."""
MESSAGE_RECORD = "integrations_message"
"""How a message in is named as the record of a "Needs you" item."""
OWNER = "integrations"


@cache
def _fake() -> FakePartnerFeed:
    return FakePartnerFeed()


def build_feeds(settings: Settings) -> Mapping[str, PartnerFeed]:
    """The adapters for this environment, by name: the local fake on a developer's machine,
    none elsewhere."""
    return {"fake": _fake()} if settings.env == "local" else {}


@cache
def fake_hl7() -> FakeHl7Transport:
    return FakeHl7Transport()


def build_hl7(settings: Settings) -> Hl7Transport:
    """HL7 partners: the local fake on a developer's machine; elsewhere MLLP or HTTPS, as
    each connection's settings say, with its secret from the secret store (a connection
    with no address is "not set up")."""
    if settings.env == "local":
        return fake_hl7()
    return Hl7Transports(build_secret_store(settings))


def hl7_inbound_tokens(settings: Settings) -> Callable[[UUID, str], str]:
    """The token a partner posts with over HTTPS, from the connection's secret ("" when
    none: nothing is taken)."""
    secrets = SecretStoreHl7Secrets(build_secret_store(settings))

    def token(tenant_id: UUID, secret_ref: str) -> str:
        found = secrets.get(tenant_id, secret_ref)
        return found.inbound_token if found is not None else ""

    return token


def _same(name: str, left: str, right: str) -> bool:
    if name == "phone":
        return bool(left) and re.sub(r"\D", "", left)[-10:] == re.sub(r"\D", "", right)[-10:]
    return " ".join(left.split()).casefold() == " ".join(right.split()).casefold()


def _identifiers(person: Person) -> dict[str, str]:
    return {
        "first_name": person.first_name,
        "last_name": person.last_name,
        "dob": person.dob,
        "phone": person.phone or person.mobile,
        "email": person.email,
        "zip": person.zip[:5],
    }


class IntegrationContacts:
    def __init__(self, session: AsyncSession) -> None:
        self._contacts = contact_service(session)

    async def exists(self, tenant_id: UUID, contact_id: UUID) -> bool:
        found = await self._contacts.get(tenant_id, contact_id)
        return found is not None and found.id == contact_id and found.merged_into is None

    async def matching(
        self, tenant_id: UUID, values: Mapping[str, str], on: Sequence[str]
    ) -> list[UUID]:
        names = [values.get("first_name", ""), values.get("last_name", "")]
        found = await self._contacts.candidates(tenant_id, names=names, dob=values.get("dob", ""))
        wanted = {name: values.get(name, "") for name in on}
        matched: list[UUID] = []
        for person in found:
            if person.merged_into is not None:
                continue
            known = _identifiers(person)
            if all(_same(name, value, known.get(name, "")) for name, value in wanted.items()):
                matched.append(person.id)
        return matched

    async def add(self, tenant_id: UUID, values: Mapping[str, str], *, anyway: bool) -> UUID:
        now = utcnow()
        person = Person(
            id=uuid4(),
            tenant_id=tenant_id,
            first_name=values.get("first_name", ""),
            middle_name=values.get("middle_name", ""),
            last_name=values.get("last_name", ""),
            created_at=now,
            updated_at=now,
            dob=values.get("dob", ""),
            gender=values.get("gender", ""),
            phone=values.get("phone", ""),
            mobile=values.get("mobile", ""),
            email=values.get("email", ""),
            address=values.get("address", ""),
            address2=values.get("address2", ""),
            city=values.get("city", ""),
            state=values.get("state", ""),
            zip=values.get("zip", ""),
        )
        added = await self._contacts.add(tenant_id, SYSTEM, person, allow_duplicate=anyway)
        if added.contact is None:
            raise ValidationError("a person on file may be the same one: a person decides")
        return added.contact.id

    async def values(self, tenant_id: UUID, contact_id: UUID) -> dict[str, str] | None:
        found = await self._contacts.get(tenant_id, contact_id)
        return person_values(found) if found is not None else None

    async def differs(
        self, tenant_id: UUID, contact_id: UUID, values: Mapping[str, str]
    ) -> list[str]:
        found = await self._contacts.existing(tenant_id, contact_id)
        known = person_values(found)
        return [
            name
            for name, value in values.items()
            if name in known and not _same(name, value, known[name])
        ]

    async def update(self, tenant_id: UUID, contact_id: UUID, values: Mapping[str, str]) -> None:
        found = await self._contacts.existing(tenant_id, contact_id)
        wanted = {k: v for k, v in values.items() if k in PERSON_FIELDS}
        await self._contacts.change(tenant_id, SYSTEM, contact_id, replace(found, **wanted))


class IntegrationAppointments:
    """Bookings from a feed, through scheduling's one booking path, by the organization
    itself (`system`, the module `integrations`)."""

    def __init__(self, session: AsyncSession) -> None:
        self._scheduling = scheduling_service(session)
        self._by = Booker(origin="system", module=OWNER)

    async def book(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID,
        starts_at: datetime,
        minutes: int,
        purpose: str,
        resource_id: UUID | None,
        type_id: UUID | None,
        mode: str,
    ) -> UUID:
        booked = await self._scheduling.book(
            tenant_id,
            BookingDraft(
                record_type="contact",
                record_id=contact_id,
                starts_at=starts_at,
                type_id=type_id,
                ends_at=None if type_id else starts_at + timedelta(minutes=minutes),
                mode=None if type_id else _mode(mode),
                resource_id=resource_id,
                contact_id=contact_id,
                purpose=purpose,
            ),
            self._by,
        )
        return booked.id

    async def status(self, tenant_id: UUID, appointment_id: UUID) -> str | None:
        try:
            return (await self._scheduling.appointment(tenant_id, appointment_id)).status
        except NotFoundError:
            return None

    async def starts_at(self, tenant_id: UUID, appointment_id: UUID) -> datetime | None:
        try:
            return (await self._scheduling.appointment(tenant_id, appointment_id)).starts_at
        except NotFoundError:
            return None

    async def reschedule(
        self, tenant_id: UUID, appointment_id: UUID, *, starts_at: datetime, reason: str
    ) -> UUID:
        moved = await self._scheduling.reschedule(
            tenant_id, appointment_id, self._by, starts_at=starts_at, reason=reason
        )
        return moved.id

    async def cancel(self, tenant_id: UUID, appointment_id: UUID, reason: str) -> None:
        await self._scheduling.move(tenant_id, appointment_id, "cancelled", self._by, reason)


def _mode(value: str) -> Mode:
    for mode in MODES:
        if mode == value:
            return mode
    return "in_person"


class IntegrationOrders:
    def __init__(self, session: AsyncSession) -> None:
        self._orders = order_service(session)
        self._types = order_type_basics(session)

    async def add_draft(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        values: Mapping[str, Any],
        items: Sequence[MappedItem],
    ) -> UUID:
        # An outside system's own code for the order type becomes the client's type
        # (the order type's outside codes); a code that is already a type stays.
        order_type = await self._types.translate(tenant_id, str(values.get("order_type", "")))
        added = await self._orders.add(
            tenant_id,
            SYSTEM,
            OrderDraft(
                contact_id=contact_id,
                order_type=order_type,
                order_date=str(values.get("order_date", "")),
                needed_date=str(values.get("needed_date", "")),
                prescriber_name=str(values.get("prescriber_name", "")),
                prescriber_npi=str(values.get("prescriber_npi", "")),
            ),
            [ItemDraft(code=i.code, quantity=i.quantity) for i in items],
        )
        return added.id


class IntegrationDocuments:
    def __init__(self, session: AsyncSession, files: FileStore) -> None:
        self._documents = document_service(session, files)

    async def attach(
        self,
        tenant_id: UUID,
        *,
        owner_type: str,
        owner_id: UUID,
        kind: str,
        title: str,
        file: PartnerFile,
    ) -> UUID:
        kept = await self._documents.upload(
            tenant_id,
            SYSTEM,
            owner_type=owner_type,
            owner_id=owner_id,
            kind=kind,
            title=title,
            data=file.data,
            content_type=file.content_type,
        )
        return kept.id


class IntegrationCoverage:
    def __init__(self, session: AsyncSession) -> None:
        self._policies = policy_service(session)

    async def add_policy(
        self, tenant_id: UUID, contact_id: UUID, values: Mapping[str, str]
    ) -> UUID:
        now = utcnow()
        added = await self._policies.add(
            tenant_id,
            SYSTEM,
            Policy(
                id=uuid4(),
                tenant_id=tenant_id,
                contact_id=contact_id,
                level=values.get("level", ""),
                created_at=now,
                updated_at=now,
                payer_id=values.get("payer_id", ""),
                member_id=values.get("member_id", ""),
                group_number=values.get("group_number", ""),
                starts=values.get("starts", ""),
                ends=values.get("ends", ""),
            ),
        )
        return added.id


class IntegrationNeedsYou:
    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def raise_item(
        self, message: InboundMessage, connection: Connection, reason: str
    ) -> UUID:
        item_id = uuid4()
        await self._work.raise_item(
            WorkItem(
                id=item_id,
                tenant_id=message.tenant_id,
                kind=NEEDS_YOU,
                record_type=MESSAGE_RECORD,
                record_id=message.id,
                summary=f"A {message.kind} message from {connection.name} needs you: {reason}"[
                    :500
                ],
                raised_by=OWNER,
                raised_by_module=OWNER,
                opened_at=utcnow(),
                details={"message_id": str(message.id), "connection_id": str(connection.id)},
                source="integrations",
                # Answered with the contact it is about (an id, or "new"), or rejected.
                actions=("answer", "reject"),
            )
        )
        return item_id

    async def settle(self, tenant_id: UUID, item_id: UUID, *, resolved: bool, words: str) -> None:
        found = await self._work.get_item(tenant_id, item_id)
        if found is None or found.state != "open":
            return
        await self._work.update_item(
            replace(
                found,
                state="resolved" if resolved else "withdrawn",
                closed_at=utcnow(),
                resolution=words,
            )
        )


def _savepoint(session: AsyncSession) -> Callable[[], AbstractAsyncContextManager[object]]:
    def point() -> AbstractAsyncContextManager[object]:
        return session.begin_nested()

    return point


def integrations_with(
    session: AsyncSession,
    feeds: Mapping[str, PartnerFeed],
    files: FileStore,
    *,
    hl7: Hl7Transport | None = None,
    now: Callable[[], datetime] = utcnow,
) -> IntegrationService:
    return IntegrationService(
        SqlIntegrationStore(session),
        contacts=IntegrationContacts(session),
        orders=IntegrationOrders(session),
        documents=IntegrationDocuments(session, files),
        coverage=IntegrationCoverage(session),
        queue=IntegrationNeedsYou(session),
        feeds=feeds,
        savepoint=_savepoint(session),
        appointments=IntegrationAppointments(session),
        hl7=hl7,
        now=now,
    )


def integration_services(settings: Settings) -> Callable[[AsyncSession], IntegrationService]:
    feeds = build_feeds(settings)
    files = object_store(settings)
    hl7 = build_hl7(settings)

    def build(session: AsyncSession) -> IntegrationService:
        return integrations_with(session, feeds, files, hl7=hl7)

    return build


def build_integrations_runtime(settings: Settings) -> IntegrationRuntime:
    return IntegrationRuntime(
        service=integration_services(settings), inbound_tokens=hl7_inbound_tokens(settings)
    )
