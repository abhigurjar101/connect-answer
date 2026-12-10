"""A local stand-in for sending purchase orders to vendors. No mail is sent, no EDI
network or vendor portal is reached and no credential is read: each order is kept in
memory with a made-up reference, so the whole flow can be seen on a developer's machine.
One state per process.

Real adapters still to come, each needing an outside account:

- email: the client's mail sender (Microsoft Graph is chosen) with the order as a PDF;
- edi: an EDI purchase order (850) through a trading-partner agreement with the vendor;
- portal: a manufacturer's or distributor's ordering portal login.
"""

from __future__ import annotations

import hashlib
from threading import Lock

from connect.integrations.ports import (
    VendorOrder,
    VendorOrderMethod,
    VendorOrderReceipt,
)

_PREFIX: dict[VendorOrderMethod, str] = {"email": "MAIL", "edi": "EDI", "portal": "PORTAL"}


class FakeVendorOrdering:
    def __init__(self) -> None:
        self._lock = Lock()
        self._sent: dict[str, tuple[VendorOrder, VendorOrderReceipt]] = {}

    def send(
        self, order: VendorOrder, *, method: VendorOrderMethod, to: str, idempotency_key: str
    ) -> VendorOrderReceipt:
        with self._lock:
            earlier = self._sent.get(idempotency_key)
            if earlier is not None:
                return earlier[1]
            code = hashlib.sha256(f"{idempotency_key}|{order.number}".encode()).hexdigest()[:10]
            receipt = VendorOrderReceipt(
                method=method, sent_to=to, reference=f"FAKE-{_PREFIX[method]}-{code.upper()}"
            )
            self._sent[idempotency_key] = (order, receipt)
            return receipt

    def sent(self) -> list[VendorOrder]:
        """What was sent, oldest first: for tests and a developer's eyes."""
        with self._lock:
            return [order for order, _receipt in self._sent.values()]
