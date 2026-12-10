"""A local stand-in for a patient payment provider. No vendor, no network call, no
credential, and no card number: the patient "pays" by the session being made, so the whole
flow can be seen on a developer's machine. One state per process.

Every session is paid in full at once, with its own provider reference. A refund is taken
up to what is left of the payment. A notice is signed with a key held in this process
only (an HMAC of the body), so a test can make one and the port can verify it.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass, field
from threading import Lock
from typing import Any, cast

from connect.integrations.ports import (
    CardToken,
    PaymentEvent,
    PaymentResult,
    PaymentSession,
    PaymentState,
    RefundResult,
    TokenCharge,
)

NAME = "fake"


@dataclass
class _Session:
    session: PaymentSession
    amount_cents: int
    reference: str
    refunded_cents: int = 0


@dataclass
class FakePayments:
    pays: bool = True
    """False: every session stays pending, as when the patient never pays."""
    key: bytes = field(default_factory=lambda: secrets.token_bytes(32))
    _sessions: dict[str, _Session] = field(default_factory=dict[str, _Session])
    _by_id: dict[str, _Session] = field(default_factory=dict[str, _Session])
    _refunds: dict[str, RefundResult] = field(default_factory=dict[str, RefundResult])
    _lock: Lock = field(default_factory=Lock)

    def create_session(
        self, *, amount_cents: int, description: str, return_url: str, idempotency_key: str
    ) -> PaymentSession:
        with self._lock:
            known = self._sessions.get(idempotency_key)
            if known is None:
                number = len(self._sessions) + 1
                digest = hashlib.sha256(idempotency_key.encode()).hexdigest()[:10].upper()
                known = _Session(
                    PaymentSession(
                        f"FAKE-PAY-{number:05d}-{digest}",
                        return_url or "https://pay.example.test/fake",
                    ),
                    amount_cents,
                    f"FAKE-TXN-{digest}",
                )
                self._sessions[idempotency_key] = known
                self._by_id[known.session.id] = known
            return known.session

    def status(self, session_id: str) -> PaymentState:
        return self.result(session_id).state

    def result(self, session_id: str) -> PaymentResult:
        with self._lock:
            found = self._by_id.get(session_id)
            if found is None:
                return PaymentResult(session_id, "failed")
            if not self.pays:
                return PaymentResult(session_id, "pending")
            return PaymentResult(
                session_id, "paid", provider_ref=found.reference, amount_cents=found.amount_cents
            )

    def capture(self, session_id: str) -> PaymentResult:
        return self.result(session_id)

    def refund(self, *, provider_ref: str, amount_cents: int, idempotency_key: str) -> RefundResult:
        with self._lock:
            if idempotency_key in self._refunds:
                return self._refunds[idempotency_key]
            found = next((s for s in self._by_id.values() if s.reference == provider_ref), None)
            charged = next(
                (c for c in self._charges.values() if c.provider_ref == provider_ref), None
            )
            if found is None and charged is not None and charged.state == "approved":
                # A saved card's charge is refunded as a payment of the same amount.
                found = _Session(
                    PaymentSession(provider_ref, ""), charged.amount_cents, provider_ref
                )
                self._by_id[provider_ref] = found
            if found is None or amount_cents <= 0:
                answer = RefundResult("failed", message="no such payment")
            elif found.refunded_cents + amount_cents > found.amount_cents:
                answer = RefundResult("failed", message="more than is left of the payment")
            else:
                found.refunded_cents += amount_cents
                digest = hashlib.sha256(idempotency_key.encode()).hexdigest()[:10].upper()
                answer = RefundResult("refunded", f"FAKE-RFD-{digest}", amount_cents)
            self._refunds[idempotency_key] = answer
            return answer

    # ---- StoredCardPort: a saved card is a made-up token, never a number ----------------

    declines: bool = False
    """True: every charge of a saved card is declined, as with a card that has no funds."""
    _card_pages: dict[str, PaymentSession] = field(default_factory=dict[str, PaymentSession])
    _charges: dict[str, TokenCharge] = field(default_factory=dict[str, TokenCharge])
    deleted: set[str] = field(default_factory=set[str])

    def create_card_session(
        self, *, description: str, return_url: str, idempotency_key: str
    ) -> PaymentSession:
        with self._lock:
            known = self._card_pages.get(idempotency_key)
            if known is None:
                digest = hashlib.sha256(idempotency_key.encode()).hexdigest()[:10].upper()
                known = PaymentSession(
                    f"FAKE-CARD-{digest}", return_url or "https://pay.example.test/fake-card"
                )
                self._card_pages[idempotency_key] = known
            return known

    def saved_card(self, session_id: str) -> CardToken | None:
        with self._lock:
            if not self.pays or not any(s.id == session_id for s in self._card_pages.values()):
                return None
            return CardToken(f"FAKE-TOKEN-{session_id[-10:]}", "Visa", "4242", 12, 2030)

    def charge_token(
        self, *, token: str, amount_cents: int, description: str, idempotency_key: str
    ) -> TokenCharge:
        with self._lock:
            known = self._charges.get(idempotency_key)
            if known is not None:
                return known
            if token in self.deleted or amount_cents <= 0:
                answer = TokenCharge("declined", code="no_card")
            elif self.declines:
                answer = TokenCharge("declined", code="declined")
            else:
                digest = hashlib.sha256(idempotency_key.encode()).hexdigest()[:10].upper()
                answer = TokenCharge("approved", f"FAKE-CHG-{digest}", amount_cents)
            self._charges[idempotency_key] = answer
            return answer

    def charge_result(self, *, idempotency_key: str, amount_cents: int) -> TokenCharge:
        with self._lock:
            return self._charges.get(idempotency_key, TokenCharge("unknown"))

    def delete_token(self, token: str) -> bool:
        with self._lock:
            self.deleted.add(token)
            return True

    def sign(self, body: bytes) -> str:
        return hmac.new(self.key, body, hashlib.sha256).hexdigest()

    def verify_event(self, *, body: bytes, signature: str) -> PaymentEvent | None:
        if not hmac.compare_digest(self.sign(body), signature):
            return None
        try:
            data = cast(dict[str, Any], json.loads(body))
        except ValueError:
            return None
        state = str(data.get("state") or "")
        if state not in ("pending", "paid", "failed", "expired"):
            return None
        return PaymentEvent(str(data.get("session_id") or ""), state)
