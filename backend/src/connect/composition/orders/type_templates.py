"""Orders' status message templates, as the host registers them with `messaging`: what an
order type sends its contact when an order is put on hold, completed, cancelled or opened
again, by text and by email. Each order type chooses which template goes for which event
(the order type's Messages setup); the confirmations of `composition/orders/templates.py` may be
chosen too. Their purpose is care, so the contact's consent is asked and the quiet hours
are kept. No merge field names the contact or any medical detail."""

from __future__ import annotations

from connect.composition.orders.templates import KINDS as CONFIRMATION_KINDS
from connect.composition.orders.templates import OWNER, confirmation_template
from connect.modules.messaging.domain.templates import TemplateDef

KINDS: dict[str, str] = {
    "order_on_hold": "Order on hold",
    "order_completed": "Order completed",
    "order_cancelled": "Order cancelled",
    "order_reopened": "Order opened again",
}
"""The status messages an order type may send, and their names."""

_FIELDS = ("order_number", "order_date", "needed_date")
_KNOWN = {
    "order_number": "Order number",
    "order_date": "Order date",
    "needed_date": "Date needed",
}
_BUILT_IN: dict[str, str] = {
    "order_on_hold": "Your order {order_number} is waiting on something before we can go on."
    " We will be in touch.",
    "order_completed": "Your order {order_number} is complete. Call us with any questions.",
    "order_cancelled": "Your order {order_number} was cancelled. Call us if that is not what"
    " you expected.",
    "order_reopened": "We are working on your order {order_number} again. We will be in"
    " touch about the next step.",
}


def status_template(kind: str, channel: str) -> TemplateDef:
    stop = channel == "text"
    return TemplateDef(
        owner=OWNER,
        key=kind,
        channel=channel,
        label=KINDS[kind],
        audience="contact",
        built_in=_BUILT_IN[kind] + (" Reply STOP to opt out." if stop else ""),
        fields=_FIELDS,
        known=_KNOWN,
        refusal="Order messages may not use {field}",
        owner_name="Orders",
        purpose="care",
        needs_stop=stop,
        fallback={"needed_date": "the day we agree with you", "order_date": "today"},
        sample={
            "order_number": "ORD-000123",
            "order_date": "2026-12-01",
            "needed_date": "2026-12-05",
        },
    )


TEMPLATES: tuple[TemplateDef, ...] = tuple(
    status_template(kind, channel) for kind in KINDS for channel in ("text", "email")
)
"""The status templates, as the host registers them with `messaging`."""

TYPE_MESSAGE_KINDS: dict[str, str] = {**CONFIRMATION_KINDS, **KINDS}
"""Every orders template an order type may choose for an event."""


def type_message_template(kind: str, channel: str) -> TemplateDef:
    if kind in KINDS:
        return status_template(kind, channel)
    return confirmation_template(kind, channel)
