"""Posting an HL7 v2 message to a partner over HTTPS.

The body is the message as text (`Content-Type: x-application/hl7-v2+er7`), with
`Authorization: Bearer ...` when the connection's secret holds a `bearer_token`, and the
client certificate when it holds one. The answer's body is the partner's acknowledgement.
A 5xx answer or no answer is tried again later; a 4xx answer is the partner refusing what
was sent, given back as the text so the caller can read it.
"""

from __future__ import annotations

import httpx

from connect.integrations.hl7.secrets import SecretStoreHl7Secrets, client_context
from connect.integrations.ports import Hl7Endpoint, NoAnswer, NotConnected

CONTENT_TYPE = "x-application/hl7-v2+er7; charset=utf-8"


class HttpsTransport:
    def __init__(self, secrets: SecretStoreHl7Secrets, *, client: httpx.Client | None = None):
        self._secrets = secrets
        self._client = client

    def send(self, endpoint: Hl7Endpoint, message: str) -> str:
        if not endpoint.url.startswith("https://"):
            raise NotConnected("the connection has no https address to post to")
        secret = self._secrets.get(endpoint.tenant_id, endpoint.secret_ref)
        if endpoint.secret_ref and secret is None:
            raise NotConnected("the connection's secret is not in the secret store")
        headers = {"Content-Type": CONTENT_TYPE, "Accept": "x-application/hl7-v2+er7"}
        if secret is not None and secret.bearer_token:
            headers["Authorization"] = f"Bearer {secret.bearer_token}"
        try:
            if self._client is not None:
                answer = self._client.post(
                    endpoint.url,
                    content=message.encode("utf-8"),
                    headers=headers,
                    timeout=endpoint.timeout_seconds,
                )
            else:
                with httpx.Client(verify=client_context(secret)) as client:
                    answer = client.post(
                        endpoint.url,
                        content=message.encode("utf-8"),
                        headers=headers,
                        timeout=endpoint.timeout_seconds,
                    )
        except httpx.HTTPError:
            raise NoAnswer("the partner did not answer in time") from None
        if answer.status_code >= 500:
            raise NoAnswer("the partner could not take the message now")
        return answer.text
