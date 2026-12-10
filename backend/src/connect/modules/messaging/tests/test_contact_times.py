"""When a contact prefers to be texted or called. Invented people only.

- A window runs in the contact's time zone, across midnight when it starts later than it
  ends, on some weekdays or every day.
- A care or marketing text outside it waits for its next start; a transactional one goes.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from connect.modules.messaging.domain.contact_times import (
    ContactTimes,
    clean_contact_times,
    wait_for_contact,
)
from connect.modules.messaging.domain.messages import Reach
from connect.modules.messaging.tests.test_messaging import NOW, PERSON, PHONE, TENANT, USER, Rig
from connect.platform.common.errors import NotFoundError, ValidationError

# NOW is Monday 23 November 2026, 10:00 in New York.


class MemoryTimes:
    def __init__(self) -> None:
        self.kept: dict[UUID, ContactTimes] = {}

    async def contact_times(self, tenant_id: UUID, contact_id: UUID) -> ContactTimes | None:
        return self.kept.get(contact_id)

    async def save_contact_times(self, tenant_id: UUID, times: ContactTimes) -> None:
        self.kept[times.contact_id] = times

    async def clear_contact_times(self, tenant_id: UUID, contact_id: UUID) -> None:
        self.kept.pop(contact_id, None)


def test_times_are_cleaned() -> None:
    assert clean_contact_times("09:00", "12:30", [5, 1, 1]) == ("09:00", "12:30", (1, 5))
    with pytest.raises(ValidationError, match="HH:MM"):
        clean_contact_times("9", "12:30", [])
    assert clean_contact_times("09:00", "12:00", list(range(1, 8)))[2] == ()
    with pytest.raises(ValidationError):
        clean_contact_times("09:00", "09:00", [])
    with pytest.raises(ValidationError, match="weekday"):
        clean_contact_times("09:00", "10:00", [8])


def test_a_window_waits_for_its_next_start() -> None:
    zone = "America/New_York"
    morning = ContactTimes(contact_id=PERSON, starts="09:00", ends="12:00")
    assert wait_for_contact(NOW, morning, zone) is None
    evening = ContactTimes(contact_id=PERSON, starts="17:00", ends="20:00")
    assert wait_for_contact(NOW, evening, zone) == datetime(2026, 11, 23, 22, 0, tzinfo=UTC)
    # Only on Wednesdays.
    wednesday = ContactTimes(contact_id=PERSON, starts="09:00", ends="12:00", days=(3,))
    assert wait_for_contact(NOW, wednesday, zone) == datetime(2026, 11, 25, 14, 0, tzinfo=UTC)
    # Across midnight: Sunday 22:00 to Monday 11:00 covers Monday 10:00.
    night = ContactTimes(contact_id=PERSON, starts="22:00", ends="11:00", days=(7,))
    assert wait_for_contact(NOW, night, zone) is None
    assert night.text == "Sun, 22:00 to 11:00"


async def test_a_care_text_waits_for_the_contacts_times() -> None:
    rig = Rig(reach=Reach(found=True, text=True, phone=PHONE, time_zone="America/New_York"))
    times = MemoryTimes()
    rig.service._contact_times = times  # pyright: ignore[reportPrivateUsage]
    saved = await rig.service.save_contact_times(
        TENANT, by=USER, contact_id=PERSON, starts="17:00", ends="20:00"
    )
    assert saved.updated_by == USER
    held = await rig.service.send(rig.out())
    assert (held.status, held.not_before) == (
        "scheduled",
        datetime(2026, 11, 23, 22, 0, tzinfo=UTC),
    )
    reply = await rig.service.send(rig.out(purpose="transactional", idempotency_key="k2"))
    assert reply.status == "queued"
    rig.clock = NOW + timedelta(hours=7, minutes=1)
    assert await rig.service.send_due(TENANT) == 1
    assert (await rig.service.existing(TENANT, held.id)).status == "queued"
    await rig.service.clear_contact_times(TENANT, PERSON)
    assert await rig.service.contact_times(TENANT, PERSON) is None
    with pytest.raises(NotFoundError):
        await rig.service.save_contact_times(
            TENANT, by=USER, contact_id=UUID(int=7), starts="09:00", ends="10:00"
        )
