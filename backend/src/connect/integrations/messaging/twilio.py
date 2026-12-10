"""Sending a text to a patient through Twilio's Programmable Messaging.

    POST https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json

An email goes through the platform's own email sender. Whether the patient agreed to be
contacted is decided before this adapter is called, on every send.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from collections.abc import Mapping
from typing import Any, cast

import httpx

from connect.integrations.calls import outside_call
from connect.integrations.ports import (
    DeliveryReport,
    DeliveryState,
    EmailSender,
    InboundText,
    NotConnected,
    OutsideSystemError,
)

API = "https://api.twilio.com/2010-04-01"
# Twilio's code for a number that replied STOP.
OPTED_OUT = 21610
_TIMEOUT_SECONDS = 20.0
# Twilio's message statuses, in the words the timeline uses.
_STATES: dict[str, DeliveryState] = {
    "accepted": "queued",
    "scheduled": "queued",
    "queued": "queued",
    "sending": "queued",
    "sent": "sent",
    "delivered": "delivered",
    "read": "delivered",
    "undelivered": "failed",
    "failed": "failed",
    "canceled": "failed",
}


def e164(number: str) -> str:
    """A US number as Twilio wants it: +1 and ten digits."""
    digits = "".join(character for character in number if character.isdigit())
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10:
        raise OutsideSystemError("The patient's mobile number is not a 10-digit number.")
    return f"+1{digits}"


def _payload(answer: httpx.Response) -> Mapping[str, Any]:
    """Twilio's JSON answer, or nothing when it sent something else (a proxy's error page).
    A text Twilio took with an answer that cannot be read still counts as sent: raising
    would send it again."""
    if not answer.content:
        return {}
    try:
        payload = answer.json()
    except ValueError:
        return {}
    return cast(Mapping[str, Any], payload) if isinstance(payload, dict) else {}


class TwilioMessaging:
    """Implements `PatientMessaging` and `DeliveryStatus`.

    Twilio's Messages API takes no idempotency key, so the key passed in is not sent. The
    engine keeps each send's key and commits it at once on the background pass, so a send
    is not repeated."""

    def __init__(
        self,
        *,
        account_sid: str,
        auth_token: str,
        from_number: str = "",
        messaging_service_sid: str = "",
        api_key_sid: str = "",
        api_key_secret: str = "",
        email: EmailSender | None = None,
        email_subject: str = "A message about your order",
        client: httpx.Client | None = None,
    ) -> None:
        self._sid = account_sid.strip()
        self._token = auth_token.strip()
        # An API key (SK...) and its secret sign in in place of the account's auth token.
        self._key_sid = api_key_sid.strip()
        self._key_secret = api_key_secret.strip()
        self._from = from_number.strip()
        self._service = messaging_service_sid.strip()
        self._email = email
        self._subject = email_subject
        self._client = client
        # What Twilio said about each message when it took it. Later changes would come by
        # its status callback, which is not received yet.
        self._states: dict[str, DeliveryState] = {}

    def delivery_state(self, message_id: str) -> DeliveryState | None:
        return self._states.get(message_id)

    @property
    def _auth(self) -> tuple[str, str] | None:
        if self._key_sid and self._key_secret:
            return (self._key_sid, self._key_secret)
        if self._token:
            return (self._sid, self._token)
        return None

    @property
    def configured(self) -> bool:
        return bool(self._sid and self._auth is not None and (self._from or self._service))

    def _get(self, url: str, **options: Any) -> httpx.Response:
        """A read, tried again once on a 429 or a server error. Nothing is changed."""
        auth = self._auth
        if not self._sid or auth is None:
            raise NotConnected("Text messages are not connected yet")
        answer: httpx.Response | None = None
        for _attempt in range(2):
            try:
                with outside_call("twilio", "account.read") as note:
                    if self._client is not None:
                        answer = self._client.get(
                            url, auth=auth, timeout=_TIMEOUT_SECONDS, **options
                        )
                    else:
                        with httpx.Client() as client:
                            answer = client.get(url, auth=auth, timeout=_TIMEOUT_SECONDS, **options)
                    note.status_code = answer.status_code
            except httpx.HTTPError as exc:
                raise OutsideSystemError("Twilio could not be reached.") from exc
            if answer.status_code not in (429, 500, 502, 503, 504):
                break
        assert answer is not None
        if answer.status_code in (401, 403):
            raise NotConnected(f"Twilio refused our credentials ({answer.status_code})")
        if answer.status_code != 200:
            code = _payload(answer).get("code")
            number = f", code {code}" if isinstance(code, int) else ""
            raise OutsideSystemError(f"Twilio did not answer ({answer.status_code}{number}).")
        return answer

    def check_account(self) -> dict[str, str]:
        """The account's status and type, read only."""
        found = _payload(self._get(f"{API}/Accounts/{self._sid}.json"))
        return {
            "account_status": str(found.get("status") or ""),
            "account_type": str(found.get("type") or ""),
        }

    def check_number(self) -> int:
        """How many of the account's numbers are the sending number (1 when it is the
        account's own), read only. 0 without a sending number."""
        if not self._from:
            return 0
        found = _payload(
            self._get(
                f"{API}/Accounts/{self._sid}/IncomingPhoneNumbers.json",
                params={"PhoneNumber": self._from},
            )
        )
        numbers = found.get("incoming_phone_numbers")
        return len(cast(list[object], numbers)) if isinstance(numbers, list) else 0

    def check_service(self) -> bool:
        """Whether the messaging service is the account's, read only."""
        if not self._service:
            return False
        self._get(f"https://messaging.twilio.com/v1/Services/{self._service}")
        return True

    def send(self, *, channel: str, to: str, body: str, idempotency_key: str) -> str:
        return self.send_with_callback(
            channel=channel, to=to, body=body, idempotency_key=idempotency_key, status_callback=""
        )

    def send_with_callback(
        self, *, channel: str, to: str, body: str, idempotency_key: str, status_callback: str
    ) -> str:
        """A text whose later delivery states Twilio posts to `status_callback` (the
        organization's own signed callback address), when one is given."""
        if channel == "email":
            if self._email is None:
                raise NotConnected("Email to patients is not connected yet")
            try:
                return self._email.send(to=to, subject=self._subject, body=body)
            except Exception as error:
                # The sender's words may name the patient's address: only the kind is kept.
                raise OutsideSystemError(
                    f"The email was not sent ({type(error).__name__})."
                ) from error
        if not self.configured:
            raise NotConnected("Text messages are not connected yet")
        auth = self._auth
        assert auth is not None
        form = {"To": e164(to), "Body": body}
        if status_callback:
            form["StatusCallback"] = status_callback
        if self._service:
            form["MessagingServiceSid"] = self._service
        else:
            form["From"] = self._from
        try:
            with outside_call("twilio", "text.send") as note:
                if self._client is not None:
                    answer = self._client.post(
                        f"{API}/Accounts/{self._sid}/Messages.json",
                        data=form,
                        auth=auth,
                        timeout=_TIMEOUT_SECONDS,
                    )
                else:
                    with httpx.Client() as client:
                        answer = client.post(
                            f"{API}/Accounts/{self._sid}/Messages.json",
                            data=form,
                            auth=auth,
                            timeout=_TIMEOUT_SECONDS,
                        )
                note.status_code = answer.status_code
        except httpx.HTTPError as exc:
            raise OutsideSystemError("Twilio could not be reached.") from exc
        if answer.status_code in (401, 403):
            raise NotConnected("Twilio refused our credentials")
        payload = _payload(answer)
        if answer.status_code not in (200, 201):
            code = payload.get("code")
            if code == OPTED_OUT:
                raise OutsideSystemError(
                    "The patient replied STOP to this number, so no text was sent."
                )
            # Twilio's message often repeats the patient's number: only the status and
            # Twilio's numeric code are kept.
            number = f", code {code}" if isinstance(code, int) else ""
            raise OutsideSystemError(f"Twilio refused the text ({answer.status_code}{number}).")
        sid = str(payload.get("sid") or "")
        state = _STATES.get(str(payload.get("status") or ""))
        if sid and state is not None:
            self._states[sid] = state
        return sid


# ---- Twilio's signed webhooks ------------------------------------------------------------


def delivery_state_of(status: str) -> DeliveryState | None:
    """Twilio's word for a message's status, in the words messaging uses; None for one it
    does not know."""
    return _STATES.get(status.strip().lower())


def twilio_signature(auth_token: str, url: str, params: Mapping[str, str]) -> str:
    """Twilio's `X-Twilio-Signature`: base64 of HMAC-SHA1, keyed by the account's auth
    token, of the full address Twilio called followed by each form field's name and value,
    sorted by name."""
    data = url + "".join(f"{name}{params[name]}" for name in sorted(params))
    digest = hmac.new(auth_token.encode(), data.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


class TwilioWebhooks:
    """Implements `ProviderWebhooks` with the account's auth token. An API key cannot
    check a webhook: without the auth token every request is refused."""

    signature_header = "X-Twilio-Signature"

    def __init__(self, auth_token: str) -> None:
        self._token = auth_token.strip()

    @property
    def configured(self) -> bool:
        return bool(self._token)

    def valid(self, *, url: str, params: Mapping[str, str], signature: str) -> bool:
        if not self._token or not signature:
            return False
        mine = twilio_signature(self._token, url, params)
        return hmac.compare_digest(mine, signature.strip())

    def inbound(self, params: Mapping[str, str]) -> InboundText:
        return InboundText(
            sender=params.get("From", ""),
            body=params.get("Body", ""),
            reference=params.get("MessageSid", "") or params.get("SmsSid", ""),
        )

    def report(self, params: Mapping[str, str]) -> DeliveryReport:
        code = params.get("ErrorCode", "")
        return DeliveryReport(
            reference=params.get("MessageSid", "") or params.get("SmsSid", ""),
            state=delivery_state_of(params.get("MessageStatus", "") or params.get("SmsStatus", "")),
            error_code=code if code.isdigit() else "",
        )
