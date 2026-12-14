"""Orders' message templates, as the host registers them with `messaging`: the
confirmations a person sends the contact from an order, by text and by email. Their
purpose is care, so the contact's consent is asked and the quiet hours are kept. No merge
field names the contact; the order number, the order date and the date needed are
filled in."""

from __future__ import annotations

from connect.modules.messaging.domain.templates import TemplateDef

OWNER = "orders"

KINDS: dict[str, str] = {
    "order_confirmation": "Order confirmation",
    "delivery_confirmation": "Delivery confirmation",
}
"""The confirmations a person may send from an order, and their names."""

_FIELDS = ("order_number", "order_date", "needed_date")
_KNOWN = {
    "order_number": "Order number",
    "order_date": "Order date",
    "needed_date": "Date needed",
}
_BUILT_IN: dict[str, str] = {
    "order_confirmation": "We have your order {order_number}. We will be in touch about"
    " the next step.",
    "delivery_confirmation": "Your order {order_number} is planned for {needed_date}. Call us"
    " if that day does not suit you.",
}


def confirmation_template(kind: str, channel: str) -> TemplateDef:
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
        refusal="Order confirmations may not use {field}",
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
    confirmation_template(kind, channel) for kind in KINDS for channel in ("text", "email")
)
"""Orders' templates, as the host registers them with `messaging`."""
