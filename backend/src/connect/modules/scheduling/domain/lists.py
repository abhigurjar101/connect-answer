"""The lists of values scheduling owns, kept by the shared `reference` module under the
owner "scheduling". Scheduling imports no other module, so the host turns `LISTS` into
the reference module's list definitions and adds them to the registry at start-up.

The old Calendar asked for a reason when an appointment was cancelled and when an event
(working hours, a break or leave) was added. Their values were in the existing database
and were not shared, so both start with common values a client may change. The chosen
reason's name is written at the front of the reason the appointment or event keeps.
"""

from __future__ import annotations

from dataclasses import dataclass

OWNER = "scheduling"
GROUP = "Calendar"


@dataclass(frozen=True, slots=True)
class ListText:
    key: str
    label: str
    values: str
    """`CODE=Label; CODE=Label`."""


LISTS: tuple[ListText, ...] = (
    ListText(
        "cancel_reason",
        "Appointment cancel reason",
        "PATREQ=Patient request; PATILL=Patient ill or in hospital; NOAUTH=No authorization; "
        "NOSTOCK=Equipment not available; RESCH=Moved to another day; DUP=Booked twice; "
        "OTH=Other",
    ),
    ListText(
        "event_reason",
        "Calendar event reason",
        "VAC=Vacation; SICK=Sick; TRAIN=Training; MEET=Meeting; LUNCH=Lunch; "
        "EXTRA=Extra hours; OTH=Other",
    ),
)

KEYS: frozenset[str] = frozenset(item.key for item in LISTS)
