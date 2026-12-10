"""Patient payments through Run Payments: a hosted payment page the patient pays on.

From Run's public developer documentation (docs.runpayments.io):

    POST {api}/hpp                  make a hosted payment page; answers its `url` (no id)
    POST {api}/void-or-refund       `trans_id`, `mid`, `amount`
    POST {api}/api_keys/refresh     body `token`; answers a new `api_key` and
                                    `refresh_token` with their `..._expires_at`
    POST {reporting}/oauth/token    Basic client id and secret, `grant_type=client_credentials`
    GET  {reporting}/transactions?q={json}   the transactions, filtered by any column
    Webhooks: `X-Webhook-Signature-256: sha256=<hex HMAC-SHA256 of the raw body>`

The payments API takes `Authorization: Bearer <api key>`. Card numbers are typed on Run's
own page only: nothing here sees one.

A hosted page has no id of its own, so the session id is ours: `rp_<digest>_<amount in
cents>`. It is put on the page as `invoice_id` and `custom_01` (read-only), which Run
carries onto the transaction, and the transaction is found by it. The amount is locked and
the page is turned off after one payment.

Not settled by the public documentation, so checked before going live (see the Intake
going-live checklist):

- the unit of the hosted page's `amount` (a string; the examples are dollars, "99.99") and
  of the refund's `amount` (an integer "ticket amount"; the charge's is cents). The
  amount a transaction reports is never trusted alone: it must match the amount the page
  was made for, read as cents or as dollars, or the payment stays pending for a person;
- whether `custom_01` set on the page can be filtered on in the reporting API;
- which credential the key refresh takes in its `Authorization` header. The refresh
  token is sent there and the API key in the body; a refused refresh keeps the old key.

Saved cards (decision P22, changed 30 November 2026). UNPROVEN: none of this was sent to
Run; every request and answer shape is a guess from Run's product pages and is kept in one
small function below (`_card_page_payload`, `_card_of`, `_charge_payload`,
`_charge_answer`, `_delete_path`), so a fix after Run's sandbox is one place:

    POST {api}/hpp      a page in "save the card" mode: amount 0.00, `save_card` true
    GET  {reporting}/transactions?q=...  the page's verification row carries the token,
                        card type, last four and expiry
    POST {api}/charge   `token`, `mid`, `amount` (cents), `invoice_id`/`custom_01` = our key
    DELETE {api}/tokens/{token}

The card is typed only on Run's page (PCI SAQ A): we keep the token alone. Charges are
scheduled by us (not by Run's recurring billing): each charge carries our own key, a charge
whose answer was unknown is looked up by that key before it is sent again, and the receipt
is ours. The whole feature is off until `CONNECT_RUNPAYMENTS_STORED_CARDS=true`, set once
Run has turned on stored cards for the merchant account.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any, Protocol, cast

import httpx
import structlog

from connect.integrations.ports import (
    CardToken,
    NotConnected,
    OutsideSystemError,
    PaymentEvent,
    PaymentResult,
    PaymentSession,
    PaymentState,
    RefundResult,
    TokenCharge,
)

_log = structlog.get_logger()

NAME = "runpayments"
DEFAULT_API_URL = "https://javelin.runpayments.io/api/v1/"
DEFAULT_REPORTING_URL = "https://apps.runpayments.io/ords/sprint/api/3p/v1/"
_TIMEOUT_SECONDS = 20.0
_ATTEMPTS = 3
_RETRY = frozenset({429, 500, 502, 503, 504})
_REFRESH_AHEAD_SECONDS = 24 * 3600
# Run's transaction statuses (`trans_status_id`), from its ID mapping guide.
_PAID = frozenset({1, 2, 3, 5})
_FAILED = frozenset({4, 22})
_GIVEN_BACK = frozenset({6, 7})
_SIGNATURE_PREFIX = "sha256="


class KeyKeeper(Protocol):
    """Where the API key and refresh token live, so a refreshed pair outlives the process."""

    def load(self) -> tuple[str, str, float]:
        """The API key, the refresh token and when the key expires (0: not known)."""
        ...

    def keep(self, api_key: str, refresh_token: str, expires_at: float) -> None: ...


class FixedKeys:
    """Keys from settings only. A refreshed pair is kept in this process alone."""

    def __init__(self, api_key: str, refresh_token: str) -> None:
        self._value = (api_key.strip(), refresh_token.strip(), 0.0)

    def load(self) -> tuple[str, str, float]:
        return self._value

    def keep(self, api_key: str, refresh_token: str, expires_at: float) -> None:
        self._value = (api_key, refresh_token, expires_at)


def session_id_for(idempotency_key: str, amount_cents: int) -> str:
    digest = hashlib.sha256(idempotency_key.encode()).hexdigest()[:24]
    return f"rp_{digest}_{amount_cents}"


def _amount_of(session_id: str) -> int | None:
    tail = session_id.rsplit("_", 1)[-1]
    ours = session_id.startswith(("rp_", "rt_"))
    return int(tail) if ours and tail.isdigit() else None


def dollars(amount_cents: int) -> str:
    return f"{amount_cents // 100}.{amount_cents % 100:02d}"


def _json(answer: httpx.Response) -> Mapping[str, Any]:
    try:
        body = answer.json()
    except ValueError:
        return {}
    return cast(Mapping[str, Any], body) if isinstance(body, Mapping) else {}


def _error_code(answer: httpx.Response) -> str:
    """Run's own error code for the log. Never `error_description`: it may repeat input."""
    return str(_json(answer).get("error") or "")[:60]


def matches(reported: object, wanted_cents: int) -> bool:
    """Whether the amount Run reports is the amount the page was made for, read as cents
    or as dollars (Run's documents use both)."""
    try:
        value = float(str(reported))
    except ValueError:
        return False
    return round(value) == wanted_cents or round(value * 100) == wanted_cents


# ---- saved cards: every request and answer shape, UNPROVEN ------------------------------

_APPROVED_WORDS = frozenset({"approved", "approval", "success", "a"})
_DECLINED_WORDS = frozenset({"declined", "decline", "d", "failed"})


def card_session_id(idempotency_key: str) -> str:
    """A save-card page's id: ours, as for a payment page, with amount 0."""
    digest = hashlib.sha256(idempotency_key.encode()).hexdigest()[:24]
    return f"rc_{digest}_0"


def charge_id_for(idempotency_key: str, amount_cents: int) -> str:
    digest = hashlib.sha256(idempotency_key.encode()).hexdigest()[:24]
    return f"rt_{digest}_{amount_cents}"


def _card_page_payload(*, mid: str, session_id: str, name: str, return_url: str) -> dict[str, Any]:
    """UNPROVEN. A hosted page that saves the card and takes no money."""
    payload: dict[str, Any] = {
        "name": name[:100],
        "cc_mid": mid,
        "amount": "0.00",
        "lock_amount": True,
        "disable_after_payment": True,
        "save_card": True,
        "hpp_options": [
            {"name": "invoice_id", "value": session_id, "is_readonly": True},
            {"name": "custom_01", "value": session_id, "is_readonly": True},
        ],
    }
    if return_url.startswith("https://"):
        payload["success_redirect_url"] = return_url
        payload["failure_redirect_url"] = return_url
    return payload


def _digits(value: object) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def _card_of(row: Mapping[str, Any]) -> CardToken | None:
    """UNPROVEN. The saved card on a transaction row: the token and what may be shown.
    Anything that looks like a whole card number is refused, never kept."""
    token = str(row.get("token") or row.get("card_token") or "").strip()
    if not token or (token.isdigit() and 12 <= len(token) <= 19):
        return None
    last4 = _digits(row.get("last_four") or row.get("card_last_four"))[-4:]
    expiry = _digits(row.get("exp_date") or row.get("card_exp"))
    month, year = (int(expiry[:2]), 2000 + int(expiry[2:4])) if len(expiry) == 4 else (0, 0)
    return CardToken(
        token=token,
        brand=str(row.get("card_type") or row.get("card_brand") or "")[:20],
        last4=last4 if len(last4) == 4 else "",
        exp_month=month if 1 <= month <= 12 else 0,
        exp_year=year if month else 0,
    )


def _charge_payload(
    *, mid: str, token: str, amount_cents: int, charge_id: str, description: str
) -> dict[str, Any]:
    """UNPROVEN. A sale on a saved card. Our key rides on the transaction, so the charge
    can be found again by it."""
    return {
        "mid": mid,
        "token": token,
        "amount": amount_cents,
        "invoice_id": charge_id,
        "custom_01": charge_id,
        "description": description[:100],
    }


def _charge_answer(status: int, body: Mapping[str, Any], wanted_cents: int) -> TokenCharge:
    """UNPROVEN. Approved only on a clear approval for the amount asked; a clear refusal is
    declined; anything else is unknown, and nothing is recorded from it."""
    word = str(body.get("result") or body.get("status") or "").casefold()
    code = str(body.get("resp_code") or body.get("result_code") or "")[:20]
    reference = str(body.get("trans_id") or "")
    if status == 200 and word in _APPROVED_WORDS and reference:
        if "amount" in body and not matches(body.get("amount"), wanted_cents):
            return TokenCharge("unknown", reference, code="amount_unclear")
        return TokenCharge("approved", reference, wanted_cents, code=code)
    if status in (200, 402) and word in _DECLINED_WORDS:
        return TokenCharge("declined", reference, code=code or "declined")
    return TokenCharge("unknown", code=code or str(status))


def _delete_path(token: str) -> str:
    """UNPROVEN."""
    return f"tokens/{token}"


class RunPayments:
    """Implements `PaymentPort` with Run's hosted payment page."""

    def __init__(
        self,
        *,
        keys: KeyKeeper,
        mid: str,
        api_url: str = DEFAULT_API_URL,
        reporting_url: str = DEFAULT_REPORTING_URL,
        reporting_client_id: str = "",
        reporting_client_secret: str = "",
        webhook_secret: str = "",
        page_name: str = "Payment",
        stored_cards: bool = False,
        client: httpx.Client | None = None,
        wait: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.stored_cards = stored_cards
        """True once Run has turned on stored cards for the merchant account."""
        self._card_sessions: dict[str, PaymentSession] = {}
        self._charges: dict[str, TokenCharge] = {}
        self._keys = keys
        self._mid = mid.strip()
        self._api = api_url.strip().rstrip("/") + "/"
        self._reporting = reporting_url.strip().rstrip("/") + "/"
        self._report_id = reporting_client_id.strip()
        self._report_secret = reporting_client_secret.strip()
        self._webhook_secret = webhook_secret.strip()
        self._page_name = page_name
        self._client = client
        self._wait = wait
        self._clock = clock
        self._lock = threading.Lock()
        self._report_token = ""
        self._report_until = 0.0
        self._sessions: dict[str, PaymentSession] = {}
        self._refunds: dict[str, RefundResult] = {}

    @property
    def configured(self) -> bool:
        api_key, _refresh, _until = self._keys.load()
        return bool(api_key and self._mid and self._report_id and self._report_secret)

    # ---- plumbing -------------------------------------------------------------------

    def _once(self, method: str, url: str, **options: Any) -> httpx.Response:
        try:
            if self._client is not None:
                return self._client.request(method, url, timeout=_TIMEOUT_SECONDS, **options)
            with httpx.Client() as client:
                return client.request(method, url, timeout=_TIMEOUT_SECONDS, **options)
        except httpx.HTTPError as exc:
            _log.warning("runpayments.unreachable", error=type(exc).__name__)
            raise OutsideSystemError("Run Payments could not be reached.") from exc

    def _read(self, method: str, url: str, **options: Any) -> httpx.Response:
        """A call that changes nothing, tried again on a 429 or a server error."""
        answer: httpx.Response | None = None
        for attempt in range(_ATTEMPTS):
            try:
                answer = self._once(method, url, **options)
            except OutsideSystemError:
                if attempt + 1 == _ATTEMPTS:
                    raise
                self._wait(1.0 + attempt)
                continue
            if answer.status_code not in _RETRY or attempt + 1 == _ATTEMPTS:
                return answer
            self._wait(1.0 + attempt)
        assert answer is not None
        return answer

    def _api_key(self) -> str:
        api_key, refresh, until = self._keys.load()
        if not api_key:
            raise NotConnected("Run Payments is not connected yet")
        if refresh and until and until - self._clock() < _REFRESH_AHEAD_SECONDS:
            api_key = self.refresh_keys() or api_key
        return api_key

    def refresh_keys(self) -> str:
        """A new API key and refresh token, kept by the keeper. Empty when Run refused:
        the old key is kept and used until it stops working."""
        with self._lock:
            api_key, refresh, _until = self._keys.load()
            if not (api_key and refresh):
                return ""
            answer = self._once(
                "POST",
                f"{self._api}api_keys/refresh",
                json={"token": api_key},
                headers={"Authorization": f"Bearer {refresh}"},
            )
            body = _json(answer)
            new_key = str(body.get("api_key") or "")
            new_refresh = str(body.get("refresh_token") or "")
            if answer.status_code != 200 or not new_key or not new_refresh:
                _log.warning(
                    "runpayments.refresh_refused",
                    status=answer.status_code,
                    code=_error_code(answer),
                )
                return ""
            try:
                expires = float(body.get("api_key_expires_at") or 0)
            except TypeError, ValueError:
                expires = 0.0
            self._keys.keep(new_key, new_refresh, expires)
            _log.info("runpayments.keys_refreshed")
            return new_key

    def _payments(self, path: str, payload: Mapping[str, Any]) -> httpx.Response:
        """A call that moves money or makes a page: sent once, never repeated on its own."""

        def send(key: str) -> httpx.Response:
            return self._once(
                "POST",
                f"{self._api}{path}",
                json=payload,
                headers={"Authorization": f"Bearer {key}"},
            )

        answer = send(self._api_key())
        if answer.status_code == 401:
            # A key that has run out is refused before anything is done: one new key.
            fresh = self.refresh_keys()
            if fresh:
                answer = send(fresh)
        if answer.status_code in (401, 403):
            raise NotConnected("Run Payments refused our API key")
        return answer

    def _reporting_token(self, *, fresh: bool = False) -> str:
        with self._lock:
            if self._report_token and not fresh and self._clock() < self._report_until:
                return self._report_token
            if not (self._report_id and self._report_secret):
                raise NotConnected("Run Payments reporting is not connected yet")
            basic = base64.b64encode(f"{self._report_id}:{self._report_secret}".encode()).decode()
            root = self._reporting.split("/api/", 1)[0]
            answer = self._read(
                "POST",
                f"{root}/oauth/token",
                data={"grant_type": "client_credentials"},
                headers={"Authorization": f"Basic {basic}"},
            )
            body = _json(answer)
            token = str(body.get("access_token") or "")
            if answer.status_code in (400, 401, 403):
                _log.warning("runpayments.reporting_refused", status=answer.status_code)
                raise NotConnected("Run Payments refused our reporting credentials")
            if answer.status_code != 200 or not token:
                raise OutsideSystemError(f"Run Payments sign-in failed ({answer.status_code}).")
            try:
                lives = float(body.get("expires_in") or 3600)
            except TypeError, ValueError:
                lives = 3600.0
            self._report_token = token
            self._report_until = self._clock() + max(0.0, lives - 60)
            return token

    def check_access(self) -> None:
        """Get a reporting token, and nothing else. Moves no money and changes no key."""
        self._reporting_token(fresh=True)

    # ---- PaymentPort ----------------------------------------------------------------

    def create_session(
        self, *, amount_cents: int, description: str, return_url: str, idempotency_key: str
    ) -> PaymentSession:
        if amount_cents <= 0:
            raise OutsideSystemError("A payment page needs an amount above zero.")
        session_id = session_id_for(idempotency_key, amount_cents)
        known = self._sessions.get(session_id)
        if known is not None:
            return known
        payload: dict[str, Any] = {
            "name": (description or self._page_name)[:100],
            "cc_mid": self._mid,
            "amount": dollars(amount_cents),
            "lock_amount": True,
            "disable_after_payment": True,
            "hpp_options": [
                {"name": "invoice_id", "value": session_id, "is_readonly": True},
                {"name": "custom_01", "value": session_id, "is_readonly": True},
            ],
        }
        if return_url.startswith("https://"):
            payload["success_redirect_url"] = return_url
            payload["failure_redirect_url"] = return_url
        answer = self._payments("hpp", payload)
        url = str(_json(answer).get("url") or "")
        if answer.status_code not in (200, 201) or not url.startswith("https://"):
            _log.warning(
                "runpayments.page_refused", status=answer.status_code, code=_error_code(answer)
            )
            raise OutsideSystemError(
                f"Run Payments did not make the payment page ({answer.status_code})."
            )
        made = PaymentSession(session_id, url)
        self._sessions[session_id] = made
        return made

    def _transactions(self, session_id: str) -> list[Mapping[str, Any]]:
        query = json.dumps({"mid": self._mid, "custom_01": session_id}, separators=(",", ":"))

        def look(fresh: bool) -> httpx.Response:
            token = self._reporting_token(fresh=fresh)
            return self._read(
                "GET",
                f"{self._reporting}transactions",
                params={"q": query},
                headers={"Authorization": f"Bearer {token}"},
            )

        answer = look(False)
        if answer.status_code == 401:
            answer = look(True)
        if answer.status_code != 200:
            raise OutsideSystemError(
                f"Run Payments did not show the transactions ({answer.status_code})."
            )
        items = _json(answer).get("items")
        if not isinstance(items, list):
            return []
        return [
            cast(Mapping[str, Any], row)
            for row in cast(list[Any], items)
            if isinstance(row, Mapping)
            and str(cast(Mapping[str, Any], row).get("custom_01") or "") == session_id
        ]

    def status(self, session_id: str) -> PaymentState:
        return self.result(session_id).state

    def result(self, session_id: str) -> PaymentResult:
        wanted = _amount_of(session_id)
        if wanted is None:
            return PaymentResult(session_id, "failed")
        rows = self._transactions(session_id)

        def state_of(row: Mapping[str, Any]) -> int:
            try:
                return int(row.get("trans_status_id") or 0)
            except TypeError, ValueError:
                return 0

        paid = [row for row in rows if state_of(row) in _PAID | _GIVEN_BACK]
        if paid:
            row = paid[0]
            reference = str(row.get("trans_id") or "")
            if not matches(row.get("amount"), wanted):
                # Never record an amount we cannot be sure of: a person looks.
                _log.warning("runpayments.amount_unclear", session=session_id[:12])
                return PaymentResult(session_id, "pending")
            return PaymentResult(
                session_id, "paid", provider_ref=reference, amount_cents=wanted, method="card"
            )
        if any(state_of(row) in _FAILED for row in rows):
            return PaymentResult(session_id, "failed")
        return PaymentResult(session_id, "pending")

    def capture(self, session_id: str) -> PaymentResult:
        # A hosted page takes the payment as a sale: there is nothing to capture.
        return self.result(session_id)

    def refund(self, *, provider_ref: str, amount_cents: int, idempotency_key: str) -> RefundResult:
        known = self._refunds.get(idempotency_key)
        if known is not None:
            return known
        if not provider_ref or amount_cents <= 0:
            return RefundResult("failed", message="no such payment")
        answer = self._payments(
            "void-or-refund",
            {"trans_id": provider_ref, "mid": self._mid, "amount": amount_cents},
        )
        body = _json(answer)
        if answer.status_code != 200:
            _log.warning(
                "runpayments.refund_refused", status=answer.status_code, code=_error_code(answer)
            )
            done = RefundResult(
                "failed", message=f"Run Payments refused the refund ({answer.status_code})"
            )
        elif str(body.get("result") or "").casefold() in ("approved", "approval", "success", "a"):
            done = RefundResult("refunded", str(body.get("trans_id") or ""), amount_cents)
        else:
            # Run's documents do not list its result words: anything but an approval is
            # left for a person to check in Run Merchant, never recorded as refunded.
            _log.warning("runpayments.refund_unclear", code=str(body.get("resp_code") or "")[:20])
            done = RefundResult(
                "failed",
                message="Run Payments did not approve the refund: check it in Run Merchant",
            )
        self._refunds[idempotency_key] = done
        return done

    def verify_event(self, *, body: bytes, signature: str) -> PaymentEvent | None:
        if not self._webhook_secret or not signature.startswith(_SIGNATURE_PREFIX):
            return None
        mine = hmac.new(self._webhook_secret.encode(), body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(f"{_SIGNATURE_PREFIX}{mine}", signature.strip()):
            return None
        try:
            data = json.loads(body)
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        payload = cast(dict[str, Any], data).get("payload")
        if not isinstance(payload, dict):
            return None
        session_id = str(cast(dict[str, Any], payload).get("invoice_id") or "")
        if not session_id.startswith("rp_"):
            return None
        # The notice only says to look: billing asks Run itself before recording anything.
        return PaymentEvent(session_id, "pending")

    # ---- StoredCardPort (UNPROVEN shapes, see the module's notes) --------------------

    def create_card_session(
        self, *, description: str, return_url: str, idempotency_key: str
    ) -> PaymentSession:
        session_id = card_session_id(idempotency_key)
        known = self._card_sessions.get(session_id)
        if known is not None:
            return known
        answer = self._payments(
            "hpp",
            _card_page_payload(
                mid=self._mid,
                session_id=session_id,
                name=description or self._page_name,
                return_url=return_url,
            ),
        )
        url = str(_json(answer).get("url") or "")
        if answer.status_code not in (200, 201) or not url.startswith("https://"):
            _log.warning(
                "runpayments.card_page_refused",
                status=answer.status_code,
                code=_error_code(answer),
            )
            raise OutsideSystemError(
                f"Run Payments did not make the card page ({answer.status_code})."
            )
        made = PaymentSession(session_id, url)
        self._card_sessions[session_id] = made
        return made

    def saved_card(self, session_id: str) -> CardToken | None:
        if not session_id.startswith("rc_"):
            return None
        for row in self._transactions(session_id):
            found = _card_of(row)
            if found is not None:
                return found
        return None

    def charge_token(
        self, *, token: str, amount_cents: int, description: str, idempotency_key: str
    ) -> TokenCharge:
        known = self._charges.get(idempotency_key)
        if known is not None and known.state != "unknown":
            return known
        if not token or amount_cents <= 0:
            return TokenCharge("declined", code="nothing_to_charge")
        charge_id = charge_id_for(idempotency_key, amount_cents)
        try:
            answer = self._payments(
                "charge",
                _charge_payload(
                    mid=self._mid,
                    token=token,
                    amount_cents=amount_cents,
                    charge_id=charge_id,
                    description=description,
                ),
            )
        except NotConnected:
            raise
        except OutsideSystemError:
            # Sent, perhaps: the answer is unknown, and the key is looked up before a retry.
            done = TokenCharge("unknown", code="no_answer")
        else:
            done = _charge_answer(answer.status_code, _json(answer), amount_cents)
            if done.state != "approved":
                _log.warning(
                    "runpayments.charge_not_approved",
                    state=done.state,
                    status=answer.status_code,
                    code=done.code,
                )
        self._charges[idempotency_key] = done
        return done

    def charge_result(self, *, idempotency_key: str, amount_cents: int) -> TokenCharge:
        known = self._charges.get(idempotency_key)
        if known is not None and known.state != "unknown":
            return known
        found = self.result(charge_id_for(idempotency_key, amount_cents))
        if found.state == "paid":
            done = TokenCharge("approved", found.provider_ref, found.amount_cents)
        elif found.state == "failed":
            done = TokenCharge("declined", code="declined")
        else:
            return TokenCharge("unknown")
        self._charges[idempotency_key] = done
        return done

    def delete_token(self, token: str) -> bool:
        if not token:
            return False
        answer = self._once(
            "DELETE",
            f"{self._api}{_delete_path(token)}",
            headers={"Authorization": f"Bearer {self._api_key()}"},
        )
        if answer.status_code not in (200, 202, 204):
            _log.warning("runpayments.card_not_removed", status=answer.status_code)
            return False
        return True
