"""Workflows' message templates, as the host registers them with `messaging`: the words a
stage message uses when its rule has none of its own, by text and by email. Their purpose is
care, so the contact's consent is asked and the quiet hours are kept. No merge field names
the contact or a health detail."""

from __future__ import annotations

from connect.modules.messaging.domain.templates import TemplateDef
from connect.modules.workflows.domain.messages import FIELDS

OWNER = "workflows"
KEY = "stage_change"

_KNOWN = {
    "stage": "The stage the record entered",
    "previous_stage": "The stage it left",
    "record": "The kind of record, such as order",
}
_SAMPLE = {"stage": "Delivered", "previous_stage": "Open", "record": "order"}


def stage_template(channel: str) -> TemplateDef:
    stop = channel == "text"
    return TemplateDef(
        owner=OWNER,
        key=KEY,
        channel=channel,
        label="A record entered a stage",
        audience="contact",
        built_in="Your {record} is now {stage}." + (" Reply STOP to opt out." if stop else ""),
        fields=FIELDS,
        known=_KNOWN,
        refusal="Workflow messages may not use {field}",
        owner_name="Workflows",
        purpose="care",
        needs_stop=stop,
        sample=_SAMPLE,
    )


TEMPLATES: tuple[TemplateDef, ...] = (stage_template("text"), stage_template("email"))
"""Workflows' templates, as the host registers them with `messaging`."""
