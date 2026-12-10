"""A local stand-in for a push service: it keeps what it was asked to send and sends
nothing. A token in `gone` answers as a phone that no longer takes notices."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from threading import Lock

from connect.integrations.ports import PushMessage, PushTicket

NAME = "fake"


@dataclass
class FakePush:
    sent: list[PushMessage] = field(default_factory=list[PushMessage])
    gone: set[str] = field(default_factory=set[str])
    _lock: Lock = field(default_factory=Lock)

    async def send(self, messages: Sequence[PushMessage]) -> Sequence[PushTicket]:
        tickets: list[PushTicket] = []
        with self._lock:
            for at, message in enumerate(messages):
                if message.token in self.gone:
                    tickets.append(PushTicket(message.token, "gone"))
                    continue
                self.sent.append(message)
                tickets.append(PushTicket(message.token, "sent", f"fake-{len(self.sent)}-{at}"))
        return tickets
