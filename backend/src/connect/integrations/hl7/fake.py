"""A local stand-in for a partner's HL7 feed. No network: what is sent is kept, and each
message is answered with `AA` and its control id, unless the connection is named in
`refuse_next` (answered `AR`), `error_next` (`AE`) or `fail_next` (no answer). One state
per process.
"""

from __future__ import annotations

from threading import Lock
from uuid import UUID

from connect.integrations.ports import Hl7Endpoint, NoAnswer

NAME = "hl7"


def _control_id(message: str) -> tuple[str, str]:
    first = message.lstrip().replace("\n", "\r").split("\r", 1)[0]
    if not first.startswith("MSH") or len(first) < 4:
        return "", ""
    parts = first.split(first[3])
    trigger = parts[8].split(parts[1][0])[1] if len(parts) > 8 and parts[1] else ""
    return (parts[9] if len(parts) > 9 else ""), trigger


class FakeHl7Transport:
    def __init__(self) -> None:
        self._lock = Lock()
        self._sent: dict[UUID, list[str]] = {}
        self.refuse_next: set[UUID] = set()
        self.error_next: set[UUID] = set()
        self.fail_next: set[UUID] = set()

    def sent(self, connection_id: UUID) -> list[str]:
        with self._lock:
            return list(self._sent.get(connection_id, []))

    def send(self, endpoint: Hl7Endpoint, message: str) -> str:
        key = endpoint.connection_id
        with self._lock:
            if key in self.fail_next:
                self.fail_next.discard(key)
                raise NoAnswer("the partner did not answer")
            self._sent.setdefault(key, []).append(message)
            code = "AA"
            if key in self.refuse_next:
                self.refuse_next.discard(key)
                code = "AR"
            elif key in self.error_next:
                self.error_next.discard(key)
                code = "AE"
        control, trigger = _control_id(message)
        words = {"AA": "", "AR": "refused by the partner", "AE": "the partner could not apply it"}
        return (
            f"MSH|^~\\&|FAKE|FAKE|CONNECT||20261203000000+0000||ACK^{trigger}^ACK|"
            f"FAKE-{control}|P|2.5.1\rMSA|{code}|{control}|{words[code]}\r"
        )
