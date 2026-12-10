"""The rules of a template: which merge fields it may use, how long it may be on its channel,
and how it is filled.

A template is text with merge fields in braces, such as `{first_name}`. Each module that
sends registers its templates (`TemplateDef`): the key, the channel, the fields the module
knows, the fields this one may use and the built-in wording. A client's own wording is a
`Template`; an empty body means the built-in wording, and each save is a new version, so a
sent message can say which wording it used.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

Purpose = Literal["transactional", "care", "marketing"]
"""Why a message is sent. `transactional` is a reply the person asked for (the link they
asked for, a one-time code, the confirmation of a time they booked); `care` is about the
person's own service (an order update, a reminder); `marketing` is anything else."""
PURPOSES: tuple[Purpose, ...] = ("transactional", "care", "marketing")

TemplateSource = Literal["person", "intake", "legacy"]

CHANNEL_LIMIT: dict[str, int] = {
    "text": 1600,
    "email": 1600,
    "fax": 1600,
    "voice": 1600,
    "document": 8000,
}
"""The longest wording each channel takes. A document to sign or a letter may be longer
than a message."""

_FIELD = re.compile(r"\{([^{}]*)\}")


@dataclass(frozen=True, slots=True)
class TemplateDef:
    """One template a module registers: its key on one channel, with its rules."""

    owner: str
    """The module that sends it, such as `intake`."""
    key: str
    channel: str
    label: str
    audience: str
    """Who it goes to, in the owner's words: `patient`, `doctor`, `payer`."""
    built_in: str
    fields: tuple[str, ...]
    """The merge fields this template may use."""
    known: Mapping[str, str]
    """Every merge field the owner knows, with its label."""
    refusal: str
    """Said of a known field this template may not use; `{field}` is the field."""
    owner_name: str
    """How the owner is named in a refusal: `Intake`."""
    fallback: Mapping[str, str] = field(default_factory=dict[str, str])
    """What a field says when there is no value for it."""
    purpose: Purpose = "care"
    needs_stop: bool = False
    """A text that must say how to stop: Reply STOP."""
    sample: Mapping[str, str] = field(default_factory=dict[str, str])
    """Made-up values for the owner's merge fields, so a screen can show the wording filled
    before it is saved. Never a real person's."""

    @property
    def sample_values(self) -> dict[str, str]:
        """The made-up values of the fields this template may use."""
        return {name: self.sample[name] for name in self.fields if name in self.sample}

    @property
    def limit(self) -> int:
        return CHANNEL_LIMIT.get(self.channel, CHANNEL_LIMIT["text"])


@dataclass(frozen=True, slots=True)
class Template:
    """A client's wording for one template on one channel."""

    tenant_id: UUID
    owner: str
    key: str
    channel: str
    body: str
    """Empty means the built-in wording."""
    version: int
    """Goes up by one on each save."""
    updated_at: datetime
    updated_by: UUID | None = None
    source: TemplateSource = "person"
    legacy_id: str | None = None
    """The wording's id in the existing product. Never shown in a browser."""


def fields_in(body: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(match.strip() for match in _FIELD.findall(body)))


def clean_body(definition: TemplateDef, body: str) -> str:
    """Refuse wording that is too long for its channel, uses a field the owner does not
    know, or a field this template may not use; a text that must say how to stop and does
    not is refused too. Empty is the built-in wording."""
    text = body.replace("\r\n", "\n").strip()
    limit = definition.limit
    if len(text) > limit:
        raise ValidationError(f"keep the wording under {limit} characters")
    if text.count("{") != text.count("}"):
        raise ValidationError("a merge field needs both braces, like {first_name}")
    allowed = set(definition.fields)
    for name in fields_in(text):
        if name not in definition.known:
            raise ValidationError(f"{{{name}}} is not a merge field {definition.owner_name} knows")
        if name not in allowed:
            raise ValidationError(definition.refusal.format(field=f"{{{name}}}"))
    if definition.needs_stop and text and "STOP" not in text.upper():
        raise ValidationError(f"a text to a {definition.audience} must say how to stop: Reply STOP")
    return text


def render(definition: TemplateDef, body: str, values: Mapping[str, str]) -> str:
    """The message with its fields filled. Only allowed fields are filled; a field with no
    value takes its fallback words."""
    wording = body or definition.built_in
    allowed = set(definition.fields)

    def fill(match: re.Match[str]) -> str:
        name = match[1].strip()
        if name not in allowed:
            return ""
        return values.get(name, "") or definition.fallback.get(name, "")

    return _FIELD.sub(fill, wording)


def next_version(before: Template | None) -> int:
    return (before.version if before else 0) + 1


# ---- text segments ---------------------------------------------------------------------

_GSM = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
_GSM_EXTRA = set("^{}\\[~]|€\f")


@dataclass(frozen=True, slots=True)
class Segments:
    characters: int
    segments: int
    unicode: bool
    """True when a character outside the plain text alphabet makes every segment shorter."""


def segments(text: str) -> Segments:
    """How many text messages this is. The plain alphabet fits 160 characters in one
    message and 153 in each part of a longer one; with any other character, 70 and 67."""
    if all(character in _GSM or character in _GSM_EXTRA for character in text):
        units = sum(2 if character in _GSM_EXTRA else 1 for character in text)
        count = 1 if units <= 160 else math.ceil(units / 153)
        return Segments(len(text), count if text else 0, False)
    units = sum(2 if ord(character) > 0xFFFF else 1 for character in text)
    count = 1 if units <= 70 else math.ceil(units / 67)
    return Segments(len(text), count, True)
