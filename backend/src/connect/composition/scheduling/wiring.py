"""Scheduling, and the wiring from a module's port to it.

`scheduling` imports no other module. A branch and its time zone are asked of `tenants`
(the organization's own zone is its default branch's, as messaging reads it); a
confirmation or a reminder leaves through `messaging`, which asks the contact's consent and
keeps the quiet hours; an appointment not confirmed close to its time raises a "Needs you"
item in `workqueue`. Intake's setup times are kept here through Intake's `Appointments`
port (`IntakeAppointments`), and Intake raises its own item for a setup time to confirm.
The order checks "a delivery is scheduled" and "an appointment is booked" read the
order's appointments through orders' `Schedule` port (`OrderSchedule`). When contacts
merges two people, their appointments follow (see `composition/contacts/wiring.py`).
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.integrations.events import AppointmentHl7Feed
from connect.composition.messaging.wiring import BranchTimeZone, ContactReach
from connect.composition.scheduling.templates import OWNER, notice_template
from connect.composition.workqueue.wiring import workqueue_service
from connect.integrations.ports import OutsideSystemError
from connect.modules.contacts.infrastructure.repository import SqlContactStore
from connect.modules.intake.domain.setup import Appointment as IntakeAppointment
from connect.modules.intake.domain.setup import AppointmentStatus as IntakeStatus
from connect.modules.messaging.application.service import MessagingService
from connect.modules.messaging.domain.messages import Channel, Outgoing
from connect.modules.messaging.domain.templates import render
from connect.modules.orders.domain.orders import Order
from connect.modules.scheduling.application.ports import NoticeKind
from connect.modules.scheduling.application.service import UNCONFIRMED, SchedulingService
from connect.modules.scheduling.domain.appointments import (
    Appointment,
    Booker,
    BookingDraft,
)
from connect.modules.scheduling.domain.calendar import zone
from connect.modules.scheduling.infrastructure.repository import SqlSchedulingStore
from connect.modules.tenants.infrastructure.setup_repository import SqlBranchStore
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.common.time import utcnow

log = structlog.get_logger(__name__)

APPOINTMENT_RECORD = "appointment"
"""How an appointment is named as the record of a message or a "Needs you" item."""
INTAKE_CASE = "intake_case"
SELF_ALERTING = ("intake",)
"""The modules that raise their own item for a time to confirm."""


class TenantBranches:
    """A branch's time zone, asked of `tenants`; the organization's own is its default
    branch's."""

    def __init__(self, session: AsyncSession) -> None:
        self._branches = SqlBranchStore(session)
        self._default = BranchTimeZone(session)

    async def time_zone(self, tenant_id: UUID, branch_id: UUID) -> str | None:
        branch = await self._branches.get(tenant_id, branch_id)
        if branch is None or branch.tenant_id != tenant_id:
            return None
        return branch.time_zone

    async def default_zone(self, tenant_id: UUID) -> str:
        return await self._default.time_zone(tenant_id)


class AppointmentNotices:
    """A confirmation or a reminder through `messaging`: by text where the contact agreed
    to texts, else by email where they agreed to email; with neither, messaging keeps the
    message as blocked with its reason. A provider's failure is kept by messaging and
    logged here by appointment id only."""

    def __init__(self, session: AsyncSession, messaging: MessagingService) -> None:
        self._reach = ContactReach(SqlContactStore(session))
        self._messaging = messaging

    async def send(self, appointment: Appointment, kind: NoticeKind) -> bool:
        if appointment.contact_id is None:
            return False
        reach = await self._reach.reach(appointment.tenant_id, appointment.contact_id)
        channel: Channel = "text"
        address = reach.phone
        if not (reach.text and reach.phone) and reach.email and reach.email_address:
            channel, address = "email", reach.email_address
        definition = notice_template(kind, channel)
        saved = await self._messaging.saved_template(appointment.tenant_id, OWNER, kind, channel)
        local = appointment.starts_at.astimezone(zone(appointment.time_zone))
        until = appointment.ends_at.astimezone(zone(appointment.time_zone))
        values = {
            "appointment_date": f"{local:%A, %B} {local.day}",
            "appointment_time": f"{local:%I:%M %p} to {until:%I:%M %p}".replace(" 0", " "),
        }
        body = render(definition, saved.body if saved else "", values)
        try:
            await self._messaging.send(
                Outgoing(
                    tenant_id=appointment.tenant_id,
                    channel=channel,
                    contact_id=appointment.contact_id,
                    address=address,
                    body=body,
                    purpose=definition.purpose,
                    module=OWNER,
                    idempotency_key=f"scheduling:{kind}:{appointment.id}",
                    record_type=APPOINTMENT_RECORD,
                    record_id=appointment.id,
                    template_key=kind,
                    template_version=saved.version if saved else 0,
                    audience="contact",
                    key=f"{kind}:{appointment.id}",
                )
            )
        except OutsideSystemError:
            log.info("scheduling.notice_not_sent", appointment_id=str(appointment.id), kind=kind)
        return True


class UnconfirmedNeedsYou:
    """A "Needs you" item on the appointment, kept by `workqueue`. A person closes it once
    the appointment is confirmed, moved or cancelled."""

    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def raise_unconfirmed(self, appointment: Appointment, summary: str) -> None:
        await self._work.raise_item(
            WorkItem(
                id=uuid4(),
                tenant_id=appointment.tenant_id,
                kind=UNCONFIRMED,
                record_type=APPOINTMENT_RECORD,
                record_id=appointment.id,
                summary=summary,
                raised_by="reminders",
                raised_by_module=OWNER,
                opened_at=utcnow(),
                details={"appointment_id": str(appointment.id)},
                source="scheduling",
            )
        )


def scheduling_service(session: AsyncSession) -> SchedulingService:
    """Scheduling on a tenant's session, sending nothing: what a module's own port is
    wired to when it sends its own messages."""
    return SchedulingService(
        SqlSchedulingStore(session),
        TenantBranches(session),
        watchers=(AppointmentHl7Feed(session),),
    )


def scheduling_with(session: AsyncSession, messaging: MessagingService) -> SchedulingService:
    """Scheduling on a tenant's session, with its confirmations and reminders sent by this
    messaging, and its "Needs you" items raised in the work queue."""
    return SchedulingService(
        SqlSchedulingStore(session),
        TenantBranches(session),
        notices=AppointmentNotices(session, messaging),
        queue=UnconfirmedNeedsYou(session),
        self_alerting=SELF_ALERTING,
        watchers=(AppointmentHl7Feed(session),),
    )


_INTAKE_STATUS: dict[str, IntakeStatus] = {
    "requested": "requested",
    "booked": "confirmed",
    "confirmed": "confirmed",
    "en_route": "confirmed",
    "done": "confirmed",
}


def intake_appointment(appointment: Appointment) -> IntakeAppointment:
    """A scheduling appointment as Intake sees a setup time."""
    return IntakeAppointment(
        id=appointment.id,
        tenant_id=appointment.tenant_id,
        case_id=appointment.record_id,
        kind="home" if appointment.mode == "delivery" else "clinic",
        starts_at=appointment.starts_at,
        ends_at=appointment.ends_at,
        status=_INTAKE_STATUS.get(appointment.status, "cancelled"),
        requested_at=appointment.created_at,
        reminder=appointment.reminder,
        address=appointment.address,
        decided_at=appointment.decided_at,
        decided_by=appointment.decided_by,
        contact_id=appointment.contact_id,
        order_id=appointment.order_id,
    )


class IntakeAppointments:
    """Intake's setup times, kept by `scheduling` as appointments on the Intake case. A
    patient's request comes from the secure link and is a request with no resource, which
    Intake confirms itself (it sends its own messages and raises its own item). A person's
    "confirm" and "not this time", and a request replaced by a new one, are status moves
    with history."""

    def __init__(self, scheduling: SchedulingService) -> None:
        self._scheduling = scheduling

    async def add(self, appointment: IntakeAppointment) -> None:
        await self._scheduling.book(
            appointment.tenant_id,
            BookingDraft(
                id=appointment.id,
                record_type=INTAKE_CASE,
                record_id=appointment.case_id,
                starts_at=appointment.starts_at,
                ends_at=appointment.ends_at,
                mode="delivery" if appointment.kind == "home" else "in_person",
                order_id=appointment.order_id,
                contact_id=appointment.contact_id,
                address=appointment.address,
                purpose="setup",
                reminder=appointment.reminder,
                notify=False,
                status="confirmed" if appointment.status == "confirmed" else None,
                source="intake",
                requested_at=appointment.requested_at,
            ),
            Booker(origin="public_link", module="intake"),
        )

    async def save(self, appointment: IntakeAppointment) -> None:
        current = await self._scheduling.appointment(appointment.tenant_id, appointment.id)
        if intake_appointment(current).status == appointment.status:
            return
        by = Booker(
            origin="person" if appointment.decided_by else "public_link",
            user_id=appointment.decided_by,
            module="intake",
        )
        if appointment.status == "confirmed":
            await self._scheduling.move(appointment.tenant_id, appointment.id, "confirmed", by)
            return
        reason = (
            "A person did not take the time the patient asked for"
            if appointment.decided_by
            else "The patient asked for another time"
        )
        await self._scheduling.move(appointment.tenant_id, appointment.id, "cancelled", by, reason)

    async def of_case(self, tenant_id: UUID, case_id: UUID) -> list[IntakeAppointment]:
        found = await self._scheduling.of_record(tenant_id, INTAKE_CASE, case_id)
        return [intake_appointment(a) for a in found]

    async def taken(self, tenant_id: UUID, start: datetime, end: datetime) -> list[datetime]:
        return await self._scheduling.starts_between(tenant_id, INTAKE_CASE, start, end)


def intake_appointments(session: AsyncSession) -> IntakeAppointments:
    """Intake's port to its setup times on a tenant's session."""
    return IntakeAppointments(scheduling_service(session))


class OrderSchedule:
    """What the order checks read of an order's appointments, asked of `scheduling`."""

    def __init__(self, session: AsyncSession) -> None:
        self._scheduling = scheduling_service(session)

    async def appointment_booked(self, tenant_id: UUID, order_id: UUID) -> bool:
        return bool(await self._scheduling.kept_for_order(tenant_id, order_id))

    async def delivery_booked(self, tenant_id: UUID, order_id: UUID) -> bool:
        found = await self._scheduling.kept_for_order(tenant_id, order_id)
        return any(a.mode == "delivery" for a in found)

    async def delivery_appointment(
        self, tenant_id: UUID, order_id: UUID, appointment_id: UUID
    ) -> bool:
        found = await self._scheduling.kept_for_order(tenant_id, order_id)
        return any(a.id == appointment_id and a.mode == "delivery" for a in found)

    async def delivery_address(self, order: Order) -> str:
        """Where the order goes: the address of its latest delivery appointment booked,
        else ""."""
        found = await self._scheduling.kept_for_order(order.tenant_id, order.id)
        deliveries = sorted(
            (a for a in found if a.mode == "delivery" and a.address), key=lambda a: a.starts_at
        )
        return deliveries[-1].address if deliveries else ""
