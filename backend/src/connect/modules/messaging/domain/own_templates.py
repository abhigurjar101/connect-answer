"""Messaging's own wording: the answers to STOP, START and HELP, and the text that carries
a document's secure link. Each is a reply the person asked for (transactional), so it goes
without channel consent, never to someone marked do not contact. A client changes the
words on the templates screen like any other module's."""

from __future__ import annotations

from connect.modules.messaging.domain.templates import TemplateDef

OWNER = "messaging"
HELP_REPLY = "help_reply"
STOP_REPLY = "stop_reply"
START_REPLY = "start_reply"
DOCUMENT_LINK = "document_link"

_KNOWN = {"link": "The secure link", "until": "The day the link stops working"}
"""No field names the document or the contact: a text may be read by anyone holding the
phone."""
_SAMPLE = {"link": "https://example.test/d/abc123", "until": "December 9"}


def _reply(key: str, label: str, built_in: str) -> TemplateDef:
    return TemplateDef(
        owner=OWNER,
        key=key,
        channel="text",
        label=label,
        audience="contact",
        built_in=built_in,
        fields=(),
        known=_KNOWN,
        refusal="This answer may not use {field}",
        owner_name="Messaging",
        purpose="transactional",
    )


TEMPLATES: tuple[TemplateDef, ...] = (
    _reply(
        HELP_REPLY,
        "Answer to HELP",
        "For help with your order, call us at the number on your paperwork. Reply STOP to"
        " stop texts.",
    ),
    _reply(
        STOP_REPLY,
        "Answer to STOP",
        "You will get no more texts from us. Reply START to get them again.",
    ),
    _reply(START_REPLY, "Answer to START", "You will get our texts again. Reply STOP to stop."),
    TemplateDef(
        owner=OWNER,
        key=DOCUMENT_LINK,
        channel="text",
        label="A document by secure link",
        audience="contact",
        built_in="Here is the document from us: {link} The link works until {until}.",
        fields=("link", "until"),
        known=_KNOWN,
        refusal="This text may not use {field}",
        owner_name="Messaging",
        purpose="transactional",
        sample=_SAMPLE,
    ),
)
"""Messaging's own templates, always registered."""
