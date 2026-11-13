"""Chat history rules for the public concierge."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from connect.modules.concierge.domain.contact import UNREADABLE_MESSAGE
from connect.modules.concierge.domain.errors import ConciergeInputError

Role = Literal["user", "assistant"]

MAX_MESSAGES = 30
MAX_USER_CHARS = 2000
MAX_ASSISTANT_CHARS = 4000


@dataclass(frozen=True, slots=True)
class ChatMessage:
    role: Role
    content: str


def validate_history(messages: Sequence[tuple[str, str]]) -> list[ChatMessage]:
    """Clean `(role, content)` pairs sent by the browser.

    Content is trimmed and cut to the role's limit. Empty messages are dropped.
    The first and last remaining messages must come from the visitor.
    """
    if not 1 <= len(messages) <= MAX_MESSAGES:
        raise ConciergeInputError(UNREADABLE_MESSAGE)
    cleaned: list[ChatMessage] = []
    for role, content in messages:
        if role == "user":
            text = content.strip()[:MAX_USER_CHARS]
            if text:
                cleaned.append(ChatMessage(role="user", content=text))
        elif role == "assistant":
            text = content.strip()[:MAX_ASSISTANT_CHARS]
            if text:
                cleaned.append(ChatMessage(role="assistant", content=text))
        else:
            raise ConciergeInputError(UNREADABLE_MESSAGE)
    if not cleaned or cleaned[0].role != "user" or cleaned[-1].role != "user":
        raise ConciergeInputError(UNREADABLE_MESSAGE)
    return cleaned
