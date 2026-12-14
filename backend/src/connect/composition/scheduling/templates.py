"""Scheduling's message templates, as the host registers them with `messaging`: a
confirmation and a reminder, by text and by email. Their purpose is care, so the
contact's consent is asked and the quiet hours are kept. No merge field names the contact
or the record."""

from __future__ import annotations

from connect.modules.messaging.domain.templates import TemplateDef
from connect.modules.scheduling.application.ports import NoticeKind

OWNER = "scheduling"

_FIELDS = ("appointment_date", "appointment_time")
_KNOWN = {"appointment_date": "Appointment date", "appointment_time": "Appointment time"}
_BUILT_IN: dict[NoticeKind, str] = {
    "confirmation": "Your appointment is booked for {appointment_date}, {appointment_time}.",
    "reminder": "A reminder of your appointment on {appointment_date}, {appointment_time}.",
}


def notice_template(kind: NoticeKind, channel: str) -> TemplateDef:
    stop = channel == "text"
    return TemplateDef(
        owner=OWNER,
        key=kind,
        channel=channel,
        label="Appointment confirmation" if kind == "confirmation" else "Appointment reminder",
        audience="contact",
        built_in=_BUILT_IN[kind] + (" Reply STOP to opt out." if stop else ""),
        fields=_FIELDS,
        known=_KNOWN,
        refusal="Scheduling's messages may not use {field}",
        owner_name="Scheduling",
        purpose="care",
        needs_stop=stop,
    )


TEMPLATES: tuple[TemplateDef, ...] = tuple(
    notice_template(kind, channel)
    for kind in ("confirmation", "reminder")
    for channel in ("text", "email")
)
"""Scheduling's templates, as the host registers them with `messaging`."""
