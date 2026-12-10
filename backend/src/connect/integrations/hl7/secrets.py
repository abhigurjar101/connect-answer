"""Each HL7 connection's secret, kept in the platform's secret store.

One secret per connection, named `tenants/{tenant_id}/integrations/{secret_ref}`, where
`secret_ref` is the name the connection gives. The value is JSON, every part optional:

- `bearer_token`: sent as `Authorization: Bearer ...` when posting over HTTPS
- `inbound_token`: what the partner sends when it posts to the client over HTTPS
- `client_cert_pem`, `client_key_pem`: a client certificate for TLS (MLLP or HTTPS)
- `ca_pem`: the certificate authority the partner's server certificate is checked against,
  when it is not a public one

The MLLP listener's own server certificate is `integrations/hl7/listener`
(`{"cert_pem": "...", "key_pem": "..."}`), one for the platform.

Never kept in tenant tables, never logged, never shown.
"""

from __future__ import annotations

import json
import os
import ssl
import tempfile
from dataclasses import dataclass, field
from typing import Any, cast
from uuid import UUID

import structlog

from connect.platform.secrets.store import SecretNotFound, SecretStore

_log = structlog.get_logger()

LISTENER_SECRET = "integrations/hl7/listener"


def hl7_secret_name(tenant_id: UUID, secret_ref: str) -> str:
    return f"tenants/{tenant_id}/integrations/{secret_ref}"


@dataclass(frozen=True, slots=True)
class Hl7Secret:
    bearer_token: str = field(default="", repr=False)
    inbound_token: str = field(default="", repr=False)
    client_cert_pem: str = field(default="", repr=False)
    client_key_pem: str = field(default="", repr=False)
    ca_pem: str = field(default="", repr=False)


def _read(store: SecretStore, name: str) -> dict[str, Any] | None:
    try:
        raw = store.get(name)
    except SecretNotFound:
        return None
    try:
        found = json.loads(raw)
    except ValueError:
        _log.warning("hl7_secret.unreadable")
        return None
    if not isinstance(found, dict):
        _log.warning("hl7_secret.unreadable")
        return None
    return cast(dict[str, Any], found)


class SecretStoreHl7Secrets:
    def __init__(self, store: SecretStore) -> None:
        self._store = store

    def get(self, tenant_id: UUID, secret_ref: str) -> Hl7Secret | None:
        if not secret_ref:
            return None
        values = _read(self._store, hl7_secret_name(tenant_id, secret_ref))
        if values is None:
            return None
        return Hl7Secret(
            bearer_token=str(values.get("bearer_token", "")),
            inbound_token=str(values.get("inbound_token", "")),
            client_cert_pem=str(values.get("client_cert_pem", "")),
            client_key_pem=str(values.get("client_key_pem", "")),
            ca_pem=str(values.get("ca_pem", "")),
        )

    def listener(self) -> tuple[str, str] | None:
        """The listener's server certificate and key, as PEM text, or None."""
        values = _read(self._store, LISTENER_SECRET)
        if values is None:
            return None
        cert, key = str(values.get("cert_pem", "")), str(values.get("key_pem", ""))
        return (cert, key) if cert and key else None


def _load_chain(context: ssl.SSLContext, cert_pem: str, key_pem: str) -> None:
    """`ssl` reads a certificate only from a file: written to a private temporary file,
    loaded and removed at once."""
    handle, path = tempfile.mkstemp(suffix=".pem")
    try:
        with os.fdopen(handle, "w", encoding="ascii") as out:
            out.write(cert_pem.strip() + "\n" + key_pem.strip() + "\n")
        context.load_cert_chain(path)
    finally:
        os.unlink(path)


def client_context(secret: Hl7Secret | None) -> ssl.SSLContext:
    """TLS to a partner: its certificate checked (against `ca_pem` when given), and the
    client certificate offered when the secret holds one."""
    context = ssl.create_default_context(ssl.Purpose.SERVER_AUTH)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    if secret is not None and secret.ca_pem:
        context.load_verify_locations(cadata=secret.ca_pem)
    if secret is not None and secret.client_cert_pem and secret.client_key_pem:
        _load_chain(context, secret.client_cert_pem, secret.client_key_pem)
    return context


def server_context(cert_pem: str, key_pem: str) -> ssl.SSLContext:
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    _load_chain(context, cert_pem, key_pem)
    return context
