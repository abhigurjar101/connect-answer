"""Microsoft 365 sender: Microsoft Graph `sendMail` with an Entra app (client credentials).

Used instead of SMTP because Exchange Online is retiring password sign-in for SMTP. The
app can be limited to one mailbox in Exchange, so a leaked secret cannot read mail.

Failures raise `ConnectionError` (an `OSError`) without the provider's response, so a
caller can catch one type and no address or token reaches a log.
"""

import base64
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from threading import Lock

import httpx
import structlog

from connect.integrations.calls import outside_call
from connect.integrations.ports import Attachment
from connect.platform.common.errors import IntegrationNotConfigured
from connect.platform.common.time import utcnow

_log = structlog.get_logger()

_TOKEN_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
_SEND_URL = "https://graph.microsoft.com/v1.0/users/{sender}/sendMail"
_SCOPE = "https://graph.microsoft.com/.default"
_TIMEOUT_SECONDS = 15.0
_EXPIRY_MARGIN = timedelta(minutes=2)


class GraphEmailSender:
    def __init__(
        self,
        *,
        tenant_id: str,
        client_id: str,
        client_secret: str,
        sender: str,
        client: httpx.Client | None = None,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._tenant_id = tenant_id
        self._client_id = client_id
        self._client_secret = client_secret
        self._sender = sender
        self._client = client
        self._clock = clock
        self._token = ""
        self._token_expires: datetime | None = None
        self._lock = Lock()

    @property
    def configured(self) -> bool:
        return bool(self._tenant_id and self._client_id and self._client_secret and self._sender)

    def send(self, *, to: str, subject: str, body: str) -> str:
        return self._send(to, subject, body, None)

    def send_with_attachment(
        self, *, to: str, subject: str, body: str, attachment: Attachment
    ) -> str:
        return self._send(to, subject, body, attachment)

    def _send(self, to: str, subject: str, body: str, attachment: Attachment | None) -> str:
        if not self.configured:
            raise IntegrationNotConfigured("Microsoft 365 email is not configured")
        message: dict[str, object] = {
            "subject": subject,
            "body": {"contentType": "Text", "content": body},
            "toRecipients": [{"emailAddress": {"address": to}}],
        }
        if attachment is not None:
            message["attachments"] = [
                {
                    "@odata.type": "#microsoft.graph.fileAttachment",
                    "name": attachment.name,
                    "contentType": attachment.content_type,
                    "contentBytes": base64.b64encode(attachment.data).decode("ascii"),
                }
            ]
        payload = {"message": message, "saveToSentItems": False}
        try:
            response = self._post(
                _SEND_URL.format(sender=self._sender),
                json=payload,
                headers={"Authorization": f"Bearer {self._access_token()}"},
            )
        except httpx.HTTPError as exc:
            _log.warning("graph.send_unreachable", error=type(exc).__name__)
            raise ConnectionError("Microsoft 365 could not be reached") from exc
        if response.status_code >= 400:
            _log.warning("graph.send_rejected", status=response.status_code)
            raise ConnectionError("Microsoft 365 did not accept the message")
        return subject

    def _access_token(self) -> str:
        now = self._clock()
        with self._lock:
            if self._token and self._token_expires and now < self._token_expires - _EXPIRY_MARGIN:
                return self._token
            try:
                response = self._post(
                    _TOKEN_URL.format(tenant=self._tenant_id),
                    data={
                        "grant_type": "client_credentials",
                        "client_id": self._client_id,
                        "client_secret": self._client_secret,
                        "scope": _SCOPE,
                    },
                )
            except httpx.HTTPError as exc:
                _log.warning("graph.token_unreachable", error=type(exc).__name__)
                raise ConnectionError("Microsoft 365 could not be reached") from exc
            body = response.json() if response.status_code < 300 else {}
            token = body.get("access_token")
            if not isinstance(token, str) or not token:
                _log.warning("graph.token_rejected", status=response.status_code)
                raise ConnectionError("Microsoft 365 did not give an access token")
            self._token = token
            self._token_expires = now + timedelta(seconds=int(body.get("expires_in", 3600)))
            return token

    def _post(
        self,
        url: str,
        *,
        json: Mapping[str, object] | None = None,
        data: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        operation = "token" if url.startswith("https://login.") else "mail.send"
        with outside_call("microsoft_graph", operation) as note:
            if self._client is not None:
                response = self._client.post(
                    url, json=json, data=data, headers=headers, timeout=_TIMEOUT_SECONDS
                )
            else:
                with httpx.Client(timeout=_TIMEOUT_SECONDS) as client:
                    response = client.post(url, json=json, data=data, headers=headers)
            note.status_code = response.status_code
            return response
