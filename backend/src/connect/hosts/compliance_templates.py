"""Compliance's message templates, as the host registers them with `messaging`: the
coaching message, by text and by email. Its purpose is care, so the contact's consent is
asked and the quiet hours are kept. It names no device, no usage and no health detail:
only that the client would like to help."""

from __future__ import annotations

from connect.modules.compliance.domain.rules import OWNER
from connect.modules.messaging.domain.templates import TemplateDef

COACHING = "coaching"
_BUILT_IN = (
    "We would like to help you get the most from your equipment. Reply or call us and we"
    " will talk it through with you."
)


def coaching_template(channel: str) -> TemplateDef:
    stop = channel == "text"
    return TemplateDef(
        owner=OWNER,
        key=COACHING,
        channel=channel,
        label="Compliance: coaching",
        audience="contact",
        built_in=_BUILT_IN + (" Reply STOP to opt out." if stop else ""),
        fields=(),
        known={},
        refusal="Compliance's messages may not use {field}",
        owner_name="Compliance",
        purpose="care",
        needs_stop=stop,
    )


TEMPLATES: tuple[TemplateDef, ...] = tuple(coaching_template(c) for c in ("text", "email"))
"""Compliance's templates, as the host registers them with `messaging`."""
