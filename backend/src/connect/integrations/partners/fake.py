"""A local stand-in for an outside system a client exchanges records with. No vendor, no
network call, no credential, no message format: a developer (or a test) puts messages and
files in with `put` and `put_file`, `receive` hands them out in order, and `send` keeps what
was sent. One state per process.

A message sent is taken unless its payload says `"refuse": true`; sending the same external
id again gives back the first outcome. A connection named in `fail_next` answers its next
call with `NoAnswer`, so a retry can be seen.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from threading import Lock

from connect.integrations.ports import (
    NoAnswer,
    NotConnected,
    PartnerBatch,
    PartnerFile,
    PartnerMessage,
    PartnerSendOutcome,
)

NAME = "fake"


@dataclass
class _Connection:
    inbound: list[PartnerMessage] = field(default_factory=list[PartnerMessage])
    files: dict[str, PartnerFile] = field(default_factory=dict[str, PartnerFile])
    sent: dict[str, PartnerSendOutcome] = field(default_factory=dict[str, PartnerSendOutcome])
    sent_messages: list[PartnerMessage] = field(default_factory=list[PartnerMessage])


class FakePartnerFeed:
    def __init__(self) -> None:
        self._lock = Lock()
        self._connections: dict[str, _Connection] = {}
        self.fail_next: set[str] = set()

    def _of(self, connection: str) -> _Connection:
        return self._connections.setdefault(connection, _Connection())

    def _failing(self, connection: str) -> None:
        if connection in self.fail_next:
            self.fail_next.discard(connection)
            raise NoAnswer("the partner system did not answer")

    # ---- what a developer or a test does ----------------------------------------------

    def put(self, connection: str, message: PartnerMessage) -> None:
        with self._lock:
            self._of(connection).inbound.append(message)

    def put_file(self, connection: str, reference: str, file: PartnerFile) -> None:
        with self._lock:
            self._of(connection).files[reference] = file

    def sent(self, connection: str) -> list[PartnerMessage]:
        with self._lock:
            return list(self._of(connection).sent_messages)

    # ---- the port ---------------------------------------------------------------------

    def receive(self, *, connection: str, after: str, limit: int) -> PartnerBatch:
        with self._lock:
            self._failing(connection)
            inbound = self._of(connection).inbound
            start = int(after) if after.isdigit() else 0
            found = inbound[start : start + max(1, limit)]
            return PartnerBatch(messages=tuple(found), cursor=str(start + len(found)))

    def send(self, *, connection: str, message: PartnerMessage) -> PartnerSendOutcome:
        with self._lock:
            self._failing(connection)
            state = self._of(connection)
            known = state.sent.get(message.external_id)
            if known is not None:
                return known
            reference = hashlib.sha256(f"{connection}|{message.external_id}".encode()).hexdigest()[
                :12
            ]
            if message.payload.get("refuse") is True:
                outcome = PartnerSendOutcome(accepted=False, detail="refused by the partner")
            else:
                outcome = PartnerSendOutcome(accepted=True, reference=f"FAKE-{reference.upper()}")
            state.sent[message.external_id] = outcome
            state.sent_messages.append(message)
            return outcome

    def file(self, *, connection: str, reference: str) -> PartnerFile:
        with self._lock:
            self._failing(connection)
            found = self._of(connection).files.get(reference)
        if found is None:
            raise NotConnected("the partner system has no file with that reference")
        return found
