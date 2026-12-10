"""A local stand-in for a fax vendor, used only when `env == "local"` and a client chose a
vendor route without an account kept. No network call, no credential.

A developer (or a test) puts a received fax in with `put`; `fetch` hands it out once its
time has come; `send` keeps what was sent under its key and reports it delivered. One state
per process and vendor name.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from threading import Lock

from connect.integrations.fax.common import ReceivedFax, mail_of
from connect.integrations.ports import Attachment, DeliveryState, FaxAttachment, FaxMail


@dataclass
class _State:
    received: list[tuple[ReceivedFax, bytes]] = field(
        default_factory=list[tuple[ReceivedFax, bytes]]
    )
    handled: set[str] = field(default_factory=set[str])
    sent: dict[str, tuple[str, str]] = field(default_factory=dict[str, tuple[str, str]])


_STATES: dict[str, _State] = {}
_LOCK = Lock()


class SimulatedFaxVendor:
    """`FaxInbox` and `FaxSender` in memory, for a developer's machine."""

    def __init__(self, name: str) -> None:
        self.name = name
        with _LOCK:
            self._state = _STATES.setdefault(name, _State())

    configured = True

    def put(self, *, vendor_id: str, received_at: datetime, from_number: str, pdf: bytes) -> None:
        with _LOCK:
            self._state.received.append((ReceivedFax(vendor_id, received_at, from_number, 1), pdf))

    def fetch(self, *, after: datetime, limit: int) -> list[FaxMail]:
        with _LOCK:
            found = [fax for fax, _data in self._state.received if fax.received_at > after]
        found.sort(key=lambda fax: fax.received_at)
        return [mail_of(self.name, fax) for fax in found[:limit]]

    def files(self, mail: FaxMail) -> list[FaxAttachment]:
        with _LOCK:
            for fax, data in self._state.received:
                if fax.vendor_id == mail.ref:
                    return [FaxAttachment(mail.ref, f"{mail.ref}.pdf", "application/pdf", data)]
        return []

    def mark_handled(self, mail: FaxMail) -> None:
        with _LOCK:
            self._state.handled.add(mail.ref)

    def handled(self) -> frozenset[str]:
        with _LOCK:
            return frozenset(self._state.handled)

    def send(
        self,
        *,
        to_number: str,
        subject: str,
        body: str,
        idempotency_key: str,
        attachment: Attachment | None = None,
    ) -> str:
        with _LOCK:
            if idempotency_key not in self._state.sent:
                number = len(self._state.sent) + 1
                self._state.sent[idempotency_key] = (f"SIM-{self.name}-{number}", to_number)
            return self._state.sent[idempotency_key][0]

    def sent_reference(self, idempotency_key: str) -> str | None:
        with _LOCK:
            found = self._state.sent.get(idempotency_key)
        return found[0] if found else None

    def delivery_state(self, message_id: str) -> DeliveryState | None:
        return "delivered" if message_id.startswith(f"SIM-{self.name}-") else None
