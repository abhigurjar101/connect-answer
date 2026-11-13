"""Server-sent event framing for the chat stream."""

import json

from connect.modules.concierge.application.events import ChatEvent


def encode_frame(event: ChatEvent) -> str:
    """One frame: `event: <name>`, `data: <json>`, then a blank line."""
    return f"event: {event.name}\ndata: {json.dumps(dict(event.data))}\n\n"
