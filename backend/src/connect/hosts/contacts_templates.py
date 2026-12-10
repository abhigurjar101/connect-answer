"""Contacts' message templates, as the host registers them with `messaging`: the birthday
greeting by text and by email. It goes only with the person's consent to the channel (a
greeting is not about their care, so it is sent as marketing). It names nobody but the
first name the person gave."""

from __future__ import annotations

from connect.modules.messaging.domain.templates import TemplateDef

OWNER = "contacts"
BIRTHDAY = "birthday"
_KNOWN = {"first_name": "The person's first name", "organization": "Your organization's name"}
_TEXT = "Happy birthday, {first_name}! Best wishes from all of us at {organization}."


def birthday_template(channel: str) -> TemplateDef:
    stop = channel == "text"
    return TemplateDef(
        owner=OWNER,
        key=BIRTHDAY,
        channel=channel,
        label="Contacts: birthday greeting",
        audience="contact",
        built_in=_TEXT + (" Reply STOP to opt out." if stop else ""),
        fields=("first_name", "organization"),
        known=_KNOWN,
        refusal="The birthday greeting may not use {field}",
        owner_name="Contacts",
        purpose="marketing",
        needs_stop=stop,
        sample={"first_name": "Testa", "organization": "Sample Medical Supply"},
    )


TEMPLATES: tuple[TemplateDef, ...] = (birthday_template("text"), birthday_template("email"))
