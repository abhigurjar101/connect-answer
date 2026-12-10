"""Resupply's message templates, as the host registers them with `messaging`: the ask, by
text and by email, and the answers to a contact's text reply. The ask's purpose is care,
so the contact's consent is asked and the quiet hours are kept; an answer to a reply is
one the contact asked for (transactional). No merge field names the contact or the
order."""

from __future__ import annotations

from connect.modules.messaging.domain.templates import TemplateDef
from connect.modules.resupply.domain.programs import OWNER

ASK = "ask"
_FIELDS = ("supplies", "due_date", "link")
_KNOWN = {
    "supplies": "Supplies due",
    "due_date": "Date they are due",
    "link": "Link to answer online (added at the end when not placed)",
}
_BUILT_IN = (
    "It is time to reorder your supplies ({supplies}), due {due_date}. Reply or call us to"
    " say what you need, or if your address or insurance has changed."
)
_BUILT_IN_TEXT = (
    "It is time to reorder your supplies ({supplies}), due {due_date}. Reply 1 to send your"
    " usual supplies, 2 to wait, 3 if you need nothing this time. Call us if your address or"
    " insurance has changed."
)


def ask_template(channel: str) -> TemplateDef:
    stop = channel == "text"
    return TemplateDef(
        owner=OWNER,
        key=ASK,
        channel=channel,
        label="Resupply: what do you need?",
        audience="contact",
        built_in=(_BUILT_IN_TEXT + " Reply STOP to opt out.") if stop else _BUILT_IN,
        fields=_FIELDS,
        known=_KNOWN,
        refusal="Resupply's messages may not use {field}",
        owner_name="Resupply",
        purpose="care",
        needs_stop=stop,
    )


REPLY_CONFIRMED = "reply_confirmed"
REPLY_HELD = "reply_held"
REPLY_NOT_NOW = "reply_not_now"
REPLY_DECLINED = "reply_declined"
REPLY_NOT_UNDERSTOOD = "reply_not_understood"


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
        refusal="Resupply's messages may not use {field}",
        owner_name="Resupply",
        purpose="transactional",
    )


REPLIES: tuple[TemplateDef, ...] = (
    _reply(
        REPLY_CONFIRMED,
        "Resupply: answer when the order is made",
        "Thank you. Your supplies are on their way to being sent.",
    ),
    _reply(
        REPLY_HELD,
        "Resupply: answer when a person must look first",
        "Thank you. Someone from our team will check your order and be in touch.",
    ),
    _reply(
        REPLY_NOT_NOW,
        "Resupply: answer to 2 (wait)",
        "Thank you. We will ask again in a little while.",
    ),
    _reply(
        REPLY_DECLINED,
        "Resupply: answer to 3 (nothing this time)",
        "Thank you. We will not send anything this time.",
    ),
    _reply(
        REPLY_NOT_UNDERSTOOD,
        "Resupply: answer to a reply not understood",
        "Sorry, we did not understand. Reply 1 to send your usual supplies, 2 to wait, 3 if"
        " you need nothing this time, or call us.",
    ),
)

TEMPLATES: tuple[TemplateDef, ...] = (
    *(ask_template(c) for c in ("text", "email")),
    *REPLIES,
)
"""Resupply's templates, as the host registers them with `messaging`."""
