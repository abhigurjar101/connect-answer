"""The real HL7 transport: MLLP or HTTPS, as each connection's settings say."""

from __future__ import annotations

from connect.integrations.hl7.https import HttpsTransport
from connect.integrations.hl7.mllp import MllpTransport
from connect.integrations.hl7.secrets import SecretStoreHl7Secrets
from connect.integrations.ports import Hl7Endpoint
from connect.platform.secrets.store import SecretStore


class Hl7Transports:
    def __init__(self, store: SecretStore) -> None:
        secrets = SecretStoreHl7Secrets(store)
        self._mllp = MllpTransport(secrets)
        self._https = HttpsTransport(secrets)

    def send(self, endpoint: Hl7Endpoint, message: str) -> str:
        if endpoint.transport == "https":
            return self._https.send(endpoint, message)
        return self._mllp.send(endpoint, message)
