"""Vendor-neutral integration ports.

Modules depend on these protocols. Vendor packages live beside them and are
constructed by the hosts.
"""

from typing import Protocol


class ObjectStore(Protocol):
    def put(self, *, key: str, data: bytes, content_type: str) -> str: ...

    def get(self, *, key: str) -> bytes: ...


class EmailSender(Protocol):
    def send(self, *, to: str, subject: str, body: str) -> str: ...


class Telephony(Protocol):
    def place_call(self, *, to: str, from_number: str) -> str: ...


class Payments(Protocol):
    def charge(self, *, amount_cents: int, currency: str, reference: str) -> str: ...
