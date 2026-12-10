"""Video visits on the local fake rooms: started from a patient or an appointment, the
patient's link (sent or shown), joining, ending, and off without the vendor. Made-up
people; nothing leaves the machine."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import pytest

from connect.integrations.video.fake import FakeVideoRooms
from connect.modules.portal.application.links import SecureLinkService
from connect.modules.portal.application.ports import OnFile
from connect.modules.portal.application.video import VideoVisits
from connect.modules.portal.domain.video import VideoVisit
from connect.modules.portal.tests.fakes import MemoryLinks
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)

TENANT = UUID(int=1)
STAFF = UUID(int=2)
PATIENT = UUID(int=3)
APPOINTMENT = UUID(int=4)
NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


class MemoryVisits:
    def __init__(self) -> None:
        self.rows: dict[UUID, VideoVisit] = {}

    async def add(self, visit: VideoVisit) -> None:
        self.rows[visit.id] = visit

    async def save(self, visit: VideoVisit) -> None:
        self.rows[visit.id] = replace(visit)

    async def get(self, tenant_id: UUID, visit_id: UUID) -> VideoVisit | None:
        return self.rows.get(visit_id)

    async def of_contact(
        self, tenant_id: UUID, contact_id: UUID, *, limit: int
    ) -> list[VideoVisit]:
        return [v for v in self.rows.values() if v.contact_id == contact_id][:limit]

    async def of_appointment(self, tenant_id: UUID, appointment_id: UUID) -> list[VideoVisit]:
        return [v for v in self.rows.values() if v.appointment_id == appointment_id]


class Patients:
    async def on_file(self, tenant_id: UUID, contact_id: UUID) -> OnFile:
        if contact_id != PATIENT:
            return OnFile(found=False)
        return OnFile(found=True, text="5550100123", email="")


class Sent:
    def __init__(self) -> None:
        self.links: list[tuple[str, str, str]] = []

    async def send_link(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        kind: str,
        address: str,
        url: str,
        visit_id: UUID,
        by: UUID,
    ) -> bool:
        self.links.append((kind, address, url))
        return True


def _visits(
    *, rooms: FakeVideoRooms | None = None, on: bool = True
) -> tuple[VideoVisits, MemoryVisits, Sent, FakeVideoRooms]:
    store, sent = MemoryVisits(), Sent()
    fake = rooms or FakeVideoRooms()
    counter = iter(range(100, 10_000))
    service = VideoVisits(
        store,
        fake if on else None,
        SecureLinkService(MemoryLinks()),
        Patients(),
        sent,
        join_url=lambda t: f"https://app.example.test/p/video/{t}",
        simulated=True,
        clock=lambda: NOW,
        new_id=lambda: UUID(int=next(counter)),
    )
    return service, store, sent, fake


async def test_a_visit_from_an_appointment_with_the_link_sent_by_text() -> None:
    service, store, sent, fake = _visits()
    started = await service.start(
        TENANT, STAFF, PATIENT, appointment_id=APPOINTMENT, send_by="text"
    )
    assert started.sent and sent.links[0][0:2] == ("text", "5550100123")
    assert started.link.startswith(f"https://app.example.test/p/video/{TENANT}#t=")
    assert str(PATIENT) not in started.visit.room_name  # no patient detail at the vendor
    assert [v.id for v in await service.visits(TENANT, appointment_id=APPOINTMENT)] == [
        started.visit.id
    ]
    with pytest.raises(ConflictError):
        await service.start(TENANT, STAFF, PATIENT)

    token = started.link.split("#t=")[1]
    joined = await service.patient_join(TENANT, token)
    assert joined.room == started.visit.room_name and joined.simulated
    assert store.rows[started.visit.id].joined_at == NOW
    staff = await service.staff_join(TENANT, STAFF, started.visit.id)
    assert staff.identity.startswith("staff-")

    ended = await service.end(TENANT, STAFF, started.visit.id)
    assert ended.status == "ended" and ended.ended_by == STAFF
    assert started.visit.room_id in fake.closed
    with pytest.raises(NotFoundError):
        await service.patient_join(TENANT, token)
    with pytest.raises(ConflictError):
        await service.staff_join(TENANT, STAFF, started.visit.id)


async def test_a_new_link_stops_the_old_one() -> None:
    service, _, _, _ = _visits()
    started = await service.start(TENANT, STAFF, PATIENT)
    assert not started.sent
    again = await service.send_again(TENANT, STAFF, started.visit.id)
    with pytest.raises(NotFoundError):
        await service.patient_join(TENANT, started.link.split("#t=")[1])
    assert (await service.patient_join(TENANT, again.link.split("#t=")[1])).room


async def test_refusals() -> None:
    service, _, _, _ = _visits()
    with pytest.raises(NotFoundError):
        await service.start(TENANT, STAFF, UUID(int=99))
    with pytest.raises(ValidationError, match="email"):
        await service.start(TENANT, STAFF, PATIENT, send_by="email")
    with pytest.raises(ValidationError):
        await service.visits(TENANT)
    with pytest.raises(NotFoundError):
        await service.patient_join(TENANT, "not-a-real-token-at-all")

    off, _, _, _ = _visits(on=False)
    assert off.available is False
    with pytest.raises(ServiceUnavailableError, match="Twilio Video"):
        await off.start(TENANT, STAFF, PATIENT)
