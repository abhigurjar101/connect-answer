"""Events a chat sends to the visitor's page."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ChatEvent:
    name: str
    data: Mapping[str, object]

    @classmethod
    def delta(cls, text: str) -> ChatEvent:
        return cls("delta", {"text": text})

    @classmethod
    def action(cls, section: str) -> ChatEvent:
        return cls("action", {"section": section})

    @classmethod
    def lead_saved(cls) -> ChatEvent:
        return cls("lead_saved", {})

    @classmethod
    def slots(cls, labels: Sequence[str]) -> ChatEvent:
        return cls("slots", {"slots": [{"label": label} for label in labels]})

    @classmethod
    def booked(cls, label: str) -> ChatEvent:
        return cls("booked", {"label": label})

    @classmethod
    def error(cls, message: str) -> ChatEvent:
        return cls("error", {"message": message})

    @classmethod
    def done(cls) -> ChatEvent:
        return cls("done", {})
