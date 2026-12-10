"""Google adapter: sign in with Google, and send through the Gmail API.

Each customer brings their own Google Cloud OAuth client (a client id and secret made in
their own Google Workspace), so every call carries those credentials. This code keeps
nothing about a customer between calls except a short-lived access token, held in memory
so a run of sends does not ask Google for a new one each time.

Scopes: `gmail.send` to send, and `gmail.readonly` to see replies. Reading is limited by
what we ask for: only the sender, subject, a short preview and the conversation id of
new inbox messages, never the full text. The person may approve sending without
reading; then replies are simply not seen.

Errors and logs name the failure and the HTTP status. They never include a client secret,
a token, a message, or Google's response body.
"""

from __future__ import annotations

import base64
import hashlib
import threading
import time
from datetime import UTC, datetime
from email.utils import parseaddr
from typing import Any, Literal, cast
from urllib.parse import urlencode

import httpx
import structlog

from connect.integrations.ports import (
    GoogleConnection,
    InboxMessage,
    MailboxAuthError,
    MailRejected,
    ReadDenied,
    SentMail,
)
from connect.platform.common.errors import ServiceUnavailableError

_log = structlog.get_logger()

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
MESSAGES_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
READ_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
SCOPES = f"openid email https://www.googleapis.com/auth/gmail.send {READ_SCOPE}"

_TIMEOUT_SECONDS = 30.0
# A token is good for an hour. Use it for less, so one is never used as it expires.
_TOKEN_USABLE_SECONDS = 3000

_RECONNECT = "Connect your Google account again."


def _dig(value: object, *path: str) -> object:
    for key in path:
        if not isinstance(value, dict):
            return None
        value = cast(dict[str, Any], value).get(key)
    return value


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _json(response: httpx.Response) -> object:
    try:
        return response.json()
    except ValueError:
        return None


class GoogleMailClient:
    def __init__(self, *, client: httpx.Client | None = None) -> None:
        self._client = client
        self._lock = threading.Lock()
        # (client id, refresh token) hash -> (access token, usable until, monotonic seconds)
        self._tokens: dict[str, tuple[str, float]] = {}

    def _request(self, method: str, url: str, **options: Any) -> httpx.Response:
        try:
            if self._client is not None:
                return self._client.request(method, url, timeout=_TIMEOUT_SECONDS, **options)
            with httpx.Client() as client:
                return client.request(method, url, timeout=_TIMEOUT_SECONDS, **options)
        except httpx.HTTPError as exc:
            _log.warning("google.unreachable", error=type(exc).__name__)
            raise ServiceUnavailableError(
                "We could not reach Google. Try again in a minute."
            ) from exc

    def consent_url(
        self, *, client_id: str, redirect_uri: str, state: str, login_hint: str = ""
    ) -> str:
        query = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": SCOPES,
            # Offline access and a fresh consent are what make Google return a refresh
            # token, which is what lets Sam send without the person being there.
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
        if login_hint:
            query["login_hint"] = login_hint
        return f"{AUTH_URL}?{urlencode(query)}"

    @staticmethod
    def _grant_error(response: httpx.Response) -> MailboxAuthError:
        reason = _text(_dig(_json(response), "error"))
        if reason == "invalid_client":
            return MailboxAuthError(
                "Google did not accept the client ID or the client secret. Check them "
                "against your Google Cloud project."
            )
        if reason == "redirect_uri_mismatch":
            return MailboxAuthError(
                "The redirect address in your Google Cloud project does not match."
            )
        # `invalid_grant`: the code was used, expired, or access was revoked.
        return MailboxAuthError(f"Google did not accept the sign-in. {_RECONNECT}")

    def connect(
        self, *, client_id: str, client_secret: str, redirect_uri: str, code: str
    ) -> GoogleConnection:
        response = self._request(
            "POST",
            TOKEN_URL,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        if 400 <= response.status_code < 500:
            raise self._grant_error(response)
        if response.status_code >= 300:
            _log.warning("google.connect_failed", status=response.status_code)
            raise ServiceUnavailableError("Google could not complete the sign-in. Try again.")
        payload = _json(response)
        refresh = _text(_dig(payload, "refresh_token"))
        access = _text(_dig(payload, "access_token"))
        granted = _text(_dig(payload, "scope"))
        if not refresh or not access:
            raise MailboxAuthError(
                "Google did not give permission to send email. Try connecting again and "
                "approve every box on Google's page."
            )
        if "gmail.send" not in granted:
            raise MailboxAuthError(
                "Sending email was not approved. Connect again and approve every box on "
                "Google's page."
            )
        who = self._request("GET", USERINFO_URL, headers={"Authorization": f"Bearer {access}"})
        address = _text(_dig(_json(who), "email")).strip().lower()
        if who.status_code >= 300 or not address:
            raise MailboxAuthError(f"Google did not say which mailbox this is. {_RECONNECT}")
        return GoogleConnection(
            refresh_token=refresh, address=address, can_read="gmail.readonly" in granted
        )

    def _access_token(
        self, *, client_id: str, client_secret: str, refresh_token: str, fresh: bool
    ) -> str:
        key = hashlib.sha256(f"{client_id}\n{refresh_token}".encode()).hexdigest()
        with self._lock:
            cached = self._tokens.get(key)
            if cached is not None and not fresh and cached[1] > time.monotonic():
                return cached[0]
        response = self._request(
            "POST",
            TOKEN_URL,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )
        if 400 <= response.status_code < 500:
            with self._lock:
                self._tokens.pop(key, None)
            raise self._grant_error(response)
        token = _text(_dig(_json(response), "access_token"))
        if response.status_code >= 300 or not token:
            _log.warning("google.refresh_failed", status=response.status_code)
            raise ServiceUnavailableError("Google could not be reached. Try again later.")
        with self._lock:
            self._tokens[key] = (token, time.monotonic() + _TOKEN_USABLE_SECONDS)
        return token

    def send(
        self,
        *,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        raw: bytes,
        thread_id: str = "",
    ) -> SentMail:
        body = {"raw": base64.urlsafe_b64encode(raw).decode("ascii")}
        if thread_id:
            # The same conversation as an earlier email (a follow-up, or an answer).
            body["threadId"] = thread_id

        def post(*, fresh: bool) -> httpx.Response:
            token = self._access_token(
                client_id=client_id,
                client_secret=client_secret,
                refresh_token=refresh_token,
                fresh=fresh,
            )
            return self._request(
                "POST", SEND_URL, json=body, headers={"Authorization": f"Bearer {token}"}
            )

        response = post(fresh=False)
        if response.status_code == 401:
            # The access token was not good any more. Get a new one and try once more.
            response = post(fresh=True)
        return self._read_send(response)

    @staticmethod
    def _read_send(response: httpx.Response) -> SentMail:
        status = response.status_code
        if status < 300:
            payload = _json(response)
            message_id = _text(_dig(payload, "id"))
            if not message_id:
                _log.warning("google.send_unexpected_response")
                raise ServiceUnavailableError("Google gave an unexpected answer.")
            return SentMail(message_id=message_id, thread_id=_text(_dig(payload, "threadId")))
        payload = _json(response)
        reason = ""
        errors = _dig(payload, "error", "errors")
        if isinstance(errors, list) and errors:
            reason = _text(_dig(cast(list[object], errors)[0], "reason"))
        service = _text(_dig(payload, "error", "status"))
        _log.warning("google.send_failed", status=status, reason=reason or service)
        limited = {"rateLimitExceeded", "userRateLimitExceeded", "dailyLimitExceeded"}
        if status == 429 or reason in limited:
            raise ServiceUnavailableError(
                "Google is limiting how much this mailbox can send right now. Try again later."
            )
        if reason == "accessNotConfigured" or service == "PERMISSION_DENIED":
            raise MailboxAuthError(
                "The Gmail API is not turned on for your Google Cloud project, or this "
                "mailbox is not allowed to send. Turn on the Gmail API and connect again."
            )
        if status in (401, 403):
            raise MailboxAuthError(f"Google would not let us send. {_RECONNECT}")
        if status >= 500:
            raise ServiceUnavailableError("Google could not send the message. Try again later.")
        raise MailRejected("Google would not send this message.")

    # Reading replies

    def _get(self, url: str, *, params: dict[str, Any], **credentials: str) -> httpx.Response:
        def attempt(*, fresh: bool) -> httpx.Response:
            token = self._access_token(fresh=fresh, **credentials)
            return self._request(
                "GET", url, params=params, headers={"Authorization": f"Bearer {token}"}
            )

        response = attempt(fresh=False)
        if response.status_code == 401:
            response = attempt(fresh=True)
        return response

    @staticmethod
    def _check_read(response: httpx.Response) -> None:
        status = response.status_code
        if status < 300:
            return
        reason = _text(_dig(_json(response), "error", "status"))
        _log.warning("google.read_failed", status=status, reason=reason)
        if status == 429:
            raise ServiceUnavailableError("Google is limiting reads right now. Try again later.")
        if status in (401, 403):
            raise ReadDenied(
                "Sam is not allowed to see replies. Connect your mailbox again and approve "
                "every box on Google's page."
            )
        if status >= 500:
            raise ServiceUnavailableError("Google could not be reached. Try again later.")
        raise ServiceUnavailableError("Google would not show the inbox. Try again later.")

    def inbox_since(
        self,
        *,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        after: datetime,
        limit: int,
        folder: Literal["inbox", "sent"] = "inbox",
    ) -> list[InboxMessage]:
        credentials = {
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
        }
        listing = self._get(
            MESSAGES_URL,
            params={"q": f"in:{folder} after:{int(after.timestamp())}", "maxResults": limit},
            **credentials,
        )
        self._check_read(listing)
        found = _dig(_json(listing), "messages")
        if not isinstance(found, list):
            return []
        messages: list[InboxMessage] = []
        for item in cast(list[object], found)[:limit]:
            message_id = _text(_dig(item, "id"))
            if not message_id:
                continue
            response = self._get(
                f"{MESSAGES_URL}/{message_id}",
                params={
                    "format": "metadata",
                    "metadataHeaders": [
                        "From",
                        "Subject",
                        "Auto-Submitted",
                        "X-Autoreply",
                        "Message-ID",
                    ],
                    "fields": "id,threadId,snippet,internalDate,payload/headers",
                },
                **credentials,
            )
            self._check_read(response)
            payload = _json(response)
            headers = _dig(payload, "payload", "headers")
            values: dict[str, str] = {}
            if isinstance(headers, list):
                for header in cast(list[object], headers):
                    name = _text(_dig(header, "name")).lower()
                    values[name] = _text(_dig(header, "value"))
            millis = _text(_dig(payload, "internalDate"))
            when = (
                datetime.fromtimestamp(int(millis) / 1000, tz=UTC)
                if millis.isdigit()
                else datetime.now(UTC)
            )
            auto = values.get("auto-submitted", "no").lower() not in ("", "no") or bool(
                values.get("x-autoreply")
            )
            messages.append(
                InboxMessage(
                    message_id=message_id,
                    thread_id=_text(_dig(payload, "threadId")),
                    from_address=parseaddr(values.get("from", ""))[1].lower(),
                    subject=values.get("subject", "")[:200],
                    snippet=_text(_dig(payload, "snippet"))[:300],
                    received_at=when,
                    automatic=auto,
                    header_id=values.get("message-id", "")[:300],
                )
            )
        return messages
