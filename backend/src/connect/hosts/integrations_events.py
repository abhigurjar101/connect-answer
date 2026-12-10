"""What other modules tell integrations, so an HL7 connection that asked is sent it.

Each watcher is given to its module's service by that module's host and is told in the
same transaction as the change; it only queues a message (`IntegrationService`, on the same
session), and the `send-partner-feeds` job sends it with tries and keeps the partner's
acknowledgement. A connection is sent only what it asked for (`hl7.adt`, `hl7.siu`,
`hl7.dft`; `hl7.oru` is queued by integrations itself when a result is kept), and by
default only for a person it sent in (its setting `send_scope`).

- `ContactHl7Feed` (contacts): a person added (`ADT^A04`) or changed (`ADT^A08`).
- `AppointmentHl7Feed` (scheduling): a booking made (`SIU^S12`), moved (`S13`, the new
  booking), changed (`S14`) or cancelled (`S15`).
- `ChargeHl7Feed` (billing): the charges made for a delivered order (`DFT^P03`).

This file imports modules only, never another host, so the hosts that wire these can
import it.
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.billing.domain.claims import Charge
from connect.modules.contacts.domain.people import Person
from connect.modules.contacts.infrastructure.repository import SqlContactStore
from connect.modules.integrations.application.service import IntegrationService
from connect.modules.integrations.domain.hl7_records import (
    AppointmentOut,
    ChargeOut,
    ChargesOut,
)
from connect.modules.integrations.infrastructure.repository import SqlIntegrationStore
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.modules.scheduling.domain.appointments import Appointment

PERSON_FIELDS = (
    "first_name",
    "middle_name",
    "last_name",
    "dob",
    "gender",
    "phone",
    "mobile",
    "email",
    "address",
    "address2",
    "city",
    "state",
    "zip",
)


def person_values(person: Person) -> dict[str, str]:
    """The fields of a contact a message names a person with."""
    return {name: str(getattr(person, name) or "") for name in PERSON_FIELDS}


class ContactHl7Feed:
    def __init__(self, session: AsyncSession) -> None:
        self._integrations = IntegrationService(SqlIntegrationStore(session))

    async def contact_changed(self, person: Person, *, created: bool) -> None:
        if person.merged_into is not None:
            return
        await self._integrations.contact_changed(
            person.tenant_id, person.id, person_values(person), created=created
        )


def siu_event(appointment: Appointment, before: str | None) -> str | None:
    """Which `SIU` event a move is, or None for one a partner is not told of (the old
    booking of a move: the new one says it)."""
    if before is None:
        return "S13" if appointment.rescheduled_from is not None else "S12"
    if appointment.status == "rescheduled":
        return None
    if appointment.status == "cancelled":
        return "S15"
    return "S14"


class AppointmentHl7Feed:
    def __init__(self, session: AsyncSession) -> None:
        self._integrations = IntegrationService(SqlIntegrationStore(session))
        self._contacts = SqlContactStore(session)

    async def appointment_moved(self, appointment: Appointment, before: str | None) -> None:
        event = siu_event(appointment, before)
        if event is None or appointment.contact_id is None:
            return
        person = await self._contacts.get(appointment.tenant_id, appointment.contact_id)
        if person is None:
            return
        await self._integrations.appointment_changed(
            appointment.tenant_id,
            contact_id=person.id,
            values=person_values(person),
            appointment=AppointmentOut(
                appointment_id=str(appointment.id),
                starts_at=appointment.starts_at,
                minutes=int((appointment.ends_at - appointment.starts_at).total_seconds() // 60),
                status=appointment.status,
                purpose=appointment.purpose,
                resource_id=str(appointment.resource_id) if appointment.resource_id else "",
            ),
            event=event,
            rescheduled_from=appointment.rescheduled_from,
        )


class ChargeHl7Feed:
    def __init__(self, session: AsyncSession) -> None:
        self._integrations = IntegrationService(SqlIntegrationStore(session))
        self._contacts = SqlContactStore(session)
        self._orders = SqlOrderStore(session)

    async def charges_made(self, charges: Sequence[Charge]) -> None:
        by_order: dict[UUID, list[Charge]] = {}
        for charge in charges:
            if charge.status != "void":
                by_order.setdefault(charge.order_id, []).append(charge)
        for order_id, made in by_order.items():
            first = made[0]
            person = await self._contacts.get(first.tenant_id, first.contact_id)
            order = await self._orders.get(first.tenant_id, order_id)
            if person is None or order is None:
                continue
            await self._integrations.charges_made(
                first.tenant_id,
                contact_id=person.id,
                values=person_values(person),
                charges=ChargesOut(
                    order_id=str(order_id),
                    order_number=order.number,
                    charges=tuple(
                        ChargeOut(
                            charge_id=str(c.id),
                            code=c.code,
                            units=c.units,
                            amount_cents=c.amount_cents,
                            service_from=c.service_from.isoformat(),
                            modifiers=tuple(c.modifiers),
                            currency=c.currency,
                        )
                        for c in made
                    ),
                ),
            )
