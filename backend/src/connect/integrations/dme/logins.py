"""Each client's own login to an outside system the browser worker signs in to.

Kept in the platform's secret store (Key Vault outside a developer's machine; the local
JSON store on one), one secret per client and system, named
`tenants/{tenant_id}/intake/{system}/login`. The value is JSON:
`{"username": "...", "password": "...", "totp_secret": "..."}`; `totp_secret` is the base32
secret given when the worker is enrolled as an authenticator, or empty when the system asks
for no sign-in code. Never kept in tenant tables, never logged, never shown.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, cast
from uuid import UUID

import structlog

from connect.platform.secrets.store import SecretNotFound, SecretStore

_log = structlog.get_logger()


@dataclass(frozen=True, slots=True)
class PortalLogin:
    username: str
    password: str = field(repr=False)
    totp_secret: str = field(default="", repr=False)

    @property
    def complete(self) -> bool:
        return bool(self.username.strip() and self.password)


def login_secret_name(tenant_id: UUID, system: str) -> str:
    return f"tenants/{tenant_id}/intake/{system}/login"


class SecretStoreLogins:
    """Reads and keeps a client's login for one system. The client enters it on Connections
    → Logins (`modules/intake/application/logins.py`), which calls `put` and `remove`;
    staff tooling and tests may too. Nothing here logs a value."""

    def __init__(self, store: SecretStore, system: str) -> None:
        self._store = store
        self._system = system

    def __call__(self, tenant_id: UUID) -> PortalLogin | None:
        return self.get(tenant_id)

    def get(self, tenant_id: UUID) -> PortalLogin | None:
        name = login_secret_name(tenant_id, self._system)
        try:
            raw = self._store.get(name)
        except SecretNotFound:
            return None
        try:
            found = json.loads(raw)
        except ValueError:
            _log.warning("portal_login.unreadable", system=self._system)
            return None
        if not isinstance(found, dict):
            _log.warning("portal_login.unreadable", system=self._system)
            return None
        values = cast(dict[str, Any], found)
        return PortalLogin(
            username=str(values.get("username", "")),
            password=str(values.get("password", "")),
            totp_secret=str(values.get("totp_secret", "")),
        )

    def put(self, tenant_id: UUID, login: PortalLogin) -> None:
        self._store.put(
            login_secret_name(tenant_id, self._system),
            json.dumps(
                {
                    "username": login.username,
                    "password": login.password,
                    "totp_secret": login.totp_secret,
                }
            ),
        )

    def remove(self, tenant_id: UUID) -> None:
        """Forget the login. Removing one that is not kept does nothing."""
        self._store.delete(login_secret_name(tenant_id, self._system))


_PORTAL_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")


class SecretStorePortalLogins:
    """Each client's login to any portal the browser worker signs in to, by the portal's
    name (`bonafide`, `mycgs`, `noridian`, `parachute`, ...). The secret is named exactly as
    `SecretStoreLogins` names it, so Bonafide's existing secrets are read unchanged."""

    def __init__(self, store: SecretStore) -> None:
        self._store = store

    def for_portal(self, portal: str) -> SecretStoreLogins:
        if not _PORTAL_NAME.match(portal):
            raise ValueError("a portal name is lower case letters, digits, - and _")
        return SecretStoreLogins(self._store, portal)

    def login(self, tenant_id: UUID, portal: str) -> PortalLogin | None:
        return self.for_portal(portal).get(tenant_id)

    def has(self, tenant_id: UUID, portal: str) -> bool:
        found = self.login(tenant_id, portal)
        return found is not None and found.complete

    def put(self, tenant_id: UUID, portal: str, login: PortalLogin) -> None:
        self.for_portal(portal).put(tenant_id, login)

    def remove(self, tenant_id: UUID, portal: str) -> None:
        self.for_portal(portal).remove(tenant_id)


@dataclass(frozen=True, slots=True)
class SignInTry:
    """What a sign-in test did, in facts only (no page text, no login): whether every
    sign-in step went through, the failure kind, the kind of step that failed, whether the
    sign-in code was typed, the worker's own words, and pictures of the screens."""

    done: bool
    failure: str = ""
    failed_kind: str = ""
    code_done: bool = False
    problem: str = ""
    screenshots: tuple[bytes, ...] = field(default=(), repr=False)
